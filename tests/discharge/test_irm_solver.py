"""Tests for the Phase 3 periodic IRM solver and time-resolved export."""

from __future__ import annotations


import numpy as np
import pytest

from pvdplasmatwin.data import (
    get_bundled_synthetic_target,
    load_bundled_synthetic_dataset,
    load_bundled_synthetic_metal_dataset,
)
from pvdplasmatwin.discharge import (
    HipimsIrmModel,
    HipimsPeriodicSolveError,
    IrmParameters,
    build_trapezoidal_pulse_waveform,
    solve_periodic_hipims,
)
from pvdplasmatwin.export import hipims_periodic_to_plasma_state
from pvdplasmatwin.state import load_plasma_state, save_plasma_state


@pytest.fixture(scope="module")
def baseline_case():
    ar = load_bundled_synthetic_dataset()
    metal = load_bundled_synthetic_metal_dataset()
    target = get_bundled_synthetic_target("Al")
    waveform = build_trapezoidal_pulse_waveform(
        period_s=1.0e-3,
        on_voltage_V=-600.0,
        on_current_A=10.0,
        pulse_duration_s=1.0e-4,
        rise_s=1.0e-5,
        fall_s=1.0e-5,
        current_delay_s=1.0e-5,
    )
    params = IrmParameters(
        volume_ir_m3=0.001,
        volume_bulk_m3=0.009,
        target_area_m2=0.005,
        effective_wall_loss_area_bulk_m2=0.05,
    )
    model = HipimsIrmModel(ar, metal, target, params, waveform)
    solution = solve_periodic_hipims(model, max_periods=50)
    return model, solution


def test_periodic_solution_converges_and_closes(baseline_case):
    model, solution = baseline_case
    assert solution.converged
    assert solution.n_periods <= 50
    assert solution.period_s == 1.0e-3
    assert solution.n_times == 201
    assert solution.time_s[0] == 0.0 and solution.time_s[-1] == pytest.approx(1.0e-3)
    assert np.all(np.diff(solution.time_s) > 0.0)
    assert solution.states.shape == (201, 10)
    assert np.all(np.isfinite(solution.states)) and np.all(solution.states > 0.0)
    assert solution.states.shape[1] == len(solution.state_names)
    assert solution.zone_ids == ("IR", "bulk")
    assert solution.electron_density_m3.shape == (201, 2)
    assert solution.electron_temperature_eV.shape == (201, 2)
    assert np.all(solution.electron_temperature_eV > 0.0)
    assert np.all(solution.electron_density_m3 > 0.0)

    pm = solution.period_metrics
    assert pm["converged"] is True
    assert pm["final_resolved_max_log_state_change"] <= solution.periodic_tolerance
    assert pm["max_closure_relative"] <= solution.closure_tolerance
    assert pm["pulse_energy_imbalance_relative"] <= solution.closure_tolerance
    assert pm["electron_particle_closure_relative"] < 1.0e-5
    assert pm["argon_nuclei_closure_relative"] < 1.0e-5
    assert pm["metal_nuclei_closure_relative"] < 1.0e-5
    assert pm["electron_energy_closure_relative"] < 1.0e-5
    assert pm["pulse_energy_input_J"] > 0.0
    assert pm["pulse_energy_input_J"] == pytest.approx(pm["pulse_energy_loss_J"], rel=1.0e-5)
    assert len(solution.period_summaries) == solution.n_periods
    assert bool(solution.period_summaries.iloc[-1]["converged"]) is True
    assert solution.period_summaries["period_index"].tolist() == list(range(1, solution.n_periods + 1))

    s = solution.summary
    assert s["peak_Te_ir_eV"] > 1.0 and s["peak_Te_ir_eV"] < 5.0
    assert s["peak_Te_bulk_eV"] > 1.0 and s["peak_Te_bulk_eV"] < 5.0
    assert s["peak_ne_ir_m3"] > s["peak_ne_bulk_m3"] > 0.0
    assert 0.05 < s["min_ir_argon_depletion_fraction"] < s["max_ir_argon_depletion_fraction"] < 0.9
    assert 0.1 < s["peak_self_sputter_fraction"] < 1.0
    assert s["peak_effective_sputter_yield"] > model.target.sputter_yield(600.0)
    assert 0.0 < s["see_heating_fraction_of_absorbed_energy"] < 1.0
    assert s["absorbed_heating_energy_per_pulse_J"] <= s["electrical_energy_per_pulse_J"]
    assert s["fine_grid_vs_ode_input_relative_difference"] < 1.0e-5
    assert s["absorbed_heating_energy_per_pulse_J"] == pytest.approx(pm["pulse_energy_input_J"], rel=1.0e-5)
    assert (
        s["ion_target_energy_per_pulse_J"]
        + s["see_sheath_energy_per_pulse_J"]
        + s["plasma_potential_energy_per_pulse_J"]
    ) == pytest.approx(s["electrical_energy_per_pulse_J"], rel=1.0e-12)
    assert (
        s["see_heating_energy_per_pulse_J"] + s["other_heating_energy_per_pulse_J"]
    ) == pytest.approx(s["absorbed_heating_energy_per_pulse_J"], rel=1.0e-12)
    assert s["electrical_energy_per_pulse_J"] == pytest.approx(0.470, rel=0.02)
    assert s["see_heating_fraction_of_absorbed_energy"] == pytest.approx(0.58, abs=0.02)

    frame = solution.to_frame()
    assert len(frame) == 201
    assert "Te_ir_eV" in solution.diagnostics.columns
    assert "metal_ion_fraction_ir" in solution.diagnostics.columns
    assert "ir_argon_depletion_fraction" in solution.diagnostics.columns
    assert "electrical_power_W" in solution.diagnostics.columns
    assert solution.cumulative_time_series.shape == (201, 7)
    assert len(solution.cumulative_names) == 7


