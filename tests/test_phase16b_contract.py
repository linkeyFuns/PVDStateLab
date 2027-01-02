"""Phase 16B contract tests: PlasmaState v0.2 and fixed-charge-state spectrum v0.2."""

from __future__ import annotations

import copy
import json

import pytest

from pvdplasmatwin.interop import (
    ArspecAdapterError,
    build_arspec_cr_request,
    load_arspec_cr_request,
    validate_arspec_cr_request,
    write_arspec_cr_request,
)
from pvdplasmatwin.spectral_consistency import (
    FIXED_STATE_SPECTRUM_LATEST_VERSION,
    FIXED_STATE_SPECTRUM_SCHEMA,
    validate_spectral_charge_state_consistency,
)
from pvdplasmatwin.state import (
    SCHEMA_VERSION,
    PlasmaState,
    Zone,
    load_plasma_state,
    save_plasma_state,
)


def _mixed_state(ar_star: float = 2.0e14) -> PlasmaState:
    return PlasmaState(
        state_id="phase16b-mixed-ar-al",
        mode="B",
        time_s=[0.0],
        zones=[
            Zone(id="IR", volume_m3=0.001, target_area_m2=0.005),
            Zone(id="bulk", volume_m3=0.009, wall_loss_area_m2=0.05),
        ],
        species_densities_m3={
            "Ar": [[1.0e20, 9.9e19]],
            "Ar+": [[1.0e16, 1.0e15]],
            "Ar*": [[ar_star, ar_star * 0.5]],
            "Al": [[3.0e15, 2.5e15]],
            "Al+": [[2.0e15, 5.0e14]],
        },
        electron_density_m3=[[1.2e16, 1.5e15]],
        electron_temperature_eV=[[2.5, 2.0]],
        gas_pressure_Pa=0.5,
        gas_temperature_K=300.0,
    )


def _request_for(state: PlasmaState):
    request = build_arspec_cr_request(state, request_id="phase16b-mixed-request")
    validate_arspec_cr_request(request)
    return request


