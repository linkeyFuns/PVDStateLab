"""Phase 16C standard spectral cases (WP5).

Runs the four standard condition configurations through the real
PVDPlasmaTwin backends and the time-resolved / zone-integrated /
pulse-integrated spectral pipeline.  Steady DC cases are never relabeled as
complete periods; only states with explicit, consistent periodicity metadata
and full-grid selection produce an applicable pulse integral.
"""

from __future__ import annotations

import json
from pathlib import Path
import time
from typing import Any, Mapping, Sequence

import numpy as np

from pvdplasmatwin.fingerprints import config_fingerprint, sha256_file
from pvdplasmatwin.interop import load_phase16a_handoff, phase16a_handoff_to_plasma_state
from pvdplasmatwin.periodicity import resolve_state_periodicity
from pvdplasmatwin.spectral_pipeline import (
    PIPELINE_SCHEMA,
    PIPELINE_VERSION,
    run_spectral_pipeline,
)
from pvdplasmatwin.state import PLASMA_STATE_SEMANTICS_VERSION
from pvdplasmatwin.state.io import load_plasma_state, save_plasma_state
from pvdplasmatwin.workflows import (
    _resolve_ref,
    load_condition_config,
    load_device_config,
    run_condition_config,
)

STANDARD_CASES_SCHEMA = "pvdplasmatwin_phase16c_standard_cases"
STANDARD_CASES_VERSION = "0.1.0"

_REPO_ROOT = Path(__file__).resolve().parents[2]
_PACKAGE_CONFIG_DIR = Path(__file__).resolve().parent / "data" / "standard_cases"
_DEFAULT_CONFIG_DIR = (
    _PACKAGE_CONFIG_DIR if _PACKAGE_CONFIG_DIR.is_dir() else _REPO_ROOT / "examples" / "configs"
)

STANDARD_CASES: tuple[dict[str, Any], ...] = (
    {
        "case_id": "pure_ar_steady",
        "description": "Pure-Ar steady 0D global discharge (DC, not a periodic complete period)",
        "condition_config": "condition_pure_ar_steady_v0.1.json",
        "zone_weights": {"chamber": 1.0},
        "expected_complete_period": False,
        "discharge_type": "steady_dc",
    },
    {
        "case_id": "ar_al_dcms_mode_b",
        "description": "Ar-Al DCMS mode B single-zone steady discharge (DC, not a periodic complete period)",
        "condition_config": "condition_ar_al_dcms_mode_b_v0.1.json",
        "zone_weights": {"chamber": 1.0},
        "expected_complete_period": False,
        "discharge_type": "steady_dc",
    },
    {
        "case_id": "ar_cu_dcms_mode_b",
        "description": "Ar-Cu DCMS mode B single-zone steady discharge (DC, not a periodic complete period)",
        "condition_config": "condition_ar_cu_dcms_mode_b_v0.1.json",
        "zone_weights": {"chamber": 1.0},
        "expected_complete_period": False,
        "discharge_type": "steady_dc",
    },
    {
        "case_id": "ar_al_hipims_trapezoid",
        "description": "Ar-Al HiPIMS two-zone periodic trapezoidal waveform (complete-period candidate)",
        "condition_config": "condition_ar_al_hipims_trapezoid_v0.1.json",
        "zone_weights": {"IR": 0.25, "bulk": 0.75},
        "expected_complete_period": True,
        "discharge_type": "periodic_pulsed",
    },
)


def get_standard_case(case_id: str) -> dict[str, Any]:
    for entry in STANDARD_CASES:
        if entry["case_id"] == case_id:
            return dict(entry)
    raise ValueError(
        f"unknown standard case {case_id!r}; available {[entry['case_id'] for entry in STANDARD_CASES]}"
    )


def _finite_range(values: Any) -> list[float] | None:
    arr = np.asarray(values, dtype=float)
    if arr.size == 0 or not np.all(np.isfinite(arr)):
        return None
    return [float(np.min(arr)), float(np.max(arr))]


