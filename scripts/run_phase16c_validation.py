"""Phase 16C validation: scientific-kernel closure and integrated milestone.

Modes:
    python scripts/run_phase16c_validation.py --require-local-data
    python scripts/run_phase16c_validation.py --require-local-data --only wp1,wp2
    python scripts/run_phase16c_validation.py --assemble-only

Every WP writes public tables/JSON under ``results/phase16c`` and (when needed)
restricted full states/checkpoints under git-ignored ``data_local/phase16c``.
Strict production gates are never relaxed; sensitivity exploration settings are
explicitly labelled as such.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
import time
import warnings
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Mapping, Sequence

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
SCRIPTS = ROOT / "scripts"
for _path in (SRC, SCRIPTS):
    if str(_path) not in sys.path:
        sys.path.insert(0, str(_path))

import run_phase16a_validation as p16a  # noqa: E402
from pvdplasmatwin.constants import KB_J_PER_K  # noqa: E402
from pvdplasmatwin.discharge import (  # noqa: E402
    HipimsIrmModel,
    HipimsPeriodicSolution,
    HipimsPeriodicSolveError,
    solve_periodic_hipims,
)
from pvdplasmatwin.discharge.checkpoint import (  # noqa: E402
    build_model_fingerprint,
    fingerprint_digest,
)
from pvdplasmatwin.discharge.consistency import (  # noqa: E402
    metal_solution_consistency,
    operating_point_consistency,
)
from pvdplasmatwin.discharge.global_ar import (  # noqa: E402
    ArGlobalModel,
    ArGlobalParameters,
)
from pvdplasmatwin.discharge.irm_solver import (  # noqa: E402
    _integrate_one_period,
)
from pvdplasmatwin.discharge.metal_solver import (  # noqa: E402
    build_mode_b_model,
    solve_steady_metal,
)
from pvdplasmatwin.discharge.solver import solve_steady  # noqa: E402
from pvdplasmatwin.export import (  # noqa: E402
    hipims_periodic_to_plasma_state,
    metal_steady_to_plasma_state,
    steady_to_plasma_state,
)
from pvdplasmatwin.state import (  # noqa: E402
    load_plasma_state,
    save_plasma_state,
)

OUT = ROOT / "results" / "phase16c"
TABLES = OUT / "tables"
LOCAL_PHASE16C = ROOT / "data_local" / "phase16c"
LOCAL_WP1_STATES = LOCAL_PHASE16C / "wp1_states"
LOCAL_WP2_STATES = LOCAL_PHASE16C / "wp2_states"
LOCAL_WP4_STATES = LOCAL_PHASE16C / "states"

PERIODIC_TOLERANCE = 1.0e-4
CLOSURE_TOLERANCE = 1.0e-5
RTOL = 1.0e-5
FINAL_RTOL = 1.0e-5
OUTPUTS_PER_PERIOD = 31
DENSE_POINTS = 4001
CU_RTOL = 1.0e-6
CU_FINAL_RTOL = 1.0e-7
SENSITIVITY_EXPLORATION_NOTE = (
    "sensitivity exploration only; production strict gates remain "
    "periodic_tolerance=1e-4, closure_tolerance=1e-5, final_resolved <= tolerance"
)

WP1_CONFIG_ORDER = p16a.WP1_CONFIG_ORDER
WP1_CONFIG_FLAGS = p16a.WP1_CONFIG_FLAGS
WP2_CONFIG_ORDER = (
    "base",
    "gas",
    "ar_star_pool",
    "ar_star_penning",
    "two_group",
    "all",
)
WP2_CONFIG_FLAGS = {
    "base": {},
    "gas": {"couple_neutral_gas_dynamic": True},
    "ar_star_pool": {"couple_ar_star_penning": True},
    "ar_star_penning": {"couple_ar_star_penning": True},
    "two_group": {"couple_two_group_electrons": True},
    "all": {
        "couple_neutral_gas_dynamic": True,
        "couple_ar_star_penning": True,
        "couple_two_group_electrons": True,
    },
}


# ---------------------------------------------------------------------------
# Generic helpers
# ---------------------------------------------------------------------------


def _finite(value: Any) -> bool:
    return p16a._finite(value)


def _strict_solution_ok(solution: Any) -> tuple[bool, dict[str, Any]]:
    metrics = dict(getattr(solution, "period_metrics", {}) or {})
    tol = float(getattr(solution, "periodic_tolerance", PERIODIC_TOLERANCE))
    closure_tol = float(getattr(solution, "closure_tolerance", CLOSURE_TOLERANCE))
    final_log = metrics.get("final_resolved_max_log_state_change")
    last_log = metrics.get("last_iteration_max_log_state_change")
    max_closure = metrics.get("max_closure_relative")
    pulse_imbalance = metrics.get("pulse_energy_imbalance_relative")
    checks = {
        "converged": bool(getattr(solution, "converged", False)),
        "final_resolved_within_tolerance": bool(_finite(final_log) and float(final_log) <= tol),
        "last_iteration_within_tolerance": bool(_finite(last_log) and float(last_log) <= tol),
        "max_closure_relative_within_tolerance": bool(
            _finite(max_closure) and float(max_closure) <= closure_tol
        ),
        "pulse_energy_imbalance_within_tolerance": bool(
            _finite(pulse_imbalance) and float(pulse_imbalance) <= closure_tol
        ),
    }
    return all(checks.values()), checks


def _save_periodic_artifact(
    directory: Path,
    stem: str,
    model: HipimsIrmModel,
    solution: Any,
    *,
    fingerprint_sha256: str | None = None,
) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{stem}.npz"
    np.savez_compressed(
        path,
        time_s=np.asarray(solution.time_s, dtype=float),
        states=np.asarray(solution.states, dtype=float),
        state_names=np.asarray(solution.state_names),
        period_s=np.asarray(float(solution.period_s)),
        initial_state=np.asarray(solution.initial_state, dtype=float),
        final_state=np.asarray(solution.final_state, dtype=float),
        cumulative_time_series=np.asarray(solution.cumulative_time_series, dtype=float),
        cumulative_names=np.asarray(solution.cumulative_names),
    )
    diagnostics_path = directory / f"{stem}_diagnostics.csv"
    solution.diagnostics.to_csv(diagnostics_path, index=False, encoding="utf-8-sig", lineterminator="\n")
    period_path = directory / f"{stem}_period_summaries.csv"
    solution.period_summaries.to_csv(period_path, index=False, encoding="utf-8-sig", lineterminator="\n")
    metadata = {
        "state_names": list(solution.state_names),
        "zone_ids": list(solution.zone_ids),
        "cumulative_names": list(solution.cumulative_names),
        "period_s": float(solution.period_s),
        "converged": bool(solution.converged),
        "n_periods": int(solution.n_periods),
        "periodic_tolerance": float(solution.periodic_tolerance),
        "closure_tolerance": float(solution.closure_tolerance),
        "rtol": float(solution.rtol),
        "final_rtol": float(solution.final_rtol),
        "method": str(solution.method),
        "total_nfev": int(solution.total_nfev),
        "final_nfev": int(solution.final_nfev),
        "wall_time_s": float(solution.wall_time_s),
        "message": p16a._sanitize_text(str(solution.message)),
        "period_metrics": p16a._jsonable(solution.period_metrics),
        "summary": p16a._jsonable(solution.summary),
        "state_size": int(model.state_size),
        "fingerprint_sha256": fingerprint_sha256,
    }
    p16a._write_json(directory / f"{stem}_metadata.json", metadata)
    return path


def _load_periodic_solution(
    directory: Path,
    stem: str,
    model: HipimsIrmModel,
    *,
    reconstruct_dense: bool = False,
) -> HipimsPeriodicSolution:
    path = directory / f"{stem}.npz"
    metadata_path = directory / f"{stem}_metadata.json"
    diagnostics_path = directory / f"{stem}_diagnostics.csv"
    periods_path = directory / f"{stem}_period_summaries.csv"
    if not path.is_file() or not metadata_path.is_file():
        raise FileNotFoundError(f"missing periodic solution artifact for {stem} under {p16a._rel(directory)}")
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    with np.load(path, allow_pickle=False) as data:
        time_s = np.asarray(data["time_s"], dtype=float)
        states = np.asarray(data["states"], dtype=float)
        state_names = tuple(str(v) for v in data["state_names"].tolist())
        period_s = float(np.asarray(data["period_s"]).reshape(-1)[0])
        initial_state = np.asarray(data["initial_state"], dtype=float)
        final_state = np.asarray(data["final_state"], dtype=float)
        cumulative = np.asarray(data["cumulative_time_series"], dtype=float)
        cumulative_names = tuple(str(v) for v in data["cumulative_names"].tolist())
    diagnostics = pd.read_csv(diagnostics_path)
    period_summaries = pd.read_csv(periods_path)
    dense_solution = None
    state_decoder = None
    if reconstruct_dense:
        _, _, _, _, dense_solution = _integrate_one_period(
            model,
            initial_state,
            rtol=float(min(metadata.get("final_rtol", FINAL_RTOL), metadata.get("rtol", RTOL))),
            t_eval=time_s,
            method=str(metadata.get("method", "BDF")),
            dense_output=True,
        )
        state_decoder = model.decode_solver_state_matrix
    return HipimsPeriodicSolution(
        waveform=model.waveform,
        period_s=period_s,
        time_s=time_s,
        states=states,
        state_names=state_names,
        zone_ids=tuple(metadata.get("zone_ids", ("ir", "bulk"))),
        diagnostics=diagnostics,
        cumulative_time_series=cumulative,
        cumulative_names=cumulative_names,
        period_summaries=period_summaries,
        period_metrics=dict(metadata.get("period_metrics", {})),
        summary=dict(metadata.get("summary", {})),
        initial_state=initial_state,
        final_state=final_state,
        converged=bool(metadata.get("converged", False)),
        n_periods=int(metadata.get("n_periods", 0)),
        periodic_tolerance=float(metadata.get("periodic_tolerance", PERIODIC_TOLERANCE)),
        closure_tolerance=float(metadata.get("closure_tolerance", CLOSURE_TOLERANCE)),
        rtol=float(metadata.get("rtol", RTOL)),
        final_rtol=float(metadata.get("final_rtol", FINAL_RTOL)),
        method=str(metadata.get("method", "BDF")),
        total_nfev=int(metadata.get("total_nfev", 0)),
        final_nfev=int(metadata.get("final_nfev", 0)),
        message=str(metadata.get("message", "")),
        wall_time_s=float(metadata.get("wall_time_s", 0.0)),
        dense_solution=dense_solution,
        state_decoder=state_decoder,
    )


def _solve_policy(
    model: HipimsIrmModel,
    initial_state: np.ndarray,
    *,
    budgets: Sequence[int],
    periodic_tolerance: float = PERIODIC_TOLERANCE,
    closure_tolerance: float = CLOSURE_TOLERANCE,
    rtol: float = RTOL,
    final_rtol: float = FINAL_RTOL,
    outputs_per_period: int = OUTPUTS_PER_PERIOD,
    method: str = "BDF",
    acceleration: str = "none",
    acceleration_kwargs: Mapping[str, Any] | None = None,
) -> tuple[Any | None, list[dict[str, Any]], np.ndarray, float]:
    state = np.asarray(initial_state, dtype=float).copy()
    attempts: list[dict[str, Any]] = []
    started = time.perf_counter()
    accel_kwargs = dict(acceleration_kwargs or {})
    for budget in budgets:
        attempt_started = time.perf_counter()
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                solution = solve_periodic_hipims(
                    model,
                    initial_state=state,
                    periodic_tolerance=periodic_tolerance,
                    closure_tolerance=closure_tolerance,
                    max_periods=int(budget),
                    rtol=rtol,
                    final_rtol=final_rtol,
                    outputs_per_period=outputs_per_period,
                    method=method,
                    acceleration=acceleration,
                    **accel_kwargs,
                )
            attempts.append(
                {
                    "budget_periods": int(budget),
                    "converged": True,
                    "elapsed_s": float(time.perf_counter() - attempt_started),
                    "error": None,
                }
            )
            elapsed = time.perf_counter() - started
            return solution, attempts, np.asarray(solution.final_state, dtype=float).copy(), float(elapsed)
        except HipimsPeriodicSolveError as exc:
            last = exc.last_state if exc.last_state is not None else state
            last_arr = np.asarray(last, dtype=float)
            state_ok = bool(last_arr.size == model.state_size and np.all(np.isfinite(last_arr)))
            rows = list(getattr(exc, "period_rows", []) or [])
            attempt = {
                "budget_periods": int(budget),
                "converged": False,
                "elapsed_s": float(time.perf_counter() - attempt_started),
                "error": p16a._sanitize_text(str(exc))[:600],
                "error_type": type(exc).__name__,
                "event": getattr(exc, "event", None),
                "period_index": getattr(exc, "period_index", None),
                "last_time_s": getattr(exc, "last_time_s", None),
                "last_state_finite": state_ok,
                "period_rows_reported": len(rows),
                "period_closure": p16a._jsonable(dict(getattr(exc, "period_closure", {}) or {})),
            }
            if rows:
                tail = rows[-1]
                attempt["last_period_row"] = p16a._jsonable(tail)
                attempt["resolved_period_retries_observed"] = int(
                    sum(1 for row in rows if row.get("resolved_period_retry"))
                )
                attempt["acceleration_applied_observed"] = int(
                    sum(1 for row in rows if row.get("acceleration_applied"))
                )
            attempts.append(attempt)
            terminal_events = {"electron_density_floor", "electron_temperature_floor"}
            if getattr(exc, "event", None) in terminal_events or not state_ok:
                return None, attempts, last_arr if state_ok else state, float(time.perf_counter() - started)
            try:
                model.rhs(0.0, last_arr)
            except Exception:  # noqa: BLE001
                return None, attempts, state, float(time.perf_counter() - started)
            state = last_arr
        except Exception as exc:  # noqa: BLE001
            attempts.append(
                {
                    "budget_periods": int(budget),
                    "converged": False,
                    "elapsed_s": float(time.perf_counter() - attempt_started),
                    "error": p16a._sanitize_text(str(exc))[:600],
                    "error_type": type(exc).__name__,
                }
            )
            return None, attempts, state, float(time.perf_counter() - started)
    return None, attempts, state, float(time.perf_counter() - started)


def _rate_validity_summary(model: HipimsIrmModel, states: np.ndarray) -> dict[str, Any]:
    arr = np.asarray(states, dtype=float)
    n_e_ir = arr[:, 1] + arr[:, 3]
    n_e_b = arr[:, 6] + arr[:, 8]
    te_ir = (2.0 / (3.0 * 1.602176634e-19)) * arr[:, 4] / n_e_ir
    te_b = (2.0 / (3.0 * 1.602176634e-19)) * arr[:, 9] / n_e_b
    model_window = getattr(model, "rates_validity_electron_temperature_eV", None)
    published_window = getattr(model, "published_rates_validity_electron_temperature_eV", None)

    def within(arr_te: np.ndarray, window: tuple[float, float] | None) -> dict[str, Any] | None:
        if window is None:
            return None
        lo, hi = float(window[0]), float(window[1])
        mask = (arr_te >= lo) & (arr_te <= hi)
        return {
            "window_eV": [lo, hi],
            "fraction_within": float(np.mean(mask)),
            "min_eV": float(np.min(arr_te)),
            "max_eV": float(np.max(arr_te)),
        }

    result: dict[str, Any] = {
        "model_rates_validity": {
            "IR": within(te_ir, model_window),
            "bulk": within(te_b, model_window),
        },
        "published_rates_validity": {
            "IR": within(te_ir, published_window),
            "bulk": within(te_b, published_window),
        },
        "min_Te_ir_eV": float(np.min(te_ir)),
        "max_Te_ir_eV": float(np.max(te_ir)),
        "min_Te_bulk_eV": float(np.min(te_b)),
        "max_Te_bulk_eV": float(np.max(te_b)),
        "published_fit_scope_claimed": False,
        "low_te_collision_model": str(model.params.low_te_collision_model),
    }
    slices = getattr(model, "_extension_slices", {}) or {}
    hot_slice = slices.get("two_group_hot")
    if hot_slice is not None:
        f_hot = float(model.params.two_group_hot_fraction)
        hot_ir = arr[:, hot_slice.start]
        hot_b = arr[:, hot_slice.stop - 1]
        cold_ir_w = arr[:, 4] - hot_ir
        cold_b_w = arr[:, 9] - hot_b
        te_hot_ir = (2.0 / (3.0 * 1.602176634e-19)) * hot_ir / (f_hot * n_e_ir)
        te_hot_b = (2.0 / (3.0 * 1.602176634e-19)) * hot_b / (f_hot * n_e_b)
        te_cold_ir = (2.0 / (3.0 * 1.602176634e-19)) * cold_ir_w / ((1.0 - f_hot) * n_e_ir)
        te_cold_b = (2.0 / (3.0 * 1.602176634e-19)) * cold_b_w / ((1.0 - f_hot) * n_e_b)
        result["electron_groups"] = {
            "hot_temperature_ir_eV_range": [float(np.min(te_hot_ir)), float(np.max(te_hot_ir))],
            "cold_temperature_ir_eV_range": [float(np.min(te_cold_ir)), float(np.max(te_cold_ir))],
            "hot_temperature_bulk_eV_range": [float(np.min(te_hot_b)), float(np.max(te_hot_b))],
            "cold_temperature_bulk_eV_range": [float(np.min(te_cold_b)), float(np.max(te_cold_b))],
            "model_window_checks": {
                "cold_ir": within(te_cold_ir, model_window),
                "hot_ir": within(te_hot_ir, model_window),
                "cold_bulk": within(te_cold_b, model_window),
                "hot_bulk": within(te_hot_b, model_window),
            },
            "published_window_checks": {
                "cold_ir": within(te_cold_ir, published_window),
                "hot_ir": within(te_hot_ir, published_window),
                "cold_bulk": within(te_cold_b, published_window),
                "hot_bulk": within(te_hot_b, published_window),
            },
        }
    return result


def _dense_conservation_audit(
    model: HipimsIrmModel,
    solution: Any,
    *,
    dense_extension: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    period = float(solution.period_s)
    n_state = int(model.state_size)
    times = np.linspace(0.0, period, DENSE_POINTS + 1)
    if getattr(solution, "dense_solution", None) is not None:
        dense_fn = solution.dense_solution
        decode_matrix = getattr(solution, "state_decoder", None) or model.decode_solver_state_matrix
        dense_source = "stored_dense_output"
        audit_solution: Any = solution
    else:
        _, _, _, _, dense_fn = _integrate_one_period(
            model,
            np.asarray(solution.initial_state, dtype=float),
            rtol=float(min(getattr(solution, "final_rtol", FINAL_RTOL), getattr(solution, "rtol", RTOL))),
            t_eval=times,
            method=str(getattr(solution, "method", "BDF")),
            dense_output=True,
        )
        decode_matrix = model.decode_solver_state_matrix

        def _states_at_times(requested: Sequence[float]) -> np.ndarray:
            req = np.asarray(requested, dtype=float)
            z = np.asarray(dense_fn(req), dtype=float)
            if z.ndim == 1:
                z = z.reshape(-1, 1)
            return np.asarray(decode_matrix(z[:n_state, :]), dtype=float)

        audit_solution = SimpleNamespace(period_s=period, states_at_times=_states_at_times)
        dense_source = "reintegrated_from_stored_initial_state"

    raw_ts = getattr(dense_fn, "ts", None)
    ts = None
    if raw_ts is not None:
        candidate = np.asarray(raw_ts, dtype=float).reshape(-1)
        if candidate.size >= 2 and np.all(np.isfinite(candidate)):
            candidate = np.unique(
                np.clip(np.concatenate(([0.0], candidate, [period])), 0.0, period)
            )
            if candidate.size >= 2 and candidate[-1] > candidate[0]:
                ts = candidate
    if ts is not None:
        left = ts[:-1]
        right = ts[1:]
        half = 0.5 * (right - left)
        mid = 0.5 * (left + right)
        gauss_offset = 1.0 / math.sqrt(3.0)
        nodes = np.empty(2 * left.size, dtype=float)
        nodes[0::2] = mid - half * gauss_offset
        nodes[1::2] = mid + half * gauss_offset
        weights = np.empty_like(nodes)
        weights[0::2] = half
        weights[1::2] = half
        quadrature_rule = "gauss_legendre_2_adaptive_dense_intervals"
    else:
        nodes = times
        weights = np.empty_like(nodes)
        dt = np.diff(nodes)
        weights[0] = 0.5 * dt[0]
        weights[-1] = 0.5 * dt[-1]
        weights[1:-1] = 0.5 * (dt[:-1] + dt[1:])
        quadrature_rule = "trapezoid_uniform_fallback"

    z_nodes = np.asarray(dense_fn(nodes), dtype=float)
    if z_nodes.ndim == 1:
        z_nodes = z_nodes.reshape(-1, 1)
    if z_nodes.shape[0] < n_state or z_nodes.shape[1] != nodes.size:
        raise ValueError("dense output returned unexpected shape for conservation audit")
    states = np.asarray(decode_matrix(z_nodes[:n_state, :]), dtype=float)

    def _dense_state_endpoint(t: float) -> np.ndarray:
        z = np.asarray(dense_fn(np.asarray([float(t)], dtype=float)), dtype=float)
        if z.ndim == 1:
            z = z.reshape(-1, 1)
        if z.shape[0] < n_state or z.shape[1] < 1:
            raise ValueError("dense output returned unexpected shape at period endpoint")
        return np.asarray(decode_matrix(z[:n_state, :]), dtype=float)[0]

    state_start = _dense_state_endpoint(0.0)
    state_end = _dense_state_endpoint(period)

    v_ir = float(model.params.volume_ir_m3)
    v_b = float(model.params.volume_bulk_m3)
    slices = getattr(model, "_extension_slices", {}) or {}
    n_nodes = int(nodes.size)
    f = np.empty((n_nodes, n_state), dtype=float)
    terms_track_keys = (
        "hot_electron_loss_ir_W_m3",
        "hot_electron_loss_bulk_W_m3",
        "hot_cold_exchange_ir_W_m3",
        "hot_cold_exchange_bulk_W_m3",
        "hot_cold_interzone_exchange_ir_W_m3",
        "hot_cold_interzone_exchange_bulk_W_m3",
        "ar_star_source_ir_m3_s",
        "ar_star_source_bulk_m3_s",
        "ar_star_loss_ir_m3_s",
        "ar_star_loss_bulk_m3_s",
        "ar_star_stepwise_source_ir_m3_s",
        "ar_star_stepwise_source_bulk_m3_s",
        "penning_source_ir_m3_s",
        "penning_source_bulk_m3_s",
        "ar_star_extra_energy_loss_ir_W_m3",
        "ar_star_extra_energy_loss_bulk_W_m3",
        "two_group_input_hot_fraction_used",
        "hot_electron_loss_fraction_ir",
        "hot_electron_loss_fraction_bulk",
        "group_averaged_rate_ratio_ir",
        "group_averaged_rate_ratio_bulk",
        "group_averaged_to_hot_rate_ratio_ir",
        "loss_ir",
        "loss_b",
    )
    terms_track = {key: np.empty(n_nodes, dtype=float) for key in terms_track_keys}
    hot_rhs_identity_ir = np.zeros(n_nodes, dtype=float)
    hot_rhs_identity_b = np.zeros(n_nodes, dtype=float)
    total_energy_residual = np.zeros(n_nodes, dtype=float)
    loss_fraction_identity_ir = np.zeros(n_nodes, dtype=float)
    loss_fraction_identity_b = np.zeros(n_nodes, dtype=float)
    star_identity_ir = np.zeros(n_nodes, dtype=float)
    star_identity_b = np.zeros(n_nodes, dtype=float)
    hot_slice = slices.get("two_group_hot")
    star_slice = slices.get("ar_star")
    for idx in range(n_nodes):
        _, terms = model.rhs_and_balance(float(nodes[idx]), states[idx])
        f[idx, :] = np.asarray(terms["f"], dtype=float)
        for key, arr in terms_track.items():
            arr[idx] = float(terms.get(key, 0.0))
        total_energy_expected_ir = (
            float(terms["p_in_ir_density"]) - float(terms["loss_ir"]) - float(terms["p_ex_ir"])
        )
        total_energy_expected_b = (
            float(terms["p_in_b_density"]) - float(terms["loss_b"]) + float(terms["p_ex_b"])
        )
        total_energy_residual[idx] = max(
            abs(float(f[idx, 4]) - total_energy_expected_ir),
            abs(float(f[idx, 9]) - total_energy_expected_b),
        )
        if hot_slice is not None:
            input_hot = float(terms.get("two_group_input_hot_fraction_used", 0.0))
            for out_identity, out_residual, p_in_key, loss_key, q_key, ex_key, sign, hot_index, loss_ref, frac_key in (
                (
                    hot_rhs_identity_ir,
                    loss_fraction_identity_ir,
                    "p_in_ir_density",
                    "hot_electron_loss_ir_W_m3",
                    "hot_cold_exchange_ir_W_m3",
                    "hot_cold_interzone_exchange_ir_W_m3",
                    -1.0,
                    hot_slice.start,
                    "loss_ir",
                    "hot_electron_loss_fraction_ir",
                ),
                (
                    hot_rhs_identity_b,
                    loss_fraction_identity_b,
                    "p_in_b_density",
                    "hot_electron_loss_bulk_W_m3",
                    "hot_cold_exchange_bulk_W_m3",
                    "hot_cold_interzone_exchange_bulk_W_m3",
                    1.0,
                    hot_slice.start + 1,
                    "loss_b",
                    "hot_electron_loss_fraction_bulk",
                ),
            ):
                expected = (
                    input_hot * float(terms.get(p_in_key, 0.0))
                    - float(terms.get(loss_key, 0.0))
                    - float(terms.get(q_key, 0.0))
                    + sign * float(terms.get(ex_key, 0.0))
                )
                actual = float(f[idx, hot_index])
                out_identity[idx] = abs(actual - expected)
                total_loss = float(terms.get(loss_ref, 0.0))
                hot_loss = float(terms.get(loss_key, 0.0))
                expected_fraction = (
                    hot_loss / total_loss if total_loss > 0.0 else float(model.params.two_group_hot_fraction)
                )
                out_residual[idx] = abs(float(terms.get(frac_key, 0.0)) - expected_fraction)
        if star_slice is not None:
            expected_star_ir = float(terms.get("ar_star_source_ir_m3_s", 0.0)) - float(
                terms.get("ar_star_loss_ir_m3_s", 0.0)
            )
            expected_star_b = float(terms.get("ar_star_source_bulk_m3_s", 0.0)) - float(
                terms.get("ar_star_loss_bulk_m3_s", 0.0)
            )
            star_identity_ir[idx] = abs(float(f[idx, star_slice.start]) - expected_star_ir)
            star_identity_b[idx] = abs(float(f[idx, star_slice.stop - 1]) - expected_star_b)

    def integral_rate(arr: np.ndarray) -> float:
        return float(np.sum(weights * np.asarray(arr, dtype=float)))

    def gross_rate(arr: np.ndarray) -> float:
        return integral_rate(np.abs(np.asarray(arr, dtype=float)))

    def rel_residual(
        delta: float,
        rhs: float,
        gross: float,
        *,
        inventory: float | None = None,
    ) -> dict[str, float]:
        scale = max(abs(float(delta)), abs(float(rhs)), abs(float(gross)), 1.0e-12)
        out = {
            "delta": float(delta),
            "integrated_rhs": float(rhs),
            "integrated_abs_rhs": float(gross),
            "relative_to_delta_rhs": float(abs(delta - rhs) / max(abs(delta), abs(rhs), 1.0e-12)),
            "relative_to_gross": float(abs(delta - rhs) / scale),
        }
        if inventory is not None:
            out["inventory"] = float(inventory)
            out["relative_to_inventory"] = float(abs(delta - rhs) / max(abs(inventory), 1.0e-12))
        return out

    total_argon_ir_delta = v_ir * (
        float(state_end[0] + state_end[1]) - float(state_start[0] + state_start[1])
    )
    total_argon_b_delta = v_b * (
        float(state_end[5] + state_end[6]) - float(state_start[5] + state_start[6])
    )
    argon_ir_rate = f[:, 0] + f[:, 1]
    argon_b_rate = f[:, 5] + f[:, 6]
    argon_ir_rhs = v_ir * integral_rate(argon_ir_rate)
    argon_b_rhs = v_b * integral_rate(argon_b_rate)
    electron_ir_delta = v_ir * (
        float(state_end[1] + state_end[3]) - float(state_start[1] + state_start[3])
    )
    electron_b_delta = v_b * (
        float(state_end[6] + state_end[8]) - float(state_start[6] + state_start[8])
    )
    electron_ir_rate = f[:, 1] + f[:, 3]
    electron_b_rate = f[:, 6] + f[:, 8]
    electron_ir_rhs = v_ir * integral_rate(electron_ir_rate)
    electron_b_rhs = v_b * integral_rate(electron_b_rate)
    energy_ir_delta = v_ir * float(state_end[4] - state_start[4])
    energy_b_delta = v_b * float(state_end[9] - state_start[9])
    energy_ir_rhs = v_ir * integral_rate(f[:, 4])
    energy_b_rhs = v_b * integral_rate(f[:, 9])

    result: dict[str, Any] = {
        "dense_points": int(nodes.size),
        "quadrature_rule": quadrature_rule,
        "quadrature_weight_sum_s": float(np.sum(weights)),
        "compact_integral_residuals": {
            "argon_ir": rel_residual(
                total_argon_ir_delta,
                argon_ir_rhs,
                v_ir * gross_rate(argon_ir_rate),
                inventory=v_ir * abs(float(state_start[0] + state_start[1])),
            ),
            "argon_bulk": rel_residual(
                total_argon_b_delta,
                argon_b_rhs,
                v_b * gross_rate(argon_b_rate),
                inventory=v_b * abs(float(state_start[5] + state_start[6])),
            ),
            "electron_ir": rel_residual(
                electron_ir_delta,
                electron_ir_rhs,
                v_ir * gross_rate(electron_ir_rate),
                inventory=v_ir * abs(float(state_start[1] + state_start[3])),
            ),
            "electron_bulk": rel_residual(
                electron_b_delta,
                electron_b_rhs,
                v_b * gross_rate(electron_b_rate),
                inventory=v_b * abs(float(state_start[6] + state_start[8])),
            ),
            "electron_energy_ir": rel_residual(
                energy_ir_delta,
                energy_ir_rhs,
                v_ir * gross_rate(f[:, 4]),
                inventory=v_ir * abs(float(state_start[4])),
            ),
            "electron_energy_bulk": rel_residual(
                energy_b_delta,
                energy_b_rhs,
                v_b * gross_rate(f[:, 9]),
                inventory=v_b * abs(float(state_start[9])),
            ),
        },
        "max_total_electron_energy_rhs_identity_residual_W_m3": float(np.max(total_energy_residual)),
    }
    if str(model.params.metal_level_model) != "resolved_cu":
        metal_ir_rate = f[:, 2] + f[:, 3]
        metal_b_rate = f[:, 7] + f[:, 8]
        metal_ir_delta = v_ir * (
            float(state_end[2] + state_end[3]) - float(state_start[2] + state_start[3])
        )
        metal_b_delta = v_b * (
            float(state_end[7] + state_end[8]) - float(state_start[7] + state_start[8])
        )
        metal_ir_rhs = v_ir * integral_rate(metal_ir_rate)
        metal_b_rhs = v_b * integral_rate(metal_b_rate)
        result["compact_integral_residuals"].update(
            {
                "metal_ir": rel_residual(
                    metal_ir_delta,
                    metal_ir_rhs,
                    v_ir * gross_rate(metal_ir_rate),
                    inventory=v_ir * abs(float(state_start[2] + state_start[3])),
                ),
                "metal_bulk": rel_residual(
                    metal_b_delta,
                    metal_b_rhs,
                    v_b * gross_rate(metal_b_rate),
                    inventory=v_b * abs(float(state_start[7] + state_start[8])),
                ),
            }
        )
    else:
        result["resolved_cu_metal_note"] = (
            "compact dense metal residual omitted for resolved_cu because 2P is an algebraic QSS level "
            "outside the integrated state vector; full-period metal nuclei closure is reported by "
            "solver period_metrics['metal_nuclei_closure_relative']"
        )
    result["dense_state_source"] = dense_source
    gas_slice = slices.get("neutral_gas_energy")
    if gas_slice is not None:
        if dense_extension is None:
            dense_extension = p16a._dense_extension_metrics(model, audit_solution)
        result["gas_ledger"] = dense_extension.get("gas_ledger")
    if star_slice is not None:
        star_ir = states[:, star_slice.start]
        star_b = states[:, star_slice.stop - 1]
        delta_star = v_ir * float(state_end[star_slice.start] - state_start[star_slice.start]) + v_b * float(
            state_end[star_slice.stop - 1] - state_start[star_slice.stop - 1]
        )
        star_ir_rate = f[:, star_slice.start]
        star_b_rate = f[:, star_slice.stop - 1]
        rhs_star = v_ir * integral_rate(
            terms_track["ar_star_source_ir_m3_s"] - terms_track["ar_star_loss_ir_m3_s"]
        ) + v_b * integral_rate(
            terms_track["ar_star_source_bulk_m3_s"] - terms_track["ar_star_loss_bulk_m3_s"]
        )
        gross_star = v_ir * gross_rate(star_ir_rate) + v_b * gross_rate(star_b_rate)
        step_events = v_ir * integral_rate(terms_track["ar_star_stepwise_source_ir_m3_s"]) + v_b * integral_rate(
            terms_track["ar_star_stepwise_source_bulk_m3_s"]
        )
        penning_events = v_ir * integral_rate(terms_track["penning_source_ir_m3_s"]) + v_b * integral_rate(
            terms_track["penning_source_bulk_m3_s"]
        )
        star_inventory = abs(
            v_ir * float(state_start[star_slice.start]) + v_b * float(state_start[star_slice.stop - 1])
        )
        balance = rel_residual(delta_star, rhs_star, gross_star, inventory=star_inventory)
        result["ar_star_balance"] = {
            "delta_star_particles": balance["delta"],
            "integrated_source_minus_loss_particles": balance["integrated_rhs"],
            "integrated_abs_rhs_particles": balance["integrated_abs_rhs"],
            "relative_to_delta_rhs": balance["relative_to_delta_rhs"],
            "relative_to_gross": balance["relative_to_gross"],
            "relative_to_inventory": balance.get("relative_to_inventory"),
            "max_source_loss_identity_residual_ir_m3_s": float(np.max(star_identity_ir)),
            "max_source_loss_identity_residual_bulk_m3_s": float(np.max(star_identity_b)),
            "stepwise_ionization_events": float(step_events),
            "penning_ionization_events": float(penning_events),
            "peak_ar_star_ir_m3": float(np.max(star_ir)),
            "peak_ar_star_bulk_m3": float(np.max(star_b)),
            "stepwise_extra_energy_loss_ir_J": float(
                v_ir * integral_rate(terms_track["ar_star_extra_energy_loss_ir_W_m3"])
            ),
            "stepwise_extra_energy_loss_bulk_J": float(
                v_b * integral_rate(terms_track["ar_star_extra_energy_loss_bulk_W_m3"])
            ),
        }
    if hot_slice is not None:
        hot_ir_rate = f[:, hot_slice.start]
        hot_b_rate = f[:, hot_slice.start + 1]
        hot_ir_rhs = v_ir * integral_rate(hot_ir_rate)
        hot_b_rhs = v_b * integral_rate(hot_b_rate)
        hot_ir_delta = v_ir * float(state_end[hot_slice.start] - state_start[hot_slice.start])
        hot_b_delta = v_b * float(state_end[hot_slice.start + 1] - state_start[hot_slice.start + 1])
        p_ex_hot_ir = terms_track["hot_cold_interzone_exchange_ir_W_m3"]
        p_ex_hot_b = terms_track["hot_cold_interzone_exchange_bulk_W_m3"]
        net_interzone = v_ir * integral_rate(-p_ex_hot_ir) + v_b * integral_rate(p_ex_hot_b)
        net_interzone_scale = max(
            abs(v_ir * integral_rate(p_ex_hot_ir)),
            abs(v_b * integral_rate(p_ex_hot_b)),
            1.0e-12,
        )
        hot_ir = rel_residual(
            hot_ir_delta,
            hot_ir_rhs,
            v_ir * gross_rate(hot_ir_rate),
            inventory=v_ir * abs(float(state_start[hot_slice.start])),
        )
        hot_b = rel_residual(
            hot_b_delta,
            hot_b_rhs,
            v_b * gross_rate(hot_b_rate),
            inventory=v_b * abs(float(state_start[hot_slice.start + 1])),
        )
        result["two_group_balance"] = {
            "hot_energy_ir": hot_ir,
            "hot_energy_bulk": hot_b,
            "max_hot_rhs_identity_residual_ir_W_m3": float(np.max(hot_rhs_identity_ir)),
            "max_hot_rhs_identity_residual_bulk_W_m3": float(np.max(hot_rhs_identity_b)),
            "max_hot_loss_fraction_identity_ir": float(np.max(loss_fraction_identity_ir)),
            "max_hot_loss_fraction_identity_bulk": float(np.max(loss_fraction_identity_b)),
            "net_hot_interzone_exchange_J": float(net_interzone),
            "net_hot_interzone_exchange_relative": float(net_interzone / net_interzone_scale),
            "input_hot_fraction_used": float(np.min(terms_track["two_group_input_hot_fraction_used"])),
        }
    return result


GAS_LEDGER_TOLERANCE = p16a.GAS_LEDGER_TOLERANCE
CONSERVATION_TOLERANCE = 1.0e-4
ACCEL_COMPARISON_STATE_TOLERANCE = 1.0e-3
ACCEL_COMPARISON_OBS_TOLERANCE = 1.0e-2
WP5_UNACCELERATED_REFINEMENT_PERIODS = 900
WP5_UNACCELERATED_REFINEMENT_CHUNK_PERIODS = 100
WP5_REFINEMENT_ITERATION_TOLERANCE = 1.0e-12


def _model_fingerprint(model: HipimsIrmModel, role: str, extra: Mapping[str, Any] | None = None) -> str:
    payload: dict[str, Any] = {"role": str(role)}
    if extra:
        payload.update(dict(extra))
    return fingerprint_digest(build_model_fingerprint(model, extra=payload))


def _cached_periodic_solution(
    directory: Path,
    stem: str,
    model: HipimsIrmModel,
    fingerprint: str,
    *,
    require_strict: bool = True,
    expected_rtol: float | None = None,
    expected_final_rtol: float | None = None,
) -> Any | None:
    metadata_path = directory / f"{stem}_metadata.json"
    npz_path = directory / f"{stem}.npz"
    if not metadata_path.is_file() or not npz_path.is_file():
        return None
    try:
        metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None
    if metadata.get("fingerprint_sha256") != fingerprint:
        return None
    if expected_rtol is not None and not math.isclose(
        float(metadata.get("rtol", RTOL)), float(expected_rtol), rel_tol=0.0, abs_tol=1.0e-15
    ):
        return None
    if expected_final_rtol is not None and not math.isclose(
        float(metadata.get("final_rtol", FINAL_RTOL)),
        float(expected_final_rtol),
        rel_tol=0.0,
        abs_tol=1.0e-15,
    ):
        return None
    if not bool(metadata.get("converged", False)):
        return None
    solution = _load_periodic_solution(directory, stem, model, reconstruct_dense=True)
    if require_strict:
        ok, _ = _strict_solution_ok(solution)
        if not ok:
            return None
    return solution


def _wp2_failure_cache_path(config: str) -> Path:
    return LOCAL_WP2_STATES / f"wp2_{config}_failure.json"


def _load_wp2_cached_failure(config: str, fingerprint: str) -> dict[str, Any] | None:
    path = _wp2_failure_cache_path(config)
    candidates: list[tuple[dict[str, Any], str]] = []
    if path.is_file():
        try:
            candidates.append((json.loads(path.read_text(encoding="utf-8")), "cache_file"))
        except Exception:  # noqa: BLE001
            pass
    summary_path = TABLES / "wp2_cu_case1_extended_ablation_summary.json"
    if summary_path.is_file():
        try:
            summary = json.loads(summary_path.read_text(encoding="utf-8"))
            for row in summary.get("rows", []) or []:
                if str(row.get("config")) == config:
                    candidates.append((dict(row), "previous_summary"))
                    break
        except Exception:  # noqa: BLE001
            pass
    for payload, source in candidates:
        if payload.get("converged", True):
            continue
        if payload.get("model_fingerprint_sha256") != fingerprint:
            continue
        attempts = payload.get("attempts")
        if not isinstance(attempts, list) or not attempts:
            continue
        cached = {
            "config": config,
            "model_fingerprint_sha256": fingerprint,
            "converged": False,
            "attempts": attempts,
            "elapsed_s": float(payload.get("elapsed_s", sum(float(a.get("elapsed_s", 0.0)) for a in attempts))),
            "source": source,
        }
        if "last_state" in payload:
            cached["last_state"] = payload["last_state"]
        if source != "cache_file" or not path.is_file():
            path.write_text(json.dumps(cached, indent=2, allow_nan=False) + "\n", encoding="utf-8")
        return cached
    return None


def _save_wp2_failure_cache(
    config: str,
    fingerprint: str,
    attempts: Sequence[Mapping[str, Any]],
    elapsed_s: float,
    last_state: np.ndarray | None,
) -> None:
    payload: dict[str, Any] = {
        "config": config,
        "model_fingerprint_sha256": fingerprint,
        "converged": False,
        "attempts": [dict(a) for a in attempts],
        "elapsed_s": float(elapsed_s),
        "source": "solver_failure",
    }
    if last_state is not None:
        arr = np.asarray(last_state, dtype=float).ravel()
        if arr.size and np.all(np.isfinite(arr)):
            payload["last_state"] = [float(v) for v in arr]
    _wp2_failure_cache_path(config).write_text(
        json.dumps(payload, indent=2, allow_nan=False) + "\n", encoding="utf-8"
    )


def _obs_from_summary(summary: Mapping[str, Any], dense: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "peak_Te_ir_eV": summary.get("peak_Te_ir_eV"),
        "min_Te_ir_eV": summary.get("min_Te_ir_eV"),
        "peak_Te_bulk_eV": summary.get("peak_Te_bulk_eV"),
        "min_Te_bulk_eV": summary.get("min_Te_bulk_eV"),
        "peak_ne_ir_m3": summary.get("peak_ne_ir_m3"),
        "peak_ne_bulk_m3": summary.get("peak_ne_bulk_m3"),
        "max_ir_argon_depletion_fraction": summary.get("max_ir_argon_depletion_fraction"),
        "peak_metal_ion_fraction_ir": summary.get("peak_metal_ion_fraction_ir"),
        "peak_self_sputter_fraction": summary.get("peak_self_sputter_fraction"),
        "peak_effective_sputter_yield": summary.get("peak_effective_sputter_yield"),
        "peak_bohm_supply_current_A": summary.get("peak_bohm_supply_current_A"),
        "peak_effective_current_A": summary.get("peak_effective_current_A"),
        "current_maintained_during_active_phase": summary.get("current_maintained_during_active_phase"),
        "current_maintained_during_main_current_phase": summary.get("current_maintained_during_main_current_phase"),
        "within_rates_validity_fraction_full_period": summary.get("within_rates_validity_fraction_all_zones"),
        "within_rates_validity_fraction_main_current_phase": summary.get("within_rates_validity_fraction_main_current_phase"),
        "absorbed_heating_energy_per_pulse_J": summary.get("absorbed_heating_energy_per_pulse_J"),
        "electrical_energy_per_pulse_J": summary.get("electrical_energy_per_pulse_J"),
        "peak_gas_temperature_ir_K": dense.get("max_gas_temperature_ir_K", 0.0),
        "peak_gas_temperature_bulk_K": dense.get("max_gas_temperature_bulk_K", 0.0),
        "peak_ar_star_density_ir_m3": dense.get("peak_ar_star_density_ir_m3", 0.0),
        "peak_ar_star_density_bulk_m3": dense.get("peak_ar_star_density_bulk_m3", 0.0),
        "peak_penning_source_ir_m3_s": dense.get("peak_penning_source_ir_m3_s", 0.0),
        "peak_penning_source_bulk_m3_s": dense.get("peak_penning_source_bulk_m3_s", 0.0),
        "peak_ar_star_stepwise_source_ir_m3_s": dense.get("peak_ar_star_stepwise_source_ir_m3_s", 0.0),
        "max_hot_electron_temperature_ir_eV": dense.get("max_hot_electron_temperature_ir_eV", 0.0),
        "max_hot_electron_temperature_bulk_eV": dense.get("max_hot_electron_temperature_bulk_eV", 0.0),
        "min_cold_electron_temperature_ir_eV": dense.get("min_cold_electron_temperature_ir_eV", 0.0),
        "max_group_averaged_rate_ratio_ir": dense.get("max_group_averaged_rate_ratio_ir", 0.0),
        "min_group_averaged_to_hot_rate_ratio_ir": dense.get("min_group_averaged_to_hot_rate_ratio_ir", 0.0),
    }


def _comparisons_vs_base(rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    base_row = next((r for r in rows if r.get("config") == "base" and r.get("converged")), None)
    if base_row is None:
        return {}
    compare_keys = (
        "peak_Te_ir_eV",
        "peak_Te_bulk_eV",
        "peak_ne_ir_m3",
        "max_ir_argon_depletion_fraction",
        "peak_bohm_supply_current_A",
        "peak_metal_ion_fraction_ir",
        "peak_self_sputter_fraction",
        "absorbed_heating_energy_per_pulse_J",
        "peak_gas_temperature_ir_K",
        "peak_ar_star_density_ir_m3",
        "peak_penning_source_ir_m3_s",
        "max_hot_electron_temperature_ir_eV",
        "min_cold_electron_temperature_ir_eV",
        "max_group_averaged_rate_ratio_ir",
    )
    comparisons: dict[str, Any] = {}
    for row in rows:
        if not row.get("converged"):
            continue
        cmp: dict[str, Any] = {}
        for key in compare_keys:
            base_value = base_row.get(key)
            value = row.get(key)
            if _finite(base_value) and _finite(value) and abs(float(base_value)) > 0.0:
                cmp[key] = {
                    "value": value,
                    "base_value": base_value,
                    "relative_difference_vs_base": (float(value) - float(base_value)) / abs(float(base_value)),
                }
        comparisons[str(row["config"])] = cmp
    return comparisons


def _gas_ledger_ok(gas_ledger: Mapping[str, Any] | None) -> bool:
    if not gas_ledger:
        return False
    keys = (
        "delta_minus_components_relative_to_gross",
        "delta_minus_gas_rhs_relative_to_gross",
        "delta_minus_components_relative_to_inventory",
        "delta_minus_gas_rhs_relative_to_inventory",
    )
    return all(_finite(gas_ledger.get(k)) and float(gas_ledger[k]) <= GAS_LEDGER_TOLERANCE for k in keys)


def _conservation_audit_ok(audit: Mapping[str, Any]) -> bool:
    residuals = audit.get("compact_integral_residuals", {})
    if not residuals:
        return False
    for value in residuals.values():
        if not isinstance(value, Mapping) or not _finite(value.get("relative_to_gross")):
            return False
        if float(value["relative_to_gross"]) > CONSERVATION_TOLERANCE:
            return False
    if not _finite(audit.get("max_total_electron_energy_rhs_identity_residual_W_m3")):
        return False
    if float(audit["max_total_electron_energy_rhs_identity_residual_W_m3"]) > 1.0e-6:
        return False
    gas_ledger = audit.get("gas_ledger")
    if gas_ledger is not None and not _gas_ledger_ok(gas_ledger):
        return False
    star = audit.get("ar_star_balance")
    if star is not None:
        if not _finite(star.get("relative_to_gross")):
            return False
        if float(star["relative_to_gross"]) > CONSERVATION_TOLERANCE:
            return False
        for key in (
            "max_source_loss_identity_residual_ir_m3_s",
            "max_source_loss_identity_residual_bulk_m3_s",
        ):
            if not _finite(star.get(key)) or float(star[key]) > 1.0e-6:
                return False
    two_group = audit.get("two_group_balance")
    if two_group is not None:
        for key in ("hot_energy_ir", "hot_energy_bulk"):
            entry = two_group.get(key, {})
            if not isinstance(entry, Mapping) or not _finite(entry.get("relative_to_gross")):
                return False
            if float(entry["relative_to_gross"]) > CONSERVATION_TOLERANCE:
                return False
        for key in (
            "max_hot_rhs_identity_residual_ir_W_m3",
            "max_hot_rhs_identity_residual_bulk_W_m3",
            "max_hot_loss_fraction_identity_ir",
            "max_hot_loss_fraction_identity_bulk",
        ):
            if not _finite(two_group.get(key)) or float(two_group[key]) > 1.0e-6:
                return False
    return True


def _run_wp1(assets: Mapping[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    LOCAL_WP1_STATES.mkdir(parents=True, exist_ok=True)
    rows: list[dict[str, Any]] = []
    solutions: dict[str, Any] = {}
    models: dict[str, HipimsIrmModel] = {}
    previous: dict[str, np.ndarray] = {}
    source_for_config = {
        "base": None,
        "gas": "base",
        "ar_star": "base",
        "two_group": "base",
        "gas_ar_star": "gas",
        "all": "gas_ar_star",
    }
    budgets_by_config = {
        "base": (40, 80),
        "gas": (500, 900),
        "ar_star": (40, 80),
        "two_group": (40, 80),
        "gas_ar_star": (80, 160),
        "all": (80, 160),
    }
    tolerances_by_config = {
        "ar_star": (1.0e-6, 1.0e-6),
        "all": (1.0e-6, 1.0e-6),
    }
    for config in WP1_CONFIG_ORDER:
        model = p16a._build_al_anchor_model(assets, flags=WP1_CONFIG_FLAGS[config])
        models[config] = model
        fingerprint = _model_fingerprint(
            model,
            "phase16c_wp1_strict_six_config",
            {"config": config, "flags": dict(WP1_CONFIG_FLAGS[config])},
        )
        stem = f"wp1_{config}_periodic"
        source = source_for_config[config]
        if source is None:
            initial_state = np.asarray(
                model.initial_state_guess(electron_density_m3=1.0e17, electron_temperature_eV=2.0), dtype=float
            )
            warm_from = "initial_guess"
        else:
            initial_state = p16a._map_warm_state(model, models[source], previous[source])
            warm_from = source
        rtol_value, final_rtol_value = tolerances_by_config.get(
            config, (RTOL, FINAL_RTOL)
        )
        cached = _cached_periodic_solution(
            LOCAL_WP1_STATES,
            stem,
            model,
            fingerprint,
            expected_rtol=rtol_value,
            expected_final_rtol=final_rtol_value,
        )
        if cached is not None:
            solution = cached
            attempts = [
                {
                    "budget_periods": None,
                    "converged": True,
                    "elapsed_s": 0.0,
                    "error": None,
                    "reused_existing_artifact": True,
                }
            ]
            elapsed = 0.0
        else:
            solution, attempts, _, elapsed = _solve_policy(
                model,
                initial_state,
                budgets=budgets_by_config[config],
                periodic_tolerance=PERIODIC_TOLERANCE,
                closure_tolerance=CLOSURE_TOLERANCE,
                rtol=rtol_value,
                final_rtol=final_rtol_value,
                outputs_per_period=OUTPUTS_PER_PERIOD,
                method="BDF",
                acceleration="none",
            )
        row: dict[str, Any] = {
            "config": config,
            "couple_neutral_gas_dynamic": bool(WP1_CONFIG_FLAGS[config].get("couple_neutral_gas_dynamic", False)),
            "couple_ar_star_penning": bool(WP1_CONFIG_FLAGS[config].get("couple_ar_star_penning", False)),
            "couple_two_group_electrons": bool(WP1_CONFIG_FLAGS[config].get("couple_two_group_electrons", False)),
            "state_size": int(model.state_size),
            "warm_start_from": warm_from,
            "attempts": attempts,
            "elapsed_s": float(elapsed),
            "rtol": float(getattr(solution, "rtol", RTOL)) if solution is not None else float(tolerances_by_config.get(config, (RTOL, FINAL_RTOL))[0]),
            "final_rtol": float(getattr(solution, "final_rtol", FINAL_RTOL)) if solution is not None else float(tolerances_by_config.get(config, (RTOL, FINAL_RTOL))[1]),
            "converged": solution is not None,
            "model_fingerprint_sha256": fingerprint,
            "device_validation_eligible": False,
            "published_fit_scope_claimed": False,
        }
        if solution is None:
            last = attempts[-1] if attempts else {}
            row["error"] = last.get("error")
            row["event"] = last.get("event")
            row["strict_ok"] = False
            rows.append(row)
            print(f"[wp1] {config} FAILED elapsed={elapsed:.1f}s error={row.get('error')}", flush=True)
            continue
        strict_ok, strict_checks = _strict_solution_ok(solution)
        row["strict_ok"] = bool(strict_ok)
        row["strict_checks"] = strict_checks
        previous[config] = np.asarray(solution.final_state, dtype=float).copy()
        solutions[config] = solution
        dense = p16a._dense_extension_metrics(model, solution)
        audit = _dense_conservation_audit(model, solution, dense_extension=dense)
        rate_validity = _rate_validity_summary(model, solution.states)
        obs = _obs_from_summary(solution.summary, dense)
        row.update(
            {
                "n_periods": int(solution.n_periods),
                "last_iteration_max_log_state_change": solution.period_metrics.get("last_iteration_max_log_state_change"),
                "final_resolved_max_log_state_change": solution.period_metrics.get("final_resolved_max_log_state_change"),
                "max_closure_relative": solution.period_metrics.get("max_closure_relative"),
                "electron_particle_closure_relative": solution.period_metrics.get("electron_particle_closure_relative"),
                "argon_nuclei_closure_relative": solution.period_metrics.get("argon_nuclei_closure_relative"),
                "metal_nuclei_closure_relative": solution.period_metrics.get("metal_nuclei_closure_relative"),
                "electron_energy_closure_relative": solution.period_metrics.get("electron_energy_closure_relative"),
                "pulse_energy_imbalance_relative": solution.period_metrics.get("pulse_energy_imbalance_relative"),
                "resolved_period_retries": solution.period_metrics.get("resolved_period_retries"),
                **obs,
                "dense_extension": dense,
                "gas_ledger": dense.get("gas_ledger"),
                "conservation_audit": audit,
                "rate_validity": rate_validity,
                "summary_metrics": p16a._jsonable(dict(solution.summary)),
            }
        )
        rows.append(row)
        _save_periodic_artifact(
            LOCAL_WP1_STATES,
            stem,
            model,
            solution,
            fingerprint_sha256=fingerprint,
        )
        print(
            f"[wp1] {config} converged n={solution.n_periods} elapsed={elapsed:.1f}s "
            f"final={row['final_resolved_max_log_state_change']:.2e} closure={row['max_closure_relative']:.2e} "
            f"strict={strict_ok} dep={obs['max_ir_argon_depletion_fraction']:.4f}",
            flush=True,
        )
    comparisons = _comparisons_vs_base(rows)
    gas_configs = [r for r in rows if r["config"] in ("gas", "gas_ar_star", "all")]
    metrics_good = {
        "final_resolved_max_log_state_change": 5.0e-5,
        "last_iteration_max_log_state_change": 5.0e-5,
        "max_closure_relative": 1.0e-6,
        "pulse_energy_imbalance_relative": 1.0e-6,
    }
    metrics_bad_final = dict(metrics_good)
    metrics_bad_final["final_resolved_max_log_state_change"] = 2.0e-4
    good_gate_ok, _ = _strict_solution_ok(
        SimpleNamespace(
            converged=True,
            periodic_tolerance=PERIODIC_TOLERANCE,
            closure_tolerance=CLOSURE_TOLERANCE,
            period_metrics=metrics_good,
        )
    )
    bad_gate_ok, bad_gate_checks = _strict_solution_ok(
        SimpleNamespace(
            converged=True,
            periodic_tolerance=PERIODIC_TOLERANCE,
            closure_tolerance=CLOSURE_TOLERANCE,
            period_metrics=metrics_bad_final,
        )
    )
    negative_control = {
        "good_metrics_accepted": bool(good_gate_ok),
        "final_resolved_above_tolerance_rejected": bool(not bad_gate_ok),
        "bad_gate_checks": bad_gate_checks,
        "ok": bool(good_gate_ok and not bad_gate_ok),
    }
    summary = {
        "anchor_case": {
            "element": "Al",
            "geometry": "Raadu 2011 reference discharge (local benchmark manifest)",
            "waveform": "trapezoidal period 1 ms, pulse 80 us, rise/fall 5 us, delay 2 us, -600 V, 2 A",
            "pressure_Pa": 0.5,
            "model_scope": "real local Al rate/target datasets; effective/uncalibrated gas/Ar*/two-group extension parameters; no device validation",
        },
        "config_order": list(WP1_CONFIG_ORDER),
        "strict_gate_definition": {
            "periodic_tolerance": PERIODIC_TOLERANCE,
            "closure_tolerance": CLOSURE_TOLERANCE,
            "solver_tolerances": {
                config: [
                    float(tolerances_by_config.get(config, (RTOL, FINAL_RTOL))[0]),
                    float(tolerances_by_config.get(config, (RTOL, FINAL_RTOL))[1]),
                ]
                for config in WP1_CONFIG_ORDER
            },
            "requires": [
                "converged",
                "final_resolved_max_log_state_change <= periodic_tolerance",
                "last_iteration_max_log_state_change <= periodic_tolerance",
                "max_closure_relative <= closure_tolerance",
                "pulse_energy_imbalance_relative <= closure_tolerance",
            ],
        },
        "strict_gate_negative_control": negative_control,
        "rows": rows,
        "comparisons_vs_base": comparisons,
        "all_configs_converged": all(bool(r["converged"]) for r in rows),
        "all_configs_strict_ok": all(bool(r.get("strict_ok")) for r in rows),
        "closure_ok": all(
            bool(r["converged"])
            and bool(r.get("strict_ok"))
            and _finite(r.get("final_resolved_max_log_state_change"))
            and float(r["final_resolved_max_log_state_change"]) <= PERIODIC_TOLERANCE
            and _finite(r.get("last_iteration_max_log_state_change"))
            and float(r["last_iteration_max_log_state_change"]) <= PERIODIC_TOLERANCE
            and _finite(r.get("max_closure_relative"))
            and float(r["max_closure_relative"]) <= CLOSURE_TOLERANCE
            and _finite(r.get("pulse_energy_imbalance_relative"))
            and float(r["pulse_energy_imbalance_relative"]) <= CLOSURE_TOLERANCE
            for r in rows
        ),
        "gas_ledger_ok": all(
            bool(r["converged"]) and _gas_ledger_ok(r.get("gas_ledger")) for r in gas_configs
        ),
        "conservation_audit_ok": all(
            bool(r["converged"]) and _conservation_audit_ok(r.get("conservation_audit", {}))
            for r in rows
        ),
        "non_coupling_metrics_finite": all(
            _finite(r.get(key))
            for r in rows
            if r["converged"]
            for key in (
                "peak_Te_ir_eV",
                "peak_ne_ir_m3",
                "max_ir_argon_depletion_fraction",
                "absorbed_heating_energy_per_pulse_J",
            )
        ),
        "extension_activity": {
            "gas_temperature_non_isothermal": any(
                bool(r["converged"])
                and r["config"] in ("gas", "gas_ar_star", "all")
                and (
                    abs(float(r.get("peak_gas_temperature_ir_K", 300.0)) - 300.0) > 1.0e-6
                    or abs(float(r.get("peak_gas_temperature_bulk_K", 300.0)) - 300.0) > 1.0e-6
                )
                for r in rows
            ),
            "ar_star_present": any(
                bool(r["converged"]) and float(r.get("peak_ar_star_density_ir_m3", 0.0)) > 0.0 for r in rows
            ),
            "penning_active": any(
                bool(r["converged"]) and float(r.get("peak_penning_source_ir_m3_s", 0.0)) > 0.0 for r in rows
            ),
            "two_group_hot_gt_cold": any(
                bool(r["converged"])
                and float(r.get("max_hot_electron_temperature_ir_eV", 0.0))
                > float(r.get("min_cold_electron_temperature_ir_eV", 0.0))
                for r in rows
            ),
        },
        "gas_ledger_details": {
            r["config"]: r.get("gas_ledger") for r in gas_configs if r.get("gas_ledger") is not None
        },
        "dense_extension_details": {
            r["config"]: r.get("dense_extension") for r in rows if r.get("dense_extension") is not None
        },
        "device_validation_eligible": False,
        "published_fit_scope_claimed": False,
    }
    p16a._write_json(TABLES / "wp1_strict_six_config_summary.json", p16a._jsonable(summary))
    public_rows = []
    for row in rows:
        clean = {k: v for k, v in row.items() if k not in ("dense_extension", "summary_metrics")}
        clean["gas_ledger_summary"] = {
            k: (row.get("gas_ledger") or {}).get(k)
            for k in (
                "delta_gas_internal_energy_total_J",
                "component_integral_total_J",
                "gas_rhs_integral_total_J",
                "gas_internal_energy_inventory_J",
                "delta_minus_components_relative_to_gross",
                "delta_minus_gas_rhs_relative_to_gross",
                "delta_minus_components_relative_to_inventory",
                "delta_minus_gas_rhs_relative_to_inventory",
            )
        }
        clean["gas_temperature_ir_range_K"] = [
            row.get("dense_extension", {}).get("min_gas_temperature_ir_K"),
            row.get("dense_extension", {}).get("max_gas_temperature_ir_K"),
        ]
        clean["gas_temperature_bulk_range_K"] = [
            row.get("dense_extension", {}).get("min_gas_temperature_bulk_K"),
            row.get("dense_extension", {}).get("max_gas_temperature_bulk_K"),
        ]
        public_rows.append(clean)
    p16a._write_csv(TABLES / "wp1_strict_six_config_ablation.csv", pd.DataFrame(public_rows))
    return rows, summary


def _build_cu_case1_config_model(
    assets: Mapping[str, Any],
    config: str,
    *,
    current_scale: float = 1.0,
) -> HipimsIrmModel:
    period = 1.0 / 560.0
    waveform = p16a._waveform_from_digitized(
        p16a.GUDE_WAVEFORM, period_s=period, current_scale=float(current_scale)
    )
    flags = dict(WP2_CONFIG_FLAGS[config])
    extension = p16a._extension_params(flags)
    if config == "ar_star_pool":
        extension["ar_star_penning_rate_m3_s"] = 0.0
    params = p16a._build_cu_params(
        assets["cu_geom"],
        0.5,
        metal_level_model="resolved_cu",
        low_te_collision_model="cross_section_extension",
        **extension,
    )
    return HipimsIrmModel(
        assets["ar"],
        assets["cu_reduced"],
        assets["cu_target"],
        params,
        waveform,
        low_te_metal_rates=assets["cu_real"],
    )


def _merge_named_sources(
    target_model: HipimsIrmModel,
    target_base_model: HipimsIrmModel,
    target_base_state: np.ndarray,
    sources: Sequence[tuple[HipimsIrmModel, np.ndarray]],
) -> np.ndarray:
    guess = p16a._map_warm_state(target_model, target_base_model, target_base_state)
    for src_model, src_state in sources:
        src_arr = np.asarray(src_state, dtype=float)
        src_index = {name: i for i, name in enumerate(src_model.state_names)}
        for i, name in enumerate(target_model.state_names):
            if name in src_index and src_index[name] < src_arr.size and np.isfinite(src_arr[src_index[name]]):
                guess[i] = float(src_arr[src_index[name]])
    gas_slice = target_model._extension_slices.get("neutral_gas_energy")
    if gas_slice is not None:
        for offset, ground_index in zip(range(gas_slice.start, gas_slice.stop), (0, 5)):
            if not np.isfinite(guess[offset]) or guess[offset] <= 0.0:
                guess[offset] = (
                    1.5
                    * max(float(guess[ground_index]), 1.0)
                    * KB_J_PER_K
                    * float(target_model.params.gas_temperature_K)
                )
    star_slice = target_model._extension_slices.get("ar_star")
    if star_slice is not None:
        guess[star_slice] = np.maximum(np.asarray(guess[star_slice], dtype=float), 0.0)
    hot_slice = target_model._extension_slices.get("two_group_hot")
    if hot_slice is not None:
        if not (np.isfinite(guess[hot_slice.start]) and 0.0 < guess[hot_slice.start] < guess[4]):
            guess[hot_slice.start] = float(target_model.params.two_group_hot_fraction) * float(guess[4])
        if not (np.isfinite(guess[hot_slice.start + 1]) and 0.0 < guess[hot_slice.start + 1] < guess[9]):
            guess[hot_slice.start + 1] = float(target_model.params.two_group_hot_fraction) * float(guess[9])
    target_model.rhs(0.0, guess)
    return guess


def _run_wp2(assets: Mapping[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    LOCAL_WP2_STATES.mkdir(parents=True, exist_ok=True)
    base_model = _build_cu_case1_config_model(assets, "base")
    target_state = np.asarray(np.load(p16a.CASE1_TARGET_STATE), dtype=float)
    base_model.rhs(0.0, target_state)

    rows: list[dict[str, Any]] = []
    solutions: dict[str, Any] = {}
    models: dict[str, HipimsIrmModel] = {}
    budgets_by_config = {
        "base": (3, 5),
        "gas": (55, 80),
        "ar_star_pool": (30, 60),
        "ar_star_penning": (35, 60),
        "two_group": (40, 80),
        "all": (40, 80),
    }
    acceleration_by_config = {
        "base": "none",
        "gas": "anderson_gas",
        "ar_star_pool": "none",
        "ar_star_penning": "none",
        "two_group": "none",
        "all": "anderson_gas",
    }
    for config in WP2_CONFIG_ORDER:
        if config == "base":
            model = base_model
            initial_state = target_state.copy()
            warm_from = "phase15_case1_target_state"
        else:
            model = _build_cu_case1_config_model(assets, config)
            sources: list[tuple[HipimsIrmModel, np.ndarray]] = []
            if config == "all":
                for component in ("gas", "ar_star_penning", "two_group"):
                    if component in solutions:
                        sources.append(
                            (
                                models[component],
                                np.asarray(solutions[component].final_state, dtype=float),
                            )
                        )
                if sources:
                    initial_guess = _merge_named_sources(model, base_model, target_state, sources)
                    warm_from = "target_base+" + "+".join(
                        c for c in ("gas", "ar_star_penning", "two_group") if c in solutions
                    )
                else:
                    initial_guess = p16a._map_warm_state(model, base_model, target_state)
                    warm_from = "phase15_case1_target_state"
            else:
                initial_guess = p16a._map_warm_state(model, base_model, target_state)
                warm_from = "phase15_case1_target_state"
            initial_state = np.asarray(initial_guess, dtype=float).copy()
        models[config] = model
        fingerprint = _model_fingerprint(
            model,
            "phase16c_wp2_cu_case1_extended_ablation",
            {
                "config": config,
                "flags": dict(WP2_CONFIG_FLAGS[config]),
                "penning_rate_m3_s": float(model.params.ar_star_penning_rate_m3_s),
            },
        )
        stem = f"wp2_{config}_periodic"
        cached = _cached_periodic_solution(LOCAL_WP2_STATES, stem, model, fingerprint)
        cached_failure = None
        if cached is None:
            cached_failure = _load_wp2_cached_failure(config, fingerprint)
        acceleration = acceleration_by_config[config]
        accel_kwargs: dict[str, Any] = {}
        failure_diagnostic_reused = False
        if cached is not None:
            solution = cached
            attempts = [
                {
                    "budget_periods": None,
                    "converged": True,
                    "elapsed_s": 0.0,
                    "error": None,
                    "reused_existing_artifact": True,
                }
            ]
            elapsed = 0.0
        elif cached_failure is not None:
            solution = None
            attempts = [dict(a) for a in cached_failure["attempts"]]
            elapsed = float(cached_failure.get("elapsed_s", 0.0))
            failure_diagnostic_reused = True
            print(
                f"[wp2] {config} reused fingerprinted failure diagnostic "
                f"elapsed={elapsed:.1f}s attempts={len(attempts)} source={cached_failure.get('source')}",
                flush=True,
            )
        else:
            print(
                f"[wp2] {config} solve start state_size={model.state_size} warm_from={warm_from} "
                f"acceleration={acceleration} budgets={budgets_by_config[config]}",
                flush=True,
            )
            solution, attempts, last_state, elapsed = _solve_policy(
                model,
                initial_state,
                budgets=budgets_by_config[config],
                periodic_tolerance=PERIODIC_TOLERANCE,
                closure_tolerance=CLOSURE_TOLERANCE,
                rtol=CU_RTOL,
                final_rtol=CU_FINAL_RTOL,
                outputs_per_period=OUTPUTS_PER_PERIOD,
                method="BDF",
                acceleration=acceleration,
                acceleration_kwargs=accel_kwargs,
            )
            if solution is None:
                np.save(LOCAL_WP2_STATES / f"wp2_{config}_failure_last_state.npy", np.asarray(last_state, dtype=float))
                _save_wp2_failure_cache(config, fingerprint, attempts, elapsed, last_state)
        row: dict[str, Any] = {
            "config": config,
            "couple_neutral_gas_dynamic": bool(WP2_CONFIG_FLAGS[config].get("couple_neutral_gas_dynamic", False)),
            "couple_ar_star_penning": bool(WP2_CONFIG_FLAGS[config].get("couple_ar_star_penning", False)),
            "couple_two_group_electrons": bool(WP2_CONFIG_FLAGS[config].get("couple_two_group_electrons", False)),
            "ar_star_penning_rate_m3_s": float(model.params.ar_star_penning_rate_m3_s),
            "state_size": int(model.state_size),
            "warm_start_from": warm_from,
            "rtol": CU_RTOL,
            "final_rtol": CU_FINAL_RTOL,
            "periodic_tolerance": PERIODIC_TOLERANCE,
            "closure_tolerance": CLOSURE_TOLERANCE,
            "acceleration": acceleration,
            "attempts": attempts,
            "elapsed_s": float(elapsed),
            "converged": solution is not None,
            "failure_diagnostic_reused": bool(failure_diagnostic_reused),
            "model_fingerprint_sha256": fingerprint,
            "device_validation_eligible": False,
            "published_fit_scope_claimed": False,
        }
        if solution is None:
            last = attempts[-1] if attempts else {}
            row["error"] = last.get("error")
            row["event"] = last.get("event")
            row["period_index"] = last.get("period_index")
            row["last_period_row"] = last.get("last_period_row")
            row["period_closure"] = last.get("period_closure")
            row["strict_ok"] = False
            row["rate_validity"] = _rate_validity_summary(model, np.asarray(initial_state).reshape(1, -1))
            rows.append(row)
            print(
                f"[wp2] {config} FAILED elapsed={elapsed:.1f}s event={row.get('event')} "
                f"error={str(row.get('error'))[:200]}",
                flush=True,
            )
            continue
        strict_ok, strict_checks = _strict_solution_ok(solution)
        row["strict_ok"] = bool(strict_ok)
        row["strict_checks"] = strict_checks
        solutions[config] = solution
        slices = getattr(model, "_extension_slices", {}) or {}
        dense = p16a._dense_extension_metrics(model, solution) if slices else {}
        audit = _dense_conservation_audit(model, solution, dense_extension=dense or None)
        rate_validity = _rate_validity_summary(model, solution.states)
        obs = _obs_from_summary(solution.summary, dense)
        row.update(
            {
                "n_periods": int(solution.n_periods),
                "wall_time_s": float(solution.wall_time_s),
                "last_iteration_max_log_state_change": solution.period_metrics.get("last_iteration_max_log_state_change"),
                "final_resolved_max_log_state_change": solution.period_metrics.get("final_resolved_max_log_state_change"),
                "max_closure_relative": solution.period_metrics.get("max_closure_relative"),
                "electron_particle_closure_relative": solution.period_metrics.get("electron_particle_closure_relative"),
                "argon_nuclei_closure_relative": solution.period_metrics.get("argon_nuclei_closure_relative"),
                "metal_nuclei_closure_relative": solution.period_metrics.get("metal_nuclei_closure_relative"),
                "electron_energy_closure_relative": solution.period_metrics.get("electron_energy_closure_relative"),
                "pulse_energy_imbalance_relative": solution.period_metrics.get("pulse_energy_imbalance_relative"),
                "resolved_period_retries": solution.period_metrics.get("resolved_period_retries"),
                "acceleration_periods_applied": solution.period_metrics.get("acceleration_periods_applied"),
                "acceleration_fallbacks": solution.period_metrics.get("acceleration_fallbacks"),
                "acceleration_resolved_retries": solution.period_metrics.get("acceleration_resolved_retries"),
                "acceleration_metrics": {
                    k: solution.period_metrics.get(k)
                    for k in (
                        "acceleration_mode",
                        "acceleration_history_depth",
                        "acceleration_damping",
                        "acceleration_start_period",
                        "acceleration_max_log_step",
                    )
                    if k in solution.period_metrics
                },
                **obs,
                "dense_extension": dense,
                "gas_ledger": dense.get("gas_ledger"),
                "conservation_audit": audit,
                "conservation_audit_ok": bool(_conservation_audit_ok(audit)),
                "rate_validity": rate_validity,
                "summary_metrics": p16a._jsonable(dict(solution.summary)),
            }
        )
        rows.append(row)
        _save_periodic_artifact(
            LOCAL_WP2_STATES,
            stem,
            model,
            solution,
            fingerprint_sha256=fingerprint,
        )
        print(
            f"[wp2] {config} converged n={solution.n_periods} elapsed={elapsed:.1f}s "
            f"final={row['final_resolved_max_log_state_change']:.2e} closure={row['max_closure_relative']:.2e} "
            f"strict={strict_ok} audit={row['conservation_audit_ok']} applied="
            f"{row.get('acceleration_periods_applied')}",
            flush=True,
        )
    comparisons = _comparisons_vs_base(rows)
    converged_rows = [r for r in rows if r["converged"]]
    failed_rows = [r for r in rows if not r["converged"]]
    per_item_configs = ("gas", "ar_star_pool", "ar_star_penning", "two_group")
    summary = {
        "case": {
            "element": "Cu",
            "reference": "Gudmundsson et al. 2022 Case I digitized voltage/current waveform (local source)",
            "geometry": "Gudmundsson 2022 Table 4 geometry assumptions (local benchmark manifest)",
            "pressure_Pa": 0.5,
            "current_scale": 1.0,
            "metal_level_model": "resolved_cu",
            "low_te_collision_model": "cross_section_extension",
            "published_fit_scope_claimed": False,
            "device_validation_eligible": False,
            "model_scope": (
                "Cu Case I reduced two-zone IRM with resolved Cu metastable states and low-Te cross-section "
                "extension; extension parameters are effective/uncalibrated and this is not a published-fit or "
                "device validation."
            ),
        },
        "config_order": list(WP2_CONFIG_ORDER),
        "strict_gate_definition": {
            "periodic_tolerance": PERIODIC_TOLERANCE,
            "closure_tolerance": CLOSURE_TOLERANCE,
            "rtol": CU_RTOL,
            "final_rtol": CU_FINAL_RTOL,
            "requires": [
                "converged",
                "final_resolved_max_log_state_change <= periodic_tolerance",
                "last_iteration_max_log_state_change <= periodic_tolerance",
                "max_closure_relative <= closure_tolerance",
                "pulse_energy_imbalance_relative <= closure_tolerance",
            ],
        },
        "rows": rows,
        "comparisons_vs_base": comparisons,
        "all_configs_converged": len(failed_rows) == 0,
        "all_configs_strict_ok": len(converged_rows) == len(rows)
        and all(bool(r.get("strict_ok")) for r in rows),
        "base_converged": bool(next((r for r in rows if r["config"] == "base"), {}).get("converged")),
        "per_item_converged": {
            cfg: bool(next((r for r in rows if r["config"] == cfg), {}).get("converged"))
            for cfg in per_item_configs
        },
        "full_coupled_converged": bool(next((r for r in rows if r["config"] == "all"), {}).get("converged")),
        "conservation_audit_ok": all(
            bool(r.get("conservation_audit_ok")) for r in converged_rows
        ),
        "gas_ledger_ok": all(
            _gas_ledger_ok(r.get("gas_ledger"))
            for r in converged_rows
            if r["config"] in ("gas", "all")
        )
        if any(r["config"] in ("gas", "all") and r["converged"] for r in rows)
        else False,
        "failure_diagnostics_complete": all(
            bool(r.get("attempts"))
            and bool(str(r.get("error", "")).strip())
            and r.get("strict_ok") is False
            for r in failed_rows
        ),
        "failures": [
            {
                "config": r["config"],
                "elapsed_s": r.get("elapsed_s"),
                "error": r.get("error"),
                "event": r.get("event"),
                "period_index": r.get("period_index"),
                "last_period_row": r.get("last_period_row"),
                "period_closure": r.get("period_closure"),
                "attempts": r.get("attempts"),
            }
            for r in failed_rows
        ],
        "extension_activity": {
            "gas_temperature_non_isothermal": any(
                r["converged"]
                and r["config"] in ("gas", "all")
                and (
                    abs(float(r.get("peak_gas_temperature_ir_K", 300.0)) - 300.0) > 1.0e-6
                    or abs(float(r.get("peak_gas_temperature_bulk_K", 300.0)) - 300.0) > 1.0e-6
                )
                for r in rows
            ),
            "ar_star_present": any(
                r["converged"] and float(r.get("peak_ar_star_density_ir_m3", 0.0)) > 0.0 for r in rows
            ),
            "penning_pool_zero_source": all(
                float(r.get("peak_penning_source_ir_m3_s", 0.0) or 0.0) == 0.0
                for r in rows
                if r["config"] == "ar_star_pool" and r["converged"]
            )
            if any(r["config"] == "ar_star_pool" and r["converged"] for r in rows)
            else False,
            "penning_active": any(
                r["converged"]
                and r["config"] in ("ar_star_penning", "all")
                and float(r.get("peak_penning_source_ir_m3_s", 0.0)) > 0.0
                for r in rows
            ),
            "two_group_hot_gt_cold": any(
                r["converged"]
                and r["config"] in ("two_group", "all")
                and float(r.get("max_hot_electron_temperature_ir_eV", 0.0))
                > float(r.get("min_cold_electron_temperature_ir_eV", 0.0))
                for r in rows
            ),
        },
        "rate_validity_by_config": {
            r["config"]: r.get("rate_validity") for r in rows if r.get("rate_validity") is not None
        },
        "device_validation_eligible": False,
        "published_fit_scope_claimed": False,
    }
    p16a._write_json(TABLES / "wp2_cu_case1_extended_ablation_summary.json", p16a._jsonable(summary))
    public_rows = []
    for row in rows:
        clean = {
            k: v
            for k, v in row.items()
            if k
            not in (
                "dense_extension",
                "summary_metrics",
                "conservation_audit",
                "gas_ledger",
                "rate_validity",
            )
        }
        clean["conservation_audit_ok"] = row.get("conservation_audit_ok")
        clean["gas_ledger_ok"] = (
            _gas_ledger_ok(row.get("gas_ledger")) if row.get("gas_ledger") is not None else None
        )
        public_rows.append(clean)
    p16a._write_csv(TABLES / "wp2_cu_case1_extended_ablation.csv", pd.DataFrame(public_rows))
    return rows, summary


def _group_rate_audit(model: HipimsIrmModel, solution: Any) -> dict[str, Any]:
    slices = getattr(model, "_extension_slices", {}) or {}
    hot_slice = slices.get("two_group_hot")
    if hot_slice is None:
        return {"two_group_active": False}
    factor = 2.0 / (3.0 * 1.602176634e-19)
    f_hot = float(model.params.two_group_hot_fraction)
    times = np.asarray(solution.time_s, dtype=float)
    states = np.asarray(solution.states, dtype=float)
    sample_rows: list[dict[str, Any]] = []
    max_rel = {"IR": 0.0, "bulk": 0.0}
    per_rate_max: dict[str, float] = {}
    te_min = {"hot_IR": float("inf"), "cold_IR": float("inf"), "hot_bulk": float("inf"), "cold_bulk": float("inf")}
    te_max = {k: -float("inf") for k in te_min}
    rate_names: set[str] = set()
    for idx in range(times.size):
        t = float(times[idx])
        y = states[idx]
        diag = model.diagnostics(t, y)
        n_e_ir = float(y[1] + y[3])
        n_e_b = float(y[6] + y[8])
        n_hot_ir = f_hot * n_e_ir
        n_hot_b = f_hot * n_e_b
        n_cold_ir = (1.0 - f_hot) * n_e_ir
        n_cold_b = (1.0 - f_hot) * n_e_b
        w_hot_ir = float(y[hot_slice.start])
        w_hot_b = float(y[hot_slice.start + 1])
        w_cold_ir = max(float(y[4]) - w_hot_ir, 0.0)
        w_cold_b = max(float(y[9]) - w_hot_b, 0.0)
        te_hot_ir = factor * w_hot_ir / max(n_hot_ir, 1.0e-300)
        te_hot_b = factor * w_hot_b / max(n_hot_b, 1.0e-300)
        te_cold_ir = factor * w_cold_ir / max(n_cold_ir, 1.0e-300)
        te_cold_b = factor * w_cold_b / max(n_cold_b, 1.0e-300)
        for key, value in (
            ("hot_IR", te_hot_ir),
            ("cold_IR", te_cold_ir),
            ("hot_bulk", te_hot_b),
            ("cold_bulk", te_cold_b),
        ):
            te_min[key] = min(te_min[key], float(value))
            te_max[key] = max(te_max[key], float(value))
        rates_ir = dict(diag.rate_coefficients_ir_m3_s)
        rates_b = dict(diag.rate_coefficients_bulk_m3_s)
        rate_names.update(rates_ir.keys())
        for zone, n_cold, n_hot, n_e, te_cold, te_hot, reported in (
            ("IR", n_cold_ir, n_hot_ir, n_e_ir, te_cold_ir, te_hot_ir, rates_ir),
            ("bulk", n_cold_b, n_hot_b, n_e_b, te_cold_b, te_hot_b, rates_b),
        ):
            for name, reported_value in reported.items():
                r_cold = float(model._rate_value(name, te_cold))
                r_hot = float(model._rate_value(name, te_hot))
                expected = (n_cold * r_cold + n_hot * r_hot) / max(n_e, 1.0e-300)
                rel = abs(float(reported_value) - expected) / max(abs(expected), 1.0e-300)
                max_rel[zone] = max(max_rel[zone], rel)
                per_rate_max[name] = max(per_rate_max.get(name, 0.0), rel)
        if idx in (0, int(np.argmax(y[1] + y[3])), times.size - 1):
            sample_rows.append(
                {
                    "time_s": t,
                    "te_cold_ir_eV": te_cold_ir,
                    "te_hot_ir_eV": te_hot_ir,
                    "te_cold_bulk_eV": te_cold_b,
                    "te_hot_bulk_eV": te_hot_b,
                    "ar_ionization_rate_ir_m3_s": float(rates_ir.get("ar_ionization", 0.0)),
                    "ar_ionization_rate_bulk_m3_s": float(rates_b.get("ar_ionization", 0.0)),
                    "metal_ionization_rate_ir_m3_s": float(rates_ir.get("metal_ionization", 0.0)),
                }
            )
    return {
        "two_group_active": True,
        "two_group_hot_fraction": f_hot,
        "rate_names_checked": sorted(rate_names),
        "max_group_weighted_rate_relative_error_IR": float(max_rel["IR"]),
        "max_group_weighted_rate_relative_error_bulk": float(max_rel["bulk"]),
        "max_relative_error_by_rate": per_rate_max,
        "temperature_ranges_eV": {
            key: [float(te_min[key]), float(te_max[key])] for key in sorted(te_min)
        },
        "sample_rows": sample_rows,
        "identity_ok": bool(max(max_rel.values()) <= 1.0e-10),
        "formula": "k_group(zone) = (n_cold*k(Te_cold) + n_hot*k(Te_hot)) / n_e with fixed density fractions",
    }


def _sensitivity_audit(assets: Mapping[str, Any]) -> dict[str, Any]:
    model = p16a._build_al_anchor_model(assets, flags=WP1_CONFIG_FLAGS["all"])
    solution = _load_periodic_solution(LOCAL_WP1_STATES, "wp1_all_periodic", model, reconstruct_dense=False)
    start = np.asarray(solution.initial_state, dtype=float)
    period = float(model.waveform.period_s)
    sample_times = np.linspace(0.0, period, 61)
    settings = (
        ("BDF", 1.0e-4),
        ("BDF", 1.0e-5),
        ("BDF", 1.0e-6),
        ("BDF", 1.0e-7),
        ("Radau", 1.0e-5),
        ("Radau", 1.0e-6),
    )
    reference_label = "BDF_rtol_1e-8_reference"
    ref_started = time.perf_counter()
    with warnings.catch_warnings(record=True) as ref_warning_records:
        warnings.simplefilter("always")
        ref_states, _, ref_nfev, _, _ = _integrate_one_period(
            model,
            start,
            rtol=1.0e-8,
            t_eval=sample_times,
            method="BDF",
            dense_output=False,
        )
    ref_elapsed = time.perf_counter() - ref_started
    ref_end = np.asarray(ref_states[-1], dtype=float)
    ref_drift = float(model.log_state_change(start, ref_end))
    ref_warning_records = list(ref_warning_records)
    rows: list[dict[str, Any]] = []
    for method, rtol in settings:
        started = time.perf_counter()
        with warnings.catch_warnings(record=True) as warning_records:
            warnings.simplefilter("always")
            try:
                states, _, nfev, message, _ = _integrate_one_period(
                    model,
                    start,
                    rtol=float(rtol),
                    t_eval=sample_times,
                    method=method,
                    dense_output=False,
                )
            except Exception as exc:  # noqa: BLE001
                warning_records = list(warning_records)
                rows.append(
                    {
                        "setting": f"{method}_rtol_{rtol:.0e}",
                        "method": method,
                        "rtol": float(rtol),
                        "status": "failed",
                        "elapsed_s": float(time.perf_counter() - started),
                        "nfev": None,
                        "end_state_max_log_change_vs_reference": None,
                        "single_period_state_drift": None,
                        "message": p16a._sanitize_text(str(exc))[:400],
                        "runtime_warning_count": len(warning_records),
                        "runtime_warnings": sorted(
                            {p16a._sanitize_text(str(w.message))[:240] for w in warning_records}
                        )[:5],
                        "sensitivity_exploration_only": True,
                    }
                )
                continue
        ended = time.perf_counter()
        warning_records = list(warning_records)
        end = np.asarray(states[-1], dtype=float)
        rows.append(
            {
                "setting": f"{method}_rtol_{rtol:.0e}",
                "method": method,
                "rtol": float(rtol),
                "status": "completed",
                "elapsed_s": float(ended - started),
                "nfev": int(nfev),
                "end_state_max_log_change_vs_reference": float(model.log_state_change(ref_end, end)),
                "single_period_state_drift": float(model.log_state_change(start, end)),
                "message": str(message),
                "runtime_warning_count": len(warning_records),
                "runtime_warnings": sorted(
                    {p16a._sanitize_text(str(w.message))[:240] for w in warning_records}
                )[:5],
                "sensitivity_exploration_only": True,
            }
        )
    periodic_grid_rows: list[dict[str, Any]] = []
    for outputs in (31, 61):
        sol, attempts, _, elapsed = _solve_policy(
            model,
            start,
            budgets=(20,),
            periodic_tolerance=PERIODIC_TOLERANCE,
            closure_tolerance=CLOSURE_TOLERANCE,
            rtol=1.0e-6,
            final_rtol=1.0e-6,
            outputs_per_period=int(outputs),
            method="BDF",
            acceleration="none",
        )
        row = {
            "outputs_per_period": int(outputs),
            "converged": sol is not None,
            "elapsed_s": float(elapsed),
            "n_periods": None if sol is None else int(sol.n_periods),
            "final_resolved_max_log_state_change": (
                None if sol is None else sol.period_metrics.get("final_resolved_max_log_state_change")
            ),
            "attempts": attempts,
            "sensitivity_exploration_only": True,
        }
        if sol is not None:
            row["final_state"] = np.asarray(sol.final_state, dtype=float)
        periodic_grid_rows.append(row)
    grid_comparison: dict[str, Any] = {}
    if all(bool(r["converged"]) for r in periodic_grid_rows):
        grid_comparison = {
            "both_converged": True,
            "final_state_max_log_change_31_vs_61": float(
                model.log_state_change(periodic_grid_rows[0]["final_state"], periodic_grid_rows[1]["final_state"])
            ),
            "n_periods_31": periodic_grid_rows[0]["n_periods"],
            "n_periods_61": periodic_grid_rows[1]["n_periods"],
        }
    else:
        grid_comparison = {"both_converged": False}
    for row in periodic_grid_rows:
        row.pop("final_state", None)
    return {
        "model": "Al anchor all-extension converged final period",
        "reference": {
            "label": reference_label,
            "method": "BDF",
            "rtol": 1.0e-8,
            "elapsed_s": float(ref_elapsed),
            "nfev": int(ref_nfev),
            "single_period_state_drift": ref_drift,
            "runtime_warning_count": len(ref_warning_records),
            "runtime_warnings": sorted(
                {p16a._sanitize_text(str(w.message))[:240] for w in ref_warning_records}
            )[:5],
        },
        "sensitivity_exploration_note": SENSITIVITY_EXPLORATION_NOTE,
        "rows": rows,
        "periodic_output_grid_rows": periodic_grid_rows,
        "periodic_output_grid_comparison": grid_comparison,
        "all_settings_completed": all(r["status"] == "completed" for r in rows),
        "all_finite": all(
            r["status"] == "completed"
            and _finite(r["end_state_max_log_change_vs_reference"])
            and _finite(r["single_period_state_drift"])
            for r in rows
        ),
    }


def _run_wp3(assets: Mapping[str, Any]) -> dict[str, Any]:
    wp3_two_group = p16a._wp3_two_group_checks()
    p16a._write_json(TABLES / "wp3_two_group_boundary_and_feedback.json", p16a._jsonable(wp3_two_group))

    dense_audits: dict[str, Any] = {}
    group_rate_audits: dict[str, Any] = {}
    rate_validity: dict[str, Any] = {}
    loaded: dict[str, tuple[HipimsIrmModel, Any]] = {}

    def load_case(
        label: str,
        model: HipimsIrmModel,
        directory: Path,
        stem: str,
        *,
        allow_missing_reason: str | None = None,
    ) -> None:
        try:
            solution = _load_periodic_solution(directory, stem, model, reconstruct_dense=True)
        except Exception as exc:  # noqa: BLE001
            error_text = p16a._sanitize_text(str(exc))[:400]
            if allow_missing_reason is not None:
                dense_audits[label] = {
                    "skipped": True,
                    "skip_reason": allow_missing_reason,
                    "load_error": error_text,
                    "strict_ok": None,
                    "conservation_audit_ok": None,
                }
            else:
                dense_audits[label] = {"skipped": False, "error": error_text}
            return
        ok, checks = _strict_solution_ok(solution)
        dense_extension = p16a._dense_extension_metrics(model, solution)
        audit = _dense_conservation_audit(model, solution, dense_extension=dense_extension)
        audit["strict_ok"] = bool(ok)
        audit["strict_checks"] = checks
        audit["conservation_audit_ok"] = bool(_conservation_audit_ok(audit))
        dense_audits[label] = audit
        group_rate_audits[label] = _group_rate_audit(model, solution)
        rate_validity[label] = _rate_validity_summary(model, solution.states)
        loaded[label] = (model, solution)

    al_all_model = p16a._build_al_anchor_model(assets, flags=WP1_CONFIG_FLAGS["all"])
    load_case("al_wp1_all", al_all_model, LOCAL_WP1_STATES, "wp1_all_periodic")
    if "al_wp1_all" not in loaded:
        al_gas_star = p16a._build_al_anchor_model(assets, flags=WP1_CONFIG_FLAGS["gas_ar_star"])
        load_case("al_wp1_gas_ar_star", al_gas_star, LOCAL_WP1_STATES, "wp1_gas_ar_star_periodic")
    for config in ("all", "gas", "two_group", "base"):
        model = _build_cu_case1_config_model(assets, config)
        load_case(
            f"cu_wp2_{config}",
            model,
            LOCAL_WP2_STATES,
            f"wp2_{config}_periodic",
            allow_missing_reason=(
                "Cu Case I two_group did not converge under the strict final-resolved gate; "
                "no strict periodic artifact exists and its failure diagnosis is retained in WP2."
                if config == "two_group"
                else None
            ),
        )

    wp1_summary_path = TABLES / "wp1_strict_six_config_summary.json"
    if wp1_summary_path.is_file():
        summary = json.loads(wp1_summary_path.read_text(encoding="utf-8"))
        for row in summary.get("rows", []):
            if row.get("rate_validity") is not None:
                rate_validity[f"al_wp1_{row['config']}"] = row["rate_validity"]
    wp2_summary_path = TABLES / "wp2_cu_case1_extended_ablation_summary.json"
    if wp2_summary_path.is_file():
        summary = json.loads(wp2_summary_path.read_text(encoding="utf-8"))
        for row in summary.get("rows", []):
            if row.get("rate_validity") is not None:
                rate_validity[f"cu_wp2_{row['config']}"] = row["rate_validity"]

    try:
        sensitivity = _sensitivity_audit(assets)
    except Exception as exc:  # noqa: BLE001
        sensitivity = {"error": p16a._sanitize_text(str(exc))[:600], "all_settings_completed": False, "all_finite": False}
    p16a._write_json(TABLES / "wp3_sensitivity_summary.json", p16a._jsonable(sensitivity))
    if sensitivity.get("rows"):
        p16a._write_csv(TABLES / "wp3_sensitivity.csv", pd.DataFrame(sensitivity["rows"]))
    if sensitivity.get("periodic_output_grid_rows"):
        p16a._write_csv(
            TABLES / "wp3_periodic_output_grid_sensitivity.csv",
            pd.DataFrame(sensitivity["periodic_output_grid_rows"]),
        )

    rate_audit_summary = {
        "two_group_formula": "density-weighted group rates; hot/cold boundaries strictly positive and closed",
        "synthetic_boundary_and_network_checks": wp3_two_group,
        "group_rate_audits": group_rate_audits,
        "dense_conservation_audits": dense_audits,
        "rate_validity_by_case": rate_validity,
        "energy_exchange_and_gaps": {
            "hot_cold_exchange": "q_hc transfers energy between hot and cold groups in each zone with zero electron particle creation",
            "interzone_hot_exchange": "volume-weighted p_ex_hot_ir + p_ex_hot_b cancels to roundoff",
            "ar_star_annihilation_energy_limitation": (
                "Ar* quenching, wall loss and Penning collisions remove Ar* without returning its stored excitation "
                "energy to the electron gas; stepwise ionization extra energy is governed by "
                "ar_star_stepwise_extra_energy_eV (default 0.0); recorded explicitly as model limitation."
            ),
            "penning_particle_energy_limitation": (
                "Penning ionization adds an electron/ion pair but injects no electron kinetic energy in the current model."
            ),
        },
        "device_validation_eligible": False,
        "published_fit_scope_claimed": False,
    }
    p16a._write_json(TABLES / "wp3_group_rate_conservation_audit.json", p16a._jsonable(rate_audit_summary))
    if group_rate_audits:
        sample_rows = []
        for label, audit in group_rate_audits.items():
            if not audit.get("two_group_active"):
                continue
            for row in audit.get("sample_rows", []):
                sample_rows.append({"case": label, **row})
        if sample_rows:
            p16a._write_csv(TABLES / "wp3_group_rate_samples.csv", pd.DataFrame(sample_rows))
    audited_dense = {
        label: audit for label, audit in dense_audits.items() if not audit.get("skipped")
    }
    skipped_dense = {
        label: audit.get("skip_reason")
        for label, audit in dense_audits.items()
        if audit.get("skipped")
    }
    result = {
        "two_group_ok": bool(wp3_two_group.get("ok")),
        "rate_audit": rate_audit_summary,
        "sensitivity": sensitivity,
        "group_rate_identity_ok": all(
            bool(a.get("identity_ok")) for a in group_rate_audits.values() if a.get("two_group_active")
        )
        if any(a.get("two_group_active") for a in group_rate_audits.values())
        else False,
        "dense_audits_ok": bool(audited_dense)
        and all(bool(a.get("conservation_audit_ok")) for a in audited_dense.values()),
        "skipped_dense_audit_cases": skipped_dense,
        "rate_validity_present": bool(rate_validity)
        and all(isinstance(v, Mapping) and v.get("published_fit_scope_claimed") is False for v in rate_validity.values()),
        "device_validation_eligible": False,
    }
    p16a._write_json(TABLES / "wp3_summary.json", p16a._jsonable(result))
    return result


def _strict_json_file(path: Path) -> bool:
    raw = path.read_text(encoding="utf-8")

    def reject(token: str) -> Any:
        raise ValueError(f"non-standard JSON token {token}")

    try:
        json.loads(raw, parse_constant=reject)
    except ValueError:
        return False
    return True


def _validate_exported_state(state: Any, *, element: str) -> dict[str, Any]:
    summary = state.summary()
    species_ids = set(state.species_ids)
    expected_species = {"Ar", "Ar+", "Ar*", element, f"{element}+"}
    gas_fields_present = (
        state.gas_density_m3 is not None
        and state.gas_internal_energy_density_J_m3 is not None
    )
    gas_pressure_closure_relative = None
    gas_internal_closure_relative = None
    if state.gas_density_m3 is not None:
        expected_p = state.gas_density_m3 * KB_J_PER_K * state.gas_temperature_K
        gas_pressure_closure_relative = float(
            np.max(np.abs(state.gas_pressure_Pa - expected_p) / np.maximum(np.abs(expected_p), 1.0e-30))
        )
        expected_u = 1.5 * state.gas_density_m3 * KB_J_PER_K * state.gas_temperature_K
        gas_internal_closure_relative = float(
            np.max(
                np.abs(state.gas_internal_energy_density_J_m3 - expected_u)
                / np.maximum(np.abs(expected_u), 1.0e-30)
            )
        )
    groups = state.electron_groups
    groups_closure = None
    groups_energy_closure = None
    if groups is not None:
        cold = np.asarray(groups["cold_density_m3"], dtype=float)
        hot = np.asarray(groups["hot_density_m3"], dtype=float)
        total = np.asarray(state.electron_density_m3, dtype=float)
        groups_closure = float(np.max(np.abs((cold + hot) - total) / np.maximum(np.abs(total), 1.0e-30)))
        if "hot_energy_density_J_m3" in groups and "cold_energy_density_J_m3" in groups:
            h_e = np.asarray(groups["hot_energy_density_J_m3"], dtype=float)
            c_e = np.asarray(groups["cold_energy_density_J_m3"], dtype=float)
            if state.mean_electron_energy_eV is not None:
                total_energy = (
                    np.asarray(state.mean_electron_energy_eV, dtype=float)
                    * total
                    * 1.602176634e-19
                )
                groups_energy_closure = float(
                    np.max(
                        np.abs((h_e + c_e) - total_energy)
                        / np.maximum(np.abs(total_energy), 1.0e-30)
                    )
                )
    species_totals = state.species_totals_m3
    required_totals = (
        "Ar_total_neutral",
        "Ar_total_ion",
        "Ar_total",
        f"{element}_total_neutral",
        f"{element}_total_ion",
        "metal_total_neutral",
        "metal_total_ion",
    )
    totals_present = all(key in species_totals for key in required_totals)
    levels = state.level_populations_m3 or {}
    level_checks: dict[str, Any] = {
        "species_with_levels": sorted(levels.keys()),
        "ar_star_not_mapped_to_levels": "Ar*" not in levels,
    }
    if element == "Cu" and "Cu" in levels:
        cu_levels = levels["Cu"]
        level_checks["cu_level_keys"] = sorted(cu_levels.keys())
        canonical_cu = np.asarray(state.species_densities_m3["Cu"], dtype=float)
        if "2S1_2_ground" in cu_levels:
            ground = np.asarray(cu_levels["2S1_2_ground"], dtype=float)
            level_checks["cu_canonical_species_is_ground_level"] = bool(
                np.allclose(ground, canonical_cu, rtol=0.0, atol=1.0e-30)
            )
        if totals_present:
            total_level_sum = np.zeros_like(canonical_cu)
            for arr in cu_levels.values():
                total_level_sum = total_level_sum + np.asarray(arr, dtype=float)
            total_cu = np.asarray(species_totals["Cu_total_neutral"], dtype=float)
            level_checks["level_sum_equals_species_totals_cu_neutral"] = bool(
                np.allclose(total_level_sum, total_cu, rtol=1.0e-9, atol=1.0e-30)
            )
    elif element == "Al":
        level_checks["al_levels_unavailable_in_lumped_model"] = True
    applicability = state.applicability or {}
    credibility_flags = {
        "device_validation_eligible": applicability.get("device_validation_eligible"),
        "published_fit_scope_claimed": applicability.get("credible_for_full_period_published_fit_scope"),
        "physical_validation_status": (applicability.get("physical_validation") or {}).get("status"),
    }
    provenance = state.provenance or {}
    extension_export = provenance.get("integrated_extension_state_export") or {}
    checks = {
        "schema_version_0_2_0": str(state.schema_version) == "0.2.0",
        "canonical_species_unified": expected_species.issubset(species_ids),
        "gas_fields_present": bool(gas_fields_present),
        "gas_pressure_closure_ok": (
            gas_pressure_closure_relative is not None and gas_pressure_closure_relative <= 1.0e-6
        ),
        "gas_internal_energy_closure_ok": (
            gas_internal_closure_relative is not None and gas_internal_closure_relative <= 1.0e-6
        ),
        "electron_groups_present": groups is not None and groups.get("model") == "two_group_effective",
        "electron_groups_density_closure_ok": groups_closure is not None and groups_closure <= 1.0e-6,
        "electron_groups_energy_closure_ok": groups_energy_closure is not None and groups_energy_closure <= 1.0e-6,
        "species_totals_present": bool(totals_present),
        "level_populations_absent_for_Ar_star": bool(level_checks.get("ar_star_not_mapped_to_levels")),
        "credibility_device_validation_false": credibility_flags["device_validation_eligible"] is False,
        "credibility_published_fit_claim_false": credibility_flags["published_fit_scope_claimed"] is False,
        "physical_validation_not_claimed": credibility_flags["physical_validation_status"] == "not_validated",
        "extension_export_flag_consistent": bool(extension_export.get("extension_enabled")) is True
        and (extension_export.get("dynamic_neutral_gas") is not None)
        and (extension_export.get("ar_star_effective_pool") is not None)
        and (extension_export.get("two_group_electrons") is not None),
    }
    if element == "Cu":
        checks["cu_four_levels_present"] = set(level_checks.get("cu_level_keys", [])) == {
            "2S1_2_ground",
            "2D3_2",
            "2D5_2",
            "2P",
        }
        checks["cu_canonical_ground_consistent"] = bool(level_checks.get("cu_canonical_species_is_ground_level"))
        checks["cu_level_sum_matches_total"] = bool(level_checks.get("level_sum_equals_species_totals_cu_neutral"))
    return {
        "ok": all(bool(v) for v in checks.values()),
        "checks": checks,
        "summary": summary,
        "gas_pressure_closure_relative": gas_pressure_closure_relative,
        "gas_internal_energy_closure_relative": gas_internal_closure_relative,
        "electron_groups_density_closure_relative": groups_closure,
        "electron_groups_energy_closure_relative": groups_energy_closure,
        "level_checks": level_checks,
        "credibility_flags": credibility_flags,
        "extension_export": p16a._jsonable(extension_export),
    }


def _run_wp4(assets: Mapping[str, Any]) -> dict[str, Any]:
    states_dir = OUT / "states"
    states_dir.mkdir(parents=True, exist_ok=True)
    results: dict[str, Any] = {
        "schema_version_expected": "0.2.0",
        "primary_case": "cu_case1_periodic_all",
        "states": {},
        "device_validation_eligible": False,
    }
    specs = [
        ("cu_case1_periodic_all", "Cu", _build_cu_case1_config_model(assets, "all"), LOCAL_WP2_STATES, "wp2_all_periodic"),
        ("al_anchor_periodic_all", "Al", p16a._build_al_anchor_model(assets, flags=WP1_CONFIG_FLAGS["all"]), LOCAL_WP1_STATES, "wp1_all_periodic"),
    ]
    for state_key, element, model, directory, stem in specs:
        entry: dict[str, Any] = {"element": element, "source_artifact": p16a._rel(directory / f"{stem}.npz")}
        try:
            solution = _load_periodic_solution(directory, stem, model, reconstruct_dense=False)
            strict_ok, strict_checks = _strict_solution_ok(solution)
            entry["strict_ok"] = bool(strict_ok)
            entry["strict_checks"] = strict_checks
            if not strict_ok:
                entry["error"] = "source periodic solution does not satisfy strict convergence gate"
                results["states"][state_key] = entry
                continue
            state = hipims_periodic_to_plasma_state(
                model,
                solution,
                mode="B",
                state_id=f"phase16c-{state_key}",
                uncertainty={},
                applicability={
                    "phase16c_standardized_state": True,
                    "device_validation_eligible": False,
                    "physical_validation_status": "not_validated",
                },
                provenance_extra={
                    "phase16c_wp4": {
                        "standardized_schema": "PlasmaState v0.2",
                        "source_config": "all",
                        "source_strict_gate": strict_checks,
                        "consumer_repository": "ArSpecTwin/B-line",
                        "runtime_dependency_on_arspec": False,
                    }
                },
            )
            state.validate()
            target = states_dir / state_key / "plasma_state"
            saved_path = save_plasma_state(state, target)
            manifest_path = saved_path if str(saved_path).endswith(".json") else saved_path.with_suffix(".json")
            manifest_sha = p16a._sha256(manifest_path)
            arrays_path = manifest_path.with_suffix(".npz")
            loaded = load_plasma_state(manifest_path)
            validation = _validate_exported_state(loaded, element=element)
            strict_json_ok = _strict_json_file(manifest_path)
            roundtrip_ok = bool(
                np.allclose(loaded.electron_density_m3, state.electron_density_m3, rtol=0.0, atol=0.0)
                and np.allclose(loaded.gas_temperature_K, state.gas_temperature_K, rtol=0.0, atol=0.0)
                and np.allclose(
                    loaded.species_densities_m3["Cu"] if element == "Cu" else loaded.species_densities_m3["Al"],
                    state.species_densities_m3["Cu"] if element == "Cu" else state.species_densities_m3["Al"],
                    rtol=0.0,
                    atol=0.0,
                )
            )
            entry.update(
                {
                    "delivered": True,
                    "manifest_path": p16a._rel(manifest_path),
                    "arrays_path": p16a._rel(arrays_path),
                    "manifest_sha256": manifest_sha,
                    "arrays_sha256": p16a._sha256(arrays_path),
                    "strict_json_ok": bool(strict_json_ok),
                    "roundtrip_ok": bool(roundtrip_ok),
                    "validation": validation,
                    "delivery_ok": bool(
                        validation["ok"] and strict_json_ok and roundtrip_ok and strict_ok
                    ),
                }
            )
            print(
                f"[wp4] {state_key} delivered={entry['delivery_ok']} schema={loaded.schema_version} "
                f"manifest={manifest_path.name} bytes={manifest_path.stat().st_size}",
                flush=True,
            )
        except Exception as exc:  # noqa: BLE001
            entry["delivered"] = False
            entry["error"] = p16a._sanitize_text(str(exc))[:600]
            entry["delivery_ok"] = False
            print(f"[wp4] {state_key} FAILED error={entry['error'][:200]}", flush=True)
        results["states"][state_key] = entry
    results["primary_state_delivered"] = bool(
        results["states"].get("cu_case1_periodic_all", {}).get("delivery_ok")
    )
    results["all_delivered_states_ok"] = bool(results["states"]) and all(
        entry.get("delivery_ok") for entry in results["states"].values() if entry.get("delivered")
    )
    results["ok"] = bool(results["primary_state_delivered"])
    p16a._write_json(TABLES / "wp4_standardized_state_summary.json", p16a._jsonable(results))
    return results


def _state_grid_max_log_change(model: HipimsIrmModel, left: np.ndarray, right: np.ndarray) -> float:
    a = np.asarray(left, dtype=float)
    b = np.asarray(right, dtype=float)
    if a.shape != b.shape:
        return float("nan")
    return float(max(model.log_state_change(a[i], b[i]) for i in range(a.shape[0])))


def _observable_comparison(
    left: Mapping[str, Any], right: Mapping[str, Any]
) -> tuple[dict[str, Any], float]:
    rows: dict[str, Any] = {}
    max_rel = 0.0
    for key in sorted(set(left.keys()) & set(right.keys())):
        lv, rv = left.get(key), right.get(key)
        if not (_finite(lv) and _finite(rv)):
            continue
        lvf, rvf = float(lv), float(rv)
        denom = max(abs(lvf), 1.0e-30)
        if abs(lvf) <= 1.0e-12 and abs(rvf) <= 1.0e-12:
            rel = 0.0
        else:
            rel = abs(rvf - lvf) / denom
        max_rel = max(max_rel, rel)
        rows[key] = {
            "left": lvf,
            "right": rvf,
            "relative_difference": float(rel),
        }
    return rows, float(max_rel)


def _wp5_refinement_fingerprint(gas_model: HipimsIrmModel) -> str:
    return _model_fingerprint(
        gas_model,
        "phase16c_wp5_al_gas_unaccelerated_refined",
        {
            "config": "gas",
            "acceleration": "none",
            "source_stem": "wp1_gas_periodic",
            "refinement_periods": WP5_UNACCELERATED_REFINEMENT_PERIODS,
            "refinement_chunk_periods": WP5_UNACCELERATED_REFINEMENT_CHUNK_PERIODS,
            "refinement_iteration_tolerance": WP5_REFINEMENT_ITERATION_TOLERANCE,
            "final_periodic_tolerance": PERIODIC_TOLERANCE,
            "closure_tolerance": CLOSURE_TOLERANCE,
            "rtol": RTOL,
            "final_rtol": FINAL_RTOL,
        },
    )


def _wp5_refine_unaccelerated_al_gas(
    gas_model: HipimsIrmModel,
    source_solution: Any,
    *,
    source_stem: str,
) -> tuple[Any, dict[str, Any]]:
    directory = LOCAL_PHASE16C / "wp5_states"
    directory.mkdir(parents=True, exist_ok=True)
    stem = "wp5_al_gas_unaccelerated_refined_periodic"
    fingerprint = _wp5_refinement_fingerprint(gas_model)
    info_path = directory / "wp5_al_gas_unaccelerated_refined_info.json"
    cached = _cached_periodic_solution(
        directory,
        stem,
        gas_model,
        fingerprint,
        require_strict=True,
        expected_rtol=RTOL,
        expected_final_rtol=FINAL_RTOL,
    )
    if cached is not None:
        info = {}
        if info_path.is_file():
            try:
                loaded = json.loads(info_path.read_text(encoding="utf-8"))
                if loaded.get("fingerprint_sha256") == fingerprint:
                    info = loaded
            except Exception:  # noqa: BLE001
                info = {}
        info.setdefault("cached_artifact_reused", True)
        return cached, info

    total_periods = int(WP5_UNACCELERATED_REFINEMENT_PERIODS)
    chunk_periods = int(WP5_UNACCELERATED_REFINEMENT_CHUNK_PERIODS)
    checkpoint_path = directory / "wp5_al_gas_unaccelerated_refinement_checkpoint.json"
    state = np.asarray(source_solution.final_state, dtype=float).copy()
    periods_completed = 0
    chunks: list[dict[str, Any]] = []
    refinement_wall = 0.0
    if checkpoint_path.is_file():
        try:
            checkpoint = json.loads(checkpoint_path.read_text(encoding="utf-8"))
            if (
                checkpoint.get("fingerprint_sha256") == fingerprint
                and int(checkpoint.get("periods_completed", 0)) >= 0
            ):
                candidate_state = np.asarray(checkpoint.get("state"), dtype=float)
                if candidate_state.size == gas_model.state_size and np.all(
                    np.isfinite(candidate_state)
                ):
                    state = candidate_state
                    periods_completed = int(checkpoint["periods_completed"])
                    chunks = list(checkpoint.get("chunks", []))
                    refinement_wall = float(checkpoint.get("refinement_wall_time_s", 0.0))
                    print(
                        f"[wp5] resuming unaccelerated refinement at {periods_completed}/{total_periods} periods",
                        flush=True,
                    )
        except Exception:  # noqa: BLE001
            state = np.asarray(source_solution.final_state, dtype=float).copy()
            periods_completed = 0
            chunks = []
            refinement_wall = 0.0

    while periods_completed < total_periods:
        chunk = min(chunk_periods, total_periods - periods_completed)
        started = time.perf_counter()
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            try:
                unexpected = solve_periodic_hipims(
                    gas_model,
                    initial_state=state,
                    periodic_tolerance=WP5_REFINEMENT_ITERATION_TOLERANCE,
                    closure_tolerance=CLOSURE_TOLERANCE,
                    max_periods=chunk,
                    rtol=RTOL,
                    final_rtol=FINAL_RTOL,
                    outputs_per_period=OUTPUTS_PER_PERIOD,
                    method="BDF",
                    acceleration="none",
                )
            except HipimsPeriodicSolveError as exc:
                unexpected = None
                if getattr(exc, "event", None) is not None:
                    raise RuntimeError(
                        f"unaccelerated refinement failed with event {exc.event}: {exc}"
                    ) from exc
                rows = list(getattr(exc, "period_rows", []) or [])
                last_state = getattr(exc, "last_state", None)
                if last_state is None:
                    raise RuntimeError(
                        "unaccelerated refinement did not report a last_state"
                    ) from exc
                if len(rows) != chunk:
                    raise RuntimeError(
                        f"unaccelerated refinement chunk stopped after {len(rows)} rows, expected {chunk}: {exc}"
                    ) from exc
                state = np.asarray(last_state, dtype=float)
                if state.size != gas_model.state_size or not np.all(np.isfinite(state)):
                    raise RuntimeError("unaccelerated refinement produced a non-finite state") from exc
                row_closure = [
                    float(row.get("max_closure_relative", float("nan"))) for row in rows
                ]
                chunk_row = {
                    "periods_completed": int(periods_completed + chunk),
                    "periods_in_chunk": int(chunk),
                    "elapsed_s": float(time.perf_counter() - started),
                    "last_period_max_log_state_change": float(rows[-1]["max_log_state_change"]),
                    "min_period_max_log_state_change": float(
                        min(float(row["max_log_state_change"]) for row in rows)
                    ),
                    "max_closure_relative_across_chunk": float(np.nanmax(row_closure)),
                    "all_chunk_closures_finite": bool(
                        all(math.isfinite(value) for value in row_closure)
                    ),
                    "closure_rows_within_tolerance": int(
                        sum(value <= CLOSURE_TOLERANCE for value in row_closure)
                    ),
                }
            else:
                if unexpected is not None:
                    raise RuntimeError(
                        "unaccelerated refinement unexpectedly converged at "
                        f"periodic_tolerance={WP5_REFINEMENT_ITERATION_TOLERANCE:g}"
                    )
                raise RuntimeError("unaccelerated refinement produced no result")
        refinement_wall += float(chunk_row["elapsed_s"])
        periods_completed += chunk
        chunks.append(chunk_row)
        p16a._write_json(
            checkpoint_path,
            {
                "fingerprint_sha256": fingerprint,
                "periods_completed": int(periods_completed),
                "state": [float(v) for v in state],
                "chunks": chunks,
                "refinement_wall_time_s": float(refinement_wall),
            },
        )
        print(
            f"[wp5] unaccelerated refinement {periods_completed}/{total_periods} "
            f"last_change={chunk_row['last_period_max_log_state_change']:.3e} "
            f"chunk_elapsed={chunk_row['elapsed_s']:.1f}s",
            flush=True,
        )

    refined, attempts, _, verify_elapsed = _solve_policy(
        gas_model,
        state,
        budgets=(10,),
        periodic_tolerance=PERIODIC_TOLERANCE,
        closure_tolerance=CLOSURE_TOLERANCE,
        rtol=RTOL,
        final_rtol=FINAL_RTOL,
        outputs_per_period=OUTPUTS_PER_PERIOD,
        method="BDF",
        acceleration="none",
    )
    if refined is None:
        raise RuntimeError(
            f"refined unaccelerated state failed strict periodic verification: {attempts}"
        )
    refined_strict, refined_checks = _strict_solution_ok(refined)
    if not refined_strict:
        raise RuntimeError(
            f"refined unaccelerated solution failed strict checks: {refined_checks}"
        )
    _save_periodic_artifact(
        directory,
        stem,
        gas_model,
        refined,
        fingerprint_sha256=fingerprint,
    )
    total_wall = float(source_solution.wall_time_s) + float(refinement_wall) + float(verify_elapsed)
    info = {
        "fingerprint_sha256": fingerprint,
        "cached_artifact_reused": False,
        "source_stem": source_stem,
        "source_n_periods": int(source_solution.n_periods),
        "source_wall_time_s": float(source_solution.wall_time_s),
        "source_final_resolved_max_log_state_change": source_solution.period_metrics.get(
            "final_resolved_max_log_state_change"
        ),
        "refinement_periods": int(total_periods),
        "refinement_chunk_periods": int(chunk_periods),
        "refinement_iteration_tolerance": float(WP5_REFINEMENT_ITERATION_TOLERANCE),
        "refinement_wall_time_s": float(refinement_wall),
        "chunks": chunks,
        "final_verification_periods": int(refined.n_periods),
        "final_verification_wall_time_s": float(verify_elapsed),
        "total_unaccelerated_periods": int(source_solution.n_periods) + int(total_periods) + int(refined.n_periods),
        "total_unaccelerated_wall_time_s": float(total_wall),
        "final_verification_periodic_tolerance": float(PERIODIC_TOLERANCE),
        "final_verification_final_resolved_max_log_state_change": refined.period_metrics.get(
            "final_resolved_max_log_state_change"
        ),
        "final_verification_max_closure_relative": refined.period_metrics.get(
            "max_closure_relative"
        ),
        "final_verification_strict_checks": refined_checks,
        "max_log_state_change_vs_source_final": float(
            gas_model.log_state_change(source_solution.final_state, refined.final_state)
        ),
        "note": (
            "Unaccelerated baseline continued with the production periodic map at periodic_tolerance="
            f"{WP5_REFINEMENT_ITERATION_TOLERANCE:g} for {total_periods} additional periods to pin the "
            "slow bulk-gas fixed point, then strictly re-verified with the standard periodic_tolerance="
            f"{PERIODIC_TOLERANCE:g} gate. This is required because a per-period residual of 1e-4 combined "
            "with slow-gas contraction near 0.995 leaves an ~1.9% fixed-point offset."
        ),
    }
    p16a._write_json(info_path, p16a._jsonable(info))
    checkpoint_path.unlink(missing_ok=True)
    return refined, info


def _run_wp5(assets: Mapping[str, Any]) -> dict[str, Any]:
    LOCAL_PHASE16C.mkdir(parents=True, exist_ok=True)
    result: dict[str, Any] = {
        "acceleration": {
            "mode": "anderson_gas",
            "subspace": "dynamic neutral gas internal energies in log coordinates only; fast states from actual integration",
            "default_solver_mode": "none",
        },
        "cases": {},
        "device_validation_eligible": False,
    }
    # Al gas full strict comparison: unaccelerated WP1 artifact vs fresh accelerated solve.
    try:
        base_model = p16a._build_al_anchor_model(assets, flags=WP1_CONFIG_FLAGS["base"])
        base_solution = _load_periodic_solution(LOCAL_WP1_STATES, "wp1_base_periodic", base_model, reconstruct_dense=False)
        gas_model = p16a._build_al_anchor_model(assets, flags=WP1_CONFIG_FLAGS["gas"])
        start_state = p16a._map_warm_state(gas_model, base_model, base_solution.final_state)
        gas_model.rhs(0.0, start_state)
        unaccel_wp1 = _load_periodic_solution(
            LOCAL_WP1_STATES, "wp1_gas_periodic", gas_model, reconstruct_dense=True
        )
        unaccel_wp1_strict, unaccel_wp1_checks = _strict_solution_ok(unaccel_wp1)
        print("[wp5] Al gas accelerated fresh solve start", flush=True)
        accel, attempts, _, elapsed = _solve_policy(
            gas_model,
            start_state,
            budgets=(40, 80),
            periodic_tolerance=PERIODIC_TOLERANCE,
            closure_tolerance=CLOSURE_TOLERANCE,
            rtol=RTOL,
            final_rtol=FINAL_RTOL,
            outputs_per_period=OUTPUTS_PER_PERIOD,
            method="BDF",
            acceleration="anderson_gas",
        )
        print("[wp5] Al gas unaccelerated fixed-point refinement start", flush=True)
        unaccel, refinement_info = _wp5_refine_unaccelerated_al_gas(
            gas_model,
            unaccel_wp1,
            source_stem="wp1_gas_periodic",
        )
        unaccel_strict, unaccel_checks = _strict_solution_ok(unaccel)
        wp1_history = unaccel_wp1.period_summaries
        slow_gas_diagnostic: dict[str, Any] = {}
        if "max_log_state_change" in wp1_history.columns and len(wp1_history) >= 10:
            history_values = np.asarray(wp1_history["max_log_state_change"], dtype=float)
            history_indices = np.arange(len(history_values), dtype=float)
            tail_mask = (
                (history_indices >= max(0.0, float(len(history_values) - 150)))
                & np.isfinite(history_values)
                & (history_values > 0.0)
            )
            if int(np.sum(tail_mask)) >= 5:
                slope = float(
                    np.polyfit(history_indices[tail_mask], np.log(history_values[tail_mask]), 1)[0]
                )
                rho = float(math.exp(slope)) if slope < 0.0 else float("nan")
                residual = float(
                    unaccel_wp1.period_metrics.get("final_resolved_max_log_state_change", float("nan"))
                )
                bound = (
                    float(residual / (1.0 - rho))
                    if math.isfinite(residual) and math.isfinite(rho) and 0.0 <= rho < 1.0
                    else float("nan")
                )
                slow_gas_diagnostic = {
                    "estimated_asymptotic_contraction_ratio": rho,
                    "tail_log_slope_per_period": slope,
                    "wp1_final_resolved_residual": residual,
                    "slow_mode_fixed_point_offset_bound": bound,
                    "interpretation": (
                        "At periodic_tolerance=1e-4 the unaccelerated WP1 artifact satisfies the strict "
                        "per-period gate while the slow bulk-gas mode is still ~1-2% from its fixed point; "
                        "the refined unaccelerated continuation pins that mode for the strict comparison."
                    ),
                }
        entry: dict[str, Any] = {
            "starting_state": "WP1 base final state mapped to gas model (identical to WP1 unaccelerated gas start)",
            "unaccelerated_original_wp1_strict": {
                "converged": unaccel_wp1 is not None,
                "strict_ok": bool(unaccel_wp1_strict),
                "strict_checks": unaccel_wp1_checks,
                "n_periods": int(unaccel_wp1.n_periods),
                "wall_time_s": float(unaccel_wp1.wall_time_s),
                "final_resolved_max_log_state_change": unaccel_wp1.period_metrics.get(
                    "final_resolved_max_log_state_change"
                ),
                "max_closure_relative": unaccel_wp1.period_metrics.get("max_closure_relative"),
                "source": "local Phase16C WP1 strict artifact at periodic_tolerance=1e-4",
            },
            "unaccelerated": {
                "converged": unaccel is not None,
                "strict_ok": bool(unaccel_strict),
                "strict_checks": unaccel_checks,
                "n_periods": int(
                    refinement_info.get(
                        "total_unaccelerated_periods",
                        int(unaccel_wp1.n_periods) + int(unaccel.n_periods),
                    )
                ),
                "wall_time_s": float(
                    refinement_info.get(
                        "total_unaccelerated_wall_time_s",
                        float(unaccel_wp1.wall_time_s) + float(unaccel.wall_time_s),
                    )
                ),
                "final_verification_n_periods": int(unaccel.n_periods),
                "final_verification_wall_time_s": float(unaccel.wall_time_s),
                "wp1_original_n_periods": int(unaccel_wp1.n_periods),
                "wp1_original_wall_time_s": float(unaccel_wp1.wall_time_s),
                "fixed_point_refinement": refinement_info,
                "final_resolved_max_log_state_change": unaccel.period_metrics.get(
                    "final_resolved_max_log_state_change"
                ),
                "max_closure_relative": unaccel.period_metrics.get("max_closure_relative"),
                "source": (
                    "local Phase16C WP1 strict artifact continued with the unaccelerated production map "
                    "to a pinned slow-gas fixed point and strictly re-verified at periodic_tolerance=1e-4"
                ),
            },
            "accelerated": {
                "converged": accel is not None,
                "attempts": attempts,
                "elapsed_s": float(elapsed),
            },
            "slow_gas_mode_diagnostic": slow_gas_diagnostic,
        }
        result["al_gas_slow_mode_diagnostic"] = slow_gas_diagnostic
        if accel is not None:
            accel_strict, accel_checks = _strict_solution_ok(accel)
            accel_npz = _save_periodic_artifact(
                LOCAL_PHASE16C / "wp5_states",
                "wp5_al_gas_accelerated_periodic",
                gas_model,
                accel,
                fingerprint_sha256=_model_fingerprint(
                    gas_model,
                    "phase16c_wp5_al_gas_accelerated",
                    {"acceleration": "anderson_gas", "config": "gas"},
                ),
            )
            unaccel_original_dense = p16a._dense_extension_metrics(gas_model, unaccel_wp1)
            unaccel_dense = p16a._dense_extension_metrics(gas_model, unaccel)
            accel_dense = p16a._dense_extension_metrics(gas_model, accel)
            unaccel_original_obs = _obs_from_summary(unaccel_wp1.summary, unaccel_original_dense)
            unaccel_obs = _obs_from_summary(unaccel.summary, unaccel_dense)
            accel_obs = _obs_from_summary(accel.summary, accel_dense)
            original_obs_cmp, original_obs_max_rel = _observable_comparison(
                unaccel_original_obs, accel_obs
            )
            original_final_diff = float(
                gas_model.log_state_change(unaccel_wp1.final_state, accel.final_state)
            )
            original_grid_diff = _state_grid_max_log_change(
                gas_model, unaccel_wp1.states, accel.states
            )
            entry["original_wp1_vs_accelerated"] = {
                "final_state_max_log_change": original_final_diff,
                "period_grid_max_log_change": original_grid_diff,
                "observable_comparison": original_obs_cmp,
                "max_observable_relative_difference": original_obs_max_rel,
                "state_within_tolerance": bool(
                    original_final_diff <= ACCEL_COMPARISON_STATE_TOLERANCE
                ),
                "observables_within_tolerance": bool(
                    original_obs_max_rel <= ACCEL_COMPARISON_OBS_TOLERANCE
                ),
                "interpretation": (
                    "Both solutions satisfy the production strict per-period gate, but the unaccelerated "
                    "WP1 artifact stopped at a slow-gas per-period residual near 1e-4 and therefore sits "
                    "on a different approximate slow-mode fixed point; this is a tolerance/contraction "
                    "diagnostic, not an acceleration error."
                ),
            }
            obs_cmp, obs_max_rel = _observable_comparison(unaccel_obs, accel_obs)
            final_diff = float(gas_model.log_state_change(unaccel.final_state, accel.final_state))
            grid_diff = _state_grid_max_log_change(gas_model, unaccel.states, accel.states)
            entry["accelerated"].update(
                {
                    "strict_ok": bool(accel_strict),
                    "strict_checks": accel_checks,
                    "n_periods": int(accel.n_periods),
                    "wall_time_s": float(accel.wall_time_s),
                    "final_resolved_max_log_state_change": accel.period_metrics.get("final_resolved_max_log_state_change"),
                    "max_closure_relative": accel.period_metrics.get("max_closure_relative"),
                    "acceleration_periods_applied": accel.period_metrics.get("acceleration_periods_applied"),
                    "acceleration_fallbacks": accel.period_metrics.get("acceleration_fallbacks"),
                    "acceleration_metrics": {
                        k: accel.period_metrics.get(k)
                        for k in (
                            "acceleration_mode",
                            "acceleration_history_depth",
                            "acceleration_damping",
                            "acceleration_start_period",
                            "acceleration_max_log_step",
                        )
                        if k in accel.period_metrics
                    },
                    "artifact": p16a._rel(accel_npz),
                }
            )
            entry["comparison"] = {
                "baseline": "unaccelerated solution refined to pinned slow-gas fixed point",
                "final_state_max_log_change": final_diff,
                "period_grid_max_log_change": grid_diff,
                "observable_comparison": obs_cmp,
                "max_observable_relative_difference": obs_max_rel,
                "period_reduction_factor": float(entry["unaccelerated"]["n_periods"])
                / max(float(accel.n_periods), 1.0),
                "wall_time_reduction_factor": float(entry["unaccelerated"]["wall_time_s"])
                / max(float(accel.wall_time_s), 1.0e-12),
                "state_within_tolerance": bool(final_diff <= ACCEL_COMPARISON_STATE_TOLERANCE),
                "observables_within_tolerance": bool(obs_max_rel <= ACCEL_COMPARISON_OBS_TOLERANCE),
            }
            entry["ok"] = bool(
                unaccel_strict
                and accel_strict
                and final_diff <= ACCEL_COMPARISON_STATE_TOLERANCE
                and obs_max_rel <= ACCEL_COMPARISON_OBS_TOLERANCE
            )
        else:
            entry["ok"] = False
        result["cases"]["al_gas"] = entry
        print(
            f"[wp5] al_gas ok={entry.get('ok')} n_unaccel={entry['unaccelerated']['n_periods']} "
            f"n_accel={entry.get('accelerated', {}).get('n_periods')} "
            f"final_diff={entry.get('comparison', {}).get('final_state_max_log_change')}",
            flush=True,
        )
    except Exception as exc:  # noqa: BLE001
        result["cases"]["al_gas"] = {"ok": False, "error": p16a._sanitize_text(str(exc))[:600]}
        print(f"[wp5] al_gas FAILED error={result['cases']['al_gas']['error'][:200]}", flush=True)

    # Cu gas: accelerated strict artifact vs limited-budget unaccelerated failure diagnostic.
    try:
        cu_base_model = _build_cu_case1_config_model(assets, "base")
        target_state = np.asarray(np.load(p16a.CASE1_TARGET_STATE), dtype=float)
        cu_gas_model = _build_cu_case1_config_model(assets, "gas")
        cu_start = p16a._map_warm_state(cu_gas_model, cu_base_model, target_state)
        cu_gas_model.rhs(0.0, cu_start)
        cu_accel = _load_periodic_solution(LOCAL_WP2_STATES, "wp2_gas_periodic", cu_gas_model, reconstruct_dense=False)
        cu_accel_strict, cu_accel_checks = _strict_solution_ok(cu_accel)
        cu_budget = 8
        print(f"[wp5] Cu gas unaccelerated diagnostic solve budget={cu_budget} periods", flush=True)
        cu_unaccel, cu_attempts, cu_last_state, cu_elapsed = _solve_policy(
            cu_gas_model,
            cu_start,
            budgets=(cu_budget,),
            periodic_tolerance=PERIODIC_TOLERANCE,
            closure_tolerance=CLOSURE_TOLERANCE,
            rtol=CU_RTOL,
            final_rtol=CU_FINAL_RTOL,
            outputs_per_period=OUTPUTS_PER_PERIOD,
            method="BDF",
            acceleration="none",
        )
        cu_entry: dict[str, Any] = {
            "starting_state": "Phase15 target state mapped to Cu gas model",
            "accelerated": {
                "converged": cu_accel is not None,
                "strict_ok": bool(cu_accel_strict),
                "strict_checks": cu_accel_checks,
                "n_periods": int(cu_accel.n_periods),
                "wall_time_s": float(cu_accel.wall_time_s),
                "final_resolved_max_log_state_change": cu_accel.period_metrics.get("final_resolved_max_log_state_change"),
                "max_closure_relative": cu_accel.period_metrics.get("max_closure_relative"),
                "acceleration_periods_applied": cu_accel.period_metrics.get("acceleration_periods_applied"),
                "acceleration_fallbacks": cu_accel.period_metrics.get("acceleration_fallbacks"),
                "source": "local Phase16C WP2 gas accelerated strict artifact",
            },
            "unaccelerated_limited_budget": {
                "budget_periods": cu_budget,
                "converged_within_budget": cu_unaccel is not None,
                "elapsed_s": float(cu_elapsed),
                "attempts": cu_attempts,
                "failure_diagnostic_only": cu_unaccel is None,
                "last_state_finite": bool(
                    cu_last_state is not None
                    and np.all(np.isfinite(np.asarray(cu_last_state, dtype=float)))
                ),
                "note": (
                    "Unaccelerated Cu gas requires a very long slow-gas relaxation sequence; the limited budget "
                    "is an explicit non-convergence diagnostic and is not used as a converged baseline."
                ),
            },
            "comparison_to_existing_solver": {
                "full_unaccelerated_periodic_fixed_point_available": False,
                "accelerated_matches_unaccelerated": None,
                "reason": (
                    "Full unaccelerated Cu gas periodic solve exceeds practical budget; strict fixed-point agreement "
                    "is established on the Al gas case where the complete unaccelerated solve exists."
                ),
            },
            "ok": bool(cu_accel_strict and cu_unaccel is None),
        }
        result["cases"]["cu_gas"] = cu_entry
        print(
            f"[wp5] cu_gas accel_strict={cu_accel_strict} n={cu_accel.n_periods} "
            f"unaccel_budget={cu_budget} conv={cu_unaccel is not None}",
            flush=True,
        )
    except Exception as exc:  # noqa: BLE001
        result["cases"]["cu_gas"] = {"ok": False, "error": p16a._sanitize_text(str(exc))[:600]}
        print(f"[wp5] cu_gas FAILED error={result['cases']['cu_gas']['error'][:200]}", flush=True)

    result["al_gas_full_strict_comparison_ok"] = bool(result["cases"].get("al_gas", {}).get("ok"))
    result["cu_gas_acceleration_delivered"] = bool(result["cases"].get("cu_gas", {}).get("ok"))
    result["ok"] = bool(result["al_gas_full_strict_comparison_ok"] and result["cu_gas_acceleration_delivered"])
    p16a._write_json(TABLES / "wp5_acceleration_summary.json", p16a._jsonable(result))
    rows = [
        {
            "case": "al_gas",
            "solver": "unaccelerated",
            "n_periods": result["cases"].get("al_gas", {}).get("unaccelerated", {}).get("n_periods"),
            "wall_time_s": result["cases"].get("al_gas", {}).get("unaccelerated", {}).get("wall_time_s"),
            "strict_ok": result["cases"].get("al_gas", {}).get("unaccelerated", {}).get("strict_ok"),
        },
        {
            "case": "al_gas",
            "solver": "anderson_gas",
            "n_periods": result["cases"].get("al_gas", {}).get("accelerated", {}).get("n_periods"),
            "wall_time_s": result["cases"].get("al_gas", {}).get("accelerated", {}).get("wall_time_s"),
            "strict_ok": result["cases"].get("al_gas", {}).get("accelerated", {}).get("strict_ok"),
        },
        {
            "case": "cu_gas",
            "solver": "anderson_gas",
            "n_periods": result["cases"].get("cu_gas", {}).get("accelerated", {}).get("n_periods"),
            "wall_time_s": result["cases"].get("cu_gas", {}).get("accelerated", {}).get("wall_time_s"),
            "strict_ok": result["cases"].get("cu_gas", {}).get("accelerated", {}).get("strict_ok"),
        },
        {
            "case": "cu_gas",
            "solver": "unaccelerated_limited_budget",
            "n_periods": result["cases"].get("cu_gas", {}).get("unaccelerated_limited_budget", {}).get("budget_periods"),
            "wall_time_s": result["cases"].get("cu_gas", {}).get("unaccelerated_limited_budget", {}).get("elapsed_s"),
            "strict_ok": result["cases"].get("cu_gas", {}).get("unaccelerated_limited_budget", {}).get("converged_within_budget"),
        },
    ]
    p16a._write_csv(TABLES / "wp5_acceleration_comparison.csv", pd.DataFrame(rows))
    return result


def _run_wp6(assets: Mapping[str, Any]) -> dict[str, Any]:
    LOCAL_PHASE16C.mkdir(parents=True, exist_ok=True)
    rows: list[dict[str, Any]] = []

    # Pure Ar steady benchmark using local evaluated NIFS/IEEJ rate dataset.
    try:
        ar_params = ArGlobalParameters(
            volume_m3=0.01,
            effective_wall_loss_area_m2=0.05,
            absorbed_power_W=200.0,
            gas_pressure_Pa=0.5,
            gas_temperature_K=300.0,
            gas_exchange_frequency_per_s=10.0,
            edge_to_center_ratio=1.0,
        )
        ar_model = ArGlobalModel(assets["ar"], ar_params)
        ar_steady = solve_steady(ar_model)
        ar_state = steady_to_plasma_state(ar_model, ar_steady, state_id="phase16c-pure-ar-steady")
        ar_state.validate()
        row = {
            "benchmark_case": "pure_ar_steady",
            "model": "ar_global_0d",
            "source_layer": "evaluated_local",
            "dataset_source_class": str(assets["ar"].source_class),
            "dataset_origin": str(assets["ar"].origin),
            "parameters": {
                "volume_m3": 0.01,
                "effective_wall_loss_area_m2": 0.05,
                "absorbed_power_W": 200.0,
                "gas_pressure_Pa": 0.5,
                "gas_temperature_K": 300.0,
                "gas_exchange_frequency_per_s": 10.0,
                "edge_to_center_ratio": 1.0,
            },
            "Te_eV": float(ar_steady.electron_temperature_eV),
            "ne_m3": float(ar_steady.state[0]),
            "ng_m3": float(ar_steady.state[1]),
            "relative_residual": float(ar_steady.relative_residual),
            "stable": bool(ar_steady.stable),
            "plasma_state_schema_version": str(ar_state.schema_version),
            "plasma_state_scope": "base steady Ar/Ar+ state; no dynamic extensions claimed",
            "device_validation_eligible": False,
            "published_fit_scope_claimed": False,
        }
        row["ok"] = bool(
            math.isfinite(row["Te_eV"])
            and math.isfinite(row["ne_m3"])
            and row["relative_residual"] <= 1.0e-8
            and row["Te_eV"] > 0.0
            and row["ne_m3"] > 0.0
        )
        row["status"] = "PASS" if row["ok"] else "FAIL"
        rows.append(row)
        print(f"[wp6] pure_ar_steady {row['status']} Te={row['Te_eV']:.4f} ne={row['ne_m3']:.3e}", flush=True)
    except Exception as exc:  # noqa: BLE001
        rows.append(
            {
                "benchmark_case": "pure_ar_steady",
                "status": "FAIL",
                "ok": False,
                "source_layer": "evaluated_local",
                "error": p16a._sanitize_text(str(exc))[:600],
            }
        )
        print(f"[wp6] pure_ar_steady FAILED {rows[-1]['error'][:200]}", flush=True)

    # Ar-Al and Ar-Cu DCMS steady benchmarks using local evaluated metal datasets.
    dcms_specs = [
        ("ar_al_dcms_steady", "Al", "al_metal", "al_target", -350.0, 2.0),
        ("ar_cu_dcms_steady", "Cu", "cu_real", "cu_target", -400.0, 3.0),
    ]
    for case_id, element, metal_key, target_key, voltage, current in dcms_specs:
        try:
            model, _, op = build_mode_b_model(
                assets["ar"],
                assets[metal_key],
                assets[target_key],
                voltage_V=float(voltage),
                current_A=float(current),
                target_area_m2=0.005,
                volume_m3=0.01,
                effective_wall_loss_area_m2=0.05,
                gas_pressure_Pa=0.5,
                gas_temperature_K=300.0,
                gas_exchange_frequency_per_s=50.0,
                metal_loss_frequency_per_s=200.0,
                power_coupling_efficiency=0.7,
                edge_to_center_ratio=0.5,
                target_edge_to_center_ratio=0.92,
            )
            steady = solve_steady_metal(model)
            op_check = operating_point_consistency(model, op)
            sol_check = metal_solution_consistency(model, steady.state)
            metal_ds = assets[metal_key]
            state = metal_steady_to_plasma_state(
                model,
                steady,
                mode="B",
                voltage_V=float(voltage),
                current_A=float(current),
                power_coupling_efficiency=0.7,
                state_id=f"phase16c-{case_id}",
            )
            state.validate()
            dataset_classes = sorted(
                {str(metal_ds.source_class), str(assets["ar"].source_class), str(assets[target_key].source_class)}
            )
            row = {
                "benchmark_case": case_id,
                "model": "ar_metal_dcms_mode_b",
                "target": element,
                "source_layer": "evaluated_local+mixed",
                "dataset_source_classes": dataset_classes,
                "metal_dataset_id": str(metal_ds.dataset_id),
                "parameters": {
                    "voltage_V": float(voltage),
                    "current_A": float(current),
                    "target_area_m2": 0.005,
                    "volume_m3": 0.01,
                    "effective_wall_loss_area_m2": 0.05,
                    "gas_pressure_Pa": 0.5,
                    "gas_temperature_K": 300.0,
                    "gas_exchange_frequency_per_s": 50.0,
                    "metal_loss_frequency_per_s": 200.0,
                    "power_coupling_efficiency": 0.7,
                    "edge_to_center_ratio": 0.5,
                    "target_edge_to_center_ratio": 0.92,
                },
                "Te_eV": float(steady.electron_temperature_eV),
                "ne_m3": float(steady.electron_density_m3),
                "metal_ion_fraction": float(steady.diagnostics.metal_ion_fraction),
                "sputter_yield": float(steady.diagnostics.sputter_yield),
                "secondary_electron_yield": float(steady.diagnostics.secondary_electron_yield),
                "bohm_to_input_current_ratio": float(steady.diagnostics.target_current_ratio_bohm_to_measured),
                "relative_residual": float(steady.relative_residual),
                "stable": bool(steady.stable),
                "operating_point_consistency_passed": bool(op_check.get("passed")),
                "solution_consistency_passed": bool(sol_check.get("passed")),
                "plasma_state_schema_version": str(state.schema_version),
                "device_validation_eligible": False,
                "published_fit_scope_claimed": False,
            }
            row["ok"] = bool(
                math.isfinite(row["Te_eV"])
                and row["Te_eV"] > 0.0
                and row["ne_m3"] > 0.0
                and row["relative_residual"] <= 1.0e-8
                and row["stable"]
                and row["operating_point_consistency_passed"]
                and row["solution_consistency_passed"]
            )
            row["status"] = "PASS" if row["ok"] else "FAIL"
            rows.append(row)
            print(
                f"[wp6] {case_id} {row['status']} Te={row['Te_eV']:.4f} ne={row['ne_m3']:.3e} "
                f"metal_frac={row['metal_ion_fraction']:.3f}",
                flush=True,
            )
        except Exception as exc:  # noqa: BLE001
            rows.append(
                {
                    "benchmark_case": case_id,
                    "target": element,
                    "status": "FAIL",
                    "ok": False,
                    "source_layer": "evaluated_local+mixed",
                    "error": p16a._sanitize_text(str(exc))[:600],
                }
            )
            print(f"[wp6] {case_id} FAILED {rows[-1]['error'][:200]}", flush=True)

    # HiPIMS Al anchor and Cu Case I: reuse strict WP1/WP2 public summaries if present.
    hipims_specs = [
        ("ar_al_hipims", "Al", TABLES / "wp1_strict_six_config_summary.json", "all"),
        ("ar_cu_hipims", "Cu", TABLES / "wp2_cu_case1_extended_ablation_summary.json", "all"),
    ]
    for case_id, element, summary_path, config in hipims_specs:
        try:
            if not summary_path.is_file():
                raise FileNotFoundError(f"missing {p16a._rel(summary_path)}")
            summary = json.loads(summary_path.read_text(encoding="utf-8"))
            src_row = next((r for r in summary.get("rows", []) if r.get("config") == config), None)
            if src_row is None:
                raise ValueError(f"config {config!r} missing in benchmark summary")
            strict_ok = bool(src_row.get("strict_ok")) and bool(src_row.get("converged")) and bool(
                _finite(src_row.get("final_resolved_max_log_state_change"))
                and float(src_row["final_resolved_max_log_state_change"]) <= PERIODIC_TOLERANCE
                and _finite(src_row.get("last_iteration_max_log_state_change"))
                and float(src_row["last_iteration_max_log_state_change"]) <= PERIODIC_TOLERANCE
                and _finite(src_row.get("max_closure_relative"))
                and float(src_row["max_closure_relative"]) <= CLOSURE_TOLERANCE
                and _finite(src_row.get("pulse_energy_imbalance_relative"))
                and float(src_row["pulse_energy_imbalance_relative"]) <= CLOSURE_TOLERANCE
            )
            row = {
                "benchmark_case": case_id,
                "model": "ar_metal_hipims_irm_0d_two_zone",
                "target": element,
                "source_layer": "evaluated_local+mixed",
                "config": config,
                "source_summary": p16a._rel(summary_path),
                "n_periods": src_row.get("n_periods"),
                "final_resolved_max_log_state_change": src_row.get("final_resolved_max_log_state_change"),
                "last_iteration_max_log_state_change": src_row.get("last_iteration_max_log_state_change"),
                "max_closure_relative": src_row.get("max_closure_relative"),
                "pulse_energy_imbalance_relative": src_row.get("pulse_energy_imbalance_relative"),
                "peak_Te_ir_eV": src_row.get("peak_Te_ir_eV"),
                "peak_ne_ir_m3": src_row.get("peak_ne_ir_m3"),
                "max_ir_argon_depletion_fraction": src_row.get("max_ir_argon_depletion_fraction"),
                "absorbed_heating_energy_per_pulse_J": src_row.get("absorbed_heating_energy_per_pulse_J"),
                "peak_gas_temperature_ir_K": src_row.get("peak_gas_temperature_ir_K"),
                "peak_ar_star_density_ir_m3": src_row.get("peak_ar_star_density_ir_m3"),
                "peak_penning_source_ir_m3_s": src_row.get("peak_penning_source_ir_m3_s"),
                "max_hot_electron_temperature_ir_eV": src_row.get("max_hot_electron_temperature_ir_eV"),
                "device_validation_eligible": False,
                "published_fit_scope_claimed": False,
            }
            row["ok"] = bool(strict_ok)
            row["status"] = "PASS" if row["ok"] else "FAIL"
            if not row["ok"]:
                row["error"] = p16a._sanitize_text(str(src_row.get("error", "strict convergence gate failed")))
            rows.append(row)
            print(f"[wp6] {case_id} {row['status']} strict={strict_ok}", flush=True)
        except Exception as exc:  # noqa: BLE001
            rows.append(
                {
                    "benchmark_case": case_id,
                    "target": element,
                    "status": "FAIL",
                    "ok": False,
                    "source_layer": "evaluated_local+mixed",
                    "error": p16a._sanitize_text(str(exc))[:600],
                }
            )
            print(f"[wp6] {case_id} FAILED {rows[-1]['error'][:200]}", flush=True)

    # Data availability checks with redirected public/local output paths.
    orig_tables = p16a.TABLES
    orig_data_supp = p16a.DATA_SUPP_LOCAL
    try:
        p16a.TABLES = TABLES
        p16a.DATA_SUPP_LOCAL = LOCAL_PHASE16C / "data_supplement"
        data_checks = p16a._wp6_data_checks(local=True)
    finally:
        p16a.TABLES = orig_tables
        p16a.DATA_SUPP_LOCAL = orig_data_supp

    local_sources_available: list[str] = []
    local_sources_missing: list[str] = []
    source_manifest_path = p16a.LOCAL_SOURCE_MANIFEST
    if source_manifest_path.is_file():
        source_manifest = json.loads(source_manifest_path.read_text(encoding="utf-8"))
        for entry in source_manifest.get("sources", []):
            local_rel = entry.get("local_path")
            if not local_rel:
                continue
            local_path = ROOT / local_rel
            if local_path.is_file():
                local_sources_available.append(str(entry.get("source_id")))
            else:
                local_sources_missing.append(str(entry.get("source_id")))
    for name in (
        "bogaerts1998_levels.json",
        "gudmundsson2022_case1_fig2a_waveform.json",
    ):
        present = any(p.name == name for p in p16a.LOCAL_SOURCES.rglob(name)) if p16a.LOCAL_SOURCES.is_dir() else False
        if present:
            local_sources_available.append(name)
        else:
            local_sources_missing.append(name)

    data_layers = data_checks.get("layers", {})
    result = {
        "cases_order": [
            "pure_ar_steady",
            "ar_al_dcms_steady",
            "ar_cu_dcms_steady",
            "ar_al_hipims",
            "ar_cu_hipims",
        ],
        "rows": rows,
        "all_cases_pass": all(bool(r.get("ok")) for r in rows) and len(rows) == 5,
        "data_checks_ok": bool(data_checks.get("ok")),
        "data_layers": data_layers,
        "theoretical_layer": data_checks.get("theoretical"),
        "evaluated_blocked_gap": data_checks.get("gap"),
        "local_data_scan": {
            "source_manifest": p16a._rel(source_manifest_path),
            "available_source_ids": sorted(set(local_sources_available)),
            "missing_declared_local_sources": sorted(set(local_sources_missing)),
            "newly_ingested_verified_missing_data": [],
            "note": (
                "No newly available traceable evaluated Ar* quenching/Penning, Cu high-lying transition-rate, "
                "or full level-resolved Al network datasets were found in local data_local/sources; gaps remain explicit."
            ),
        },
        "layering_policy": {
            "evaluated_local": "local evaluated NIFS/IEEJ, NIFS ALADDIN, OPEN-ADAS derived tables loaded only from gitignored data_local",
            "theoretical": "public Ali & Stone BEB Ar* stepwise ionization cross section kept in separate theoretical layer",
            "literature": "Gudmundsson 2022 / Raadu 2011 / Bogaerts 1998 digitized or schematic local sources used per benchmark",
            "synthetic": "bundled synthetic assets retained for regression only, never mixed into these five real-data benchmarks",
            "all_layers_separated": bool(data_layers.get("all_layers_separated")),
        },
        "device_validation_eligible": False,
        "published_fit_scope_claimed": False,
    }
    result["ok"] = bool(result["all_cases_pass"] and result["data_checks_ok"])
    p16a._write_json(TABLES / "wp6_five_case_benchmark_summary.json", p16a._jsonable(result))
    p16a._write_csv(
        TABLES / "wp6_five_case_benchmarks.csv",
        pd.DataFrame(
            [
                {
                    "benchmark_case": r.get("benchmark_case"),
                    "target": r.get("target"),
                    "model": r.get("model"),
                    "source_layer": r.get("source_layer"),
                    "status": r.get("status"),
                    "Te_eV": r.get("Te_eV"),
                    "ne_m3": r.get("ne_m3"),
                    "relative_residual": r.get("relative_residual"),
                    "n_periods": r.get("n_periods"),
                    "final_resolved_max_log_state_change": r.get("final_resolved_max_log_state_change"),
                    "error": r.get("error"),
                }
                for r in rows
            ]
        ),
    )
    return result


# ---------------------------------------------------------------------------
# Checks, report, hashing and CLI assembly
# ---------------------------------------------------------------------------


def _read_summary(name: str) -> dict[str, Any]:
    path = TABLES / name
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return {}


def _has_local_absolute_path(text: str) -> bool:
    normalized = str(text).replace("\\\\", "\\")
    return bool(
        re.search(r"(?<![A-Za-z0-9])[A-Za-z]:[\\/][A-Za-z0-9_.-]+", normalized)
        or re.search(r"/(?:d/Dev|c/Users|mnt/[a-z]/)", normalized, flags=re.IGNORECASE)
    )


def _public_absolute_path_hits() -> list[str]:
    hits: list[str] = []
    for pattern in ("*.json", "*.csv", "*.md", "*.txt"):
        for path in sorted(OUT.rglob(pattern)):
            if path.name == "evidence_hashes.csv":
                continue
            text = path.read_text(encoding="utf-8", errors="ignore")
            if _has_local_absolute_path(text):
                hits.append(p16a._rel(path))
    return hits


def _render_report(
    payload: Mapping[str, Any],
    wp1: Mapping[str, Any],
    wp2: Mapping[str, Any],
    wp3: Mapping[str, Any],
    wp4: Mapping[str, Any],
    wp5: Mapping[str, Any],
    wp6: Mapping[str, Any],
) -> str:
    lines: list[str] = []
    lines.append("# Phase 16C Physics Validation Report")
    lines.append("")
    lines.append(f"- Date: {payload.get('date')}")
    lines.append(f"- Package version: {payload.get('package_version')}")
    lines.append(f"- Gate status: `{payload.get('gate_status')}`")
    lines.append(f"- Core checks passed: `{payload.get('core_checks_passed')}`")
    lines.append(f"- Failed checks: `{payload.get('failed_check_ids')}`")
    lines.append(f"- Blocked checks: `{payload.get('blocked_check_ids')}`")
    lines.append("")
    lines.append("## Scope and validation boundary")
    lines.append("")
    lines.append(
        "- Scientific-kernel closure and integrated milestone on Al Raadu 2011 anchor and Cu Gudmundsson 2022 Case I "
        "digitized waveform with local restricted real data loaded from `data_local` only."
    )
    lines.append(
        "- Strict production gates unchanged: periodic tolerance 1e-4, closure tolerance 1e-5, final resolved "
        "period state change must satisfy tolerance; no density/temperature floor or gate relaxation."
    )
    lines.append(
        "- `device_validation_eligible=false`; synthetic, theoretical, literature and evaluated layers remain separated. "
        "No device validation is claimed."
    )
    lines.append("")
    lines.append("## Checks")
    lines.append("")
    lines.append("| Check ID | Status | Name | Value summary | Evidence |")
    lines.append("|---|---|---|---|---|")
    for check in payload.get("checks", []):
        value = check.get("value")
        if isinstance(value, Mapping):
            compact = {k: value.get(k) for k in list(value.keys())[:6]}
        else:
            compact = value
        lines.append(
            f"| {check.get('id')} | {check.get('status')} | {check.get('name')} | "
            f"`{json.dumps(p16a._jsonable(compact), ensure_ascii=False)[:500]}` | {check.get('evidence')} |"
        )
    lines.append("")
    lines.append("## WP1: strict final resolved convergence gate and six Al configurations")
    lines.append("")
    lines.append(
        f"- All configs converged/strict: `{wp1.get('all_configs_converged')}` / `{wp1.get('all_configs_strict_ok')}`; "
        f"closure_ok=`{wp1.get('closure_ok')}`, gas_ledger_ok=`{wp1.get('gas_ledger_ok')}`, "
        f"conservation_audit_ok=`{wp1.get('conservation_audit_ok')}`."
    )
    lines.append("")
    if wp1.get("rows"):
        lines.append("| Config | n_periods | final_resolved_log | last_iteration_log | max_closure | pulse_imbalance | strict_ok | Ar depletion |")
        lines.append("|---|---|---|---|---|---|---|---|")
        for row in wp1["rows"]:
            lines.append(
                f"| {row.get('config')} | {row.get('n_periods')} | {row.get('final_resolved_max_log_state_change')} | "
                f"{row.get('last_iteration_max_log_state_change')} | {row.get('max_closure_relative')} | "
                f"{row.get('pulse_energy_imbalance_relative')} | {row.get('strict_ok')} | "
                f"{row.get('max_ir_argon_depletion_fraction')} |"
            )
    lines.append("")
    lines.append("## WP2: real Cu Case I dynamic gas / Ar* / Penning / two-group ablation")
    lines.append("")
    lines.append(
        f"- All configs converged/strict: `{wp2.get('all_configs_converged')}` / `{wp2.get('all_configs_strict_ok')}`; "
        f"full_coupled_converged=`{wp2.get('full_coupled_converged')}`; "
        f"conservation_audit_ok=`{wp2.get('conservation_audit_ok')}`; gas_ledger_ok=`{wp2.get('gas_ledger_ok')}`."
    )
    lines.append("")
    if wp2.get("rows"):
        lines.append("| Config | n_periods | elapsed_s | final_resolved_log | max_closure | strict_ok | acceleration | Ar* peak | Penning peak | hot Te peak |")
        lines.append("|---|---|---|---|---|---|---|---|---|---|")
        for row in wp2["rows"]:
            lines.append(
                f"| {row.get('config')} | {row.get('n_periods')} | {row.get('elapsed_s')} | "
                f"{row.get('final_resolved_max_log_state_change')} | {row.get('max_closure_relative')} | "
                f"{row.get('strict_ok')} | {row.get('acceleration')} | {row.get('peak_ar_star_density_ir_m3')} | "
                f"{row.get('peak_penning_source_ir_m3_s')} | {row.get('max_hot_electron_temperature_ir_eV')} |"
            )
    lines.append("")
    lines.append("## WP3: group-resolved rates, conservation, rate validity and numerical sensitivity")
    lines.append("")
    lines.append(
        f"- two_group_ok=`{wp3.get('two_group_ok')}`, group_rate_identity_ok=`{wp3.get('group_rate_identity_ok')}`, "
        f"dense_audits_ok=`{wp3.get('dense_audits_ok')}`, rate_validity_present=`{wp3.get('rate_validity_present')}`; "
        f"skipped dense audit cases=`{wp3.get('skipped_dense_audit_cases')}`."
    )
    lines.append(
        f"- Sensitivity exploration settings completed/finite: "
        f"`{wp3.get('sensitivity', {}).get('all_settings_completed')}` / "
        f"`{wp3.get('sensitivity', {}).get('all_finite')}`; "
        f"output-grid comparison: `{wp3.get('sensitivity', {}).get('periodic_output_grid_comparison')}`; "
        f"runtime warnings by setting: `{ {r.get('setting'): r.get('runtime_warning_count') for r in wp3.get('sensitivity', {}).get('rows', []) if r.get('runtime_warning_count')} }`."
    )
    lines.append(
        "- Explicit energy/particle limitations: Ar* quenching/wall/Penning removes Ar* without returning stored "
        "excitation energy to electrons; Penning ionization does not inject electron kinetic energy; stepwise extra "
        "energy defaults to 0 eV; resolved Cu 2P level is QSS outside integration state."
    )
    lines.append("")
    lines.append("## WP4: unified PlasmaState v0.2 real periodic state")
    lines.append("")
    lines.append(f"- Primary Cu Case I state delivered: `{wp4.get('primary_state_delivered')}`; all delivered states ok: `{wp4.get('all_delivered_states_ok')}`.")
    for state_key, entry in (wp4.get("states") or {}).items():
        lines.append(
            f"- `{state_key}`: delivered=`{entry.get('delivered')}`, delivery_ok=`{entry.get('delivery_ok')}`, "
            f"manifest=`{entry.get('manifest_path')}`, sha256=`{entry.get('manifest_sha256')}`."
        )
    lines.append("")
    lines.append("## WP5: slow neutral gas periodic fixed-point acceleration")
    lines.append("")
    al_case = (wp5.get("cases") or {}).get("al_gas", {})
    cu_case = (wp5.get("cases") or {}).get("cu_gas", {})
    lines.append(
        f"- Al gas unaccelerated-refined vs Anderson: ok=`{al_case.get('ok')}`, "
        f"periods `{al_case.get('unaccelerated', {}).get('n_periods')}` (WP1 `{al_case.get('unaccelerated', {}).get('wp1_original_n_periods')}` + "
        f"fixed-point continuation) -> `{al_case.get('accelerated', {}).get('n_periods')}`, wall time "
        f"`{al_case.get('unaccelerated', {}).get('wall_time_s')}` -> "
        f"`{al_case.get('accelerated', {}).get('wall_time_s')}` s; comparison=`{al_case.get('comparison')}`."
    )
    lines.append(
        f"- Al gas slow-mode diagnostic (original WP1 strict artifact vs Anderson): "
        f"`{al_case.get('original_wp1_vs_accelerated')}`; slow-mode estimate "
        f"`{al_case.get('slow_gas_mode_diagnostic')}`."
    )
    lines.append(
        f"- Cu gas Anderson strict artifact vs limited-budget unaccelerated diagnostic: ok=`{cu_case.get('ok')}`, "
        f"accelerated periods=`{cu_case.get('accelerated', {}).get('n_periods')}`, "
        f"unaccelerated diagnostic budget=`{cu_case.get('unaccelerated_limited_budget', {}).get('budget_periods')}`."
    )
    lines.append("")
    lines.append("## WP6: five benchmark cases and layered data availability")
    lines.append("")
    lines.append(f"- All five benchmark cases pass: `{wp6.get('all_cases_pass')}`; data_checks_ok=`{wp6.get('data_checks_ok')}`.")
    if wp6.get("rows"):
        lines.append("| Benchmark case | Model | Source layer | Status | Te_eV | ne_m3 | residual/final log |")
        lines.append("|---|---|---|---|---|---|---|")
        for row in wp6["rows"]:
            metric = row.get("relative_residual")
            if metric is None:
                metric = row.get("final_resolved_max_log_state_change")
            lines.append(
                f"| {row.get('benchmark_case')} | {row.get('model')} | {row.get('source_layer')} | "
                f"{row.get('status')} | {row.get('Te_eV')} | {row.get('ne_m3')} | {metric} |"
            )
    lines.append("")
    lines.append("## Data blockers and known limitations")
    lines.append("")
    gap = wp6.get("evaluated_blocked_gap") or {}
    for key in ("ar_star_quenching", "ar_star_penning", "cu_high_lying_transitions", "al_resolved_full_network"):
        if key in gap:
            lines.append(f"- `{key}`: {gap[key]}")
    scan = wp6.get("local_data_scan") or {}
    lines.append(
        f"- Local data scan newly ingested verified missing data: `{scan.get('newly_ingested_verified_missing_data')}`; "
        f"declared missing local sources: `{scan.get('missing_declared_local_sources')}`."
    )
    lines.append(
        "- No true device validation, no PIC-MCC/magnetic geometry, no Ar* spectroscopic mapping, no ArSpecTwin "
        "runtime dependency or repository modification, no B-line UI modification."
    )
    lines.append("")
    lines.append("## Known model limitations")
    lines.append("")
    for item in (
        "Dynamic neutral gas, Ar* pool/Penning and two-group electron extensions use effective/uncalibrated parameters; not a published-fit model.",
        "Cu Case I low-Te cross-section extension is valid only within the declared model extension scope; published-fit full-period claim remains false.",
        "Resolved Cu 2P level is algebraic QSS; compact dense metal residual is omitted while full-period metal nuclei closure is reported by solver metrics.",
        "Ar* quenching/wall/Penning and Penning electron energy injection limitations are explicit in WP3 audit.",
        "A per-period residual `<=1e-4` on dynamic neutral gas does not uniquely pin the slow bulk-gas fixed point (contraction ratio near 0.995 leaves an ~1.9% offset); strict comparison therefore uses an unaccelerated 900-period fixed-point continuation re-verified at the production gate, while fast-state integration jitter (~1e-5) prevents meeting `1e-6` per-period tolerance by normal stopping.",
        "No verified evaluated Ar* quenching/Penning, Cu high-lying transition-rate or full level-resolved Al network data are available locally; gaps remain BLOCKED.",
    ):
        lines.append(f"- {item}")
    lines.append("")
    lines.append("## Evidence")
    lines.append("")
    lines.append("- Summary: `results/phase16c/phase16c_validation_summary.json`")
    lines.append("- Hashes: `results/phase16c/tables/evidence_hashes.csv`")
    lines.append("- Standardized state: `results/phase16c/states/cu_case1_periodic_all/plasma_state.json` and `.npz`")
    return "\n".join(lines).rstrip("\n") + "\n"


def assemble() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    TABLES.mkdir(parents=True, exist_ok=True)
    wp1 = _read_summary("wp1_strict_six_config_summary.json")
    wp2 = _read_summary("wp2_cu_case1_extended_ablation_summary.json")
    wp3 = _read_summary("wp3_summary.json")
    wp4 = _read_summary("wp4_standardized_state_summary.json")
    wp5 = _read_summary("wp5_acceleration_summary.json")
    wp6 = _read_summary("wp6_five_case_benchmark_summary.json")
    checks, add = p16a._check_payload()

    wp1_rows = wp1.get("rows", [])
    wp1_strict_ok = bool(
        wp1
        and len(wp1_rows) == 6
        and wp1.get("all_configs_converged")
        and wp1.get("all_configs_strict_ok")
        and wp1.get("closure_ok")
        and all(
            bool(r.get("strict_ok"))
            and bool(r.get("converged"))
            and _finite(r.get("final_resolved_max_log_state_change"))
            and float(r["final_resolved_max_log_state_change"]) <= PERIODIC_TOLERANCE
            and _finite(r.get("last_iteration_max_log_state_change"))
            and float(r["last_iteration_max_log_state_change"]) <= PERIODIC_TOLERANCE
            and _finite(r.get("max_closure_relative"))
            and float(r["max_closure_relative"]) <= CLOSURE_TOLERANCE
            and _finite(r.get("pulse_energy_imbalance_relative"))
            and float(r["pulse_energy_imbalance_relative"]) <= CLOSURE_TOLERANCE
            for r in wp1_rows
        )
    )
    neg = wp1.get("strict_gate_negative_control", {}) if wp1 else {}
    add(
        "P16C-WP1-STRICT-FINAL-RESOLVED-GATE-01",
        "WP1: strict final resolved period state change gate rejects above-tolerance solutions and all six Al configurations pass strict re-verification",
        bool(wp1_strict_ok and neg.get("ok")),
        {
            "strict_configs_ok": wp1_strict_ok,
            "negative_control": neg.get("ok"),
            "configs": [
                {
                    "config": r.get("config"),
                    "n_periods": r.get("n_periods"),
                    "final_resolved_max_log_state_change": r.get("final_resolved_max_log_state_change"),
                    "last_iteration_max_log_state_change": r.get("last_iteration_max_log_state_change"),
                    "max_closure_relative": r.get("max_closure_relative"),
                    "strict_ok": r.get("strict_ok"),
                }
                for r in wp1_rows
            ],
        },
        "all six configs strict_ok with final/last <=1e-4, closure/pulse <=1e-5; negative control rejects final=2e-4",
        "results/phase16c/tables/wp1_strict_six_config_summary.json",
        validation_type="phase16c_periodic_strict_gate",
    )
    extension_activity = wp1.get("extension_activity", {}) if wp1 else {}
    add(
        "P16C-WP1-CONSERVATION-EXTENSIONS-01",
        "WP1: dense conservation, gas ledger, rate validity and all gas/Ar*/Penning/two-group extension activity pass on the six strict Al configurations",
        bool(
            wp1
            and wp1.get("gas_ledger_ok")
            and wp1.get("conservation_audit_ok")
            and wp1.get("non_coupling_metrics_finite")
            and extension_activity
            and all(bool(v) for v in extension_activity.values())
        ),
        {
            "gas_ledger_ok": wp1.get("gas_ledger_ok"),
            "conservation_audit_ok": wp1.get("conservation_audit_ok"),
            "non_coupling_metrics_finite": wp1.get("non_coupling_metrics_finite"),
            "extension_activity": extension_activity,
        },
        "gas ledger <=1e-5, dense compact conservation residual <=1e-4, finite observables, all four extension activities true",
        "results/phase16c/tables/wp1_strict_six_config_summary.json",
        validation_type="phase16c_conservation_and_extensions",
    )

    wp2_rows = wp2.get("rows", [])
    wp2_configs = {str(r.get("config")) for r in wp2_rows}
    ablation_rows_valid = bool(wp2_rows) and len(wp2_rows) == 6 and wp2_configs == set(WP2_CONFIG_ORDER) and all(
        (bool(r.get("converged")) and bool(r.get("strict_ok")) and bool(r.get("conservation_audit_ok")))
        or (
            not bool(r.get("converged"))
            and bool(r.get("attempts"))
            and bool(str(r.get("error", "")).strip())
            and r.get("strict_ok") is False
        )
        for r in wp2_rows
    )
    add(
        "P16C-WP2-CU-ABLATION-DIAGNOSTICS-01",
        "WP2: real Cu Case I six-config ablation executed with strict convergence, conservation data and explicit failure diagnostics where applicable",
        bool(wp2 and ablation_rows_valid),
        {
            "configs_present": sorted(wp2_configs),
            "converged": {r.get("config"): r.get("converged") for r in wp2_rows},
            "strict_ok": {r.get("config"): r.get("strict_ok") for r in wp2_rows},
            "failure_diagnostics_complete": wp2.get("failure_diagnostics_complete"),
            "elapsed_s": {r.get("config"): r.get("elapsed_s") for r in wp2_rows},
        },
        "all six configs present; converged rows strict+conservation passed; failed rows have attempts/error/strict_ok=false",
        "results/phase16c/tables/wp2_cu_case1_extended_ablation_summary.json",
        validation_type="phase16c_cu_ablation_diagnostics",
    )
    all_row = next((r for r in wp2_rows if r.get("config") == "all"), {})
    add(
        "P16C-WP2-CU-FULL-COUPLED-CONVERGED-01",
        "WP2: full coupled Cu Case I dynamic gas + Ar* + Penning + two-group configuration strictly converges",
        bool(
            all_row.get("converged")
            and all_row.get("strict_ok")
            and all_row.get("conservation_audit_ok")
            and _finite(all_row.get("final_resolved_max_log_state_change"))
            and float(all_row["final_resolved_max_log_state_change"]) <= PERIODIC_TOLERANCE
        ),
        {
            "converged": all_row.get("converged"),
            "strict_ok": all_row.get("strict_ok"),
            "n_periods": all_row.get("n_periods"),
            "final_resolved_max_log_state_change": all_row.get("final_resolved_max_log_state_change"),
            "max_closure_relative": all_row.get("max_closure_relative"),
            "conservation_audit_ok": all_row.get("conservation_audit_ok"),
            "error": all_row.get("error"),
        },
        "config=all converged, strict_ok true, final resolved <=1e-4, closure <=1e-5, conservation audit ok",
        "results/phase16c/tables/wp2_cu_case1_extended_ablation_summary.json",
        validation_type="phase16c_cu_full_coupled",
    )
    converged_wp2 = [r for r in wp2_rows if r.get("converged")]
    add(
        "P16C-WP2-CU-CONSERVATION-01",
        "WP2: conservation audits and gas energy ledgers pass for converged Cu Case I configurations",
        bool(wp2 and converged_wp2 and all(bool(r.get("conservation_audit_ok")) for r in converged_wp2) and wp2.get("gas_ledger_ok")),
        {
            "converged_configs": [r.get("config") for r in converged_wp2],
            "conservation_audit_ok": wp2.get("conservation_audit_ok"),
            "gas_ledger_ok": wp2.get("gas_ledger_ok"),
            "gas_ledger": {
                r.get("config"): {
                    k: (r.get("gas_ledger") or {}).get(k)
                    for k in (
                        "delta_minus_components_relative_to_gross",
                        "delta_minus_gas_rhs_relative_to_gross",
                        "delta_minus_components_relative_to_inventory",
                        "delta_minus_gas_rhs_relative_to_inventory",
                    )
                }
                for r in converged_wp2
                if r.get("config") in ("gas", "all")
            },
        },
        "all converged rows conservation_audit_ok; gas/all gas ledger relative residuals <=1e-5",
        "results/phase16c/tables/wp2_cu_case1_extended_ablation_summary.json",
        validation_type="phase16c_cu_conservation",
    )

    sensitivity = wp3.get("sensitivity", {}) if wp3 else {}
    grid_cmp = sensitivity.get("periodic_output_grid_comparison", {}) if sensitivity else {}
    add(
        "P16C-WP3-TWO-GROUP-RATES-CONSERVATION-01",
        "WP3: two-group boundary/rate identity, dense particle/energy conservation and rate validity audits pass on real converged states",
        bool(
            wp3
            and wp3.get("two_group_ok")
            and wp3.get("group_rate_identity_ok")
            and wp3.get("dense_audits_ok")
            and wp3.get("rate_validity_present")
        ),
        {
            "two_group_ok": wp3.get("two_group_ok"),
            "group_rate_identity_ok": wp3.get("group_rate_identity_ok"),
            "dense_audits_ok": wp3.get("dense_audits_ok"),
            "rate_validity_present": wp3.get("rate_validity_present"),
            "skipped_dense_audit_cases": wp3.get("skipped_dense_audit_cases"),
            "audited_cases": sorted((wp3.get("rate_audit", {}).get("group_rate_audits") or {}).keys()),
        },
        "group-weighted rate identity <=1e-10; dense conservation residuals <=1e-4 on all converged artifacts; nonconverged Cu two_group explicitly skipped with WP2 failure diagnosis; rate validity windows recorded with published_fit_scope_claimed=false",
        "results/phase16c/tables/wp3_group_rate_conservation_audit.json",
        validation_type="phase16c_wp3_rates_conservation",
    )
    add(
        "P16C-WP3-NUMERICAL-SENSITIVITY-01",
        "WP3: time-step/tolerance/method sensitivity and output-grid periodic sensitivity completed with strict production gate unchanged",
        bool(
            sensitivity
            and sensitivity.get("all_settings_completed")
            and sensitivity.get("all_finite")
            and grid_cmp.get("both_converged")
        ),
        {
            "settings": [r.get("setting") for r in sensitivity.get("rows", [])],
            "max_end_state_log_change_vs_reference": max(
                (
                    float(r["end_state_max_log_change_vs_reference"])
                    for r in sensitivity.get("rows", [])
                    if _finite(r.get("end_state_max_log_change_vs_reference"))
                ),
                default=None,
            ),
            "periodic_output_grid_comparison": grid_cmp,
            "runtime_warnings_by_setting": {
                r.get("setting"): {
                    "count": r.get("runtime_warning_count"),
                    "messages": r.get("runtime_warnings"),
                }
                for r in sensitivity.get("rows", [])
                if r.get("runtime_warning_count")
            },
            "sensitivity_exploration_only": True,
        },
        "all BDF 1e-4..1e-7 and Radau 1e-5/1e-6 settings completed finite; outputs_per_period 31 vs 61 periodic solves both converge",
        "results/phase16c/tables/wp3_sensitivity_summary.json",
        validation_type="phase16c_numerical_sensitivity",
    )

    wp4_states = wp4.get("states", {}) if wp4 else {}
    wp4_primary = wp4_states.get("cu_case1_periodic_all", {})
    wp4_delivery_ok = bool(
        wp4_primary.get("delivery_ok")
        and wp4_primary.get("strict_json_ok")
        and wp4_primary.get("roundtrip_ok")
        and (wp4_primary.get("validation") or {}).get("ok")
        and wp4.get("primary_state_delivered")
        and wp4.get("all_delivered_states_ok")
    )
    add(
        "P16C-WP4-PLASMASTATE-V02-STATE-01",
        "WP4: unified PlasmaState v0.2 Cu Case I real periodic state delivered with closed gas/electron-group/level fields and false device-validation flags",
        wp4_delivery_ok,
        {
            "schema_version": (wp4_primary.get("validation") or {}).get("summary", {}).get("schema_version"),
            "checks": (wp4_primary.get("validation") or {}).get("checks"),
            "manifest_path": wp4_primary.get("manifest_path"),
            "manifest_sha256": wp4_primary.get("manifest_sha256"),
            "strict_json_ok": wp4_primary.get("strict_json_ok"),
            "roundtrip_ok": wp4_primary.get("roundtrip_ok"),
            "states": {
                k: {
                    "delivery_ok": v.get("delivery_ok"),
                    "manifest_path": v.get("manifest_path"),
                    "manifest_sha256": v.get("manifest_sha256"),
                }
                for k, v in wp4_states.items()
            },
        },
        "schema_version 0.2.0; canonical species unified; gas P/u closure <=1e-6; hot+cold density closure <=1e-6; Cu four levels sum to Cu neutral total; Ar* never mapped to levels; device_validation_eligible=false; strict JSON and load roundtrip",
        "results/phase16c/tables/wp4_standardized_state_summary.json; results/phase16c/states/cu_case1_periodic_all/plasma_state.json",
        validation_type="phase16c_plasma_state_v02",
    )

    al_case = (wp5.get("cases") or {}).get("al_gas", {}) if wp5 else {}
    cu_case = (wp5.get("cases") or {}).get("cu_gas", {}) if wp5 else {}
    add(
        "P16C-WP5-ANDERSON-GAS-STRICT-COMPARISON-01",
        "WP5: Anderson gas fixed-point acceleration matches the unaccelerated Al gas solution refined to its slow-gas fixed point within state and observable tolerances",
        bool(al_case.get("ok")),
        {
            "unaccelerated": {
                k: al_case.get("unaccelerated", {}).get(k)
                for k in (
                    "converged",
                    "strict_ok",
                    "n_periods",
                    "wall_time_s",
                    "wp1_original_n_periods",
                    "final_resolved_max_log_state_change",
                    "max_closure_relative",
                )
            },
            "unaccelerated_original_wp1_strict": al_case.get("unaccelerated_original_wp1_strict"),
            "accelerated": {
                k: al_case.get("accelerated", {}).get(k)
                for k in ("converged", "strict_ok", "n_periods", "wall_time_s", "acceleration_periods_applied", "acceleration_fallbacks")
            },
            "comparison": al_case.get("comparison"),
            "slow_gas_mode_diagnostic": al_case.get("slow_gas_mode_diagnostic"),
        },
        "refined unaccelerated and accelerated both strict; final state max log change <=1e-3; observable relative difference <=1e-2; period/wall-time reduction recorded; original WP1 slow-mode offset reported as diagnostic",
        "results/phase16c/tables/wp5_acceleration_summary.json",
        validation_type="phase16c_acceleration_comparison",
    )
    add(
        "P16C-WP5-CU-GAS-ACCELERATION-01",
        "WP5: Cu gas Anderson acceleration delivers strict convergence while limited-budget unaccelerated diagnostic does not converge",
        bool(cu_case.get("ok")),
        {
            "accelerated": {
                k: cu_case.get("accelerated", {}).get(k)
                for k in ("converged", "strict_ok", "n_periods", "wall_time_s", "acceleration_periods_applied", "acceleration_fallbacks")
            },
            "unaccelerated_limited_budget": {
                k: cu_case.get("unaccelerated_limited_budget", {}).get(k)
                for k in ("budget_periods", "converged_within_budget", "elapsed_s", "failure_diagnostic_only")
            },
            "comparison_to_existing_solver": cu_case.get("comparison_to_existing_solver"),
        },
        "Cu accelerated artifact strict_ok true; unaccelerated limited-budget 8 periods does not converge and is labelled diagnostic only",
        "results/phase16c/tables/wp5_acceleration_summary.json",
        validation_type="phase16c_cu_acceleration",
    )

    add(
        "P16C-WP6-FIVE-BENCHMARKS-01",
        "WP6: pure Ar, Ar-Al DCMS, Ar-Cu DCMS, Ar-Al HiPIMS and Ar-Cu HiPIMS benchmark cases complete with evaluated/literature/theoretical/synthetic layers separated",
        bool(
            wp6
            and wp6.get("all_cases_pass")
            and wp6.get("data_checks_ok")
            and (wp6.get("layering_policy") or {}).get("all_layers_separated")
        ),
        {
            "rows": [
                {
                    "benchmark_case": r.get("benchmark_case"),
                    "status": r.get("status"),
                    "source_layer": r.get("source_layer"),
                    "Te_eV": r.get("Te_eV"),
                    "ne_m3": r.get("ne_m3"),
                    "n_periods": r.get("n_periods"),
                    "error": r.get("error"),
                }
                for r in wp6.get("rows", [])
            ],
            "data_checks_ok": wp6.get("data_checks_ok"),
            "layering_policy": wp6.get("layering_policy"),
        },
        "all five rows status PASS; data checks ok; evaluated/theoretical/literature/synthetic layers explicitly separated",
        "results/phase16c/tables/wp6_five_case_benchmark_summary.json",
        validation_type="phase16c_wp6_benchmarks",
    )
    gap = wp6.get("evaluated_blocked_gap", {}) if wp6 else {}
    add(
        "P16C-WP6-EVALUATED-DATA-GAPS-01",
        "WP6: evaluated Ar* quenching/Penning, Cu high-lying transition rates and full resolved Al network remain explicitly blocked by unavailable verified data",
        False,
        {
            "gap": gap,
            "local_data_scan": wp6.get("local_data_scan"),
            "theoretical_layer": (wp6.get("theoretical_layer") or {}).get("status"),
        },
        "must remain BLOCKED until traceable evaluated data are ingested; no fabricated rates; theoretical BEB layer kept separate",
        "results/phase16c/tables/wp6_five_case_benchmark_summary.json",
        validation_type="phase16c_evaluated_data_gaps",
        status_override="BLOCKED",
    )

    payload = {
        "phase": "16C",
        "date": "2027-01-02",
        "package_version": str(getattr(p16a, "PACKAGE_VERSION", "unknown")),
        "physical_validation_status": "BLOCKED_DEVICE_LEVEL_VALIDATION",
        "device_validation_eligible": False,
        "published_fit_scope_claimed": False,
    }
    report_preview = _render_report(payload, wp1, wp2, wp3, wp4, wp5, wp6)
    hits = _public_absolute_path_hits()
    if _has_local_absolute_path(report_preview):
        hits.append("results/phase16c/phase16c_report.md(generated)")
    add(
        "P16C-EVIDENCE-PATHS-01",
        "Phase 16C public evidence contains no local absolute paths",
        len(hits) == 0,
        {"absolute_path_hits": hits},
        "no local absolute-path prefixes in results/phase16c json/csv/md",
        "results/phase16c/tables/evidence_hashes.csv",
        validation_type="phase16c_evidence_hygiene",
    )
    failed_ids = [c["id"] for c in checks if not c["passed"] and c["status"] != "BLOCKED"]
    blocked_ids = [c["id"] for c in checks if c["status"] == "BLOCKED"]
    core_passed = all(c["passed"] for c in checks if c["status"] != "BLOCKED")
    if not failed_ids and not blocked_ids:
        gate = "PASS"
    elif not failed_ids:
        gate = "PARTIAL_PASS_SCIENTIFIC_KERNEL_WITH_EXPLICIT_BLOCKED_DATA_AND_DEVICE_GAPS"
    else:
        gate = "FAIL"
    payload.update(
        {
            "gate_status": gate,
            "core_checks_passed": bool(core_passed),
            "failed_check_ids": failed_ids,
            "blocked_check_ids": blocked_ids,
            "checks": checks,
        }
    )
    report_text = _render_report(payload, wp1, wp2, wp3, wp4, wp5, wp6)
    report_path = OUT / "phase16c_report.md"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(report_text, encoding="utf-8", newline="\n")
    summary_path = OUT / "phase16c_validation_summary.json"
    p16a._write_json(summary_path, payload)
    hash_rows = []
    for path in sorted(OUT.rglob("*")):
        if path.is_file() and path.name != "evidence_hashes.csv":
            hash_rows.append(
                {
                    "path": p16a._rel(path),
                    "bytes": int(path.stat().st_size),
                    "sha256": p16a._sha256(path),
                }
            )
    p16a._write_csv(TABLES / "evidence_hashes.csv", pd.DataFrame(hash_rows))
    print(
        f"phase16c gate={gate} passed={sum(1 for c in checks if c['status'] == 'PASS')} "
        f"failed={failed_ids} blocked={blocked_ids}",
        flush=True,
    )
    return 0 if core_passed else 1


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run Phase 16C physics validation")
    parser.add_argument(
        "--only",
        action="append",
        default=None,
        help="Comma-separated subset of wp1,wp2,wp3,wp4,wp5,wp6 (default: all)",
    )
    parser.add_argument("--assemble-only", action="store_true", help="Only assemble checks/report/hashes from existing tables")
    parser.add_argument("--require-local-data", action="store_true", help="Require all local restricted data files to be present")
    args = parser.parse_args(list(argv) if argv is not None else None)
    if args.assemble_only:
        return assemble()
    selected: list[str] = []
    if args.only:
        for item in args.only:
            for token in str(item).split(","):
                token = token.strip().lower()
                if token and token not in selected:
                    selected.append(token)
    if not selected:
        selected = ["wp1", "wp2", "wp3", "wp4", "wp5", "wp6"]
    allowed = {"wp1", "wp2", "wp3", "wp4", "wp5", "wp6"}
    unknown = [s for s in selected if s not in allowed]
    if unknown:
        raise SystemExit(f"unknown --only entries: {unknown}; allowed: {sorted(allowed)}")
    missing = [p for p in p16a._required_local_files() if not p.is_file()]
    if missing:
        message = (
            f"missing local restricted data files ({len(missing)}): "
            + ", ".join(p16a._rel(p) for p in missing)
        )
        if args.require_local_data:
            raise SystemExit(message)
        print(f"[phase16c] warning: {message}", flush=True)
    EXTRA_LOCAL = [
        p16a.LOCAL_RATES / "ar_nifs_ieej_20261224.data.json",
        p16a.LOCAL_RATES / "ar_metal_al_real_20261231.data.json",
        p16a.LOCAL_RATES / "ar_metal_cu_real_20261231.data.json",
        p16a.LOCAL_RATES / "ar_metal_cu_gudmundsson2022_reduced.data.json",
        p16a.LOCAL_SOURCES / "bogaerts1998_cu_cr" / "bogaerts1998_levels.json",
    ]
    missing_extra = [p for p in EXTRA_LOCAL if not p.is_file()]
    if missing_extra:
        raise SystemExit(
            "missing required local Phase 16C data: " + ", ".join(p16a._rel(p) for p in missing_extra)
        )
    OUT.mkdir(parents=True, exist_ok=True)
    TABLES.mkdir(parents=True, exist_ok=True)
    LOCAL_PHASE16C.mkdir(parents=True, exist_ok=True)
    assets = p16a._load_local_assets()
    for wp in selected:
        started = time.perf_counter()
        print(f"[phase16c] starting {wp}", flush=True)
        if wp == "wp1":
            _run_wp1(assets)
        elif wp == "wp2":
            _run_wp2(assets)
        elif wp == "wp3":
            _run_wp3(assets)
        elif wp == "wp4":
            _run_wp4(assets)
        elif wp == "wp5":
            _run_wp5(assets)
        elif wp == "wp6":
            _run_wp6(assets)
        print(f"[phase16c] finished {wp} elapsed={time.perf_counter() - started:.1f}s", flush=True)
    return assemble()


if __name__ == "__main__":
    raise SystemExit(main())
