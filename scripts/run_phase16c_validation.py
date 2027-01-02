"""Phase 16C validation: unified contract, EEDF protocol, fingerprints, periodicity, standard cases and platform.

CI-safe validation of WP1-WP7.  Public evidence uses the explicitly labelled
synthetic contract_test spectral backend and software/protocol fixtures.
Local-only real Phase 16A handoff evidence under data_local/phase16c is
recorded when present; device-level validation remains BLOCKED.
"""

from __future__ import annotations

import contextlib
import copy
import importlib.util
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
    BATCH_SPEC_SCHEMA,
    BATCH_SPEC_VERSION,
    run_batch,
)
from pvdplasmatwin.cli import main as cli_main  # noqa: E402
from pvdplasmatwin.fingerprints import (  # noqa: E402
    PIPELINE_FINGERPRINT_SCHEMA,
    arspectwin_code_fingerprint,
    config_fingerprint,
    model_asset_fingerprint,
    package_code_fingerprint,
    path_content_sha256,
    sha256_file,
    sha256_json,
)
from pvdplasmatwin.interop import (  # noqa: E402
    ArspecAdapterError,
    build_arspec_cr_request,
    validate_arspec_cr_request,
)
from pvdplasmatwin.periodicity import (  # noqa: E402
    PERIODICITY_METADATA_SCHEMA,
    build_periodicity_metadata,
    resolve_state_periodicity,
)
from pvdplasmatwin.spectral_consistency import validate_spectral_charge_state_consistency  # noqa: E402
from pvdplasmatwin.spectral_pipeline import run_spectral_pipeline  # noqa: E402
from pvdplasmatwin.standard_cases import run_standard_cases  # noqa: E402
from pvdplasmatwin.state import (  # noqa: E402
    PLASMA_STATE_SEMANTICS_VERSION,
    SCHEMA_VERSION,
    SPECIES_TOTALS_SEMANTICS,
    EEDF,
    PlasmaState,
    Zone,
    load_plasma_state,
    recompute_unified_species_totals,
    save_plasma_state,
)

