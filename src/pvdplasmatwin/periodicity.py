"""Explicit periodicity metadata builder and strict resolver (Phase 16C WP4).

A state is a complete period only when its provenance declares periodic
metadata that is internally consistent with its time grid and the selected
samples cover the whole grid.  Missing or transient metadata never yields a
complete-period label.
"""

from __future__ import annotations

import math
import numbers
from typing import Any, Mapping, Sequence

import numpy as np

PERIODICITY_METADATA_SCHEMA = "pvdplasmatwin_periodicity_metadata"
PERIODICITY_METADATA_VERSION = "0.1.0"
_PERIOD_MATCH_RTOL = 1.0e-6
_PERIOD_MATCH_ATOL = 1.0e-12


def build_periodicity_metadata(
    time_s: Sequence[float],
    *,
    is_periodic: bool,
    periodic_converged: bool | None = None,
    period_s: float | None = None,
    n_periods_iterated: int | None = None,
    source: str = "unspecified",
    complete_period: bool | None = None,
    warnings: Sequence[str] | None = None,
    extra: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build canonical periodicity metadata from the state's full time grid."""
    grid = [float(value) for value in time_s]
    if not grid:
        raise ValueError("time_s must be non-empty to build periodicity metadata")
    if not all(math.isfinite(value) for value in grid):
        raise ValueError("time_s must contain only finite values")
    if any(b <= a for a, b in zip(grid[:-1], grid[1:])):
        raise ValueError("time_s must be strictly increasing to build periodicity metadata")
    span = grid[-1] - grid[0]
    resolved_period = period_s
    warnings_list = list(warnings or [])
    if is_periodic:
        if resolved_period is None:
            if span <= 0.0:
                raise ValueError("periodic metadata requires period_s > 0 or a non-zero time span")
            resolved_period = span
            warnings_list.append("period_s derived from full time grid span for explicit periodic metadata")
        resolved_period = float(resolved_period)
        if not math.isfinite(resolved_period) or resolved_period <= 0.0:
            raise ValueError("period_s must be finite and > 0 for periodic states")
    elif resolved_period is not None:
        resolved_period = float(resolved_period)
        if not math.isfinite(resolved_period) or resolved_period <= 0.0:
            raise ValueError("period_s must be finite and > 0 when provided")
    if complete_period is None:
        complete_period = bool(
            is_periodic
            and periodic_converged is not False
            and resolved_period is not None
            and span > 0.0
            and math.isclose(span, resolved_period, rel_tol=_PERIOD_MATCH_RTOL, abs_tol=_PERIOD_MATCH_ATOL)
        )
    else:
        complete_period = bool(complete_period)
    if complete_period and not is_periodic:
        raise ValueError("complete_period cannot be true when is_periodic is false")
    payload: dict[str, Any] = {
        "schema": PERIODICITY_METADATA_SCHEMA,
        "schema_version": PERIODICITY_METADATA_VERSION,
        "is_periodic": bool(is_periodic),
        "complete_period": complete_period,
        "period_s": resolved_period,
        "time_grid_s": grid,
        "time_grid_start_s": grid[0],
        "time_grid_end_s": grid[-1],
        "time_span_s": span,
        "periodic_converged": None if periodic_converged is None else bool(periodic_converged),
        "n_periods_iterated": None if n_periods_iterated is None else int(n_periods_iterated),
        "source": str(source),
        "warnings": sorted(set(str(item) for item in warnings_list)),
    }
    if extra:
        for key, value in extra.items():
            if key not in payload:
                payload[str(key)] = value
    return payload


def resolve_state_periodicity(
    state: Any,
    selected_time_indices: Sequence[int],
) -> dict[str, Any]:
    """Strictly resolve whether the selected state samples are a complete period.

    ``complete_period`` is true only with explicit, consistent metadata:
    schema/version present and supported, ``is_periodic=true``, explicit
    boolean ``periodic_converged=true``, explicit boolean
    ``complete_period=true``, ``period_s`` matching a non-zero time-grid span,
    declared ``time_grid_s`` matching the state grid, and all state time
    indices selected.  Ordinary transients without periodic metadata always
    resolve to ``complete_period=false, period_s=None``.
    """
    n_times = int(state.n_times)
    selected = [int(index) for index in selected_time_indices]
    reasons: list[str] = []
    warnings: list[str] = []
    metadata: Mapping[str, Any] | None = None
    provenance = state.provenance if isinstance(state.provenance, Mapping) else {}
    applicability = state.applicability if isinstance(state.applicability, Mapping) else {}
    candidate = provenance.get("periodicity")
    metadata_source = "provenance.periodicity"
    if candidate is None and isinstance(applicability, Mapping):
        candidate = applicability.get("periodicity")
        metadata_source = "applicability.periodicity"
    if isinstance(candidate, Mapping):
        metadata = candidate
    else:
        metadata_source = "missing"
        reasons.append("periodicity_metadata_missing")

    declared_is_periodic = False
    declared_converged: bool | None = None
    declared_period_s: float | None = None
    grid_matches: bool | None = None
    n_periods_iterated: int | None = None
    if metadata is not None:
        if metadata.get("schema") != PERIODICITY_METADATA_SCHEMA:
            reasons.append("metadata_schema_invalid")
        if metadata.get("schema_version") != PERIODICITY_METADATA_VERSION:
            reasons.append("metadata_schema_version_unsupported")
        declared_is_periodic = metadata.get("is_periodic") is True
        if not declared_is_periodic:
            reasons.append("metadata_is_periodic_not_true")
        raw_converged = metadata.get("periodic_converged")
        if raw_converged is None:
            reasons.append("metadata_periodic_converged_missing")
        elif not isinstance(raw_converged, bool):
            reasons.append("metadata_periodic_converged_not_boolean")
        else:
            declared_converged = raw_converged
            if not declared_converged:
                reasons.append("metadata_periodic_converged_false")
        raw_complete = metadata.get("complete_period")
        if raw_complete is False:
            reasons.append("metadata_complete_period_false")
        elif raw_complete is not True:
            reasons.append("metadata_complete_period_not_true")
        raw_period = metadata.get("period_s")
        if raw_period is None:
            reasons.append("metadata_period_s_missing")
        elif isinstance(raw_period, bool) or not isinstance(raw_period, numbers.Real):
            reasons.append("metadata_period_s_not_numeric")
        else:
            try:
                declared_period_s = float(raw_period)
            except (TypeError, ValueError):
                declared_period_s = None
                reasons.append("metadata_period_s_not_numeric")
            if declared_period_s is not None and (
                not math.isfinite(declared_period_s) or declared_period_s <= 0.0
            ):
                reasons.append("metadata_period_s_invalid")
                declared_period_s = None
        raw_n_periods = metadata.get("n_periods_iterated")
        if raw_n_periods is None:
            warnings.append("n_periods_iterated not declared in periodicity metadata")
        elif (
            isinstance(raw_n_periods, bool)
            or not isinstance(raw_n_periods, numbers.Integral)
            or int(raw_n_periods) < 0
        ):
            reasons.append("metadata_n_periods_iterated_invalid")
        else:
            n_periods_iterated = int(raw_n_periods)
        state_grid = np.asarray(state.time_s, dtype=float)
        raw_grid = metadata.get("time_grid_s")
        if raw_grid is None:
            grid_matches = False
            reasons.append("metadata_time_grid_missing")
        elif not isinstance(raw_grid, (list, tuple, np.ndarray)):
            grid_matches = False
            reasons.append("metadata_time_grid_shape_or_finiteness_mismatch")
        else:
            grid_array: np.ndarray | None = None
            try:
                if isinstance(raw_grid, np.ndarray):
                    if raw_grid.dtype.kind not in "iuf":
                        raise TypeError("non-numeric time_grid_s dtype")
                    grid_array = raw_grid.astype(float)
                else:
                    if any(
                        isinstance(value, bool) or not isinstance(value, numbers.Real)
                        for value in raw_grid
                    ):
                        raise TypeError("non-numeric time_grid_s entry")
                    grid_array = np.asarray([float(value) for value in raw_grid], dtype=float)
            except (TypeError, ValueError):
                grid_array = None
            if (
                grid_array is None
                or grid_array.ndim != state_grid.ndim
                or grid_array.shape != state_grid.shape
                or not np.all(np.isfinite(grid_array))
            ):
                grid_matches = False
                reasons.append("metadata_time_grid_shape_or_finiteness_mismatch")
            elif not np.allclose(
                grid_array, state_grid, rtol=_PERIOD_MATCH_RTOL, atol=_PERIOD_MATCH_ATOL
            ):
                grid_matches = False
                reasons.append("metadata_time_grid_values_mismatch_state")
            else:
                grid_matches = True
        if grid_matches and state_grid.size >= 2:
            span = float(state_grid[-1] - state_grid[0])
            for field_name, expected in (
                ("time_grid_start_s", float(state_grid[0])),
                ("time_grid_end_s", float(state_grid[-1])),
                ("time_span_s", span),
            ):
                if field_name not in metadata or metadata.get(field_name) is None:
                    reasons.append(f"metadata_{field_name}_missing")
                    continue
                raw_value = metadata.get(field_name)
                if isinstance(raw_value, bool) or not isinstance(raw_value, numbers.Real):
                    reasons.append(f"metadata_{field_name}_not_numeric")
                    continue
                value = float(raw_value)
                if not math.isfinite(value) or not math.isclose(
                    value, expected, rel_tol=_PERIOD_MATCH_RTOL, abs_tol=_PERIOD_MATCH_ATOL
                ):
                    reasons.append(f"metadata_{field_name}_mismatch")

    state_grid = np.asarray(state.time_s, dtype=float)
    span = float(state_grid[-1] - state_grid[0]) if state_grid.size >= 2 else 0.0
    if declared_period_s is not None:
        if span <= 0.0:
            reasons.append("state_time_span_not_positive")
        elif not math.isclose(
            span, declared_period_s, rel_tol=_PERIOD_MATCH_RTOL, abs_tol=_PERIOD_MATCH_ATOL
        ):
            reasons.append("state_time_span_does_not_match_declared_period_s")

    selection_full = selected == list(range(n_times))
    if not selection_full:
        reasons.append(
            f"selected_time_indices_not_full_grid:{len(selected)}_of_{n_times}"
        )
    if selected and (any(index < 0 or index >= n_times for index in selected)):
        reasons.append("selected_time_index_out_of_range")
    complete = not reasons
    return {
        "complete_period": bool(complete),
        "period_s": declared_period_s if complete else None,
        "metadata_present": metadata is not None,
        "metadata_source": metadata_source,
        "is_periodic_declared": bool(declared_is_periodic),
        "periodic_converged": declared_converged,
        "n_periods_iterated": n_periods_iterated,
        "declared_period_s": declared_period_s,
        "state_time_span_s": span,
        "time_grid_matches_state": grid_matches,
        "selection_covers_all_times": bool(selection_full and not any(index < 0 or index >= n_times for index in selected)),
        "reasons": reasons,
        "warnings": warnings,
        "metadata": None if metadata is None else dict(metadata),
    }
