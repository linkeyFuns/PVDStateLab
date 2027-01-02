"""Multi-timepoint, dual-zone spectral pipeline for PlasmaState -> fixed-charge-state spectra.

The pipeline builds a versioned v0.2 ArSpec request from an existing PlasmaState
(for example a Phase 15 two-zone periodic HiPIMS state), obtains one spectrum
per selected (time, zone) record from a pluggable backend, validates every
response with the strict charge-state/identity/domain/residual checker, and
computes:

- time-resolved spectra per zone and spatial-weighted (zone-weighted) spectra;
- trapezoidal pulse-integrated and time-averaged spectra per zone and spatial-weighted;
- CSV artifacts plus a strict JSON summary when an output directory is given.

Backends
--------
``contract_test``
    Explicitly labelled synthetic contract-test response generator. It is NOT a
    physical CR/ArSpecTwin calculation; it exists so the pipeline, aggregation
    and UI can be tested without the ArSpecTwin environment.
``precomputed``
    Reads precomputed response JSON files matching the exact request identity
    and record index.
``external_consumer``
    Runs the standalone read-only consumer script with the configured
    ArSpecTwin Python environment and asset root via subprocess. This module
    never imports or modifies the ArSpecTwin repository.
"""

from __future__ import annotations

import csv
import hashlib
import json
import math
import numbers
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from typing import Any, Mapping, Sequence

from pvdplasmatwin.fingerprints import (
    PIPELINE_FINGERPRINT_SCHEMA,
    arspectwin_code_fingerprint as arspectwin_source_fingerprint,
    model_asset_fingerprint,
    package_code_fingerprint,
    sha256_file as fingerprint_sha256_file,
    sha256_json as fingerprint_sha256_json,
    sha256_text as fingerprint_sha256_text,
)
from pvdplasmatwin.interop import (
    build_arspec_cr_request,
    load_arspec_cr_request,
    validate_arspec_cr_request,
    write_arspec_cr_request,
)
from pvdplasmatwin.periodicity import resolve_state_periodicity
from pvdplasmatwin.spectral_consistency import (
    FIXED_STATE_SPECTRUM_LATEST_VERSION,
    FIXED_STATE_SPECTRUM_SCHEMA,
    validate_spectral_charge_state_consistency,
)
from pvdplasmatwin.state import PlasmaState, get_species_spec, load_plasma_state

PIPELINE_SCHEMA = "pvdplasmatwin_spectral_pipeline_result"
PIPELINE_VERSION = "0.1.0"
SUPPORTED_BACKENDS = ("contract_test", "precomputed", "external_consumer")
DEFAULT_CONSUMER_SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "arspec_fixed_charge_state_consumer.py"
CONSUMER_CACHE_SCHEMA = "pvdplasmatwin_spectral_consumer_cache"
CONSUMER_CACHE_VERSION = "0.1.0"


class SpectralPipelineError(RuntimeError):
    """Raised when a backend, response validation or aggregation step fails."""


def _reject_json_constant(token: str) -> Any:
    raise SpectralPipelineError(f"non-finite JSON numeric constant {token!r} is not allowed")


def _loads_strict(text: str) -> Any:
    return json.loads(text, parse_constant=_reject_json_constant)


def _load_json_strict(path: Path) -> Any:
    try:
        return _loads_strict(path.read_text(encoding="utf-8"))
    except SpectralPipelineError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise SpectralPipelineError(f"failed to read strict JSON {path}: {exc}") from exc


def _assert_finite_payload(value: Any, path: str = "result") -> None:
    if value is None or isinstance(value, (str, bool)):
        return
    if isinstance(value, numbers.Real):
        if not math.isfinite(float(value)):
            raise SpectralPipelineError(f"non-finite numeric value at {path}")
        return
    if isinstance(value, Mapping):
        for key, item in value.items():
            _assert_finite_payload(item, f"{path}.{key}")
        return
    if isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            _assert_finite_payload(item, f"{path}[{index}]")
        return
    raise SpectralPipelineError(f"unsupported value type at {path}: {type(value).__name__}")


def _sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.tmp-{os.getpid()}")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    os.replace(tmp, path)


def _write_json_strict(path: Path, payload: Any) -> None:
    _assert_finite_payload(payload)
    text = json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    _atomic_write_text(path, text)


def _contract_test_lines(range_nm: Sequence[float]) -> list[dict[str, Any]]:
    lines = [
        ("rad:contract:ArI:811p75", "ArI", 811.7542274493547, "ArI:contract_upper_811p75", "ArI:contract_lower_4s", 1.0),
        ("rad:contract:ArI:750p59", "ArI", 750.5934312306978, "ArI:contract_upper_750p59", "ArI:contract_lower_4s", 0.37),
        ("rad:contract:ArII:480p74", "ArII", 480.7363410436666, "ArII:contract_upper_480p74", "ArII:contract_lower_4s", 0.62),
        ("rad:contract:ArII:434p93", "ArII", 434.92857895810477, "ArII:contract_upper_434p93", "ArII:contract_lower_4s", 1.0),
    ]
    lo, hi = float(range_nm[0]), float(range_nm[1])
    selected = [line for line in lines if lo <= line[2] <= hi]
    if not any(item[1] == "ArI" for item in selected) or not any(item[1] == "ArII" for item in selected):
        raise SpectralPipelineError(
            "contract_test backend wavelength range must include at least one ArI and one ArII line "
            "(suggested 300-900 nm)"
        )
    return [
        {
            "transition_id": item[0],
            "species": item[1],
            "wavelength_nm": item[2],
            "upper_level_id": item[3],
            "lower_level_id": item[4],
            "factor": item[5],
        }
        for item in selected
    ]