def test_periodic_export_roundtrip(baseline_case, tmp_path):
    model, solution = baseline_case
    state = hipims_periodic_to_plasma_state(
        model, solution, mode="B", state_id="test-hipims-irm-periodic"
    )
    state.validate()
    assert state.mode == "B"
    assert state.zone_ids == ("IR", "bulk")
    assert state.n_times == solution.n_times == 201
    assert state.eedf is None
    assert set(state.species_ids) == {"Ar", "Ar+", "Al", "Al+"}
    assert state.zones[0].volume_m3 == pytest.approx(0.001)
    assert state.zones[0].target_area_m2 == pytest.approx(0.005)
    assert state.zones[0].wall_loss_area_m2 is None
    assert state.zones[1].volume_m3 == pytest.approx(0.009)
    assert state.zones[1].target_area_m2 is None
    assert state.zones[1].wall_loss_area_m2 == pytest.approx(0.05)
    assert state.electron_density_m3.shape == (201, 2)
    assert state.electron_temperature_eV.shape == (201, 2)
    assert state.species_densities_m3["Al+"].shape == (201, 2)
    np.testing.assert_allclose(
        state.electron_density_m3,
        state.species_densities_m3["Ar+"] + state.species_densities_m3["Al+"],
        rtol=1e-13,
        atol=1e-6,
    )
    np.testing.assert_allclose(state.voltage_V[:, 0], state.voltage_V[:, 1])
    np.testing.assert_allclose(state.current_A[:, 0], state.current_A[:, 1])
    assert np.max(state.absorbed_power_W.sum(axis=1)) == pytest.approx(
        solution.summary["peak_absorbed_heating_power_W"]
    )
    assert np.all(state.absorbed_power_W >= 0.0)
    assert state.gas_pressure_Pa.shape == (201, 2)
    prov = state.provenance
    assert prov["model"] == "ar_metal_hipims_irm_0d_two_zone"
    assert prov["mode"] == "B"
    assert prov["power_input"] == "mode_B_periodic_waveform_eta_see_eta_other"
    assert prov["target"]["origin"] == "synthetic"
    assert prov["rates"]["metal"]["dataset_id"] == "ar_metal_synthetic_rate_benchmark_v0.1"
    assert prov["solution"]["converged"] is True
    assert prov["solution"]["period_metrics"]["max_closure_relative"] < 1.0e-5
    assert prov["gas_rarefaction_closure"]["effective_closure"] is True
    assert prov["self_sputtering_closure"]["self_sputter_yield_ratio"] == pytest.approx(1.2)
    assert prov["secondary_electron_heating"]["see_heating_efficiency"] == pytest.approx(0.7)
    assert any("eedf=None" in note for note in prov["assumptions"])
    assert state.applicability["status"] == "synthetic_benchmark"
    assert state.applicability["time_resolved_periodic"] is True
    assert state.applicability["metal_spectra_or_cr_included"] is False
    assert state.applicability["within_rates_validity"] is False

    manifest = save_plasma_state(state, tmp_path / "hipims_state.json")
    loaded = load_plasma_state(manifest)
    loaded.validate()
    assert loaded.state_id == "test-hipims-irm-periodic"
    assert loaded.zone_ids == ("IR", "bulk")
    assert loaded.n_times == 201
    assert loaded.eedf is None
    assert np.allclose(loaded.electron_density_m3, state.electron_density_m3)
    assert np.allclose(loaded.species_densities_m3["Al+"], state.species_densities_m3["Al+"])
    with pytest.raises(ValueError):
        hipims_periodic_to_plasma_state(model, solution, mode="A")
    with pytest.raises(TypeError):
        hipims_periodic_to_plasma_state("model", solution)
    with pytest.raises(TypeError):
        hipims_periodic_to_plasma_state(model, "solution")


