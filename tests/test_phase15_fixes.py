"""Phase 15 review-closure tests: reverse gas transport and operating-point classification."""

from __future__ import annotations

import json

import numpy as np
import pytest

from pvdplasmatwin.constants import KB_J_PER_K
from pvdplasmatwin.discharge import (
    NeutralGasParameters,
    simulate_neutral_gas_pulse,
    neutral_gas_rhs,
)
from pvdplasmatwin.discharge.operating_domain import (
    classify_failed_periodic_attempt,
    classify_periodic_operating_point,
)
from pvdplasmatwin.interop import build_arspec_cr_request
from pvdplasmatwin.spectral_consistency import (
    FIXED_STATE_SPECTRUM_SCHEMA,
    FIXED_STATE_SPECTRUM_VERSION,
    validate_spectral_charge_state_consistency,
)
from pvdplasmatwin.state import PlasmaState, Zone


def _gas_params(**overrides):
    base = dict(
        volume_ir_m3=0.01,
        volume_bulk_m3=0.01,
        target_area_m2=0.00196,
        reservoir_density_m3=1.0e20,
        reservoir_temperature_K=300.0,
        refill_frequency_per_s=0.0,
        pressure_exchange_volume_flow_m3_s=0.05,
        sputter_wind_thermalization_efficiency=0.0,
        sputter_wind_speed_m_s=0.0,
        gas_heating_power_ir_W_m3=0.0,
        wall_energy_loss_frequency_per_s=0.0,
    )
    base.update(overrides)
    return NeutralGasParameters(**base)


def _initial_state(params, t_ir=300.0, t_b=300.0, n_ir=None, n_b=None):
    n_ir = params.reservoir_density_m3 if n_ir is None else n_ir
    n_b = params.reservoir_density_m3 if n_b is None else n_b
    e_ir = 1.5 * n_ir * KB_J_PER_K * t_ir
    e_b = 1.5 * n_b * KB_J_PER_K * t_b
    return np.array([n_ir, n_b, e_ir, e_b], dtype=float)


def test_reverse_exchange_uses_bulk_upstream_temperature_and_conserves_energy():
    params = _gas_params()
    # Equal densities -> pressure difference is driven purely by temperature.
    y0 = _initial_state(params, t_ir=300.0, t_b=1200.0)
    rhs0 = neutral_gas_rhs(0.0, y0, params)
    assert rhs0["exchange_number_flow_m3_s"] < 0.0
    assert rhs0["exchange_donor_temperature_K"] == pytest.approx(1200.0)
    result = simulate_neutral_gas_pulse(params, y0, window_s=1.0e-3, n_output=201)
    assert result["final_T_g_ir_K"] > 310.0
    # The bulk donor loses particles at its own specific internal energy, so
    # its temperature is essentially unchanged while the IR heats up.
    assert result["final_T_g_bulk_K"] == pytest.approx(1200.0, rel=1.0e-6)
    # Energy is transported from hot bulk to cold IR, not deposited at cold donor energy.
    assert abs(result["energy_balance_residual_J"]) < 1.0e-6
    assert result["T_g_ir_K"][-1] > result["T_g_ir_K"][0]


def test_forward_exchange_uses_ir_upstream_temperature_and_conserves_energy():
    params = _gas_params()
    y0 = _initial_state(params, t_ir=1200.0, t_b=300.0)
    rhs0 = neutral_gas_rhs(0.0, y0, params)
    assert rhs0["exchange_number_flow_m3_s"] > 0.0
    assert rhs0["exchange_donor_temperature_K"] == pytest.approx(1200.0)
    result = simulate_neutral_gas_pulse(params, y0, window_s=1.0e-3, n_output=201)
    assert result["final_T_g_ir_K"] == pytest.approx(1200.0, rel=1.0e-6)
    assert result["final_T_g_bulk_K"] > 310.0
    assert abs(result["energy_balance_residual_J"]) < 1.0e-6


def test_refill_outflow_carries_local_zone_temperature_not_reservoir():
    params = _gas_params(
        reservoir_density_m3=1.0e19,
        refill_frequency_per_s=100.0,
        pressure_exchange_volume_flow_m3_s=0.0,
    )
    y0 = _initial_state(params, t_ir=1500.0, t_b=1500.0, n_ir=1.0e20, n_b=1.0e20)
    rhs0 = neutral_gas_rhs(0.0, y0, params)
    assert rhs0["refill_number_flow_ir_m3_s"] < 0.0
    assert rhs0["refill_number_flow_bulk_m3_s"] < 0.0
    assert rhs0["refill_donor_temperature_ir_K"] == pytest.approx(1500.0)
    assert rhs0["refill_donor_temperature_bulk_K"] == pytest.approx(1500.0)
    result = simulate_neutral_gas_pulse(params, y0, window_s=1.0e-5, n_output=101)
    # The outflow removes hot local internal energy; it must not be accounted
    # at the 300 K reservoir specific energy.
    assert result["integrated_net_refill_m3"] < 0.0
    expected_energy_drop = (
        result["integrated_net_refill_m3"] * 1.5 * KB_J_PER_K * 1500.0
    )
    assert result["energy_change_J"] == pytest.approx(expected_energy_drop, rel=0.05)
    assert abs(result["energy_balance_residual_J"]) < 1.0e-6
    initial_total_particles = (1.0e20 * params.volume_ir_m3) + (1.0e20 * params.volume_bulk_m3)
    assert abs(result["particle_balance_residual_m3"]) < 1.0e-4 * initial_total_particles


