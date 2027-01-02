"""CLI smoke and contract tests."""

from __future__ import annotations

import json

import pytest

from pvdplasmatwin.cli import main
from pvdplasmatwin.state import load_plasma_state


def test_cli_info_reports_schema_and_independence(capsys):
    assert main(["info"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["package"] == "pvdplasmatwin"
    assert payload["plasma_state_schema"] == "0.2.0"
    assert payload["phase1_required_species"] == ["Ar", "Ar+"]
    assert payload["phase1_optional_species"] == ["Ar*"]
    assert "none" in payload["arspec_dependency"]


def test_cli_demo_state_and_validate_state(tmp_path, capsys):
    manifest = tmp_path / "demo_state.json"
    assert main(["demo-state", "--output", str(manifest)]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["summary"]["state_id"] == "demo-synthetic-ar-steady"
    assert manifest.exists() and manifest.with_suffix(".npz").exists()

    assert main(["validate-state", str(manifest)]) == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["n_times"] == 1
    assert summary["species_ids"] == ["Ar", "Ar+", "Ar*"]
    assert summary["has_eedf"] is True
    assert summary["applicability"]["status"] == "demo_only"


def test_cli_validate_state_missing_file_returns_error_code(tmp_path, capsys):
    assert main(["validate-state", str(tmp_path / "missing.json")]) == 2
    captured = capsys.readouterr()
    assert "error:" in captured.err
    assert captured.out == ""


def test_cli_rates_defaults_to_bundled_synthetic_dataset(capsys):
    assert main(["rates", "--te", "2", "3", "--n-points", "300"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["dataset_id"] == "ar_synthetic_rate_benchmark_v0.1"
    assert payload["origin"] == "synthetic"
    assert payload["redistributable"] is True
    assert [p["process_id"] for p in payload["processes"]] == [
        "ar_elastic_momentum_transfer",
        "ar_excitation_lumped",
        "ar_ionization",
    ]
    rates = payload["maxwellian_rate_coefficients_m3_s"]
    assert set(rates) == {"2", "3"}
    assert set(rates["3"]) == {
        "ar_elastic_momentum_transfer",
        "ar_excitation_lumped",
        "ar_ionization",
    }
    assert rates["3"]["ar_ionization"] > rates["2"]["ar_ionization"] > 0.0
    assert rates["3"]["ar_elastic_momentum_transfer"] > 0.0


def test_cli_info_includes_rate_manifest_versions(capsys):
    assert main(["info"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["rate_manifest_version"] == "0.1.0"
    assert payload["rate_data_version"] == "0.1.0"


def test_cli_global_steady_exports_valid_plasma_state(tmp_path, capsys):
    manifest = tmp_path / "steady" / "plasma_state.json"
    assert main(["global-steady", "--power-W", "200", "--state-out", str(manifest)]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["model"] == "pure_ar_0d_global_model"
    assert payload["rates_origin"] == "synthetic"
    steady = payload["steady"]
    assert steady["success"] is True and steady["stable"] is True
    assert steady["electron_temperature_eV"] == pytest.approx(2.749129, rel=1.0e-5)
    assert steady["relative_residual"] < 1.0e-8
    assert payload["state_manifest"] == str(manifest)
    assert manifest.exists() and manifest.with_suffix(".npz").exists()

    state = load_plasma_state(manifest)
    state.validate()
    assert state.mode == "A"
    assert set(state.species_ids) == {"Ar", "Ar+"}
    assert state.n_times == 1
    assert state.eedf is not None
    assert state.absorbed_power_W[0, 0] == 200.0
    assert state.applicability["status"] == "synthetic_benchmark"
    assert state.provenance["rates"]["dataset_id"] == "ar_synthetic_rate_benchmark_v0.1"

    assert main(["validate-state", str(manifest)]) == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["state_id"] == state.state_id
    assert summary["mode"] == "A"


def test_cli_global_steady_mode_b_and_argument_errors(tmp_path, capsys):
    manifest = tmp_path / "mode_b_state.json"
    assert (
        main(
            [
                "global-steady",
                "--mode",
                "B",
                "--voltage-V",
                "-300",
                "--current-A",
                "1.0",
                "--efficiency",
                "0.8",
                "--state-out",
                str(manifest),
            ]
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["steady"]["absorbed_power_W"] == pytest.approx(240.0)
    state = load_plasma_state(manifest)
    assert state.mode == "B"
    assert state.voltage_V[0, 0] == -300.0 and state.current_A[0, 0] == 1.0
    assert state.absorbed_power_W[0, 0] == 240.0
    assert state.provenance["power_input"] == "mode_B_dc_eta_abs_V_I"

    assert main(["global-steady", "--mode", "B"]) == 2
    assert "--voltage-V" in capsys.readouterr().err
    assert main(["global-steady", "--power-W", "200", "--voltage-V", "-300"]) == 2
    assert "only used with --mode B" in capsys.readouterr().err
    assert main(["global-steady", "--include-excited-pool"]) == 2
    assert "--star-quench-per-s" in capsys.readouterr().err
    assert main(["global-steady", "--power-W", "0"]) == 2
    captured = capsys.readouterr()
    assert "error:" in captured.err and captured.out == ""


def test_cli_global_transient_hold_and_power_step(tmp_path, capsys):
    manifest = tmp_path / "transient" / "plasma_state.json"
    assert (
        main(
            [
                "global-transient",
                "--power-W",
                "100",
                "--step-to-power-W",
                "400",
                "--duration-s",
                "0.5",
                "--n-times",
                "11",
                "--state-out",
                str(manifest),
            ]
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["step_to_power_W"] == 400.0
    assert payload["n_times"] == 11
    assert payload["method"] == "Radau"
    assert abs(payload["final_electron_temperature_eV"] - 2.749129) < 5.0e-3
    assert payload["max_particle_closure_relative"] < 1.0e-8
    assert payload["max_energy_closure_relative"] < 1.0e-8
    state = load_plasma_state(manifest)
    assert state.n_times == 11
    assert state.eedf is None
    assert state.absorbed_power_W[-1, 0] == 400.0
    assert state.provenance["model_kind"] == "transient"

    # Mode B cannot take a power step; zero duration is invalid.
    assert (
        main(
            [
                "global-transient",
                "--mode",
                "B",
                "--voltage-V",
                "-300",
                "--current-A",
                "1.0",
                "--efficiency",
                "0.8",
                "--step-to-power-W",
                "300",
            ]
        )
        == 2
    )
    assert "mode A" in capsys.readouterr().err
    assert main(["global-transient", "--duration-s", "0"]) == 2
    assert "--duration-s" in capsys.readouterr().err


def test_cli_global_scan_parameter_values_and_csv(tmp_path, capsys):
    csv_path = tmp_path / "scan.csv"
    assert (
        main(
            [
                "global-scan",
                "--parameter",
                "gas_pressure_Pa",
                "--values",
                "0.2",
                "0.5",
                "1.0",
                "2.0",
                "--csv-out",
                str(csv_path),
            ]
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["parameter"] == "gas_pressure_Pa"
    assert len(payload["rows"]) == 4
    assert all(row["success"] for row in payload["rows"])
    temperatures = [row["electron_temperature_eV"] for row in payload["rows"]]
    assert temperatures == sorted(temperatures, reverse=True)
    assert temperatures[0] > temperatures[-1]
    assert all(row["relative_residual"] < 1.0e-8 for row in payload["rows"])
    assert csv_path.exists() and "electron_temperature_eV" in csv_path.read_text(encoding="utf-8-sig")

    # Power values include a deliberate failure at P=0, recorded rather than raised.
    assert main(["global-scan", "--parameter", "absorbed_power_W", "--values", "0", "100"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["rows"][0]["success"] is False
    assert payload["rows"][1]["success"] is True

    # Mode B fixes absorbed power, so scanning absorbed_power_W is rejected.
    assert (
        main(
            [
                "global-scan",
                "--mode",
                "B",
                "--voltage-V",
                "-300",
                "--current-A",
                "1.0",
                "--efficiency",
                "0.8",
                "--parameter",
                "absorbed_power_W",
                "--values",
                "100",
                "200",
            ]
        )
        == 2
    )
    assert "mode B fixes absorbed power" in capsys.readouterr().err


def test_cli_metal_steady_mode_b_and_mode_a(tmp_path, capsys):
    manifest = tmp_path / "metal" / "al_mode_b.json"
    assert (
        main(
            [
                "metal-steady",
                "--target",
                "Al",
                "--mode",
                "B",
                "--voltage-V",
                "-350",
                "--current-A",
                "2",
                "--efficiency",
                "0.7",
                "--edge-to-center",
                "0.5",
                "--target-edge-to-center",
                "0.92",
                "--gas-exchange-per-s",
                "50",
                "--state-out",
                str(manifest),
            ]
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["model"] == "ar_metal_0d_global_model"
    assert payload["target"]["element"] == "Al"
    assert payload["metal_rates_origin"] == "synthetic"
    assert payload["operating_point"]["absorbed_power_W"] == pytest.approx(490.0)
    assert payload["operating_point"]["sputter_yield"] == pytest.approx(0.7090909090909091)
    assert payload["steady"]["success"] is True and payload["steady"]["stable"] is True
    assert payload["steady"]["relative_residual"] < 1.0e-8
    assert payload["steady"]["electron_temperature_eV"] == pytest.approx(2.4850217, rel=1.0e-5)
    assert payload["state_manifest"] == str(manifest)
    state = load_plasma_state(manifest)
    state.validate()
    assert state.mode == "B"
    assert set(state.species_ids) == {"Ar", "Ar+", "Al", "Al+"}
    assert state.applicability["status"] == "synthetic_benchmark"
    assert state.zones[0].target_area_m2 == pytest.approx(0.005)
    assert main(["validate-state", str(manifest)]) == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["mode"] == "B" and set(summary["species_ids"]) == {"Ar", "Ar+", "Al", "Al+"}

    mode_a_manifest = tmp_path / "metal" / "cu_mode_a.json"
    flux = 3.0 / (1.602176634e-19 * 0.005 * 1.16)
    assert (
        main(
            [
                "metal-steady",
                "--target",
                "Cu",
                "--mode",
                "A",
                "--power-W",
                "840",
                "--target-ion-flux-m2-s",
                f"{flux:.12e}",
                "--ion-impact-energy-eV",
                "400",
                "--edge-to-center",
                "0.5",
                "--gas-exchange-per-s",
                "50",
                "--state-out",
                str(mode_a_manifest),
            ]
        )
        == 0
    )
    payload_a = json.loads(capsys.readouterr().out)
    assert payload_a["mode"] == "A"
    assert payload_a["operating_point"] is None
    assert payload_a["steady"]["success"] is True
    state_a = load_plasma_state(mode_a_manifest)
    assert state_a.mode == "A"
    assert state_a.voltage_V is None and state_a.current_A is None
    assert set(state_a.species_ids) == {"Ar", "Ar+", "Cu", "Cu+"}

    assert main(["metal-steady", "--mode", "A"]) == 2
    assert "--power-W" in capsys.readouterr().err
    assert main(["metal-steady", "--mode", "B", "--current-A", "0"]) == 2
    captured = capsys.readouterr()
    assert "error:" in captured.err and captured.out == ""


def test_cli_metal_transient_and_scan(tmp_path, capsys):
    manifest = tmp_path / "metal_transient.json"
    assert (
        main(
            [
                "metal-transient",
                "--target",
                "Al",
                "--mode",
                "B",
                "--voltage-V",
                "-350",
                "--current-A",
                "2",
                "--efficiency",
                "0.7",
                "--edge-to-center",
                "0.5",
                "--target-edge-to-center",
                "0.92",
                "--gas-exchange-per-s",
                "50",
                "--duration-s",
                "0.01",
                "--n-times",
                "5",
                "--state-out",
                str(manifest),
            ]
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["model"] == "ar_metal_0d_global_model"
    assert payload["target_element"] == "Al"
    assert payload["method"] == "BDF"
    assert payload["n_times"] == 5
    assert payload["max_electron_particle_closure_relative"] < 1.0e-8
    assert payload["max_argon_nuclei_closure_relative"] < 1.0e-8
    assert payload["max_metal_nuclei_closure_relative"] < 1.0e-8
    assert payload["max_energy_closure_relative"] < 1.0e-8
    state = load_plasma_state(manifest)
    state.validate()
    assert state.n_times == 5 and state.eedf is None
    assert set(state.species_ids) == {"Ar", "Ar+", "Al", "Al+"}

    csv_path = tmp_path / "scan.csv"
    assert (
        main(
            [
                "metal-scan",
                "--target",
                "Cu",
                "--mode",
                "B",
                "--current-A",
                "2",
                "--efficiency",
                "0.7",
                "--edge-to-center",
                "0.5",
                "--target-edge-to-center",
                "0.5",
                "--gas-exchange-per-s",
                "50",
                "--voltages",
                "-300",
                "-400",
                "--csv-out",
                str(csv_path),
            ]
        )
        == 0
    )
    scan_payload = json.loads(capsys.readouterr().out)
    assert scan_payload["model"] == "ar_metal_0d_global_model"
    assert scan_payload["target_element"] == "Cu"
    assert len(scan_payload["rows"]) == 2
    assert all(row["success"] and row["stable"] for row in scan_payload["rows"])
    assert all(row["relative_residual"] < 1.0e-8 for row in scan_payload["rows"])
    assert all(row["target_current_from_flux_A"] == pytest.approx(2.0) for row in scan_payload["rows"])
    assert csv_path.exists() and "metal_ion_fraction" in csv_path.read_text(encoding="utf-8-sig")
    assert main(["metal-scan", "--mode", "A", "--voltages", "300"]) == 2
    assert "Mode B" in capsys.readouterr().err


def test_cli_hipims_periodic_and_two_zone_state_export(tmp_path, capsys):
    manifest = tmp_path / "hipims" / "al_periodic.json"
    periods_csv = tmp_path / "hipims" / "periods.csv"
    assert (
        main(
            [
                "hipims-periodic",
                "--target",
                "Al",
                "--outputs-per-period",
                "41",
                "--max-periods",
                "50",
                "--periods-csv-out",
                str(periods_csv),
                "--state-out",
                str(manifest),
            ]
        )
        == 0
    )
    payload = json.loads(capsys.readouterr().out)
    assert payload["model"] == "ar_metal_hipims_irm_0d_two_zone"
    assert payload["target"]["element"] == "Al"
    assert payload["metal_rates_origin"] == "synthetic"
    assert payload["periodic"]["converged"] is True
    assert payload["periodic"]["n_periods_iterated"] <= 50
    summary = payload["periodic"]["summary"]
    assert summary["peak_ne_ir_m3"] > 0.0
    assert 0.0 < summary["see_heating_fraction_of_absorbed_energy"] < 1.0
    assert 0.05 < summary["max_ir_argon_depletion_fraction"] < 0.9
    assert summary["peak_metal_ion_fraction_ir"] > 0.2
    assert summary["peak_effective_sputter_yield"] > 1.0
    metrics = payload["periodic"]["period_metrics"]
    assert metrics["max_closure_relative"] < 1.0e-5
    assert metrics["pulse_energy_imbalance_relative"] < 1.0e-5
    assert payload["state_manifest"] == str(manifest)
    assert periods_csv.exists() and "max_log_state_change" in periods_csv.read_text(encoding="utf-8-sig")

    state = load_plasma_state(manifest)
    state.validate()
    assert state.mode == "B"
    assert state.zone_ids == ("IR", "bulk")
    assert state.n_times == 41
    assert state.eedf is None
    assert set(state.species_ids) == {"Ar", "Ar+", "Al", "Al+"}
    assert state.species_densities_m3["Al+"].shape == (41, 2)
    assert state.applicability["model"] == "ar_metal_hipims_irm_0d_two_zone"
    assert state.applicability["time_resolved_periodic"] is True
    assert state.provenance["power_input"] == "mode_B_periodic_waveform_eta_see_eta_other"
    assert state.provenance["solution"]["converged"] is True

    assert main(["hipims-periodic", "--pulse-us", "200", "--period-us", "100"]) == 2
    assert "pulse_duration_s" in capsys.readouterr().err
    assert main(["hipims-periodic", "--current-delay-us", "95"]) == 2
    captured = capsys.readouterr()
    assert "error:" in captured.err and captured.out == ""


def test_cli_berg_branch_and_coupled(tmp_path, capsys):
    assert main(["berg-branch", "--case", "al_n2_synthetic", "--flow-sccm", "0.8"]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["model"] == "berg_reactive_sputtering_surface"
    assert payload["case"] == "al_n2_synthetic"
    assert payload["case_info"]["status"] == "synthetic"
    assert payload["metrics"]["has_hysteresis"] is True
    assert payload["metrics"]["q_flow_lower_fold_sccm"] < 0.8 < payload["metrics"]["q_flow_upper_fold_sccm"]
    roots = payload["roots"]
    assert len(roots) == 3
    assert [root["stable"] for root in roots] == [True, False, True]
    assert [root["theta_target"] for root in roots] == sorted(root["theta_target"] for root in roots)

    branch_csv = tmp_path / "n2_branch.csv"
    assert main(["berg-branch", "--case", "legacy_synthetic_o2", "--csv-out", str(branch_csv)]) == 0
    legacy_payload = json.loads(capsys.readouterr().out)
    assert legacy_payload["case"] == "legacy_synthetic_o2"
    assert legacy_payload["metrics"]["hysteresis_width_sccm"] == pytest.approx(0.5504314487089688, rel=1e-9)
    assert branch_csv.exists() and "theta_target" in branch_csv.read_text(encoding="utf-8-sig")

    manifest = tmp_path / "coupled" / "ar_al_coupled.json"
    iterations_csv = tmp_path / "coupled" / "iterations.csv"
    assert (
        main(
            [
                "berg-coupled",
                "--state-id",
                "cli-test-coupled",
                "--iterations-csv-out",
                str(iterations_csv),
                "--state-out",
                str(manifest),
            ]
        )
        == 0
    )
    coupled = json.loads(capsys.readouterr().out)
    assert coupled["model"] == "berg_reactive_sputtering_surface_two_way_coupling"
    assert coupled["summary"]["converged"] is True
    assert coupled["summary"]["n_iterations"] >= 2
    assert coupled["summary"]["residual"] <= coupled["summary"]["tolerance"]
    assert coupled["summary"]["surface"]["mode"] == "transition"
    assert 0.1 < coupled["summary"]["surface"]["theta_target"] < 0.8
    assert 0.5 < coupled["summary"]["surface"]["metal_yield_factor"] < 0.95
    assert 0.8 < coupled["summary"]["surface"]["see_yield_factor"] < 1.0
    assert coupled["state_manifest"] == str(manifest)
    assert iterations_csv.exists() and "feedback_change" in iterations_csv.read_text(encoding="utf-8-sig")
    state = load_plasma_state(manifest)
    state.validate()
    assert state.state_id == "cli-test-coupled"
    assert state.provenance["plasma_surface_coupling"]["converged"] is True
    assert state.applicability["surface_coupling"] == "berg_steady_two_way_coupling"
    assert state.zones[0].target_area_m2 == pytest.approx(0.008)
    assert main(["berg-coupled", "--max-iterations", "1"]) == 2
    captured = capsys.readouterr()
    assert "error:" in captured.err and captured.out == ""
