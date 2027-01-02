"""Phase 16C WP6/WP7 tests: CLI standard cases/handoff and Workbench enhancements."""

from __future__ import annotations

import copy
import json
from pathlib import Path

from pvdplasmatwin.batch import BATCH_SPEC_SCHEMA, BATCH_SPEC_VERSION
from pvdplasmatwin.cli import main as cli_main
from pvdplasmatwin.state import save_plasma_state
from test_phase16c_platform import _rich_state, _synthetic_handoff

REPO_ROOT = Path(__file__).resolve().parents[1]
PURE_AR_CONDITION = REPO_ROOT / "examples" / "configs" / "condition_pure_ar_steady_v0.1.json"


def test_cli_standard_cases_rich_spectral_run_and_aline_handoff(tmp_path: Path, capsys):
    rc = cli_main(
        [
            "standard-cases",
            "--case-id",
            "pure_ar_steady",
            "--output-dir",
            str(tmp_path / "standard"),
            "--summary-out",
            str(tmp_path / "standard_summary.json"),
            "--backend",
            "contract_test",
            "--no-transitions",
        ]
    )
    payload = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert payload["all_ok"] is True
    assert payload["cases"][0]["complete_period"] is False
    assert payload["cases"][0]["pulse_applicable"] is False
    assert payload["cases"][0]["periodicity_checks"]["steady_dc_never_labeled_complete_period"] is True
    assert (tmp_path / "standard" / "pure_ar_steady" / "spectra" / "pipeline_result.json").is_file()
    saved_summary = json.loads((tmp_path / "standard_summary.json").read_text(encoding="utf-8"))
    assert saved_summary["all_ok"] is True

    state_path = tmp_path / "rich_state.json"
    save_plasma_state(_rich_state(), state_path)
    rc = cli_main(
        [
            "spectral-run",
            "--state",
            str(state_path),
            "--output-dir",
            str(tmp_path / "rich_spectral"),
            "--backend",
            "contract_test",
            "--request-id",
            "phase16c-cli-rich",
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
    rich_payload = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert rich_payload["validation"]["all_records_ok"] is True
    assert rich_payload["validation"]["eedf_protocol_records"] == 1
    assert rich_payload["validation"]["fingerprints_verified_records"] == 1
    assert rich_payload["periodicity"]["complete_period"] is False
    assert rich_payload["aggregation"]["pulse_integrated"]["applicable"] is False
    assert rich_payload["aggregation"]["pulse_integrated"]["steady_time_averaged_available"] is True
    assert "fingerprints" in rich_payload

    handoff_path = tmp_path / "handoff.json"
    handoff_path.write_text(json.dumps(_synthetic_handoff(), indent=2), encoding="utf-8")
    rc = cli_main(
        [
            "spectral-aline-handoff",
            "--handoff",
            str(handoff_path),
            "--output-dir",
            str(tmp_path / "aline_subset"),
            "--backend",
            "contract_test",
            "--time-indices",
            "0",
            "--zone-ids",
            "IR",
            "--save-state",
            "--summary-out",
            str(tmp_path / "aline_subset_summary.json"),
            "--no-transitions",
        ]
    )
    aline_payload = json.loads(capsys.readouterr().out)
    assert rc == 0
    assert aline_payload["ok"] is True
    assert aline_payload["state"]["saved_state_manifest"] == "plasma_state.json"
    assert aline_payload["periodicity_checks"]["selected_subset_not_labeled_complete_period"] is True
    assert aline_payload["pipeline"]["periodicity"]["complete_period"] is False
    assert any(
        "selected_time_indices_not_full_grid:1_of_3" in reason
        for reason in aline_payload["pipeline"]["periodicity"]["reasons"]
    )
    assert (tmp_path / "aline_subset" / "plasma_state.json").is_file()
    assert (tmp_path / "aline_subset" / "spectra" / "arspec_request.json").is_file()


def test_workbench_phase16c_export_diagnostics_and_failed_task_retry(tmp_path: Path):
    from streamlit.testing.v1 import AppTest

    recovery_spec = {
        "schema": BATCH_SPEC_SCHEMA,
        "schema_version": BATCH_SPEC_VERSION,
        "batch_id": "phase16c-workbench-retry-test",
        "description": "failed-task retry UI test",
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
    spec_file = tmp_path / "recovery_spec.json"
    spec_file.write_text(json.dumps(recovery_spec, indent=2), encoding="utf-8")
    batch_out = tmp_path / "batch_out"

    at = AppTest.from_file(str(REPO_ROOT / "app.py"), default_timeout=240)
    at.run()
    assert not at.exception and not at.error
    at.radio(key="workspace_page").set_value("统一科研工作台（Phase 6）").run()
    assert not at.exception and not at.error
    tabs = [tab.label for tab in at.tabs]
    expected = ["设备与工况", "物理求解", "等离子体状态", "工况空间", "虚拟光谱", "验证与数据"]
    positions = [tabs.index(label) for label in expected]
    assert positions == sorted(positions)

    at.button(key="btn_unified_condition_run").click().run()
    assert not at.exception and not at.error
    artifact = at.session_state["unified_export_artifact"]
    preview = artifact["metadata_preview"]
    assert preview["schema_version"] == "0.2.0"
    assert preview["plasma_state_semantics_version"] == "0.2.0-unified-effective-lumped-neutral-inclusive"
    assert "periodicity" in preview
    state_downloads = {
        button.key
        for button in at.get("download_button")
        if button.key and button.key.startswith("dl_unified_state_")
    }
    assert {"dl_unified_state_json", "dl_unified_state_npz", "dl_unified_state_bundle_zip"}.issubset(
        state_downloads
    )
    # Evolution diagnostics render Te/ne charts from the real state.
    charts = at.get("vega_lite_chart")
    assert len(charts) >= 2
    assert at.selectbox(key="unified_evolution_choice") is not None

    # Failed batch task is retryable and recovers after the spec is repaired.
    at.text_input(key="unified_batch_spec_path").set_value(str(spec_file)).run()
    at.text_input(key="unified_batch_output_dir").set_value(str(batch_out)).run()
    at.button(key="btn_unified_batch_run").click().run()
    assert not at.exception and not at.error
    assert at.session_state["unified_batch_result"]["tasks"]["bad_condition"]["status"] == "failed"
    retry_button = at.button(key="btn_unified_batch_retry_failed")
    assert retry_button.disabled is False
    repaired = copy.deepcopy(recovery_spec)
    repaired["tasks"][0]["config_path"] = str(PURE_AR_CONDITION)
    spec_file.write_text(json.dumps(repaired, indent=2), encoding="utf-8")
    at.button(key="btn_unified_batch_retry_failed").click().run()
    assert not at.exception and not at.error
    at.run()
    assert not at.exception and not at.error
    retried = at.session_state["unified_batch_result"]
    assert retried["tasks"]["bad_condition"]["status"] == "success"
    assert retried["counts"]["failed"] == 0
    assert at.button(key="btn_unified_batch_retry_failed").disabled is True

    # External-consumer EEDF policy choices are exposed, and contract-test
    # spectral results show periodicity/pulse applicability and diagnostics.
    at.selectbox(key="unified_spectral_backend").set_value("external_consumer").run()
    assert not at.exception and not at.error
    policy_options = list(at.selectbox(key="unified_spectral_eedf_policy").options)
    assert "auto_strict" in policy_options
    assert "acknowledged_mean_temperature_approximation" in policy_options
    at.selectbox(key="unified_spectral_backend").set_value("contract_test").run()
    at.text_input(key="unified_spectral_request_id").set_value("phase16c-workbench-spectral").run()
    at.button(key="btn_unified_spectral_run").click().run()
    assert not at.exception and not at.error
    result = at.session_state["unified_spectral_result"]["result"]
    assert result["validation"]["all_records_ok"] is True
    assert result["validation"]["eedf_protocol_records"] == 1
    assert result["validation"]["fingerprints_verified_records"] == 1
    assert result["periodicity"]["complete_period"] is False
    assert result["aggregation"]["pulse_integrated"]["applicable"] is False
    assert result["aggregation"]["pulse_integrated"]["steady_time_averaged_available"] is True
    spectral_downloads = {
        button.key
        for button in at.get("download_button")
        if button.key and button.key.startswith("dl_unified_spectral_")
    }
    assert "dl_unified_spectral_bundle_zip" in spectral_downloads
    assert len([key for key in spectral_downloads if key.endswith("_csv")]) >= 4