OUT = ROOT / "results" / "phase16c"
TABLES = OUT / "tables"
STANDARD_CASES_DIR = OUT / "standard_cases"
LOCAL_PHASE16C = ROOT / "data_local" / "phase16c"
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


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(_jsonable(payload), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def _sha256(path: Path) -> str:
    import hashlib

    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _rich_state() -> PlasmaState:
    energy = np.linspace(0.0, 30.0, 61)
    probability = np.exp(-energy / 2.5)
    probability = probability / np.trapezoid(probability, energy)
    eedf = EEDF(
        energy_eV=energy,
        probability_per_eV=probability,
        source="synthetic_validation_only",
        description="synthetic EEDF used only to test EEDF protocol support flags",
    )
    ar_plus = [[1.1e16, 1.1e15]] * 3
    al_plus = [[2.0e15, 5.0e14]] * 3
    ne = [[1.3e16, 1.6e15]] * 3
    groups = {
        "model": "two_group_effective",
        "hot_density_m3": [[1.0e15, 1.0e14]] * 3,
        "cold_density_m3": [[1.2e16, 1.5e15]] * 3,
        "hot_temperature_eV": [[8.0, 8.0]] * 3,
        "cold_temperature_eV": [[2.0, 2.0]] * 3,
    }
    te = [[(1.0e15 * 8.0 + 1.2e16 * 2.0) / 1.3e16, (1.0e14 * 8.0 + 1.5e15 * 2.0) / 1.6e15]] * 3
    return PlasmaState(
        state_id="phase16c-validation-rich-eedf-groups",
        mode="B",
        time_s=[0.0, 1.0e-4, 2.0e-4],
        zones=[Zone(id="IR", volume_m3=0.001), Zone(id="bulk", volume_m3=0.009)],
        species_densities_m3={
            "Ar": [[1.0e20, 5.0e19]] * 3,
            "Ar+": ar_plus,
            "Ar*": [[1.0e14, 5.0e13]] * 3,
            "Al": [[1.0e18, 1.0e18]] * 3,
            "Al+": al_plus,
        },
        electron_density_m3=ne,
        electron_temperature_eV=te,
        gas_pressure_Pa=[[0.5, 0.6]] * 3,
        gas_temperature_K=[[300.0, 320.0]] * 3,
        eedf=eedf,
        electron_groups=groups,
        applicability={"status": "synthetic_benchmark", "device_validation_eligible": False},
        provenance={"validation": "phase16c", "fixture": "rich_eedf_two_group"},
    )


def _base_state(*, provenance: dict | None = None) -> PlasmaState:
    times = [0.0, 1.0e-4, 2.0e-4]
    ar = [[1.0e20, 5.0e19], [1.2e20, 6.0e19], [1.1e20, 5.5e19]]
    ar_plus = [[1.0e16, 1.0e15], [2.0e16, 2.0e15], [1.5e16, 1.5e15]]
    ar_star = [[1.0e14, 5.0e13], [2.0e14, 1.0e14], [1.5e14, 7.0e13]]
    al = [[1.0e18, 1.0e18]] * 3
    al_plus = [[2.0e15, 5.0e14], [3.0e15, 7.0e14], [2.5e15, 6.0e14]]
    ne = [[ar_plus[t][z] + al_plus[t][z] for z in range(2)] for t in range(3)]
    species = {
        "Ar": np.asarray(ar),
        "Ar+": np.asarray(ar_plus),
        "Ar*": np.asarray(ar_star),
        "Al": np.asarray(al),
        "Al+": np.asarray(al_plus),
    }
    totals = recompute_unified_species_totals(
        species,
        None,
        3,
        2,
        element_total_elements=("Ar",),
        include_metal_totals=True,
    )
    return PlasmaState(
        state_id="phase16c-validation-base",
        mode="B",
        time_s=times,
        zones=[Zone(id="IR", volume_m3=0.001), Zone(id="bulk", volume_m3=0.009)],
        species_densities_m3=species,
        electron_density_m3=ne,
        electron_temperature_eV=[[2.5, 2.0], [3.0, 2.2], [2.7, 2.1]],
        gas_pressure_Pa=[[0.5, 0.6], [0.52, 0.62], [0.51, 0.61]],
        gas_temperature_K=[[300.0, 320.0], [310.0, 330.0], [305.0, 325.0]],
        species_totals_m3=totals,
        applicability={"status": "synthetic_benchmark", "device_validation_eligible": False},
        provenance=provenance or {"validation": "phase16c", "fixture": "base"},
    )


def _synthetic_handoff() -> dict[str, Any]:
    times = [0.0, 1.0e-4, 2.0e-4]
    ar = [[1.0e20, 5.0e19]] * 3
    ar_plus = [[1.0e16, 1.0e15]] * 3
    ar_star = [[2.0e14, 1.0e14]] * 3
    return {
        "schema": "pvdplasmatwin_phase16a_periodic_state_handoff",
        "schema_version": "0.1.0",
        "handoff_id": "phase16c-synthetic-validation-handoff",
        "package_version": "0.2.0",
        "source": {"model_class": "SyntheticPhase16CValidation"},
        "periodicity": {
            "time_grid_s": times,
            "period_s": 2.0e-4,
            "periodic_converged": True,
            "n_periods_iterated": 5,
        },
        "derived": {
            "zones": ["IR", "bulk"],
            "species": {
                "Ar": {"values_m3": ar},
                "Ar+": {"values_m3": ar_plus},
                "Ar*": {
                    "values_m3": ar_star,
                    "effective_lumped": True,
                    "is_spectroscopic_level": False,
                },
            },
            "electron_density_m3": [[1.0e16, 1.0e15]] * 3,
            "electron_temperature_eV": [[2.5, 2.0]] * 3,
            # Deliberately legacy ground-only convention: adapter must unify.
            "species_totals_m3": {"Ar_total_neutral": ar, "Ar_total_ion": ar_plus},
        },
        "closure": {"particle": "synthetic"},
        "semantic_guards": {
            "ar_star_is_effective_lumped": True,
            "ar_star_allowed_in_level_populations": False,
            "device_validation_eligible": False,
        },
        "fingerprint": {
            "params": {"volume_ir_m3": 0.001, "volume_bulk_m3": 0.009},
            "target": {"note": "synthetic"},
        },
    }


def _load_consumer_module():
    script = ROOT / "scripts" / "arspec_fixed_charge_state_consumer.py"
    spec = importlib.util.spec_from_file_location("phase16c_validation_consumer", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _check_unified_contract_and_migration() -> tuple[bool, dict[str, Any]]:
    from pvdplasmatwin.interop import phase16a_handoff_to_plasma_state, validate_phase16a_handoff

    state = _base_state()
    with tempfile.TemporaryDirectory() as temporary:
        tmp = Path(temporary)
        manifest_path = save_plasma_state(state, tmp / "unified.json")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        loaded = load_plasma_state(manifest_path)
        ar = loaded.species_densities_m3["Ar"]
        ar_star = loaded.species_densities_m3["Ar*"]
        ar_plus = loaded.species_densities_m3["Ar+"]
        unified_ok = bool(
            manifest["schema_version"] == SCHEMA_VERSION == "0.2.0"
            and manifest["plasma_state_semantics_version"] == PLASMA_STATE_SEMANTICS_VERSION
            and manifest["species_totals_semantics"] == SPECIES_TOTALS_SEMANTICS
            and np.allclose(loaded.species_totals_m3["Ar_total_neutral"], ar + ar_star)
            and np.allclose(loaded.species_totals_m3["Ar_total_ion"], ar_plus)
            and np.allclose(loaded.species_totals_m3["Ar_total"], ar + ar_star + ar_plus)
            and np.allclose(loaded.species_totals_m3["metal_total_neutral"], loaded.species_densities_m3["Al"])
            and np.allclose(loaded.species_totals_m3["metal_total_ion"], loaded.species_densities_m3["Al+"])
        )
        # Cu level-resolved neutral total replaces the Cu neutral sum.
        cu_ground = np.full((3, 2), 1.0e15)
        cu_levels = {"Cu": {"2S1_2_ground": cu_ground, "2D5_2": np.full((3, 2), 1.0e13)}}
        cu_state = PlasmaState(
            state_id="phase16c-validation-cu-levels",
            mode="B",
            time_s=[0.0, 1.0e-4, 2.0e-4],
            zones=[Zone(id="IR", volume_m3=0.001), Zone(id="bulk", volume_m3=0.009)],
            species_densities_m3={
                "Ar": [[1.0e20, 5.0e19]] * 3,
                "Ar+": [[1.0e16, 1.0e15]] * 3,
                "Cu": [[1.0e15, 1.0e15]] * 3,
                "Cu+": [[1.0e14, 1.0e14]] * 3,
            },
            electron_density_m3=[[1.01e16, 1.1e15]] * 3,
            electron_temperature_eV=[[2.5, 2.0]] * 3,
            gas_pressure_Pa=[[0.5, 0.6]] * 3,
            gas_temperature_K=[[300.0, 320.0]] * 3,
            level_populations_m3=cu_levels,
            species_totals_m3={
                "Cu_total_neutral": [[1.01e15, 1.01e15]] * 3,
                "Cu_total_ion": [[1.0e14, 1.0e14]] * 3,
                "metal_total_neutral": [[1.01e15, 1.01e15]] * 3,
                "metal_total_ion": [[1.0e14, 1.0e14]] * 3,
            },
        )
        cu_state.validate()
        cu_total_ok = bool(
            np.allclose(cu_state.species_totals_m3["Cu_total_neutral"], cu_ground + cu_levels["Cu"]["2D5_2"])
            and np.allclose(cu_state.species_totals_m3["metal_total_neutral"], cu_state.species_totals_m3["Cu_total_neutral"])
        )

        # Legacy Phase 16A/B v0.2 manifest with ground-only Ar_total_neutral migrates.
        legacy_manifest = copy.deepcopy(manifest)
        legacy_manifest.pop("plasma_state_semantics_version", None)
        legacy_manifest.pop("species_totals_semantics", None)
        legacy_path = tmp / "legacy_v02.json"
        legacy_manifest["arrays_file"] = legacy_path.with_suffix(".npz").name
        legacy_path.write_text(json.dumps(legacy_manifest, indent=2), encoding="utf-8")
        with np.load(manifest_path.with_suffix(".npz"), allow_pickle=False) as npz:
            arrays = {key: np.asarray(npz[key]) for key in npz.files}
        arrays["species_totals/Ar_total_neutral"] = arrays["species/Ar"]
        np.savez_compressed(legacy_path.with_suffix(".npz"), **arrays)
        migrated = load_plasma_state(legacy_path)
        semantics = migrated.provenance["plasma_state_semantics"]
        legacy_migration_ok = bool(
            np.allclose(migrated.species_totals_m3["Ar_total_neutral"], ar + ar_star)
            and semantics["strategy"] == "unified_species_totals_effective_ar_star_inclusive"
            and semantics["to_semantics_version"] == PLASMA_STATE_SEMANTICS_VERSION
        )
        # Declared unified but stale data is rejected rather than silently rewritten.
        stale_manifest = copy.deepcopy(manifest)
        stale_path = tmp / "stale_unified.json"
        stale_manifest["arrays_file"] = stale_path.with_suffix(".npz").name
        stale_path.write_text(json.dumps(stale_manifest, indent=2), encoding="utf-8")
        arrays["species_totals/Ar_total_neutral"] = arrays["species/Ar"]
        np.savez_compressed(stale_path.with_suffix(".npz"), **arrays)
        stale_rejected = False
        try:
            load_plasma_state(stale_path)
        except ValueError as exc:
            stale_rejected = "unified Phase 16C semantics" in str(exc)

    ar_star_level_rejected = False
    try:
        PlasmaState(
            state_id="bad-ar-star-level",
            mode="B",
            time_s=[0.0],
            zones=[Zone(id="IR", volume_m3=0.001)],
            species_densities_m3={"Ar": [[1.0e20]], "Ar+": [[1.0e16]]},
            electron_density_m3=[[1.0e16]],
            electron_temperature_eV=[[2.5]],
            gas_pressure_Pa=[[0.5]],
            gas_temperature_K=[[300.0]],
            level_populations_m3={"Ar": {"Ar*": [[1.0e14]]}},
        )
    except ValueError:
        ar_star_level_rejected = True

    handoff = _synthetic_handoff()
    validate_phase16a_handoff(handoff)
    adapter_state = phase16a_handoff_to_plasma_state(handoff)
    adapter_ok = bool(
        np.allclose(
            adapter_state.species_totals_m3["Ar_total_neutral"],
            adapter_state.species_densities_m3["Ar"] + adapter_state.species_densities_m3["Ar*"],
        )
        and adapter_state.provenance["plasma_state_semantics"]["strategy"]
        == "unified_species_totals_effective_ar_star_inclusive"
        and adapter_state.provenance["periodicity"]["schema"] == PERIODICITY_METADATA_SCHEMA
        and resolve_state_periodicity(adapter_state, [0, 1, 2])["complete_period"] is True
    )
    tampered = copy.deepcopy(handoff)
    tampered["derived"]["level_populations_m3"] = {"Ar": {"Ar*": [[1.0e14]] * 3}}
    ar_star_handoff_rejected = False
    try:
        validate_phase16a_handoff(tampered)
    except ArspecAdapterError as exc:
        ar_star_handoff_rejected = "Ar*" in str(exc)

    passed = bool(
        unified_ok
        and cu_total_ok
        and legacy_migration_ok
        and stale_rejected
        and ar_star_level_rejected
        and adapter_ok
        and ar_star_handoff_rejected
    )
    return passed, {
        "schema_version": SCHEMA_VERSION,
        "plasma_state_semantics_version": PLASMA_STATE_SEMANTICS_VERSION,
        "species_totals_semantics": SPECIES_TOTALS_SEMANTICS,
        "unified_ar_total_neutral_includes_effective_ar_star": unified_ok,
        "level_resolved_cu_neutral_total_replaces_sum": cu_total_ok,
        "legacy_v02_ground_only_ar_total_migrated": legacy_migration_ok,
        "declared_unified_stale_totals_rejected": stale_rejected,
        "effective_ar_star_rejected_as_spectroscopic_level": ar_star_level_rejected,
        "phase16a_handoff_adapter_unified": adapter_ok,
        "phase16a_handoff_ar_star_level_rejected": ar_star_handoff_rejected,
    }


def _check_eedf_protocol() -> tuple[bool, dict[str, Any]]:
    state = _rich_state()
    request = build_arspec_cr_request(state, request_id="phase16c-validation-eedf")
    validate_arspec_cr_request(request)
    eedf = request["eedf"]
    record = request["records"][0]
    request_ok = bool(
        eedf["protocol_version"] == "phase16c_v1"
        and eedf["representation"] == "tabulated_eedf_plus_two_group_effective"
        and eedf["tabulated_eedf_available"] is True
        and eedf["electron_groups_available"] is True
        and eedf["single_temperature_consumers_must_not_silently_ignore_groups"] is True
        and eedf["single_temperature_consumers_must_record_approximation"] is True
        and eedf["single_temperature_approx_is_real_eedf_support"] is False
        and record["eedf"]["representation"] == "tabulated_eedf_plus_two_group_effective"
        and record["electron_groups"]["available"] is True
        and record["electron_groups"]["real_group_support"] is True
        and record["electron_groups"]["is_single_mean_temperature"] is False
    )
    forged = copy.deepcopy(request)
    forged["eedf"]["representation"] = "scalar_mean_temperature_only"
    forged_rejected = False
    try:
        validate_arspec_cr_request(forged)
    except ArspecAdapterError:
        forged_rejected = True

    consumer = _load_consumer_module()
    policy_refusals = {}
    for policy, message in (
        ("auto_strict", "auto_strict refuses silent"),
        ("require_tabulated_eedf", "does not consume tabulated EEDF"),
        ("require_two_group_effective", "two-group"),
    ):
        refused = False
        try:
            consumer._validate_and_resolve_eedf_protocol(request, record, policy)
        except SystemExit as exc:
            refused = message in str(exc)
        policy_refusals[policy] = refused
    acknowledged = consumer._validate_and_resolve_eedf_protocol(
        request, record, "acknowledged_mean_temperature_approximation"
    )
    acknowledgment_ok = bool(
        acknowledged["explicit_approximation_acknowledged"] is True
        and acknowledged["policy"] == "acknowledged_mean_temperature_approximation"
        and any("approximation" in item for item in acknowledged["warnings"])
        and acknowledged["protocol_active"] is True
        and acknowledged["representation"] == "tabulated_eedf_plus_two_group_effective"
    )

    scalar_state = PlasmaState(
        state_id="phase16c-validation-scalar-only",
        mode="B",
        time_s=[0.0],
        zones=[Zone(id="IR", volume_m3=0.001)],
        species_densities_m3={"Ar": [[1.0e20]], "Ar+": [[1.0e16]], "Al": [[1.0e18]], "Al+": [[1.0e15]]},
        electron_density_m3=[[1.1e16]],
        electron_temperature_eV=[[2.5]],
        gas_pressure_Pa=[[0.5]],
        gas_temperature_K=[[300.0]],
    )
    scalar_request = build_arspec_cr_request(scalar_state, request_id="phase16c-validation-scalar")
    scalar_ok = bool(
        scalar_request["eedf"]["representation"] == "scalar_mean_temperature_only"
        and scalar_request["eedf"]["tabulated_eedf_available"] is False
        and scalar_request["eedf"]["electron_groups_available"] is False
        and consumer._validate_and_resolve_eedf_protocol(
            scalar_request, scalar_request["records"][0], "auto_strict"
        )["explicit_approximation_acknowledged"]
        is True
    )

    with tempfile.TemporaryDirectory() as temporary:
        out_dir = Path(temporary) / "rich_contract"
        result = run_spectral_pipeline(
            state,
            backend="contract_test",
            request_id="phase16c-validation-eedf",
            created_utc="2027-01-02T00:00:00Z",
            time_indices=[0],
            zone_ids=["IR"],
            output_dir=out_dir,
            include_transitions=False,
        )
        pipeline_ok = bool(
            result["validation"]["all_records_ok"] is True
            and result["validation"]["eedf_protocol_records"] == 1
            and result["validation"]["fingerprints_verified_records"] == 1
            and result["backend"]["physical_spectrum"] is False
        )
        pipeline_request = json.loads((out_dir / "arspec_request.json").read_text(encoding="utf-8"))
        response = json.loads((out_dir / "records" / "record_0000_IR.json").read_text(encoding="utf-8"))
        check = validate_spectral_charge_state_consistency(pipeline_request, response)
        extension_ok = bool(
            check["ok"]
            and check["eedf_protocol"]["mean_temperature_approximation_acknowledged"] is True
            and check["eedf_protocol"]["tabulated_eedf_consumed"] is False
            and check["eedf_protocol"]["electron_groups_consumed"] is False
        )
        silent = copy.deepcopy(response)
        silent["eedf_protocol"]["mean_temperature_approximation_acknowledged"] = False
        silent["eedf_protocol"]["warnings"] = []
        silent_check = validate_spectral_charge_state_consistency(pipeline_request, silent)
        silent_rejected = bool(
            not silent_check["ok"]
            and any("silently ignored" in item for item in silent_check["failures"])
            and any("warnings must explicitly record" in item for item in silent_check["failures"])
        )
        bad_policy = copy.deepcopy(response)
        bad_policy["eedf_protocol"]["policy"] = "require_two_group_effective"
        policy_check = validate_spectral_charge_state_consistency(pipeline_request, bad_policy)
        bad_policy_rejected = bool(
            not policy_check["ok"] and any("policy" in item for item in policy_check["failures"])
        )

    passed = bool(
        request_ok
        and forged_rejected
        and all(policy_refusals.values())
        and acknowledgment_ok
        and scalar_ok
        and pipeline_ok
        and extension_ok
        and silent_rejected
        and bad_policy_rejected
    )
    return passed, {
        "request_protocol_version": eedf["protocol_version"],
        "request_representation": eedf["representation"],
        "request_flags_ok": request_ok,
        "forged_representation_rejected": forged_rejected,
        "consumer_policy_refusals": policy_refusals,
        "acknowledged_approximation_recorded": acknowledgment_ok,
        "scalar_only_auto_strict_ok": scalar_ok,
        "contract_test_pipeline_eedf_validation_ok": pipeline_ok,
        "strict_response_extension_validation_ok": extension_ok,
        "silent_ignore_rejected": silent_rejected,
        "bad_policy_mismatch_rejected": bad_policy_rejected,
    }


def _check_fingerprints_and_cache() -> tuple[bool, dict[str, Any]]:
    package = package_code_fingerprint()
    helper_ok = bool(
        package["fingerprint_schema"] == PIPELINE_FINGERPRINT_SCHEMA
        and len(package["package_code_sha256"]) == 64
        and package["python_file_count"] > 10
    )
    with tempfile.TemporaryDirectory() as temporary:
        tmp = Path(temporary)
        model_dir = tmp / "assets" / "demo_model"
        model_dir.mkdir(parents=True)
        dataset = model_dir / "dataset.json"
        dataset.write_text('{"version": 1}\n', encoding="utf-8")
        first_asset = model_asset_fingerprint(tmp / "assets", "demo_model")
        dataset.write_text('{"version": 2}\n', encoding="utf-8")
        second_asset = model_asset_fingerprint(tmp / "assets", "demo_model")
        asset_ok = bool(
            first_asset["asset_present"] is True
            and len(first_asset["asset_content_sha256"]) == 64
            and second_asset["asset_content_sha256"] != first_asset["asset_content_sha256"]
            and path_content_sha256(model_dir)["content_sha256"] == second_asset["asset_content_sha256"]
        )

        arspec_src = tmp / "ArSpecLike" / "src" / "arspectwin"
        arspec_src.mkdir(parents=True)
        (arspec_src.parents[1] / "pyproject.toml").write_text('version = "9.9.9-demo"\n', encoding="utf-8")
        module = arspec_src / "__init__.py"
        module.write_text("VALUE = 1\n", encoding="utf-8")
        first_code = arspectwin_code_fingerprint(arspec_src.parent)
        module.write_text("VALUE = 2\n", encoding="utf-8")
        second_code = arspectwin_code_fingerprint(arspec_src.parent)
        code_ok = bool(
            first_code["provided"] is True
            and first_code["version"] == "9.9.9-demo"
            and len(first_code["code_sha256"]) == 64
            and second_code["code_sha256"] != first_code["code_sha256"]
        )
        config_a = {"b": 1, "a": [2, 3]}
        config_b = {"a": [2, 3], "b": 1}
        config_ok = bool(
            config_fingerprint(config_a) == config_fingerprint(config_b) == sha256_json(config_a)
            and config_fingerprint({"a": [2, 4], "b": 1}) != config_fingerprint(config_a)
        )

        repo_config = PURE_AR_CONDITION
        base_config = json.loads(repo_config.read_text(encoding="utf-8"))
        base_config["device_config"] = str((repo_config.parent / base_config["device_config"]).resolve())
        config_path = tmp / "condition_in_place.json"
        config_path.write_text(json.dumps(base_config, indent=2) + "\n", encoding="utf-8")
        spec = {
            "schema": BATCH_SPEC_SCHEMA,
            "schema_version": BATCH_SPEC_VERSION,
            "batch_id": "phase16c-validation-fingerprint-batch",
            "description": "fingerprint cache invalidation",
            "defaults": {"max_retries": 0},
            "tasks": [
                {
                    "task_id": "cond",
                    "kind": "condition",
                    "config_path": str(config_path),
                    "output_subdir": "cond",
                }
            ],
        }
        spec_path = tmp / "batch.json"
        spec_path.write_text(json.dumps(spec, indent=2) + "\n", encoding="utf-8")
        output_dir = tmp / "out"
        first_run = run_batch(spec_path, output_dir=output_dir, resume=True)
        first_task = first_run["tasks"]["cond"]
        fingerprints = first_task["fingerprints"]
        cached_run = run_batch(spec_path, output_dir=output_dir, resume=True)
        cache_entries = list((output_dir / "cache" / "entries").glob("*.json"))
        cache_payload = json.loads(cache_entries[0].read_text(encoding="utf-8")) if cache_entries else {}
        cache_ok = bool(
            first_task["status"] == "success"
            and fingerprints["schema"] == PIPELINE_FINGERPRINT_SCHEMA
            and len(fingerprints["config_fingerprint"]) == 64
            and len(fingerprints["package_code_fingerprint"]["package_code_sha256"]) == 64
            and fingerprints["condition_config_sha256"] == sha256_file(config_path)
            and cache_payload.get("fingerprints", {}).get("cache_key") == first_task["cache_key"]
            and cached_run["tasks"]["cond"]["status"] == "cached"
        )
        base_config["parameters"]["power_W"] = float(base_config["parameters"]["power_W"]) + 7.0
        config_path.write_text(json.dumps(base_config, indent=2) + "\n", encoding="utf-8")
        third_run = run_batch(spec_path, output_dir=output_dir, resume=True)
        third_task = third_run["tasks"]["cond"]
        invalidated_ok = bool(
            third_task["status"] == "success"
            and third_task["cache_hit"] is False
            and third_task["cache_key"] != first_task["cache_key"]
            and third_task["fingerprints"]["config_fingerprint"] != fingerprints["config_fingerprint"]
        )

    passed = bool(helper_ok and asset_ok and code_ok and config_ok and cache_ok and invalidated_ok)
    return passed, {
        "fingerprint_schema": PIPELINE_FINGERPRINT_SCHEMA,
        "package_code_fingerprint_ok": helper_ok,
        "model_asset_content_change_detected": asset_ok,
        "external_code_content_change_detected": code_ok,
        "canonical_config_fingerprint_ok": config_ok,
        "batch_cache_hit_with_fingerprints": cache_ok,
        "in_place_config_content_change_invalidates_cache": invalidated_ok,
        "first_cache_key": first_task["cache_key"],
        "after_config_change_cache_key": third_task["cache_key"],
    }


def _check_periodicity_strict() -> tuple[bool, dict[str, Any]]:
    times = [0.0, 1.0e-4, 2.0e-4]
    cases: dict[str, dict[str, Any]] = {}
    no_meta = _base_state()
    resolved = resolve_state_periodicity(no_meta, [0, 1, 2])
    cases["missing_metadata_transient"] = {
        "complete_period": resolved["complete_period"],
        "period_s": resolved["period_s"],
        "reasons": resolved["reasons"],
        "ok": resolved["complete_period"] is False
        and resolved["period_s"] is None
        and "periodicity_metadata_missing" in resolved["reasons"],
    }
    transient_meta = build_periodicity_metadata(times, is_periodic=False, source="validation_transient")
    resolved = resolve_state_periodicity(_base_state(provenance={"periodicity": transient_meta}), [0, 1, 2])
    cases["explicit_transient"] = {
        "complete_period": resolved["complete_period"],
        "ok": resolved["complete_period"] is False
        and "metadata_is_periodic_not_true" in resolved["reasons"],
    }
    unconverged = build_periodicity_metadata(
        times, is_periodic=True, periodic_converged=False, period_s=2.0e-4, source="validation_unconverged"
    )
    resolved = resolve_state_periodicity(_base_state(provenance={"periodicity": unconverged}), [0, 1, 2])
    cases["periodic_not_converged"] = {
        "complete_period": resolved["complete_period"],
        "ok": resolved["complete_period"] is False
        and "metadata_periodic_converged_false" in resolved["reasons"],
    }
    wrong_span = build_periodicity_metadata(
        times, is_periodic=True, periodic_converged=True, period_s=1.0e-4, source="validation_wrong_span"
    )
    resolved = resolve_state_periodicity(_base_state(provenance={"periodicity": wrong_span}), [0, 1, 2])
    cases["wrong_period_span"] = {
        "complete_period": resolved["complete_period"],
        "ok": resolved["complete_period"] is False
        and "state_time_span_does_not_match_declared_period_s" in resolved["reasons"],
    }
    wrong_grid = build_periodicity_metadata(
        [0.0, 1.0e-4, 3.0e-4], is_periodic=True, periodic_converged=True, period_s=2.0e-4
    )
    resolved = resolve_state_periodicity(_base_state(provenance={"periodicity": wrong_grid}), [0, 1, 2])
    cases["metadata_grid_mismatch"] = {
        "complete_period": resolved["complete_period"],
        "ok": resolved["complete_period"] is False
        and "metadata_time_grid_values_mismatch_state" in resolved["reasons"],
    }
    valid = build_periodicity_metadata(
        times, is_periodic=True, periodic_converged=True, period_s=2.0e-4, n_periods_iterated=3, source="validation_valid"
    )
    complete_state = _base_state(provenance={"periodicity": valid})
    resolved = resolve_state_periodicity(complete_state, [0, 1, 2])
    cases["valid_complete_period"] = {
        "complete_period": resolved["complete_period"],
        "period_s": resolved["period_s"],
        "ok": resolved["complete_period"] is True and resolved["period_s"] == 2.0e-4,
    }
    resolved = resolve_state_periodicity(complete_state, [0, 1])
    cases["periodic_subset_not_complete"] = {
        "complete_period": resolved["complete_period"],
        "reasons": resolved["reasons"],
        "ok": resolved["complete_period"] is False
        and any("selected_time_indices_not_full_grid" in item for item in resolved["reasons"]),
    }

    with tempfile.TemporaryDirectory() as temporary:
        out = run_spectral_pipeline(
            no_meta,
            backend="contract_test",
            request_id="phase16c-validation-no-periodicity",
            time_indices=[0, 1, 2],
            zone_ids=["IR"],
            output_dir=Path(temporary) / "no_meta",
            include_transitions=False,
        )
        pipeline_no_meta_ok = bool(
            out["aggregation"]["complete_period"] is False
            and out["aggregation"]["period_s"] is None
            and out["aggregation"]["pulse_integrated"]["applicable"] is False
            and "periodicity_metadata_missing" in out["aggregation"]["periodicity"]["reasons"]
        )
        out_complete = run_spectral_pipeline(
            complete_state,
            backend="contract_test",
            request_id="phase16c-validation-complete",
            time_indices=[0, 1, 2],
            zone_ids=["IR"],
            output_dir=Path(temporary) / "complete",
            include_transitions=False,
        )
        pipeline_complete_ok = bool(
            out_complete["aggregation"]["complete_period"] is True
            and out_complete["aggregation"]["period_s"] == 2.0e-4
            and out_complete["aggregation"]["pulse_integrated"]["applicable"] is True
        )
        out_subset = run_spectral_pipeline(
            complete_state,
            backend="contract_test",
            request_id="phase16c-validation-subset",
            time_indices=[0, 1],
            zone_ids=["IR"],
            output_dir=Path(temporary) / "subset",
            include_transitions=False,
        )
        pipeline_subset_ok = bool(
            out_subset["aggregation"]["complete_period"] is False
            and out_subset["aggregation"]["pulse_integrated"]["applicable"] is False
            and "selected_time_indices_not_full_grid:2_of_3"
            in out_subset["aggregation"]["periodicity"]["reasons"]
        )

    passed = bool(
        all(item["ok"] for item in cases.values())
        and pipeline_no_meta_ok
        and pipeline_complete_ok
        and pipeline_subset_ok
    )
    return passed, {
        "cases": cases,
        "pipeline_missing_metadata_not_complete": pipeline_no_meta_ok,
        "pipeline_valid_complete_period_applicable": pipeline_complete_ok,
        "pipeline_subset_downgraded": pipeline_subset_ok,
    }


def _check_standard_cases() -> tuple[bool, dict[str, Any]]:
    if STANDARD_CASES_DIR.exists():
        shutil.rmtree(STANDARD_CASES_DIR)
    summary = run_standard_cases(
        STANDARD_CASES_DIR,
        backend="contract_test",
        include_transitions=True,
        write_csv=True,
    )
    _write_json(OUT / "phase16c_standard_cases_summary.json", summary)
    by_id = {item["case_id"]: item for item in summary["cases"]}
    steady_ids = ["pure_ar_steady", "ar_al_dcms_mode_b", "ar_cu_dcms_mode_b"]
    steady_ok = all(
        by_id[case_id]["ok"] is True
        and by_id[case_id]["discharge_type"] == "steady_dc"
        and by_id[case_id]["pipeline"]["periodicity"]["complete_period"] is False
        and by_id[case_id]["pipeline"]["pulse_integrated"]["applicable"] is False
        and by_id[case_id]["pipeline"]["pulse_integrated"]["steady_time_averaged_available"] is True
        and by_id[case_id]["periodicity_checks"]["steady_dc_never_labeled_complete_period"] is True
        and by_id[case_id]["pipeline"]["validation"]["all_records_ok"] is True
        and by_id[case_id]["pipeline"]["validation"]["metal_cr_included"] is False
        and by_id[case_id]["pipeline"]["validation"]["effective_ar_star_not_mapped_to_spectroscopic_level"] is True
        for case_id in steady_ids
    )
    hipims = by_id["ar_al_hipims_trapezoid"]
    hipims_ok = bool(
        hipims["ok"] is True
        and hipims["discharge_type"] == "periodic_pulsed"
        and hipims["state"]["n_times"] == 61
        and hipims["state"]["zone_ids"] == ["IR", "bulk"]
        and hipims["pipeline"]["periodicity"]["complete_period"] is True
        and hipims["pipeline"]["periodicity"]["period_s"] == 0.001
        and hipims["pipeline"]["periodicity"]["periodic_converged"] is True
        and hipims["pipeline"]["periodicity"]["is_periodic_declared"] is True
        and hipims["pipeline"]["selection"]["zone_weights_normalized"] == {"IR": 0.25, "bulk": 0.75}
        and hipims["pipeline"]["pulse_integrated"]["applicable"] is True
        and hipims["pipeline"]["pulse_integrated"]["integration_method"] == "trapezoidal"
        and hipims["pipeline"]["pulse_integrated"]["integration_span_s"] == 0.001
        and hipims["pipeline"]["validation"]["n_records"] == 122
        and hipims["pipeline"]["validation"]["n_failed"] == 0
        and hipims["pipeline"]["validation"]["all_records_ok"] is True
        and hipims["pipeline"]["time_resolved"]["zone_transition_counts"] == {"IR": 4, "bulk": 4}
        and len(hipims["pipeline"]["top_integrated_lines"].get("spatial_weighted") or []) >= 1
        and hipims["pipeline"]["state_modified"] is False
        and hipims["pipeline"]["arspec_repository_modified"] is False
    )
    case_ids_ok = [item["case_id"] for item in summary["cases"]] == [
        "pure_ar_steady",
        "ar_al_dcms_mode_b",
        "ar_cu_dcms_mode_b",
        "ar_al_hipims_trapezoid",
    ]
    passed = bool(
        summary["all_ok"] is True
        and summary["n_cases"] == 4
        and summary["n_passed"] == 4
        and summary["n_failed"] == 0
        and case_ids_ok
        and steady_ok
        and hipims_ok
    )
    return passed, {
        "n_cases": summary["n_cases"],
        "n_passed": summary["n_passed"],
        "n_failed": summary["n_failed"],
        "all_ok": summary["all_ok"],
        "case_ids": [item["case_id"] for item in summary["cases"]],
        "steady_cases_never_complete_period": steady_ok,
        "hipims_complete_period_time_zone_pulse_ok": hipims_ok,
        "hipims_period_s": hipims["pipeline"]["periodicity"]["period_s"],
        "hipims_n_records": hipims["pipeline"]["validation"]["n_records"],
        "hipims_zone_weights": hipims["pipeline"]["selection"]["zone_weights_normalized"],
        "hipims_top_spatial_line": (
            (hipims["pipeline"]["top_integrated_lines"].get("spatial_weighted") or [None])[0]
        ),
        "backend": summary["backend"],
        "physical_spectrum_public_standard_cases": False,
        "elapsed_s": summary["elapsed_s"],
        "standard_cases_dir": _rel(STANDARD_CASES_DIR),
    }


def _check_workbench_and_cli() -> tuple[bool, dict[str, Any]]:
    with tempfile.TemporaryDirectory() as temporary:
        tmp = Path(temporary)
        # CLI standard-cases command smoke with one case.
        stdout = io.StringIO()
        stderr = io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            cli_rc = cli_main(
                [
                    "standard-cases",
                    "--case-id",
                    "pure_ar_steady",
                    "--output-dir",
                    str(tmp / "cli_standard_cases"),
                    "--summary-out",
                    str(tmp / "cli_standard_cases_summary.json"),
                    "--backend",
                    "contract_test",
                    "--no-transitions",
                ]
            )
        cli_payload = json.loads(stdout.getvalue()) if cli_rc == 0 and stdout.getvalue().strip() else {}
        cli_summary = (
            json.loads((tmp / "cli_standard_cases_summary.json").read_text(encoding="utf-8"))
            if (tmp / "cli_standard_cases_summary.json").is_file()
            else {}
        )
        cli_ok = bool(
            cli_rc == 0
            and cli_payload.get("all_ok") is True
            and cli_summary.get("n_passed") == 1
            and cli_payload["cases"][0]["complete_period"] is False
            and cli_payload["cases"][0]["pulse_applicable"] is False
        )

        # CLI spectral-run new fields and EEDF policy option on a rich state.
        rich_state_path = tmp / "rich_state.json"
        save_plasma_state(_rich_state(), rich_state_path)
        spectral_out = tmp / "cli_spectral_rich"
        spectral_stdout = io.StringIO()
        spectral_stderr = io.StringIO()
        with contextlib.redirect_stdout(spectral_stdout), contextlib.redirect_stderr(spectral_stderr):
            spectral_rc = cli_main(
                [
                    "spectral-run",
                    "--state",
                    str(rich_state_path),
                    "--output-dir",
                    str(spectral_out),
                    "--backend",
                    "contract_test",
                    "--request-id",
                    "phase16c-validation-cli-rich",
                    "--created-utc",
                    "2027-01-02T00:00:00Z",
                    "--time-indices",
                    "0",
                    "--zone-ids",
                    "IR",
                    "--eedf-policy",
                    "acknowledged_mean_temperature_approximation",
                    "--no-transitions",
                ]
            )
        spectral_payload = (
            json.loads(spectral_stdout.getvalue())
            if spectral_rc == 0 and spectral_stdout.getvalue().strip()
            else {}
        )
        spectral_cli_ok = bool(
            spectral_rc == 0
            and spectral_payload.get("validation", {}).get("all_records_ok") is True
            and spectral_payload.get("validation", {}).get("eedf_protocol_records") == 1
            and "periodicity" in spectral_payload
            and "fingerprints" in spectral_payload
            and "pulse_integrated" in (spectral_payload.get("aggregation") or {})
            and spectral_payload.get("aggregation", {}).get("pulse_integrated", {}).get("applicable") is False
        )

        # Workbench AppTest: six modules, metadata preview/export ZIP, batch failed retry,
        # spectral EEDF policy UI candidate and diagnostics/periodicity display.
        ui_ok = False
        ui_summary: dict[str, Any] = {}
        started = time.perf_counter()
        try:
            from streamlit.testing.v1 import AppTest

            recovery_spec = {
                "schema": BATCH_SPEC_SCHEMA,
                "schema_version": BATCH_SPEC_VERSION,
                "batch_id": "phase16c-validation-ui-recovery",
                "description": "Workbench failed-task retry validation",
                "defaults": {"max_retries": 0},
                "tasks": [
                    {
                        "task_id": "bad_condition",
                        "kind": "condition",
                        "config_path": "missing_config.json",
                        "output_subdir": "bad_condition",
                    },
                    {
                        "task_id": "good_condition",
                        "kind": "condition",
                        "config_path": str(PURE_AR_CONDITION),
                        "output_subdir": "good_condition",
                    },
                ],
            }
            spec_file = tmp / "ui_recovery_spec.json"
            spec_file.write_text(json.dumps(recovery_spec, indent=2), encoding="utf-8")
            batch_out = tmp / "ui_batch"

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

            at.button(key="btn_unified_condition_run").click().run()
            if at.exception or at.error:
                raise RuntimeError("workbench condition run raised UI errors")
            condition_state = at.session_state["unified_condition_state"]
            artifact = at.session_state.get("unified_export_artifact") or {}
            metadata_preview = artifact.get("metadata_preview") or {}
            export_buttons = [
                button.key
                for button in at.get("download_button")
                if button.key and button.key.startswith("dl_unified_")
            ]
            export_ok = bool(
                condition_state.schema_version == "0.2.0"
                and metadata_preview.get("plasma_state_semantics_version")
                == PLASMA_STATE_SEMANTICS_VERSION
                and "periodicity" in metadata_preview
                and "dl_unified_state_json" in export_buttons
                and "dl_unified_state_npz" in export_buttons
                and "dl_unified_state_bundle_zip" in export_buttons
            )
            chart_elements = at.get("vega_lite_chart")
            chart_count = len(chart_elements) if chart_elements else 0
            evolution_select = at.selectbox(key="unified_evolution_choice")
            evolution_ok = bool(evolution_select is not None and chart_count >= 2)

            # Batch failure then UI retry of failed tasks only.
            at.text_input(key="unified_batch_spec_path").set_value(str(spec_file)).run()
            at.text_input(key="unified_batch_output_dir").set_value(str(batch_out)).run()
            at.button(key="btn_unified_batch_run").click().run()
            if at.exception or at.error:
                raise RuntimeError("workbench batch failure run raised UI errors")
            failed_result = at.session_state["unified_batch_result"]
            retry_button = at.button(key="btn_unified_batch_retry_failed")
            retry_enabled_after_failure = bool(retry_button and not retry_button.disabled)
            repaired_spec = copy.deepcopy(recovery_spec)
            repaired_spec["tasks"][0]["config_path"] = str(PURE_AR_CONDITION)
            spec_file.write_text(json.dumps(repaired_spec, indent=2), encoding="utf-8")
            at.button(key="btn_unified_batch_retry_failed").click().run()
            if at.exception or at.error:
                raise RuntimeError("workbench batch retry raised UI errors")
            at.run()
            if at.exception or at.error:
                raise RuntimeError("workbench rerun after batch retry raised UI errors")
            retried_result = at.session_state["unified_batch_result"]
            status_path = batch_out / "batch_status.json"
            retried_status = (
                json.loads(status_path.read_text(encoding="utf-8")) if status_path.is_file() else {}
            )
            retry_disabled_after_recovery = bool(
                at.button(key="btn_unified_batch_retry_failed").disabled
            )
            batch_retry_ok = bool(
                failed_result["tasks"]["bad_condition"]["status"] == "failed"
                and failed_result["tasks"]["good_condition"]["status"] == "success"
                and retry_enabled_after_failure
                and retried_result["tasks"]["bad_condition"]["status"] == "success"
                and retried_result["counts"]["failed"] == 0
                and retried_status.get("tasks", {}).get("bad_condition", {}).get("status") == "success"
                and retried_status.get("tasks", {}).get("good_condition", {}).get("status")
                in {"success", "cached"}
                and retry_disabled_after_recovery
            )

            # Spectral backend policy controls exist when external_consumer selected.
            at.selectbox(key="unified_spectral_backend").set_value("external_consumer").run()
            if at.exception or at.error:
                raise RuntimeError("workbench external backend option raised UI errors")
            policy_box = at.selectbox(key="unified_spectral_eedf_policy")
            policy_options = list(policy_box.options) if policy_box else []
            policy_ui_ok = "auto_strict" in policy_options and (
                "acknowledged_mean_temperature_approximation" in policy_options
            )
            at.selectbox(key="unified_spectral_backend").set_value("contract_test").run()
            at.text_input(key="unified_spectral_request_id").set_value("phase16c-validation-ui-spectral").run()
            at.button(key="btn_unified_spectral_run").click().run()
            if at.exception or at.error:
                raise RuntimeError("workbench spectral run raised UI errors")
            spectral_bundle = at.session_state["unified_spectral_result"]
            ui_result = spectral_bundle["result"]
            spectral_buttons = [
                button.key
                for button in at.get("download_button")
                if button.key and button.key.startswith("dl_unified_spectral_")
            ]
            spectral_ui_ok = bool(
                ui_result["validation"]["all_records_ok"] is True
                and ui_result["validation"]["eedf_protocol_records"] == 1
                and ui_result["validation"]["fingerprints_verified_records"] == 1
                and ui_result["periodicity"]["complete_period"] is False
                and ui_result["aggregation"]["pulse_integrated"]["applicable"] is False
                and ui_result["aggregation"]["pulse_integrated"]["steady_time_averaged_available"] is True
                and ui_result["backend"]["physical_spectrum"] is False
                and "dl_unified_spectral_bundle_zip" in spectral_buttons
                and len([key for key in spectral_buttons if key.endswith("_csv")]) >= 4
            )
            ui_ok = bool(
                modules_ordered
                and export_ok
                and evolution_ok
                and batch_retry_ok
                and policy_ui_ok
                and spectral_ui_ok
            )
            ui_summary = {
                "ui_exception_or_error": False,
                "six_module_labels_ordered": modules_ordered,
                "module_labels": expected_modules,
                "state_export_metadata_preview_ok": export_ok,
                "state_bundle_zip_download_present": "dl_unified_state_bundle_zip" in export_buttons,
                "evolution_chart_count": chart_count,
                "evolution_charts_and_selectbox_ok": evolution_ok,
                "batch_failed_retry_enabled": retry_enabled_after_failure,
                "batch_failed_retry_recovered": batch_retry_ok,
                "batch_failed_retry_disabled_after_recovery": retry_disabled_after_recovery,
                "external_eedf_policy_options": policy_options,
                "spectral_eedf_policy_ui_ok": policy_ui_ok,
                "spectral_periodicity_pulse_and_diagnostics_ok": spectral_ui_ok,
                "spectral_download_button_keys": spectral_buttons,
                "elapsed_s": time.perf_counter() - started,
            }
        except Exception as exc:  # noqa: BLE001
            ui_summary = {
                "ui_exception_or_error": True,
                "error": _sanitize_text(exc),
                "elapsed_s": time.perf_counter() - started,
            }

    passed = bool(cli_ok and spectral_cli_ok and ui_ok)
    return passed, {
        "cli_standard_cases_ok": cli_ok,
        "cli_spectral_run_new_fields_ok": spectral_cli_ok,
        "ui_ok": ui_ok,
        "ui": ui_summary,
    }


def _check_local_aline_handoff() -> tuple[dict[str, Any] | None, dict[str, Any]]:
    summary_path = LOCAL_PHASE16C / "aline_handoff_in_domain_summary.json"
    if not summary_path.is_file():
        return None, {"present": False}
    summary = json.loads(summary_path.read_text(encoding="utf-8"))
    spectra_dir = LOCAL_PHASE16C / "aline_handoff_in_domain" / "spectra"
    result_path = spectra_dir / "pipeline_result.json"
    request_path = spectra_dir / "arspec_request.json"
    record_files = list((spectra_dir / "records").glob("*.json")) if (spectra_dir / "records").is_dir() else []
    validation = (summary.get("pipeline") or {}).get("validation") or {}
    periodicity = (summary.get("pipeline") or {}).get("periodicity") or {}
    pulse = (summary.get("pipeline") or {}).get("pulse_integrated") or {}
    top_spatial = ((summary.get("pipeline") or {}).get("top_integrated_lines") or {}).get("spatial_weighted") or []
    state_range = (summary.get("state") or {}).get("electron_temperature_eV_range") or [None, None]
    source_sha = summary.get("source_handoff_sha256")
    handoff_file = summary.get("source_handoff_file")
    local_handoff_sha_ok = None
    if handoff_file:
        candidate = LOCAL_PHASE16C / handoff_file
        if candidate.is_file():
            local_handoff_sha_ok = _sha256(candidate) == source_sha
    out_of_domain_stderr = LOCAL_PHASE16C / "aline_handoff_out_of_domain_stderr.txt"
    out_of_domain_text = (
        out_of_domain_stderr.read_text(encoding="utf-8", errors="ignore")
        if out_of_domain_stderr.is_file()
        else ""
    )
    out_of_domain_blocked = bool(
        "outside continuous domain" in out_of_domain_text
        and not (LOCAL_PHASE16C / "aline_handoff_out_of_domain_summary.json").is_file()
    )
    ok = bool(
        summary.get("ok") is True
        and validation.get("all_records_ok") is True
        and validation.get("n_records") == 4
        and validation.get("n_failed") == 0
        and validation.get("effective_ar_star_not_mapped_to_spectroscopic_level") is True
        and validation.get("metal_cr_included") is False
        and validation.get("background_ions_ledger_preserved") is True
        and validation.get("eedf_protocol_records") == 4
        and validation.get("fingerprints_verified_records") == 4
        and (summary.get("pipeline") or {}).get("backend", {}).get("physical_spectrum") is True
        and result_path.is_file()
        and request_path.is_file()
        and len(record_files) == 4
        and periodicity.get("complete_period") is False
        and periodicity.get("metadata_present") is True
        and periodicity.get("is_periodic_declared") is True
        and any("selected_time_indices_not_full_grid" in item for item in periodicity.get("reasons") or [])
        and pulse.get("applicable") is False
        and bool(top_spatial)
        and (local_handoff_sha_ok is not False)
    )
    hybrid_blocked = bool(
        state_range[0] is not None
        and state_range[0] < 1.0
        and summary.get("state", {}).get("n_times", 0) > 0
    )
    derived = {
        "present": True,
        "ok": ok,
        "scope": "local-only real Phase 16A handoff -> unified v0.2 adapter -> external ArSpecTwin physical spectrum (in-domain subset)",
        "n_records": validation.get("n_records"),
        "selected_time_indices": ((summary.get("pipeline") or {}).get("selection") or {}).get("selected_time_indices"),
        "complete_period": periodicity.get("complete_period"),
        "periodicity_reasons": periodicity.get("reasons"),
        "pulse_integration_applicable": pulse.get("applicable"),
        "physical_spectrum": (summary.get("pipeline") or {}).get("backend", {}).get("physical_spectrum"),
        "max_charge_neutrality_relative_error": validation.get("max_charge_neutrality_relative_error"),
        "max_constraint_relative_error": validation.get("max_constraint_relative_error"),
        "eedf_protocol_records": validation.get("eedf_protocol_records"),
        "fingerprints_verified_records": validation.get("fingerprints_verified_records"),
        "source_handoff_sha256": source_sha,
        "state_electron_temperature_eV_range": state_range,
        "top_spatial_line": top_spatial[0] if top_spatial else None,
        "elapsed_s": summary.get("elapsed_s"),
        "out_of_domain_rejection_evidence": out_of_domain_blocked,
        "full_period_external_physical_spectrum_status": (
            "BLOCKED_OUT_OF_DECLARED_TE_DOMAIN" if hybrid_blocked else "UNRESOLVED"
        ),
        "full_period_blocked_reason": (
            "afterglow electron temperature minimum is below external model declared Te domain [1.0, 4.5] eV; full 31-point period rejected"
            if hybrid_blocked
            else None
        ),
        "local_artifact_dir": "data_local/phase16c/aline_handoff_in_domain",
        "state_modified": (summary.get("pipeline") or {}).get("state_modified"),
        "arspec_repository_modified": (summary.get("pipeline") or {}).get("arspec_repository_modified"),
        "bounded_note": (
            "Real ArSpecTwin physical spectrum only for the explicitly selected in-domain subset; "
            "not a complete period, not pulse-integrated, not device/experimental validation. State/spectra stay local-only."
        ),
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

    contract_ok, contract_value = _check_unified_contract_and_migration()
    _write_json(TABLES / "wp1_unified_semantics_migration.json", contract_value)
    add(
        "P16C-WP1-UNIFIED-SEMANTICS-MIGRATION-01",
        "WP1: unified PlasmaState v0.2 semantics, legacy migration, Cu level totals and Phase 16A handoff adapter",
        contract_ok,
        contract_value,
        "unified semantics version/schema preserved with Ar_total_neutral inclusive of effective Ar*, legacy ground-only migration + stale declared-unified rejection, Ar* never a level, adapter unified",
        "results/phase16c/tables/wp1_unified_semantics_migration.json",
        validation_type="unified_state_semantics_and_migration",
    )

    eedf_ok, eedf_value = _check_eedf_protocol()
    _write_json(TABLES / "wp2_eedf_protocol_strict.json", eedf_value)
    add(
        "P16C-WP2-EEDF-PROTOCOL-STRICT-01",
        "WP2: EEDF/two-group protocol with explicit support flags and strict consumer acknowledgment policies",
        eedf_ok,
        eedf_value,
        "protocol phase16c_v1 records real support vs mean-temperature approximation; auto_strict/require_tabulated/require_two_group refuse silent collapse; acknowledgement recorded and validated",
        "results/phase16c/tables/wp2_eedf_protocol_strict.json",
        validation_type="eedf_protocol_and_policy",
    )

    fp_ok, fp_value = _check_fingerprints_and_cache()
    _write_json(TABLES / "wp3_fingerprints_cache.json", fp_value)
    add(
        "P16C-WP3-FINGERPRINT-CACHE-INVALIDATION-01",
        "WP3: content/code/config fingerprints and batch cache invalidation on in-place config content change",
        fp_ok,
        fp_value,
        "package/model/external code/config fingerprints recorded; batch cache hit includes fingerprints; changed config content changes fingerprint/cache key and reruns",
        "results/phase16c/tables/wp3_fingerprints_cache.json",
        validation_type="fingerprints_and_cache_invalidation",
    )

    period_ok, period_value = _check_periodicity_strict()
    _write_json(TABLES / "wp4_periodicity_strict.json", period_value)
    add(
        "P16C-WP4-PERIODICITY-STRICT-01",
        "WP4: strict explicit periodicity metadata resolver; transients/subsets never labeled complete periods",
        period_ok,
        period_value,
        "missing/transient/unconverged/wrong-span/wrong-grid/subset all resolve complete_period=false with explicit reasons; only consistent full-grid periodic metadata gives complete_period=true",
        "results/phase16c/tables/wp4_periodicity_strict.json",
        validation_type="strict_periodicity_resolution",
    )

    standard_ok, standard_value = _check_standard_cases()
    _write_json(TABLES / "wp5_four_standard_cases.json", standard_value)
    add(
        "P16C-WP5-FOUR-STANDARD-CASES-01",
        "WP5: four standard cases (pure Ar, Ar-Al DCMS, Ar-Cu DCMS, Ar-Al HiPIMS) with time/zone/pulse integration",
        standard_ok,
        standard_value,
        "all 4 contract_test standard cases pass; steady DC never complete period and pulse not applicable; HiPIMS complete period with 61x2 records, normalized weights and trapezoidal pulse integration",
        "results/phase16c/tables/wp5_four_standard_cases.json",
        validation_type="standard_cases_spectral_pipeline",
    )

    ui_ok, ui_value = _check_workbench_and_cli()
    _write_json(TABLES / "wp6_workbench_cli_end_to_end.json", ui_value)
    add(
        "P16C-WP6-WORKBENCH-CLI-END-TO-END-01",
        "WP6: six-module Workbench enhancements (export bundle, diagnostics, failed-task retry, EEDF policy UI) and CLI standard/spectral commands",
        ui_ok,
        ui_value,
        "Workbench AppTest shows ordered six modules, state metadata preview + ZIP, evolution charts, failed-task retry recovery, external EEDF policy UI, spectral periodicity/pulse/diagnostics; CLI standard-cases and rich spectral-run fields work",
        "results/phase16c/tables/wp6_workbench_cli_end_to_end.json",
        validation_type="workbench_cli_end_to_end",
    )

    local_evidence, local_value = _check_local_aline_handoff()
    if local_evidence is not None:
        _write_json(TABLES / "local_aline_handoff_spectral_evidence.json", local_evidence)
        add(
            "P16C-WP5-LOCAL-ALINE-HANDOFF-01",
            "WP5: local-only real Phase 16A handoff -> unified adapter -> external ArSpecTwin in-domain physical spectral evidence",
            bool(local_evidence["ok"]),
            local_evidence,
            "in-domain subset records validated with physical spectrum backend, real fingerprints/EEDF protocol; full period explicitly blocked below declared Te domain; artifacts stay local-only",
            "results/phase16c/tables/local_aline_handoff_spectral_evidence.json",
            validation_type="local_real_aline_handoff_spectral_evidence",
            status_override="PASS_LOCAL_ONLY" if local_evidence["ok"] else "FAIL",
        )
    else:
        _write_json(TABLES / "local_aline_handoff_spectral_evidence.json", {"present": False})
        add(
            "P16C-WP5-LOCAL-ALINE-HANDOFF-01",
            "WP5: local-only real Phase 16A handoff -> unified adapter -> external ArSpecTwin in-domain physical spectral evidence",
            True,
            {"present": False},
            "local evidence optional in public CI checkout; recorded when data_local/phase16c exists",
            "results/phase16c/tables/local_aline_handoff_spectral_evidence.json",
            validation_type="local_real_aline_handoff_spectral_evidence",
            status_override="NOT_EVALUATED_LOCAL_ARTIFACT_ABSENT",
        )

    # Platform / installability / CLI metadata check.
    info_stdout = io.StringIO()
    info_stderr = io.StringIO()
    with contextlib.redirect_stdout(info_stdout), contextlib.redirect_stderr(info_stderr):
        info_rc = cli_main(["info"])
    info_payload = json.loads(info_stdout.getvalue()) if info_rc == 0 and info_stdout.getvalue().strip() else {}
    pyproject_text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    platform_ok = bool(
        info_rc == 0
        and info_payload.get("package") == "pvdplasmatwin"
        and info_payload.get("plasma_state_schema") == SCHEMA_VERSION
        and "16C" in str(info_payload.get("phase", ""))
        and 'pvdplasmatwin = "pvdplasmatwin.cli:main"' in pyproject_text
        and "numpy" in pyproject_text
    )
    _write_json(TABLES / "wp7_platform_installability.json", {"cli_info": info_payload, "platform_ok": platform_ok})
    add(
        "P16C-WP7-PLATFORM-INSTALLABILITY-01",
        "WP7: CLI info metadata, package entrypoint/dependencies and reproducible public standard-case evidence",
        platform_ok,
        {"cli_phase": info_payload.get("phase"), "package_version": info_payload.get("version")},
        "CLI info advertises Phase 16C scope and schema; pyproject entrypoint/dependencies intact; standard-case evidence reproducible",
        "results/phase16c/tables/wp7_platform_installability.json",
        validation_type="platform_metadata_and_installability",
    )

    # Evidence hashes and public hygiene.
    hash_rows = []
    for path in sorted(list(TABLES.glob("*")) + list(STANDARD_CASES_DIR.rglob("*"))):
        if path.is_file() and path.name not in {"evidence_hashes.csv"}:
            if "/records/" in f"/{_rel(path)}":
                continue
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
        "P16C-WP7-EVIDENCE-HYGIENE-01",
        "WP7: generated Phase 16C public evidence contains no local absolute paths",
        len(absolute_path_hits) == 0,
        {"absolute_path_hits": absolute_path_hits},
        "no local absolute-path prefixes under results/phase16c",
        "results/phase16c/tables/evidence_hashes.csv",
        validation_type="evidence_hygiene",
    )

    local_check_id = "P16C-WP5-LOCAL-ALINE-HANDOFF-01"
    failed_ids = [c["id"] for c in checks if c["status"] == "FAIL"]
    core_passed = all(c["passed"] for c in checks if c["id"] != local_check_id)
    gate = (
        "PASS_FOR_SOFTWARE_PLATFORM_AND_SYNTHETIC_BENCHMARK_SCOPE_PHYSICAL_VALIDATION_BLOCKED"
        if not failed_ids and core_passed
        else "FAIL"
    )
    blocked_ids = ["DEVICE_LEVEL_PHYSICAL_VALIDATION_BLOCKED"]
    if local_evidence is not None and local_evidence.get("full_period_external_physical_spectrum_status") == (
        "BLOCKED_OUT_OF_DECLARED_TE_DOMAIN"
    ):
        blocked_ids.append("ALINE_FULL_PERIOD_EXTERNAL_PHYSICAL_SPECTRUM_BLOCKED_OUT_OF_DECLARED_TE_DOMAIN")
    summary = {
        "phase": "16C",
        "date": "2027-01-02",
        "gate_status": gate,
        "core_checks_passed": bool(core_passed),
        "failed_check_ids": failed_ids,
        "blocked_check_ids": blocked_ids,
        "n_checks": len(checks),
        "checks": checks,
        "headline": {
            "plasma_state_schema_version": SCHEMA_VERSION,
            "plasma_state_semantics_version": PLASMA_STATE_SEMANTICS_VERSION,
            "periodicity_metadata_schema": PERIODICITY_METADATA_SCHEMA,
            "fingerprint_schema": PIPELINE_FINGERPRINT_SCHEMA,
            "unified_contract_and_migration": contract_ok,
            "eedf_protocol_strict": eedf_ok,
            "fingerprints_and_cache_invalidation": fp_ok,
            "periodicity_strict": period_ok,
            "standard_cases_public_passed": f"{standard_value.get('n_passed')}/{standard_value.get('n_cases')}",
            "standard_cases_backend": standard_value.get("backend"),
            "standard_cases_physical_spectrum": standard_value.get("physical_spectrum_public_standard_cases"),
            "hipims_complete_period": standard_value.get("hipims_complete_period_time_zone_pulse_ok"),
            "workbench_cli_end_to_end": ui_ok,
            "local_real_aline_handoff_evidence": bool(
                local_evidence is not None and local_evidence.get("ok") is True
            ),
            "local_real_aline_full_period_spectrum_status": (
                local_evidence.get("full_period_external_physical_spectrum_status")
                if local_evidence is not None
                else "NOT_EVALUATED_LOCAL_ARTIFACT_ABSENT"
            ),
            "physical_validation_status": "BLOCKED_DEVICE_LEVEL_VALIDATION",
            "arspec_repository_modified": False,
        },
        "bounded_claim": (
            "Phase 16C delivers a unified PlasmaState v0.2 semantics contract with legacy migration and a Phase 16A "
            "handoff adapter, a strict EEDF/two-group protocol that distinguishes real support from acknowledged "
            "mean-temperature approximation, content/code/config fingerprints for cache invalidation, strict explicit "
            "periodicity resolution, time/zone/pulse-integrated spectral pipeline on four standard cases, enhanced "
            "six-module Workbench task recovery/diagnostics/export, and CLI/packaging/smoke closure. Public standard-case "
            "spectra use the synthetically labelled contract_test backend and are not physical spectra. Real physical "
            "spectra require the local read-only external ArSpecTwin consumer; only an explicitly selected in-domain "
            "subset of the real Phase 16A handoff was run locally and is not a complete period or pulse integral. The "
            "full period is blocked because afterglow electron temperatures fall below the declared external model "
            "domain. No metal CR, no ArSpecTwin repository modification and no Ar* mapping to real spectroscopic levels "
            "were introduced. Device-level physical validation remains BLOCKED."
        ),
        "local_only_artifacts": [
            "data_local/phase16c/ (real Phase 16A handoff-derived states, external ArSpecTwin spectra, caches and logs)",
        ],
    }
    _write_json(OUT / "phase16c_validation_summary.json", summary)

    report_lines = [
        "# Phase 16C Validation Report",
        "",
        f"- Gate status: `{gate}`",
        f"- Core checks passed: `{core_passed}`",
        f"- Failed checks: `{failed_ids}`",
        f"- Blocked items: `{blocked_ids}`",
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
            "- `data_local/phase16c/` (real restricted-derived states, full pipeline outputs and logs)",
            "",
        ]
    )
    (OUT / "phase16c_report.md").write_text("\n".join(report_lines), encoding="utf-8")
    print(f"gate={gate} failed={failed_ids}")
    return 0 if core_passed and not failed_ids else 1


if __name__ == "__main__":
    raise SystemExit(main())
