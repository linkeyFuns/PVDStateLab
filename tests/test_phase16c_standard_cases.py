"""Phase 16C WP5 tests: four standard cases, periodicity and A-line handoff."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from pvdplasmatwin.standard_cases import (
    STANDARD_CASES,
    run_aline_handoff_spectral,
    run_standard_case,
    run_standard_cases,
)
from test_phase16c_platform import _synthetic_handoff


def test_four_standard_cases_time_zone_and_pulse_integration(tmp_path: Path):
    summary = run_standard_cases(tmp_path / "standard", include_transitions=False)
    assert summary["all_ok"] is True
    assert summary["n_cases"] == 4
    assert summary["n_passed"] == 4
    assert summary["n_failed"] == 0
    assert [item["case_id"] for item in summary["cases"]] == [
        "pure_ar_steady",
        "ar_al_dcms_mode_b",
        "ar_cu_dcms_mode_b",
        "ar_al_hipims_trapezoid",
    ]
    by_id = {item["case_id"]: item for item in summary["cases"]}
    for case_id in ("pure_ar_steady", "ar_al_dcms_mode_b", "ar_cu_dcms_mode_b"):
        item = by_id[case_id]
        assert item["ok"] is True
        assert item["discharge_type"] == "steady_dc"
        assert item["state"]["n_times"] == 1
        assert item["state"]["periodicity_declared"]["metadata_present"] is False
        assert item["pipeline"]["periodicity"]["complete_period"] is False
        assert item["pipeline"]["pulse_integrated"]["applicable"] is False
        assert item["pipeline"]["pulse_integrated"]["steady_time_averaged_available"] is True
        assert item["periodicity_checks"]["steady_dc_never_labeled_complete_period"] is True
        assert item["state"]["plasma_state_semantics_version"] == (
            "0.2.0-unified-effective-lumped-neutral-inclusive"
        )
        assert item["state"]["device_validation_eligible"] is False
        assert item["pipeline"]["validation"]["all_records_ok"] is True
        assert item["pipeline"]["validation"]["eedf_protocol_records"] == 1
        assert item["pipeline"]["validation"]["fingerprints_verified_records"] == 1
        case_dir = tmp_path / "standard" / case_id
        for name in (
            "state/plasma_state.json",
            "spectra/arspec_request.json",
            "spectra/pipeline_result.json",
            "spectra/time_resolved_spectra.csv",
            "spectra/spatial_weighted_time_resolved_spectra.csv",
            "spectra/pulse_integrated_spectra.csv",
            "spectra/spatial_weighted_pulse_integrated_spectra.csv",
        ):
            assert (case_dir / name).is_file(), name
        assert item["pipeline"]["time_resolved"]["n_times"] == 1
        assert item["pipeline"]["time_resolved"]["zone_transition_counts"] == {"chamber": 4}

    hipims = by_id["ar_al_hipims_trapezoid"]
    assert hipims["ok"] is True
    assert hipims["discharge_type"] == "periodic_pulsed"
    assert hipims["state"]["n_times"] == 61
    assert hipims["state"]["zone_ids"] == ["IR", "bulk"]
    assert hipims["pipeline"]["periodicity"]["complete_period"] is True
    assert hipims["pipeline"]["periodicity"]["metadata_schema"] == "pvdplasmatwin_periodicity_metadata"
    assert hipims["pipeline"]["periodicity"]["is_periodic_declared"] is True
    assert hipims["pipeline"]["periodicity"]["periodic_converged"] is True
    assert hipims["pipeline"]["periodicity"]["time_grid_matches_state"] is True
    assert hipims["pipeline"]["periodicity"]["period_s"] == 0.001
    assert hipims["periodicity_checks"]["pulse_integration_applicable"] is True
    assert hipims["pipeline"]["pulse_integrated"]["applicable"] is True
    assert hipims["pipeline"]["pulse_integrated"]["integration_method"] == "trapezoidal"
    assert hipims["pipeline"]["pulse_integrated"]["integration_span_s"] == 0.001
    assert hipims["pipeline"]["selection"]["selected_zone_ids"] == ["IR", "bulk"]
    assert hipims["pipeline"]["selection"]["zone_weights_normalized"] == {"IR": 0.25, "bulk": 0.75}
    assert hipims["pipeline"]["validation"]["n_records"] == 122
    assert hipims["pipeline"]["validation"]["n_failed"] == 0
    assert hipims["pipeline"]["time_resolved"]["zone_transition_counts"] == {"IR": 4, "bulk": 4}
    assert hipims["pipeline"]["time_resolved"]["spatial_weighted_transition_count"] == 4
    assert hipims["pipeline"]["zone_integrated"]["zones_present"] == ["IR", "bulk"]
    top_spatial = hipims["pipeline"]["top_integrated_lines"]["spatial_weighted"]
    assert len(top_spatial) >= 1
    assert top_spatial[0]["integrated_radiance_J_m2_sr"] is not None
    assert top_spatial[0]["species"] in {"ArI", "ArII", "Ar I", "Ar II"}
    spectra = tmp_path / "standard" / "ar_al_hipims_trapezoid" / "spectra"
    assert len(list((spectra / "records").glob("*.json"))) == 122
    saved = json.loads((spectra / "pipeline_result.json").read_text(encoding="utf-8"))
    assert saved["periodicity"]["complete_period"] is True
    assert saved["aggregation"]["pulse_integrated"]["applicable"] is True


def test_standard_case_subset_of_periodic_state_not_complete(tmp_path: Path):
    full = run_standard_cases(
        tmp_path / "full",
        case_ids=["ar_al_hipims_trapezoid"],
        include_transitions=False,
        write_csv=False,
    )
    assert full["all_ok"] is True
    state_path = tmp_path / "full" / "ar_al_hipims_trapezoid" / "state" / "plasma_state.json"
    subset = run_standard_cases(
        tmp_path / "subset",
        case_ids=["ar_al_hipims_trapezoid"],
        state_paths={"ar_al_hipims_trapezoid": state_path},
        time_indices=[1, 2],
        include_transitions=False,
        write_csv=False,
    )
    item = subset["cases"][0]
    assert item["reused_existing_state"] is True
    assert item["pipeline"]["periodicity"]["complete_period"] is False
    assert item["periodicity_checks"]["pulse_integration_applicable"] is False
    assert "selected_time_indices_not_full_grid:2_of_61" in item["pipeline"]["periodicity"]["reasons"]
    # Subset is allowed (ok True) because the expected complete-period label
    # is automatically downgraded; it must never claim a complete period.
    assert item["ok"] is True


def test_aline_handoff_spectral_subset_and_full_period(tmp_path: Path):
    handoff_path = tmp_path / "handoff.json"
    handoff_path.write_text(
        json.dumps(_synthetic_handoff(), ensure_ascii=False, indent=2), encoding="utf-8"
    )
    subset = run_aline_handoff_spectral(
        handoff_path,
        tmp_path / "aline_subset",
        backend="contract_test",
        time_indices=[0],
        zone_ids=["IR"],
        include_transitions=False,
        write_csv=False,
        save_state=True,
    )
    assert subset["ok"] is True
    assert subset["state"]["schema_version"] == "0.2.0"
    assert subset["state"]["plasma_state_semantics_version"] == (
        "0.2.0-unified-effective-lumped-neutral-inclusive"
    )
    assert subset["state"]["has_electron_groups"] is False
    assert subset["state"]["saved_state_manifest"] == "plasma_state.json"
    assert subset["periodicity_checks"]["observed_complete_period"] is False
    assert subset["periodicity_checks"]["selected_subset_not_labeled_complete_period"] is True
    assert (
        "selected_time_indices_not_full_grid:1_of_3"
        in subset["pipeline"]["periodicity"]["reasons"]
    )
    assert (tmp_path / "aline_subset" / "plasma_state.json").is_file()
    assert (tmp_path / "aline_subset" / "spectra" / "arspec_request.json").is_file()

    full = run_aline_handoff_spectral(
        handoff_path,
        tmp_path / "aline_full",
        backend="contract_test",
        include_transitions=False,
        write_csv=False,
    )
    assert full["ok"] is True
    assert full["periodicity_checks"]["observed_complete_period"] is True
    assert full["periodicity_checks"]["selection_covers_all_times"] is True
    assert full["pipeline"]["periodicity"]["period_s"] == 2.0e-4
    assert full["pipeline"]["pulse_integrated"]["applicable"] is True
    assert full["pipeline"]["validation"]["n_records"] == 6
    assert full["state"]["n_times"] == 3
    assert full["state"]["n_zones"] == 2
    assert full["source_handoff_sha256"] is not None
    assert len(STANDARD_CASES) == 4


def test_standard_case_revalidates_state_config_provenance(tmp_path: Path):
    repo_config = (
        Path(__file__).resolve().parents[1]
        / "examples"
        / "configs"
        / "condition_pure_ar_steady_v0.1.json"
    )
    base = json.loads(repo_config.read_text(encoding="utf-8"))
    device_path = (repo_config.parent / base["device_config"]).resolve()
    base["device_config"] = str(device_path)
    config_path = tmp_path / "condition_mutable.json"
    config_path.write_text(json.dumps(base, indent=2) + "\n", encoding="utf-8")

    output_dir = tmp_path / "auto_case"
    first = run_standard_case(
        "pure_ar_steady",
        output_dir,
        condition_config=config_path,
        include_transitions=False,
        write_csv=False,
    )
    assert first["ok"] is True
    assert first["reused_existing_state"] is False
    assert first["stale_state_rerun"] is False
    assert first["config_provenance_matches_current_configs"] is True
    assert first["condition_config_fingerprint"] == first["expected_condition_config_fingerprint"]
    assert first["device_config_fingerprint"] == first["expected_device_config_fingerprint"]
    original_condition_fp = first["condition_config_fingerprint"]

    # Same output directory, changed config content -> stale auto state is rerun.
    base["parameters"]["power_W"] = float(base["parameters"]["power_W"]) + 7.0
    config_path.write_text(json.dumps(base, indent=2) + "\n", encoding="utf-8")
    second = run_standard_case(
        "pure_ar_steady",
        output_dir,
        condition_config=config_path,
        include_transitions=False,
        write_csv=False,
    )
    assert second["ok"] is True
    assert second["reused_existing_state"] is False
    assert second["stale_state_rerun"] is True
    assert second["stale_state_reason"]
    assert second["config_provenance_matches_current_configs"] is True
    assert second["condition_config_fingerprint"] != original_condition_fp
    assert second["condition_config_fingerprint"] == second["expected_condition_config_fingerprint"]

    # Explicit state_path with stale config provenance must be rejected, not reused.
    stale_state = output_dir / "state" / "plasma_state.json"
    base["parameters"]["power_W"] = float(base["parameters"]["power_W"]) + 7.0
    config_path.write_text(json.dumps(base, indent=2) + "\n", encoding="utf-8")
    failed = run_standard_cases(
        tmp_path / "explicit_stale",
        case_ids=["pure_ar_steady"],
        condition_configs={"pure_ar_steady": config_path},
        state_paths={"pure_ar_steady": stale_state},
        include_transitions=False,
        write_csv=False,
    )
    assert failed["all_ok"] is False
    assert "config provenance mismatch" in failed["cases"][0]["error"]
    with pytest.raises(ValueError, match="config provenance mismatch"):
        run_standard_case(
            "pure_ar_steady",
            tmp_path / "explicit_stale_direct",
            condition_config=config_path,
            state_path=stale_state,
            include_transitions=False,
            write_csv=False,
        )


def test_bundled_standard_case_configs_match_examples():
    repo = Path(__file__).resolve().parents[1]
    bundled_dir = repo / "src" / "pvdplasmatwin" / "data" / "standard_cases"
    examples_dir = repo / "examples" / "configs"
    names = [
        "condition_pure_ar_steady_v0.1.json",
        "condition_ar_al_dcms_mode_b_v0.1.json",
        "condition_ar_cu_dcms_mode_b_v0.1.json",
        "condition_ar_al_hipims_trapezoid_v0.1.json",
        "device_standard_dcms_v0.1.json",
        "device_standard_hipims_v0.1.json",
    ]
    for name in names:
        bundled = bundled_dir / name
        example = examples_dir / name
        assert bundled.is_file()
        assert bundled.read_bytes() == example.read_bytes(), name
