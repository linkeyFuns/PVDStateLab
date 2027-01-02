"""Phase 16C platform tests: unified semantics, EEDF protocol, fingerprints, periodicity."""

from __future__ import annotations

import copy
import importlib.util
import json
from pathlib import Path

import numpy as np
import pytest

from pvdplasmatwin.fingerprints import (
    PIPELINE_FINGERPRINT_SCHEMA,
    arspectwin_code_fingerprint,
    config_fingerprint,
    model_asset_fingerprint,
    package_code_fingerprint,
    path_content_sha256,
    sha256_file,
    sha256_json,
)
from pvdplasmatwin.interop import (
    ArspecAdapterError,
    arspec_request_content_sha256,
    build_arspec_cr_request,
    load_arspec_cr_request,
    phase16a_handoff_to_plasma_state,
    validate_arspec_cr_request,
    validate_phase16a_handoff,
)
from pvdplasmatwin.periodicity import (
    PERIODICITY_METADATA_SCHEMA,
    build_periodicity_metadata,
    resolve_state_periodicity,
)
from pvdplasmatwin.spectral_consistency import validate_spectral_charge_state_consistency
from pvdplasmatwin.spectral_pipeline import run_spectral_pipeline
from pvdplasmatwin.state import (
    PLASMA_STATE_SEMANTICS_VERSION,
    SPECIES_TOTALS_SEMANTICS,
    EEDF,
    PlasmaState,
    Zone,
    load_plasma_state,
    recompute_unified_species_totals,
    save_plasma_state,
)


def _base_state(*, eedf: EEDF | None = None, groups: dict | None = None, provenance: dict | None = None) -> PlasmaState:
    times = [0.0, 1.0e-4, 2.0e-4]
    ar = [[1.0e20, 5.0e19], [1.2e20, 6.0e19], [1.1e20, 5.5e19]]
    ar_plus = [[1.0e16, 1.0e15], [2.0e16, 2.0e15], [1.5e16, 1.5e15]]
    ar_star = [[1.0e14, 5.0e13], [2.0e14, 1.0e14], [1.5e14, 7.0e13]]
    al = [[1.0e18, 1.0e18], [1.0e18, 1.0e18], [1.0e18, 1.0e18]]
    al_plus = [[2.0e15, 5.0e14], [3.0e15, 7.0e14], [2.5e15, 6.0e14]]
    ne = [[ar_plus[t][z] + al_plus[t][z] for z in range(2)] for t in range(3)]
    te = [[2.5, 2.0], [3.0, 2.2], [2.7, 2.1]]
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
        state_id="phase16c-platform-state",
        mode="B",
        time_s=times,
        zones=[Zone(id="IR", volume_m3=0.001), Zone(id="bulk", volume_m3=0.009)],
        species_densities_m3={
            "Ar": ar,
            "Ar+": ar_plus,
            "Ar*": ar_star,
            "Al": al,
            "Al+": al_plus,
        },
        electron_density_m3=ne,
        electron_temperature_eV=te,
        gas_pressure_Pa=[[0.5, 0.6], [0.52, 0.62], [0.51, 0.61]],
        gas_temperature_K=[[300.0, 320.0], [310.0, 330.0], [305.0, 325.0]],
        eedf=eedf,
        electron_groups=groups,
        species_totals_m3=totals,
        applicability={"status": "synthetic_benchmark", "device_validation_eligible": False},
        provenance=provenance or {"test": "phase16c_platform"},
    )


def _rich_state() -> PlasmaState:
    energy = np.linspace(0.0, 30.0, 61)
    probability = np.exp(-energy / 2.5)
    probability = probability / np.trapezoid(probability, energy)
    eedf = EEDF(
        energy_eV=energy,
        probability_per_eV=probability,
        source="synthetic_test_only",
        description="synthetic EEDF used only to test protocol support flags",
    )
    groups = {
        "model": "two_group_effective",
        "hot_density_m3": [[1.0e15, 1.0e14], [1.0e15, 1.0e14], [1.0e15, 1.0e14]],
        "cold_density_m3": [[1.2e16, 1.5e15], [1.2e16, 1.5e15], [1.2e16, 1.5e15]],
        "hot_temperature_eV": [[8.0, 8.0], [8.0, 8.0], [8.0, 8.0]],
        "cold_temperature_eV": [[2.0, 2.0], [2.0, 2.0], [2.0, 2.0]],
    }
    # Match state ne/Te means exactly for the two groups.
    ar_plus = [[1.1e16, 1.1e15], [1.1e16, 1.1e15], [1.1e16, 1.1e15]]
    al_plus = [[2.0e15, 5.0e14], [2.0e15, 5.0e14], [2.0e15, 5.0e14]]
    ne = [[1.3e16, 1.6e15], [1.3e16, 1.6e15], [1.3e16, 1.6e15]]
    groups = {
        "model": "two_group_effective",
        "hot_density_m3": [[1.0e15, 1.0e14], [1.0e15, 1.0e14], [1.0e15, 1.0e14]],
        "cold_density_m3": [[1.2e16, 1.5e15], [1.2e16, 1.5e15], [1.2e16, 1.5e15]],
        "hot_temperature_eV": [[8.0, 8.0], [8.0, 8.0], [8.0, 8.0]],
        "cold_temperature_eV": [[2.0, 2.0], [2.0, 2.0], [2.0, 2.0]],
    }
    te = [[(1.0e15 * 8.0 + 1.2e16 * 2.0) / 1.3e16, (1.0e14 * 8.0 + 1.5e15 * 2.0) / 1.6e15]] * 3
    return PlasmaState(
        state_id="phase16c-rich-eedf-groups-state",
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
        provenance={"test": "phase16c_platform_rich"},
    )


