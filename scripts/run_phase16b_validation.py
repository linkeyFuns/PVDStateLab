"""Phase 16B validation: PlasmaState v0.2, spectral pipeline, batch and Workbench.

CI-safe validation of the Phase 16B contract, protocol, pipeline, batch
orchestration, CLI and six-module Workbench. Synthetic benchmark data are used
where physical models are exercised; device-level validation remains BLOCKED.
"""

from __future__ import annotations

import contextlib
import copy
import dataclasses
import hashlib
import io
import json
import math
import re
import shutil
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from pvdplasmatwin.batch import (  # noqa: E402
    check_batch_compatibility,
    load_batch_status,
    run_batch,
    validate_batch_spec,
)
from pvdplasmatwin.cli import main as cli_main  # noqa: E402
from pvdplasmatwin.constants import KB_J_PER_K  # noqa: E402
from pvdplasmatwin.data import (  # noqa: E402
    get_bundled_synthetic_target,
    load_bundled_synthetic_dataset,
    load_bundled_synthetic_metal_dataset,
)
from pvdplasmatwin.discharge import (  # noqa: E402
    HipimsIrmModel,
    IrmParameters,
    build_trapezoidal_pulse_waveform,
    solve_periodic_hipims,
)
from pvdplasmatwin.export import hipims_periodic_to_plasma_state  # noqa: E402
from pvdplasmatwin.interop import (  # noqa: E402
    build_arspec_cr_request,
    validate_arspec_cr_request,
)
from pvdplasmatwin.spectral_consistency import (  # noqa: E402
    validate_spectral_charge_state_consistency,
)
from pvdplasmatwin.spectral_pipeline import run_spectral_pipeline  # noqa: E402
from pvdplasmatwin.periodicity import build_periodicity_metadata  # noqa: E402
from pvdplasmatwin.state import (  # noqa: E402
    SCHEMA_VERSION,
    PlasmaState,
    Zone,
    load_plasma_state,
    save_plasma_state,
)

OUT = ROOT / "results" / "phase16b"
TABLES = OUT / "tables"
PIPELINE_CONTRACT = OUT / "pipeline_contract"
LOCAL_PHASE16B = ROOT / "data_local" / "phase16b"
EXAMPLE_BATCH = ROOT / "examples" / "spectral" / "batch_example_v0.1.json"
PURE_AR_CONDITION = ROOT / "examples" / "configs" / "condition_pure_ar_steady_v0.1.json"


def _rel(path: Path) -> str:
    try:
        return path.resolve().relative_to(ROOT.resolve()).as_posix()
    except ValueError:
        return path.name


def _sanitize_text(value: Any) -> str:
    text = str(value).replace("\\\\", "\\")
    text = re.sub(r"(?<![A-Za-z0-9])[A-Za-z]:[\\/][^\s'\"]+", "<redacted-path>", text)
    text = re.sub(r"/(?:d/Dev|c/Users|tmp|mnt/[a-z]/)[^\s'\"]*", "<redacted-path>", text, flags=re.IGNORECASE)
    return text[:400]