def _pipeline_summary(result: Mapping[str, Any], case_dir: Path | None) -> dict[str, Any]:
    aggregation = result.get("aggregation") or {}
    validation = result.get("validation") or {}
    selection = result.get("selection") or {}
    periodicity = result.get("periodicity") or {}
    pulse = aggregation.get("pulse_integrated") or {}
    time_resolved = aggregation.get("time_resolved") or {}
    backend = result.get("backend") or {}
    files: list[str] = []
    record_count = 0
    if case_dir is not None and case_dir.is_dir():
        for path in sorted(case_dir.rglob("*")):
            if not path.is_file():
                continue
            rel = path.relative_to(case_dir).as_posix()
            if "/records/" in f"/{rel}":
                if rel.startswith("spectra/records/") and rel.endswith(".json"):
                    record_count += 1
                continue
            files.append(rel)
    return {
        "ok": bool(validation.get("all_records_ok")),
        "request_id": result.get("request_id"),
        "request_content_sha256": result.get("request_content_sha256"),
        "backend": {
            "name": backend.get("name"),
            "spectral_origin": backend.get("spectral_origin"),
            "contract_test": backend.get("contract_test"),
            "physical_spectrum": backend.get("physical_spectrum"),
            "experimental_validation": backend.get("experimental_validation"),
        },
        "selection": {
            "selected_time_indices": selection.get("selected_time_indices"),
            "n_records_requested": selection.get("n_records_requested"),
            "selected_zone_ids": selection.get("selected_zone_ids"),
            "zone_weights_normalized": selection.get("zone_weights_normalized"),
            "zone_weights_source": selection.get("zone_weights_source"),
        },
        "validation": {
            "all_records_ok": validation.get("all_records_ok"),
            "n_records": validation.get("n_records"),
            "n_failed": validation.get("n_failed"),
            "max_charge_neutrality_relative_error": validation.get(
                "max_charge_neutrality_relative_error"
            ),
            "max_constraint_relative_error": validation.get("max_constraint_relative_error"),
            "eedf_protocol_records": validation.get("eedf_protocol_records"),
            "fingerprints_verified_records": validation.get("fingerprints_verified_records"),
            "complete_period": validation.get("complete_period"),
            "periodicity_reasons": validation.get("periodicity_reasons"),
            "effective_ar_star_not_mapped_to_spectroscopic_level": validation.get(
                "effective_ar_star_not_mapped_to_spectroscopic_level"
            ),
            "metal_cr_included": validation.get("metal_cr_included"),
            "background_ions_ledger_preserved": validation.get("background_ions_ledger_preserved"),
        },
        "periodicity": {
            "complete_period": aggregation.get("complete_period"),
            "period_s": aggregation.get("period_s"),
            "metadata_present": periodicity.get("metadata_present"),
            "metadata_schema": periodicity.get("metadata_schema"),
            "metadata_schema_version": periodicity.get("metadata_schema_version"),
            "is_periodic_declared": periodicity.get("is_periodic_declared"),
            "periodic_converged": periodicity.get("periodic_converged"),
            "n_periods_iterated": periodicity.get("n_periods_iterated"),
            "selection_covers_all_times": periodicity.get("selection_covers_all_times"),
            "time_grid_matches_state": periodicity.get("time_grid_matches_state"),
            "reasons": periodicity.get("reasons"),
        },
        "time_resolved": {
            "zone_transition_counts": {
                zone_id: int(entry.get("transition_count", 0))
                for zone_id, entry in (time_resolved.get("zones") or {}).items()
            },
            "spatial_weighted_transition_count": int(
                (time_resolved.get("spatial_weighted") or {}).get("transition_count", 0)
            ),
            "n_times": len(selection.get("selected_time_indices") or []),
        },
        "zone_integrated": {
            "zones_present": sorted((pulse.get("zones") or {}).keys()),
        },
        "pulse_integrated": {
            "applicable": pulse.get("applicable"),
            "reason": pulse.get("reason"),
            "steady_time_averaged_available": pulse.get("steady_time_averaged_available"),
            "integration_method": aggregation.get("integration_method"),
            "integration_span_s": aggregation.get("integration_span_s"),
            "period_s": aggregation.get("period_s"),
            "spatial_weighted_transition_count": int(
                (pulse.get("spatial_weighted") or {}).get("transition_count", 0)
            ),
        },
        "top_integrated_lines": aggregation.get("top_integrated_lines"),
        "record_files": record_count,
        "artifact_files": files,
        "fingerprints": result.get("fingerprints"),
        "artifact_paths": result.get("artifact_paths"),
        "limitations": result.get("limitations"),
        "state_modified": result.get("state_modified"),
        "arspec_repository_modified": result.get("arspec_repository_modified"),
    }


