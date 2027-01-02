"""Periodic steady-state solver for the Phase 3 two-zone HiPIMS IRM."""

from __future__ import annotations

from dataclasses import dataclass
import json
import math
from pathlib import Path
import time as _time
from typing import Any, Callable, Mapping, Sequence

import numpy as np
import pandas as pd
from scipy.integrate import solve_ivp

from pvdplasmatwin.discharge.checkpoint import (
    checkpoint_fingerprint_payload,
    fingerprint_digest,
    verify_checkpoint_fingerprint,
)
from pvdplasmatwin.discharge.irm import (
    IRM_CUMULATIVE_NAMES,
    IRM_STATE_NAMES,
    IRM_ZONE_IDS,
    RESOLVED_CU_STATE_NAMES,
    HipimsIrmModel,
)

DEFAULT_PERIODIC_TOLERANCE = 1.0e-4
DEFAULT_PERIODIC_CLOSURE_TOLERANCE = 1.0e-5
DEFAULT_PERIODIC_MAX_PERIODS = 40
DEFAULT_IRM_RTOL = 1.0e-6
DEFAULT_IRM_FINAL_RTOL = 1.0e-7
DEFAULT_IRM_OUTPUTS_PER_PERIOD = 201
NONPHYSICAL_MIN_ELECTRON_DENSITY_M3 = 1.0e8
NONPHYSICAL_MIN_ELECTRON_TEMPERATURE_EV = 5.0e-3
LOG_STATE_ATOL = 1.0e-9
CUMULATIVE_PARTICLE_ATOL = 1.0e6
CUMULATIVE_ENERGY_ATOL = 1.0e-10


class HipimsPeriodicSolveError(RuntimeError):
    """Periodic steady-state iteration failed to converge or integration failed.

    The exception carries a pre-failure snapshot when available so callers can
    log non-convergence or non-physical operating conditions without losing the
    last physical state.
    """

    def __init__(
        self,
        message: str,
        *,
        last_state: Sequence[float] | np.ndarray | None = None,
        last_time_s: float | None = None,
        period_index: int | None = None,
        event: str | None = None,
        period_rows: Sequence[Mapping[str, Any]] | None = None,
        period_closure: Mapping[str, Any] | None = None,
        state_names: Sequence[str] | None = None,
    ) -> None:
        super().__init__(str(message))
        self.last_state = None if last_state is None else np.asarray(last_state, dtype=float).copy()
        self.last_time_s = None if last_time_s is None else float(last_time_s)
        self.period_index = None if period_index is None else int(period_index)
        self.event = None if event is None else str(event)
        self.period_rows = [dict(row) for row in (period_rows or [])]
        self.period_closure = None if period_closure is None else dict(period_closure)
        self.state_names = None if state_names is None else tuple(str(name) for name in state_names)


def failure_snapshot(error: BaseException) -> dict[str, Any]:
    """Serialisable snapshot of a periodic-solve failure."""
    if not isinstance(error, HipimsPeriodicSolveError):
        return {"error_type": type(error).__name__, "message": str(error)}
    state = None if error.last_state is None else [float(v) for v in error.last_state]
    if state is None:
        names = []
    elif error.state_names is not None and len(error.state_names) == len(state):
        names = list(error.state_names)
    elif len(state) == len(RESOLVED_CU_STATE_NAMES):
        names = list(RESOLVED_CU_STATE_NAMES)
    else:
        names = list(IRM_STATE_NAMES)
    return {
        "error_type": type(error).__name__,
        "message": str(error),
        "period_index": error.period_index,
        "last_time_s": error.last_time_s,
        "event": error.event,
        "last_state": state,
        "state_names": names,
        "period_rows": error.period_rows,
        "last_period_closure": error.period_closure,
    }