def test_ignition_limited_is_not_misclassified_as_stable_maintained():
    result = classify_periodic_operating_point(
        within_rates_validity_main_current_phase=True,
        current_maintained_during_main_current_phase=True,
        current_maintained_during_active_phase=False,
        max_ir_argon_depletion_fraction=0.2,
        peak_ne_ir_m3=1.0e18,
    )
    assert result["classification"] == "ignition_limited"
    assert result["numerical_convergence"] == "converged_periodic_solution"
    assert result["physical_validity"] == "within_rates_validity_main_current_phase"
    assert "active_phase" in result["discharge_maintenance"]


def test_stable_maintenance_requires_both_main_and_active_phase():
    result = classify_periodic_operating_point(
        within_rates_validity_main_current_phase=True,
        current_maintained_during_main_current_phase=True,
        current_maintained_during_active_phase=True,
        max_ir_argon_depletion_fraction=0.2,
        peak_ne_ir_m3=1.0e18,
    )
    assert result["classification"] == "stable_maintained"
    assert result["physical_validity"] == "within_rates_validity_main_current_phase"
    assert result["discharge_maintenance"] == "maintained_main_and_active_phase"


def test_out_of_validity_domain_has_priority_and_failure_is_explicit():
    result = classify_periodic_operating_point(
        within_rates_validity_main_current_phase=False,
        current_maintained_during_main_current_phase=False,
        current_maintained_during_active_phase=False,
        max_ir_argon_depletion_fraction=0.2,
        peak_ne_ir_m3=1.0e18,
    )
    assert result["classification"] == "out_of_validity_domain"
    assert result["physical_validity"] == "outside_rates_validity_domain"

    failed = classify_failed_periodic_attempt(
        RuntimeError("integration failed"), event="electron_density_floor", period_index=3
    )
    assert failed["classification"] == "numerical_failure"
    assert failed["numerical_convergence"] == "not_converged"
    assert failed["physical_validity"] == "not_assessed_numerical_failure"
    assert failed["discharge_maintenance"] == "not_assessed_numerical_failure"


def _pure_ar_request():
    state = PlasmaState(
        state_id="phase15-spectral-consistency",
        mode="A",
        time_s=[0.0],
        zones=[Zone(id="IR", volume_m3=0.01, target_area_m2=0.002, wall_loss_area_m2=0.05)],
        species_densities_m3={"Ar": [[1.2e20]], "Ar+": [[4.0e17]]},
        electron_density_m3=[[4.0e17]],
        electron_temperature_eV=[[2.5]],
        gas_pressure_Pa=[[0.5]],
        gas_temperature_K=[[300.0]],
    )
    return build_arspec_cr_request(state, request_id="phase15-test")


def _fixed_spectrum_result(request):
    record = request["records"][0]
    ar_i = float(record["ar_ground_m3"])
    ar_ii = float(record["ar_ion_m3"])
    lines = [
        {
            "transition_id": "rad:ArI:T07->ArI:T02",
            "upper_level_id": "ArI:T07",
            "lower_level_id": "ArI:T02",
            "species": "ArI",
            "wavelength_nm": 811.75,
            "radiance_W_m2_sr": 1.8,
        },
        {
            "transition_id": "fac82_rad:ArII:T27->ArII:T08",
            "upper_level_id": "ArII:T27",
            "lower_level_id": "ArII:T08",
            "species": "ArII",
            "wavelength_nm": 434.93,
            "radiance_W_m2_sr": 0.002,
        },
        {
            "transition_id": "rad:MC250NIST:047->023",
            "upper_level_id": "ArII:MC2024:L047",
            "lower_level_id": "ArII:T21",
            "species": "ArII",
            "wavelength_nm": 461.09,
            "radiance_W_m2_sr": 0.0005,
        },
    ]
    return {
        "schema": FIXED_STATE_SPECTRUM_SCHEMA,
        "schema_version": FIXED_STATE_SPECTRUM_VERSION,
        "request_id": request["request_id"],
        "request_record_index": 0,
        "electron_density_m3": ar_ii,
        "input_targets_m3": {"ArI": ar_i, "ArII": ar_ii, "ArIII": 0.0},
        "species_totals_m3": {"ArI": ar_i, "ArII": ar_ii, "ArIII": 0.0},
        "charge_density_m3": ar_ii,
        "charge_neutrality_relative_error": 0.0,
        "line_counts_by_species": {"ArI": 1, "ArII": 2, "ArIII": 0},
        "lines": lines,
        "key_lines": [dict(lines[0], name="ArI_811p75"), dict(lines[1], name="ArII_434p93")],
        "solver_acceptance": {
            "full_matrix_residual_ok": True,
            "nonnegative_ok": True,
            "particle_number_conservation_ok": True,
            "fixed_charge_state_conservation_ok": True,
            "charge_neutrality_ok": True,
            "all_imposed_targets_exact": True,
        },
    }


