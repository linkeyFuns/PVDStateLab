"""Phase 16C tests: v0.2 integrated extension export and strict convergence semantics."""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pandas as pd

from pvdplasmatwin.constants import KB_J_PER_K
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
from pvdplasmatwin.discharge.irm_solver import HipimsPeriodicSolution
from pvdplasmatwin.export import hipims_periodic_to_plasma_state
from pvdplasmatwin.state import SCHEMA_VERSION


def _all_extension_model(**overrides):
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
        couple_neutral_gas_dynamic=True,
        couple_ar_star_penning=True,
        couple_two_group_electrons=True,
    )
    base.update(overrides)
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
        IrmParameters(**base),
        waveform,
    )


def _extension_solution(model):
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
    solution = HipimsPeriodicSolution(
        waveform=SimpleNamespace(to_dict=lambda: {"source": "phase16c-test"}),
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
        message="synthetic extension export test",
        wall_time_s=0.0,
        dense_solution=None,
    )
    return solution


def test_plasma_state_v02_exports_all_integrated_extensions_with_closed_fields():
    model = _all_extension_model()
    solution = _extension_solution(model)
    state = hipims_periodic_to_plasma_state(model, solution, mode="B", state_id="phase16c-extensions")
    state.validate()
    assert SCHEMA_VERSION == "0.2.0"
    assert state.schema_version == "0.2.0"

    gas_density = np.asarray(state.gas_density_m3)
    gas_temp = np.asarray(state.gas_temperature_K)
    gas_pressure = np.asarray(state.gas_pressure_Pa)
    gas_u = np.asarray(state.gas_internal_energy_density_J_m3)
    assert gas_density.shape == (3, 2)
    np.testing.assert_allclose(gas_pressure, gas_density * KB_J_PER_K * gas_temp, rtol=1.0e-12)
    np.testing.assert_allclose(gas_u, 1.5 * gas_density * KB_J_PER_K * gas_temp, rtol=1.0e-12)

    assert "Ar*" in state.species_densities_m3
    assert state.level_populations_m3 is None
    groups = state.electron_groups
    assert groups["model"] == "two_group_effective"
    total_e = np.asarray(state.electron_density_m3)
    hot = np.asarray(groups["hot_density_m3"])
    cold = np.asarray(groups["cold_density_m3"])
    assert np.all(hot > 0.0) and np.all(cold > 0.0)
    np.testing.assert_allclose(hot + cold, total_e, rtol=1.0e-12)
    assert np.all(np.asarray(groups["hot_temperature_eV"]) > np.asarray(groups["cold_temperature_eV"]))
    np.testing.assert_allclose(
        np.asarray(groups["hot_energy_density_J_m3"]) + np.asarray(groups["cold_energy_density_J_m3"]),
        1.5 * total_e * np.asarray(state.electron_temperature_eV) * 1.602176634e-19,
        rtol=1.0e-9,
    )

    species = state.species_densities_m3
    totals = state.species_totals_m3
    for element in ("Ar", "Al"):
        neutral = np.zeros_like(total_e)
        ion = np.zeros_like(total_e)
        for key, arr in species.items():
            if key == "Ar*" and element == "Ar":
                neutral = neutral + np.asarray(arr)
            elif key == element:
                neutral = neutral + np.asarray(arr)
            elif key == f"{element}+":
                ion = ion + np.asarray(arr)
        np.testing.assert_allclose(totals[f"{element}_total_neutral"], neutral, rtol=1.0e-12)
        np.testing.assert_allclose(totals[f"{element}_total_ion"], ion, rtol=1.0e-12)
    np.testing.assert_allclose(totals["Ar_total"], totals["Ar_total_neutral"] + totals["Ar_total_ion"])

    coupling = state.applicability["phase15_integrated_coupling"]
    assert coupling["extension_fields_exported_in_plasma_state"] is True
    assert coupling["exported_extension_fields"]["resolved_metal_level_populations"] is False
    credibility = state.applicability["data_credibility"]
    assert credibility["status"] == "synthetic_benchmark"
    assert state.applicability["physical_validation"]["status"] == "not_validated"


def test_wp1_strict_final_resolved_metric_requirement_is_enforced_by_solver_contract():
    # The exact retry/raise behavior is covered in tests/discharge/test_irm_solver.py;
    # here we lock the production tolerance values used by Phase 16A/16C validation.
    import importlib.util
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    spec = importlib.util.spec_from_file_location(
        "phase16c_validation_script", root / "scripts" / "run_phase16c_validation.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.PERIODIC_TOLERANCE == 1.0e-4
    assert module.CLOSURE_TOLERANCE == 1.0e-5
    assert module.WP1_CONFIG_ORDER == ("base", "gas", "ar_star", "two_group", "gas_ar_star", "all")
    assert module.WP2_CONFIG_ORDER == ("base", "gas", "ar_star_pool", "ar_star_penning", "two_group", "all")
    good_metrics = {
        "max_closure_relative": 1.0e-6,
        "pulse_energy_imbalance_relative": 1.0e-6,
        "final_resolved_max_log_state_change": 1.0e-4,
        "last_iteration_max_log_state_change": 1.0e-4,
    }
    ok, checks = module._strict_solution_ok(
        SimpleNamespace(
            converged=True,
            period_metrics=good_metrics,
            periodic_tolerance=module.PERIODIC_TOLERANCE,
            closure_tolerance=module.CLOSURE_TOLERANCE,
        )
    )
    assert ok is True, checks
    bad_metrics = dict(good_metrics, final_resolved_max_log_state_change=1.0001e-4)
    ok_bad, checks_bad = module._strict_solution_ok(
        SimpleNamespace(
            converged=True,
            period_metrics=bad_metrics,
            periodic_tolerance=module.PERIODIC_TOLERANCE,
            closure_tolerance=module.CLOSURE_TOLERANCE,
        )
    )
    assert ok_bad is False
    assert checks_bad["final_resolved_within_tolerance"] is False