def save_failure_snapshot(error: BaseException, path: str | Path) -> Path:
    """Write the pre-failure state/period diagnostics as JSON."""
    import json

    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(failure_snapshot(error), ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")
    return out


@dataclass(frozen=True)
class HipimsPeriodicSolution:
    waveform: Any
    period_s: float
    time_s: np.ndarray
    states: np.ndarray
    state_names: tuple[str, ...]
    zone_ids: tuple[str, str]
    diagnostics: pd.DataFrame
    cumulative_time_series: np.ndarray
    cumulative_names: tuple[str, ...]
    period_summaries: pd.DataFrame
    period_metrics: dict[str, Any]
    summary: dict[str, Any]
    initial_state: np.ndarray
    final_state: np.ndarray
    converged: bool
    n_periods: int
    periodic_tolerance: float
    closure_tolerance: float
    rtol: float
    final_rtol: float
    method: str
    total_nfev: int
    final_nfev: int
    message: str
    wall_time_s: float
    dense_solution: Any | None = None
    state_decoder: Any | None = None

    def states_at_times(self, times_s: Sequence[float]) -> np.ndarray:
        """Evaluate final-period states at arbitrary times using stored dense output."""
        if self.dense_solution is None:
            raise ValueError("solution has no dense output for interpolation")
        times = np.asarray(times_s, dtype=float)
        if times.ndim != 1:
            raise ValueError("times_s must be a 1-D array")
        if np.any(times < 0.0) or np.any(times > self.period_s):
            raise ValueError("times_s must lie within [0, period_s]")
        z = np.asarray(self.dense_solution(times), dtype=float)
        n_state = len(self.state_names)
        n_cumulative = len(self.cumulative_names)
        if z.ndim == 1:
            z = z.reshape(n_state + n_cumulative, 1)
        if self.state_decoder is not None:
            return np.asarray(self.state_decoder(z[:n_state, :]), dtype=float)
        return np.exp(z[:n_state, :].T)

    @property
    def n_times(self) -> int:
        return int(self.time_s.size)

    @property
    def n_zones(self) -> int:
        return 2

    @property
    def electron_density_m3(self) -> np.ndarray:
        return np.column_stack(
            [
                self.states[:, 1] + self.states[:, 3],
                self.states[:, 6] + self.states[:, 8],
            ]
        )

    @property
    def electron_temperature_eV(self) -> np.ndarray:
        n_e = self.electron_density_m3
        w = np.column_stack([self.states[:, 4], self.states[:, 9]])
        return (2.0 / (3.0 * 1.602176634e-19)) * w / n_e

    @property
    def mean_electron_energy_eV(self) -> np.ndarray:
        return 1.5 * self.electron_temperature_eV

    @property
    def final_electron_temperature_eV(self) -> float:
        return float(self.electron_temperature_eV[-1, 0])

    def zone_array(self, values: np.ndarray) -> np.ndarray:
        """Reshape a (n_times,>=10) state array into base (n_times, 2, 5) zones.

        For the 14-state resolved Cu layout only the first 10 base states are
        returned; resolved excited-state series are available in
        ``states[:, 10:]`` and provenance.
        """
        arr = np.asarray(values, dtype=float)
        if arr.ndim == 2 and arr.shape[1] >= 10:
            return arr[:, :10].reshape(arr.shape[0], 2, 5)
        if arr.ndim == 3 and arr.shape[1:] == (2, 5):
            return arr
        raise ValueError("values must have shape (n_times, >=10) or (n_times, 2, 5)")

    def to_frame(self) -> pd.DataFrame:
        data: dict[str, Any] = {"time_s": self.time_s}
        for index, name in enumerate(self.state_names):
            data[name] = self.states[:, index]
        te = self.electron_temperature_eV
        ne = self.electron_density_m3
        data["electron_temperature_ir_eV"] = te[:, 0]
        data["electron_temperature_bulk_eV"] = te[:, 1]
        data["electron_density_ir_m3"] = ne[:, 0]
        data["electron_density_bulk_m3"] = ne[:, 1]
        for column in self.diagnostics.columns:
            if column in ("time_s",) or column in data:
                continue
            data[column] = self.diagnostics[column].to_numpy()
        return pd.DataFrame(data)


def _global_totals(model: HipimsIrmModel, y: np.ndarray) -> np.ndarray:
    return np.asarray(model.global_totals(y), dtype=float)


def _period_closure_metrics(
    model: HipimsIrmModel,
    y_start: np.ndarray,
    y_end: np.ndarray,
    cumulative_end: np.ndarray,
) -> dict[str, float]:
    q0 = _global_totals(model, y_start)
    q1 = _global_totals(model, y_end)
    delta = q1 - q0
    c = np.asarray(cumulative_end, dtype=float).reshape(-1)
    if c.size != 7:
        raise ValueError("cumulative_end must contain 7 global cumulative entries")
    predicted = np.array(
        [
            c[0] - c[1],   # electron number
            c[2],          # Ar nuclei (reservoir exchange)
            c[3] - c[4],   # metal nuclei
            c[5] - c[6],   # electron thermal energy
        ],
        dtype=float,
    )
    scales = np.array(
        [
            max(abs(c[0]), abs(c[1]), abs(q0[0]), 1.0),
            max(abs(c[2]), abs(q0[1]), 1.0),
            max(abs(c[3]), abs(c[4]), abs(q0[2]), 1.0),
            max(abs(c[5]), abs(c[6]), abs(q0[3]), 1.0e-30),
        ],
        dtype=float,
    )
    residuals = np.abs(delta - predicted) / scales
    energy_scale = max(abs(c[5]), abs(c[6]), abs(delta[3]), 1.0e-30)
    energy_input = float(c[5])
    energy_loss = float(c[6])
    energy_imbalance_relative = abs(energy_input - energy_loss) / max(
        abs(energy_input), abs(energy_loss), 1.0e-30
    )
    return {
        "electron_particle_closure_relative": float(residuals[0]),
        "argon_nuclei_closure_relative": float(residuals[1]),
        "metal_nuclei_closure_relative": float(residuals[2]),
        "electron_energy_closure_relative": float(residuals[3]),
        "max_closure_relative": float(np.max(residuals)),
        "pulse_energy_input_J": energy_input,
        "pulse_energy_loss_J": energy_loss,
        "pulse_energy_delta_stored_J": float(delta[3]),
        "pulse_energy_imbalance_relative": float(energy_imbalance_relative),
        "pulse_energy_closure_relative": float(
            abs(delta[3] - (energy_input - energy_loss)) / energy_scale
        ),
    }


def _integrate_one_period(
    model: HipimsIrmModel,
    y_start: np.ndarray,
    *,
    rtol: float,
    t_eval: Sequence[float] | None,
    method: str = "BDF",
    dense_output: bool = False,
) -> tuple[np.ndarray, np.ndarray, int, str, Any | None]:
    period = model.waveform.period_s
    y0 = np.asarray(y_start, dtype=float)
    model.rhs(0.0, y0)
    n_state = int(model.state_size)
    n_cumulative = len(IRM_CUMULATIVE_NAMES)
    expected_rows = n_state + n_cumulative

    def augmented_rhs(t: float, z: np.ndarray) -> np.ndarray:
        y = model.decode_solver_state(z[:n_state])
        rhs, terms = model.rhs_and_balance(t, y)
        dz = model.solver_state_derivative(z[:n_state], y, rhs)
        return np.concatenate([dz, terms["global_source_vector"]])

    z0 = np.concatenate([model.encode_solver_state(y0), np.zeros(n_cumulative)])
    atol = np.concatenate(
        [
            np.full(n_state, LOG_STATE_ATOL),
            np.full(5, CUMULATIVE_PARTICLE_ATOL),
            np.full(2, CUMULATIVE_ENERGY_ATOL),
        ]
    )
    te_floor = max(NONPHYSICAL_MIN_ELECTRON_TEMPERATURE_EV, 0.0)

    def _state_arrays(z: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
        y = model.decode_solver_state(z[:n_state])
        ne_ir = y[1] + y[3]
        ne_b = y[6] + y[8]
        te_ir = (2.0 / (3.0 * 1.602176634e-19)) * y[4] / max(ne_ir, 1.0e-300)
        te_b = (2.0 / (3.0 * 1.602176634e-19)) * y[9] / max(ne_b, 1.0e-300)
        return y, np.array([ne_ir, ne_b]), np.array([te_ir, te_b])

    def density_floor_event(t: float, z: np.ndarray) -> float:
        _, ne, _ = _state_arrays(z)
        return float(np.min(ne) - NONPHYSICAL_MIN_ELECTRON_DENSITY_M3)

    def te_floor_event(t: float, z: np.ndarray) -> float:
        _, _, te = _state_arrays(z)
        return float(np.min(te) - te_floor)

    density_floor_event.terminal = True  # type: ignore[attr-defined]
    density_floor_event.direction = -1.0  # type: ignore[attr-defined]
    te_floor_event.terminal = True  # type: ignore[attr-defined]
    te_floor_event.direction = -1.0  # type: ignore[attr-defined]

    # Check the initial state before solving; events only fire on crossings.
    y_init, ne_init, te_init = _state_arrays(z0)
    if np.min(ne_init) <= NONPHYSICAL_MIN_ELECTRON_DENSITY_M3:
        raise HipimsPeriodicSolveError(
            f"non-physical state before integration: electron density {np.min(ne_init):.3e} m^-3 "
            f"<= floor {NONPHYSICAL_MIN_ELECTRON_DENSITY_M3:.1e} m^-3",
            last_state=y_init,
            last_time_s=0.0,
            event="electron_density_floor",
            state_names=model.state_names,
        )
    if np.min(te_init) <= te_floor:
        raise HipimsPeriodicSolveError(
            f"non-physical state before integration: electron temperature {np.min(te_init):.3e} eV "
            f"<= floor {te_floor:.3g} eV",
            last_state=y_init,
            last_time_s=0.0,
            event="electron_temperature_floor",
            state_names=model.state_names,
        )
    try:
        result = solve_ivp(
            augmented_rhs,
            (0.0, period),
            z0,
            method=method,
            t_eval=None if t_eval is None else np.asarray(t_eval, dtype=float),
            rtol=float(rtol),
            atol=atol,
            events=[density_floor_event, te_floor_event],
            dense_output=bool(dense_output),
        )
    except Exception as exc:  # solve_ivp can raise several integration errors
        raise HipimsPeriodicSolveError(
            f"periodic integration failed: {exc}",
            last_state=y0,
            last_time_s=0.0,
            state_names=model.state_names,
        ) from exc
    if not result.success:
        last_state = None
        if getattr(result, "y", None) is not None and result.y.ndim == 2 and result.y.shape[0] >= n_state and result.y.shape[1] >= 1:
            last_state = model.decode_solver_state(result.y[:n_state, -1])
        raise HipimsPeriodicSolveError(
            f"periodic integration failed: {result.message}",
            last_state=last_state,
            last_time_s=float(result.t[-1]) if result.t.size else None,
            state_names=model.state_names,
        )
    events = getattr(result, "t_events", None) or []
    event_names = ("electron_density_floor", "electron_temperature_floor")
    for event_index, event_times in enumerate(events):
        if event_times is not None and len(event_times) > 0:
            t_event = float(event_times[0])
            last_state = model.decode_solver_state(result.y[:n_state, -1])
            raise HipimsPeriodicSolveError(
                f"non-physical operating condition detected: {event_names[event_index]} at t={t_event:.3e} s "
                f"(density floor={NONPHYSICAL_MIN_ELECTRON_DENSITY_M3:.1e} m^-3, Te floor={te_floor:.3g} eV)",
                last_state=last_state,
                last_time_s=t_event,
                event=event_names[event_index],
                state_names=model.state_names,
            )
    if result.y.ndim != 2 or result.y.shape[0] != expected_rows:
        raise HipimsPeriodicSolveError(
            "unexpected augmented solution shape", last_state=y0, state_names=model.state_names
        )
    states = model.decode_solver_state_matrix(result.y[:n_state, :])
    cumulative = result.y[n_state:, :].T
    if not np.all(np.isfinite(states)) or not np.all(np.isfinite(cumulative)):
        raise HipimsPeriodicSolveError(
            "periodic integration produced non-finite values", state_names=model.state_names
        )
    dense_solution = getattr(result, "sol", None) if dense_output else None
    if dense_output and dense_solution is None:
        raise HipimsPeriodicSolveError(
            "dense output was requested but not produced by solve_ivp",
            last_state=y0,
            state_names=model.state_names,
        )
    return states, cumulative, int(result.nfev), str(result.message), dense_solution


def _build_diagnostics_frame(
    model: HipimsIrmModel, times: np.ndarray, states: np.ndarray
) -> pd.DataFrame:
    rows = []
    for t, y in zip(times, states):
        diag = model.diagnostics(float(t), y).to_dict()
        rows.append(
            {
                key: value
                for key, value in diag.items()
                if not isinstance(value, dict)
            }
        )
    return pd.DataFrame(rows)


def _anderson_gas_candidate(
    x_history: Sequence[np.ndarray],
    g_history: Sequence[np.ndarray],
    *,
    history_depth: int = 4,
    damping: float = 1.0,
    ridge: float = 1.0e-10,
    max_log_step: float = 0.5,
) -> tuple[np.ndarray | None, dict[str, Any]]:
    """Anderson type-II candidate on the slow dynamic-gas log coordinates.

    ``x_history`` holds starting log-gas states and ``g_history`` the
    corresponding end-of-period log-gas states from actual period integrations.
    Only the gas subspace is mixed; fast discharge states always come from the
    last actual integration.  The candidate is rejected when the least-squares
    system is ill-conditioned, non-finite, or produces an excessive log jump.
    """
    if len(x_history) != len(g_history):
        raise ValueError("x_history and g_history must have the same length")
    depth = int(history_depth)
    if depth < 1:
        raise ValueError("history_depth must be >= 1")
    beta = float(damping)
    if not (math.isfinite(beta) and 0.0 < beta <= 1.0):
        raise ValueError("damping must satisfy 0 < damping <= 1")
    if len(x_history) < 2:
        return None, {"reason": "insufficient_history"}

    use = min(len(x_history), depth + 1)
    xs = [np.asarray(item, dtype=float).reshape(-1) for item in x_history[-use:]]
    gs = [np.asarray(item, dtype=float).reshape(-1) for item in g_history[-use:]]
    f = np.column_stack([g - x for x, g in zip(xs, gs)])
    gmat = np.column_stack(gs)
    df = np.diff(f, axis=1)
    dg = np.diff(gmat, axis=1)
    m = df.shape[1]
    f_current = f[:, -1]
    f_norm = float(np.linalg.norm(f_current))
    if not math.isfinite(f_norm) or f_norm == 0.0:
        return None, {"reason": "zero_or_nonfinite_residual", "residual_norm": f_norm}
    scale = float(np.linalg.norm(df, 2))
    if not math.isfinite(scale) or scale <= 1.0e-16:
        return None, {"reason": "degenerate_history", "residual_norm": f_norm}
    reg = math.sqrt(max(float(ridge), 0.0)) * max(scale, 1.0e-30)
    if reg > 0.0:
        lhs = np.vstack([df, reg * np.eye(m)])
        rhs = np.concatenate([f_current, np.zeros(m, dtype=float)])
    else:
        lhs = df
        rhs = f_current
    try:
        gamma, _, rank, _ = np.linalg.lstsq(lhs, rhs, rcond=None)
    except np.linalg.LinAlgError:
        return None, {"reason": "lstsq_failure", "residual_norm": f_norm}
    gamma_arr = np.asarray(gamma, dtype=float).reshape(-1)
    if gamma_arr.shape[0] != m or not np.all(np.isfinite(gamma_arr)):
        return None, {"reason": "nonfinite_gamma", "residual_norm": f_norm}
    correction = dg @ gamma_arr
    candidate = gs[-1] - beta * correction
    if not np.all(np.isfinite(candidate)):
        return None, {"reason": "nonfinite_candidate", "residual_norm": f_norm}
    jump_from_last_start = float(np.max(np.abs(candidate - xs[-1])))
    jump_from_plain = float(np.max(np.abs(candidate - gs[-1])))
    info = {
        "residual_norm": f_norm,
        "gamma_norm": float(np.linalg.norm(gamma_arr)),
        "history_used": int(use),
        "rank": int(rank),
        "jump_from_plain": jump_from_plain,
        "step_from_start": jump_from_last_start,
        "damping": beta,
    }
    limit = float(max_log_step)
    if math.isfinite(limit) and limit > 0.0 and jump_from_last_start > limit:
        scale_step = limit / jump_from_last_start
        candidate = xs[-1] + scale_step * (candidate - xs[-1])
        info["jump_from_plain"] = float(np.max(np.abs(candidate - gs[-1])))
        info["step_from_start"] = float(np.max(np.abs(candidate - xs[-1])))
        info["clipped"] = True
        info["reason"] = "clipped_max_log_step"
        return candidate, info
    info["clipped"] = False
    info["reason"] = "accepted"
    return candidate, info


def solve_periodic_hipims(
    model: HipimsIrmModel,
    *,
    initial_state: Sequence[float] | None = None,
    periodic_tolerance: float = DEFAULT_PERIODIC_TOLERANCE,
    closure_tolerance: float = DEFAULT_PERIODIC_CLOSURE_TOLERANCE,
    max_periods: int = DEFAULT_PERIODIC_MAX_PERIODS,
    rtol: float = DEFAULT_IRM_RTOL,
    final_rtol: float = DEFAULT_IRM_FINAL_RTOL,
    outputs_per_period: int = DEFAULT_IRM_OUTPUTS_PER_PERIOD,
    method: str = "BDF",
    acceleration: str = "none",
    acceleration_history: int = 4,
    acceleration_damping: float = 1.0,
    acceleration_start_period: int = 2,
    acceleration_max_log_step: float = 0.5,
) -> HipimsPeriodicSolution:
    """Iterate whole periods to a periodic steady state and return one resolved period."""
    if not isinstance(model, HipimsIrmModel):
        raise TypeError("model must be a HipimsIrmModel")
    tolerance = float(periodic_tolerance)
    closure_tol = float(closure_tolerance)
    if not math.isfinite(tolerance) or tolerance <= 0.0:
        raise ValueError("periodic_tolerance must be finite and > 0")
    if not math.isfinite(closure_tol) or closure_tol <= 0.0:
        raise ValueError("closure_tolerance must be finite and > 0")
    max_p = int(max_periods)
    if max_p < 2:
        raise ValueError("max_periods must be >= 2")
    n_out = int(outputs_per_period)
    if n_out < 3:
        raise ValueError("outputs_per_period must be >= 3")
    rtol_value = float(rtol)
    final_rtol_value = float(final_rtol)
    if not (math.isfinite(rtol_value) and rtol_value > 0.0):
        raise ValueError("rtol must be finite and > 0")
    if not (math.isfinite(final_rtol_value) and final_rtol_value > 0.0):
        raise ValueError("final_rtol must be finite and > 0")
    if str(method) not in ("BDF", "Radau", "LSODA"):
        raise ValueError("method must be one of BDF, Radau, LSODA")
    accel_mode = str(acceleration)
    if accel_mode not in ("none", "anderson_gas"):
        raise ValueError("acceleration must be 'none' or 'anderson_gas'")
    accel_depth = int(acceleration_history)
    if accel_depth < 1:
        raise ValueError("acceleration_history must be >= 1")
    accel_damping = float(acceleration_damping)
    if not (math.isfinite(accel_damping) and 0.0 < accel_damping <= 1.0):
        raise ValueError("acceleration_damping must satisfy 0 < damping <= 1")
    accel_start = int(acceleration_start_period)
    if accel_start < 1:
        raise ValueError("acceleration_start_period must be >= 1")
    accel_max_log_step = float(acceleration_max_log_step)
    if not (math.isfinite(accel_max_log_step) and accel_max_log_step > 0.0):
        raise ValueError("acceleration_max_log_step must be finite and > 0")
    slow_gas_indices: tuple[int, ...] = ()
    if accel_mode == "anderson_gas":
        gas_slice = getattr(model, "_extension_slices", {}).get("neutral_gas_energy")
        if gas_slice is None:
            raise ValueError("acceleration='anderson_gas' requires dynamic neutral gas extension")
        slow_gas_indices = (0, 5, *range(gas_slice.start, gas_slice.stop))

    if initial_state is None:
        y = model.initial_state_guess()
    else:
        y = np.asarray(initial_state, dtype=float)
        model.rhs(0.0, y)
    start_time = _time.perf_counter()
    period = model.waveform.period_s
    period_rows: list[dict[str, Any]] = []
    total_nfev = 0
    converged = False
    last_metrics: dict[str, float] = {}
    final_end_state = y
    message = ""
    final_resolved_exceeded = False
    last_final_log_change: float | None = None
    accel_x_history: list[np.ndarray] = []
    accel_g_history: list[np.ndarray] = []
    accel_applied_periods = 0
    accel_fallbacks = 0
    accel_resolved_retries = 0
    last_accel_info: dict[str, Any] = {}

    period_index = 0
    times = np.linspace(0.0, period, n_out)
    while period_index < max_p:
        period_index += 1
        final_resolved_exceeded = False
        try:
            states, cumulative, nfev, message, _ = _integrate_one_period(
                model, y, rtol=rtol_value, t_eval=None, method=method
            )
        except HipimsPeriodicSolveError as exc:
            last_state = exc.last_state if exc.last_state is not None else y
            raise HipimsPeriodicSolveError(
                f"period {period_index}/{max_p}: {exc}",
                last_state=last_state,
                last_time_s=exc.last_time_s,
                period_index=period_index,
                event=exc.event,
                period_rows=period_rows,
                period_closure=last_metrics,
                state_names=model.state_names,
            ) from exc
        total_nfev += nfev
        y_end = states[-1]
        cum_end = cumulative[-1]
        log_change = float(model.log_state_change(y, y_end))
        closures = _period_closure_metrics(model, y, y_end, cum_end)
        last_metrics = closures
        row = {
            "period_index": period_index,
            "nfev": nfev,
            "max_log_state_change": log_change,
            **closures,
            "converged": False,
        }
        period_rows.append(row)
        final_end_state = y_end
        closures_ok = (
            closures["max_closure_relative"] <= closure_tol
            and closures["pulse_energy_imbalance_relative"] <= closure_tol
        )
        state_converged = log_change <= tolerance
        if not (state_converged and closures_ok):
            y_next = y_end
            accel_applied = False
            if accel_mode == "anderson_gas":
                if closures_ok and not state_converged:
                    slow_start = np.log(y[list(slow_gas_indices)])
                    slow_end = np.log(y_end[list(slow_gas_indices)])
                    accel_x_history.append(slow_start)
                    accel_g_history.append(slow_end)
                    keep = accel_depth + 1
                    if len(accel_x_history) > keep:
                        accel_x_history = accel_x_history[-keep:]
                        accel_g_history = accel_g_history[-keep:]
                    if period_index >= accel_start and len(accel_x_history) >= 2:
                        candidate, last_accel_info = _anderson_gas_candidate(
                            accel_x_history,
                            accel_g_history,
                            history_depth=accel_depth,
                            damping=accel_damping,
                            max_log_step=accel_max_log_step,
                        )
                        if candidate is not None:
                            y_next = y_end.copy()
                            y_next[list(slow_gas_indices)] = np.exp(candidate)
                            accel_applied = True
                            accel_applied_periods += 1
                        else:
                            accel_fallbacks += 1
                else:
                    accel_x_history = []
                    accel_g_history = []
                row["acceleration_applied"] = accel_applied
                if last_accel_info:
                    row["acceleration_reason"] = last_accel_info.get("reason")
            y = y_next
            continue

        # Verify the accepted iteration with the tighter resolved period from its end state.
        final_start = y_end.copy()
        try:
            final_states, final_cumulative, final_nfev, final_message, final_dense = _integrate_one_period(
                model,
                final_start,
                rtol=min(final_rtol_value, rtol_value),
                t_eval=times,
                method=method,
                dense_output=True,
            )
        except HipimsPeriodicSolveError as exc:
            last_state = exc.last_state if exc.last_state is not None else final_start
            raise HipimsPeriodicSolveError(
                f"final resolved period: {exc}",
                last_state=last_state,
                last_time_s=exc.last_time_s,
                period_index=int(period_index),
                event=exc.event,
                period_rows=period_rows,
                period_closure=last_metrics,
                state_names=model.state_names,
            ) from exc
        total_nfev += final_nfev
        final_end = final_states[-1]
        final_closures = _period_closure_metrics(model, final_start, final_end, final_cumulative[-1])
        final_log_change = float(model.log_state_change(final_start, final_end))
        last_metrics = final_closures
        last_final_log_change = final_log_change
        if final_closures["max_closure_relative"] > closure_tol:
            raise HipimsPeriodicSolveError(
                f"final resolved period closure {final_closures['max_closure_relative']:.3e} "
                f"exceeds tolerance {closure_tol:g}; tighten rtol/final_rtol",
                last_state=final_end,
                last_time_s=float(period),
                period_index=int(period_index),
                period_rows=period_rows,
                period_closure=final_closures,
                state_names=model.state_names,
            )
        if final_closures["pulse_energy_imbalance_relative"] > closure_tol:
            raise HipimsPeriodicSolveError(
                f"final resolved period energy imbalance {final_closures['pulse_energy_imbalance_relative']:.3e} "
                f"exceeds tolerance {closure_tol:g}",
                last_state=final_end,
                last_time_s=float(period),
                period_index=int(period_index),
                period_rows=period_rows,
                period_closure=final_closures,
                state_names=model.state_names,
            )
        if final_log_change <= tolerance:
            row["converged"] = True
            final_end_state = final_end
            converged = True
            break

        # The tightened resolved period is itself a period of state evolution. Count it
        # and continue from its end state instead of accepting a non-periodic state.
        final_resolved_exceeded = True
        final_end_state = final_end
        y = final_end
        accel_x_history = []
        accel_g_history = []
        accel_resolved_retries += 1
        if period_index < max_p:
            period_index += 1
            retry_row = {
                "period_index": period_index,
                "nfev": final_nfev,
                "max_log_state_change": final_log_change,
                **final_closures,
                "converged": False,
                "resolved_period_retry": True,
            }
            if accel_mode == "anderson_gas":
                retry_row["acceleration_applied"] = False
                retry_row["acceleration_reason"] = "resolved_period_retry"
            period_rows.append(retry_row)
            continue
        break

    if not converged:
        if final_resolved_exceeded and last_final_log_change is not None:
            raise HipimsPeriodicSolveError(
                f"final resolved period state change {last_final_log_change:.3e} exceeds periodic "
                f"tolerance {tolerance:g} after {max_p} periods",
                last_state=final_end_state,
                last_time_s=float(period),
                period_index=int(period_index),
                event="final_resolved_state_change_exceeds_tolerance",
                period_rows=period_rows,
                period_closure=last_metrics,
                state_names=model.state_names,
            )
        last_change = period_rows[-1]["max_log_state_change"] if period_rows else float("nan")
        last_closure = last_metrics.get("max_closure_relative", float("nan"))
        raise HipimsPeriodicSolveError(
            f"periodic IRM did not converge within {max_p} periods: "
            f"last max log state change={last_change:.3e} (tol {tolerance:g}), "
            f"max closure={last_closure:.3e} (tol {closure_tol:g})",
            last_state=final_end_state,
            last_time_s=float(period),
            period_index=int(len(period_rows)),
            period_rows=period_rows,
            period_closure=last_metrics,
            state_names=model.state_names,
        )

    diagnostics = _build_diagnostics_frame(model, times, final_states)
    cumulative_frame = final_cumulative
    summaries = pd.DataFrame(period_rows)
    wall_time = _time.perf_counter() - start_time

    # Period metrics combine convergence and final resolved period diagnostics.
    period_metrics = {
        "converged": True,
        "n_periods_iterated": int(len(period_rows)),
        "periodic_tolerance": tolerance,
        "closure_tolerance": closure_tol,
        "last_iteration_max_log_state_change": float(period_rows[-1]["max_log_state_change"]),
        "final_resolved_max_log_state_change": final_log_change,
        "nfev_iterations": int(sum(row["nfev"] for row in period_rows)),
        "nfev_final_period": int(final_nfev),
        "rtol_iteration": rtol_value,
        "rtol_final_period": float(min(final_rtol_value, rtol_value)),
        "acceleration_mode": accel_mode,
        "acceleration_periods_applied": int(accel_applied_periods),
        "acceleration_fallbacks": int(accel_fallbacks),
        "acceleration_resolved_retries": int(accel_resolved_retries),
        **final_closures,
        "final_period_message": final_message,
    }
    if accel_mode != "none":
        period_metrics.update(
            {
                "acceleration_history_depth": int(accel_depth),
                "acceleration_damping": float(accel_damping),
                "acceleration_start_period": int(accel_start),
                "acceleration_max_log_step": float(accel_max_log_step),
            }
        )

    # Dense fused-period diagnostics from the final-period dense output so short
    # pulses are resolved even when the requested output grid is coarse.
    fine_points = 4001
    fine_times = np.linspace(0.0, period, fine_points + 1)
    if final_dense is None:
        raise HipimsPeriodicSolveError("final resolved period lacks dense output", last_state=final_end)
    n_state = int(model.state_size)
    n_cumulative = len(IRM_CUMULATIVE_NAMES)
    fine_z = np.asarray(final_dense(fine_times), dtype=float)
    if fine_z.ndim != 2 or fine_z.shape[0] != n_state + n_cumulative or fine_z.shape[1] != fine_times.size:
        raise HipimsPeriodicSolveError("unexpected dense-output shape for final period", last_state=final_end)
    fine_states = model.decode_solver_state_matrix(fine_z[:n_state, :])
    fine_diagnostics = _build_diagnostics_frame(model, fine_times, fine_states)

    def fine_array(column: str) -> np.ndarray:
        return fine_diagnostics[column].to_numpy(dtype=float)

    def fine_integral(column: str) -> float:
        return float(np.trapezoid(fine_array(column), fine_times))

    def masked_integral(values: np.ndarray, mask: np.ndarray) -> float:
        if not np.any(mask):
            return 0.0
        total = 0.0
        indices = np.flatnonzero(mask)
        for segment in np.split(indices, np.where(np.diff(indices) > 1)[0] + 1):
            if segment.size >= 2:
                total += float(np.trapezoid(values[segment], fine_times[segment]))
        return total

    elec_energy = fine_integral("electrical_power_W")
    absorbed_energy = fine_integral("absorbed_heating_power_W")
    supply_elec_energy = (
        fine_integral("electrical_power_from_supply_W")
        if "electrical_power_from_supply_W" in fine_diagnostics.columns else elec_energy
    )
    resistor_energy = (
        fine_integral("series_resistor_loss_W")
        if "series_resistor_loss_W" in fine_diagnostics.columns else 0.0
    )
    see_heating_energy = fine_integral("see_heating_power_W")
    see_sheath_energy = fine_integral("see_sheath_power_W")
    ion_target_energy = fine_integral("ion_target_power_W")
    plasma_pot_energy = fine_integral("plasma_potential_power_W")
    other_heating_energy = fine_integral("other_heating_power_W")

    fine_input_current = fine_array("input_current_A")
    fine_effective_current = fine_array("effective_current_A")
    fine_bohm_supply = fine_array("bohm_supply_current_A")
    fine_current_limited = fine_diagnostics["current_limited"].to_numpy(dtype=bool)
    fine_voltage = (
        fine_diagnostics["voltage_V"].to_numpy(dtype=float)
        if "voltage_V" in fine_diagnostics.columns else None
    )
    predicted_current_mode = str(model.params.current_closure) == "predicted"
    if predicted_current_mode and fine_voltage is not None:
        # Voltage-controlled predicted current is generated whenever V_target < 0,
        # independent of the reference input-current waveform.
        active_current_mask = fine_voltage < 0.0
    else:
        active_current_mask = fine_input_current > 0.0
    off_current_mask = ~active_current_mask
    active_indices = np.flatnonzero(active_current_mask)
    peak_input_current = float(np.max(fine_input_current))
    peak_effective_current = float(np.max(fine_effective_current)) if fine_effective_current.size else 0.0
    ratio_all = np.divide(
        fine_bohm_supply,
        fine_input_current,
        out=np.full_like(fine_bohm_supply, np.nan, dtype=float),
        where=fine_input_current > 0.0,
    )
    if active_indices.size:
        ratio_active = ratio_all[active_current_mask]
        current_limited_fraction = float(np.mean(fine_current_limited[active_current_mask]))
        finite_ratio_active = ratio_active[np.isfinite(ratio_active)]
        min_ratio_active = float(np.min(finite_ratio_active)) if finite_ratio_active.size else float("nan")
        max_ratio_active = float(np.max(finite_ratio_active)) if finite_ratio_active.size else float("nan")
        mean_ratio_active = float(np.mean(finite_ratio_active)) if finite_ratio_active.size else float("nan")
        if predicted_current_mode:
            supply_sufficient_fraction = float(np.mean(fine_effective_current[active_current_mask] > 0.0))
            supply_deficit_fraction = 0.0
            current_maintained = bool(np.all(fine_effective_current[active_current_mask] > 0.0))
        else:
            supply_sufficient_fraction = float(np.mean(ratio_active >= 1.0 - 1.0e-6))
            supply_deficit_fraction = float(np.mean(np.clip(1.0 - ratio_active, 0.0, 1.0)))
            current_maintained = bool(
                np.isfinite(min_ratio_active) and min_ratio_active >= 1.0 - 1.0e-6
            )
    else:
        current_limited_fraction = 0.0
        min_ratio_active = float("nan")
        max_ratio_active = float("nan")
        mean_ratio_active = float("nan")
        supply_sufficient_fraction = 0.0
        supply_deficit_fraction = 0.0
        current_maintained = False

    fine_within = fine_diagnostics["within_rates_validity"].to_numpy(dtype=bool)
    within_full = bool(np.all(fine_within))
    within_active = (
        bool(np.all(fine_within[active_current_mask])) if active_indices.size else True
    )
    within_afterglow = (
        bool(np.all(fine_within[off_current_mask])) if np.any(off_current_mask) else True
    )
    if predicted_current_mode:
        scaled_magnitude = fine_effective_current
        peak_scaled_magnitude = peak_effective_current
    else:
        scaled_magnitude = fine_input_current
        peak_scaled_magnitude = peak_input_current
    high_current_mask = (
        active_current_mask & (scaled_magnitude >= 0.1 * peak_scaled_magnitude)
        if active_indices.size and peak_scaled_magnitude > 0.0
        else np.zeros_like(active_current_mask)
    )
    main_current_mask = (
        active_current_mask & (scaled_magnitude >= 0.25 * peak_scaled_magnitude)
        if active_indices.size and peak_scaled_magnitude > 0.0
        else np.zeros_like(active_current_mask)
    )
    within_high_current = (
        bool(np.all(fine_within[high_current_mask])) if np.any(high_current_mask) else True
    )
    within_main_current = (
        bool(np.all(fine_within[main_current_mask])) if np.any(main_current_mask) else True
    )
    fraction_within_active = (
        float(np.mean(fine_within[active_current_mask])) if active_indices.size else 1.0
    )
    fraction_within_afterglow = (
        float(np.mean(fine_within[off_current_mask])) if np.any(off_current_mask) else 1.0
    )
    fraction_within_high_current = (
        float(np.mean(fine_within[high_current_mask])) if np.any(high_current_mask) else 1.0
    )
    fraction_within_main_current = (
        float(np.mean(fine_within[main_current_mask])) if np.any(main_current_mask) else 1.0
    )
    if np.any(main_current_mask):
        ratio_main = ratio_all[main_current_mask]
        finite_ratio_main = ratio_main[np.isfinite(ratio_main)]
        min_ratio_main = float(np.min(finite_ratio_main)) if finite_ratio_main.size else float("nan")
        mean_ratio_main = float(np.mean(finite_ratio_main)) if finite_ratio_main.size else float("nan")
        max_ratio_main = float(np.max(finite_ratio_main)) if finite_ratio_main.size else float("nan")
        if predicted_current_mode:
            supply_sufficient_fraction_main = float(np.mean(fine_effective_current[main_current_mask] > 0.0))
            supply_deficit_fraction_main = 0.0
            current_maintained_main = bool(np.all(fine_effective_current[main_current_mask] > 0.0))
        else:
            supply_sufficient_fraction_main = float(np.mean(ratio_main >= 1.0 - 1.0e-6))
            supply_deficit_fraction_main = float(np.mean(np.clip(1.0 - ratio_main, 0.0, 1.0)))
            current_maintained_main = bool(
                np.isfinite(min_ratio_main) and min_ratio_main >= 1.0 - 1.0e-6
            )
    else:
        min_ratio_main = float("nan")
        mean_ratio_main = float("nan")
        max_ratio_main = float("nan")
        supply_sufficient_fraction_main = 0.0
        supply_deficit_fraction_main = 0.0
        current_maintained_main = False
    if np.any(high_current_mask):
        ratio_high = ratio_all[high_current_mask]
        finite_ratio_high = ratio_high[np.isfinite(ratio_high)]
        min_ratio_high = float(np.min(finite_ratio_high)) if finite_ratio_high.size else float("nan")
        mean_ratio_high = float(np.mean(finite_ratio_high)) if finite_ratio_high.size else float("nan")
        max_ratio_high = float(np.max(finite_ratio_high)) if finite_ratio_high.size else float("nan")
        if predicted_current_mode:
            supply_sufficient_fraction_high = float(np.mean(fine_effective_current[high_current_mask] > 0.0))
            supply_deficit_fraction_high = 0.0
            current_maintained_high = bool(np.all(fine_effective_current[high_current_mask] > 0.0))
        else:
            supply_sufficient_fraction_high = float(np.mean(ratio_high >= 1.0 - 1.0e-6))
            supply_deficit_fraction_high = float(np.mean(np.clip(1.0 - ratio_high, 0.0, 1.0)))
            current_maintained_high = bool(
                np.isfinite(min_ratio_high) and min_ratio_high >= 1.0 - 1e-6
            )
    else:
        min_ratio_high = float("nan")
        mean_ratio_high = float("nan")
        max_ratio_high = float("nan")
        supply_sufficient_fraction_high = 0.0
        supply_deficit_fraction_high = 0.0
        current_maintained_high = False

    published_bounds = model.published_rates_validity_electron_temperature_eV
    if published_bounds is not None:
        p_lo, p_hi = float(published_bounds[0]), float(published_bounds[1])
        fine_te_ir_for_pub = fine_array("Te_ir_eV")
        fine_te_bulk_for_pub = fine_array("Te_bulk_eV")
        fine_published_within = (
            (fine_te_ir_for_pub >= p_lo) & (fine_te_ir_for_pub <= p_hi)
            & (fine_te_bulk_for_pub >= p_lo) & (fine_te_bulk_for_pub <= p_hi)
        )
        if "two_group_hot" in getattr(model, "_extension_slices", {}):
            for column in (
                "cold_electron_temperature_ir_eV",
                "hot_electron_temperature_ir_eV",
                "cold_electron_temperature_bulk_eV",
                "hot_electron_temperature_bulk_eV",
            ):
                fine_group_te = fine_array(column)
                fine_published_within = (
                    fine_published_within
                    & (fine_group_te >= p_lo)
                    & (fine_group_te <= p_hi)
                )
        within_published_full = bool(np.all(fine_published_within))
        fraction_published_active = (
            float(np.mean(fine_published_within[active_current_mask])) if active_indices.size else 1.0
        )
        fraction_published_afterglow = (
            float(np.mean(fine_published_within[off_current_mask])) if np.any(off_current_mask) else 1.0
        )
    else:
        fine_published_within = np.ones_like(fine_times, dtype=bool)
        within_published_full = True
        fraction_published_active = 1.0
        fraction_published_afterglow = 1.0

    fine_ne_ir = fine_array("n_e_ir")
    fine_ne_bulk = fine_array("n_e_bulk")
    fine_te_ir = fine_array("Te_ir_eV")
    fine_te_bulk = fine_array("Te_bulk_eV")
    te_floor = NONPHYSICAL_MIN_ELECTRON_TEMPERATURE_EV
    nonphysical_detected = bool(
        np.min(fine_ne_ir) <= NONPHYSICAL_MIN_ELECTRON_DENSITY_M3
        or np.min(fine_ne_bulk) <= NONPHYSICAL_MIN_ELECTRON_DENSITY_M3
        or np.min(fine_te_ir) <= te_floor
        or np.min(fine_te_bulk) <= te_floor
    )

    # Afterglow / re-ignition diagnostics from the dense periodic period.
    v_ir = float(model.params.volume_ir_m3)
    v_b = float(model.params.volume_bulk_m3)
    afterglow_time_s = masked_integral(np.ones_like(fine_times), off_current_mask)
    active_time_s = masked_integral(np.ones_like(fine_times), active_current_mask)
    afterglow_metrics: dict[str, Any] = {
        "afterglow_time_s": float(afterglow_time_s),
        "active_current_time_s": float(active_time_s),
        "afterglow_time_fraction": float(afterglow_time_s / period),
        "active_current_time_fraction": float(active_time_s / period),
        "residual_Te_ir_eV": float(fine_te_ir[-1]),
        "residual_Te_bulk_eV": float(fine_te_bulk[-1]),
        "residual_ne_ir_m3": float(fine_ne_ir[-1]),
        "residual_ne_bulk_m3": float(fine_ne_bulk[-1]),
        "residual_metal_ion_fraction_ir": float(fine_array("metal_ion_fraction_ir")[-1]),
        "pulse_end_Te_ir_eV": float("nan"),
        "pulse_end_ne_ir_m3": float("nan"),
        "afterglow_min_Te_ir_eV": float("nan"),
        "afterglow_min_ne_ir_m3": float("nan"),
        "afterglow_ne_retention_fraction": float("nan"),
        "afterglow_electron_loss_fraction": float("nan"),
        "reignition_time_to_Te_1eV_s": float("nan"),
        "reignition_ne_recovery_factor": float("nan"),
        "afterglow_integrated_ionization_source_m3": 0.0,
        "afterglow_integrated_electron_loss_m3": 0.0,
        "afterglow_wall_loss_fraction_of_electron_loss": float("nan"),
        "afterglow_target_loss_fraction_of_electron_loss": float("nan"),
        "afterglow_net_electron_loss_fraction_of_pulse_end_count": float("nan"),
    }
    if active_indices.size:
        first_active = int(active_indices[0])
        last_active = int(active_indices[-1])
        pulse_end_ne_ir = float(fine_ne_ir[last_active])
        pulse_end_ne_bulk = float(fine_ne_bulk[last_active])
        pulse_end_te_ir = float(fine_te_ir[last_active])
        if off_current_mask.any():
            off_min_te = float(np.min(fine_te_ir[off_current_mask]))
            off_min_ne = float(np.min(fine_ne_ir[off_current_mask]))
        else:
            off_min_te = pulse_end_te_ir
            off_min_ne = pulse_end_ne_ir
        residual_ne_ir = float(fine_ne_ir[-1])
        retention = residual_ne_ir / pulse_end_ne_ir if pulse_end_ne_ir > 0.0 else float("nan")
        loss_fraction = float(np.clip(1.0 - retention, 0.0, 1.0)) if math.isfinite(retention) else float("nan")
        te_reignition_candidates = np.flatnonzero(
            active_current_mask & (np.arange(fine_times.size) >= first_active) & (fine_te_ir >= 1.0)
        )
        reignition_time = (
            float(fine_times[int(te_reignition_candidates[0])] - fine_times[first_active])
            if te_reignition_candidates.size
            else float("nan")
        )
        src_ir = fine_array("ionization_source_ir_m3_s")
        src_b = fine_array("ionization_source_bulk_m3_s")
        loss_ir = fine_array("electron_loss_ir_m3_s")
        loss_b = fine_array("electron_loss_bulk_m3_s")
        wall_ir = fine_array("wall_loss_ir_ar_ion_m3_s") + fine_array("wall_loss_ir_metal_ion_m3_s")
        wall_b = fine_array("wall_loss_bulk_ar_ion_m3_s") + fine_array("wall_loss_bulk_metal_ion_m3_s")
        target_ir = fine_array("target_loss_ar_ion_ir_m3_s") + fine_array("target_loss_metal_ion_ir_m3_s")
        source_global = v_ir * src_ir + v_b * src_b
        loss_global = v_ir * loss_ir + v_b * loss_b
        wall_global = v_ir * wall_ir + v_b * wall_b
        target_global = v_ir * target_ir
        off_source_int = masked_integral(source_global, off_current_mask)
        off_loss_int = masked_integral(loss_global, off_current_mask)
        off_wall_int = masked_integral(wall_global, off_current_mask)
        off_target_int = masked_integral(target_global, off_current_mask)
        pulse_end_count = v_ir * pulse_end_ne_ir + v_b * pulse_end_ne_bulk
        net_loss_fraction = (
            (off_loss_int - off_source_int) / pulse_end_count
            if pulse_end_count > 0.0
            else float("nan")
        )
        afterglow_metrics.update(
            {
                "pulse_end_Te_ir_eV": pulse_end_te_ir,
                "pulse_end_ne_ir_m3": pulse_end_ne_ir,
                "afterglow_min_Te_ir_eV": off_min_te,
                "afterglow_min_ne_ir_m3": off_min_ne,
                "afterglow_ne_retention_fraction": float(retention),
                "afterglow_electron_loss_fraction": loss_fraction,
                "reignition_time_to_Te_1eV_s": reignition_time,
                "reignition_ne_recovery_factor": (
                    float(pulse_end_ne_ir / off_min_ne) if off_min_ne > 0.0 else float("nan")
                ),
                "afterglow_integrated_ionization_source_m3": float(off_source_int),
                "afterglow_integrated_electron_loss_m3": float(off_loss_int),
                "afterglow_wall_loss_fraction_of_electron_loss": (
                    float(off_wall_int / off_loss_int) if off_loss_int > 0.0 else float("nan")
                ),
                "afterglow_target_loss_fraction_of_electron_loss": (
                    float(off_target_int / off_loss_int) if off_loss_int > 0.0 else float("nan")
                ),
                "afterglow_net_electron_loss_fraction_of_pulse_end_count": float(net_loss_fraction),
            }
        )

    validity = model.rates_validity_electron_temperature_eV
    status_flags: list[str] = []
    if nonphysical_detected:
        status_flags.append("nonphysical_condition_detected")
    if not within_active:
        status_flags.append("outside_rates_validity_active_phase")
    if not within_high_current and np.any(high_current_mask):
        status_flags.append("outside_rates_validity_high_current_phase")
    if not within_main_current and np.any(main_current_mask):
        status_flags.append("outside_rates_validity_main_current_phase")
    if not within_afterglow and np.any(off_current_mask):
        status_flags.append("outside_rates_validity_afterglow")
    low_te_extension_active = str(model.params.low_te_collision_model) == "cross_section_extension"
    if low_te_extension_active:
        status_flags.append("low_temperature_cross_section_extension_active")
    if active_indices.size and not current_maintained:
        if predicted_current_mode:
            status_flags.append("predicted_current_zero_at_some_active_sample")
        else:
            status_flags.append("current_supply_limited")
            if model.params.current_closure == "imposed":
                status_flags.append("imposed_current_exceeds_bohm_supply_not_clipped")
    if np.any(main_current_mask) and not current_maintained_main:
        if predicted_current_mode:
            status_flags.append("predicted_current_zero_main_current_phase")
        else:
            status_flags.append("current_supply_limited_main_current_phase")
    if nonphysical_detected:
        physical_validity_status = "nonphysical_condition_detected"
    elif not within_main_current and np.any(main_current_mask):
        physical_validity_status = "rate_extrapolation_main_current_phase"
    elif np.any(main_current_mask) and not current_maintained_main:
        physical_validity_status = (
            "predicted_current_zero_main_phase" if predicted_current_mode else "current_supply_limited"
        )
    elif not within_active or not within_afterglow:
        physical_validity_status = "transition_or_afterglow_rate_extrapolation"
    elif low_te_extension_active:
        physical_validity_status = "valid_model_scope_with_low_te_cross_section_extension"
    else:
        physical_validity_status = "valid_model_scope"
    credible_main_phase = bool(
        current_maintained_main and within_main_current and not nonphysical_detected
    )
    credible_active_phase = bool(current_maintained and within_active and not nonphysical_detected)
    credible_full_period = bool(current_maintained and within_full and not nonphysical_detected)
    warnings_list = sorted(status_flags)
    credibility = {
        "numerical_convergence": True,
        "periodic_convergence": True,
        "max_closure_relative": float(final_closures["max_closure_relative"]),
        "pulse_energy_imbalance_relative": float(
            final_closures["pulse_energy_imbalance_relative"]
        ),
        "within_rates_validity_full_period": within_full,
        "within_rates_validity_active_phase": within_active,
        "within_rates_validity_high_current_phase": within_high_current,
        "within_rates_validity_main_current_phase": within_main_current,
        "within_rates_validity_afterglow": within_afterglow,
        "within_rates_validity_fraction_active_phase": fraction_within_active,
        "within_rates_validity_fraction_afterglow": fraction_within_afterglow,
        "within_rates_validity_fraction_high_current_phase": fraction_within_high_current,
        "within_rates_validity_fraction_main_current_phase": fraction_within_main_current,
        "main_current_phase_definition": "input current >= 25% of peak input current",
        "high_current_phase_definition": "input current >= 10% of peak input current",
        "rates_validity_electron_temperature_eV": (
            [float(validity[0]), float(validity[1])] if validity is not None else None
        ),
        "current_closure_mode": str(model.params.current_closure),
        "current_maintained_during_active_phase": current_maintained,
        "current_maintained_during_high_current_phase": current_maintained_high,
        "current_maintained_during_main_current_phase": current_maintained_main,
        "current_maintenance_criterion": (
            "predicted-current mode: nonzero self-consistent Bohm target current over active waveform samples; "
            "imposed/bohm_limited modes: min(I_Bohm_supply / I_input) >= 1 - 1e-6 over input-current-active samples, "
            "independent of whether the closure clips the current. Phase-scoped variants use high-current "
            "(>=10% peak) and main-current (>=25% peak) windows."
        ),
        "predicted_current_mode": predicted_current_mode,
        "current_supply_sufficient_fraction_active_phase": supply_sufficient_fraction,
        "current_supply_deficit_fraction_active_phase": supply_deficit_fraction,
        "current_limited_fraction_active_phase": current_limited_fraction,
        "current_supply_sufficient_fraction_high_current_phase": supply_sufficient_fraction_high,
        "current_supply_deficit_fraction_high_current_phase": supply_deficit_fraction_high,
        "current_supply_sufficient_fraction_main_current_phase": supply_sufficient_fraction_main,
        "current_supply_deficit_fraction_main_current_phase": supply_deficit_fraction_main,
        "nonphysical_condition_detected": nonphysical_detected,
        "physical_validity_status": physical_validity_status,
        "status_flags": list(status_flags),
        "warnings": warnings_list,
        "credible_for_main_current_phase_analysis": credible_main_phase,
        "credible_for_active_phase_analysis": credible_active_phase,
        "credible_for_full_period_analysis": credible_full_period,
        "low_temperature_rate_model": str(model.params.low_te_collision_model),
        "low_temperature_extension_floor_eV": float(model.params.low_te_extension_floor_eV),
        "published_rates_validity_electron_temperature_eV": (
            [float(published_bounds[0]), float(published_bounds[1])] if published_bounds is not None else None
        ),
        "within_published_rates_validity_full_period": within_published_full,
        "within_published_rates_validity_fraction_active_phase": fraction_published_active,
        "within_published_rates_validity_fraction_afterglow": fraction_published_afterglow,
        "credible_for_full_period_published_fit_scope": bool(
            current_maintained and within_published_full and not nonphysical_detected
        ),
        "low_te_extension_scope_note": (
            "below the published Table 1/Ar validity edge rates use explicit cross-section integration "
            "(Ar IEEJ, Cu ALADDIN ionization, Cu Eq.3/Eq.4 excitation, threshold-scaled Cu* ionization, "
            "step-threshold fine-structure mixing anchored at Te=1 eV) and detailed-balance de-excitation; "
            "not a direct extrapolation of published Maxwellian fits; model-scope only"
            if low_te_extension_active
            else None
        ),
        "device_validation_eligible": False,
    }

    summary = {
        "period_s": float(period),
        "current_closure": str(model.params.current_closure),
        "predicted_current_mode": predicted_current_mode,
        "current_limited_any": bool(np.any(fine_current_limited)),
        "current_limited_fraction_during_active_current": current_limited_fraction,
        "current_clipped_by_closure_fraction_active": current_limited_fraction,
        "peak_input_current_A": peak_input_current,
        "peak_effective_current_A": float(np.max(fine_effective_current)),
        "peak_bohm_supply_current_A": float(np.max(fine_bohm_supply)),
        "min_current_maintenance_ratio_during_active_current": min_ratio_active,
        "mean_current_maintenance_ratio_during_active_current": mean_ratio_active,
        "max_current_maintenance_ratio_during_active_current": max_ratio_active,
        "current_supply_deficit_fraction_during_active_current": supply_deficit_fraction,
        "min_current_maintenance_ratio_during_high_current_phase": min_ratio_high,
        "mean_current_maintenance_ratio_during_high_current_phase": mean_ratio_high,
        "max_current_maintenance_ratio_during_high_current_phase": max_ratio_high,
        "min_current_maintenance_ratio_during_main_current_phase": min_ratio_main,
        "mean_current_maintenance_ratio_during_main_current_phase": mean_ratio_main,
        "max_current_maintenance_ratio_during_main_current_phase": max_ratio_main,
        "current_maintained_during_high_current_phase": current_maintained_high,
        "current_maintained_during_main_current_phase": current_maintained_main,
        "within_rates_validity_fraction_high_current_phase": fraction_within_high_current,
        "within_rates_validity_fraction_main_current_phase": fraction_within_main_current,
        "outputs_per_period": int(n_out),
        "summary_diagnostics_grid_points": int(fine_times.size),
        "summary_peak_values_source": "dense_fused_period_diagnostics",
        "peak_Te_ir_eV": float(np.max(fine_te_ir)),
        "min_Te_ir_eV": float(np.min(fine_te_ir)),
        "peak_Te_bulk_eV": float(np.max(fine_te_bulk)),
        "min_Te_bulk_eV": float(np.min(fine_te_bulk)),
        "peak_ne_ir_m3": float(np.max(fine_ne_ir)),
        "peak_ne_bulk_m3": float(np.max(fine_ne_bulk)),
        "peak_metal_ion_fraction_ir": float(fine_array("metal_ion_fraction_ir").max()),
        "peak_metal_ion_fraction_bulk": float(fine_array("metal_ion_fraction_bulk").max()),
        "min_ir_argon_depletion_fraction": float(fine_array("ir_argon_depletion_fraction").min()),
        "max_ir_argon_depletion_fraction": float(fine_array("ir_argon_depletion_fraction").max()),
        "peak_self_sputter_fraction": float(fine_array("self_sputter_fraction").max()),
        "peak_effective_sputter_yield": float(fine_array("sputter_yield_effective").max()),
        "peak_secondary_electron_yield": float(fine_array("secondary_electron_yield").max()),
        "peak_electrical_power_W": float(fine_array("electrical_power_W").max()),
        "peak_absorbed_heating_power_W": float(fine_array("absorbed_heating_power_W").max()),
        "peak_see_heating_power_W": float(fine_array("see_heating_power_W").max()),
        "peak_ion_target_power_W": float(fine_array("ion_target_power_W").max()),
        "peak_target_ion_flux_m2_s": float(fine_array("target_ion_flux_m2_s").max()),
        "peak_rarefaction_frequency_per_s": float(fine_array("rarefaction_frequency_per_s").max()),
        "electrical_energy_per_pulse_J": elec_energy,
        "electrical_energy_from_supply_per_pulse_J": supply_elec_energy,
        "series_resistor_energy_per_pulse_J": resistor_energy,
        "peak_series_resistor_loss_W": (
            float(fine_array("series_resistor_loss_W").max())
            if "series_resistor_loss_W" in fine_diagnostics.columns else 0.0
        ),
        "peak_electrical_power_from_supply_W": (
            float(fine_array("electrical_power_from_supply_W").max())
            if "electrical_power_from_supply_W" in fine_diagnostics.columns else float(fine_array("electrical_power_W").max())
        ),
        "max_circuit_kcl_relative_residual": (
            float(np.max(np.abs(fine_diagnostics["circuit_kcl_relative_residual"].to_numpy(dtype=float))))
            if "circuit_kcl_relative_residual" in fine_diagnostics.columns else 0.0
        ),
        "max_circuit_voltage_residual_V": (
            float(np.max(np.abs(fine_diagnostics["circuit_voltage_residual_V"].to_numpy(dtype=float))))
            if "circuit_voltage_residual_V" in fine_diagnostics.columns else 0.0
        ),
        "circuit_voltage_limited_sample_count": (
            int(fine_diagnostics["circuit_voltage_limited"].astype(bool).sum())
            if "circuit_voltage_limited" in fine_diagnostics.columns else 0
        ),
        "circuit_model": str(model.params.circuit_model),
        "series_resistance_ohm": float(model.params.series_resistance_ohm),
        "control_mode": str(model.params.control_mode),
        "absorbed_heating_energy_per_pulse_J": absorbed_energy,
        "other_heating_energy_per_pulse_J": other_heating_energy,
        "see_heating_energy_per_pulse_J": see_heating_energy,
        "see_sheath_energy_per_pulse_J": see_sheath_energy,
        "ion_target_energy_per_pulse_J": ion_target_energy,
        "plasma_potential_energy_per_pulse_J": plasma_pot_energy,
        "absorbed_fraction_of_electrical_energy": (
            absorbed_energy / elec_energy if elec_energy > 0.0 else 0.0
        ),
        "see_heating_fraction_of_absorbed_energy": (
            see_heating_energy / absorbed_energy if absorbed_energy > 0.0 else 0.0
        ),
        "see_sheath_fraction_of_electrical_energy": (
            see_sheath_energy / elec_energy if elec_energy > 0.0 else 0.0
        ),
        "ion_target_fraction_of_electrical_energy": (
            ion_target_energy / elec_energy if elec_energy > 0.0 else 0.0
        ),
        "plasma_potential_fraction_of_electrical_energy": (
            plasma_pot_energy / elec_energy if elec_energy > 0.0 else 0.0
        ),
        "within_rates_validity_fraction_all_zones": float(np.mean(fine_within)),
        "within_rates_validity_fraction_active_phase": fraction_within_active,
        "within_rates_validity_fraction_afterglow": fraction_within_afterglow,
        "power_deposition_model": str(model.params.power_deposition_model),
        "peak_fast_secondary_heating_power_W": float(
            (
                fine_array("fast_secondary_ir_power_W")
                + fine_array("fast_secondary_bulk_power_W")
            ).max()
        ),
        "peak_bulk_thermal_heating_power_W": float(
            fine_array("bulk_thermal_heating_power_W").max()
        ),
        "peak_ir_thermal_heating_power_W": float(
            fine_array("ir_thermal_heating_power_W").max()
        ),
        "min_ne_ir_m3": float(np.min(fine_ne_ir)),
        "min_ne_bulk_m3": float(np.min(fine_ne_bulk)),
        "current_maintained_full_waveform": bool(current_maintained),
        "current_maintained_during_active_phase": bool(current_maintained),
        "current_supply_sufficient_fraction_active_phase": supply_sufficient_fraction,
        "nonphysical_condition_detected": nonphysical_detected,
        "time_averaged_absorbed_power_W": absorbed_energy / period,
        "time_averaged_electrical_power_W": elec_energy / period,
        "waveform": model.waveform.to_dict(),
        "wall_time_s": float(wall_time),
        "nfev_total": int(total_nfev),
        "within_rates_validity": within_full,
        "within_rates_validity_active_phase": within_active,
        "within_rates_validity_high_current_phase": within_high_current,
        "within_rates_validity_main_current_phase": within_main_current,
        "within_rates_validity_afterglow": within_afterglow,
        "credible_for_main_current_phase_analysis": credible_main_phase,
        "credible_for_active_phase_analysis": credible_active_phase,
        "credible_for_full_period_analysis": credible_full_period,
        "low_temperature_rate_model": str(model.params.low_te_collision_model),
        "low_temperature_extension_floor_eV": float(model.params.low_te_extension_floor_eV),
        "published_rates_validity_electron_temperature_eV": (
            [float(published_bounds[0]), float(published_bounds[1])] if published_bounds is not None else None
        ),
        "within_published_rates_validity_full_period": within_published_full,
        "credible_for_full_period_published_fit_scope": bool(
            current_maintained and within_published_full and not nonphysical_detected
        ),
        "afterglow_extrapolation_flagged": bool(
            np.any(off_current_mask) and not within_afterglow
        ),
        "energy_integration_grid_points": int(fine_times.size),
        "ode_pulse_energy_input_J": float(final_closures["pulse_energy_input_J"]),
        "ode_pulse_energy_loss_J": float(final_closures["pulse_energy_loss_J"]),
        "fine_grid_vs_ode_input_relative_difference": float(
            abs(absorbed_energy - final_closures["pulse_energy_input_J"])
            / max(abs(absorbed_energy), abs(final_closures["pulse_energy_input_J"]), 1.0e-30)
        ),
        "afterglow": afterglow_metrics,
        "credibility": credibility,
    }

    return HipimsPeriodicSolution(
        waveform=model.waveform,
        period_s=float(period),
        time_s=times,
        states=final_states,
        state_names=model.state_names,
        zone_ids=IRM_ZONE_IDS,
        diagnostics=diagnostics,
        cumulative_time_series=cumulative_frame,
        cumulative_names=IRM_CUMULATIVE_NAMES,
        period_summaries=summaries,
        period_metrics=period_metrics,
        summary=summary,
        initial_state=final_start,
        final_state=final_end,
        converged=True,
        n_periods=int(len(period_rows)),
        periodic_tolerance=tolerance,
        closure_tolerance=closure_tol,
        rtol=rtol_value,
        final_rtol=float(min(final_rtol_value, rtol_value)),
        method=str(method),
        total_nfev=int(total_nfev),
        final_nfev=int(final_nfev),
        message=str(message),
        wall_time_s=float(wall_time),
        dense_solution=final_dense,
        state_decoder=model.decode_solver_state_matrix,
    )


@dataclass(frozen=True)
class ContinuationAttempt:
    parameter_value: float
    status: str
    converged: bool
    elapsed_s: float
    n_periods: int | None = None
    error_type: str | None = None
    error_message: str | None = None
    event: str | None = None
    period_index: int | None = None
    last_time_s: float | None = None
    last_state: tuple[float, ...] | None = None
    selected_summary: dict[str, Any] | None = None


@dataclass(frozen=True)
class ContinuationResult:
    attempts: tuple[ContinuationAttempt, ...]
    converged: bool
    start_parameter: float
    target_parameter: float
    reached_parameter: float
    last_converged_solution: HipimsPeriodicSolution | None
    last_converged_state: np.ndarray | None
    message: str
    resumed_from_parameter: float | None = None
    checkpoint_saves: int = 0


CONTINUATION_CHECKPOINT_SCHEMA = "pvdplasmatwin_continuation_checkpoint"
CONTINUATION_CHECKPOINT_VERSION = "0.2.0"
CONTINUATION_CHECKPOINT_EXTRA = {"role": "periodic_parameter_continuation"}


def _write_continuation_checkpoint(
    path: Path,
    *,
    start_parameter: float,
    target_parameter: float,
    parameter: float,
    state: np.ndarray,
    n_periods: int | None,
    state_names: Sequence[str],
    model: HipimsIrmModel,
) -> None:
    payload = {
        "schema": CONTINUATION_CHECKPOINT_SCHEMA,
        "schema_version": CONTINUATION_CHECKPOINT_VERSION,
        "start_parameter": float(start_parameter),
        "target_parameter": float(target_parameter),
        "parameter": float(parameter),
        "n_periods": None if n_periods is None else int(n_periods),
        "state_names": [str(name) for name in state_names],
        "state": [float(v) for v in np.asarray(state, dtype=float).reshape(-1)],
        **checkpoint_fingerprint_payload(model, extra=CONTINUATION_CHECKPOINT_EXTRA),
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temporary.replace(path)


def _read_continuation_checkpoint(path: Path) -> dict[str, Any]:
    payload = json.loads(path.read_text(encoding="utf-8"))
    if payload.get("schema") != CONTINUATION_CHECKPOINT_SCHEMA:
        raise ValueError(f"unexpected continuation checkpoint schema {payload.get('schema')!r}")
    if str(payload.get("schema_version")) != CONTINUATION_CHECKPOINT_VERSION:
        raise ValueError(
            f"unsupported continuation checkpoint version {payload.get('schema_version')!r}; "
            "legacy checkpoints without full model/config/data/version fingerprint are refused as stale"
        )
    stored_fp = payload.get("fingerprint")
    if not isinstance(stored_fp, dict) or not isinstance(payload.get("fingerprint_sha256"), str):
        raise ValueError("continuation checkpoint lacks a model/config/data/version fingerprint")
    if fingerprint_digest(stored_fp) != payload["fingerprint_sha256"]:
        raise ValueError("continuation checkpoint fingerprint digest mismatch (corrupted or edited)")
    state = np.asarray(payload.get("state"), dtype=float)
    if state.ndim != 1 or state.size == 0 or not np.all(np.isfinite(state)):
        raise ValueError("continuation checkpoint state must be a finite 1-D vector")
    names = list(payload.get("state_names", []) or [])
    for index, value in enumerate(state):
        name = names[index] if index < len(names) else ""
        if "ar_star_density" in name:
            if value < 0.0:
                raise ValueError("continuation checkpoint Ar* density must be >= 0")
        elif value <= 0.0:
            raise ValueError("continuation checkpoint state entries other than Ar* must be > 0")
    for key in ("start_parameter", "target_parameter", "parameter"):
        value = float(payload[key])
        if not math.isfinite(value):
            raise ValueError(f"continuation checkpoint {key} must be finite")
        payload[key] = value
    return payload


def solve_periodic_hipims_continuation(
    model_factory: Callable[[float], HipimsIrmModel],
    *,
    start: float,
    target: float,
    initial_state: Sequence[float] | None = None,
    initial_step: float | None = None,
    min_step: float | None = None,
    max_step: float | None = None,
    max_total_attempts: int = 200,
    solve_kwargs: Mapping[str, Any] | None = None,
    checkpoint_path: str | Path | None = None,
    resume_from_checkpoint: bool = False,
) -> ContinuationResult:
    """Sequential parameter continuation with step halving, state carry-over and checkpoints.

    At each accepted continuation step the converged end state is used as the
    initial state for the next parameter value.  Failed steps halve the step
    and record the error's pre-failure state snapshot instead of silently
    discarding it.  ``converged`` is true only when ``target`` itself is reached.
    When ``checkpoint_path`` is provided, a versioned JSON checkpoint is written
    atomically after every converged step; ``resume_from_checkpoint`` loads a
    matching checkpoint and continues from its parameter instead of re-solving
    from ``start``.
    """
    start_value = float(start)
    target_value = float(target)
    if not (math.isfinite(start_value) and math.isfinite(target_value)):
        raise ValueError("start and target must be finite")
    if max_total_attempts < 1:
        raise ValueError("max_total_attempts must be >= 1")
    kwargs = dict(solve_kwargs or {})
    span = abs(target_value - start_value)
    if start_value == target_value:
        default_step = 1.0
    else:
        default_step = span / 8.0
    step = float(initial_step) if initial_step is not None else default_step
    min_step_value = float(min_step) if min_step is not None else max(span / 1000.0, 1.0e-6)
    max_step_value = float(max_step) if max_step is not None else max(span / 2.0, step)
    if not (math.isfinite(step) and step > 0.0):
        raise ValueError("initial_step must be finite and > 0")
    if not (math.isfinite(min_step_value) and min_step_value > 0.0):
        raise ValueError("min_step must be finite and > 0")
    if not (math.isfinite(max_step_value) and max_step_value >= step):
        raise ValueError("max_step must be finite and >= initial_step")
    direction = 1.0 if target_value >= start_value else -1.0
    current_state = None if initial_state is None else np.asarray(initial_state, dtype=float).copy()
    last_solution: HipimsPeriodicSolution | None = None
    last_converged_parameter = start_value
    attempts: list[ContinuationAttempt] = []
    checkpoint = Path(checkpoint_path) if checkpoint_path is not None else None
    checkpoint_saves = 0
    resumed_from_parameter: float | None = None
    resumed_state_names: list[str] | None = None
    have_progress = False
    if checkpoint is not None and resume_from_checkpoint and checkpoint.exists():
        payload = _read_continuation_checkpoint(checkpoint)
        tolerance = 1.0e-12 * max(1.0, abs(start_value), abs(target_value))
        if abs(payload["start_parameter"] - start_value) > tolerance or abs(payload["target_parameter"] - target_value) > tolerance:
            raise ValueError(
                "continuation checkpoint start/target do not match this continuation request"
            )
        saved_parameter = float(payload["parameter"])
        progresses = (
            saved_parameter >= start_value - tolerance
            if direction > 0.0
            else saved_parameter <= start_value + tolerance
        ) and (
            saved_parameter <= target_value + tolerance
            if direction > 0.0
            else saved_parameter >= target_value - tolerance
        )
        if not progresses:
            raise ValueError(
                f"continuation checkpoint parameter {saved_parameter:g} lies outside [{start_value:g}, {target_value:g}]"
            )
        resumed_model = model_factory(float(saved_parameter))
        if not isinstance(resumed_model, HipimsIrmModel):
            raise TypeError("model_factory must return a HipimsIrmModel")
        fp_ok, fp_message = verify_checkpoint_fingerprint(
            payload, resumed_model, extra=CONTINUATION_CHECKPOINT_EXTRA
        )
        if not fp_ok:
            raise ValueError(f"continuation checkpoint rejected: {fp_message}")
        current_state = np.asarray(payload["state"], dtype=float).copy()
        if payload.get("state_names") is not None:
            resumed_state_names = [str(name) for name in payload["state_names"]]
        last_converged_parameter = saved_parameter
        resumed_from_parameter = saved_parameter
        have_progress = True
        if abs(target_value - saved_parameter) <= 1.0e-15 * max(1.0, abs(target_value)):
            model = model_factory(float(target_value))
            if not isinstance(model, HipimsIrmModel):
                raise TypeError("model_factory must return a HipimsIrmModel")
            if current_state.size != model.state_size:
                raise ValueError(
                    f"continuation state size {current_state.size} does not match model state size {model.state_size}"
                )
            if resumed_state_names is not None and resumed_state_names != list(model.state_names):
                raise ValueError("continuation checkpoint state_names do not match model state names")
            return ContinuationResult(
                attempts=(),
                converged=True,
                start_parameter=start_value,
                target_parameter=target_value,
                reached_parameter=target_value,
                last_converged_solution=None,
                last_converged_state=current_state,
                message=f"resumed continuation checkpoint already at target parameter {target_value:g}",
                resumed_from_parameter=resumed_from_parameter,
                checkpoint_saves=0,
            )
    selected_keys = (
        "peak_Te_ir_eV",
        "min_Te_ir_eV",
        "peak_ne_ir_m3",
        "peak_metal_ion_fraction_ir",
        "peak_self_sputter_fraction",
        "peak_bohm_supply_current_A",
        "current_limited_any",
        "current_limited_fraction_during_active_current",
        "mean_current_maintenance_ratio_during_active_current",
        "min_current_maintenance_ratio_during_active_current",
        "absorbed_fraction_of_electrical_energy",
        "current_maintained_full_waveform",
        "within_rates_validity_active_phase",
        "within_rates_validity",
        "physical_validity_status",
    )
    pending_target = last_converged_parameter if have_progress else start_value
    converged = False
    message = ""
    while len(attempts) < max_total_attempts:
        if not have_progress:
            next_parameter = start_value
        else:
            if abs(target_value - pending_target) <= 1.0e-15 * max(1.0, abs(target_value)):
                converged = True
                message = (
                    f"resumed continuation checkpoint reached target parameter {target_value:g}"
                    if resumed_from_parameter == target_value
                    else f"continuation reached target parameter {target_value:g}"
                )
                break
            remaining = abs(target_value - pending_target)
            if remaining <= step * (1.0 + 1.0e-12):
                next_parameter = target_value
            else:
                next_parameter = pending_target + direction * step
        t0 = _time.perf_counter()
        try:
            model = model_factory(float(next_parameter))
            if not isinstance(model, HipimsIrmModel):
                raise TypeError("model_factory must return a HipimsIrmModel")
            if current_state is not None and current_state.size != model.state_size:
                raise ValueError(
                    f"continuation state size {current_state.size} does not match model state size {model.state_size}"
                )
            if resumed_state_names is not None:
                if resumed_state_names != list(model.state_names):
                    raise ValueError("continuation checkpoint state_names do not match model state names")
                resumed_state_names = None
            solution = solve_periodic_hipims(model, initial_state=current_state, **kwargs)
        except HipimsPeriodicSolveError as exc:
            snapshot_state = exc.last_state if exc.last_state is not None else current_state
            attempts.append(
                ContinuationAttempt(
                    parameter_value=float(next_parameter),
                    status="non_physical" if exc.event else "integration_failed_or_not_converged",
                    converged=False,
                    elapsed_s=_time.perf_counter() - t0,
                    n_periods=None,
                    error_type=type(exc).__name__,
                    error_message=str(exc),
                    event=exc.event,
                    period_index=exc.period_index,
                    last_time_s=exc.last_time_s,
                    last_state=None if snapshot_state is None else tuple(float(v) for v in snapshot_state),
                )
            )
            if len(attempts) == 1 and next_parameter == start_value:
                message = f"continuation baseline parameter {start_value:g} failed: {exc}"
                break
            step *= 0.5
            if step < min_step_value:
                message = (
                    f"continuation stopped before target {target_value:g}: failed at parameter {next_parameter:g} "
                    f"and step {step:.3e} < min_step {min_step_value:.3e}"
                )
                break
            continue
        except Exception as exc:
            attempts.append(
                ContinuationAttempt(
                    parameter_value=float(next_parameter),
                    status="error",
                    converged=False,
                    elapsed_s=_time.perf_counter() - t0,
                    error_type=type(exc).__name__,
                    error_message=str(exc),
                )
            )
            step *= 0.5
            if step < min_step_value:
                message = f"continuation stopped on error at parameter {next_parameter:g}: {exc}"
                break
            continue
        summary = {key: solution.summary.get(key) for key in selected_keys}
        attempts.append(
            ContinuationAttempt(
                parameter_value=float(next_parameter),
                status="converged",
                converged=True,
                elapsed_s=_time.perf_counter() - t0,
                n_periods=int(solution.n_periods),
                selected_summary=summary,
            )
        )
        last_solution = solution
        last_converged_parameter = float(next_parameter)
        current_state = solution.final_state.copy()
        pending_target = float(next_parameter)
        have_progress = True
        if checkpoint is not None:
            _write_continuation_checkpoint(
                checkpoint,
                start_parameter=start_value,
                target_parameter=target_value,
                parameter=float(next_parameter),
                state=current_state,
                n_periods=int(solution.n_periods),
                state_names=model.state_names,
                model=model,
            )
            checkpoint_saves += 1
        step = min(step * 1.5, max_step_value)
        if abs(target_value - pending_target) <= 1.0e-15 * max(1.0, abs(target_value)):
            converged = True
            message = f"continuation reached target parameter {target_value:g}"
            break
    else:
        message = f"continuation stopped after max_total_attempts={max_total_attempts}"
    if not converged and not message:
        message = "continuation did not reach target"
    return ContinuationResult(
        attempts=tuple(attempts),
        converged=bool(converged),
        start_parameter=start_value,
        target_parameter=target_value,
        reached_parameter=float(last_converged_parameter),
        last_converged_solution=last_solution,
        last_converged_state=current_state,
        message=message,
        resumed_from_parameter=resumed_from_parameter,
        checkpoint_saves=int(checkpoint_saves),
    )