def _synthetic_handoff() -> dict:
    times = [0.0, 1.0e-4, 2.0e-4]
    ar = [[1.0e20, 5.0e19]] * 3
    ar_plus = [[1.0e16, 1.0e15]] * 3
    ar_star = [[2.0e14, 1.0e14]] * 3
    return {
        "schema": "pvdplasmatwin_phase16a_periodic_state_handoff",
        "schema_version": "0.1.0",
        "handoff_id": "synthetic-handoff-test",
        "package_version": "0.2.0",
        "source": {"model_class": "SyntheticPhase16A"},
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
            "species_totals_m3": {
                "Ar_total_neutral": ar,
                "Ar_total_ion": ar_plus,
            },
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


def test_unified_v02_semantics_roundtrip_and_level_populations(tmp_path: Path):
    state = _base_state()
    manifest_path = save_plasma_state(state, tmp_path / "unified.json")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["schema_version"] == "0.2.0"
    assert manifest["plasma_state_semantics_version"] == PLASMA_STATE_SEMANTICS_VERSION
    assert manifest["species_totals_semantics"] == SPECIES_TOTALS_SEMANTICS
    loaded = load_plasma_state(manifest_path)
    ar = loaded.species_densities_m3["Ar"]
    ar_star = loaded.species_densities_m3["Ar*"]
    ar_plus = loaded.species_densities_m3["Ar+"]
    assert np.allclose(loaded.species_totals_m3["Ar_total_neutral"], ar + ar_star)
    assert np.allclose(loaded.species_totals_m3["Ar_total_ion"], ar_plus)
    assert np.allclose(loaded.species_totals_m3["Ar_total"], ar + ar_star + ar_plus)

    cu_ground = np.full((3, 2), 1.0e15)
    cu_levels = {
        "Cu": {
            "2S1_2_ground": cu_ground,
            "2D5_2": np.full((3, 2), 1.0e13),
        }
    }
    cu_state = PlasmaState(
        state_id="phase16c-cu-level-state",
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
    assert np.allclose(
        cu_state.species_totals_m3["Cu_total_neutral"], cu_ground + cu_levels["Cu"]["2D5_2"]
    )
    with pytest.raises(ValueError, match="Ar\\*|spectroscopic"):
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


def test_current_semantics_save_load_preserves_provenance_and_request_identity(tmp_path: Path):
    state = _base_state(provenance={"test": "deterministic_request_identity"})
    manifest_path = save_plasma_state(state, tmp_path / "state.json")
    loaded = load_plasma_state(manifest_path)
    assert loaded.provenance == state.provenance
    direct = build_arspec_cr_request(
        state,
        request_id="phase16c-identity",
        created_utc="2027-01-02T00:00:00Z",
        schema_version="0.2.0",
    )
    reloaded = build_arspec_cr_request(
        loaded,
        request_id="phase16c-identity",
        created_utc="2027-01-02T00:00:00Z",
        schema_version="0.2.0",
    )
    assert reloaded["request_content_sha256"] == direct["request_content_sha256"]


def test_legacy_v02_ground_only_ar_total_migration_and_rejection(tmp_path: Path):
    state = _base_state()
    manifest_path = save_plasma_state(state, tmp_path / "legacy_state.json")
    arrays_path = manifest_path.with_suffix(".npz")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    manifest.pop("plasma_state_semantics_version", None)
    manifest.pop("species_totals_semantics", None)
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    with np.load(arrays_path, allow_pickle=False) as npz:
        arrays = {key: np.asarray(npz[key]) for key in npz.files}
    arrays["species_totals/Ar_total_neutral"] = arrays["species/Ar"]
    np.savez_compressed(arrays_path, **arrays)

    migrated = load_plasma_state(manifest_path)
    ar = migrated.species_densities_m3["Ar"]
    ar_star = migrated.species_densities_m3["Ar*"]
    assert np.allclose(migrated.species_totals_m3["Ar_total_neutral"], ar + ar_star)
    semantics = migrated.provenance["plasma_state_semantics"]
    assert semantics["to_semantics_version"] == PLASMA_STATE_SEMANTICS_VERSION
    assert semantics["strategy"] == "unified_species_totals_effective_ar_star_inclusive"
    assert any(
        item.get("strategy") == "unified_species_totals_effective_ar_star_inclusive"
        for item in migrated.provenance["schema_migrations"]
    )

    # Declared unified semantics but stale ground-only totals must be rejected, not silently rewritten.
    manifest["plasma_state_semantics_version"] = PLASMA_STATE_SEMANTICS_VERSION
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="unified Phase 16C semantics"):
        load_plasma_state(manifest_path)

    # Legacy semantics with arbitrary inconsistent totals cannot be auto-migrated safely either.
    manifest.pop("plasma_state_semantics_version", None)
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    arrays["species_totals/Ar_total_neutral"] = arrays["species/Ar"] * 0.5
    np.savez_compressed(arrays_path, **arrays)
    with pytest.raises(ValueError, match="unified Phase 16C semantics"):
        load_plasma_state(manifest_path)


def test_phase16a_handoff_adapter_unifies_totals_and_validates_guards():
    handoff = _synthetic_handoff()
    validate_phase16a_handoff(handoff)
    state = phase16a_handoff_to_plasma_state(handoff)
    ar = state.species_densities_m3["Ar"]
    ar_star = state.species_densities_m3["Ar*"]
    assert np.allclose(state.species_totals_m3["Ar_total_neutral"], ar + ar_star)
    assert np.allclose(state.species_totals_m3["Ar_total"], ar + ar_star + state.species_densities_m3["Ar+"])
    assert state.provenance["plasma_state_semantics"]["strategy"] == (
        "unified_species_totals_effective_ar_star_inclusive"
    )
    assert state.provenance["plasma_state_semantics"]["from_semantics_version"].startswith(
        "phase16a_handoff"
    )
    periodicity = state.provenance["periodicity"]
    assert periodicity["schema"] == PERIODICITY_METADATA_SCHEMA
    assert periodicity["complete_period"] is True
    assert periodicity["period_s"] == pytest.approx(2.0e-4)
    resolved = resolve_state_periodicity(state, [0, 1, 2])
    assert resolved["complete_period"] is True
    assert resolved["period_s"] == pytest.approx(2.0e-4)

    tampered = copy.deepcopy(handoff)
    tampered["semantic_guards"]["ar_star_allowed_in_level_populations"] = True
    with pytest.raises(ArspecAdapterError, match="ar_star_allowed_in_level_populations"):
        validate_phase16a_handoff(tampered)

    tampered = copy.deepcopy(handoff)
    tampered["derived"]["level_populations_m3"] = {"Ar": {"Ar*": [[1.0, 1.0, 1.0], [1.0, 1.0, 1.0]]}}
    with pytest.raises(ArspecAdapterError, match="Ar\\*"):
        validate_phase16a_handoff(tampered)

    tampered = copy.deepcopy(handoff)
    tampered["fingerprint_sha256"] = "0" * 64
    with pytest.raises(ArspecAdapterError, match="fingerprint_sha256"):
        validate_phase16a_handoff(tampered)


def _load_consumer_module():
    script = Path(__file__).resolve().parents[1] / "scripts" / "arspec_fixed_charge_state_consumer.py"
    spec = importlib.util.spec_from_file_location("arspec_fixed_charge_state_consumer_test", script)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_eedf_protocol_request_consumer_policy_and_consistency(tmp_path: Path):
    state = _rich_state()
    request = build_arspec_cr_request(state, request_id="phase16c-eedf-protocol")
    validate_arspec_cr_request(request)
    eedf = request["eedf"]
    assert eedf["protocol_version"] == "phase16c_v1"
    assert eedf["representation"] == "tabulated_eedf_plus_two_group_effective"
    assert eedf["tabulated_eedf_available"] is True
    assert eedf["electron_groups_available"] is True
    assert eedf["single_temperature_consumers_must_not_silently_ignore_groups"] is True
    assert eedf["single_temperature_consumers_must_record_approximation"] is True
    assert eedf["single_temperature_approx_is_real_eedf_support"] is False
    record = request["records"][0]
    assert record["eedf"]["representation"] == "tabulated_eedf_plus_two_group_effective"
    assert record["electron_groups"]["available"] is True
    assert record["electron_groups"]["real_group_support"] is True
    assert record["electron_groups"]["is_single_mean_temperature"] is False
    assert record["electron_groups"]["model"] == "two_group_effective"

    # Forged inconsistent representation/support flags are rejected at request validation.
    bad = copy.deepcopy(request)
    bad["eedf"]["representation"] = "scalar_mean_temperature_only"
    with pytest.raises(ArspecAdapterError, match="representation"):
        validate_arspec_cr_request(bad)

    # The standalone ArSpecTwin consumer refuses silent single-temperature collapse.
    consumer = _load_consumer_module()
    with pytest.raises(SystemExit, match="auto_strict refuses silent"):
        consumer._validate_and_resolve_eedf_protocol(request, record, "auto_strict")
    with pytest.raises(SystemExit, match="cannot evaluate a two-group distribution"):
        consumer._validate_and_resolve_eedf_protocol(request, record, "require_two_group_effective")
    with pytest.raises(SystemExit, match="does not consume tabulated EEDF"):
        consumer._validate_and_resolve_eedf_protocol(request, record, "require_tabulated_eedf")
    acknowledged = consumer._validate_and_resolve_eedf_protocol(
        request, record, "acknowledged_mean_temperature_approximation"
    )
    assert acknowledged["explicit_approximation_acknowledged"] is True
    assert acknowledged["policy"] == "acknowledged_mean_temperature_approximation"
    assert any("approximation" in item for item in acknowledged["warnings"])

    # A scalar-only request does not require acknowledgement and can use auto_strict.
    scalar_state = PlasmaState(
        state_id="phase16c-scalar-only",
        mode="B",
        time_s=[0.0],
        zones=[Zone(id="IR", volume_m3=0.001)],
        species_densities_m3={"Ar": [[1.0e20]], "Ar+": [[1.0e16]], "Al": [[1.0e18]], "Al+": [[1.0e15]]},
        electron_density_m3=[[1.1e16]],
        electron_temperature_eV=[[2.5]],
        gas_pressure_Pa=[[0.5]],
        gas_temperature_K=[[300.0]],
    )
    scalar_req = build_arspec_cr_request(scalar_state, request_id="phase16c-scalar-only")
    scalar_eedf = scalar_req["eedf"]
    assert scalar_eedf["representation"] == "scalar_mean_temperature_only"
    assert scalar_eedf["tabulated_eedf_available"] is False
    assert scalar_eedf["electron_groups_available"] is False
    scalar_ack = consumer._validate_and_resolve_eedf_protocol(
        scalar_req, scalar_req["records"][0], "auto_strict"
    )
    assert scalar_ack["explicit_approximation_acknowledged"] is True

    # Legacy requests (no phase16c_v1 protocol) must not silently ignore tabulated support.
    legacy_scalar = {"eedf": {"available": False}, "records": [{}]}
    legacy_scalar_ack = consumer._validate_and_resolve_eedf_protocol(
        legacy_scalar, {}, "auto_strict"
    )
    assert legacy_scalar_ack["protocol_active"] is False
    assert legacy_scalar_ack["explicit_approximation_acknowledged"] is True
    legacy_tabulated = {"eedf": {"available": True}, "records": [{}]}
    with pytest.raises(SystemExit, match="auto_strict refuses silent"):
        consumer._validate_and_resolve_eedf_protocol(legacy_tabulated, {}, "auto_strict")
    with pytest.raises(SystemExit, match="does not consume tabulated EEDF"):
        consumer._validate_and_resolve_eedf_protocol(
            legacy_scalar, {}, "require_tabulated_eedf"
        )
    with pytest.raises(SystemExit, match="does not consume tabulated EEDF"):
        consumer._validate_and_resolve_eedf_protocol(
            legacy_tabulated, {}, "require_tabulated_eedf"
        )
    with pytest.raises(SystemExit, match="two-group"):
        consumer._validate_and_resolve_eedf_protocol(
            legacy_scalar, {}, "require_two_group_effective"
        )
    legacy_ack = consumer._validate_and_resolve_eedf_protocol(
        legacy_tabulated, {}, "acknowledged_mean_temperature_approximation"
    )
    assert legacy_ack["explicit_approximation_acknowledged"] is True
    assert any("approximation" in item for item in legacy_ack["warnings"])
    with pytest.raises(SystemExit, match="unsupported eedf policy"):
        consumer._validate_and_resolve_eedf_protocol(legacy_scalar, {}, "bad_policy")
    with pytest.raises(SystemExit, match="unsupported eedf policy"):
        consumer._resolve_legacy_v01_eedf_context("bad_policy")
    with pytest.raises(SystemExit, match="does not consume tabulated EEDF"):
        consumer._resolve_legacy_v01_eedf_context("require_tabulated_eedf")
    with pytest.raises(SystemExit, match="two-group"):
        consumer._resolve_legacy_v01_eedf_context("require_two_group_effective")
    v01_ack = consumer._resolve_legacy_v01_eedf_context(
        "acknowledged_mean_temperature_approximation"
    )
    assert v01_ack["explicit_approximation_acknowledged"] is True

    # Contract-test pipeline response passes strict extension validation; tampering fails.
    out_dir = tmp_path / "rich_contract"
    result = run_spectral_pipeline(
        state,
        backend="contract_test",
        request_id="phase16c-eedf-protocol",
        created_utc="2027-01-02T00:00:00Z",
        time_indices=[0],
        zone_ids=["IR"],
        output_dir=out_dir,
        include_transitions=False,
    )
    assert result["validation"]["all_records_ok"] is True
    assert result["validation"]["eedf_protocol_records"] == 1
    assert result["validation"]["fingerprints_verified_records"] == 1
    pipeline_request = load_arspec_cr_request(out_dir / "arspec_request.json")
    response = json.loads((out_dir / "records" / "record_0000_IR.json").read_text(encoding="utf-8"))
    check = validate_spectral_charge_state_consistency(pipeline_request, response)
    assert check["ok"], check["failures"]
    assert check["eedf_protocol"]["mean_temperature_approximation_acknowledged"] is True
    assert check["eedf_protocol"]["tabulated_eedf_consumed"] is False
    assert check["eedf_protocol"]["electron_groups_consumed"] is False

    silent = copy.deepcopy(response)
    silent["eedf_protocol"]["mean_temperature_approximation_acknowledged"] = False
    silent["eedf_protocol"]["warnings"] = []
    silent_check = validate_spectral_charge_state_consistency(pipeline_request, silent)
    assert not silent_check["ok"]
    assert any("silently ignored" in item for item in silent_check["failures"])
    assert any("warnings must explicitly record" in item for item in silent_check["failures"])

    bad_policy = copy.deepcopy(response)
    bad_policy["eedf_protocol"]["policy"] = "require_two_group_effective"
    policy_check = validate_spectral_charge_state_consistency(pipeline_request, bad_policy)
    assert not policy_check["ok"]
    assert any("policy" in item for item in policy_check["failures"])

    # Legacy request/response (no phase16c_v1 protocol) cannot silently accept
    # tabulated EEDF support under auto_strict or omit acknowledgement warnings.
    legacy_request = copy.deepcopy(pipeline_request)
    legacy_request["eedf"] = {
        "available": True,
        "energy_eV": [0.0, 1.0, 2.0],
        "probability_per_eV": [0.5, 0.3, 0.2],
    }
    for legacy_record in legacy_request["records"]:
        legacy_record.pop("electron_groups", None)
        if isinstance(legacy_record.get("eedf"), dict):
            legacy_record["eedf"].pop("protocol_version", None)
    legacy_response = copy.deepcopy(response)
    legacy_request["request_content_sha256"] = arspec_request_content_sha256(legacy_request)
    legacy_response["request_content_sha256"] = legacy_request["request_content_sha256"]
    legacy_response["eedf_protocol"] = {
        "policy": "auto_strict",
        "tabulated_eedf_available": True,
        "mean_temperature_approximation_acknowledged": False,
        "warnings": [],
    }
    legacy_check = validate_spectral_charge_state_consistency(
        legacy_request, legacy_response
    )
    assert not legacy_check["ok"]
    assert any("auto_strict" in item for item in legacy_check["failures"])
    assert any("acknowledgement" in item for item in legacy_check["failures"])
    assert any("warnings" in item for item in legacy_check["failures"])
    legacy_response["eedf_protocol"] = {
        "policy": "contract_test_synthetic_not_physical",
        "tabulated_eedf_available": True,
        "mean_temperature_approximation_acknowledged": True,
        "warnings": ["synthetic contract test; tabulated EEDF not consumed; mean-temperature approximation"],
    }
    legacy_ok = validate_spectral_charge_state_consistency(legacy_request, legacy_response)
    assert legacy_ok["ok"], legacy_ok["failures"]


def test_periodicity_resolver_strict_cases():
    times = [0.0, 1.0e-4, 2.0e-4]
    no_meta = _base_state()
    result = resolve_state_periodicity(no_meta, [0, 1, 2])
    assert result["complete_period"] is False
    assert result["period_s"] is None
    assert "periodicity_metadata_missing" in result["reasons"]

    transient_meta = build_periodicity_metadata(
        times, is_periodic=False, period_s=None, source="unit_test_transient"
    )
    transient = _base_state(provenance={"periodicity": transient_meta})
    result = resolve_state_periodicity(transient, [0, 1, 2])
    assert result["complete_period"] is False
    assert "metadata_is_periodic_not_true" in result["reasons"]

    unconverged = build_periodicity_metadata(
        times,
        is_periodic=True,
        periodic_converged=False,
        period_s=2.0e-4,
        source="unit_test_unconverged",
    )
    result = resolve_state_periodicity(_base_state(provenance={"periodicity": unconverged}), [0, 1, 2])
    assert result["complete_period"] is False
    assert "metadata_periodic_converged_false" in result["reasons"]
    assert "metadata_complete_period_false" in result["reasons"]

    wrong_span = build_periodicity_metadata(
        times, is_periodic=True, periodic_converged=True, period_s=1.0e-4, source="unit_test_wrong_span"
    )
    result = resolve_state_periodicity(_base_state(provenance={"periodicity": wrong_span}), [0, 1, 2])
    assert result["complete_period"] is False
    assert "state_time_span_does_not_match_declared_period_s" in result["reasons"]

    wrong_grid = build_periodicity_metadata(
        [0.0, 1.0e-4, 3.0e-4], is_periodic=True, periodic_converged=True, period_s=2.0e-4
    )
    result = resolve_state_periodicity(_base_state(provenance={"periodicity": wrong_grid}), [0, 1, 2])
    assert result["complete_period"] is False
    assert "metadata_time_grid_values_mismatch_state" in result["reasons"]

    valid = build_periodicity_metadata(
        times,
        is_periodic=True,
        periodic_converged=True,
        period_s=2.0e-4,
        n_periods_iterated=3,
        source="unit_test_valid",
    )
    complete_state = _base_state(provenance={"periodicity": valid})
    result = resolve_state_periodicity(complete_state, [0, 1, 2])
    assert result["complete_period"] is True
    assert result["period_s"] == pytest.approx(2.0e-4)
    result = resolve_state_periodicity(complete_state, [0, 1])
    assert result["complete_period"] is False
    assert any("selected_time_indices_not_full_grid" in item for item in result["reasons"])

    # Aggregate pipeline result carries the same strict resolution and reasons.
    out = run_spectral_pipeline(
        no_meta,
        backend="contract_test",
        request_id="phase16c-no-periodicity",
        time_indices=[0, 1, 2],
        zone_ids=["IR"],
        include_transitions=False,
    )
    aggregation = out["aggregation"]
    assert aggregation["complete_period"] is False
    assert aggregation["period_s"] is None
    assert "periodicity_metadata_missing" in aggregation["periodicity"]["reasons"]
    assert out["validation"]["complete_period"] is False

    out_transient = run_spectral_pipeline(
        transient,
        backend="contract_test",
        request_id="phase16c-transient-periodicity",
        time_indices=[0, 1, 2],
        zone_ids=["IR"],
        include_transitions=False,
    )
    assert out_transient["aggregation"]["complete_period"] is False
    assert out_transient["aggregation"]["period_s"] is None


def test_periodicity_resolver_rejects_malformed_metadata_strictly():
    times = [0.0, 1.0e-4, 2.0e-4]
    valid = build_periodicity_metadata(
        times,
        is_periodic=True,
        periodic_converged=True,
        period_s=2.0e-4,
        n_periods_iterated=3,
        source="unit_test_malformed_base",
    )

    def _resolve(metadata: dict) -> dict:
        return resolve_state_periodicity(
            _base_state(provenance={"periodicity": metadata}), [0, 1, 2]
        )

    for mutate, expected_reason in (
        (lambda m: m.__setitem__("schema", "wrong_schema"), "metadata_schema_invalid"),
        (
            lambda m: m.__setitem__("schema_version", "9.9.9"),
            "metadata_schema_version_unsupported",
        ),
        (lambda m: m.pop("periodic_converged"), "metadata_periodic_converged_missing"),
        (
            lambda m: m.__setitem__("periodic_converged", "true"),
            "metadata_periodic_converged_not_boolean",
        ),
        (lambda m: m.pop("complete_period"), "metadata_complete_period_not_true"),
        (
            lambda m: m.__setitem__("complete_period", 1),
            "metadata_complete_period_not_true",
        ),
        (lambda m: m.pop("time_grid_s"), "metadata_time_grid_missing"),
        (
            lambda m: m.__setitem__("time_grid_s", "not-a-grid"),
            "metadata_time_grid_shape_or_finiteness_mismatch",
        ),
        (
            lambda m: m.__setitem__("time_grid_s", [0.0, 1.0e-4, 2.0e-4, 3.0e-4]),
            "metadata_time_grid_shape_or_finiteness_mismatch",
        ),
        (
            lambda m: m.__setitem__("n_periods_iterated", "3"),
            "metadata_n_periods_iterated_invalid",
        ),
        (
            lambda m: m.__setitem__("n_periods_iterated", True),
            "metadata_n_periods_iterated_invalid",
        ),
        (
            lambda m: m.__setitem__("period_s", True),
            "metadata_period_s_not_numeric",
        ),
        (
            lambda m: m.__setitem__("time_span_s", 1.0e-4),
            "metadata_time_span_s_mismatch",
        ),
    ):
        metadata = copy.deepcopy(valid)
        mutate(metadata)
        resolved = _resolve(metadata)
        assert resolved["complete_period"] is False, metadata
        assert resolved["period_s"] is None
        assert expected_reason in resolved["reasons"], resolved["reasons"]


def test_pipeline_validation_summary_flags_are_derived_from_records(tmp_path: Path, monkeypatch):
    import pvdplasmatwin.spectral_pipeline as spectral_pipeline

    real_validate = spectral_pipeline.validate_spectral_charge_state_consistency

    def tampered_validate(request, response, record_index=0, rel_tol=1.0e-6):
        check = real_validate(request, response, record_index=record_index, rel_tol=rel_tol)
        response["metal_cr_included"] = True
        response["background_spectral_species_included"] = True
        response["ar_star_is_spectroscopic_level"] = True
        check["computed_acceptance_flags"] = {
            **check["computed_acceptance_flags"],
            "request_identity_ok": False,
            "data_version_ok": False,
            "applicability_domain_ok": False,
            "charge_ledger_complete_ok": False,
            "constraint_residual_ok": False,
            "equilibrium_rows_residual_ok": False,
            "replaced_row_source_sink_distinguished_ok": False,
        }
        return check

    monkeypatch.setattr(
        spectral_pipeline, "validate_spectral_charge_state_consistency", tampered_validate
    )
    result = run_spectral_pipeline(
        _rich_state(),
        backend="contract_test",
        request_id="phase16c-derived-summary-flags",
        created_utc="2027-01-02T00:00:00Z",
        time_indices=[0],
        zone_ids=["IR"],
        include_transitions=False,
    )
    validation = result["validation"]
    assert validation["all_records_ok"] is True
    assert validation["request_identity_all_match"] is False
    assert validation["data_version_all_ok"] is False
    assert validation["applicability_domain_all_ok"] is False
    assert validation["constraint_vs_external_source_sink_distinguished"] is False
    assert validation["effective_ar_star_not_mapped_to_spectroscopic_level"] is False
    assert validation["metal_cr_included"] is True
    assert validation["background_ions_ledger_preserved"] is False
    assert validation["applicability_validity_domain_declared_records"] == 0
    assert validation["applicability_validity_domain_not_declared_records"] == 1
    record = result["records"][0]
    assert record["computed_acceptance_flags"]["request_identity_ok"] is False
    assert record["response_identity_flags"]["metal_cr_included"] is True
    assert record["response_identity_flags"]["background_spectral_species_included"] is True
    assert record["validity_domain_declared"] is False


def test_fingerprint_helpers_content_code_and_config(tmp_path: Path):
    package = package_code_fingerprint()
    assert len(package["package_code_sha256"]) == 64
    assert package["python_file_count"] > 10
    assert package["fingerprint_schema"] == PIPELINE_FINGERPRINT_SCHEMA

    assets = tmp_path / "assets"
    model_dir = assets / "demo_model"
    model_dir.mkdir(parents=True)
    dataset = model_dir / "dataset.json"
    dataset.write_text('{"version": 1}\n', encoding="utf-8")
    first = model_asset_fingerprint(assets, "demo_model")
    assert first["asset_present"] is True
    assert first["asset_kind"] == "directory"
    assert len(first["asset_content_sha256"]) == 64
    assert first["asset_file_count"] == 1
    dataset.write_text('{"version": 2}\n', encoding="utf-8")
    second = model_asset_fingerprint(assets, "demo_model")
    assert second["asset_content_sha256"] != first["asset_content_sha256"]
    assert path_content_sha256(model_dir)["content_sha256"] == second["asset_content_sha256"]
    assert sha256_file(dataset) is not None

    # A named model that is absent must not fall back to hashing the whole asset root.
    missing = model_asset_fingerprint(assets, "missing_model")
    assert missing["asset_present"] is False
    assert missing["asset_kind"] == "model_missing"
    assert missing["asset_content_sha256"] is None
    assert missing["asset_file_count"] == 0
    assert missing["asset_version"] is None
    assert model_asset_fingerprint(assets, "../escape")["asset_kind"] == "model_missing"
    root_only = model_asset_fingerprint(assets, None)
    assert root_only["asset_present"] is True
    assert root_only["asset_kind"] == "directory"

    src_root = tmp_path / "ArSpecLike"
    pkg_dir = src_root / "src" / "arspectwin"
    pkg_dir.mkdir(parents=True)
    (src_root / "pyproject.toml").write_text('version = "9.9.9-demo"\n', encoding="utf-8")
    module = pkg_dir / "__init__.py"
    module.write_text("VALUE = 1\n", encoding="utf-8")
    fp = arspectwin_code_fingerprint(src_root / "src")
    assert fp["provided"] is True and fp["present"] is True
    assert fp["version"] == "9.9.9-demo"
    assert len(fp["code_sha256"]) == 64
    assert fp["python_file_count"] == 1
    module.write_text("VALUE = 2\n", encoding="utf-8")
    fp_changed = arspectwin_code_fingerprint(src_root / "src")
    assert fp_changed["code_sha256"] != fp["code_sha256"]

    a = {"b": 1, "a": [2, 3]}
    b = {"a": [2, 3], "b": 1}
    assert config_fingerprint(a) == config_fingerprint(b) == sha256_json(a)
    assert config_fingerprint({"a": [2, 4], "b": 1}) != config_fingerprint(a)


def test_batch_cache_fingerprints_and_in_place_config_invalidation(tmp_path: Path):
    from pvdplasmatwin.batch import BATCH_SPEC_SCHEMA, BATCH_SPEC_VERSION, run_batch

    repo_config = Path(__file__).resolve().parents[1] / "examples" / "configs" / "condition_pure_ar_steady_v0.1.json"
    base = json.loads(repo_config.read_text(encoding="utf-8"))
    device_path = (repo_config.parent / base["device_config"]).resolve()
    base["device_config"] = str(device_path)
    config_path = tmp_path / "condition_in_place.json"
    config_path.write_text(json.dumps(base, indent=2) + "\n", encoding="utf-8")
    spec = {
        "schema": BATCH_SPEC_SCHEMA,
        "schema_version": BATCH_SPEC_VERSION,
        "batch_id": "phase16c-fingerprint-batch",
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
    spec_path = tmp_path / "batch.json"
    spec_path.write_text(json.dumps(spec, indent=2) + "\n", encoding="utf-8")
    output_dir = tmp_path / "out"
    first = run_batch(spec_path, output_dir=output_dir, resume=True)
    assert first["tasks"]["cond"]["status"] == "success"
    fingerprints = first["tasks"]["cond"]["fingerprints"]
    assert fingerprints["schema"] == PIPELINE_FINGERPRINT_SCHEMA
    assert len(fingerprints["config_fingerprint"]) == 64
    assert len(fingerprints["package_code_fingerprint"]["package_code_sha256"]) == 64
    assert fingerprints["condition_config_sha256"] is not None
    cache_payload = json.loads(
        next((output_dir / "cache" / "entries").glob("*.json")).read_text(encoding="utf-8")
    )
    assert cache_payload["fingerprints"]["cache_key"] == first["tasks"]["cond"]["cache_key"]

    cached = run_batch(spec_path, output_dir=output_dir, resume=True)
    assert cached["tasks"]["cond"]["status"] == "cached"

    # Same path, changed content -> config fingerprint/cache key change and task reruns.
    base["parameters"]["power_W"] = float(base["parameters"]["power_W"]) + 7.0
    config_path.write_text(json.dumps(base, indent=2) + "\n", encoding="utf-8")
    third = run_batch(spec_path, output_dir=output_dir, resume=True)
    assert third["tasks"]["cond"]["status"] == "success"
    assert third["tasks"]["cond"]["cache_hit"] is False
    assert third["tasks"]["cond"]["cache_key"] != first["tasks"]["cond"]["cache_key"]
    assert third["tasks"]["cond"]["fingerprints"]["config_fingerprint"] != fingerprints["config_fingerprint"]