def test_spectral_consistency_accepts_exact_ar_i_and_ar_ii_with_neutrality():
    request = _pure_ar_request()
    validation = validate_spectral_charge_state_consistency(request, _fixed_spectrum_result(request))
    assert validation["ok"] is True
    assert validation["failures"] == []
    assert validation["line_counts_by_species"] == {"ArI": 1, "ArII": 2, "ArIII": 0}
    assert validation["key_line_species"] == ["ArI", "ArII"]
    assert validation["charge_neutrality_relative_error"] == pytest.approx(0.0)


def test_spectral_consistency_rejects_legacy_single_species_and_free_run_output():
    request = _pure_ar_request()
    result = _fixed_spectrum_result(request)
    result["schema"] = "legacy_arspectwin_cli_output"
    result["lines"] = [line for line in result["lines"] if line["species"] == "ArI"]
    result["line_counts_by_species"] = {"ArI": 1, "ArII": 0, "ArIII": 0}
    result["solver_acceptance"]["charge_neutrality_ok"] = None
    validation = validate_spectral_charge_state_consistency(request, result)
    assert validation["ok"] is False
    joined = " | ".join(validation["failures"])
    assert "schema must be" in joined
    assert "ArII" in joined
    assert "charge_neutrality_ok" in joined


def test_spectral_consistency_rejects_wrong_charge_state_density_and_species_labels():
    request = _pure_ar_request()
    result = _fixed_spectrum_result(request)
    record = request["records"][0]
    result["species_totals_m3"]["ArI"] = 0.99 * record["ar_ground_m3"]
    result["species_totals_m3"]["ArII"] = 500.0 * record["ar_ion_m3"]
    result["lines"][0]["species"] = "ArII"
    result["lines"][0]["transition_id"] = "rad:ArI:T07->ArI:T02"
    validation = validate_spectral_charge_state_consistency(request, result)
    assert validation["ok"] is False
    joined = " | ".join(validation["failures"])
    assert "does not preserve target" in joined
    assert "charge neutrality violated" in joined
    assert "species identifiers" in joined

def _coupled_model(**overrides):
    from pvdplasmatwin.data import (
        get_bundled_synthetic_target,
        load_bundled_synthetic_dataset,
        load_bundled_synthetic_metal_dataset,
    )
    from pvdplasmatwin.discharge import (
        HipimsIrmModel,
        IrmParameters,
        build_trapezoidal_pulse_waveform,
    )

    base = dict(
        volume_ir_m3=0.001,
        volume_bulk_m3=0.009,
        target_area_m2=0.005,
        effective_wall_loss_area_bulk_m2=0.05,
        current_closure="bohm_limited",
        neutral_gas_refill_frequency_per_s=1000.0,
        neutral_gas_pressure_exchange_volume_flow_m3_s=1.0e-4,
        neutral_gas_sputter_wind_thermalization_efficiency=0.05,
        neutral_gas_sputter_wind_speed_m_s=1.0e4,
        neutral_gas_wall_energy_loss_frequency_per_s=10.0,
        ar_star_initial_density_m3=1.0e15,
        ar_star_stepwise_rate_m3_s=1.0e-15,
        ar_star_penning_rate_m3_s=4.2e-15,
        two_group_hot_fraction=0.05,
    )
    base.update(overrides)
    params = IrmParameters(**base)
    waveform = build_trapezoidal_pulse_waveform(
        period_s=1.0e-3,
        on_voltage_V=-450.0,
        on_current_A=5.0,
        pulse_duration_s=8.0e-5,
        rise_s=1.0e-5,
        fall_s=1.0e-5,
        n_uniform=31,
    )
    return HipimsIrmModel(
        load_bundled_synthetic_dataset(),
        load_bundled_synthetic_metal_dataset(),
        get_bundled_synthetic_target("Al"),
        params,
        waveform,
    )