def _expected_config_fingerprints(config_path: Path) -> tuple[str, str, str, str]:
    condition = load_condition_config(config_path)
    device_ref = _resolve_ref(condition.device_config, config_path.parent)
    if device_ref is None:
        raise ValueError("condition config device_config path is empty")
    device_file = Path(device_ref)
    if not device_file.is_file():
        raise FileNotFoundError(f"device config not found for standard case: {device_file}")
    device = load_device_config(device_file)
    condition_fp = config_fingerprint(condition.to_dict())
    device_fp = config_fingerprint(device.to_dict())
    return condition_fp, device_fp, device_file.name, sha256_file(device_file)


def _state_config_provenance_match(
    state: Any,
    expected_condition_fp: str,
    expected_device_fp: str,
) -> tuple[bool, list[str]]:
    provenance = state.provenance if isinstance(state.provenance, Mapping) else {}
    problems: list[str] = []
    condition_snapshot = provenance.get("condition_config")
    device_snapshot = provenance.get("device_config")
    if not isinstance(condition_snapshot, Mapping):
        problems.append("state provenance missing condition_config snapshot")
    elif config_fingerprint(condition_snapshot) != expected_condition_fp:
        problems.append("state condition_config snapshot does not match current condition config")
    if not isinstance(device_snapshot, Mapping):
        problems.append("state provenance missing device_config snapshot")
    elif config_fingerprint(device_snapshot) != expected_device_fp:
        problems.append("state device_config snapshot does not match current device config")
    return not problems, problems


