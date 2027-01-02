"""Tests for Phase 5 Mode C observation model, fusion, surrogate-assisted fit, UQ and export."""

from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest

from pvdplasmatwin.data import (
    get_bundled_synthetic_target,
    load_bundled_synthetic_dataset,
    load_bundled_synthetic_metal_dataset,
)
from pvdplasmatwin.inference import (
    AL_REFERENCE_CONDITION,
    DEFAULT_HELDOUT_CONDITIONS,
    OBSERVATION_CHANNELS,
    OES_AR_CALIBRATION,
    PARAMETER_NAMES,
    SURROGATE_OUTPUT_NAMES,
    ModeCObservationModel,
    build_response_surrogate,
    default_assimilation_config,
    export_mode_c_state,
    fusion_identifiability_study,
    generate_synthetic_observations,
    heldout_validation,
    observation_arrays,
    optimize_nitride_process_window,
    profile_likelihood_study_with_observations,
    surrogate_assisted_fit,
    uncertainty_analysis,
)
from pvdplasmatwin.inference.assimilation import _covariance_and_identifiability, make_residual_fn
from pvdplasmatwin.surface import al_n2_synthetic_case


@pytest.fixture(scope="module")
def obs_model():
    return ModeCObservationModel(
        load_bundled_synthetic_dataset(),
        load_bundled_synthetic_metal_dataset(),
        get_bundled_synthetic_target("Al"),
        AL_REFERENCE_CONDITION,
    )


def test_observation_model_channels_scaling_and_errors(obs_model):
    truth = obs_model.predict((0.7, 1.0, 1.0))
    for name in SURROGATE_OUTPUT_NAMES:
        assert name in truth and np.isfinite(truth[name]) and truth[name] > 0.0
    assert truth["electrical_current_A"] == pytest.approx(2.0, rel=2.0e-3)
    assert truth["electron_temperature_eV"] == pytest.approx(2.4850, rel=1.0e-3)
    assert truth["electron_density_m3"] == pytest.approx(9.7394e17, rel=1.0e-3)
    assert truth["metal_ion_fraction"] == pytest.approx(0.08527, rel=2.0e-3)
    assert truth["oes_ar_au"] > 0.0 and OES_AR_CALIBRATION > 0.0
    assert truth["within_rates_validity"] is True and truth["stable"] is True
    # Parameter response directions.
    high_yield = obs_model.predict((0.7, 1.0, 1.15))
    assert high_yield["metal_absorption_density_m3"] > truth["metal_absorption_density_m3"]
    high_wall = obs_model.predict((0.7, 1.2, 1.0))
    assert high_wall["electron_temperature_eV"] != pytest.approx(truth["electron_temperature_eV"])
    # Condition overrides change operating point.
    hov = obs_model.predict((0.7, 1.0, 1.0), condition={"voltage_V": -400.0, "current_A": 2.0})
    assert hov["electrical_current_A"] != pytest.approx(truth["electrical_current_A"])
    vector = obs_model.predict_vector((0.7, 1.0, 1.0))
    assert vector.shape == (len(SURROGATE_OUTPUT_NAMES),)
    np.testing.assert_allclose(vector[0], truth["electrical_current_A"])
    with pytest.raises(TypeError):
        ModeCObservationModel("ar", load_bundled_synthetic_metal_dataset(), obs_model.target, AL_REFERENCE_CONDITION)
    with pytest.raises(ValueError):
        ModeCObservationModel(
            obs_model.ar_rates, obs_model.metal_rates, obs_model.target, {"voltage_V": -350.0}
        )
    with pytest.raises(ValueError):
        obs_model.predict((0.7, 1.0, 1.0), condition={"current_A": 0.0})
    with pytest.raises(ValueError):
        obs_model.predict((0.7, -1.0, 1.0))
    with pytest.raises(ValueError):
        obs_model.predict((0.7, 1.0))