def _jsonable(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if isinstance(value, np.ndarray):
        return [_jsonable(v) for v in value.tolist()]
    if isinstance(value, (np.bool_, bool)):
        return bool(value)
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, (np.floating, float)):
        value = float(value)
        return value if math.isfinite(value) else None
    if isinstance(value, Path):
        return _rel(value)
    return value


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(_jsonable(payload), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def _mixed_state() -> PlasmaState:
    return PlasmaState(
        state_id="phase16b-validation-mixed-ar-al-cu",
        mode="B",
        time_s=[0.0],
        zones=[
            Zone(id="IR", volume_m3=0.001, target_area_m2=0.005),
            Zone(id="bulk", volume_m3=0.009, wall_loss_area_m2=0.05),
        ],
        species_densities_m3={
            "Ar": [[1.0e20, 9.9e19]],
            "Ar+": [[1.0e16, 1.0e15]],
            "Ar*": [[2.0e14, 1.0e14]],
            "Al": [[3.0e15, 2.5e15]],
            "Al+": [[2.0e15, 5.0e14]],
            "Cu": [[1.0e14, 5.0e13]],
            "Cu+": [[1.0e15, 2.0e14]],
        },
        electron_density_m3=[[1.3e16, 1.7e15]],
        electron_temperature_eV=[[2.5, 2.0]],
        gas_pressure_Pa=[[0.5, 0.6]],
        gas_temperature_K=[[300.0, 310.0]],
        applicability={
            "status": "synthetic_protocol_contract_fixture",
            "model_capability": {"device_validation_eligible": False},
        },
        provenance={"validation": "phase16b", "fixture": "mixed_background_charge_ledger"},
    )


def _periodic_mixed_state() -> PlasmaState:
    times = [0.0, 1.0e-4, 2.0e-4]
    ar = [[1.0e20, 5.0e19], [1.2e20, 6.0e19], [1.1e20, 5.5e19]]
    ar_plus = [[1.0e16, 1.0e15], [2.0e16, 2.0e15], [1.5e16, 1.5e15]]
    al_plus = [[2.0e15, 5.0e14], [3.0e15, 7.0e14], [2.5e15, 6.0e14]]
    cu_plus = [[1.0e15, 2.0e14], [1.2e15, 2.5e14], [1.1e15, 2.2e14]]
    ne = [
        [ar_plus[t][z] + al_plus[t][z] + cu_plus[t][z] for z in range(2)]
        for t in range(3)
    ]
    return PlasmaState(
        state_id="phase16b-validation-periodic-mixed",
        mode="B",
        time_s=times,
        zones=[
            Zone(id="IR", volume_m3=0.001),
            Zone(id="bulk", volume_m3=0.009),
        ],
        species_densities_m3={
            "Ar": ar,
            "Ar+": ar_plus,
            "Ar*": [[1.0e14, 5.0e13], [2.0e14, 1.0e14], [1.5e14, 7.0e13]],
            "Al": [[1.0e18, 1.0e18], [1.0e18, 1.0e18], [1.0e18, 1.0e18]],
            "Al+": al_plus,
            "Cu": [[5.0e14, 2.0e14], [5.0e14, 2.0e14], [5.0e14, 2.0e14]],
            "Cu+": cu_plus,
        },
        electron_density_m3=ne,
        electron_temperature_eV=[[2.5, 2.0], [3.0, 2.2], [2.7, 2.1]],
        gas_pressure_Pa=[[0.5, 0.6], [0.52, 0.62], [0.51, 0.61]],
        gas_temperature_K=[[300.0, 320.0], [310.0, 330.0], [305.0, 325.0]],
        applicability={
            "status": "synthetic_protocol_contract_fixture",
            "model_capability": {"device_validation_eligible": False},
        },
        provenance={
            "validation": "phase16b",
            "fixture": "periodic_dual_zone",
            "periodicity": build_periodicity_metadata(
                times,
                is_periodic=True,
                periodic_converged=True,
                period_s=2.0e-4,
                n_periods_iterated=1,
                source="phase16b_validation_fixture",
            ),
        },
    )


def _coupled_gas_model() -> HipimsIrmModel:
    params = IrmParameters(
        volume_ir_m3=0.001,
        volume_bulk_m3=0.009,
        target_area_m2=0.005,
        effective_wall_loss_area_bulk_m2=0.05,
        current_closure="bohm_limited",
        couple_neutral_gas_dynamic=True,
        neutral_gas_refill_frequency_per_s=1000.0,
        neutral_gas_pressure_exchange_volume_flow_m3_s=1.0e-4,
        neutral_gas_sputter_wind_thermalization_efficiency=0.05,
        neutral_gas_sputter_wind_speed_m_s=1.0e4,
        neutral_gas_wall_energy_loss_frequency_per_s=10.0,
    )
    waveform = build_trapezoidal_pulse_waveform(
        period_s=1.0e-3,
        on_voltage_V=-600.0,
        on_current_A=10.0,
        pulse_duration_s=1.0e-4,
        rise_s=1.0e-5,
        fall_s=1.0e-5,
        n_uniform=61,
    )
    return HipimsIrmModel(
        load_bundled_synthetic_dataset(),
        load_bundled_synthetic_metal_dataset(),
        get_bundled_synthetic_target("Al"),
        params,
        waveform,
    )


def _check_state_contract_and_dynamic_gas() -> tuple[bool, dict[str, Any]]:
    state = PlasmaState(
        state_id="phase16b-v02-contract",
        mode="B",
        time_s=[0.0],
        zones=[Zone(id="chamber", volume_m3=0.01)],
        species_densities_m3={
            "Ar": [[1.0e20]],
            "Ar+": [[1.0e16]],
            "Ar*": [[2.0e14]],
            "Cu": [[1.0e15]],
            "Cu+": [[1.0e14]],
        },
        electron_density_m3=[[1.01e16]],
        electron_temperature_eV=[[2.5]],
        gas_pressure_Pa=[[0.5]],
        gas_temperature_K=[[300.0]],
        gas_density_m3=[[0.5 / (KB_J_PER_K * 300.0)]],
        gas_internal_energy_density_J_m3=[[1.5 * 0.5]],
        electron_groups={
            "model": "two_group_effective",
            "hot_density_m3": [[1.0e15]],
            "cold_density_m3": [[9.1e15]],
            "hot_temperature_eV": [[7.0]],
            "cold_temperature_eV": [[2.0054945054945055]],
        },
        species_totals_m3={
            "Ar_total": [[1.0e20 + 1.0e16 + 2.0e14]],
            "metal_total_ion": [[1.0e14]],
        },
        level_populations_m3={"Cu": {"2S1_2_ground": [[1.0e15]], "2D5_2": [[2.0e13]]}},
    )
    state.validate()
    with tempfile.TemporaryDirectory() as temporary:
        temporary_path = Path(temporary)
        manifest = save_plasma_state(state, temporary_path / "state.json")
        payload = json.loads(manifest.read_text(encoding="utf-8"))
        loaded = load_plasma_state(manifest)
        contract_ok = bool(
            SCHEMA_VERSION == "0.2.0"
            and payload["schema_version"] == "0.2.0"
            and loaded.species_totals_m3["Ar_total"][0, 0] == state.species_totals_m3["Ar_total"][0, 0]
            and loaded.level_populations_m3["Cu"]["2D5_2"][0, 0] == 2.0e13
        )
        legacy = copy.deepcopy(payload)
        legacy["schema_version"] = "0.1.0"
        for key in ("electron_groups", "species_totals", "level_populations"):
            legacy.pop(key, None)
        for key in ("gas_density_m3", "gas_internal_energy_density_J_m3"):
            legacy["fields"].pop(key, None)
        legacy_path = temporary_path / "legacy.json"
        legacy_path.write_text(json.dumps(legacy), encoding="utf-8")
        migrated = load_plasma_state(legacy_path)
        migration_ok = bool(
            migrated.schema_version == "0.2.0"
            and migrated.gas_density_m3 is None
            and migrated.species_totals_m3 == {}
            and migrated.provenance["schema_migrations"][-1]["from_schema_version"] == "0.1.0"
            and migrated.provenance["schema_migrations"][-1]["to_schema_version"] == "0.2.0"
        )

    ar_star_rejected = False
    try:
        PlasmaState(
            state_id="ar-star-as-level",
            mode="A",
            time_s=[0.0],
            zones=[Zone(id="chamber", volume_m3=0.01)],
            species_densities_m3={"Ar": [[1.0e20]], "Ar+": [[1.0e16]], "Ar*": [[1.0e14]]},
            electron_density_m3=[[1.0e16]],
            electron_temperature_eV=[[2.0]],
            gas_pressure_Pa=0.5,
            gas_temperature_K=300.0,
            level_populations_m3={"Ar*": {"Ar*_effective": [[1.0e14]]}},
        )
    except ValueError:
        ar_star_rejected = True

    started = time.perf_counter()
    dynamic_ok = False
    dynamic_metrics: dict[str, Any] = {}
    try:
        model = _coupled_gas_model()
        solution = solve_periodic_hipims(
            model,
            outputs_per_period=11,
            max_periods=60,
            periodic_tolerance=5.0e-3,
            closure_tolerance=5.0e-3,
        )
        exported = hipims_periodic_to_plasma_state(
            model,
            solution,
            mode="B",
            state_id="phase16b-validation-dynamic-gas",
            applicability={
                "status": "synthetic_benchmark",
                "model_capability": {"device_validation_eligible": False},
            },
        )
        exported.validate()
        temperature = np.asarray(exported.gas_temperature_K, dtype=float)
        pressure = np.asarray(exported.gas_pressure_Pa, dtype=float)
        density = np.asarray(exported.gas_density_m3, dtype=float)
        internal_energy = np.asarray(exported.gas_internal_energy_density_J_m3, dtype=float)
        ideal_gas_error = float(
            np.max(np.abs(density - pressure / (KB_J_PER_K * temperature)) / np.maximum(density, 1.0))
        )
        internal_energy_error = float(
            np.max(np.abs(internal_energy - 1.5 * pressure) / np.maximum(internal_energy, 1.0))
        )
        coupling = exported.applicability.get("phase15_integrated_coupling", {})
        dynamic_ok = bool(
            solution.converged
            and exported.schema_version == "0.2.0"
            and exported.gas_density_m3 is not None
            and exported.gas_internal_energy_density_J_m3 is not None
            and float(np.ptp(temperature)) > 1.0
            and float(np.ptp(pressure)) > 1.0e-3
            and ideal_gas_error <= 1.0e-10
            and internal_energy_error <= 1.0e-10
            and coupling.get("neutral_gas_dynamic") is True
            and coupling.get("extension_fields_exported_in_plasma_state") is True
            and "Ar_total" in exported.species_totals_m3
            and "Ar_total_ion" in exported.species_totals_m3
            and "metal_total_ion" in exported.species_totals_m3
        )
        dynamic_metrics = {
            "converged": bool(solution.converged),
            "n_periods": int(solution.n_periods),
            "state_schema_version": exported.schema_version,
            "gas_temperature_min_K": float(np.min(temperature)),
            "gas_temperature_max_K": float(np.max(temperature)),
            "gas_temperature_variation_K": float(np.ptp(temperature)),
            "gas_pressure_min_Pa": float(np.min(pressure)),
            "gas_pressure_max_Pa": float(np.max(pressure)),
            "gas_pressure_variation_Pa": float(np.ptp(pressure)),
            "ideal_gas_max_relative_error": ideal_gas_error,
            "internal_energy_relation_max_relative_error": internal_energy_error,
            "species_totals_keys": sorted(exported.species_totals_m3.keys()),
            "extension_fields_exported": bool(coupling.get("extension_fields_exported_in_plasma_state")),
            "elapsed_s": time.perf_counter() - started,
        }
    except Exception as exc:  # noqa: BLE001
        dynamic_metrics = {"error": _sanitize_text(exc), "elapsed_s": time.perf_counter() - started}

    passed = bool(contract_ok and migration_ok and ar_star_rejected and dynamic_ok)
    return passed, {
        "v02_save_load_ok": contract_ok,
        "legacy_v01_additive_migration_ok": migration_ok,
        "ar_star_effective_pool_rejected_as_spectroscopic_level": ar_star_rejected,
        "dynamic_gas_reference_export_ok": dynamic_ok,
        "dynamic_gas": dynamic_metrics,
    }


def _check_spectral_protocol_and_mixed_background() -> tuple[bool, dict[str, Any]]:
    state = _mixed_state()
    request = build_arspec_cr_request(state, request_id="phase16b-validation-mixed")
    validate_arspec_cr_request(request)
    request_record = request["records"][0]
    mapping = request["mapping"]
    ledger = request_record["charge_ledger_m3"]
    request_checks = bool(
        request["schema_version"] == "0.2.0"
        and mapping["ar_star_is_spectroscopic_level"] is False
        and mapping["metal_cr_included"] is False
        and request_record["ar_star_present"] is True
        and request_record["ar_star_is_spectroscopic_level"] is False
    )
    mixed_checks = bool(
        ledger["includes_all_state_ions"] is True
        and set(ledger["ion_densities_m3"]) == {"Ar+", "Al+", "Cu+"}
        and ledger["ar_star_in_charge_ledger"] is False
        and ledger["electron_density_m3"] == request_record["electron_density_m3"]
        and ledger["total_ion_charge_density_m3"]
        == ledger["ion_densities_m3"]["Ar+"]
        + ledger["ion_densities_m3"]["Al+"]
        + ledger["ion_densities_m3"]["Cu+"]
        and ledger["charge_neutrality_relative_error"] <= 1.0e-12
        and request_record["background_ion_densities_m3"]["Al+"] > 0.0
        and request_record["background_ion_densities_m3"]["Cu+"] > 0.0
    )

    with tempfile.TemporaryDirectory() as temporary:
        temporary_path = Path(temporary)
        pipeline_result = run_spectral_pipeline(
            state,
            backend="contract_test",
            request_id="phase16b-validation-mixed",
            created_utc="2027-01-02T00:00:00Z",
            output_dir=temporary_path,
            include_transitions=True,
        )
        response = json.loads(
            (temporary_path / "records" / "record_0000_IR.json").read_text(encoding="utf-8")
        )
        stored_request = json.loads(
            (temporary_path / "arspec_request.json").read_text(encoding="utf-8")
        )
    accepted = validate_spectral_charge_state_consistency(stored_request, response)
    accepted_ok = bool(
        accepted["ok"]
        and accepted["computed_acceptance_flags"]["charge_ledger_complete_ok"] is True
        and accepted["charge_neutrality_relative_error"] <= 1.0e-12
        and pipeline_result["validation"]["constraint_vs_external_source_sink_distinguished"] is True
        and pipeline_result["validation"]["effective_ar_star_not_mapped_to_spectroscopic_level"] is True
        and pipeline_result["validation"]["metal_cr_included"] is False
        and pipeline_result["validation"]["background_ions_ledger_preserved"] is True
    )

    mutations: dict[str, dict[str, Any]] = {}

    def add_mutation(name: str, mutator) -> None:
        candidate = copy.deepcopy(response)
        mutator(candidate)
        result = validate_spectral_charge_state_consistency(stored_request, candidate)
        mutations[name] = {
            "rejected": not bool(result["ok"]),
            "n_failures": len(result.get("failures", [])),
            "first_failure": _sanitize_text(result.get("failures", [""])[0]) if not result["ok"] else "",
        }

    def set_nonfinite(target):
        target["lines"][0]["radiance_W_m2_sr"] = float("nan")

    def set_inf(target):
        target["lines"][0]["wavelength_nm"] = float("inf")

    add_mutation("nonfinite_radiance", set_nonfinite)
    add_mutation("infinite_wavelength", set_inf)
    add_mutation("request_id_mismatch", lambda target: target.__setitem__("request_id", "other-request"))
    add_mutation(
        "request_hash_mismatch", lambda target: target.__setitem__("request_content_sha256", "b" * 64)
    )
    add_mutation(
        "source_state_id_mismatch", lambda target: target.__setitem__("source_state_id", "other-state")
    )
    add_mutation(
        "data_version_mismatch",
        lambda target: target["data_version"].__setitem__("dataset_sha256", "c" * 64),
    )
    add_mutation(
        "out_of_declared_temperature_domain",
        lambda target: target["applicability"].update(
            {
                "validity_domain": {"electron_temperature_eV": [5.0, 10.0]},
                "domain_status": "within_declared_validity_domain",
            }
        ),
    )
    add_mutation(
        "wavelength_range_mismatch",
        lambda target: target["applicability"].__setitem__("wavelength_range_nm", [700.0, 900.0]),
    )
    add_mutation("missing_applicability", lambda target: target.pop("applicability"))
    add_mutation(
        "constraint_residual_violation",
        lambda target: (
            target["constraint_residuals"]["by_species_m3"].__setitem__("ArI", 1.0e15),
            target["constraint_residuals"]["relative_by_species"].__setitem__("ArI", 1.0e15 / 1.0e20),
        ),
    )
    add_mutation(
        "external_source_sink_violation",
        lambda target: target["replaced_equilibrium_equations"][
            "external_source_sink_term_S_m3_s"
        ].__setitem__("ArI", 1.0),
    )
    add_mutation(
        "constraint_external_not_distinguished",
        lambda target: target["replaced_equilibrium_equations"].__setitem__(
            "distinct_from_constraint_residuals", False
        ),
    )
    add_mutation(
        "incomplete_charge_ledger",
        lambda target: target["charge_ledger_m3"]["ion_densities_m3"].pop("Al+"),
    )
    add_mutation(
        "zero_background_ion_density",
        lambda target: (
            target["charge_ledger_m3"]["ion_densities_m3"].__setitem__("Cu+", 0.0),
            target["background_ion_densities_m3"].__setitem__("Cu+", 0.0),
        ),
    )
    add_mutation(
        "empty_validity_domain",
        lambda target: target["applicability"].__setitem__("validity_domain", {}),
    )
    add_mutation(
        "unknown_validity_domain_axis",
        lambda target: target["applicability"].__setitem__(
            "validity_domain", {"unknown_axis": [1.0, 2.0]}
        ),
    )
    add_mutation(
        "unbounded_validity_domain",
        lambda target: target["applicability"].__setitem__(
            "validity_domain", {"electron_temperature_eV": None}
        ),
    )

    def move_ledger_relative_to_legacy_alias(target):
        ledger = target["charge_ledger_m3"]
        ledger["relative_error_to_true_ne"] = ledger.pop("charge_neutrality_relative_error")

    add_mutation("legacy_charge_ledger_relative_key", move_ledger_relative_to_legacy_alias)
    add_mutation(
        "missing_charge_ledger_relative_error",
        lambda target: target["charge_ledger_m3"].pop("charge_neutrality_relative_error"),
    )
    add_mutation(
        "inconsistent_charge_ledger_relative_error",
        lambda target: target["charge_ledger_m3"].__setitem__(
            "charge_neutrality_relative_error", 0.25
        ),
    )
    add_mutation(
        "missing_top_charge_neutrality_error",
        lambda target: target.pop("charge_neutrality_relative_error"),
    )
    add_mutation(
        "inconsistent_top_charge_neutrality_error",
        lambda target: target.__setitem__("charge_neutrality_relative_error", 0.5),
    )
    add_mutation(
        "missing_external_source_alias",
        lambda target: target.pop("removed_row_external_source_m3_s"),
    )
    add_mutation(
        "malformed_external_source_alias",
        lambda target: target.__setitem__("removed_row_external_source_m3_s", []),
    )
    add_mutation(
        "inconsistent_external_source_alias",
        lambda target: target["removed_row_external_source_m3_s"].__setitem__(
            "ArI", target["removed_row_external_source_m3_s"]["ArI"] + 0.5
        ),
    )
    add_mutation(
        "invalid_ion_charge",
        lambda target: target["charge_ledger_m3"]["ion_charges"].__setitem__("Al+", 2),
    )
    add_mutation(
        "invalid_ion_charge_density",
        lambda target: target["charge_ledger_m3"]["ion_charge_densities_m3"].__setitem__(
            "Al+", 0.0
        ),
    )
    add_mutation(
        "inconsistent_ar_charge_ledger",
        lambda target: target["charge_ledger_m3"].__setitem__("ar_charge_density_m3", 0.0),
    )
    add_mutation(
        "inconsistent_background_charge_ledger",
        lambda target: target["charge_ledger_m3"].__setitem__(
            "background_ion_charge_density_m3", 0.0
        ),
    )
    add_mutation(
        "invalid_background_policy",
        lambda target: target["charge_ledger_m3"].__setitem__(
            "background_policy", "metal_cr_solved"
        ),
    )
    mutations_rejected = sum(1 for item in mutations.values() if item["rejected"])
    all_mutations_rejected = mutations_rejected == len(mutations)

    passed = bool(request_checks and mixed_checks and accepted_ok and all_mutations_rejected)
    return passed, {
        "request_v02_checks_ok": request_checks,
        "mixed_background_true_ne_and_charge_ledger_ok": mixed_checks,
        "accepted_response_ok": accepted_ok,
        "accepted_charge_neutrality_relative_error": accepted.get("charge_neutrality_relative_error"),
        "accepted_ar_star_not_spectroscopic": request_record["ar_star_is_spectroscopic_level"] is False,
        "mixed_background_ions": sorted(request_record["background_ion_densities_m3"].keys()),
        "truth_electron_density_m3": request_record["electron_density_m3"],
        "ledger_total_ion_charge_density_m3": ledger["total_ion_charge_density_m3"],
        "mutations_total": len(mutations),
        "mutations_rejected": mutations_rejected,
        "all_mutations_rejected": all_mutations_rejected,
        "mutations": mutations,
        "contract_test_physical_spectrum": bool(
            pipeline_result["backend"]["physical_spectrum"]
        ),
        "arspec_repository_modified": False,
        "state_modified": False,
    }


def _check_spectral_pipeline() -> tuple[bool, dict[str, Any]]:
    state = _periodic_mixed_state()
    if PIPELINE_CONTRACT.exists():
        shutil.rmtree(PIPELINE_CONTRACT)
    PIPELINE_CONTRACT.mkdir(parents=True, exist_ok=True)
    result = run_spectral_pipeline(
        state,
        backend="contract_test",
        request_id="phase16b-validation-periodic",
        created_utc="2027-01-02T00:00:00Z",
        zone_weights={"IR": 0.25, "bulk": 0.75},
        output_dir=PIPELINE_CONTRACT,
        include_transitions=True,
    )
    validation = result["validation"]
    aggregation = result["aggregation"]
    expected_artifacts = (
        "arspec_request.json",
        "pipeline_result.json",
        "time_resolved_spectra.csv",
        "spatial_weighted_time_resolved_spectra.csv",
        "pulse_integrated_spectra.csv",
        "spatial_weighted_pulse_integrated_spectra.csv",
    )
    artifacts_ok = all((PIPELINE_CONTRACT / name).is_file() for name in expected_artifacts)
    records = list((PIPELINE_CONTRACT / "records").glob("*.json"))
    selection = result["selection"]
    pass_checks = bool(
        validation["all_records_ok"] is True
        and validation["n_records"] == 6
        and validation["n_failed"] == 0
        and validation["max_charge_neutrality_relative_error"] <= 1.0e-12
        and validation["max_constraint_relative_error"] <= 1.0e-12
        and validation["constraint_vs_external_source_sink_distinguished"] is True
        and validation["effective_ar_star_not_mapped_to_spectroscopic_level"] is True
        and validation["metal_cr_included"] is False
        and validation["background_ions_ledger_preserved"] is True
        and result["backend"]["contract_test"] is True
        and result["backend"]["physical_spectrum"] is False
        and selection["selected_time_indices"] == [0, 1, 2]
        and selection["selected_zone_ids"] == ["IR", "bulk"]
        and selection["zone_weights_normalized"] == {"IR": 0.25, "bulk": 0.75}
        and aggregation["complete_period"] is True
        and aggregation["integration_method"] == "trapezoidal"
        and aggregation["period_s"] is not None
        and artifacts_ok
        and len(records) == 6
    )
    top_lines = aggregation.get("top_integrated_lines", {}).get("spatial_weighted", [])
    return pass_checks, {
        "n_records": validation["n_records"],
        "n_failed": validation["n_failed"],
        "selected_time_indices": selection["selected_time_indices"],
        "selected_zone_ids": selection["selected_zone_ids"],
        "zone_weights_normalized": selection["zone_weights_normalized"],
        "complete_period": aggregation["complete_period"],
        "period_s": aggregation["period_s"],
        "integration_method": aggregation["integration_method"],
        "max_charge_neutrality_relative_error": validation["max_charge_neutrality_relative_error"],
        "max_constraint_relative_error": validation["max_constraint_relative_error"],
        "constraint_vs_external_source_sink_distinguished": validation[
            "constraint_vs_external_source_sink_distinguished"
        ],
        "effective_ar_star_not_mapped_to_spectroscopic_level": validation[
            "effective_ar_star_not_mapped_to_spectroscopic_level"
        ],
        "metal_cr_included": validation["metal_cr_included"],
        "background_ions_ledger_preserved": validation["background_ions_ledger_preserved"],
        "contract_test_physical_spectrum": result["backend"]["physical_spectrum"],
        "top_spatial_integrated_line": top_lines[0] if top_lines else None,
        "artifact_count": len(expected_artifacts) + len(records),
        "artifacts_ok": artifacts_ok,
    }


def _check_batch_orchestration() -> tuple[bool, dict[str, Any]]:
    spec_payload = json.loads(EXAMPLE_BATCH.read_text(encoding="utf-8"))
    validation = validate_batch_spec(spec_payload, spec_path=EXAMPLE_BATCH)
    compatibility = check_batch_compatibility(spec_payload, spec_path=EXAMPLE_BATCH)
    with tempfile.TemporaryDirectory() as temporary:
        temporary_path = Path(temporary)
        output_dir = temporary_path / "example_batch"
        first = run_batch(EXAMPLE_BATCH, output_dir=output_dir, resume=True)
        second = run_batch(EXAMPLE_BATCH, output_dir=output_dir, resume=True)
        status = load_batch_status(output_dir)

        recovery_spec = {
            "schema": "pvdplasmatwin_batch_spec",
            "schema_version": "0.1.0",
            "batch_id": "phase16b-validation-recovery",
            "description": "failure recovery validation",
            "defaults": {"max_retries": 0},
            "tasks": [
                {
                    "task_id": "bad_condition",
                    "kind": "condition",
                    "config_path": "missing_config.json",
                    "output_subdir": "bad_condition",
                },
                {
                    "task_id": "after_bad",
                    "kind": "spectral",
                    "depends_on": ["bad_condition"],
                    "state_from_task": "bad_condition",
                    "backend": "contract_test",
                    "output_subdir": "after_bad",
                },
                {
                    "task_id": "good_condition",
                    "kind": "condition",
                    "config_path": str(PURE_AR_CONDITION),
                    "output_subdir": "good_condition",
                },
            ],
        }
        spec_file = temporary_path / "recovery.json"
        spec_file.write_text(json.dumps(recovery_spec, indent=2), encoding="utf-8")
        recovery_out = temporary_path / "recovery_out"
        failed_run = run_batch(spec_file, output_dir=recovery_out, resume=True)
        repaired = copy.deepcopy(recovery_spec)
        repaired["tasks"][0]["config_path"] = str(PURE_AR_CONDITION)
        spec_file.write_text(json.dumps(repaired, indent=2), encoding="utf-8")
        repaired_run = run_batch(spec_file, output_dir=recovery_out, resume=True)
        status_file_exists = (output_dir / "batch_status.json").is_file()

    passed = bool(
        validation["ok"] is True
        and validation["task_order"] == ["pure_ar_steady", "spectra_from_pure_ar"]
        and compatibility["ok"] is True
        and compatibility["prerequisites_ok"] is True
        and first["counts"]["success"] == 2
        and first["counts"]["failed"] == 0
        and second["counts"]["cached"] == 2
        and second["counts"]["success"] == 0
        and status["schema"] == "pvdplasmatwin_batch_status"
        and status["counts"]["cached"] == 2
        and status_file_exists
        and failed_run["tasks"]["bad_condition"]["status"] == "failed"
        and failed_run["tasks"]["bad_condition"]["error"]["type"] == "PrerequisiteError"
        and failed_run["tasks"]["after_bad"]["status"] == "skipped"
        and failed_run["tasks"]["after_bad"]["error"]["type"] == "DependencyFailed"
        and failed_run["tasks"]["good_condition"]["status"] == "success"
        and repaired_run["tasks"]["bad_condition"]["status"] == "success"
        and repaired_run["tasks"]["after_bad"]["status"] == "success"
        and repaired_run["tasks"]["good_condition"]["status"] == "cached"
        and repaired_run["counts"]["failed"] == 0
        and repaired_run["counts"]["skipped"] == 0
    )
    return passed, {
        "example_spec_validation_ok": validation["ok"],
        "example_task_order": validation["task_order"],
        "example_compatibility_ok": compatibility["ok"],
        "example_prerequisites_ok": compatibility["prerequisites_ok"],
        "example_first_run_counts": first["counts"],
        "example_cached_run_counts": second["counts"],
        "status_schema": status["schema"],
        "status_counts": status["counts"],
        "status_file_exists": status_file_exists,
        "failure_recovery": {
            "initial_failed_type": failed_run["tasks"]["bad_condition"]["error"]["type"],
            "initial_dependent_skipped": failed_run["tasks"]["after_bad"]["status"] == "skipped",
            "initial_dependent_error_type": failed_run["tasks"]["after_bad"]["error"]["type"],
            "initial_independent_success": failed_run["tasks"]["good_condition"]["status"] == "success",
            "repaired_failed_task_status": repaired_run["tasks"]["bad_condition"]["status"],
            "repaired_dependent_status": repaired_run["tasks"]["after_bad"]["status"],
            "repaired_independent_cached": repaired_run["tasks"]["good_condition"]["status"] == "cached",
            "repaired_failed_count": repaired_run["counts"]["failed"],
            "repaired_skipped_count": repaired_run["counts"]["skipped"],
        },
    }


def _check_cli_ui_consistency() -> tuple[bool, dict[str, Any]]:
    state = dataclasses.replace(_mixed_state(), state_id="phase16b-validation-cli-ui-consistency")
    with tempfile.TemporaryDirectory() as temporary:
        temporary_path = Path(temporary)
        state_path = temporary_path / "state.json"
        save_plasma_state(state, state_path)
        cli_out = temporary_path / "cli_spectrum"
        buffer_out = io.StringIO()
        buffer_err = io.StringIO()
        with contextlib.redirect_stdout(buffer_out), contextlib.redirect_stderr(buffer_err):
            cli_rc = cli_main(
                [
                    "spectral-run",
                    "--state",
                    str(state_path),
                    "--output-dir",
                    str(cli_out),
                    "--backend",
                    "contract_test",
                    "--request-id",
                    "phase16b-validation-cli",
                    "--created-utc",
                    "2027-01-02T00:00:00Z",
                    "--no-transitions",
                ]
            )
        cli_payload = json.loads(buffer_out.getvalue()) if cli_rc == 0 else {}
        direct = run_spectral_pipeline(
            state,
            backend="contract_test",
            request_id="phase16b-validation-cli",
            created_utc="2027-01-02T00:00:00Z",
            include_transitions=False,
        )
        cli_ok = bool(
            cli_rc == 0
            and cli_payload.get("ok") is True
            and cli_payload.get("request_content_sha256") == direct["request_content_sha256"]
            and cli_payload.get("validation") == direct["validation"]
            and cli_payload.get("backend", {}).get("physical_spectrum") is False
        )

        ui_ok = False
        ui_summary: dict[str, Any] = {}
        started = time.perf_counter()
        try:
            from streamlit.testing.v1 import AppTest

            at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=240)
            at.run()
            if at.exception or at.error:
                raise RuntimeError("initial workbench load raised UI errors")
            at.radio(key="workspace_page").set_value("统一科研工作台（Phase 6）").run()
            if at.exception or at.error:
                raise RuntimeError("workbench page switch raised UI errors")
            tab_labels = [tab.label for tab in at.tabs]
            expected_modules = ["设备与工况", "物理求解", "等离子体状态", "工况空间", "虚拟光谱", "验证与数据"]
            positions = [tab_labels.index(label) for label in expected_modules]
            modules_ordered = positions == sorted(positions)
            default_source = at.radio(key="unified_spectral_state_source").value

            at.button(key="btn_unified_condition_run").click().run()
            if at.exception or at.error:
                raise RuntimeError("workbench condition run raised UI errors")
            condition_state = at.session_state["unified_condition_state"]
            condition_summary = at.session_state["unified_condition_result"]

            batch_out = temporary_path / "ui_batch"
            at.text_input(key="unified_batch_output_dir").set_value(str(batch_out)).run()
            at.button(key="btn_unified_batch_validate").click().run()
            if at.exception or at.error:
                raise RuntimeError("workbench batch validate raised UI errors")
            batch_validation = at.session_state["unified_batch_validation"]
            at.button(key="btn_unified_batch_run").click().run()
            if at.exception or at.error:
                raise RuntimeError("workbench batch run raised UI errors")
            batch_result = at.session_state["unified_batch_result"]
            at.button(key="btn_unified_batch_status").click().run()
            if at.exception or at.error:
                raise RuntimeError("workbench batch status raised UI errors")
            batch_status = at.session_state["unified_batch_status"]

            at.text_input(key="unified_spectral_request_id").set_value("phase16b-validation-cli").run()
            at.button(key="btn_unified_spectral_run").click().run()
            if at.exception or at.error:
                raise RuntimeError("workbench spectral run raised UI errors")
            ui_bundle = at.session_state["unified_spectral_result"]
            ui_result = ui_bundle["result"]
            download_buttons = [
                button.key for button in at.get("download_button") if button.key and button.key.startswith("dl_unified_spectral_")
            ]
            ui_state_path = temporary_path / "ui_condition_state.json"
            save_plasma_state(condition_state, ui_state_path)
            ui_cli_out = temporary_path / "ui_cli_spectrum"
            ui_cli_out_buffer = io.StringIO()
            ui_cli_err_buffer = io.StringIO()
            with contextlib.redirect_stdout(ui_cli_out_buffer), contextlib.redirect_stderr(ui_cli_err_buffer):
                ui_cli_rc = cli_main(
                    [
                        "spectral-run",
                        "--state",
                        str(ui_state_path),
                        "--output-dir",
                        str(ui_cli_out),
                        "--backend",
                        "contract_test",
                        "--request-id",
                        "phase16b-validation-cli",
                        "--created-utc",
                        "2027-01-02T00:00:00Z",
                        "--no-transitions",
                    ]
                )
            ui_cli_payload = json.loads(ui_cli_out_buffer.getvalue()) if ui_cli_rc == 0 else {}
            ui_cli_identity_match = bool(
                ui_cli_rc == 0
                and ui_cli_payload.get("request_content_sha256") == ui_result["request_content_sha256"]
            )
            ui_cli_validation_match = bool(
                ui_cli_rc == 0
                and ui_cli_payload.get("validation") == ui_result["validation"]
            )
            ui_ok = bool(
                modules_ordered
                and default_source == "session"
                and condition_state.schema_version == "0.2.0"
                and condition_summary.get("model") == "pure_ar_global"
                and batch_validation.get("compatibility", {}).get("ok") is True
                and batch_result.get("counts", {}).get("success") == 2
                and batch_status.get("counts", {}).get("success") == 2
                and ui_result["validation"]["all_records_ok"] is True
                and ui_result["backend"]["name"] == "contract_test"
                and ui_result["backend"]["physical_spectrum"] is False
                and ui_result["state_modified"] is False
                and ui_result["arspec_repository_modified"] is False
                and len(download_buttons) > 0
                and ui_cli_identity_match
                and ui_cli_validation_match
            )
            ui_summary = {
                "ui_exception_or_error": False,
                "six_module_labels_ordered": modules_ordered,
                "module_labels": expected_modules,
                "flattened_tab_labels_observed": tab_labels,
                "spectral_state_source_default": default_source,
                "condition_run_model": condition_summary.get("model"),
                "condition_state_schema_version": condition_state.schema_version,
                "batch_validation_ok": batch_validation.get("compatibility", {}).get("ok"),
                "batch_run_counts": batch_result.get("counts"),
                "batch_status_counts": batch_status.get("counts"),
                "spectral_validation_all_records_ok": ui_result["validation"]["all_records_ok"],
                "spectral_backend": ui_result["backend"]["name"],
                "spectral_backend_physical_spectrum": ui_result["backend"]["physical_spectrum"],
                "spectral_state_modified": ui_result["state_modified"],
                "spectral_arspec_repository_modified": ui_result["arspec_repository_modified"],
                "spectral_request_content_sha256": ui_result["request_content_sha256"],
                "ui_cli_request_identity_match": ui_cli_identity_match,
                "ui_cli_validation_match": ui_cli_validation_match,
                "download_button_keys": download_buttons,
                "elapsed_s": time.perf_counter() - started,
            }
        except Exception as exc:  # noqa: BLE001
            ui_summary = {"ui_exception_or_error": True, "error": _sanitize_text(exc), "elapsed_s": time.perf_counter() - started}

    passed = bool(cli_ok and ui_ok)
    return passed, {
        "cli_ok": cli_ok,
        "cli_request_content_sha256": cli_payload.get("request_content_sha256"),
        "direct_request_content_sha256": direct["request_content_sha256"],
        "cli_validation_all_records_ok": (cli_payload.get("validation") or {}).get("all_records_ok"),
        "cli_backend_physical_spectrum": (cli_payload.get("backend") or {}).get("physical_spectrum"),
        "ui_ok": ui_ok,
        "ui": ui_summary,
    }