def run_standard_case(
    case_id: str,
    output_dir: str | Path,
    *,
    condition_config: str | Path | None = None,
    config_dir: str | Path | None = None,
    state_path: str | Path | None = None,
    backend: str = "contract_test",
    backend_config: Mapping[str, Any] | None = None,
    time_indices: Sequence[int] | None = None,
    zone_ids: Sequence[str] | None = None,
    zone_weights: Mapping[str, float] | None = None,
    request_id: str | None = None,
    created_utc: str | None = None,
    include_transitions: bool = True,
    write_csv: bool = True,
    rel_tol: float = 1.0e-6,
    expected_complete_period: bool | None = None,
) -> dict[str, Any]:
    """Run one standard case end to end and return derived evidence."""
    started = time.perf_counter()
    case = get_standard_case(case_id)
    case_dir = Path(output_dir)
    case_dir.mkdir(parents=True, exist_ok=True)
    config_path: Path
    if condition_config is not None:
        config_path = Path(condition_config)
    else:
        base = Path(config_dir) if config_dir is not None else _DEFAULT_CONFIG_DIR
        config_path = base / str(case["condition_config"])
    config_path = config_path.resolve()
    if not config_path.is_file():
        raise FileNotFoundError(f"standard case condition config not found: {config_path}")
    config_sha = sha256_file(config_path)
    (
        expected_condition_config_fingerprint,
        expected_device_config_fingerprint,
        device_config_file,
        device_config_sha,
    ) = _expected_config_fingerprints(config_path)

    state_dir = case_dir / "state"
    reused_state = False
    stale_state_rerun = False
    stale_state_reason: list[str] = []
    state: Any | None = None
    state_manifest_sha: str | None = None
    if state_path is not None:
        loaded_state_path = Path(state_path)
        state = load_plasma_state(loaded_state_path)
        state.validate()
        matches, problems = _state_config_provenance_match(
            state, expected_condition_config_fingerprint, expected_device_config_fingerprint
        )
        if not matches:
            raise ValueError(
                "explicit standard-case state_path config provenance mismatch: "
                + "; ".join(problems)
            )
        reused_state = True
    elif (state_dir / "plasma_state.json").is_file():
        loaded_state_path = state_dir / "plasma_state.json"
        candidate_state = load_plasma_state(loaded_state_path)
        candidate_state.validate()
        matches, problems = _state_config_provenance_match(
            candidate_state,
            expected_condition_config_fingerprint,
            expected_device_config_fingerprint,
        )
        if matches:
            state = candidate_state
            reused_state = True
        else:
            stale_state_rerun = True
            stale_state_reason = problems
    if state is None:
        condition_result = run_condition_config(config_path, output_dir=state_dir)
        loaded_state_path = state_dir / str(condition_result["outputs"]["state_manifest"])
        state = load_plasma_state(loaded_state_path)
        state.validate()
    matches, problems = _state_config_provenance_match(
        state, expected_condition_config_fingerprint, expected_device_config_fingerprint
    )
    if not matches:
        raise ValueError(
            "standard-case state config provenance does not match current configs: "
            + "; ".join(problems)
        )
    state_manifest_sha = sha256_file(loaded_state_path)

    effective_weights = dict(zone_weights if zone_weights is not None else case["zone_weights"])
    spectra_dir = case_dir / "spectra"
    pipeline_result = run_spectral_pipeline(
        state,
        backend=backend,
        backend_config=backend_config,
        request_id=request_id,
        created_utc=created_utc,
        time_indices=time_indices,
        zone_ids=zone_ids,
        zone_weights=effective_weights,
        output_dir=spectra_dir,
        include_transitions=include_transitions,
        rel_tol=rel_tol,
        write_csv=write_csv,
    )
    # Summaries are computed relative to case_dir so spectra artifacts carry
    # a "spectra/" prefix.
    result_for_summary = json.loads(json.dumps(pipeline_result, allow_nan=False))
    artifacts = result_for_summary.get("artifact_paths") or {}
    result_for_summary["artifact_paths"] = {
        key: f"spectra/{value}" if isinstance(value, str) else value
        for key, value in artifacts.items()
    }
    summary = _pipeline_summary(result_for_summary, case_dir)
    aggregation = pipeline_result.get("aggregation") or {}
    pulse = aggregation.get("pulse_integrated") or {}
    selection = pipeline_result.get("selection") or {}
    validation = pipeline_result.get("validation") or {}
    expected = (
        bool(case["expected_complete_period"])
        if expected_complete_period is None
        else bool(expected_complete_period)
    )
    full_selection = (
        len(selection.get("selected_time_indices") or []) == int(state.n_times)
        and len(selection.get("selected_zone_ids") or []) == int(state.n_zones)
    )
    if expected and not full_selection:
        expected = False
    periodicity_ok = bool(aggregation.get("complete_period")) == expected
    pulse_consistency_ok = bool(pulse.get("applicable")) == bool(aggregation.get("complete_period"))
    steady_never_complete = True
    if case["discharge_type"] == "steady_dc":
        steady_never_complete = bool(aggregation.get("complete_period")) is False
    ar_spectral_validation = bool(
        validation.get("effective_ar_star_not_mapped_to_spectroscopic_level") is True
        and validation.get("metal_cr_included") is False
        and validation.get("background_ions_ledger_preserved") is True
    )
    ok = bool(
        summary["ok"]
        and periodicity_ok
        and pulse_consistency_ok
        and steady_never_complete
        and ar_spectral_validation
        and bool(summary["time_resolved"]["zone_transition_counts"])
        and bool(summary["zone_integrated"]["zones_present"])
        and (summary["artifact_files"])
    )
    provenance = state.provenance if isinstance(state.provenance, Mapping) else {}
    applicability = state.applicability if isinstance(state.applicability, Mapping) else {}
    condition_snapshot = provenance.get("condition_config")
    device_snapshot = provenance.get("device_config")
    return {
        "schema": STANDARD_CASES_SCHEMA,
        "schema_version": STANDARD_CASES_VERSION,
        "case_id": case_id,
        "description": case["description"],
        "discharge_type": case["discharge_type"],
        "condition_config_file": str(case["condition_config"]),
        "condition_config_sha256": config_sha,
        "condition_config_fingerprint": (
            config_fingerprint(condition_snapshot)
            if isinstance(condition_snapshot, Mapping)
            else None
        ),
        "expected_condition_config_fingerprint": expected_condition_config_fingerprint,
        "device_config_file": device_config_file,
        "device_config_sha256": device_config_sha,
        "device_config_fingerprint": (
            config_fingerprint(device_snapshot) if isinstance(device_snapshot, Mapping) else None
        ),
        "expected_device_config_fingerprint": expected_device_config_fingerprint,
        "config_provenance_matches_current_configs": bool(
            isinstance(condition_snapshot, Mapping)
            and config_fingerprint(condition_snapshot) == expected_condition_config_fingerprint
            and isinstance(device_snapshot, Mapping)
            and config_fingerprint(device_snapshot) == expected_device_config_fingerprint
        ),
        "reused_existing_state": reused_state,
        "stale_state_rerun": stale_state_rerun,
        "stale_state_reason": stale_state_reason,
        "state": {
            "state_id": state.state_id,
            "schema_version": state.schema_version,
            "plasma_state_semantics_version": (
                provenance.get("plasma_state_semantics_version")
                or PLASMA_STATE_SEMANTICS_VERSION
            ),
            "mode": state.mode,
            "n_times": int(state.n_times),
            "n_zones": int(state.n_zones),
            "zone_ids": list(state.zone_ids),
            "electron_temperature_eV_range": _finite_range(state.electron_temperature_eV),
            "electron_density_m3_range": _finite_range(state.electron_density_m3),
            "has_eedf": state.eedf is not None,
            "has_electron_groups": state.electron_groups is not None,
            "has_level_populations": state.level_populations_m3 is not None,
            "periodicity_declared": resolve_state_periodicity(
                state, list(range(int(state.n_times)))
            ),
            "state_applicability_status": applicability.get("status"),
            "device_validation_eligible": bool(
                (applicability.get("model_capability") or {}).get(
                    "device_validation_eligible", False
                )
                if isinstance(applicability.get("model_capability"), Mapping)
                else False
            ),
            "state_manifest_sha256": state_manifest_sha,
        },
        "expected_complete_period": expected,
        "pipeline": summary,
        "periodicity_checks": {
            "expected_complete_period": expected,
            "observed_complete_period": aggregation.get("complete_period"),
            "periodicity_matches_expectation": periodicity_ok,
            "pulse_integration_applicable_matches_complete_period": pulse_consistency_ok,
            "steady_dc_never_labeled_complete_period": steady_never_complete,
            "pulse_integration_applicable": pulse.get("applicable"),
            "pulse_integration_reason": pulse.get("reason"),
        },
        "ok": ok,
        "elapsed_s": time.perf_counter() - started,
    }