def _build_contract_test_response(
    request: Mapping[str, Any],
    record_index: int,
    options: Mapping[str, Any],
) -> dict[str, Any]:
    """Construct a deterministic v0.2-compliant contract-test response (not physical)."""
    record = request["records"][record_index]
    ar_i = float(record["ar_ground_m3"])
    ar_ii = float(record["ar_ion_m3"])
    ar_star = float(record.get("ar_star_effective_lumped_m3") or 0.0)
    total_ar = float(record["total_ar_m3"])
    te = float(record["electron_temperature_eV"])
    ne = float(record["electron_density_m3"])
    lo = float(options.get("min_nm", 300.0))
    hi = float(options.get("max_nm", 900.0))
    if not (math.isfinite(lo) and math.isfinite(hi) and 0.0 < lo < hi):
        raise SpectralPipelineError("contract_test min_nm/max_nm must satisfy 0 < min_nm < max_nm")
    los_m = float(options.get("los_m", 0.05))
    if not math.isfinite(los_m) or los_m <= 0.0:
        raise SpectralPipelineError("contract_test los_m must be finite and > 0")
    model_id = str(options.get("model_id", "phase16b_contract_test_backend_not_physical"))
    temperature_policy = str(options.get("temperature_policy", "contract_test_exact_target_no_physical_upsilon"))
    request_hash = str(request["request_content_sha256"])
    dataset_sha = _sha256_text(
        f"phase16b-contract-test-not-physical|{model_id}|{temperature_policy}|{request_hash}"
    )
    background = {
        str(sid): float(value)
        for sid, value in dict(record.get("background_ion_densities_m3") or {}).items()
    }
    background_charge = sum(float(get_species_spec(sid).charge) * value for sid, value in background.items())
    ar_charge = ar_ii
    total_charge = ar_charge + background_charge
    ledger_ions = {**background, "Ar+": ar_ii}
    ledger_charges = {sid: int(get_species_spec(sid).charge) for sid in ledger_ions}
    ledger_charge_densities = {sid: float(ledger_charges[sid] * ledger_ions[sid]) for sid in ledger_ions}
    ledger_total_charge = float(sum(ledger_charge_densities.values()))
    charge_rel = abs(total_charge - ne) / max(ne, 1.0e-30)
    constraint_residuals = {
        "ArI": float(ar_i - ar_i),
        "ArII": float(ar_ii - ar_ii),
        "ArIII": 0.0,
    }
    constraint_relative = {
        "ArI": 0.0 if ar_i == 0.0 else abs(constraint_residuals["ArI"]) / ar_i,
        "ArII": 0.0 if ar_ii == 0.0 else abs(constraint_residuals["ArII"]) / ar_ii,
        "ArIII": 0.0,
    }
    te_scale = (te / 2.5) ** 0.5 if te > 0.0 else 1.0
    lines = []
    for spec in _contract_test_lines((lo, hi)):
        if spec["species"] == "ArI":
            base = 1.0e-3 * (ar_i / max(1.0e20, 1.0)) * te_scale
        else:
            base = 1.0e-3 * (ar_ii / max(1.0e17, 1.0)) * te_scale
        radiance = float(base * spec["factor"] + 1.0e-12)
        if not math.isfinite(radiance) or radiance <= 0.0:
            raise SpectralPipelineError("contract_test produced invalid line radiance")
        lines.append(
            {
                "transition_id": spec["transition_id"],
                "upper_level_id": spec["upper_level_id"],
                "lower_level_id": spec["lower_level_id"],
                "species": spec["species"],
                "wavelength_nm": spec["wavelength_nm"],
                "radiance_W_m2_sr": radiance,
            }
        )
    lines.sort(key=lambda item: item["radiance_W_m2_sr"], reverse=True)
    line_counts = {"ArI": 0, "ArII": 0, "ArIII": 0}
    for line in lines:
        line_counts[line["species"]] += 1
    key_names = {
        "rad:contract:ArI:811p75": "ArI_811p75",
        "rad:contract:ArI:750p59": "ArI_750p59",
        "rad:contract:ArII:480p74": "ArII_480p74",
        "rad:contract:ArII:434p93": "ArII_434p93",
    }
    key_lines = []
    for line in lines:
        key_lines.append(
            {
                "name": key_names.get(line["transition_id"], line["transition_id"]),
                "transition_id": line["transition_id"],
                "upper_level_id": line["upper_level_id"],
                "lower_level_id": line["lower_level_id"],
                "species": line["species"],
                "wavelength_nm": line["wavelength_nm"],
                "radiance_W_m2_sr": line["radiance_W_m2_sr"],
                "status": "defined",
            }
        )
    replaced_balance = {"ArI": 1.0 + 1.0e-22 * ar_i, "ArII": -(1.0 + 1.0e-22 * ar_ii)}
    external = {species: -value for species, value in replaced_balance.items()}
    request_eedf = request.get("eedf") if isinstance(request.get("eedf"), Mapping) else {}
    protocol_active = request_eedf.get("protocol_version") == "phase16c_v1"
    request_tabulated = request_eedf.get("tabulated_eedf_available") is True
    request_groups = request_eedf.get("electron_groups_available") is True
    eedf_protocol = {
        "request_protocol_version": "phase16c_v1" if protocol_active else None,
        "policy": "contract_test_synthetic_not_physical",
        "representation": request_eedf.get("representation"),
        "tabulated_eedf_available": bool(request_tabulated),
        "tabulated_eedf_consumed": False,
        "electron_groups_available": bool(request_groups),
        "electron_groups_model": request_eedf.get("electron_groups_model"),
        "electron_groups_consumed": False,
        "real_group_support_distinguished": True,
        "mean_temperature_approximation_acknowledged": True,
        "evaluation_basis": "contract_test_synthetic_not_physical_placeholder",
        "warnings": [
            "contract-test synthetic backend: real tabulated EEDF/two-group support is not consumed; "
            "this is a deterministic protocol/aggregation fixture, not a physical spectrum"
        ],
    }
    synthetic_config_fingerprint = _sha256_text(
        json.dumps(
            {
                "backend": "contract_test",
                "model_id": model_id,
                "temperature_policy": temperature_policy,
                "min_nm": lo,
                "max_nm": hi,
                "los_m": los_m,
                "target_tolerance": float(options.get("target_tolerance", 1.0e-8)),
                "request_content_sha256": request_hash,
            },
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        )
    )
    fingerprints = {
        "schema": "pvdplasmatwin_content_fingerprints_v1",
        "contract_test_backend": True,
        "physical_spectrum": False,
        "synthetic_identity_sha256": dataset_sha,
        "config_fingerprint": synthetic_config_fingerprint,
        "note": (
            "contract-test synthetic fingerprints for protocol testing only; "
            "not actual dataset/model/code content hashes"
        ),
    }
    acceptance = {
        "full_matrix_residual_ok": True,
        "nonnegative_ok": True,
        "particle_number_conservation_ok": True,
        "fixed_charge_state_conservation_ok": True,
        "charge_neutrality_ok": bool(charge_rel <= 1.0e-6),
        "all_imposed_targets_exact": True,
        "request_identity_ok": True,
        "data_version_ok": True,
        "applicability_domain_ok": True,
        "charge_ledger_complete_ok": True,
        "constraint_residual_ok": True,
        "equilibrium_rows_residual_ok": True,
        "replaced_row_source_sink_distinguished_ok": True,
        "eedf_policy_explicit_ok": True,
        "fingerprints_present_ok": True,
    }
    target_tol = float(options.get("target_tolerance", 1.0e-8))
    source_state = request.get("source_state") or {}
    response: dict[str, Any] = {
        "schema": FIXED_STATE_SPECTRUM_SCHEMA,
        "schema_version": FIXED_STATE_SPECTRUM_LATEST_VERSION,
        "consumer": "phase16b_contract_test_backend",
        "consumer_version": PIPELINE_VERSION,
        "contract_test_backend": True,
        "physical_spectrum": False,
        "consumer_note": (
            "CONTRACT-TEST SYNTHETIC BACKEND: deterministic response used to test the spectral pipeline "
            "protocol and aggregation. Not a physical ArSpecTwin/CR calculation and not experimental data."
        ),
        "request_id": request["request_id"],
        "request_schema": request["schema"],
        "request_schema_version": request["schema_version"],
        "request_content_sha256": request_hash,
        "request_record_index": int(record_index),
        "source_state_id": source_state.get("state_id"),
        "record_time_s": float(record["time_s"]),
        "record_zone_id": record["zone_id"],
        "model_id": model_id,
        "dataset_sha256": dataset_sha,
        "temperature_policy": temperature_policy,
        "electron_temperature_eV": te,
        "electron_density_m3": ne,
        "ar_star_effective_lumped_m3": ar_star,
        "ar_star_note": "effective lumped pool is excluded from spectroscopic levels",
        "ar_star_is_spectroscopic_level": False,
        "metal_cr_included": False,
        "background_spectral_species_included": False,
        "input_targets_m3": {"ArI": ar_i, "ArII": ar_ii, "ArIII": 0.0, "total_ar_m3": total_ar},
        "species_totals_m3": {"ArI": ar_i, "ArII": ar_ii, "ArIII": 0.0},
        "species_relative_errors": {"ArI": 0.0, "ArII": 0.0},
        "species_charge_fractions": {
            "ArI": ar_i / max(ar_i + ar_ii, 1.0e-300),
            "ArII": ar_ii / max(ar_i + ar_ii, 1.0e-300),
            "ArIII": 0.0,
        },
        "accounted_total_ar_m3": ar_i + ar_ii,
        "accounted_total_ar_expected_m3": total_ar - ar_star,
        "accounted_total_ar_relative_error": abs((ar_i + ar_ii) - (total_ar - ar_star)) / max(total_ar - ar_star, 1.0e-300),
        "ar_charge_density_m3": ar_charge,
        "background_ion_densities_m3": background,
        "background_ion_charge_density_m3": float(background_charge),
        "background_species": [
            {
                "species_id": sid,
                "charge": int(get_species_spec(sid).charge),
                "density_m3": density,
                "role": "inactive_background_ion_preserved_in_charge_ledger_not_solved",
                "metal_cr_included": False,
            }
            for sid, density in sorted(background.items())
        ],
        "background_ids": sorted(background.keys()),
        "charge_density_m3": float(total_charge),
        "charge_neutrality_relative_error": float(charge_rel),
        "charge_neutrality_ok": bool(charge_rel <= 1.0e-6),
        "fixed_constraint_rows": {"ArI": 0, "ArII": 2},
        "removed_row_external_source_m3_s": external,
        "removed_row_balance_residual_m3_s": replaced_balance,
        "full_matrix_normalized_residual": 0.0,
        "full_matrix_max_abs_nonconstraint_residual_m3_s": 0.0,
        "min_population_m3": 0.0,
        "max_population_m3": max(ar_i, ar_ii),
        "level_count_solved": 2,
        "solver_acceptance": acceptance,
        "line_count": len(lines),
        "line_counts_by_species": line_counts,
        "lines": lines,
        "key_lines": key_lines,
        "wavelength_range_nm": [lo, hi],
        "los_m": los_m,
        "populations_m3": {"contract_test_ArI": ar_i, "contract_test_ArII": ar_ii},
        "simulation_assumption_only": True,
        "experimental_validation": False,
        "eedf_protocol": eedf_protocol,
        "fingerprints": fingerprints,
        "data_version": {
            "model_id": model_id,
            "dataset_sha256": dataset_sha,
            "temperature_policy": temperature_policy,
            "consumer_version": PIPELINE_VERSION,
            "request_schema_version": request["schema_version"],
        },
        "applicability": {
            "model_id": model_id,
            "dataset_sha256": dataset_sha,
            "temperature_policy": temperature_policy,
            "wavelength_range_nm": [lo, hi],
            "los_m": los_m,
            "validity_domain": None,
            "domain_status": "not_declared_by_spectral_dataset",
            "simulation_assumption_only": True,
            "experimental_validation": False,
            "contract_test_backend": True,
            "physical_spectrum": False,
            "warnings": [
                "contract-test synthetic backend: no physical CR model, no ArSpecTwin dataset and no "
                "validity domain; used only to validate pipeline protocol/aggregation",
            ],
        },
        "constraint_residuals": {
            "by_species_m3": constraint_residuals,
            "relative_by_species": constraint_relative,
            "tolerance_relative": target_tol,
            "ok": True,
            "semantics": (
                "constraint-row residuals: solved species population total minus imposed particle-number target; "
                "distinct from steady-state equilibrium equation residuals"
            ),
            "distinct_from_replaced_equilibrium_rows": True,
        },
        "equilibrium_residuals": {
            "nonconstraint_max_abs_m3_s": 0.0,
            "nonconstraint_normalized": 0.0,
            "row_count": 2,
            "ok": True,
            "semantics": "contract-test placeholder residual for non-constraint steady-state balance rows only",
        },
        "replaced_equilibrium_equations": {
            "replaced_rows_by_species": {"ArI": 0, "ArII": 2},
            "replaced_row_balance_residual_Ap_m3_s": replaced_balance,
            "external_source_sink_term_S_m3_s": external,
            "sign_convention": "A p + S_ext = 0 on each replaced balance row; S_ext = -A p",
            "distinct_from_constraint_residuals": True,
            "semantics": (
                "replaced equilibrium-equation external source/sink term (negative of replaced-row balance residual "
                "A p), distinct from constraint residuals (population total minus target)"
            ),
        },
        "charge_ledger_m3": {
            "ion_densities_m3": ledger_ions,
            "ion_charge_densities_m3": ledger_charge_densities,
            "ion_charges": ledger_charges,
            "total_ion_charge_density_m3": ledger_total_charge,
            "electron_density_m3": ne,
            "charge_neutrality_relative_error": float(abs(ledger_total_charge - ne) / max(ne, 1.0e-30)),
            "ar_charge_density_m3": float(ar_charge),
            "background_ion_charge_density_m3": float(background_charge),
            "includes_all_state_ions": True,
            "ar_star_in_charge_ledger": False,
            "background_policy": "inactive_background_ions_preserved_not_solved_metal_cr_excluded",
        },
    }
    return response