def test_synthetic_observations_replicates_and_disjoint_heldout(obs_model):
    cfg = default_assimilation_config(heldout_conditions=DEFAULT_HELDOUT_CONDITIONS[:3])
    frame_a = generate_synthetic_observations(
        obs_model, cfg.truth_parameters, cfg.reference_condition, seed=cfg.training_seed, dataset="train"
    )
    frame_b = generate_synthetic_observations(
        obs_model, cfg.truth_parameters, cfg.reference_condition, seed=cfg.training_seed, dataset="train"
    )
    assert np.allclose(frame_a["observed"], frame_b["observed"], rtol=0.0, atol=0.0)
    assert len(frame_a) == 3 and set(frame_a["channel"]) == set(OBSERVATION_CHANNELS)
    assert np.all(frame_a["observed"] > 0.0) and np.all(frame_a["sigma"] > 0.0)
    assert np.allclose(
        frame_a["sigma"].to_numpy(),
        frame_a["relative_sigma"].to_numpy() * frame_a["truth"].to_numpy(),
        rtol=1e-14,
    )
    arrays = observation_arrays(frame_a, OBSERVATION_CHANNELS)
    assert set(arrays) == set(OBSERVATION_CHANNELS)
    assert all(arr.size == 1 for arr in arrays.values())
    with pytest.raises(ValueError):
        observation_arrays(frame_a, ("unknown",))
    heldout_frames = []
    for idx, cond in enumerate(cfg.heldout_conditions):
        override = {k: v for k, v in cond.items() if k != "name"}
        heldout_frames.append(
            generate_synthetic_observations(
                obs_model,
                cfg.truth_parameters,
                override,
                seed=cfg.validation_seed + idx,
                dataset="validation",
                condition_id=str(cond["name"]),
            )
        )
    heldout = pd.concat(heldout_frames, ignore_index=True)
    assert len(heldout) == 9
    train_names = {"reference"}
    assert train_names.isdisjoint(set(heldout["condition_id"]))
    assert set(heldout["dataset"]) == {"validation"}


def test_progressive_fusion_identifiability(obs_model):
    cfg = default_assimilation_config()
    fusion = fusion_identifiability_study(obs_model, cfg)
    table = fusion["table"].set_index("subset")
    assert int(table.loc["electrical_only", "rank"]) == 1
    assert bool(table.loc["electrical_only", "identifiable"]) is False
    assert math.isinf(float(table.loc["electrical_only", "condition_number"]))
    assert int(table.loc["electrical_plus_oes", "rank"]) == 2
    assert bool(table.loc["electrical_plus_oes", "identifiable"]) is False
    assert math.isinf(float(table.loc["electrical_plus_oes", "condition_number"]))
    assert int(table.loc["full_fusion", "rank"]) == 3
    assert bool(table.loc["full_fusion", "identifiable"]) is True
    assert 1.0 < float(table.loc["full_fusion", "condition_number"]) < 10.0
    for name in PARAMETER_NAMES:
        assert np.isnan(float(table.loc["electrical_only", f"relative_std_{name}"]))
        assert np.isnan(float(table.loc["electrical_plus_oes", f"relative_std_{name}"]))
        assert np.isfinite(float(table.loc["full_fusion", f"relative_std_{name}"]))
        assert float(table.loc["full_fusion", f"relative_std_{name}"]) > 0.0
    details = fusion["details"]
    S = np.asarray(details["full_fusion"]["relative_sensitivity_matrix"], dtype=float)
    assert S.shape == (3, 3)
    assert np.all(np.isfinite(S))


