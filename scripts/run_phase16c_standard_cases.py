#!/usr/bin/env python3
"""Run the Phase 16C four standard spectral cases and optional A-line handoff."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import shutil
import sys

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC = REPO_ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from pvdplasmatwin.standard_cases import (  # noqa: E402
    STANDARD_CASES,
    run_aline_handoff_spectral,
    run_standard_cases,
)


def _backend_config(args: argparse.Namespace) -> dict[str, object]:
    config: dict[str, object] = {}
    for key in (
        "model_id",
        "python_executable",
        "asset_root",
        "arspectwin_src",
        "consumer_script",
        "cache_dir",
        "response_dir",
        "eedf_policy",
        "temperature_policy",
        "min_nm",
        "max_nm",
        "los_m",
        "target_tolerance",
    ):
        value = getattr(args, key, None)
        if value is not None:
            config[key] = value
    return config


def _write_json(path: Path, payload: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", default=str(REPO_ROOT / "results" / "phase16c" / "standard_cases"))
    parser.add_argument("--summary-out", default=str(REPO_ROOT / "results" / "phase16c" / "phase16c_standard_cases_summary.json"))
    parser.add_argument("--case-id", dest="case_ids", nargs="+", choices=[c["case_id"] for c in STANDARD_CASES], default=None)
    parser.add_argument("--backend", choices=["contract_test", "precomputed", "external_consumer"], default="contract_test")
    parser.add_argument("--no-clean", action="store_true")
    parser.add_argument("--no-transitions", action="store_true")
    parser.add_argument("--no-csv", action="store_true")
    parser.add_argument("--time-indices", nargs="+", type=int, default=None)
    parser.add_argument("--zone-ids", nargs="+", default=None)
    parser.add_argument("--zone-weights-json", default=None)
    parser.add_argument("--rel-tol", type=float, default=1.0e-6)
    for key in (
        "model_id",
        "python_executable",
        "asset_root",
        "arspectwin_src",
        "consumer_script",
        "cache_dir",
        "response_dir",
        "eedf_policy",
        "temperature_policy",
    ):
        parser.add_argument("--" + key.replace("_", "-"), dest=key, default=None)
    for key in ("min_nm", "max_nm", "los_m", "target_tolerance"):
        parser.add_argument("--" + key.replace("_", "-"), dest=key, type=float, default=None)
    parser.add_argument("--aline-handoff", default=None, help="Optional local Phase 16A handoff JSON")
    parser.add_argument("--aline-output-dir", default=str(REPO_ROOT / "data_local" / "phase16c" / "aline_handoff_spectral"))
    parser.add_argument("--aline-summary-out", default=str(REPO_ROOT / "data_local" / "phase16c" / "aline_handoff_spectral_summary.json"))
    parser.add_argument("--aline-time-indices", nargs="+", type=int, default=None)
    parser.add_argument("--aline-zone-ids", nargs="+", default=None)
    parser.add_argument("--aline-zone-weights-json", default=None)
    parser.add_argument("--aline-save-state", action="store_true")
    args = parser.parse_args(argv)

    output_dir = Path(args.output_dir)
    if output_dir.exists() and not args.no_clean:
        shutil.rmtree(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    zone_weights = json.loads(args.zone_weights_json) if args.zone_weights_json else None
    summary = run_standard_cases(
        output_dir,
        case_ids=args.case_ids,
        backend=args.backend,
        backend_config=_backend_config(args),
        time_indices=args.time_indices,
        zone_ids=args.zone_ids,
        zone_weights=zone_weights,
        include_transitions=not args.no_transitions,
        write_csv=not args.no_csv,
        rel_tol=args.rel_tol,
    )
    summary_path = Path(args.summary_out)
    _write_json(summary_path, summary)
    print(
        json.dumps(
            {
                "summary_out": str(summary_path),
                "output_dir": str(output_dir),
                "backend": summary["backend"],
                "n_cases": summary["n_cases"],
                "n_passed": summary["n_passed"],
                "n_failed": summary["n_failed"],
                "all_ok": summary["all_ok"],
                "elapsed_s": summary["elapsed_s"],
                "cases": [
                    {
                        "case_id": item.get("case_id"),
                        "ok": item.get("ok"),
                        "error": item.get("error"),
                        "complete_period": ((item.get("pipeline") or {}).get("periodicity") or {}).get("complete_period"),
                        "n_records": ((item.get("pipeline") or {}).get("validation") or {}).get("n_records"),
                        "pulse_applicable": ((item.get("pipeline") or {}).get("pulse_integrated") or {}).get("applicable"),
                    }
                    for item in summary["cases"]
                ],
            },
            ensure_ascii=False,
            indent=2,
            allow_nan=False,
        )
    )

    exit_code = 0 if summary["all_ok"] else 5
    if args.aline_handoff:
        aline_weights = (
            json.loads(args.aline_zone_weights_json) if args.aline_zone_weights_json else None
        )
        aline_summary = run_aline_handoff_spectral(
            Path(args.aline_handoff),
            Path(args.aline_output_dir),
            backend=args.backend,
            backend_config=_backend_config(args),
            time_indices=args.aline_time_indices,
            zone_ids=args.aline_zone_ids,
            zone_weights=aline_weights,
            include_transitions=not args.no_transitions,
            write_csv=not args.no_csv,
            rel_tol=args.rel_tol,
            save_state=args.aline_save_state,
        )
        _write_json(Path(args.aline_summary_out), aline_summary)
        print(
            json.dumps(
                {
                    "aline_summary_out": args.aline_summary_out,
                    "aline_ok": aline_summary.get("ok"),
                    "aline_complete_period": (aline_summary.get("pipeline") or {})
                    .get("periodicity", {})
                    .get("complete_period"),
                    "aline_validation": (aline_summary.get("pipeline") or {}).get("validation"),
                    "aline_state": aline_summary.get("state"),
                    "aline_periodicity_checks": aline_summary.get("periodicity_checks"),
                },
                ensure_ascii=False,
                indent=2,
                allow_nan=False,
            )
        )
        if not aline_summary.get("ok"):
            exit_code = 5
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