def run_standard_cases(
    output_dir: str | Path,
    *,
    case_ids: Sequence[str] | None = None,
    condition_configs: Mapping[str, str | Path] | None = None,
    config_dir: str | Path | None = None,
    state_paths: Mapping[str, str | Path] | None = None,
    backend: str = "contract_test",
    backend_config: Mapping[str, Any] | None = None,
    time_indices: Sequence[int] | None = None,
    zone_ids: Sequence[str] | None = None,
    zone_weights: Mapping[str, float] | None = None,
    include_transitions: bool = True,
    write_csv: bool = True,
    rel_tol: float = 1.0e-6,
) -> dict[str, Any]:
    """Run multiple standard cases, recording failures without hiding them."""
    started = time.perf_counter()
    root = Path(output_dir)
    root.mkdir(parents=True, exist_ok=True)
    requested = list(case_ids) if case_ids else [case["case_id"] for case in STANDARD_CASES]
    if len(set(requested)) != len(requested):
        raise ValueError("case_ids contains duplicates")
    results: list[dict[str, Any]] = []
    for case_id in requested:
        custom_config = (condition_configs or {}).get(case_id)
        # Only pass the configured relative path when no explicit config dir
        # override or custom file is given.
        case_dir = root / case_id
        try:
            summary = run_standard_case(
                case_id,
                case_dir,
                condition_config=custom_config,
                config_dir=None if (custom_config is not None or config_dir is None) else config_dir,
                state_path=(state_paths or {}).get(case_id),
                backend=backend,
                backend_config=backend_config,
                time_indices=time_indices,
                zone_ids=zone_ids,
                zone_weights=zone_weights,
                include_transitions=include_transitions,
                write_csv=write_csv,
                rel_tol=rel_tol,
            )
        except Exception as exc:  # noqa: BLE001 - record failure as evidence
            summary = {
                "schema": STANDARD_CASES_SCHEMA,
                "schema_version": STANDARD_CASES_VERSION,
                "case_id": case_id,
                "ok": False,
                "error": f"{type(exc).__name__}: {exc}",
            }
        results.append(summary)
    all_ok = bool(results) and all(bool(item.get("ok")) for item in results)
    return {
        "schema": STANDARD_CASES_SCHEMA,
        "schema_version": STANDARD_CASES_VERSION,
        "pipeline_schema": PIPELINE_SCHEMA,
        "pipeline_version": PIPELINE_VERSION,
        "backend": backend,
        "cases_requested": requested,
        "n_cases": len(results),
        "n_passed": sum(1 for item in results if item.get("ok")),
        "n_failed": sum(1 for item in results if not item.get("ok")),
        "all_ok": all_ok,
        "cases": results,
        "elapsed_s": time.perf_counter() - started,
        "limitations": [
            "Public standard-case evidence defaults to the contract_test spectral backend, which is a synthetic protocol test and not a physical ArSpecTwin spectrum.",
            "Steady DC cases are single-time states with no periodic metadata; complete_period is false and pulse integration is not applicable.",
            "Effective lumped Ar* is never mapped to a real spectroscopic level; metal CR and metal lines are out of scope.",
            "Bundled rate/target datasets are synthetic benchmarks; this is not device or experimental validation.",
        ],
    }