def _precomputed_index(response_paths: Sequence[Path]) -> dict[tuple[str, str, int], tuple[Path, dict[str, Any]]]:
    index: dict[tuple[str, str, int], tuple[Path, dict[str, Any]]] = {}
    for path in response_paths:
        payload = _load_json_strict(path)
        if not isinstance(payload, Mapping):
            raise SpectralPipelineError(f"precomputed response {path} must be a JSON object")
        key = (
            str(payload.get("request_id")),
            str(payload.get("request_content_sha256")),
            int(payload.get("request_record_index", 0)),
        )
        if key in index:
            raise SpectralPipelineError(f"duplicate precomputed response identity {key} ({path})")
        index[key] = (path, dict(payload))
    return index


def _locate_dataset_file(asset_root: Path, model_id: str) -> tuple[Path | None, str | None]:
    candidates = (
        asset_root / model_id / "dataset.json",
        asset_root / "dataset.json",
    )
    for candidate in candidates:
        if candidate.is_file():
            try:
                rel = candidate.resolve().relative_to(asset_root.resolve()).as_posix()
            except ValueError:
                rel = candidate.name
            return candidate, rel
    return None, None


def _external_fingerprint_context(
    *,
    request: Mapping[str, Any],
    record_index: int,
    model_id: str,
    temperature_policy: str,
    eedf_policy: str,
    min_nm: float,
    max_nm: float,
    los_m: float,
    target_tol: float,
    script_path: Path,
    asset_root: Path,
    python_executable: Path,
    arspectwin_src: Path | None,
) -> dict[str, Any]:
    script_sha = fingerprint_sha256_file(script_path)
    package_fp = package_code_fingerprint()
    asset_fp = model_asset_fingerprint(asset_root, model_id)
    arspec_fp = arspectwin_source_fingerprint(arspectwin_src)
    dataset_path, dataset_rel = _locate_dataset_file(asset_root, model_id)
    dataset_actual_sha = fingerprint_sha256_file(dataset_path) if dataset_path is not None else None
    path_identity = {
        "asset_root_path_sha256": fingerprint_sha256_text(str(asset_root.resolve())),
        "consumer_script_path_sha256": fingerprint_sha256_text(str(script_path.resolve())),
        "python_executable_path_sha256": fingerprint_sha256_text(str(python_executable.resolve())),
        "arspectwin_src_path_sha256": (
            fingerprint_sha256_text(str(arspectwin_src.resolve())) if arspectwin_src is not None else None
        ),
    }
    config_payload = {
        "request_content_sha256": request.get("request_content_sha256"),
        "record_index": int(record_index),
        "model_id": model_id,
        "temperature_policy": temperature_policy,
        "eedf_policy": eedf_policy,
        "min_nm": float(min_nm),
        "max_nm": float(max_nm),
        "los_m": float(los_m),
        "target_tolerance": float(target_tol),
        "consumer_script_sha256": script_sha,
        "package_code_fingerprint": package_fp,
        "model_asset_fingerprint": asset_fp,
        "arspectwin_source_fingerprint": arspec_fp,
        "dataset_file_actual_sha256": dataset_actual_sha,
        "dataset_file_relative_path": dataset_rel,
        "path_identity": path_identity,
    }
    context: dict[str, Any] = {
        "schema": PIPELINE_FINGERPRINT_SCHEMA,
        "config_fingerprint": fingerprint_sha256_json(config_payload),
        "config": config_payload,
        "package_code_fingerprint": package_fp,
        "model_asset_fingerprint": asset_fp,
        "arspectwin_source_fingerprint": arspec_fp,
        "consumer_script_sha256": script_sha,
        "dataset_file_actual_sha256": dataset_actual_sha,
        "dataset_file_relative_path": dataset_rel,
        "path_identity_hashes": path_identity,
        "external_cache_input_sha256": fingerprint_sha256_json(
            {
                "config_fingerprint": fingerprint_sha256_json(config_payload),
                "request_content_sha256": request.get("request_content_sha256"),
                "record_index": int(record_index),
                "path_identity": path_identity,
            }
        ),
    }
    return context


def _write_consumer_cache(
    cache_path: Path,
    fp_context: Mapping[str, Any],
    response: Mapping[str, Any],
) -> None:
    envelope = {
        "schema": CONSUMER_CACHE_SCHEMA,
        "schema_version": CONSUMER_CACHE_VERSION,
        "fingerprints": dict(fp_context),
        "response": dict(response),
    }
    _assert_finite_payload(envelope, "consumer_cache")
    text = json.dumps(envelope, ensure_ascii=False, allow_nan=False) + "\n"
    _atomic_write_text(cache_path, text)


def _verify_external_response_fingerprints(
    request: Mapping[str, Any],
    response: Mapping[str, Any],
    options: Mapping[str, Any],
    *,
    script_path: Path,
    asset_root: Path,
    fp_context: Mapping[str, Any],
) -> list[str]:
    failures: list[str] = []
    resp_fp = response.get("fingerprints")
    if not isinstance(resp_fp, Mapping):
        return ["external consumer response missing fingerprints mapping"]
    if resp_fp.get("schema") != PIPELINE_FINGERPRINT_SCHEMA:
        failures.append(f"fingerprints.schema must be {PIPELINE_FINGERPRINT_SCHEMA!r}")
    if resp_fp.get("consumer_script_sha256") != fp_context["consumer_script_sha256"]:
        failures.append("fingerprints.consumer_script_sha256 does not match local consumer script content")
    local_dataset_sha = fp_context.get("dataset_file_actual_sha256")
    if local_dataset_sha is not None:
        if resp_fp.get("dataset_sha256_actual") != local_dataset_sha:
            failures.append(
                "fingerprints.dataset_sha256_actual does not match local dataset content hash"
            )
        if response.get("dataset_sha256") != local_dataset_sha:
            failures.append("response dataset_sha256 does not match local dataset content hash")
    else:
        failures.append(
            "local model dataset.json not found under asset_root; cannot verify actual data content hash"
        )
    arspec_fp = fp_context.get("arspectwin_source_fingerprint") or {}
    if arspec_fp.get("present"):
        if resp_fp.get("arspectwin_code_sha256") != arspec_fp.get("code_sha256"):
            failures.append(
                "fingerprints.arspectwin_code_sha256 does not match local ArSpecTwin source content"
            )
        if (
            arspec_fp.get("version") is not None
            and resp_fp.get("arspectwin_code_version") != arspec_fp.get("version")
        ):
            failures.append(
                "fingerprints.arspectwin_code_version does not match local ArSpecTwin source version"
            )
    if resp_fp.get("model_id") != response.get("model_id"):
        failures.append("fingerprints.model_id does not match response model_id")
    if response.get("model_id") is None:
        failures.append("response model_id missing")
    expected_config_payload = {
        "consumer_version": response.get("consumer_version"),
        "consumer_script_sha256": fp_context["consumer_script_sha256"],
        "arspectwin_code_version": resp_fp.get("arspectwin_code_version"),
        "arspectwin_code_sha256": resp_fp.get("arspectwin_code_sha256"),
        "model_id": response.get("model_id"),
        "model_asset_id": resp_fp.get("model_asset_id"),
        "model_asset_version": resp_fp.get("model_asset_version"),
        "model_temperature_bounds_eV": resp_fp.get("model_temperature_bounds_eV"),
        "dataset_sha256_declared": resp_fp.get("dataset_sha256_declared"),
        "dataset_sha256_actual": resp_fp.get("dataset_sha256_actual"),
        "temperature_policy": response.get("temperature_policy"),
        "eedf_policy": resp_fp.get("eedf_policy"),
        "min_nm": float(options.get("min_nm", 300.0)),
        "max_nm": float(options.get("max_nm", 900.0)),
        "los_m": float(options.get("los_m", 0.05)),
        "target_tolerance": float(options.get("target_tolerance", 1.0e-8)),
        "wavelength_range_nm": [
            float(options.get("min_nm", 300.0)),
            float(options.get("max_nm", 900.0)),
        ],
        "request_schema_version": str(request.get("schema_version")),
    }
    expected_config_fp = fingerprint_sha256_json(expected_config_payload)
    if resp_fp.get("config_fingerprint") != expected_config_fp:
        failures.append(
            "fingerprints.config_fingerprint does not match local backend/config/response values"
        )
    data_version = response.get("data_version")
    if isinstance(data_version, Mapping):
        if data_version.get("config_fingerprint") != expected_config_fp:
            failures.append("data_version.config_fingerprint does not match recomputed config fingerprint")
        if data_version.get("dataset_sha256_actual") != (
            local_dataset_sha if local_dataset_sha is not None else resp_fp.get("dataset_sha256_actual")
        ):
            failures.append("data_version.dataset_sha256_actual inconsistent with local dataset")
    provenance = response.get("provenance")
    if not isinstance(provenance, Mapping):
        failures.append("external consumer response missing provenance mapping")
    elif provenance.get("config_fingerprint") != expected_config_fp:
        failures.append("provenance.config_fingerprint does not match recomputed config fingerprint")
    return failures