def test_surrogate_assisted_fit_profiles_uq_heldout_and_mode_c_export(obs_model):
    cfg = default_assimilation_config(
        heldout_conditions=DEFAULT_HELDOUT_CONDITIONS[:2],
    )
    train_frames = []
    for rep in range(int(cfg.training_replicates)):
        frame = generate_synthetic_observations(
            obs_model,
            cfg.truth_parameters,
            cfg.reference_condition,
            channels=cfg.channels,
            relative_sigma=cfg.relative_sigma,
            seed=int(cfg.training_seed) + rep,
            dataset="train",
            condition_id="reference",
        )
        frame["replicate"] = rep
        train_frames.append(frame)
    train = pd.concat(train_frames, ignore_index=True)
    observed = observation_arrays(train, cfg.channels, condition_id="reference")
    surrogate = build_response_surrogate(obs_model, cfg)
    assert surrogate.is_trained and surrogate.metadata()["n_training_nodes"] == 27
    assisted = surrogate_assisted_fit(obs_model, observed, cfg, surrogate=surrogate)
    assert assisted.rank == 3 and assisted.identifiable
    assert math.isfinite(assisted.condition_number) and assisted.condition_number < 10.0
    assert np.all(np.isfinite(assisted.std_errors)) and np.all(assisted.std_errors > 0.0)
    assert np.all(np.isfinite(assisted.truth_z_scores))
    assert float(np.max(np.abs(assisted.truth_relative_errors))) < 0.05
    assert 0.0 <= assisted.reduced_chi2 < 3.0
    assert assisted.dof == 6
    assert np.linalg.norm(assisted.residual) < 10.0
    assert "surrogate_training_time_s" in assisted.timing
    assert assisted.surrogate is surrogate
    assert set(assisted.param_dict()) == set(PARAMETER_NAMES)

    profiles = profile_likelihood_study_with_observations(obs_model, cfg, observed, assisted.x, surrogate)
    electrical = profiles["profiles"]["electrical_only"]
    full = profiles["profiles"]["full_fusion"]
    assert float(electrical["delta_cost"].max()) < 1.0e-6
    assert not profiles["intervals"]["electrical_only"]["bounded_lower"]
    assert not profiles["intervals"]["electrical_only"]["bounded_upper"]
    assert profiles["intervals"]["full_fusion"]["bounded_lower"]
    assert profiles["intervals"]["full_fusion"]["bounded_upper"]
    interval = profiles["intervals"]["full_fusion"]
    assert interval["lower"] <= float(assisted.truth[0]) <= interval["upper"]
    assert float(full["delta_cost"].max()) > 3.84

    uq = uncertainty_analysis(obs_model, assisted, cfg)
    assert bool(uq["parameter_table"]["truth_inside_95_linear"].all())
    ratios = uq["output_table"]["mc_to_linear_ratio"].to_numpy(dtype=float)
    assert np.all(np.isfinite(ratios)) and np.all((ratios > 0.7) & (ratios < 1.3))
    assert bool(uq["output_table"]["truth_in_2sigma_linear"].all())
    assert 0.0 < uq["in_domain_mc_fraction"] <= 1.0
    assert uq["metal_ion_density_relative_sigma_linear"] > 0.0

    # Held-out validation at two independent operating conditions.
    val_frames = []
    for idx, cond in enumerate(cfg.heldout_conditions):
        override = {k: v for k, v in cond.items() if k != "name"}
        val_frames.append(
            generate_synthetic_observations(
                obs_model,
                cfg.truth_parameters,
                override,
                channels=cfg.channels,
                relative_sigma=cfg.relative_sigma,
                seed=int(cfg.validation_seed) + idx,
                dataset="validation",
                condition_id=str(cond["name"]),
            )
        )
    heldout = pd.concat(val_frames, ignore_index=True)
    validation = heldout_validation(obs_model, assisted.x, cfg, heldout)
    assert validation["overall"]["n"] == 6
    assert math.isfinite(validation["overall"]["rmse_over_sigma"])
    assert set(validation["frame"]["condition_id"]) == {c["name"] for c in cfg.heldout_conditions}

    state = export_mode_c_state(
        obs_model,
        assisted,
        uq,
        state_id="test-phase5-mode-c",
        heldout_overall=validation["overall"],
        profiles=profiles["intervals"],
    )
    state.validate()
    assert state.mode == "C"
    assert state.schema_version == "0.2.0"
    assert set(state.uncertainty) == {"electron_density_m3", "electron_temperature_eV", "species/Al", "species/Al+"}
    assert all(float(np.asarray(v).reshape(-1)[0]) > 0.0 for v in state.uncertainty.values())
    assert state.provenance["power_input"] == "mode_C_assimilated_absorbed_power"
    assert state.provenance["mode_c_assimilation"]["rank"] == 3
    assert state.provenance["mode_c_assimilation"]["heldout_validation"]["rmse_over_sigma"] == validation["overall"]["rmse_over_sigma"]
    assert state.applicability["assimilation_mode"] == "C"
    assert state.applicability["observations_origin"] == "synthetic"
    assert state.applicability["status"] == "synthetic_benchmark"
    pred = obs_model.predict(assisted.x)
    assert float(state.electron_temperature_eV[0, 0]) == pytest.approx(pred["electron_temperature_eV"], rel=1e-10)
    assert float(state.electron_density_m3[0, 0]) == pytest.approx(pred["electron_density_m3"], rel=1e-10)