def test_integrated_neutral_gas_coupling_uses_upstream_temperature_and_closes_ledger():
    model = _coupled_model(couple_neutral_gas_dynamic=True)
    y = model.initial_state_guess(electron_density_m3=1.0e17, electron_temperature_eV=2.5)
    assert model.state_size == 12
    t = 4.0e-5
    # Same ground density in both zones, hotter IR: pressure drives IR->bulk flow.
    t_ir = 900.0
    t_b = 300.0
    n_ir, n_b = y[0], y[5]
    y_hot_ir = y.copy()
    y_hot_ir[10] = 1.5 * n_ir * KB_J_PER_K * t_ir
    y_hot_ir[11] = 1.5 * n_b * KB_J_PER_K * t_b
    _, terms = model.rhs_and_balance(t, y_hot_ir)
    assert terms["q_exchange_particles_s"] > 0.0
    assert terms["gas_temperature_ir_K"] == pytest.approx(t_ir, rel=1.0e-12)
    # Bulk receives IR donor specific internal energy, not cold bulk energy.
    assert terms["gas_flow_exchange_bulk_W_m3"] > 0.0
    assert terms["gas_flow_exchange_ir_W_m3"] < 0.0
    u_ir = 1.5 * KB_J_PER_K * t_ir
    assert terms["gas_flow_exchange_bulk_W_m3"] == pytest.approx(
        (terms["q_exchange_particles_s"] / model.params.volume_bulk_m3) * u_ir,
        rel=1.0e-12,
    )
    assert abs(terms["gas_energy_balance_residual_ir_W_m3"]) <= 1.0e-9 * max(
        abs(terms["gas_internal_energy_density_ir_J_m3"]) / model.params.volume_ir_m3, 1.0
    )
    assert abs(terms["gas_energy_balance_residual_bulk_W_m3"]) <= 1.0e-9 * max(
        abs(terms["gas_internal_energy_density_bulk_J_m3"]) / model.params.volume_bulk_m3, 1.0
    )
    diag = model.diagnostics(t, y_hot_ir)
    scale = max(
        abs(terms["electron_source_global"]), abs(terms["electron_loss_global"]), 1.0
    )
    assert abs(diag.argon_nuclei_balance_residual_global_s) <= 1.0e-9 * scale

    # Reverse direction: hot bulk drives flow back to cold IR with bulk donor T.
    y_hot_b = y.copy()
    y_hot_b[10] = 1.5 * n_ir * KB_J_PER_K * 300.0
    y_hot_b[11] = 1.5 * n_b * KB_J_PER_K * 1200.0
    _, terms_rev = model.rhs_and_balance(t, y_hot_b)
    assert terms_rev["q_exchange_particles_s"] < 0.0
    assert terms_rev["gas_temperature_bulk_K"] == pytest.approx(1200.0, rel=1.0e-12)
    u_b = 1.5 * KB_J_PER_K * 1200.0
    assert terms_rev["gas_flow_exchange_ir_W_m3"] == pytest.approx(
        (-terms_rev["q_exchange_particles_s"] / model.params.volume_ir_m3) * u_b,
        rel=1.0e-12,
    )
    assert abs(terms_rev["gas_energy_balance_residual_ir_W_m3"]) < 1.0e-6
    assert abs(terms_rev["gas_energy_balance_residual_bulk_W_m3"]) < 1.0e-6


def test_integrated_ar_star_penning_coupling_conserves_nuclei_and_adds_electrons():
    base_model = _coupled_model()
    model = _coupled_model(couple_ar_star_penning=True)
    y = model.initial_state_guess(electron_density_m3=1.0e17, electron_temperature_eV=2.5)
    assert model.state_size == 12
    t = 4.0e-5
    y[10] = 5.0e13
    y[11] = 2.0e13
    _, terms = model.rhs_and_balance(t, y)
    diag = model.diagnostics(t, y)
    assert terms["ar_star_source_ir_m3_s"] > 0.0
    assert terms["penning_source_ir_m3_s"] > 0.0
    assert terms["ar_star_stepwise_source_ir_m3_s"] > 0.0
    assert diag.ar_star_density_ir_m3 == pytest.approx(5.0e13)
    assert diag.ar_star_density_bulk_m3 == pytest.approx(2.0e13)
    # Ar* inventory is part of global Ar; changing it changes only the Ar total.
    y2 = y.copy()
    y2[10] *= 2.0
    q1 = model.global_totals(y)
    q2 = model.global_totals(y2)
    assert q2[1] - q1[1] == pytest.approx(model.params.volume_ir_m3 * 5.0e13, rel=1.0e-12)
    assert q2[0] == pytest.approx(q1[0], rel=1.0e-15)
    assert q2[2] == pytest.approx(q1[2], rel=1.0e-15)
    # Penning + stepwise source appear in the global electron source ledger.
    expected_electron_source = (
        model.params.volume_ir_m3
        * (
            terms["src_ar_ir"]
            + terms["src_m_ir"]
            + terms["ar_star_stepwise_source_ir_m3_s"]
            + terms["penning_source_ir_m3_s"]
        )
        + model.params.volume_bulk_m3
        * (
            terms["src_ar_b"]
            + terms["src_m_b"]
            + terms["ar_star_stepwise_source_bulk_m3_s"]
            + terms["penning_source_bulk_m3_s"]
        )
    )
    assert terms["electron_source_global"] == pytest.approx(expected_electron_source, rel=1.0e-12)
    scale_e = max(abs(terms["electron_source_global"]), abs(terms["electron_loss_global"]), 1.0)
    scale_m = max(abs(terms["metal_source_global"]), abs(terms["metal_loss_global"]), 1.0)
    assert abs(diag.electron_particle_balance_residual_global_s) <= 1.0e-9 * scale_e
    assert abs(diag.metal_nuclei_balance_residual_global_s) <= 1.0e-9 * scale_m
    assert abs(diag.argon_nuclei_balance_residual_global_s) <= 1.0e-9 * scale_e
    assert abs(diag.electron_energy_balance_residual_global_W) <= 1.0e-9 * max(
        abs(terms["energy_in_global"]), abs(terms["energy_loss_global"]), 1.0
    )
    # Base no-coupling model has no extension states and is unchanged.
    assert base_model.state_size == 10
    y_base = base_model.initial_state_guess(electron_density_m3=1.0e17, electron_temperature_eV=2.5)
    f_base, terms_base = base_model.rhs_and_balance(t, y_base)
    assert f_base.size == 10
    assert terms_base.get("penning_source_ir_m3_s") is None