def _run_external_consumer(
    request: Mapping[str, Any],
    request_path: Path,
    record_index: int,
    record: Mapping[str, Any],
    options: Mapping[str, Any],
    *,
    cache_dir: Path | None,
    rel_tol: float = 1.0e-6,
) -> dict[str, Any]:
    python_executable = options.get("python_executable")
    asset_root = options.get("asset_root")
    consumer_script = options.get("consumer_script") or str(DEFAULT_CONSUMER_SCRIPT)
    if not python_executable or not Path(str(python_executable)).is_file():
        raise SpectralPipelineError(
            "external_consumer backend requires backend_config['python_executable'] pointing to the "
            "ArSpecTwin venv Python executable"
        )
    if not asset_root or not Path(str(asset_root)).is_dir():
        raise SpectralPipelineError(
            "external_consumer backend requires backend_config['asset_root'] pointing to the local "
            "ArSpecTwin asset root"
        )
    script_path = Path(str(consumer_script))
    if not script_path.is_file():
        raise SpectralPipelineError(f"consumer script not found: {script_path}")
    model_id = str(options.get("model_id", "crv13_mcelroy45_r494_integrated_research_candidate"))
    temperature_policy = str(options.get("temperature_policy", "continuous_upsilon_logte_v1"))
    eedf_policy = str(options.get("eedf_policy", "auto_strict"))
    min_nm = float(options.get("min_nm", 300.0))
    max_nm = float(options.get("max_nm", 900.0))
    los_m = float(options.get("los_m", 0.05))
    target_tol = float(options.get("target_tolerance", 1.0e-8))
    timeout_s = float(options.get("timeout_s", 300.0))
    arspectwin_src = options.get("arspectwin_src")
    arspectwin_src_path = Path(str(arspectwin_src)) if arspectwin_src else None
    asset_root_path = Path(str(asset_root))
    python_path = Path(str(python_executable))
    cache_requested = bool(options.get("use_cache", True))
    fp_context = _external_fingerprint_context(
        request=request,
        record_index=record_index,
        model_id=model_id,
        temperature_policy=temperature_policy,
        eedf_policy=eedf_policy,
        min_nm=min_nm,
        max_nm=max_nm,
        los_m=los_m,
        target_tol=target_tol,
        script_path=script_path,
        asset_root=asset_root_path,
        python_executable=python_path,
        arspectwin_src=arspectwin_src_path,
    )
    cached_path: Path | None = None
    if cache_dir is not None and cache_requested:
        option_key = fp_context["external_cache_input_sha256"][:24]
        cached_path = cache_dir / "spectral_consumer_cache" / f"{option_key}.json"
        if cached_path.is_file():
            try:
                cached_envelope = _load_json_strict(cached_path)
                if (
                    isinstance(cached_envelope, Mapping)
                    and cached_envelope.get("schema") == CONSUMER_CACHE_SCHEMA
                    and str(cached_envelope.get("schema_version")) == CONSUMER_CACHE_VERSION
                    and cached_envelope.get("fingerprints") == fp_context
                    and isinstance(cached_envelope.get("response"), Mapping)
                ):
                    cached_response = dict(cached_envelope["response"])
                    check = validate_spectral_charge_state_consistency(
                        request, cached_response, record_index=record_index, rel_tol=rel_tol
                    )
                    if check["ok"]:
                        return {
                            "response": cached_response,
                            "cache_hit": True,
                            "cache_path": cached_path,
                            "fingerprints": fp_context,
                            "cache_envelope_validated": True,
                        }
            except Exception:  # noqa: BLE001 - corrupt/stale cache is regenerated
                pass
    temp_path: Path | None = None
    try:
        fd, tmp_out = tempfile.mkstemp(prefix="pvd_spectrum_", suffix=".json")
        os.close(fd)
        temp_path = Path(tmp_out)
        cmd = [
            str(python_executable),
            str(script_path),
            "--request", str(request_path),
            "--out", str(temp_path),
            "--asset-root", str(asset_root),
            "--model-id", model_id,
            "--record-index", str(record_index),
            "--temperature-policy", temperature_policy,
            "--eedf-policy", eedf_policy,
            "--min-nm", str(min_nm),
            "--max-nm", str(max_nm),
            "--los-m", str(los_m),
            "--target-tolerance", str(target_tol),
        ]
        if arspectwin_src:
            cmd.extend(["--arspectwin-src", str(arspectwin_src)])
        try:
            completed = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=timeout_s,
                check=False,
            )
        except Exception as exc:  # noqa: BLE001
            raise SpectralPipelineError(f"external consumer launch failed: {exc}") from exc
        if completed.returncode != 0:
            tail = (completed.stderr or completed.stdout or "")[-1200:]
            raise SpectralPipelineError(
                f"external consumer failed for record {record_index} "
                f"({record.get('zone_id')} t={record.get('time_s')}): exit={completed.returncode}: {tail}"
            )
        if not temp_path.is_file():
            raise SpectralPipelineError(f"external consumer did not write output file {temp_path}")
        if temp_path.stat().st_size == 0:
            raise SpectralPipelineError("external consumer wrote an empty output file")
        payload = _load_json_strict(temp_path)
        if not isinstance(payload, Mapping):
            raise SpectralPipelineError("external consumer output must be a JSON object")
        return {
            "response": dict(payload),
            "cache_hit": False,
            "cache_path": cached_path,
            "fingerprints": fp_context,
            "cache_envelope_validated": False,
        }
    finally:
        if temp_path is not None:
            try:
                temp_path.unlink()
            except OSError:
                pass


def _transition_aggregate(
    response_lines: Sequence[Mapping[str, Any]],
    *,
    record_index: int,
) -> dict[str, tuple[str, float, float]]:
    """Return transition_id -> (species, wavelength_nm, radiance)."""
    result: dict[str, tuple[str, float, float]] = {}
    for line in response_lines:
        tid = str(line["transition_id"])
        species = str(line["species"])
        wavelength = float(line["wavelength_nm"])
        radiance = float(line["radiance_W_m2_sr"])
        if tid in result:
            raise SpectralPipelineError(f"duplicate transition_id {tid!r} in record {record_index}")
        result[tid] = (species, wavelength, radiance)
    return result


def _trapezoid_weights(times_s: Sequence[float]) -> list[float]:
    n = len(times_s)
    if n <= 1:
        return [0.0] * n
    weights = [0.0] * n
    for index in range(n - 1):
        dt = float(times_s[index + 1]) - float(times_s[index])
        if dt <= 0.0:
            raise SpectralPipelineError("selected time grid must be strictly increasing")
        weights[index] += 0.5 * dt
        weights[index + 1] += 0.5 * dt
    return weights