def test_covariance_helpers_residual_errors_and_process_optimization(obs_model):
    # Rank 1 (1x3), rank 2 (2x3), rank 3 (3x3).
    info1 = _covariance_and_identifiability(np.array([[1.0, -1.0, 0.2]]))
    assert info1["rank"] == 1 and info1["identifiable"] is False and math.isinf(info1["condition_number"])
    assert np.all(np.isnan(info1["std_errors"]))
    info2 = _covariance_and_identifiability(np.array([[1.0, 0.0, 1.0], [0.0, 1.0, 1.0]]))
    assert info2["rank"] == 2 and info2["identifiable"] is False and math.isinf(info2["condition_number"])
    info3 = _covariance_and_identifiability(np.eye(3))
    assert info3["rank"] == 3 and info3["identifiable"] is True and info3["condition_number"] == pytest.approx(1.0)
    np.testing.assert_allclose(info3["std_errors"], 1.0)
    with pytest.raises(ValueError):
        _covariance_and_identifiability(np.ones(3))

    observed = observation_arrays(
        generate_synthetic_observations(obs_model, (0.7, 1.0, 1.0), AL_REFERENCE_CONDITION, seed=1),
        OBSERVATION_CHANNELS,
    )
    residual_fn = make_residual_fn(lambda x: obs_model.predict(x), observed, OBSERVATION_CHANNELS, {"electrical_current_A": 0.02, "oes_ar_au": 0.03, "metal_absorption_density_m3": 0.04})
    r_truth = residual_fn(np.array([0.7, 1.0, 1.0]))
    assert r_truth.shape == (3,) and np.all(np.isfinite(r_truth))
    r_bad = residual_fn(np.array([0.7, -1.0, 1.0]))
    assert r_bad.shape == (3,) and np.all(np.abs(r_bad) > 1e5)
    with pytest.raises(ValueError):
        default_assimilation_config(parameter_bounds=((0.8, 0.5), (0.7, 1.4), (0.8, 1.2)))
    with pytest.raises(ValueError):
        default_assimilation_config(truth_parameters=(0.2, 1.0, 1.0))
    with pytest.raises(ValueError):
        default_assimilation_config(channels=("bad_channel",))

    opt = optimize_nitride_process_window(al_n2_synthetic_case())
    assert opt["best"]["feasible"] is True
    assert opt["best"]["branch"] == "low_p"
    assert opt["best"]["theta_target"] <= opt["constraints"]["max_target_coverage"] + 1e-12
    assert opt["objective_improvement_fraction_vs_baseline"] > 0.20
    assert opt["baseline"]["feasible"] is True
    assert "no real device" in opt["scope"].lower()
    with pytest.raises(ValueError):
        optimize_nitride_process_window(al_n2_synthetic_case(), q_min_sccm=1.0, q_max_sccm=0.5)
    with pytest.raises(ValueError):
        optimize_nitride_process_window(al_n2_synthetic_case(), max_target_coverage=0.0)