def run_aline_handoff_spectral(
    handoff_path: str | Path,
    output_dir: str | Path,
    *,
    backend: str = "external_consumer",
    backend_config: Mapping[str, Any] | None = None,
    time_indices: Sequence[int] | None = None,
    zone_ids: Sequence[str] | None = None,
    zone_weights: Mapping[str, float] | None = None,
    request_id: str | None = None,
    created_utc: str | None = None,
    include_transitions: bool = True,
    write_csv: bool = True,
    rel_tol: float = 1.0e-6,
    save_state: bool = False,
) -> dict[str, Any]:
    """Run the spectral pipeline on an existing Phase 16A handoff state.

    Uses the read-only handoff adapter (unified v0.2 semantics and explicit
    periodicity metadata).  ``time_indices``/``zone_ids`` defaults to the full
    grid; narrow selections are explicitly reported as not complete periods.
    """
    started = time.perf_counter()
    handoff_file = Path(handoff_path)
    handoff_sha = sha256_file(handoff_file)
    handoff = load_phase16a_handoff(handoff_file)
    state = phase16a_handoff_to_plasma_state(
        handoff,
        state_id="phase16c-aline-handoff",
        provenance_extra={"phase16c_source_handoff_sha256": handoff_sha},
    )
    state.validate()
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    state_manifest_path: Path | None = None
    if save_state:
        state_manifest_path = save_plasma_state(state, out_dir / "plasma_state.json")
    effective_weights = dict(zone_weights) if zone_weights is not None else {"IR": 0.25, "bulk": 0.75}
    pipeline_result = run_spectral_pipeline(
        state,
        backend=backend,
        backend_config=backend_config,
        request_id=request_id or "phase16c-aline-handoff-spectral",
        created_utc=created_utc,
        time_indices=time_indices,
        zone_ids=zone_ids,
        zone_weights=effective_weights,
        output_dir=out_dir / "spectra",
        include_transitions=include_transitions,
        rel_tol=rel_tol,
        write_csv=write_csv,
    )
    result_for_summary = json.loads(json.dumps(pipeline_result, allow_nan=False))
    artifacts = result_for_summary.get("artifact_paths") or {}
    result_for_summary["artifact_paths"] = {
        key: f"spectra/{value}" if isinstance(value, str) else value
        for key, value in artifacts.items()
    }
    summary = _pipeline_summary(result_for_summary, out_dir)
    aggregation = pipeline_result.get("aggregation") or {}
    selection = pipeline_result.get("selection") or {}
    validation = pipeline_result.get("validation") or {}
    state_periodicity = (
        (state.provenance or {}).get("periodicity")
        if isinstance(state.provenance, Mapping)
        else None
    )
    raw_handoff_periodicity = (
        handoff.get("periodicity") if isinstance(handoff.get("periodicity"), Mapping) else {}
    )
    periodicity_checks = {
        "observed_complete_period": aggregation.get("complete_period"),
        "selection_covers_all_times": bool(
            len(selection.get("selected_time_indices") or []) == int(state.n_times)
        ),
        "selected_time_indices": selection.get("selected_time_indices"),
        "source_handoff_raw_complete_period_field": raw_handoff_periodicity.get("complete_period"),
        "adapter_periodicity_complete_period": bool(
            state_periodicity.get("complete_period")
            if isinstance(state_periodicity, Mapping)
            else False
        ),
        "adapter_periodicity_declared_period_s": (
            state_periodicity.get("period_s") if isinstance(state_periodicity, Mapping) else None
        ),
        "selected_subset_not_labeled_complete_period": (
            bool(aggregation.get("complete_period")) is False
            if len(selection.get("selected_time_indices") or []) != int(state.n_times)
            else True
        ),
    }
    provenance = state.provenance if isinstance(state.provenance, Mapping) else {}
    return {
        "schema": STANDARD_CASES_SCHEMA,
        "schema_version": STANDARD_CASES_VERSION,
        "case_id": "aline_phase16a_handoff",
        "description": "Existing Phase 16A integrated periodic handoff run through the unified v0.2 adapter and spectral pipeline",
        "discharge_type": "periodic_pulsed",
        "source_handoff_file": handoff_file.name,
        "source_handoff_sha256": handoff_sha,
        "state": {
            "state_id": state.state_id,
            "schema_version": state.schema_version,
            "plasma_state_semantics_version": (
                provenance.get("plasma_state_semantics_version")
                or PLASMA_STATE_SEMANTICS_VERSION
            ),
            "n_times": int(state.n_times),
            "n_zones": int(state.n_zones),
            "zone_ids": list(state.zone_ids),
            "electron_temperature_eV_range": _finite_range(state.electron_temperature_eV),
            "electron_density_m3_range": _finite_range(state.electron_density_m3),
            "has_electron_groups": state.electron_groups is not None,
            "has_eedf": state.eedf is not None,
            "saved_state_manifest": (
                "plasma_state.json" if state_manifest_path is not None else None
            ),
            "state_fingerprint_file_sha256": (
                sha256_file(state_manifest_path) if state_manifest_path is not None else None
            ),
        },
        "periodicity_checks": periodicity_checks,
        "pipeline": summary,
        "ok": bool(
            validation.get("all_records_ok")
            and periodicity_checks["selected_subset_not_labeled_complete_period"]
        ),
        "elapsed_s": time.perf_counter() - started,
    }