def test_integrated_two_group_electrons_preserve_total_electron_energy_rhs_without_double_counting():
    base_model = _coupled_model()
    model = _coupled_model(couple_two_group_electrons=True)
    y = model.initial_state_guess(electron_density_m3=1.0e17, electron_temperature_eV=2.5)
    assert model.state_size == 12
    t = 4.0e-5
    f_hot = model.params.two_group_hot_fraction
    # Degenerate split (te_hot == te_cold == total Te): group-resolved collision
    # rates and losses must reproduce the single-group model exactly, proving
    # the added hot-electron equation does not double-count any loss channel.
    y_equal = y.copy()
    y_equal[10] = f_hot * y[4]
    y_equal[11] = f_hot * y[9]
    y_base = y_equal[:10]
    f_coupled, terms = model.rhs_and_balance(t, y_equal)
    f_base, terms_base = base_model.rhs_and_balance(t, y_base)
    np.testing.assert_allclose(f_coupled[:10], f_base, rtol=1.0e-10, atol=1.0e-10)
    assert terms["hot_electron_loss_fraction_ir"] == pytest.approx(f_hot, rel=1.0e-6)
    assert terms["p_inelastic_ir"] == pytest.approx(terms_base["p_inelastic_ir"], rel=1.0e-8)
    assert terms["loss_ir"] == pytest.approx(terms_base["loss_ir"], rel=1.0e-8)
    assert abs(f_coupled[4] - (terms["p_in_ir_density"] - terms["loss_ir"] - terms["p_ex_ir"])) <= 1.0e-10 * max(
        abs(terms["p_in_ir_density"]), abs(terms["loss_ir"]), 1.0
    )
    assert abs(f_coupled[10] - (terms["two_group_input_hot_fraction_used"] * terms["p_in_ir_density"] - terms["hot_electron_loss_ir_W_m3"] - terms["hot_cold_exchange_ir_W_m3"] - terms["hot_cold_interzone_exchange_ir_W_m3"])) <= 1.0e-10 * max(
        abs(terms["p_in_ir_density"]), abs(terms["loss_ir"]), 1.0
    )
    # Asymmetric hot group: hot/cold temperatures diverge and group-resolved
    # rates/losses feed the main electron energy equation with exact closure.
    y_asym = y.copy()
    y_asym[10] = 0.5 * y[4]
    y_asym[11] = 0.5 * y[9]
    f_asym, terms_asym = model.rhs_and_balance(t, y_asym)
    assert terms_asym["hot_electron_temperature_ir_eV"] > terms_asym["cold_electron_temperature_ir_eV"]
    assert 0.0 < terms_asym["hot_electron_loss_fraction_ir"] < 1.0
    assert 0.0 < terms_asym["hot_electron_loss_fraction_bulk"] < 1.0
    assert terms_asym["hot_electron_loss_ir_W_m3"] > 0.0
    assert terms_asym["hot_electron_loss_bulk_W_m3"] > 0.0
    assert terms_asym["group_averaged_rate_ratio_ir"] > 1.0
    assert np.all(np.isfinite(f_asym))
    assert abs(f_asym[4] - (terms_asym["p_in_ir_density"] - terms_asym["loss_ir"] - terms_asym["p_ex_ir"])) <= 1.0e-10 * max(
        abs(terms_asym["p_in_ir_density"]), abs(terms_asym["loss_ir"]), 1.0
    )
    diag = model.diagnostics(t, y_asym)
    assert abs(diag.electron_energy_balance_residual_global_W) <= 1.0e-9 * max(
        abs(terms_asym["energy_in_global"]), abs(terms_asym["energy_loss_global"]), 1.0
    )
    quantities = model.state_quantities(y_asym)
    assert quantities["hot_electron_temperature_eV"][0] == pytest.approx(
        terms_asym["hot_electron_temperature_ir_eV"]
    )
    assert quantities["hot_electron_temperature_eV"][0] == pytest.approx(
        quantities["hot_electron_temperature_eV"][1], rel=1.0e-12
    )
    assert quantities["hot_electron_temperature_eV"][0] > quantities["cold_electron_temperature_eV"][0]