def _v02_response(request):
    record = request["records"][0]
    ar_i = float(record["ar_ground_m3"])
    ar_ii = float(record["ar_ion_m3"])
    ne = float(record["electron_density_m3"])
    background = dict(record["background_ion_densities_m3"])
    background_charge = float(record["background_ion_charge_density_m3"])
    ar_charge = ar_ii
    total_charge = ar_charge + background_charge
    ledger_ions = {**background, "Ar+": ar_ii}
    ledger_charge_densities = {"Ar+": ar_ii, **{sid: float(v) for sid, v in background.items()}}
    model_id = "crv13_mcelroy45_r494_integrated_research_candidate"
    dataset_sha = "a" * 64
    temperature_policy = "continuous_upsilon_logte_v1"
    range_nm = [300.0, 900.0]
    request_eedf = request["eedf"]
    script_sha = "c" * 64
    arspec_code_sha = "d" * 64
    config_fingerprint = "e" * 64
    lines = [
        {
            "transition_id": "rad:ArI:test",
            "upper_level_id": "ArI:4p",
            "lower_level_id": "ArI:4s",
            "species": "ArI",
            "wavelength_nm": 811.75,
            "radiance_W_m2_sr": 1.0,
        },
        {
            "transition_id": "rad:ArII:test",
            "upper_level_id": "ArII:5p",
            "lower_level_id": "ArII:4s",
            "species": "ArII",
            "wavelength_nm": 434.9,
            "radiance_W_m2_sr": 0.5,
        },
    ]
    key_lines = [
        {
            "name": "ArI_811p75",
            "transition_id": "rad:ArI:test",
            "upper_level_id": "ArI:4p",
            "lower_level_id": "ArI:4s",
            "species": "ArI",
            "wavelength_nm": 811.75,
            "radiance_W_m2_sr": 1.0,
            "status": "defined",
        },
        {
            "name": "ArII_434p93",
            "transition_id": "rad:ArII:test",
            "upper_level_id": "ArII:5p",
            "lower_level_id": "ArII:4s",
            "species": "ArII",
            "wavelength_nm": 434.9,
            "radiance_W_m2_sr": 0.5,
            "status": "defined",
        },
    ]
    return {
        "schema": FIXED_STATE_SPECTRUM_SCHEMA,
        "schema_version": FIXED_STATE_SPECTRUM_LATEST_VERSION,
        "consumer": "pvd_fixed_charge_state_read_only_reader",
        "consumer_version": "0.2.0",
        "request_id": request["request_id"],
        "request_schema": request["schema"],
        "request_schema_version": request["schema_version"],
        "request_content_sha256": request["request_content_sha256"],
        "request_record_index": 0,
        "source_state_id": request["source_state"]["state_id"],
        "record_time_s": float(record["time_s"]),
        "record_zone_id": record["zone_id"],
        "model_id": model_id,
        "dataset_sha256": dataset_sha,
        "temperature_policy": temperature_policy,
        "electron_temperature_eV": float(record["electron_temperature_eV"]),
        "electron_density_m3": ne,
        "ar_star_effective_lumped_m3": float(record.get("ar_star_effective_lumped_m3") or 0.0),
        "ar_star_is_spectroscopic_level": False,
        "metal_cr_included": False,
        "background_spectral_species_included": False,
        "input_targets_m3": {
            "ArI": ar_i,
            "ArII": ar_ii,
            "ArIII": 0.0,
            "total_ar_m3": float(record["total_ar_m3"]),
        },
        "species_totals_m3": {"ArI": ar_i, "ArII": ar_ii, "ArIII": 0.0},
        "species_relative_errors": {"ArI": 0.0, "ArII": 0.0},
        "accounted_total_ar_m3": ar_i + ar_ii,
        "accounted_total_ar_expected_m3": float(record["total_ar_m3"]) - float(
            record.get("ar_star_effective_lumped_m3") or 0.0
        ),
        "accounted_total_ar_relative_error": 0.0,
        "ar_charge_density_m3": ar_charge,
        "background_ion_densities_m3": background,
        "background_ion_charge_density_m3": background_charge,
        "background_species": [
            {"species_id": sid, "charge": 1, "density_m3": density}
            for sid, density in sorted(background.items())
        ],
        "background_ids": sorted(background.keys()),
        "charge_density_m3": total_charge,
        "charge_neutrality_relative_error": abs(total_charge - ne) / ne,
        "charge_neutrality_ok": True,
        "fixed_constraint_rows": {"ArI": 0, "ArII": 3},
        "removed_row_external_source_m3_s": {"ArI": -1.0, "ArII": 1.0},
        "removed_row_balance_residual_m3_s": {"ArI": 1.0, "ArII": -1.0},
        "full_matrix_normalized_residual": 1.0e-10,
        "full_matrix_max_abs_nonconstraint_residual_m3_s": 1.0e-20,
        "min_population_m3": 0.0,
        "max_population_m3": ar_i,
        "level_count_solved": 2,
        "line_count": 2,
        "line_counts_by_species": {"ArI": 1, "ArII": 1, "ArIII": 0},
        "lines": lines,
        "key_lines": key_lines,
        "wavelength_range_nm": range_nm,
        "los_m": 0.05,
        "populations_m3": {"test": 1.0},
        "simulation_assumption_only": True,
        "experimental_validation": False,
        "eedf_protocol": {
            "request_protocol_version": request_eedf.get("protocol_version"),
            "policy": "auto_strict",
            "representation": request_eedf.get("representation"),
            "tabulated_eedf_available": bool(request_eedf.get("tabulated_eedf_available")),
            "tabulated_eedf_consumed": False,
            "electron_groups_available": bool(request_eedf.get("electron_groups_available")),
            "electron_groups_model": request_eedf.get("electron_groups_model"),
            "electron_groups_consumed": False,
            "real_group_support_distinguished": True,
            "mean_temperature_approximation_acknowledged": True,
            "evaluation_basis": "handcrafted_contract_fixture_mean_temperature",
            "warnings": [
                "handcrafted test fixture: mean-temperature approximation; real EEDF/group support not consumed"
            ],
        },
        "fingerprints": {
            "schema": "pvdplasmatwin_content_fingerprints_v1",
            "consumer": "handcrafted_contract_fixture",
            "consumer_version": "0.2.0",
            "consumer_script_sha256": script_sha,
            "arspectwin_code_version": "0.0.0-fixture",
            "arspectwin_code_sha256": arspec_code_sha,
            "model_id": model_id,
            "model_asset_id": model_id,
            "model_asset_version": model_id + "_fixture_v1",
            "model_temperature_bounds_eV": None,
            "dataset_sha256_declared": dataset_sha,
            "dataset_sha256_actual": dataset_sha,
            "dataset_sha256_verified": True,
            "dataset_file_relative_path": "dataset.json",
            "config_fingerprint": config_fingerprint,
            "eedf_policy": "auto_strict",
        },
        "data_version": {
            "model_id": model_id,
            "dataset_sha256": dataset_sha,
            "temperature_policy": temperature_policy,
            "consumer_version": "0.2.0",
            "request_schema_version": request["schema_version"],
            "dataset_sha256_declared": dataset_sha,
            "dataset_sha256_actual": dataset_sha,
            "dataset_sha256_verified": True,
            "consumer_script_sha256": script_sha,
            "arspectwin_code_version": "0.0.0-fixture",
            "arspectwin_code_sha256": arspec_code_sha,
            "config_fingerprint": config_fingerprint,
            "fingerprint_schema": "pvdplasmatwin_content_fingerprints_v1",
            "model_asset_version": model_id + "_fixture_v1",
        },
        "provenance": {
            "fingerprint_schema": "pvdplasmatwin_content_fingerprints_v1",
            "config_fingerprint": config_fingerprint,
            "dataset_sha256_actual": dataset_sha,
            "dataset_sha256_verified": True,
            "consumer_script_sha256": script_sha,
        },
        "applicability": {
            "model_id": model_id,
            "dataset_sha256": dataset_sha,
            "temperature_policy": temperature_policy,
            "wavelength_range_nm": range_nm,
            "los_m": 0.05,
            "validity_domain": None,
            "domain_status": "not_declared_by_spectral_dataset",
            "simulation_assumption_only": True,
            "experimental_validation": False,
            "warnings": ["spectral validity domain is not declared by the local dataset; simulation assumption only"],
        },
        "constraint_residuals": {
            "by_species_m3": {"ArI": 0.0, "ArII": 0.0, "ArIII": 0.0},
            "relative_by_species": {"ArI": 0.0, "ArII": 0.0, "ArIII": 0.0},
            "tolerance_relative": 1.0e-8,
            "ok": True,
            "semantics": "constraint-row residual: species population total minus imposed particle-number target",
            "distinct_from_replaced_equilibrium_rows": True,
        },
        "equilibrium_residuals": {
            "nonconstraint_max_abs_m3_s": 1.0e-20,
            "nonconstraint_normalized": 1.0e-10,
            "row_count": 2,
            "ok": True,
            "semantics": "residual of non-constraint steady-state balance rows only",
        },
        "replaced_equilibrium_equations": {
            "replaced_rows_by_species": {"ArI": 0, "ArII": 3},
            "replaced_row_balance_residual_Ap_m3_s": {"ArI": 1.0, "ArII": -1.0},
            "external_source_sink_term_S_m3_s": {"ArI": -1.0, "ArII": 1.0},
            "sign_convention": "A p + S_ext = 0 on each replaced balance row; S_ext = -A p",
            "distinct_from_constraint_residuals": True,
            "semantics": "replaced equilibrium-equation external source/sink, distinct from constraint residuals",
        },
        "charge_ledger_m3": {
            "ion_densities_m3": ledger_ions,
            "ion_charge_densities_m3": ledger_charge_densities,
            "ion_charges": {sid: 1 for sid in ledger_ions},
            "total_ion_charge_density_m3": total_charge,
            "electron_density_m3": ne,
            "charge_neutrality_relative_error": abs(total_charge - ne) / ne,
            "ar_charge_density_m3": ar_charge,
            "background_ion_charge_density_m3": background_charge,
            "includes_all_state_ions": True,
            "ar_star_in_charge_ledger": False,
            "background_policy": "inactive_background_ions_preserved_not_solved_metal_cr_excluded",
        },
        "solver_acceptance": {
            "full_matrix_residual_ok": True,
            "nonnegative_ok": True,
            "particle_number_conservation_ok": True,
            "fixed_charge_state_conservation_ok": True,
            "charge_neutrality_ok": True,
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
        },
    }