def _aggregate_spectra(
    state: PlasmaState,
    selected_entries: Sequence[Mapping[str, Any]],
    zone_weights_raw: Mapping[str, float],
) -> dict[str, Any]:
    selected_time_indices = sorted({int(item["time_index"]) for item in selected_entries})
    selected_zone_ids = [zone.id for zone in state.zones if any(item["zone_id"] == zone.id for item in selected_entries)]
    times_s = [float(state.time_s[index]) for index in selected_time_indices]
    n_times = len(times_s)
    steady = n_times == 1
    if not steady:
        span_s = times_s[-1] - times_s[0]
        trapezoid_w = _trapezoid_weights(times_s)
    else:
        span_s = None
        trapezoid_w = [0.0]
    periodicity_resolution = resolve_state_periodicity(state, selected_time_indices)
    complete_period = bool(periodicity_resolution["complete_period"])
    period_s = periodicity_resolution["period_s"]
    periodicity_metadata = periodicity_resolution.get("metadata")
    periodicity_info = {
        key: value
        for key, value in periodicity_resolution.items()
        if key != "metadata"
    }
    periodicity_info["metadata_schema"] = (
        periodicity_metadata.get("schema") if isinstance(periodicity_metadata, Mapping) else None
    )
    periodicity_info["metadata_schema_version"] = (
        periodicity_metadata.get("schema_version")
        if isinstance(periodicity_metadata, Mapping)
        else None
    )

    if not selected_zone_ids:
        raise SpectralPipelineError("no zones selected for spectral aggregation")
    raw_weights = {zone_id: float(zone_weights_raw[zone_id]) for zone_id in selected_zone_ids}
    weight_sum = sum(raw_weights.values())
    if not math.isfinite(weight_sum) or weight_sum <= 0.0 or any(v <= 0.0 for v in raw_weights.values()):
        raise SpectralPipelineError("zone weights must be finite and strictly positive")
    normalized_weights = {zone_id: raw_weights[zone_id] / weight_sum for zone_id in selected_zone_ids}

    # zone_id -> transition_id -> {'species','wavelength_nm','values': [per selected time]}
    zone_transitions: dict[str, dict[str, dict[str, Any]]] = {}
    zone_time_matrix: dict[str, dict[int, dict[str, tuple[str, float, float]]]] = {}
    for zone_id in selected_zone_ids:
        zone_time_matrix[zone_id] = {}
    for entry in selected_entries:
        t_index = int(entry["time_index"])
        zone_id = str(entry["zone_id"])
        zone_time_matrix[zone_id][t_index] = _transition_aggregate(
            entry["response"]["lines"], record_index=int(entry["record_index"])
        )
    for zone_id in selected_zone_ids:
        union: dict[str, tuple[str, float]] = {}
        for t_index in selected_time_indices:
            for tid, (species, wavelength, _radiance) in zone_time_matrix[zone_id].get(t_index, {}).items():
                if tid in union:
                    old_species, old_wl = union[tid]
                    if old_species != species or not math.isclose(old_wl, wavelength, rel_tol=1.0e-9, abs_tol=1.0e-9):
                        raise SpectralPipelineError(
                            f"inconsistent transition metadata for {tid!r} in zone {zone_id}"
                        )
                else:
                    union[tid] = (species, wavelength)
        transitions: dict[str, dict[str, Any]] = {}
        for tid in sorted(union, key=lambda key: (union[key][1], key)):
            species, wavelength = union[tid]
            values = [
                float(zone_time_matrix[zone_id].get(t_index, {}).get(tid, (species, wavelength, 0.0))[2])
                for t_index in selected_time_indices
            ]
            transitions[tid] = {
                "transition_id": tid,
                "species": species,
                "wavelength_nm": float(wavelength),
                "values": values,
            }
        zone_transitions[zone_id] = transitions

    # Spatial-weighted transitions (normalized zone weights -> weighted average radiance).
    spatial_union: dict[str, tuple[str, float]] = {}
    for zone_id in selected_zone_ids:
        for tid, entry in zone_transitions[zone_id].items():
            species = str(entry["species"])
            wavelength = float(entry["wavelength_nm"])
            if tid in spatial_union:
                old_species, old_wavelength = spatial_union[tid]
                if old_species != species or not math.isclose(
                    old_wavelength, wavelength, rel_tol=1.0e-9, abs_tol=1.0e-9
                ):
                    raise SpectralPipelineError(
                        f"inconsistent transition metadata for {tid!r} across zones; "
                        f"cannot build spatial-weighted spectrum"
                    )
            else:
                spatial_union[tid] = (species, wavelength)
    spatial_transitions: dict[str, dict[str, Any]] = {}
    for tid in sorted(spatial_union, key=lambda key: (spatial_union[key][1], key)):
        species, wavelength = spatial_union[tid]
        values = [
            0.0 for _ in selected_time_indices
        ]
        for zone_id in selected_zone_ids:
            entry = zone_transitions[zone_id].get(tid)
            if entry is None:
                continue
            weight = normalized_weights[zone_id]
            for pos in range(n_times):
                values[pos] += weight * float(entry["values"][pos])
        spatial_transitions[tid] = {
            "transition_id": tid,
            "species": species,
            "wavelength_nm": float(wavelength),
            "values": values,
        }

    def _integrate(entry_transitions: Mapping[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        for tid, entry in entry_transitions.items():
            values = [float(v) for v in entry["values"]]
            if steady:
                integrated = None
                time_averaged = values[0]
            else:
                integral = float(sum(trapezoid_w[pos] * values[pos] for pos in range(n_times)))
                integrated = integral
                time_averaged = integral / span_s if span_s and span_s > 0.0 else None
            out[tid] = {
                "transition_id": tid,
                "species": entry["species"],
                "wavelength_nm": float(entry["wavelength_nm"]),
                "integrated_radiance_J_m2_sr": integrated,
                "time_averaged_radiance_W_m2_sr": time_averaged,
            }
        return out

    zone_integrated = {zone_id: _integrate(zone_transitions[zone_id]) for zone_id in selected_zone_ids}
    spatial_integrated = _integrate(spatial_transitions)

    def _top(integrated_map: Mapping[str, dict[str, Any]], n: int = 12) -> list[dict[str, Any]]:
        ranked = sorted(
            integrated_map.values(),
            key=lambda item: (-(float(item["time_averaged_radiance_W_m2_sr"] or 0.0)), item["transition_id"]),
        )
        return [dict(item) for item in ranked[:n]]

    return {
        "zone_weights_raw": raw_weights,
        "zone_weights_normalized": normalized_weights,
        "times_s": times_s,
        "selected_time_indices": selected_time_indices,
        "selected_zone_ids": selected_zone_ids,
        "steady": steady,
        "integration_method": "trapezoidal" if not steady else "not_applicable_steady_state",
        "integration_span_s": float(span_s) if span_s is not None else None,
        "period_s": period_s,
        "complete_period": complete_period,
        "periodicity": periodicity_info,
        "time_resolved": {
            "zones": {
                zone_id: {
                    "times_s": list(times_s),
                    "transitions": list(zone_transitions[zone_id].values()),
                }
                for zone_id in selected_zone_ids
            },
            "spatial_weighted": {
                "times_s": list(times_s),
                "weights": dict(normalized_weights),
                "transitions": list(spatial_transitions.values()),
            },
        },
        "pulse_integrated": {
            "applicable": bool(complete_period),
            "reason": (
                None
                if complete_period
                else (
                    "complete_period_required: selected samples are not an explicitly declared, "
                    "converged complete period covering the full time grid"
                )
            ),
            "steady_time_averaged_available": bool(steady),
            "zones": {
                zone_id: {"transitions": list(zone_integrated[zone_id].values())}
                for zone_id in selected_zone_ids
            },
            "spatial_weighted": {"transitions": list(spatial_integrated.values())},
        },
        "top_integrated_lines": {
            "zones": {zone_id: _top(zone_integrated[zone_id]) for zone_id in selected_zone_ids},
            "spatial_weighted": _top(spatial_integrated),
        },
    }


def _write_spectra_csvs(output_dir: Path, aggregation: Mapping[str, Any]) -> dict[str, str]:
    artifacts: dict[str, str] = {}
    time_resolved_path = output_dir / "time_resolved_spectra.csv"
    with time_resolved_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["zone_id", "time_s", "transition_id", "species", "wavelength_nm", "radiance_W_m2_sr"])
        times_s = aggregation["time_resolved"]["zones"][aggregation["selected_zone_ids"][0]]["times_s"]
        for zone_id in aggregation["selected_zone_ids"]:
            for entry in aggregation["time_resolved"]["zones"][zone_id]["transitions"]:
                for pos, radiance in enumerate(entry["values"]):
                    writer.writerow([
                        zone_id,
                        repr(float(times_s[pos])),
                        entry["transition_id"],
                        entry["species"],
                        repr(float(entry["wavelength_nm"])),
                        repr(float(radiance)),
                    ])
    artifacts["time_resolved_spectra_csv"] = time_resolved_path.name

    spatial_tr_path = output_dir / "spatial_weighted_time_resolved_spectra.csv"
    with spatial_tr_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["time_s", "transition_id", "species", "wavelength_nm", "weighted_radiance_W_m2_sr"])
        times_s = aggregation["time_resolved"]["spatial_weighted"]["times_s"]
        for entry in aggregation["time_resolved"]["spatial_weighted"]["transitions"]:
            for pos, radiance in enumerate(entry["values"]):
                writer.writerow([
                    repr(float(times_s[pos])),
                    entry["transition_id"],
                    entry["species"],
                    repr(float(entry["wavelength_nm"])),
                    repr(float(radiance)),
                ])
    artifacts["spatial_weighted_time_resolved_csv"] = spatial_tr_path.name

    pulse_path = output_dir / "pulse_integrated_spectra.csv"
    with pulse_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow([
            "zone_id",
            "transition_id",
            "species",
            "wavelength_nm",
            "integrated_radiance_J_m2_sr",
            "time_averaged_radiance_W_m2_sr",
        ])
        for zone_id in aggregation["selected_zone_ids"]:
            for entry in aggregation["pulse_integrated"]["zones"][zone_id]["transitions"]:
                writer.writerow([
                    zone_id,
                    entry["transition_id"],
                    entry["species"],
                    repr(float(entry["wavelength_nm"])),
                    "" if entry["integrated_radiance_J_m2_sr"] is None else repr(float(entry["integrated_radiance_J_m2_sr"])),
                    repr(float(entry["time_averaged_radiance_W_m2_sr"])),
                ])
    artifacts["pulse_integrated_spectra_csv"] = pulse_path.name

    spatial_pulse_path = output_dir / "spatial_weighted_pulse_integrated_spectra.csv"
    with spatial_pulse_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow([
            "transition_id",
            "species",
            "wavelength_nm",
            "integrated_radiance_J_m2_sr",
            "time_averaged_radiance_W_m2_sr",
        ])
        for entry in aggregation["pulse_integrated"]["spatial_weighted"]["transitions"]:
            writer.writerow([
                entry["transition_id"],
                entry["species"],
                repr(float(entry["wavelength_nm"])),
                "" if entry["integrated_radiance_J_m2_sr"] is None else repr(float(entry["integrated_radiance_J_m2_sr"])),
                repr(float(entry["time_averaged_radiance_W_m2_sr"])),
            ])
    artifacts["spatial_weighted_pulse_integrated_csv"] = spatial_pulse_path.name
    return artifacts