def _write_checkpoint(
    path,
    model,
    *,
    start=0.15,
    target=1.0,
    parameter=1.0,
    state=None,
    names=None,
    extra=None,
    fingerprint=True,
):
    from pvdplasmatwin.discharge.checkpoint import checkpoint_fingerprint_payload
    from pvdplasmatwin.discharge.irm_solver import (
        CONTINUATION_CHECKPOINT_EXTRA,
        CONTINUATION_CHECKPOINT_SCHEMA,
        CONTINUATION_CHECKPOINT_VERSION,
    )

    if state is None:
        state = model.initial_state_guess(electron_density_m3=1.0e17, electron_temperature_eV=2.5)
    payload = {
        "schema": CONTINUATION_CHECKPOINT_SCHEMA,
        "schema_version": CONTINUATION_CHECKPOINT_VERSION,
        "start_parameter": start,
        "target_parameter": target,
        "parameter": parameter,
        "n_periods": 12,
        "state_names": list(model.state_names) if names is None else names,
        "state": [float(v) for v in np.asarray(state, dtype=float)],
    }
    if fingerprint:
        payload.update(
            checkpoint_fingerprint_payload(
                model, extra=dict(CONTINUATION_CHECKPOINT_EXTRA, **(extra or {}))
            )
        )
    path.write_text(json.dumps(payload), encoding="utf-8")


def test_continuation_checkpoint_at_target_resumes_without_resolving(tmp_path):
    from pvdplasmatwin.discharge import solve_periodic_hipims_continuation

    model = _coupled_model()
    checkpoint = tmp_path / "checkpoint.json"
    _write_checkpoint(checkpoint, model)
    saved_state = model.initial_state_guess(electron_density_m3=1.0e17, electron_temperature_eV=2.5)
    result = solve_periodic_hipims_continuation(
        lambda _scale: model,
        start=0.15,
        target=1.0,
        max_total_attempts=4,
        checkpoint_path=checkpoint,
        resume_from_checkpoint=True,
    )
    assert result.converged is True
    assert result.reached_parameter == pytest.approx(1.0)
    assert result.resumed_from_parameter == pytest.approx(1.0)
    assert result.checkpoint_saves == 0
    assert result.attempts == ()
    assert result.last_converged_solution is None
    np.testing.assert_allclose(result.last_converged_state, saved_state)


def test_continuation_checkpoint_validation_rejects_mismatch_and_corruption(tmp_path):
    from pvdplasmatwin.discharge import solve_periodic_hipims_continuation

    model = _coupled_model()
    checkpoint = tmp_path / "checkpoint.json"
    _write_checkpoint(checkpoint, model, start=0.2)
    with pytest.raises(ValueError, match="start/target"):
        solve_periodic_hipims_continuation(
            lambda _scale: model, start=0.15, target=1.0,
            checkpoint_path=checkpoint, resume_from_checkpoint=True,
        )
    _write_checkpoint(checkpoint, model, state=np.ones(9))
    with pytest.raises(ValueError, match="state size"):
        solve_periodic_hipims_continuation(
            lambda _scale: model, start=0.15, target=1.0,
            checkpoint_path=checkpoint, resume_from_checkpoint=True,
        )
    _write_checkpoint(checkpoint, model, names=["wrong"] * model.state_size)
    with pytest.raises(ValueError, match="state_names"):
        solve_periodic_hipims_continuation(
            lambda _scale: model, start=0.15, target=1.0,
            checkpoint_path=checkpoint, resume_from_checkpoint=True,
        )
    payload = json.loads(checkpoint.read_text(encoding="utf-8"))
    payload["state"][0] = -1.0
    checkpoint.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValueError, match="must be > 0"):
        solve_periodic_hipims_continuation(
            lambda _scale: model, start=0.15, target=1.0,
            checkpoint_path=checkpoint, resume_from_checkpoint=True,
        )
    # Missing full model/config/data/version fingerprint is refused as stale.
    _write_checkpoint(checkpoint, model, fingerprint=False)
    with pytest.raises(ValueError, match="fingerprint"):
        solve_periodic_hipims_continuation(
            lambda _scale: model, start=0.15, target=1.0,
            checkpoint_path=checkpoint, resume_from_checkpoint=True,
        )
    # A modified state without updating the payload digest is corruption.
    _write_checkpoint(checkpoint, model)
    payload = json.loads(checkpoint.read_text(encoding="utf-8"))
    payload["fingerprint"]["package_version"] = "0.0.0-forged"
    checkpoint.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValueError, match="fingerprint digest mismatch"):
        solve_periodic_hipims_continuation(
            lambda _scale: model, start=0.15, target=1.0,
            checkpoint_path=checkpoint, resume_from_checkpoint=True,
        )
    # A valid digest over a stale model/config fingerprint is refused.
    from pvdplasmatwin.discharge.checkpoint import fingerprint_digest

    _write_checkpoint(checkpoint, model, extra={"run_context": "changed"})
    payload = json.loads(checkpoint.read_text(encoding="utf-8"))
    payload["fingerprint_sha256"] = fingerprint_digest(payload["fingerprint"])
    checkpoint.write_text(json.dumps(payload), encoding="utf-8")
    with pytest.raises(ValueError, match="fingerprint"):
        solve_periodic_hipims_continuation(
            lambda _scale: model, start=0.15, target=1.0,
            checkpoint_path=checkpoint, resume_from_checkpoint=True,
        )