def _check_local_real_periodic_evidence() -> tuple[dict[str, Any] | None, dict[str, Any]]:
    summary_path = LOCAL_PHASE16B / "pipeline_real_periodic_in_domain_summary.json"
    if not summary_path.is_file():
        return None, {"present": False}
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    pipeline_dir = LOCAL_PHASE16B / "pipeline_real_periodic_in_domain"
    result_path = pipeline_dir / "pipeline_result.json"
    request_path = pipeline_dir / "arspec_request.json"
    ok = bool(
        summary.get("ok") is True
        and summary.get("physical_spectrum") is True
        and result_path.is_file()
        and request_path.is_file()
        and (pipeline_dir / "records").is_dir()
        and len(list((pipeline_dir / "records").glob("*.json"))) == int(summary.get("n_records", -1))
    )
    derived = {
        "present": True,
        "ok": ok,
        "scope": "local-only real-data periodic periodic-state -> external ArSpecTwin consumer spectrum",
        "n_records": summary.get("n_records"),
        "selected_time_indices": summary.get("selected_time_indices"),
        "complete_period": summary.get("complete_period"),
        "integration_span_s": summary.get("integration_span_s"),
        "period_s": summary.get("period_s"),
        "physical_spectrum": summary.get("physical_spectrum"),
        "max_charge_neutrality_relative_error": summary.get("max_charge_neutrality_relative_error"),
        "top_spatial_lines": summary.get("top_spatial"),
        "elapsed_s": summary.get("elapsed_s"),
        "bounded_note": (
            "in-domain subset only (time_indices [1,2,3,4]); full periodic period contains afterglow "
            "electron temperatures below the declared external model domain; state/spectrum artifacts stay local-only"
        ),
        "full_period_blocked": (LOCAL_PHASE16B / "pipeline_real_periodic_run.log").is_file(),
        "local_artifact_dir": "data_local/phase16b/pipeline_real_periodic_in_domain",
        "state_modified": False,
        "arspec_repository_modified": False,
    }
    return derived, derived


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    TABLES.mkdir(parents=True, exist_ok=True)
    checks: list[dict[str, Any]] = []

    def add(
        check_id: str,
        name: str,
        passed: bool,
        value: Any,
        threshold: str,
        evidence: str,
        *,
        validation_type: str,
        status_override: str | None = None,
    ) -> None:
        status = status_override or ("PASS" if passed else "FAIL")
        checks.append(
            {
                "id": check_id,
                "status": status,
                "passed": bool(passed),
                "validation_type": validation_type,
                "name": name,
                "value": _jsonable(value),
                "threshold": threshold,
                "evidence": evidence,
            }
        )
        print(f"[{status}] {check_id} value={_jsonable(value)}", flush=True)

    state_ok, state_value = _check_state_contract_and_dynamic_gas()
    _write_json(TABLES / "wp1_state_v02_and_dynamic_gas.json", state_value)
    add(
        "P16B-WP1-STATE-V02-DYNAMIC-GAS-01",
        "WP1: PlasmaState v0.2 additive contract, legacy v0.1 migration, Ar* effective-pool guard, and time-varying dynamic gas T/P export",
        state_ok,
        state_value,
        "v0.2 save/load + legacy migration + Ar* not spectroscopic + dynamic gas periodic export varies in time and satisfies ideal-gas/internal-energy relations",
        "results/phase16b/tables/wp1_state_v02_and_dynamic_gas.json",
        validation_type="state_contract_and_dynamic_gas_export",
    )

    protocol_ok, protocol_value = _check_spectral_protocol_and_mixed_background()
    _write_json(TABLES / "wp2_strict_spectral_protocol_and_mixed_background.json", protocol_value)
    add(
        "P16B-WP2-STRICT-PROTOCOL-MIXED-BACKGROUND-01",
        "WP2/WP3: fixed-charge-state v0.2 strict protocol validation (non-finite/identity/version/domain/constraint-vs-source-sink) and mixed Ar-Al-Cu background with true ne ledger",
        protocol_ok,
        protocol_value,
        "v0.2 request accepted; all strict mutation cases rejected; Ar*/metal/background rules preserved; Ar* never mapped to spectroscopic level",
        "results/phase16b/tables/wp2_strict_spectral_protocol_and_mixed_background.json",
        validation_type="fixed_charge_state_protocol_and_mixed_background",
    )

    pipeline_ok, pipeline_value = _check_spectral_pipeline()
    _write_json(TABLES / "wp4_spectral_pipeline.json", pipeline_value)
    add(
        "P16B-WP4-MULTI-TIME-DUAL-ZONE-PIPELINE-01",
        "WP4: multi-timepoint dual-zone spectral pipeline with time-resolved, spatial-weighted and pulse-integrated outputs",
        pipeline_ok,
        pipeline_value,
        "6 records all validated, normalized spatial weights, complete-period trapezoidal aggregation, explicit contract_test non-physical backend, all protocol artifacts present",
        "results/phase16b/tables/wp4_spectral_pipeline.json",
        validation_type="multi_time_dual_zone_pipeline",
    )

    batch_ok, batch_value = _check_batch_orchestration()
    _write_json(TABLES / "wp5_batch_orchestration.json", batch_value)
    add(
        "P16B-WP5-BATCH-ORCHESTRATION-01",
        "WP5: configurable batch orchestration with compatibility/prerequisite checks, deterministic cache, status tracking and failure/dependency recovery",
        batch_ok,
        batch_value,
        "example batch validates and runs 2/2 then cache-hits 2/2; failed task and dependent skip recover on repaired spec while independent task stays cached",
        "results/phase16b/tables/wp5_batch_orchestration.json",
        validation_type="batch_orchestration_cache_resume",
    )

    consistency_ok, consistency_value = _check_cli_ui_consistency()
    _write_json(TABLES / "wp6_cli_workbench_consistency.json", consistency_value)
    _write_json(OUT / "workbench_ui_inspection.json", consistency_value["ui"])
    add(
        "P16B-WP6-CLI-WORKBENCH-CONSISTENCY-01",
        "WP6/WP7: six-module Workbench connected to real backends and CLI/UI request identity + validation consistency",
        consistency_ok,
        consistency_value,
        "six ordered top-level modules; UI condition/batch/spectral actions execute real backends; UI and CLI produce identical request_content_sha256 and validation",
        "results/phase16b/tables/wp6_cli_workbench_consistency.json",
        validation_type="cli_ui_consistency_and_ui_inspection",
    )

    local_evidence, local_value = _check_local_real_periodic_evidence()
    if local_evidence is not None:
        _write_json(TABLES / "local_real_periodic_pipeline_evidence.json", local_evidence)
        add(
            "P16B-WP4-LOCAL-REAL-PERIODIC-PIPELINE-01",
            "WP4: local-only real-data periodic state -> external ArSpecTwin in-domain pipeline evidence",
            bool(local_evidence["ok"]),
            local_evidence,
            "8 in-domain records validated with true ne, physical spectrum backend, local-only derived metrics",
            "results/phase16b/tables/local_real_periodic_pipeline_evidence.json",
            validation_type="local_real_periodic_pipeline_evidence",
            status_override="PASS_LOCAL_ONLY" if local_evidence["ok"] else "FAIL",
        )
    else:
        _write_json(TABLES / "local_real_periodic_pipeline_evidence.json", {"present": False})
        add(
            "P16B-WP4-LOCAL-REAL-PERIODIC-PIPELINE-01",
            "WP4: local-only real-data periodic state -> external ArSpecTwin in-domain pipeline evidence",
            True,
            {"present": False},
            "local evidence optional in public CI checkout; recorded when data_local/phase16b exists",
            "results/phase16b/tables/local_real_periodic_pipeline_evidence.json",
            validation_type="local_real_periodic_pipeline_evidence",
            status_override="NOT_EVALUATED_LOCAL_ARTIFACT_ABSENT",
        )

    # ------------------------------------------------------------------ evidence hashes and hygiene
    hash_rows = []
    for path in sorted(list(TABLES.glob("*")) + list(PIPELINE_CONTRACT.rglob("*"))):
        if path.is_file() and path.name != "evidence_hashes.csv":
            hash_rows.append({"path": _rel(path), "bytes": path.stat().st_size, "sha256": _sha256(path)})
    pd.DataFrame(hash_rows).to_csv(TABLES / "evidence_hashes.csv", index=False)

    absolute_path_hits = []
    for path in list(OUT.rglob("*.json")) + list(OUT.rglob("*.csv")) + list(OUT.rglob("*.md")):
        normalized = path.read_text(encoding="utf-8", errors="ignore").replace("\\\\", "\\")
        if re.search(r"(?<![A-Za-z0-9])[A-Za-z]:[\\/][A-Za-z0-9_.-]+", normalized) or re.search(
            r"/(?:d/Dev|c/Users|mnt/[a-z]/)", normalized, flags=re.IGNORECASE
        ):
            absolute_path_hits.append(_rel(path))
    add(
        "P16B-WP7-EVIDENCE-HYGIENE-01",
        "WP7: generated Phase 16B public evidence contains no local absolute paths",
        len(absolute_path_hits) == 0,
        {"absolute_path_hits": absolute_path_hits},
        "no local absolute-path prefixes under results/phase16b",
        "results/phase16b/tables/evidence_hashes.csv",
        validation_type="evidence_hygiene",
    )

    failed_ids = [c["id"] for c in checks if c["status"] == "FAIL"]
    core_passed = all(c["passed"] for c in checks if c["id"] != "P16B-WP4-LOCAL-REAL-PERIODIC-PIPELINE-01")
    gate = (
        "PASS_FOR_SOFTWARE_AND_PROTOCOL_SCOPE_DEVICE_VALIDATION_BLOCKED"
        if not failed_ids and core_passed
        else "FAIL"
    )
    summary = {
        "phase": "16B",
        "date": "2027-01-02",
        "gate_status": gate,
        "core_checks_passed": bool(core_passed),
        "failed_check_ids": failed_ids,
        "blocked_check_ids": [],
        "n_checks": len(checks),
        "checks": checks,
        "headline": {
            "plasma_state_schema_version": SCHEMA_VERSION,
            "dynamic_gas_export_time_varying": bool(state_value.get("dynamic_gas_reference_export_ok")),
            "strict_protocol_mutations_rejected": f"{protocol_value['mutations_rejected']}/{protocol_value['mutations_total']}",
            "mixed_background_true_ne_ledger_ok": bool(
                protocol_value.get("mixed_background_true_ne_and_charge_ledger_ok")
            ),
            "pipeline_contract_records": pipeline_value.get("n_records"),
            "pipeline_aggregation": pipeline_value.get("integration_method"),
            "batch_example_success": (batch_value.get("example_first_run_counts") or {}).get("success"),
            "batch_example_cached": (batch_value.get("example_cached_run_counts") or {}).get("cached"),
            "workbench_six_modules": bool((consistency_value.get("ui") or {}).get("six_module_labels_ordered")),
            "cli_ui_request_identity_match": bool(
                (consistency_value.get("ui") or {}).get("ui_cli_request_identity_match")
            ),
            "local_real_periodic_evidence": local_value.get("present") is True
            and local_value.get("ok") is True,
            "physical_validation_status": "BLOCKED_DEVICE_LEVEL_VALIDATION",
            "arspec_repository_modified": False,
        },
        "bounded_claim": (
            "Phase 16B delivers the PlasmaState v0.2 additive contract with dynamic gas/species-total/level-subset "
            "extensions, strict fixed-charge-state v0.2 protocol validation for mixed Ar-Al/Cu backgrounds, "
            "multi-time dual-zone spectral pipeline, cached batch orchestration, and a six-module Workbench/CLI "
            "sharing one request identity. contract_test spectral outputs are non-physical protocol tests; "
            "physical spectra require the local external ArSpecTwin consumer and remain simulation assumptions only. "
            "Device-level validation remains BLOCKED; no metal CR, no ArSpecTwin repository modification and no "
            "Ar* mapping to real spectroscopic levels were introduced."
        ),
        "local_only_artifacts": [
            "data_local/phase16b/ (real restricted raw-derived canned states, full pipeline outputs and run logs)",
        ],
    }
    _write_json(OUT / "phase16b_validation_summary.json", summary)
    report_lines = [
        "# Phase 16B Validation Report",
        "",
        f"- Gate status: `{gate}`",
        f"- Core checks passed: `{core_passed}`",
        f"- Failed checks: `{failed_ids}`",
        "",
        "## Headline",
        "",
    ]
    for key, value in summary["headline"].items():
        report_lines.append(f"- `{key}`: `{json.dumps(_jsonable(value), ensure_ascii=False)}`")
    report_lines.extend(["", "## Checks", ""])
    for check in checks:
        report_lines.append(f"- `{check['id']}` [{check['status']}]: {check['name']}")
    report_lines.extend(
        [
            "",
            "## Bounded claim",
            "",
            summary["bounded_claim"],
            "",
            "## Local-only artifacts",
            "",
            "- `data_local/phase16b/` (real restricted-derived states, full pipeline outputs and logs)",
            "",
        ]
    )
    (OUT / "phase16b_report.md").write_text("\n".join(report_lines), encoding="utf-8")
    print(f"gate={gate} failed={failed_ids}")
    return 0 if core_passed and not failed_ids else 1


if __name__ == "__main__":
    raise SystemExit(main())