def _aggregation_for_result(aggregation: Mapping[str, Any], *, include_transitions: bool) -> dict[str, Any]:
    def _strip_list(entries: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
        stripped: list[dict[str, Any]] = []
        for entry in entries:
            item = dict(entry)
            item.pop("values", None)
            stripped.append(item)
        return stripped

    result: dict[str, Any] = {
        "zone_weights_raw": dict(aggregation["zone_weights_raw"]),
        "zone_weights_normalized": dict(aggregation["zone_weights_normalized"]),
        "times_s": list(aggregation["times_s"]),
        "selected_time_indices": list(aggregation["selected_time_indices"]),
        "selected_zone_ids": list(aggregation["selected_zone_ids"]),
        "steady": bool(aggregation["steady"]),
        "integration_method": aggregation["integration_method"],
        "integration_span_s": aggregation["integration_span_s"],
        "period_s": aggregation["period_s"],
        "complete_period": bool(aggregation["complete_period"]),
        "periodicity": json.loads(json.dumps(aggregation.get("periodicity", {}), allow_nan=False)),
        "top_integrated_lines": json.loads(json.dumps(aggregation["top_integrated_lines"], allow_nan=False)),
        "time_resolved": {
            "zones": {
                zone_id: {
                    "times_s": list(zone["times_s"]),
                    "transition_count": len(zone["transitions"]),
                    "transitions": (
                        json.loads(json.dumps(list(zone["transitions"]), allow_nan=False))
                        if include_transitions
                        else None
                    ),
                }
                for zone_id, zone in aggregation["time_resolved"]["zones"].items()
            },
            "spatial_weighted": {
                "times_s": list(aggregation["time_resolved"]["spatial_weighted"]["times_s"]),
                "weights": dict(aggregation["time_resolved"]["spatial_weighted"]["weights"]),
                "transition_count": len(aggregation["time_resolved"]["spatial_weighted"]["transitions"]),
                "transitions": (
                    json.loads(
                        json.dumps(list(aggregation["time_resolved"]["spatial_weighted"]["transitions"]), allow_nan=False)
                    )
                    if include_transitions
                    else None
                ),
            },
        },
        "pulse_integrated": {
            "applicable": bool(aggregation["pulse_integrated"].get("applicable", False)),
            "reason": aggregation["pulse_integrated"].get("reason"),
            "steady_time_averaged_available": bool(
                aggregation["pulse_integrated"].get("steady_time_averaged_available", False)
            ),
            "zones": {
                zone_id: {
                    "transition_count": len(zone["transitions"]),
                    "transitions": (
                        json.loads(json.dumps(list(zone["transitions"]), allow_nan=False))
                        if include_transitions
                        else None
                    ),
                }
                for zone_id, zone in aggregation["pulse_integrated"]["zones"].items()
            },
            "spatial_weighted": {
                "transition_count": len(aggregation["pulse_integrated"]["spatial_weighted"]["transitions"]),
                "transitions": (
                    json.loads(
                        json.dumps(
                            list(aggregation["pulse_integrated"]["spatial_weighted"]["transitions"]), allow_nan=False
                        )
                    )
                    if include_transitions
                    else None
                ),
            },
        },
        "transitions_included_in_result_json": bool(include_transitions),
    }
    return result


def _select_records(
    state: PlasmaState,
    request: Mapping[str, Any],
    *,
    time_indices: Sequence[int] | None,
    zone_ids: Sequence[str] | None,
) -> list[tuple[int, int, int]]:
    """Return selected (time_index, zone_index, record_index) triples."""
    if len(request["records"]) != state.n_times * state.n_zones:
        raise SpectralPipelineError("ArSpec request record count does not match state time/zone grid")
    if time_indices is None:
        time_list = list(range(state.n_times))
    else:
        if isinstance(time_indices, (str, bytes, Mapping)) or not isinstance(time_indices, Sequence):
            raise SpectralPipelineError("time_indices must be a sequence of integers")
        time_list = []
        for value in time_indices:
            if isinstance(value, bool) or not isinstance(value, numbers.Integral):
                raise SpectralPipelineError(
                    f"time_indices must contain only integers, got {value!r} ({type(value).__name__})"
                )
            time_list.append(int(value))
    if len(set(time_list)) != len(time_list):
        raise SpectralPipelineError("time_indices contains duplicates")
    for index in time_list:
        if index < 0 or index >= state.n_times:
            raise SpectralPipelineError(f"time index {index} out of range [0, {state.n_times - 1}]")
    zone_set = set(state.zone_ids) if zone_ids is None else set(str(z) for z in zone_ids)
    unknown_zones = sorted(zone_set - set(state.zone_ids))
    if unknown_zones:
        raise SpectralPipelineError(f"unknown zone_ids {unknown_zones}; available {list(state.zone_ids)}")
    selected: list[tuple[int, int, int]] = []
    record_index = 0
    for t_index in range(state.n_times):
        for z_index, zone in enumerate(state.zones):
            record = request["records"][record_index]
            if (
                abs(float(record["time_s"]) - float(state.time_s[t_index])) <= 1.0e-12 * max(1.0, abs(float(state.time_s[t_index])))
                and record["zone_id"] == zone.id
            ):
                if t_index in time_list and zone.id in zone_set:
                    selected.append((t_index, z_index, record_index))
            else:
                raise SpectralPipelineError("ArSpec request records are not in (time major, zone minor) order")
            record_index += 1
    if not selected:
        raise SpectralPipelineError("selection produced zero (time, zone) records")
    return selected


def run_spectral_pipeline(
    state: PlasmaState | str | Path,
    *,
    backend: str = "contract_test",
    backend_config: Mapping[str, Any] | None = None,
    request_id: str | None = None,
    created_utc: str | None = None,
    request_path: str | Path | None = None,
    time_indices: Sequence[int] | None = None,
    zone_ids: Sequence[str] | None = None,
    zone_weights: Mapping[str, float] | None = None,
    output_dir: str | Path | None = None,
    include_transitions: bool = True,
    rel_tol: float = 1.0e-6,
    write_csv: bool = True,
) -> dict[str, Any]:
    """Run multi-timepoint/dual-zone spectra through a selected backend and aggregate."""
    if backend not in SUPPORTED_BACKENDS:
        raise SpectralPipelineError(f"unsupported spectral backend {backend!r}; expected one of {SUPPORTED_BACKENDS}")
    options = dict(backend_config or {})
    if isinstance(state, (str, Path)):
        resolved_state = load_plasma_state(state)
    elif isinstance(state, PlasmaState):
        resolved_state = state
    else:
        raise SpectralPipelineError("state must be a PlasmaState or a path to plasma_state.json")
    resolved_state.validate()

    if request_path is not None:
        request = load_arspec_cr_request(request_path)
        if str(request.get("schema_version")) != "0.2.0":
            raise SpectralPipelineError(
                "spectral pipeline request_path requires arspec_cr_request schema_version 0.2.0 "
                f"for deterministic request identity, got {request.get('schema_version')!r}"
            )
        if request_id is not None and str(request_id) != str(request["request_id"]):
            raise SpectralPipelineError(
                f"request_id {request_id!r} does not match loaded request_path request_id "
                f"{request['request_id']!r}"
            )
        if created_utc is not None and str(created_utc) != str(request.get("created_utc")):
            raise SpectralPipelineError(
                f"created_utc {created_utc!r} does not match loaded request_path created_utc "
                f"{request.get('created_utc')!r}"
            )
        expected_request = build_arspec_cr_request(
            resolved_state,
            request_id=str(request["request_id"]),
            created_utc=str(request.get("created_utc")),
            schema_version="0.2.0",
        )
        if expected_request["records"] != request["records"]:
            raise SpectralPipelineError(
                "request_path records do not match the supplied PlasmaState; refusing to reuse "
                "spectra for a different state"
            )
        if expected_request["request_content_sha256"] != request.get("request_content_sha256"):
            raise SpectralPipelineError(
                "request_path content/identity hash does not match the v0.2 request rebuilt from the "
                "supplied PlasmaState; metadata or producer content differs"
            )
        request_id = str(request["request_id"])
    else:
        if request_id is None:
            request_id = f"phase16b-spectral-{backend}-{resolved_state.state_id}"
        request = build_arspec_cr_request(
            resolved_state, request_id=request_id, created_utc=created_utc, schema_version="0.2.0"
        )
    validate_arspec_cr_request(request)

    selected = _select_records(resolved_state, request, time_indices=time_indices, zone_ids=zone_ids)
    selected_zone_ids = sorted({resolved_state.zones[z_index].id for _, z_index, _ in selected}, key=resolved_state.zone_ids.index)
    if zone_weights is None:
        raw_weights = {zone_id: 1.0 for zone_id in selected_zone_ids}
        weights_source = "equal_weights_default"
    else:
        raw_weights = {}
        for zone_id in selected_zone_ids:
            if zone_id not in zone_weights:
                raise SpectralPipelineError(f"zone_weights missing selected zone {zone_id!r}")
            raw_weights[zone_id] = float(zone_weights[zone_id])
        weights_source = "explicit_zone_weights"

    output_path = Path(output_dir) if output_dir is not None else None
    if output_path is not None:
        output_path.mkdir(parents=True, exist_ok=True)
        records_dir = output_path / "records"
        records_dir.mkdir(parents=True, exist_ok=True)
        request_path = output_path / "arspec_request.json"
    else:
        records_dir = None
        scratch = Path(tempfile.mkdtemp(prefix="pvd_spectral_pipeline_"))
        request_path = scratch / "arspec_request.json"
    write_arspec_cr_request(request, request_path)

    consumer_cache_dir: Path | None = None
    if backend == "external_consumer":
        if options.get("cache_dir") is not None:
            consumer_cache_dir = Path(str(options["cache_dir"]))
        elif output_path is not None:
            consumer_cache_dir = output_path / "consumer_cache"
    precomputed_index: dict[tuple[str, str, int], tuple[Path, dict[str, Any]]] | None = None
    if backend == "precomputed":
        paths_raw = options.get("response_paths")
        if paths_raw is None:
            response_dir = options.get("response_dir")
            if response_dir is None:
                raise SpectralPipelineError("precomputed backend requires response_paths or response_dir")
            paths_raw = sorted(Path(str(response_dir)).rglob("*.json"))
        paths = [Path(str(p)) for p in paths_raw]
        if not paths:
            raise SpectralPipelineError("precomputed backend found no response JSON files")
        precomputed_index = _precomputed_index(paths)

    selected_entries: list[dict[str, Any]] = []
    validation_records: list[dict[str, Any]] = []
    for time_index, zone_index, record_index in selected:
        record = request["records"][record_index]
        zone_id = str(record["zone_id"])
        time_s = float(record["time_s"])
        response_source = "generated"
        response_path_used: Path | None = None
        external_outcome: dict[str, Any] | None = None
        if backend == "contract_test":
            response = _build_contract_test_response(request, record_index, options)
            response_source = "contract_test_synthetic"
        elif backend == "precomputed":
            assert precomputed_index is not None
            key = (str(request["request_id"]), str(request["request_content_sha256"]), int(record_index))
            found = precomputed_index.get(key)
            if found is None:
                raise SpectralPipelineError(
                    f"precomputed backend missing response for request_id={request['request_id']!r} "
                    f"request_content_sha256={request['request_content_sha256']!r} record_index={record_index}"
                )
            response_path_used, response = found
            response_source = str(response_path_used)
        else:
            external_outcome = _run_external_consumer(
                request,
                request_path,
                record_index,
                record,
                options,
                cache_dir=consumer_cache_dir,
                rel_tol=rel_tol,
            )
            response = dict(external_outcome["response"])
            response_source = (
                "external_consumer_cache_validated"
                if external_outcome.get("cache_hit")
                else "external_consumer_script"
            )

        validation = validate_spectral_charge_state_consistency(
            request, response, record_index=record_index, rel_tol=rel_tol
        )
        if not validation["ok"]:
            raise SpectralPipelineError(
                f"spectral response for record {record_index} (zone={zone_id}, time_s={time_s}) "
                f"failed validation: {validation['failures']}"
            )
        if external_outcome is not None:
            fingerprint_failures = _verify_external_response_fingerprints(
                request,
                response,
                options,
                script_path=Path(str(options.get("consumer_script") or DEFAULT_CONSUMER_SCRIPT)),
                asset_root=Path(str(options["asset_root"])),
                fp_context=external_outcome["fingerprints"],
            )
            if fingerprint_failures:
                raise SpectralPipelineError(
                    f"external consumer response for record {record_index} failed content/config "
                    f"fingerprint verification: {fingerprint_failures}"
                )
            if (
                external_outcome.get("cache_path") is not None
                and not external_outcome.get("cache_hit")
            ):
                _write_consumer_cache(
                    Path(external_outcome["cache_path"]),
                    external_outcome["fingerprints"],
                    response,
                )
        response_file_rel: str | None = None
        if records_dir is not None and backend != "external_consumer":
            response_path = records_dir / f"record_{record_index:04d}_{zone_id}.json"
            _write_json_strict(response_path, response)
            response_file_rel = str(response_path.relative_to(output_path)) if output_path is not None else None
        elif records_dir is not None and backend == "external_consumer":
            response_path = records_dir / f"record_{record_index:04d}_{zone_id}.json"
            _write_json_strict(response_path, response)
            response_file_rel = str(response_path.relative_to(output_path)) if output_path is not None else None
        selected_entries.append(
            {
                "time_index": time_index,
                "zone_index": zone_index,
                "zone_id": zone_id,
                "time_s": time_s,
                "record_index": record_index,
                "response": response,
                "validation": validation,
                "response_source": response_source,
            }
        )
        validation_records.append(
            {
                "record_index": record_index,
                "time_index": time_index,
                "time_s": time_s,
                "zone_id": zone_id,
                "response_source": response_source,
                "response_file": response_file_rel,
                "validation_ok": bool(validation["ok"]),
                "validation_failures": list(validation["failures"]),
                "schema_version": validation["schema_version"],
                "request_content_sha256": validation.get("request_content_sha256"),
                "species_totals_m3": validation["species_totals_m3"],
                "input_targets_m3": validation["input_targets_m3"],
                "electron_density_m3": validation["electron_density_m3"],
                "charge_density_m3": validation["charge_density_m3"],
                "ar_charge_density_m3": validation["ar_charge_density_m3"],
                "background_ion_densities_m3": validation["background_ion_densities_m3"],
                "background_ion_charge_density_m3": validation["background_ion_charge_density_m3"],
                "charge_neutrality_relative_error": validation["charge_neutrality_relative_error"],
                "constraint_residuals": validation["constraint_residuals"],
                "equilibrium_residuals": validation["equilibrium_residuals"],
                "replaced_equilibrium_equations": validation["replaced_equilibrium_equations"],
                "data_version": validation["data_version"],
                "applicability": validation["applicability"],
                "solver_acceptance": validation["solver_acceptance"],
                "eedf_protocol": validation.get("eedf_protocol", {}),
                "fingerprints": validation.get("fingerprints", {}),
                "computed_acceptance_flags": dict(
                    validation.get("computed_acceptance_flags") or {}
                ),
                "response_identity_flags": {
                    "ar_star_is_spectroscopic_level": response.get(
                        "ar_star_is_spectroscopic_level"
                    ),
                    "metal_cr_included": response.get("metal_cr_included"),
                    "background_spectral_species_included": response.get(
                        "background_spectral_species_included"
                    ),
                },
                "validity_domain_declared": isinstance(
                    (validation.get("applicability") or {}).get("validity_domain"), Mapping
                ),
                "external_consumer_cache_hit": bool(
                    external_outcome.get("cache_hit") if external_outcome is not None else False
                ),
                "line_count": response.get("line_count"),
                "line_counts_by_species": response.get("line_counts_by_species"),
                "key_lines": response.get("key_lines"),
                "contract_test_backend": bool(response.get("contract_test_backend", False)),
                "physical_spectrum": bool(response.get("physical_spectrum", not response.get("contract_test_backend", False))),
            }
        )

    if output_path is None:
        shutil.rmtree(scratch, ignore_errors=True)

    aggregation_full = _aggregate_spectra(resolved_state, selected_entries, raw_weights)
    artifacts: dict[str, str] = {}
    if output_path is not None:
        artifacts["request_json"] = "arspec_request.json"
        artifacts["records_dir"] = "records"
        if write_csv:
            artifacts.update(_write_spectra_csvs(output_path, aggregation_full))

    max_neutrality = max(float(item["charge_neutrality_relative_error"]) for item in validation_records)
    max_constraint_rel = 0.0
    max_eq_norm = 0.0
    for record in validation_records:
        for value in (record["constraint_residuals"].get("relative_by_species") or {}).values():
            max_constraint_rel = max(max_constraint_rel, float(value))
        max_eq_norm = max(
            max_eq_norm,
            float(record["equilibrium_residuals"].get("nonconstraint_normalized") or 0.0),
        )
    backend_origin = {
        "contract_test": "contract_test_synthetic_not_physical",
        "precomputed": "precomputed_response_files_validate_on_load",
        "external_consumer": "local_arspec_fixed_state_spectrum_simulation_assumption_only",
    }[backend]
    physical_flags = [bool(record["physical_spectrum"]) for record in validation_records]
    contract_flags = [bool(record["contract_test_backend"]) for record in validation_records]
    physical_spectrum_all = bool(physical_flags) and all(physical_flags)
    physical_spectrum_any = any(physical_flags)
    record_flags = [
        record.get("computed_acceptance_flags")
        if isinstance(record.get("computed_acceptance_flags"), Mapping)
        else {}
        for record in validation_records
    ]

    def _all_records_flag(key: str) -> bool:
        return bool(validation_records) and all(flags.get(key) is True for flags in record_flags)

    request_identity_all_match = _all_records_flag("request_identity_ok")
    constraint_distinguished_all = bool(validation_records) and all(
        flags.get("replaced_row_source_sink_distinguished_ok") is True
        and flags.get("constraint_residual_ok") is True
        and flags.get("equilibrium_rows_residual_ok") is True
        for flags in record_flags
    )
    ar_star_not_spectroscopic_all = bool(validation_records) and all(
        isinstance(record.get("response_identity_flags"), Mapping)
        and record["response_identity_flags"].get("ar_star_is_spectroscopic_level") is False
        and record.get("validation_ok") is True
        and (record.get("computed_acceptance_flags") or {}).get("request_identity_ok") is True
        for record in validation_records
    )
    metal_cr_included_any = not all(
        isinstance(record.get("response_identity_flags"), Mapping)
        and record["response_identity_flags"].get("metal_cr_included") is False
        for record in validation_records
    ) if validation_records else True
    background_ledger_preserved_all = bool(validation_records) and all(
        isinstance(record.get("response_identity_flags"), Mapping)
        and record["response_identity_flags"].get("background_spectral_species_included") is False
        and (record.get("computed_acceptance_flags") or {}).get("charge_ledger_complete_ok")
        is True
        and record.get("validation_ok") is True
        for record in validation_records
    )
    validity_domain_declared_records = sum(
        1 for record in validation_records if bool(record.get("validity_domain_declared"))
    )

    result: dict[str, Any] = {
        "schema": PIPELINE_SCHEMA,
        "version": PIPELINE_VERSION,
        "request_id": request["request_id"],
        "request_content_sha256": request["request_content_sha256"],
        "request_schema_version": request["schema_version"],
        "source_state": {
            "state_id": resolved_state.state_id,
            "schema_version": resolved_state.schema_version,
            "mode": resolved_state.mode,
            "n_times": resolved_state.n_times,
            "n_zones": resolved_state.n_zones,
            "zone_ids": list(resolved_state.zone_ids),
            "state_applicability_status": resolved_state.applicability.get("status"),
            "device_validation_eligible": bool(
                (resolved_state.applicability.get("model_capability") or {}).get(
                    "device_validation_eligible", False
                )
                if isinstance(resolved_state.applicability.get("model_capability"), Mapping)
                else False
            ),
        },
        "backend": {
            "name": backend,
            "spectral_origin": backend_origin,
            "contract_test": bool(contract_flags) and all(contract_flags),
            "contract_test_any_record": any(contract_flags),
            "physical_spectrum": physical_spectrum_all,
            "physical_spectrum_any_record": physical_spectrum_any,
            "experimental_validation": False,
            "notes": {
                "contract_test": "Synthetic contract-test spectra, not a physical ArSpecTwin calculation.",
                "precomputed": "Precomputed response files validated against exact request identity and record index.",
                "external_consumer": "Standalone read-only ArSpecTwin consumer run via subprocess; simulation assumption only.",
            }[backend],
            "options": {
                key: value
                for key, value in options.items()
                if key
                not in {
                    "python_executable",
                    "asset_root",
                    "consumer_script",
                    "arspectwin_src",
                }
            },
        },
        "selection": {
            "selected_time_indices": [int(i) for i in aggregation_full["selected_time_indices"]],
            "selected_times_s": [float(t) for t in aggregation_full["times_s"]],
            "selected_zone_ids": selected_zone_ids,
            "n_records_requested": len(selected_entries),
            "zone_weights_source": weights_source,
            "zone_weights_normalized": dict(aggregation_full["zone_weights_normalized"]),
        },
        "records": validation_records,
        "aggregation": _aggregation_for_result(aggregation_full, include_transitions=include_transitions),
        "periodicity": json.loads(
            json.dumps(aggregation_full.get("periodicity", {}), allow_nan=False)
        ),
        "fingerprints": {
            "schema": PIPELINE_FINGERPRINT_SCHEMA,
            "record_fingerprints_present": all(
                bool(record["fingerprints"]) for record in validation_records
            ),
            "record_fingerprints_schemas": sorted(
                {
                    str(record["fingerprints"].get("schema"))
                    for record in validation_records
                    if isinstance(record["fingerprints"], Mapping) and record["fingerprints"].get("schema")
                }
            ),
        },
        "validation": {
            "all_records_ok": all(record["validation_ok"] for record in validation_records),
            "n_records": len(validation_records),
            "n_failed": sum(1 for record in validation_records if not record["validation_ok"]),
            "max_charge_neutrality_relative_error": float(max_neutrality),
            "max_constraint_relative_error": float(max_constraint_rel),
            "max_equilibrium_normalized_residual": float(max_eq_norm),
            "request_identity_all_match": request_identity_all_match,
            "data_version_all_present": all(bool(record["data_version"]) for record in validation_records),
            "data_version_all_ok": _all_records_flag("data_version_ok"),
            "applicability_all_present": all(bool(record["applicability"]) for record in validation_records),
            "applicability_domain_all_ok": _all_records_flag("applicability_domain_ok"),
            "applicability_validity_domain_declared_records": validity_domain_declared_records,
            "applicability_validity_domain_not_declared_records": len(validation_records)
            - validity_domain_declared_records,
            "constraint_vs_external_source_sink_distinguished": constraint_distinguished_all,
            "effective_ar_star_not_mapped_to_spectroscopic_level": ar_star_not_spectroscopic_all,
            "metal_cr_included": bool(metal_cr_included_any),
            "background_ions_ledger_preserved": background_ledger_preserved_all,
            "eedf_protocol_records": sum(
                1 for record in validation_records if record.get("eedf_protocol")
            ),
            "fingerprints_verified_records": sum(
                1 for record in validation_records if record.get("fingerprints")
            ),
            "complete_period": bool(aggregation_full["complete_period"]),
            "periodicity_reasons": list(aggregation_full.get("periodicity", {}).get("reasons", [])),
        },
        "limitations": [
            "Spectral radiance is a simulation assumption only; no experimental validation and no device validation.",
            "Effective lumped Ar* is never mapped to a real spectroscopic level; Ar III is excluded.",
            "Background ions (Al+/Cu+) are preserved in the charge ledger and true ne only; no metal CR or metal lines.",
            "Pulse integration is trapezoidal over the selected time grid; complete_period=True requires explicit, consistent periodicity metadata and full-grid selection; transients or missing metadata are never labeled complete periods.",
            "Spatial weighting uses normalized specified zone weights (default equal weights), not radiative-transfer line-of-sight physics.",
            "Contract-test backend responses are synthetic protocol tests, not physical ArSpecTwin spectra.",
        ],
        "artifact_paths": artifacts,
        "state_modified": False,
        "arspec_repository_modified": False,
    }
    _assert_finite_payload(result)
    if output_path is not None:
        result_path = output_path / "pipeline_result.json"
        artifacts["pipeline_result_json"] = "pipeline_result.json"
        _write_json_strict(result_path, result)
    return result