def test_continuation_checkpoint_fingerprint_changes_with_model_config_and_version():
    from pvdplasmatwin.discharge.checkpoint import checkpoint_fingerprint_payload
    from pvdplasmatwin.discharge.irm_solver import CONTINUATION_CHECKPOINT_EXTRA

    base = _coupled_model()
    payload = checkpoint_fingerprint_payload(base, extra=CONTINUATION_CHECKPOINT_EXTRA)
    same = checkpoint_fingerprint_payload(_coupled_model(), extra=CONTINUATION_CHECKPOINT_EXTRA)
    assert payload["fingerprint"] == same["fingerprint"]
    assert payload["fingerprint_sha256"] == same["fingerprint_sha256"]
    changed_config = checkpoint_fingerprint_payload(
        _coupled_model(effective_wall_loss_area_bulk_m2=0.06),
        extra=CONTINUATION_CHECKPOINT_EXTRA,
    )
    assert changed_config["fingerprint_sha256"] != payload["fingerprint_sha256"]
    changed_model = checkpoint_fingerprint_payload(
        _coupled_model(couple_neutral_gas_dynamic=True), extra=CONTINUATION_CHECKPOINT_EXTRA
    )
    assert changed_model["fingerprint"]["state_size"] == 12
    assert changed_model["fingerprint_sha256"] != payload["fingerprint_sha256"]
    changed_extra = checkpoint_fingerprint_payload(
        base, extra=dict(CONTINUATION_CHECKPOINT_EXTRA, run_context="other")
    )
    assert changed_extra["fingerprint_sha256"] != payload["fingerprint_sha256"]
    fp = payload["fingerprint"]
    assert fp["package_version"]
    assert fp["plasma_state_schema_version"]
    assert fp["model_class"] == "HipimsIrmModel"
    assert fp["state_size"] == base.state_size
    assert fp["rate_datasets"]
    assert fp["waveform"]["period_s"] == pytest.approx(base.waveform.period_s)
    assert fp["waveform"]["current_sha256"]
    assert fp["waveform"]["time_sha256"]
    assert fp["solver_state_transform"]["version"] == "1.0.0"


def test_cli_phase15_integrated_coupling_and_continuation_flags_propagate(tmp_path):
    from pvdplasmatwin.cli import _hipims_model_from_args, build_parser

    parser = build_parser()
    checkpoint = tmp_path / "phase15_checkpoint.json"
    args = parser.parse_args(
        [
            "hipims-periodic",
            "--couple-neutral-gas-dynamic",
            "--couple-ar-star-penning",
            "--couple-two-group-electrons",
            "--continuation-start-scale",
            "0.15",
            "--continuation-target-scale",
            "1.0",
            "--checkpoint",
            str(checkpoint),
            "--resume-checkpoint",
        ]
    )
    _, _, _, model = _hipims_model_from_args(args)
    params = model.params
    assert params.couple_neutral_gas_dynamic is True
    assert params.couple_ar_star_penning is True
    assert params.couple_two_group_electrons is True
    assert model.state_size == 16
    for name in (
        "ir_gas_internal_energy_density_J_m3",
        "bulk_gas_internal_energy_density_J_m3",
        "ir_ar_star_density_m3",
        "bulk_ar_star_density_m3",
        "ir_hot_electron_energy_density_J_m3",
        "bulk_hot_electron_energy_density_J_m3",
    ):
        assert name in model.state_names
    assert args.continuation_start_scale == pytest.approx(0.15)
    assert args.continuation_target_scale == pytest.approx(1.0)
    assert args.checkpoint == str(checkpoint)
    assert args.resume_checkpoint is True

    defaults = parser.parse_args(["hipims-periodic"])
    _, _, _, default_model = _hipims_model_from_args(defaults)
    assert default_model.params.couple_neutral_gas_dynamic is False
    assert default_model.params.couple_ar_star_penning is False
    assert default_model.params.couple_two_group_electrons is False
    assert default_model.state_size == 10
    assert not any("gas_internal_energy" in name or "hot_electron" in name for name in default_model.state_names)


