"""Phase 16A handoff of converged periodic IRM state and dynamic extensions.

The payload is an additive, self-describing handoff artifact for B-line
PlasmaState v0.2 consumers.  It does not modify the v0.1 ``PlasmaState`` schema
or any shared state/interop module; contract negotiation is documented in
``docs/interop/phase16a_b_line_handoff.md``.

The field names mirror the B-line v0.2 additive export semantics:
``gas_density_m3`` (ground Ar density), ``gas_internal_energy_density_J_m3``,
``electron_groups`` (hot+cold closes to total electron population/energy),
``species_totals_m3`` and ``level_populations_m3``.  ``Ar*`` is always an
effective lumped pool and is never placed in spectroscopic level populations.
"""

from __future__ import annotations

import math
from typing import Any, Mapping

import numpy as np

from pvdplasmatwin import __version__ as PACKAGE_VERSION
from pvdplasmatwin.discharge.checkpoint import (
    build_model_fingerprint,
    fingerprint_digest,
)
from pvdplasmatwin.state import SCHEMA_VERSION as PLASMA_STATE_SCHEMA_VERSION

HANDOFF_SCHEMA = "pvdplasmatwin_phase16a_periodic_state_handoff"
HANDOFF_VERSION = "0.1.0"
TARGET_PLASMA_STATE_CONTRACT = "PlasmaState v0.2 additive fields (read-only negotiation)"


def _jsonable(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if isinstance(value, np.ndarray):
        return _jsonable(value.tolist())
    if isinstance(value, (np.bool_, bool)):
        return bool(value)
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, (np.floating, float)):
        out = float(value)
        if not math.isfinite(out):
            return str(out)
        return out
    return value


def _list2d(array: np.ndarray) -> list[list[float]]:
    return np.asarray(array, dtype=float).tolist()