def test_periodic_solver_input_validation_and_nonconvergence(baseline_case):
    model, _ = baseline_case
    with pytest.raises(TypeError):
        solve_periodic_hipims("model")
    with pytest.raises(ValueError):
        solve_periodic_hipims(model, periodic_tolerance=0.0)
    with pytest.raises(ValueError):
        solve_periodic_hipims(model, closure_tolerance=0.0)
    with pytest.raises(ValueError):
        solve_periodic_hipims(model, max_periods=1)
    with pytest.raises(ValueError):
        solve_periodic_hipims(model, outputs_per_period=2)
    with pytest.raises(ValueError):
        solve_periodic_hipims(model, rtol=0.0)
    with pytest.raises(ValueError):
        solve_periodic_hipims(model, final_rtol=-1.0)
    with pytest.raises(ValueError):
        solve_periodic_hipims(model, method="Euler")
    with pytest.raises(ValueError):
        solve_periodic_hipims(model, initial_state=np.ones(5))
    with pytest.raises(HipimsPeriodicSolveError):
        solve_periodic_hipims(model, max_periods=2, periodic_tolerance=1.0e-14)


def test_phase11_maintenance_credibility_fields_and_dense_states(baseline_case):
    model, solution = baseline_case
    summary = solution.summary
    cred = summary["credibility"]
    for key in (
        "within_rates_validity_fraction_active_phase",
        "within_rates_validity_fraction_high_current_phase",
        "within_rates_validity_fraction_main_current_phase",
        "within_rates_validity_fraction_afterglow",
        "current_maintained_during_active_phase",
        "current_maintained_during_high_current_phase",
        "current_maintained_during_main_current_phase",
        "current_supply_deficit_fraction_main_current_phase",
        "credible_for_main_current_phase_analysis",
        "credible_for_full_period_analysis",
        "physical_validity_status",
        "status_flags",
        "device_validation_eligible",
    ):
        assert key in cred
        assert key in summary or key in cred
    assert cred["device_validation_eligible"] is False
    assert summary["credible_for_main_current_phase_analysis"] == cred["credible_for_main_current_phase_analysis"]
    assert summary["credible_for_main_current_phase_analysis"] == bool(
        cred["current_maintained_during_main_current_phase"]
        and cred["within_rates_validity_main_current_phase"]
        and not cred["nonphysical_condition_detected"]
    )
    min_main = summary["min_current_maintenance_ratio_during_main_current_phase"]
    if min_main == min_main:  # not NaN: main-current window exists
        assert cred["current_maintained_during_main_current_phase"] == bool(min_main >= 1.0 - 1.0e-6)
    if model.params.current_closure == "imposed" and not cred["current_maintained_during_active_phase"]:
        assert "imposed_current_exceeds_bohm_supply_not_clipped" in cred["status_flags"]
    assert "current_supply_limited" in cred["status_flags"] or cred["current_maintained_during_active_phase"]
    assert "afterglow" in summary
    assert summary["afterglow"]["afterglow_time_fraction"] >= 0.0

    # Dense interpolation must reproduce the stored final-period grid and reject invalid times.
    sampled = solution.states_at_times([0.0, solution.period_s * 0.5, solution.period_s])
    assert sampled.shape == (3, 10)
    np.testing.assert_allclose(sampled[0], solution.states[0], rtol=1.0e-9)
    np.testing.assert_allclose(sampled[-1], solution.states[-1], rtol=1.0e-9)
    with pytest.raises(ValueError):
        solution.states_at_times([-1.0e-9])
    with pytest.raises(ValueError):
        solution.states_at_times([solution.period_s + 1.0e-9])
    with pytest.raises(ValueError):
        solution.states_at_times([[0.0, 1.0e-5]])