def test_hipims_export_records_phase15_coupling_metadata_without_changing_schema():
    from types import SimpleNamespace

    import pandas as pd

    from pvdplasmatwin.discharge.irm_solver import HipimsPeriodicSolution
    from pvdplasmatwin.export import hipims_periodic_to_plasma_state
    from pvdplasmatwin.state import SCHEMA_VERSION

    model = _coupled_model(couple_neutral_gas_dynamic=True)
    diagnostics = pd.DataFrame(
        {
            "voltage_V": [-450.0, -450.0, 0.0],
            "effective_current_A": [5.0, 5.0, 0.0],
            "heating_ir_power_W": [10.0, 10.0, 0.0],
            "heating_bulk_power_W": [5.0, 5.0, 0.0],
            "absorbed_heating_power_W": [15.0, 15.0, 0.0],
        }
    )
    y = model.initial_state_guess(electron_density_m3=1.0e17, electron_temperature_eV=2.5)
    states = np.vstack([y, y, y])
    waveform = SimpleNamespace(to_dict=lambda: {"source": "phase15-test"})
    solution = HipimsPeriodicSolution(
        waveform=waveform,
        period_s=1.0e-3,
        time_s=np.array([0.0, 5.0e-4, 1.0e-3]),
        states=states,
        state_names=model.state_names,
        zone_ids=("IR", "bulk"),
        diagnostics=diagnostics,
        cumulative_time_series=np.zeros((3, 7)),
        cumulative_names=tuple(f"c{i}" for i in range(7)),
        period_summaries=pd.DataFrame([{"period_index": 1}]),
        period_metrics={"converged": True},
        summary={"within_rates_validity": True},
        initial_state=y.copy(),
        final_state=y.copy(),
        converged=True,
        n_periods=1,
        periodic_tolerance=1.0e-4,
        closure_tolerance=1.0e-5,
        rtol=1.0e-6,
        final_rtol=1.0e-6,
        method="BDF",
        total_nfev=1,
        final_nfev=1,
        message="synthetic metadata test",
        wall_time_s=0.0,
        dense_solution=None,
    )
    state = hipims_periodic_to_plasma_state(model, solution, mode="B", state_id="phase15-export-metadata")
    assert SCHEMA_VERSION == "0.2.0"
    coupling = state.applicability["phase15_integrated_coupling"]
    assert coupling["enabled"] is True
    assert coupling["neutral_gas_dynamic"] is True
    assert coupling["ar_star_penning"] is False
    assert coupling["two_group_electrons"] is False
    assert coupling["state_size"] == 12
    assert coupling["extension_fields_exported_in_plasma_state"] is True
    assert coupling["plasma_state_schema_version"] == "0.2.0"
    assert state.provenance["phase15_integrated_coupling"] == coupling
    assert set(state.species_ids) == {"Ar", "Ar+", "Al", "Al+"}
    assert state.gas_density_m3 is not None
    assert state.gas_internal_energy_density_J_m3 is not None


def test_wp4_converged_checkpoint_reuse_returns_metrics_instead_of_failure(tmp_path):
    import importlib.util
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location(
        "phase15_validation_script", root / "scripts" / "run_phase15_validation.py"
    )
    script = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(script)

    model = _coupled_model()
    case = {
        "case_id": "Al_p0.5_V600_I2",
        "target": "Al",
        "pressure_Pa": 0.5,
        "voltage_V": -600.0,
        "current_A": 2.0,
    }
    state = model.initial_state_guess(electron_density_m3=1.0e17, electron_temperature_eV=2.5)
    checkpoint = tmp_path / "wp4_converged.json"
    script._write_wp4_checkpoint(
        checkpoint,
        case=case,
        model=model,
        state=state,
        status="converged",
        attempts=[{"budget_periods": 30, "status": "converged"}],
        last_change=2.0e-5,
        last_closure=1.0e-6,
        summary={"peak_Te_ir_eV": 2.4, "within_rates_validity_main_current_phase": True},
        period_metrics={
            "final_resolved_max_log_state_change": 2.0e-5,
            "max_closure_relative": 1.0e-6,
            "pulse_energy_imbalance_relative": 5.0e-7,
        },
        n_periods=12,
    )
    solution, attempts, final_state, outcome = script._solve_case_adaptive(
        model,
        case=case,
        initial_state=state,
        checkpoint_path=checkpoint,
        is_anchor=True,
        reuse_checkpoint=True,
    )
    assert outcome == "checkpoint_converged"
    assert solution is not None
    assert solution.n_periods == 12
    assert solution.summary["peak_Te_ir_eV"] == pytest.approx(2.4)
    assert solution.period_metrics["max_closure_relative"] == pytest.approx(1.0e-6)
    np.testing.assert_allclose(final_state, state)
    assert attempts[-1]["source"] == "checkpoint_converged"


def test_phase15_capability_manifest_and_workbench_sync_tokens():
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    manifest = (root / "src" / "pvdplasmatwin" / "data" / "manifests" / "model_capabilities_v0.1.json").read_text(
        encoding="utf-8"
    )
    workbench = (root / "src" / "pvdplasmatwin" / "app" / "unified_workbench.py").read_text(encoding="utf-8")
    assert "fixed_charge_state" in manifest
    assert "Phase 15" in manifest or "phase15" in manifest.lower()
    for token in ("couple_neutral_gas_dynamic", "couple_ar_star_penning", "couple_two_group_electrons"):
        assert token in workbench