def build_periodic_state_handoff(
    model: Any,
    solution: Any,
    *,
    handoff_id: str,
    extra: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a versioned handoff from a converged periodic solution.

    Refuses non-converged or structurally inconsistent solutions.  The payload
    embeds the full model/config/waveform/target/data/version fingerprint and
    closure evidence so stale artifacts cannot be mistaken for converged ones.
    """
    if not bool(getattr(solution, "converged", False)):
        raise ValueError("only converged periodic solutions may be handed off")
    times = np.asarray(solution.time_s, dtype=float)
    states = np.asarray(solution.states, dtype=float)
    if times.ndim != 1 or times.size < 2 or np.any(np.diff(times) <= 0.0):
        raise ValueError("solution.time_s must be a strictly increasing 1-D grid")
    if states.ndim != 2 or states.shape != (times.size, int(model.state_size)):
        raise ValueError(
            f"solution.states shape {states.shape} does not match time grid/model state size"
        )
    if tuple(solution.state_names) != tuple(model.state_names):
        raise ValueError("solution state names do not match model state names")
    if not np.all(np.isfinite(states)) or not np.all(np.isfinite(times)):
        raise ValueError("solution states/time contain non-finite values")
    if abs(float(times[0])) > 1.0e-15 or abs(float(times[-1]) - float(solution.period_s)) > 1.0e-9:
        raise ValueError("handoff requires a full period time grid from 0 to period_s")
    params = model.params
    diag = solution.diagnostics
    n_times = times.size

    species: dict[str, dict[str, Any]] = {}
    ground_ar = np.column_stack([states[:, 0], states[:, 5]])
    species["Ar"] = {"values_m3": _list2d(ground_ar)}
    ar_plus = np.column_stack([states[:, 1], states[:, 6]])
    species["Ar+"] = {"values_m3": _list2d(ar_plus)}
    metal_neutral = np.column_stack([states[:, 2], states[:, 7]])
    species[model.target.neutral_species_id] = {
        "values_m3": _list2d(metal_neutral),
        "semantics": "ground-state species density per PlasmaState v0.1/v0.2 canonical registry",
    }
    metal_ion = np.column_stack([states[:, 3], states[:, 8]])
    species[model.target.ion_species_id] = {"values_m3": _list2d(metal_ion)}
    electron_density = np.column_stack([states[:, 1] + states[:, 3], states[:, 6] + states[:, 8]])
    total_energy = np.column_stack([states[:, 4], states[:, 9]])
    te = np.column_stack(
        [
            (2.0 / (3.0 * 1.602176634e-19)) * states[:, 4] / electron_density[:, 0],
            (2.0 / (3.0 * 1.602176634e-19)) * states[:, 9] / electron_density[:, 1],
        ]
    )

    gas_density = None
    gas_temperature = None
    gas_internal_energy = None
    ar_star_density = None
    electron_groups = None
    level_populations: dict[str, dict[str, Any]] | None = None
    species_totals: dict[str, Any] = {
        "Ar_total_neutral": _list2d(ground_ar),
        "Ar_total_ion": _list2d(ar_plus),
        "Ar_total": _list2d(ground_ar + ar_plus),
    }
    if "Ar_total" in species_totals and model.target.neutral_species_id != "Ar":
        symbol = model.target.neutral_species_id.rstrip("+*")
        neutral_total = metal_neutral.copy()
        ion_total = metal_ion.copy()
        if params.metal_level_model == "resolved_cu":
            cu_2d5 = np.column_stack([states[:, 10], states[:, 12]])
            cu_2d3 = np.column_stack([states[:, 11], states[:, 13]])
            cu_2p = np.column_stack(
                [
                    diag["cu_2p_density_ir_m3"].to_numpy(dtype=float),
                    diag["cu_2p_density_bulk_m3"].to_numpy(dtype=float),
                ]
            )
            neutral_total = metal_neutral + cu_2d5 + cu_2d3 + cu_2p
            level_populations = {
                "Cu": {
                    "2S1_2_ground": _list2d(metal_neutral),
                    "2D5_2": _list2d(cu_2d5),
                    "2D3_2": _list2d(cu_2d3),
                    "2P": _list2d(cu_2p),
                }
            }
        species_totals[f"{symbol}_total_neutral"] = _list2d(neutral_total)
        species_totals[f"{symbol}_total_ion"] = _list2d(ion_total)
        species_totals["metal_total_neutral"] = _list2d(neutral_total)
        species_totals["metal_total_ion"] = _list2d(ion_total)

    if params.couple_neutral_gas_dynamic:
        gas_density = np.zeros((n_times, 2), dtype=float)
        gas_temperature = np.zeros((n_times, 2), dtype=float)
        gas_internal_energy = np.zeros((n_times, 2), dtype=float)
        gas_balance_residual = np.zeros((n_times, 2), dtype=float)
        for index in range(n_times):
            quantities = model.state_quantities(states[index])
            gas_density[index, :] = np.asarray(quantities["ground_ar_density_m3"], dtype=float)
            gas_temperature[index, :] = np.asarray(quantities["gas_temperature_K"], dtype=float)
            gas_internal_energy[index, :] = np.asarray(
                quantities["gas_internal_energy_density_J_m3"], dtype=float
            )
            _, terms = model.rhs_and_balance(float(times[index]), states[index])
            gas_balance_residual[index, 0] = float(
                terms.get("gas_energy_balance_residual_ir_W_m3", 0.0)
            )
            gas_balance_residual[index, 1] = float(
                terms.get("gas_energy_balance_residual_bulk_W_m3", 0.0)
            )
    else:
        gas_balance_residual = None

    slices = getattr(model, "_extension_slices", {}) or {}
    if params.couple_ar_star_penning:
        star_slice = slices.get("ar_star")
        if star_slice is None:
            raise ValueError("Ar*/Penning enabled but model has no ar_star extension slice")
        ar_star_density = np.column_stack(
            [states[:, star_slice.start], states[:, star_slice.stop - 1]]
        )
        species["Ar*"] = {
            "values_m3": _list2d(ar_star_density),
            "effective_lumped": True,
            "is_spectroscopic_level": False,
        }
        species_totals["Ar_total"] = _list2d(ground_ar + ar_plus + ar_star_density)

    if params.couple_two_group_electrons:
        hot_slice = slices.get("two_group_hot")
        if hot_slice is None:
            raise ValueError("two-group electrons enabled but model has no two_group_hot extension slice")
        f_hot = float(params.two_group_hot_fraction)
        hot_density = f_hot * electron_density
        cold_density = electron_density - hot_density
        hot_energy = np.column_stack(
            [states[:, hot_slice.start], states[:, hot_slice.stop - 1]]
        )
        cold_energy = np.maximum(total_energy - hot_energy, 0.0)
        hot_temperature = (2.0 / (3.0 * 1.602176634e-19)) * hot_energy / hot_density
        cold_temperature = (2.0 / (3.0 * 1.602176634e-19)) * cold_energy / cold_density
        electron_groups = {
            "model": "two_group_effective",
            "hot_density_m3": _list2d(hot_density),
            "cold_density_m3": _list2d(cold_density),
            "hot_temperature_eV": _list2d(hot_temperature),
            "cold_temperature_eV": _list2d(cold_temperature),
            "hot_energy_density_J_m3": _list2d(hot_energy),
            "cold_energy_density_J_m3": _list2d(cold_energy),
        }

    fingerprint = build_model_fingerprint(
        model,
        extra={
            "role": "phase16a_periodic_state_handoff",
            "handoff_id": str(handoff_id),
            **(dict(extra or {})),
        },
    )
    period_metrics = _jsonable(dict(getattr(solution, "period_metrics", {}) or {}))
    summary = _jsonable(dict(getattr(solution, "summary", {}) or {}))
    closure = {
        "periodic_converged": bool(solution.converged),
        "n_periods_iterated": int(solution.n_periods),
        "periodic_tolerance": float(solution.periodic_tolerance),
        "closure_tolerance": float(solution.closure_tolerance),
        "last_iteration_max_log_state_change": period_metrics.get(
            "last_iteration_max_log_state_change"
        ),
        "final_resolved_max_log_state_change": period_metrics.get(
            "final_resolved_max_log_state_change"
        ),
        "max_closure_relative": period_metrics.get("max_closure_relative"),
        "pulse_energy_imbalance_relative": period_metrics.get(
            "pulse_energy_imbalance_relative"
        ),
        "electron_particle_closure_relative": period_metrics.get(
            "electron_particle_closure_relative"
        ),
        "argon_nuclei_closure_relative": period_metrics.get("argon_nuclei_closure_relative"),
        "metal_nuclei_closure_relative": period_metrics.get("metal_nuclei_closure_relative"),
        "electron_energy_closure_relative": period_metrics.get(
            "electron_energy_closure_relative"
        ),
    }
    extension_slices = {
        str(key): {"start": int(sl.start), "stop": int(sl.stop)}
        for key, sl in sorted((getattr(model, "_extension_slices", {}) or {}).items())
    }
    omissions: list[str] = []
    if not params.couple_neutral_gas_dynamic:
        omissions.append("dynamic neutral gas extension disabled in this model")
    if not params.couple_ar_star_penning:
        omissions.append("Ar*/Penning extension disabled in this model")
    if not params.couple_two_group_electrons:
        omissions.append("two-group electron extension disabled in this model")
    if params.metal_level_model != "resolved_cu":
        omissions.append("resolved Cu level populations not active for this target/model")

    payload = {
        "schema": HANDOFF_SCHEMA,
        "schema_version": HANDOFF_VERSION,
        "handoff_id": str(handoff_id),
        "package_version": str(PACKAGE_VERSION),
        "plasma_state_schema_version_on_branch": str(PLASMA_STATE_SCHEMA_VERSION),
        "target_consumer_contract": TARGET_PLASMA_STATE_CONTRACT,
        "source": {
            "branch": "feat/phase16a-physics",
            "phase": "Phase 16A Integrated PVD Physics Engine",
            "model_class": type(model).__name__,
            "target_symbol": model.target.neutral_species_id.rstrip("+*"),
            "device_validation_eligible": False,
            "published_fit_scope": bool(summary.get("credible_for_full_period_published_fit_scope", False)),
            "published_fit_scope_note": (
                "published-fit full-period credibility is not claimed; low-Te extension or "
                "rate-validity flags in closure/summary remain authoritative"
            ),
        },
        "periodicity": {
            "period_s": float(solution.period_s),
            "time_grid_s": _list2d(times),
            "state_names": [str(name) for name in model.state_names],
            "states": _list2d(states),
            "extension_slices": extension_slices,
            "periodic_converged": bool(solution.converged),
            "n_periods_iterated": int(solution.n_periods),
        },
        "derived": {
            "zones": ["IR", "bulk"],
            "ground_ar_density_m3": _list2d(ground_ar),
            "gas_density_m3": None if gas_density is None else _list2d(gas_density),
            "gas_temperature_K": None if gas_temperature is None else _list2d(gas_temperature),
            "gas_internal_energy_density_J_m3": (
                None if gas_internal_energy is None else _list2d(gas_internal_energy)
            ),
            "gas_energy_balance_residual_W_m3": (
                None if gas_balance_residual is None else _list2d(gas_balance_residual)
            ),
            "ar_star_density_m3": None if ar_star_density is None else _list2d(ar_star_density),
            "electron_density_m3": _list2d(electron_density),
            "electron_temperature_eV": _list2d(te),
            "electron_energy_density_J_m3": _list2d(total_energy),
            "electron_groups": electron_groups,
            "species": species,
            "species_totals_m3": species_totals,
            "level_populations_m3": level_populations,
        },
        "closure": {
            **closure,
            "summary_credibility": _jsonable(summary.get("credibility") or {}),
            "published_fit_scope_full_period": bool(
                summary.get("credible_for_full_period_published_fit_scope", False)
            ),
            "low_temperature_rate_model": str(params.low_te_collision_model),
            "omissions": omissions,
        },
        "semantic_guards": {
            "device_validation_eligible": False,
            "published_fit_scope_claimed": False,
            "ar_star_is_effective_lumped": True,
            "ar_star_allowed_in_level_populations": False,
            "plasma_state_v01_schema_unchanged": True,
            "b_line_ui_modified_by_phase16a": False,
        },
        "fingerprint": fingerprint,
        "fingerprint_sha256": fingerprint_digest(fingerprint),
    }
    return payload


def _array_from_json(value: Any, name: str) -> np.ndarray:
    arr = np.asarray(value, dtype=float)
    if arr.ndim != 2 or arr.shape[1] != 2 or arr.shape[0] < 2:
        raise ValueError(f"{name} must be a 2-D array with shape (n_times, 2)")
    if not np.all(np.isfinite(arr)):
        raise ValueError(f"{name} contains non-finite values")
    return arr


def validate_handoff_payload(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Self-contained validation of a Phase 16A handoff artifact."""
    failures: list[str] = []

    def check(condition: bool, message: str) -> None:
        if not condition:
            failures.append(message)

    check(payload.get("schema") == HANDOFF_SCHEMA, "unexpected handoff schema")
    check(payload.get("schema_version") == HANDOFF_VERSION, "unexpected handoff version")
    fp = payload.get("fingerprint")
    fp_sha = payload.get("fingerprint_sha256")
    check(isinstance(fp, Mapping) and isinstance(fp_sha, str), "missing fingerprint")
    if isinstance(fp, Mapping) and isinstance(fp_sha, str):
        try:
            check(fingerprint_digest(fp) == fp_sha, "fingerprint digest mismatch")
        except Exception:  # noqa: BLE001
            failures.append("fingerprint is not canonicalizable")
        check(bool(fp.get("package_version")), "fingerprint lacks package version")
        check(bool(fp.get("params")), "fingerprint lacks model parameters")
        check(bool(fp.get("waveform")), "fingerprint lacks waveform hash metadata")
        check(
            isinstance(fp.get("rate_datasets"), Mapping)
            and all(
                entry is None or bool(entry.get("manifest_sha256"))
                for entry in fp.get("rate_datasets", {}).values()
            ),
            "fingerprint lacks rate dataset hashes",
        )
    guards = payload.get("semantic_guards") or {}
    check(guards.get("device_validation_eligible") is False, "device validation must remain False")
    check(guards.get("published_fit_scope_claimed") is False, "published fit scope must not be claimed")
    check(guards.get("ar_star_is_effective_lumped") is True, "Ar* must be marked effective lumped")
    check(
        guards.get("ar_star_allowed_in_level_populations") is False,
        "Ar* must not be allowed in level populations",
    )
    check(
        guards.get("plasma_state_v01_schema_unchanged") is True,
        "v0.1 PlasmaState schema must remain unchanged",
    )
    periodicity = payload.get("periodicity") or {}
    derived = payload.get("derived") or {}
    closure = payload.get("closure") or {}
    check(periodicity.get("periodic_converged") is True, "handoff solution is not periodic-converged")
    period_s = float(periodicity.get("period_s", float("nan")))
    times = np.asarray(periodicity.get("time_grid_s", []), dtype=float)
    states = np.asarray(periodicity.get("states", []), dtype=float)
    state_names = list(periodicity.get("state_names", []))
    if times.ndim != 1 or times.size < 2 or not np.all(np.isfinite(times)):
        failures.append("periodicity.time_grid_s must be finite with at least two samples")
    else:
        check(abs(float(times[0])) <= 1.0e-15, "time grid must start at 0")
        check(abs(float(times[-1]) - period_s) <= 1.0e-9 * max(period_s, 1.0), "time grid must end at period")
        check(bool(np.all(np.diff(times) > 0.0)), "time grid must be strictly increasing")
    if states.ndim != 2 or states.shape[0] != times.size or states.shape[1] != len(state_names):
        failures.append("states shape does not match time grid and state names")
    elif not np.all(np.isfinite(states)):
        failures.append("states contain non-finite values")
    else:
        for index, name in enumerate(state_names):
            if "ar_star_density" in name:
                check(bool(np.all(states[:, index] >= 0.0)), f"{name} must be >= 0")
            else:
                check(bool(np.all(states[:, index] > 0.0)), f"{name} must be > 0")
            if "hot_electron_energy_density" in name:
                parent_name = name.replace(
                    "hot_electron_energy_density", "electron_energy_density"
                )
                if parent_name in state_names:
                    parent = states[:, state_names.index(parent_name)]
                    check(
                        bool(np.all(states[:, index] < parent)),
                        f"{name} must be strictly below total electron energy density",
                    )
    tolerance = float(closure.get("periodic_tolerance", float("nan")))
    closure_tol = float(closure.get("closure_tolerance", float("nan")))
    max_log = float(closure.get("final_resolved_max_log_state_change", float("inf")))
    last_log_raw = closure.get("last_iteration_max_log_state_change")
    if last_log_raw is not None:
        last_log = float(last_log_raw)
        check(
            math.isfinite(tolerance) and math.isfinite(last_log) and last_log <= tolerance,
            "iteration log state change exceeds tolerance",
        )
        check(
            math.isfinite(tolerance) and math.isfinite(max_log) and max_log <= tolerance,
            "final resolved log state change exceeds periodic tolerance",
        )
    else:
        check(
            math.isfinite(tolerance) and max_log <= tolerance,
            "final log state change exceeds tolerance",
        )
    max_closure = float(closure.get("max_closure_relative", float("inf")))
    pulse_imbalance = float(closure.get("pulse_energy_imbalance_relative", float("inf")))
    check(math.isfinite(closure_tol) and max_closure <= closure_tol, "closure residual exceeds tolerance")
    check(
        math.isfinite(closure_tol) and pulse_imbalance <= closure_tol,
        "pulse energy imbalance exceeds tolerance",
    )

    electron_density = None
    electron_energy = None
    try:
        electron_density = _array_from_json(derived.get("electron_density_m3"), "electron_density_m3")
        electron_energy = _array_from_json(
            derived.get("electron_energy_density_J_m3"), "electron_energy_density_J_m3"
        )
        check(bool(np.all(electron_density > 0.0)), "electron density must be > 0")
        check(bool(np.all(electron_energy > 0.0)), "electron energy density must be > 0")
    except ValueError as exc:
        failures.append(str(exc))

    gas_density = derived.get("gas_density_m3")
    gas_temperature = derived.get("gas_temperature_K")
    gas_energy = derived.get("gas_internal_energy_density_J_m3")
    if gas_density is not None:
        try:
            gas_density_arr = _array_from_json(gas_density, "gas_density_m3")
            gas_temperature_arr = _array_from_json(gas_temperature, "gas_temperature_K")
            gas_energy_arr = _array_from_json(
                gas_energy, "gas_internal_energy_density_J_m3"
            )
            check(bool(np.all(gas_density_arr > 0.0)), "gas density must be > 0")
            check(bool(np.all(gas_temperature_arr > 0.0)), "gas temperature must be > 0")
            check(bool(np.all(gas_energy_arr > 0.0)), "gas internal energy must be > 0")
            if electron_density is not None and gas_density_arr.shape == electron_density.shape:
                check(True, "gas shape aligned")
            else:
                failures.append("gas fields shape do not match time grid")
            residual = derived.get("gas_energy_balance_residual_W_m3")
            if residual is not None:
                residual_arr = _array_from_json(residual, "gas_energy_balance_residual_W_m3")
                scale = max(float(np.max(np.abs(gas_energy_arr))) / max(period_s, 1.0e-30), 1.0)
                check(
                    float(np.max(np.abs(residual_arr))) <= 1.0e-9 * max(scale, 1.0),
                    "gas energy ledger residual exceeds tolerance",
                )
        except ValueError as exc:
            failures.append(str(exc))

    ar_star = derived.get("ar_star_density_m3")
    if ar_star is not None:
        try:
            ar_star_arr = _array_from_json(ar_star, "ar_star_density_m3")
            check(bool(np.all(ar_star_arr >= 0.0)), "Ar* density must be >= 0")
            level_pop = derived.get("level_populations_m3")
            if isinstance(level_pop, Mapping):
                for species_levels in level_pop.values():
                    if isinstance(species_levels, Mapping):
                        check(
                            "Ar*" not in species_levels and "Ar_star" not in species_levels,
                            "Ar* must not be mapped into spectroscopic level populations",
                        )
        except ValueError as exc:
            failures.append(str(exc))

    groups = derived.get("electron_groups")
    if groups is not None and electron_density is not None and electron_energy is not None:
        try:
            hot_n = _array_from_json(groups.get("hot_density_m3"), "hot_density_m3")
            cold_n = _array_from_json(groups.get("cold_density_m3"), "cold_density_m3")
            hot_w = _array_from_json(
                groups.get("hot_energy_density_J_m3"), "hot_energy_density_J_m3"
            )
            cold_w = _array_from_json(
                groups.get("cold_energy_density_J_m3"), "cold_energy_density_J_m3"
            )
            hot_t = _array_from_json(groups.get("hot_temperature_eV"), "hot_temperature_eV")
            cold_t = _array_from_json(groups.get("cold_temperature_eV"), "cold_temperature_eV")
            check(bool(np.all(hot_n > 0.0)) and bool(np.all(cold_n > 0.0)), "group densities must be > 0")
            check(bool(np.all(hot_w > 0.0)) and bool(np.all(cold_w > 0.0)), "group energies must be > 0")
            check(bool(np.all(hot_t > 0.0)) and bool(np.all(cold_t > 0.0)), "group temperatures must be > 0")
            dens_rel = float(
                np.max(np.abs((hot_n + cold_n) - electron_density) / np.maximum(electron_density, 1.0e-300))
            )
            energy_rel = float(
                np.max(np.abs((hot_w + cold_w) - electron_energy) / np.maximum(electron_energy, 1.0e-300))
            )
            check(dens_rel <= 1.0e-9, f"hot+cold density does not close to total ({dens_rel:.3e})")
            check(energy_rel <= 1.0e-9, f"hot+cold energy does not close to total ({energy_rel:.3e})")
            if (hot_n + cold_n).shape == electron_density.shape:
                check(True, "group shape aligned")
            else:
                failures.append("electron_groups shape does not match electron density")
        except ValueError as exc:
            failures.append(str(exc))
    elif groups is not None:
        failures.append("electron groups present without electron totals")

    closure_ok = bool(closure.get("periodic_converged")) and not failures
    return {
        "ok": closure_ok,
        "failures": failures,
        "schema": payload.get("schema"),
        "schema_version": payload.get("schema_version"),
        "handoff_id": payload.get("handoff_id"),
        "has_gas_extension": gas_density is not None,
        "has_ar_star_extension": ar_star is not None,
        "has_two_group_extension": groups is not None,
        "has_resolved_level_populations": derived.get("level_populations_m3") is not None,
        "fingerprint_sha256": fp_sha,
    }