def test_state_v02_migrates_v01_and_validates_extensions(tmp_path):
    state = PlasmaState(
        state_id="phase16b-v02-state",
        mode="B",
        time_s=[0.0],
        zones=[Zone(id="chamber", volume_m3=0.01, target_area_m2=0.005)],
        species_densities_m3={"Ar": [[1.0e20]], "Ar+": [[1.0e16]], "Ar*": [[2.0e14]], "Cu": [[1.0e15]], "Cu+": [[1.0e14]]},
        electron_density_m3=[[1.01e16]],
        electron_temperature_eV=[[2.5]],
        gas_pressure_Pa=[[0.5]],
        gas_temperature_K=[[300.0]],
        gas_density_m3=[[0.5 / (1.380649e-23 * 300.0)]],
        gas_internal_energy_density_J_m3=[[1.5 * (0.5 / (1.380649e-23 * 300.0)) * 1.380649e-23 * 300.0]],
        electron_groups={
            "model": "two_group_effective",
            "hot_density_m3": [[1.0e15]],
            "cold_density_m3": [[9.1e15]],
            "hot_temperature_eV": [[7.0]],
            "cold_temperature_eV": [[2.0054945054945055]],
        },
        species_totals_m3={"Ar_total": [[1.0e20 + 1.0e16 + 2.0e14]], "metal_total_ion": [[1.0e14]]},
        level_populations_m3={"Cu": {"2S1_2_ground": [[1.0e15]], "2D5_2": [[2.0e13]]}},
    )
    assert state.schema_version == SCHEMA_VERSION == "0.2.0"
    state.validate()
    manifest_path = save_plasma_state(state, tmp_path / "state.json")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["schema_version"] == "0.2.0"
    assert "electron_groups" in manifest and "level_populations" in manifest
    loaded = load_plasma_state(manifest_path)
    assert loaded.species_totals_m3["Ar_total"][0, 0] == pytest.approx(1.0e20 + 1.0e16 + 2.0e14)
    assert loaded.level_populations_m3["Cu"]["2D5_2"][0, 0] == pytest.approx(2.0e13)

    # Make a legacy v0.1 manifest by removing additive sections; load must migrate.
    legacy_manifest = copy.deepcopy(manifest)
    legacy_manifest["schema_version"] = "0.1.0"
    for key in ("electron_groups", "species_totals", "level_populations"):
        legacy_manifest.pop(key, None)
    for key in ("gas_density_m3", "gas_internal_energy_density_J_m3"):
        legacy_manifest["fields"].pop(key, None)
    legacy_path = tmp_path / "legacy_state.json"
    legacy_path.write_text(json.dumps(legacy_manifest), encoding="utf-8")
    migrated = load_plasma_state(legacy_path)
    assert migrated.schema_version == "0.2.0"
    assert migrated.gas_density_m3 is None
    assert migrated.species_totals_m3 == {}
    migrations = migrated.provenance["schema_migrations"]
    assert migrations[-1]["from_schema_version"] == "0.1.0"
    assert migrations[-1]["to_schema_version"] == "0.2.0"
    assert migrations[-1]["strategy"] == "additive_optional_extensions_absent_in_source"

    bad_gas = dict(
        state_id="bad-gas",
        mode="A",
        time_s=[0.0],
        zones=[Zone(id="chamber", volume_m3=0.01)],
        species_densities_m3={"Ar": [[1.0e20]], "Ar+": [[1.0e16]]},
        electron_density_m3=[[1.0e16]],
        electron_temperature_eV=[[2.0]],
        gas_pressure_Pa=1.0,
        gas_temperature_K=300.0,
        gas_density_m3=1.0e20,
    )
    with pytest.raises(ValueError, match="ideal-gas"):
        PlasmaState(**bad_gas)

    with pytest.raises(ValueError, match="Ar\\*"):
        PlasmaState(
            state_id="ar-star-level",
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

    with pytest.raises(ValueError, match="electron_groups"):
        PlasmaState(
            state_id="bad-groups",
            mode="A",
            time_s=[0.0],
            zones=[Zone(id="chamber", volume_m3=0.01)],
            species_densities_m3={"Ar": [[1.0e20]], "Ar+": [[1.0e16]]},
            electron_density_m3=[[1.0e16]],
            electron_temperature_eV=[[2.0]],
            gas_pressure_Pa=0.5,
            gas_temperature_K=300.0,
            electron_groups={
                "model": "two_group_effective",
                "hot_density_m3": [[1.0e16]],
                "cold_density_m3": [[1.0e16]],
                "hot_temperature_eV": [[8.0]],
                "cold_temperature_eV": [[2.0]],
            },
        )

    with pytest.raises(ValueError, match="unsupported key"):
        PlasmaState(
            state_id="unknown-group-key",
            mode="A",
            time_s=[0.0],
            zones=[Zone(id="chamber", volume_m3=0.01)],
            species_densities_m3={"Ar": [[1.0e20]], "Ar+": [[1.0e16]]},
            electron_density_m3=[[1.0e16]],
            electron_temperature_eV=[[2.0]],
            gas_pressure_Pa=0.5,
            gas_temperature_K=300.0,
            electron_groups={
                "model": "two_group_effective",
                "hot_density_m3": [[1.0e15]],
                "cold_density_m3": [[9.0e15]],
                "hot_temperature_eV": [[8.0]],
                "cold_temperature_eV": [[2.0]],
                "unexpected_extra_group": [[1.0e14]],
            },
        )


def test_interop_v02_mixed_background_ledger_and_strict_json(tmp_path):
    request = _request_for(_mixed_state())
    assert request["schema_version"] == "0.2.0"
    assert request["mapping"]["metal_cr_included"] is False
    record = request["records"][0]
    assert record["metal_cr_included"] is False
    assert record["charge_ledger_m3"]["includes_all_state_ions"] is True
    assert set(record["charge_ledger_m3"]["ion_densities_m3"]) == {"Ar+", "Al+"}
    assert record["background_ion_densities_m3"]["Al+"] > 0.0
    assert record["charge_ledger_m3"]["total_ion_charge_density_m3"] == pytest.approx(
        record["electron_density_m3"], rel=1.0e-12
    )
    assert record["charge_ledger_m3"]["ar_star_in_charge_ledger"] is False
    path = write_arspec_cr_request(request, tmp_path / "req.json")
    assert load_arspec_cr_request(path)["request_content_sha256"] == request["request_content_sha256"]

    tampered = copy.deepcopy(request)
    tampered["records"][0]["charge_ledger_m3"]["total_ion_charge_density_m3"] = 1.0
    with pytest.raises(ArspecAdapterError):
        validate_arspec_cr_request(tampered)

    tampered = copy.deepcopy(request)
    tampered["records"][0]["background_ion_densities_m3"] = {}
    with pytest.raises(ArspecAdapterError):
        validate_arspec_cr_request(tampered)

    tampered = copy.deepcopy(request)
    tampered["request_content_sha256"] = "0" * 64
    with pytest.raises(ArspecAdapterError, match="request_content_sha256"):
        validate_arspec_cr_request(tampered)

    # Strict JSON parsing rejects NaN / Infinity tokens.
    text = path.read_text(encoding="utf-8").replace('"electron_temperature_eV": 2.5', '"electron_temperature_eV": NaN', 1)
    bad_path = tmp_path / "bad_req.json"
    bad_path.write_text(text, encoding="utf-8")
    with pytest.raises(ArspecAdapterError):
        load_arspec_cr_request(bad_path)


def test_spectral_v02_mixed_background_passes_and_preserves_true_ne():
    request = _request_for(_mixed_state())
    response = _v02_response(request)
    result = validate_spectral_charge_state_consistency(request, response)
    assert result["ok"], result["failures"]
    assert result["charge_neutrality_relative_error"] <= 1.0e-6
    assert result["ar_charge_density_m3"] == pytest.approx(request["records"][0]["ar_ion_m3"])
    assert result["background_ion_charge_density_m3"] == pytest.approx(
        request["records"][0]["background_ion_charge_density_m3"]
    )
    assert result["charge_density_m3"] == pytest.approx(response["electron_density_m3"])
    assert result["computed_acceptance_flags"]["charge_ledger_complete_ok"] is True


def test_spectral_v02_rejects_nonfinite_identity_version_and_domain():
    request = _request_for(_mixed_state())
    base = _v02_response(request)

    response = copy.deepcopy(base)
    response["lines"][0]["radiance_W_m2_sr"] = float("nan")
    result = validate_spectral_charge_state_consistency(request, response)
    assert not result["ok"]
    assert any("non-finite" in failure for failure in result["failures"])

    response = copy.deepcopy(base)
    response["lines"][0]["wavelength_nm"] = float("inf")
    result = validate_spectral_charge_state_consistency(request, response)
    assert not result["ok"]

    response = copy.deepcopy(base)
    response["request_id"] = "other-request"
    result = validate_spectral_charge_state_consistency(request, response)
    assert not result["ok"]
    assert any("request_id" in failure for failure in result["failures"])

    response = copy.deepcopy(base)
    response["request_content_sha256"] = "b" * 64
    result = validate_spectral_charge_state_consistency(request, response)
    assert not result["ok"]
    assert any("request_content_sha256" in failure for failure in result["failures"])

    response = copy.deepcopy(base)
    response["source_state_id"] = "different-state"
    result = validate_spectral_charge_state_consistency(request, response)
    assert not result["ok"]
    assert any("source_state_id" in failure for failure in result["failures"])

    response = copy.deepcopy(base)
    response["data_version"]["dataset_sha256"] = "c" * 64
    result = validate_spectral_charge_state_consistency(request, response)
    assert not result["ok"]
    assert any("dataset_sha256" in failure for failure in result["failures"])

    response = copy.deepcopy(base)
    response["applicability"]["validity_domain"] = {"electron_temperature_eV": [5.0, 10.0]}
    response["applicability"]["domain_status"] = "within_declared_validity_domain"
    result = validate_spectral_charge_state_consistency(request, response)
    assert not result["ok"]
    assert any("outside declared spectral applicability domain" in failure for failure in result["failures"])

    response = copy.deepcopy(base)
    response["applicability"]["wavelength_range_nm"] = [700.0, 900.0]
    result = validate_spectral_charge_state_consistency(request, response)
    assert not result["ok"]
    assert any("outside declared applicability wavelength_range_nm" in failure for failure in result["failures"])

    response = copy.deepcopy(base)
    del response["applicability"]
    result = validate_spectral_charge_state_consistency(request, response)
    assert not result["ok"]
    assert any("applicability" in failure for failure in result["failures"])


def test_spectral_v02_rejects_constraint_and_external_source_confusion_and_bad_ledger():
    request = _request_for(_mixed_state())
    base = _v02_response(request)

    response = copy.deepcopy(base)
    response["constraint_residuals"]["by_species_m3"]["ArI"] = 1.0e15
    response["constraint_residuals"]["relative_by_species"]["ArI"] = 1.0e15 / response["input_targets_m3"]["ArI"]
    result = validate_spectral_charge_state_consistency(request, response)
    assert not result["ok"]
    assert any("constraint" in failure.lower() for failure in result["failures"])

    response = copy.deepcopy(base)
    response["replaced_equilibrium_equations"]["external_source_sink_term_S_m3_s"]["ArI"] = 1.0
    result = validate_spectral_charge_state_consistency(request, response)
    assert not result["ok"]
    assert any("external source/sink" in failure for failure in result["failures"])

    response = copy.deepcopy(base)
    response["replaced_equilibrium_equations"]["distinct_from_constraint_residuals"] = False
    result = validate_spectral_charge_state_consistency(request, response)
    assert not result["ok"]
    assert any("distinct_from_constraint_residuals" in failure for failure in result["failures"])

    response = copy.deepcopy(base)
    del response["charge_ledger_m3"]["ion_densities_m3"]["Al+"]
    result = validate_spectral_charge_state_consistency(request, response)
    assert not result["ok"]
    assert any("charge_ledger" in failure for failure in result["failures"])

    response = copy.deepcopy(base)
    response["charge_ledger_m3"]["ion_densities_m3"]["Al+"] = 0.0
    response["background_ion_densities_m3"]["Al+"] = 0.0
    result = validate_spectral_charge_state_consistency(request, response)
    assert not result["ok"]
    assert any("background" in failure for failure in result["failures"])

    response = copy.deepcopy(base)
    response["solver_acceptance"]["constraint_residual_ok"] = False
    result = validate_spectral_charge_state_consistency(request, response)
    assert not result["ok"]
    assert any("constraint_residual_ok" in failure for failure in result["failures"])


def test_spectral_v02_rejects_empty_unknown_or_unbounded_validity_domain():
    request = _request_for(_mixed_state())
    base = _v02_response(request)

    for domain, status, expected in (
        ({}, "not_declared_by_spectral_dataset", "must not be an empty mapping"),
        ({"unknown_axis": [1.0, 2.0]}, "not_declared_by_spectral_dataset", "unsupported key"),
        ({"electron_temperature_eV": None}, "not_declared_by_spectral_dataset", "two finite numbers"),
        ({"electron_temperature_eV": [None, 4.0]}, "not_declared_by_spectral_dataset", "two finite numbers"),
        ({"electron_temperature_eV": [4.0, 1.0]}, "within_declared_validity_domain", "0 < min < max"),
        ({"electron_temperature_eV": [1.0, 4.0]}, "not_declared_by_spectral_dataset", "within_declared_validity_domain"),
    ):
        response = copy.deepcopy(base)
        response["applicability"]["validity_domain"] = domain
        response["applicability"]["domain_status"] = status
        result = validate_spectral_charge_state_consistency(request, response)
        assert not result["ok"], domain
        assert any(expected in failure for failure in result["failures"]), result["failures"]

    response = copy.deepcopy(base)
    response["applicability"]["validity_domain"] = {"electron_temperature_eV": [1.0, 4.0]}
    response["applicability"]["domain_status"] = "within_declared_validity_domain"
    result = validate_spectral_charge_state_consistency(request, response)
    assert result["ok"], result["failures"]


def test_spectral_v02_requires_exact_external_source_alias_mapping():
    request = _request_for(_mixed_state())
    base = _v02_response(request)
    expected_external = base["replaced_equilibrium_equations"]["external_source_sink_term_S_m3_s"]

    response = copy.deepcopy(base)
    del response["removed_row_external_source_m3_s"]
    result = validate_spectral_charge_state_consistency(request, response)
    assert not result["ok"]
    assert any("removed_row_external_source_m3_s" in failure for failure in result["failures"])

    response = copy.deepcopy(base)
    response["removed_row_external_source_m3_s"] = [expected_external]
    result = validate_spectral_charge_state_consistency(request, response)
    assert not result["ok"]
    assert any("must be a mapping" in failure for failure in result["failures"])

    response = copy.deepcopy(base)
    del response["removed_row_external_source_m3_s"]["ArII"]
    result = validate_spectral_charge_state_consistency(request, response)
    assert not result["ok"]
    assert any("exactly ArI and ArII" in failure for failure in result["failures"])

    response = copy.deepcopy(base)
    response["removed_row_external_source_m3_s"]["ArI"] = expected_external["ArI"] + 0.5
    result = validate_spectral_charge_state_consistency(request, response)
    assert not result["ok"]
    assert any("must equal external_source_sink_term_S_m3_s" in failure for failure in result["failures"])


def test_spectral_v02_rejects_legacy_or_malformed_charge_ledger_fields():
    request = _request_for(_mixed_state())
    base = _v02_response(request)

    # Canonical ledger relative error is mandatory; the old alias is rejected.
    response = copy.deepcopy(base)
    value = response["charge_ledger_m3"].pop("charge_neutrality_relative_error")
    response["charge_ledger_m3"]["relative_error_to_true_ne"] = value
    result = validate_spectral_charge_state_consistency(request, response)
    assert not result["ok"]
    assert any("relative_error_to_true_ne" in failure for failure in result["failures"])
    assert any("charge_neutrality_relative_error required" in failure for failure in result["failures"])

    response = copy.deepcopy(base)
    response["charge_ledger_m3"]["charge_neutrality_relative_error"] = 0.25
    result = validate_spectral_charge_state_consistency(request, response)
    assert not result["ok"]
    assert any("charge_neutrality_relative_error inconsistent" in failure for failure in result["failures"])

    # Top-level charge neutrality error is mandatory in v0.2 and must match.
    response = copy.deepcopy(base)
    del response["charge_neutrality_relative_error"]
    result = validate_spectral_charge_state_consistency(request, response)
    assert not result["ok"]
    assert any("charge_neutrality_relative_error required" in failure for failure in result["failures"])

    response = copy.deepcopy(base)
    response["charge_neutrality_relative_error"] = -1.0
    result = validate_spectral_charge_state_consistency(request, response)
    assert not result["ok"]
    assert any("inconsistent with species totals/ne" in failure for failure in result["failures"])

    # Per-ion charge and charge-density ledger entries are mandatory and canonical.
    response = copy.deepcopy(base)
    del response["charge_ledger_m3"]["ion_charges"]
    result = validate_spectral_charge_state_consistency(request, response)
    assert not result["ok"]
    assert any("ion_charges mapping required" in failure for failure in result["failures"])

    response = copy.deepcopy(base)
    response["charge_ledger_m3"]["ion_charges"]["Al+"] = 2
    result = validate_spectral_charge_state_consistency(request, response)
    assert not result["ok"]
    assert any("must equal canonical charge" in failure for failure in result["failures"])

    response = copy.deepcopy(base)
    del response["charge_ledger_m3"]["ion_charge_densities_m3"]["Al+"]
    result = validate_spectral_charge_state_consistency(request, response)
    assert not result["ok"]
    assert any("ion_charge_densities_m3 keys must match" in failure for failure in result["failures"])

    response = copy.deepcopy(base)
    response["charge_ledger_m3"]["ion_charge_densities_m3"]["Al+"] = 0.0
    result = validate_spectral_charge_state_consistency(request, response)
    assert not result["ok"]
    assert any("inconsistent with ion density and charge" in failure for failure in result["failures"])

    response = copy.deepcopy(base)
    response["charge_ledger_m3"]["ar_charge_density_m3"] = 0.0
    result = validate_spectral_charge_state_consistency(request, response)
    assert not result["ok"]
    assert any("ar_charge_density_m3" in failure for failure in result["failures"])

    response = copy.deepcopy(base)
    response["charge_ledger_m3"]["background_ion_charge_density_m3"] = 0.0
    result = validate_spectral_charge_state_consistency(request, response)
    assert not result["ok"]
    assert any("background_ion_charge_density_m3" in failure for failure in result["failures"])

    response = copy.deepcopy(base)
    response["charge_ledger_m3"]["background_policy"] = "metal_cr_solved"
    result = validate_spectral_charge_state_consistency(request, response)
    assert not result["ok"]
    assert any("background_policy" in failure for failure in result["failures"])