def test_final_resolved_state_change_above_tolerance_retries_instead_of_accepting(
    baseline_case, monkeypatch
):
    import pvdplasmatwin.discharge.irm_solver as irm_solver_module

    model, known = baseline_case
    original_integrate = irm_solver_module._integrate_one_period
    original_log_change = model.log_state_change
    state = {"tight_calls": 0, "force": False}

    def wrapped_integrate(*args, **kwargs):
        result = original_integrate(*args, **kwargs)
        if kwargs.get("dense_output"):
            state["tight_calls"] += 1
            if state["tight_calls"] == 1:
                state["force"] = True
        return result

    def forced_log_change(y0, y1):
        if state["force"]:
            state["force"] = False
            return 5.0 * float(model.periodic_tolerance if hasattr(model, "periodic_tolerance") else 1.0e-4)
        return original_log_change(y0, y1)

    monkeypatch.setattr(irm_solver_module, "_integrate_one_period", wrapped_integrate)
    monkeypatch.setattr(model, "log_state_change", forced_log_change)
    solution = solve_periodic_hipims(
        model,
        initial_state=known.states[0],
        periodic_tolerance=1.0e-4,
        max_periods=10,
    )
    assert solution.converged
    assert state["tight_calls"] >= 2
    assert solution.period_metrics["final_resolved_max_log_state_change"] <= 1.0e-4
    assert bool(solution.period_summaries["resolved_period_retry"].fillna(False).any())


def test_final_resolved_state_change_above_tolerance_raises_when_budget_exhausted(
    baseline_case, monkeypatch
):
    import pvdplasmatwin.discharge.irm_solver as irm_solver_module

    model, known = baseline_case
    original_integrate = irm_solver_module._integrate_one_period
    original_log_change = model.log_state_change
    state = {"force": False}

    def wrapped_integrate(*args, **kwargs):
        result = original_integrate(*args, **kwargs)
        if kwargs.get("dense_output"):
            state["force"] = True
        return result

    def forced_log_change(y0, y1):
        if state["force"]:
            state["force"] = False
            return 5.0e-4
        return original_log_change(y0, y1)

    monkeypatch.setattr(irm_solver_module, "_integrate_one_period", wrapped_integrate)
    monkeypatch.setattr(model, "log_state_change", forced_log_change)
    with pytest.raises(HipimsPeriodicSolveError) as excinfo:
        solve_periodic_hipims(
            model,
            initial_state=known.states[0],
            periodic_tolerance=1.0e-4,
            max_periods=2,
        )
    assert excinfo.value.event == "final_resolved_state_change_exceeds_tolerance"
    assert "final resolved period state change" in str(excinfo.value)


def test_anderson_gas_candidate_recovers_linear_fixed_point_and_guards_steps():
    from pvdplasmatwin.discharge.irm_solver import _anderson_gas_candidate

    xs: list[np.ndarray] = []
    gs: list[np.ndarray] = []
    x = 0.0
    for _ in range(5):
        g = 0.8 * x + 2.0
        xs.append(np.array([x]))
        gs.append(np.array([g]))
        candidate, info = _anderson_gas_candidate(
            xs, gs, history_depth=4, max_log_step=100.0
        )
        if candidate is None:
            x = g
        else:
            assert info["reason"] == "accepted"
            x = float(candidate[0])
    assert x == pytest.approx(10.0, rel=1e-9)

    # Oversized jumps are clipped to the configured log-step safety bound.
    xs_small = [np.array([0.0]), np.array([2.0])]
    gs_small = [np.array([2.0]), np.array([3.6])]
    clipped, info = _anderson_gas_candidate(xs_small, gs_small, max_log_step=0.5)
    assert clipped is not None
    assert info["reason"] == "clipped_max_log_step"
    assert info["clipped"] is True
    assert abs(float(clipped[0]) - 2.0) <= 0.5 + 1e-12

    # Degenerate or insufficient history never produces a candidate.
    assert _anderson_gas_candidate([np.array([0.0])], [np.array([0.0])])[0] is None
    same_x = [np.array([1.0]), np.array([1.0])]
    same_g = [np.array([1.0]), np.array([1.0])]
    assert _anderson_gas_candidate(same_x, same_g)[0] is None


def test_anderson_gas_acceleration_option_validation(baseline_case):
    model, _ = baseline_case
    with pytest.raises(ValueError, match="requires dynamic neutral gas"):
        solve_periodic_hipims(model, acceleration="anderson_gas")
    with pytest.raises(ValueError, match="acceleration must be"):
        solve_periodic_hipims(model, acceleration="aitken")
    with pytest.raises(ValueError, match="acceleration_history"):
        solve_periodic_hipims(model, acceleration="none", acceleration_history=0)
    with pytest.raises(ValueError, match="acceleration_damping"):
        solve_periodic_hipims(model, acceleration="none", acceleration_damping=0.0)
    with pytest.raises(ValueError, match="acceleration_start_period"):
        solve_periodic_hipims(model, acceleration="none", acceleration_start_period=0)
    with pytest.raises(ValueError, match="acceleration_max_log_step"):
        solve_periodic_hipims(model, acceleration="none", acceleration_max_log_step=0.0)
