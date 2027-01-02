"""Export W2/W3 pure-Ar global-model results to PlasmaState v0.1.

Mapping summary
---------------
- Single zone ``chamber`` with model volume and effective wall-loss area.
- ``electron_density_m3`` = n_e; ``species/Ar`` = ground Ar; ``species/Ar+`` = n_e
  (quasineutrality n_i = n_e); ``species/Ar*`` only when the effective lumped
  excited pool is enabled.
- ``electron_temperature_eV`` and ``mean_electron_energy_eV = 1.5 Te``.
- Steady states carry a Maxwellian EEDF at Te.  Transient states leave ``eedf``
  empty because PlasmaState v0.1 stores only one EEDF (per-time EEDF requires a
  future schema version).
- Mode A: direct absorbed power.  Mode B: minimal DC electrical input
  ``P_abs = eta_abs * |V| * I`` which must match the model's absorbed power.
- Mode C: assimilated/model-constrained state from Phase 5 multi-observation
  inference; power input is the assimilated absorbed power and uncertainty may
  be propagated from parameter covariance (provenance records the assimilation).
- ``uncertainty`` is an optional caller-supplied mapping; no calibrated
  uncertainty model exists yet in Phase 1 (solver residual is stored in
  provenance, not disguised as an uncertainty).
"""

from __future__ import annotations

from dataclasses import asdict
from datetime import datetime, timezone
import math
from typing import Any, Mapping, Sequence

import numpy as np

from pvdplasmatwin import __version__
from pvdplasmatwin.capabilities import capability_reference
from pvdplasmatwin.constants import KB_J_PER_K
from pvdplasmatwin.data.credibility import (
    assemble_model_credibility,
    portable_manifest_path,
)
from pvdplasmatwin.discharge.global_ar import ArGlobalModel
from pvdplasmatwin.discharge.global_ar_metal import ArMetalGlobalModel
from pvdplasmatwin.discharge.irm import HipimsIrmModel
from pvdplasmatwin.discharge.irm_solver import HipimsPeriodicSolution
from pvdplasmatwin.discharge.metal_solver import (
    ArMetalSteadySolution,
    ArMetalTransientSolution,
)
from pvdplasmatwin.discharge.power import absorbed_power_from_electrical
from pvdplasmatwin.discharge.solver import SteadySolution, TransientSolution
from pvdplasmatwin.periodicity import build_periodicity_metadata
from pvdplasmatwin.state import (
    SCHEMA_VERSION,
    PlasmaState,
    Zone,
    get_species_spec,
    maxwellian_eedf,
)

EXPORT_MODES = ("A", "B", "C")


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _normalize_mode(mode: str) -> str:
    text = str(mode).strip().upper()
    if text not in EXPORT_MODES:
        raise ValueError(f"mode must be one of {EXPORT_MODES}, got {mode!r}")
    return text


def _timeseries_2d(value, name: str, n_times: int, *, nonnegative: bool = False) -> np.ndarray:
    arr = np.asarray(value, dtype=float)
    if arr.ndim == 0:
        arr = np.full((n_times, 1), float(arr), dtype=float)
    elif arr.ndim == 1:
        if arr.size != n_times:
            raise ValueError(f"{name} 1-D input must have length {n_times}; got {arr.size}")
        arr = arr.reshape(n_times, 1)
    elif arr.shape != (n_times, 1):
        raise ValueError(f"{name} must be a scalar, length-{n_times} vector or ({n_times}, 1) array")
    if not np.all(np.isfinite(arr)):
        raise ValueError(f"{name} must be finite")
    if nonnegative and np.any(arr < 0.0):
        raise ValueError(f"{name} must be non-negative")
    return arr


def _dataset_provenance(rates) -> dict[str, Any]:
    return {
        "dataset_id": rates.dataset_id,
        "origin": rates.origin,
        "source_class": rates.source_class,
        "redistributable": bool(rates.redistributable),
        "license": dict(rates.license),
        "manifest_path": portable_manifest_path(rates.manifest_path),
        "files": [
            {
                "path": entry["path"],
                "sha256": entry["sha256"],
                "redistributable": bool(entry.get("redistributable", rates.redistributable)),
            }
            for entry in rates.files
        ],
        "validity": dict(rates.validity),
        "sources": [dict(source) for source in rates.sources],
    }


def _rates_provenance(model: ArGlobalModel) -> dict[str, Any]:
    return _dataset_provenance(model.rates)


def _within_validity(model: ArGlobalModel, te_values: np.ndarray) -> bool | None:
    validity = model.rates_validity_electron_temperature_eV
    if validity is None:
        return None
    return bool(np.all((te_values >= validity[0]) & (te_values <= validity[1])))


def _build_state(
    model: ArGlobalModel,
    *,
    kind: str,
    states: np.ndarray,
    time_s: np.ndarray,
    te_values: np.ndarray,
    mean_energy_values: np.ndarray,
    eedf,
    mode: str,
    state_id: str | None,
    voltage_V,
    current_A,
    power_coupling_efficiency: float,
    uncertainty: Mapping[str, Any] | None,
    applicability: Mapping[str, Any] | None,
    provenance_extra: Mapping[str, Any] | None,
    solution_provenance: Mapping[str, Any],
) -> PlasmaState:
    if not isinstance(model, ArGlobalModel):
        raise TypeError("model must be an ArGlobalModel")
    mode_norm = _normalize_mode(mode)
    n_times = int(time_s.size)
    if states.ndim != 2 or states.shape[0] != n_times or states.shape[1] != model.state_size:
        raise ValueError(f"states shape {states.shape} is incompatible with time grid and model")

    params = model.params
    params_dict = asdict(params)
    eedf_source = eedf is not None
    eta = float(power_coupling_efficiency)
    if mode_norm == "B":
        if voltage_V is None or current_A is None:
            raise ValueError("mode 'B' requires both voltage_V and current_A (DC mean values)")
        v_arr = _timeseries_2d(voltage_V, "voltage_V", n_times)
        i_arr = _timeseries_2d(current_A, "current_A", n_times, nonnegative=True)
        p_elec = np.array(
            [absorbed_power_from_electrical(v_arr[t, 0], i_arr[t, 0], eta) for t in range(n_times)],
            dtype=float,
        )
        if not math.isclose(
            float(params.absorbed_power_W),
            float(np.mean(p_elec)),
            rel_tol=1.0e-9,
            abs_tol=1.0e-12,
        ) or np.max(np.abs(p_elec - params.absorbed_power_W)) > 1.0e-9 * max(params.absorbed_power_W, 1.0):
            raise ValueError(
                "mode 'B' electrical input does not match model absorbed_power_W: "
                f"η|V|I={float(np.mean(p_elec)):.12g} vs model {params.absorbed_power_W:.12g}"
            )
    else:
        if (voltage_V is None) != (current_A is None):
            raise ValueError("voltage_V and current_A must be provided together (or both omitted)")
        if voltage_V is not None:
            v_arr = _timeseries_2d(voltage_V, "voltage_V", n_times)
            i_arr = _timeseries_2d(current_A, "current_A", n_times, nonnegative=True)
        else:
            v_arr = None
            i_arr = None
        p_elec = None

    absorbed_power = np.full((n_times, 1), float(params.absorbed_power_W), dtype=float)
    if p_elec is not None:
        absorbed_power[:, 0] = p_elec

    species: dict[str, np.ndarray] = {
        "Ar": states[:, 1:2].copy(),
        "Ar+": states[:, 0:1].copy(),
    }
    if model.include_excited_pool:
        species["Ar*"] = states[:, 2:3].copy()

    te_arr = np.asarray(te_values, dtype=float).reshape(n_times, 1)
    mean_arr = np.asarray(mean_energy_values, dtype=float).reshape(n_times, 1)
    gas_pressure = np.full((n_times, 1), float(params.gas_pressure_Pa), dtype=float)
    gas_temperature = np.full((n_times, 1), float(params.gas_temperature_K), dtype=float)

    zone = Zone(
        id="chamber",
        volume_m3=float(params.volume_m3),
        target_area_m2=None,
        wall_loss_area_m2=float(params.effective_wall_loss_area_m2),
        description=(
            "0D global-model zone; wall_loss_area_m2 is the effective loss area "
            f"(edge_to_center_ratio={params.edge_to_center_ratio:g})"
        ),
    )

    within = _within_validity(model, te_arr[:, 0])
    credibility = assemble_model_credibility(
        ar_rates=model.rates,
        closure_parameters=params_dict,
        model_id="pure_ar_0d_global_model",
    )
    capability = capability_reference("pure_ar_0d_global_model")
    base_applicability: dict[str, Any] = {
        "status": credibility["status"],
        "model": "pure_ar_0d_global_model",
        "data_credibility": credibility,
        "model_capability": capability,
        "physical_validation": {
            "status": "not_validated",
            "validated_domain": None,
            "note": capability["physical_validation"],
        },
        "uncertainty_status": (
            "supplied_uncertainty_or_assimilation_1sigma"
            if uncertainty
            else "not_calibrated_no_measurement_uncertainty"
        ),
        "chemistry": "Ar/Ar+/e + effective_lumped_Ar*" if model.include_excited_pool else "Ar/Ar+/e",
        "eedf": "maxwellian",
        "rates_origin": model.rates.origin,
        "rates_dataset_id": model.rates.dataset_id,
        "within_rates_validity": within,
        "rates_validity_electron_temperature_eV": (
            list(model.rates_validity_electron_temperature_eV)
            if model.rates_validity_electron_temperature_eV is not None
            else None
        ),
        "electron_temperature_eV_range": [float(np.min(te_arr)), float(np.max(te_arr))],
        "validated_domain": None,
        "notes": (
            "Phase 1 pure-Ar 0D global-model output. No real-device quantitative validation; "
            "synthetic/collisional data are not evaluated experimental data."
        ),
    }
    if applicability:
        base_applicability.update(dict(applicability))

    created = _utc_now()
    if state_id is None:
        stamp = created.replace("-", "").replace(":", "")
        state_id = f"ar-global-{kind}-{stamp}"
    provenance: dict[str, Any] = {
        "producer": "pvdplasmatwin",
        "producer_version": __version__,
        "created_utc": created,
        "model": "pure_ar_0d_global_model",
        "model_kind": kind,
        "mode": mode_norm,
        "chemistry": base_applicability["chemistry"],
        "eedf": "maxwellian" if eedf_source else "not_stored_for_transient",
        "wall_loss_closure": "bohm_flux_with_explicit_effective_area_and_edge_to_center_ratio",
        "neutral_gas_closure": "linear_reservoir_exchange",
        "power_input": (
            "mode_B_dc_eta_abs_V_I"
            if mode_norm == "B"
            else ("mode_C_assimilated_absorbed_power" if mode_norm == "C" else "mode_A_direct_absorbed_power")
        ),
        "power_coupling_efficiency": eta if mode_norm == "B" else None,
        "parameters": params_dict,
        "rates": _rates_provenance(model),
        "data_credibility": credibility,
        "model_capability": capability,
        "solution": dict(solution_provenance),
        "assumptions": [
            "0D well-mixed plasma; quasineutrality n_i = n_e (Ar+ density equals electron density)",
            "Maxwellian EEDF; rate coefficients from the referenced W1 dataset",
            "Ions lost to walls recombine into ground-state Ar; electrons carry the effective wall energy",
            "Ground Ar exchanges linearly with a reservoir at gas_pressure_Pa / (kB gas_temperature_K)",
            "Absorbed power is deposited in the electron system; secondary electron/ohmic heating are not resolved separately",
            "Ar* (if present) is an effective lumped pool, not a spectroscopic level density",
        ],
        "data_sources": list(model.rates.sources),
    }
    if provenance_extra:
        provenance.update(dict(provenance_extra))

    return PlasmaState(
        state_id=state_id,
        mode=mode_norm,
        time_s=np.asarray(time_s, dtype=float),
        zones=[zone],
        species_densities_m3=species,
        electron_density_m3=states[:, 0:1].copy(),
        electron_temperature_eV=te_arr,
        mean_electron_energy_eV=mean_arr,
        eedf=eedf,
        gas_pressure_Pa=gas_pressure,
        gas_temperature_K=gas_temperature,
        voltage_V=v_arr,
        current_A=i_arr,
        absorbed_power_W=absorbed_power,
        uncertainty={} if uncertainty is None else dict(uncertainty),
        applicability=base_applicability,
        provenance=provenance,
    )


def steady_to_plasma_state(
    model: ArGlobalModel,
    steady: SteadySolution,
    *,
    mode: str = "A",
    state_id: str | None = None,
    voltage_V: float | None = None,
    current_A: float | None = None,
    power_coupling_efficiency: float = 1.0,
    uncertainty: Mapping[str, Any] | None = None,
    applicability: Mapping[str, Any] | None = None,
    provenance_extra: Mapping[str, Any] | None = None,
) -> PlasmaState:
    """Export a ``SteadySolution`` (mode A or minimal DC mode B) to PlasmaState v0.1."""
    if not isinstance(model, ArGlobalModel):
        raise TypeError("model must be an ArGlobalModel")
    if not isinstance(steady, SteadySolution):
        raise TypeError("steady must be a SteadySolution")
    te = float(steady.electron_temperature_eV)
    eedf = maxwellian_eedf(te, n_points=model.params.eedf_n_points)
    solution_provenance = {
        "solver_kind": "steady",
        "relative_residual": float(steady.relative_residual),
        "residual_tolerance": float(steady.residual_tolerance),
        "nfev": int(steady.nfev),
        "stable": bool(steady.stable),
        "max_real_eigenvalue_per_s": float(steady.max_real_eigenvalue),
        "message": steady.message,
    }
    return _build_state(
        model,
        kind="steady",
        states=steady.state.reshape(1, -1),
        time_s=np.array([0.0], dtype=float),
        te_values=np.array([te], dtype=float),
        mean_energy_values=np.array([float(steady.mean_electron_energy_eV)], dtype=float),
        eedf=eedf,
        mode=mode,
        state_id=state_id,
        voltage_V=voltage_V,
        current_A=current_A,
        power_coupling_efficiency=power_coupling_efficiency,
        uncertainty=uncertainty,
        applicability=applicability,
        provenance_extra=provenance_extra,
        solution_provenance=solution_provenance,
    )


def transient_to_plasma_state(
    model: ArGlobalModel,
    transient: TransientSolution,
    *,
    mode: str = "A",
    state_id: str | None = None,
    voltage_V: float | np.ndarray | None = None,
    current_A: float | np.ndarray | None = None,
    power_coupling_efficiency: float = 1.0,
    uncertainty: Mapping[str, Any] | None = None,
    applicability: Mapping[str, Any] | None = None,
    provenance_extra: Mapping[str, Any] | None = None,
) -> PlasmaState:
    """Export a ``TransientSolution`` (mode A or minimal DC mode B) to PlasmaState v0.1."""
    if not isinstance(model, ArGlobalModel):
        raise TypeError("model must be an ArGlobalModel")
    if not isinstance(transient, TransientSolution):
        raise TypeError("transient must be a TransientSolution")
    solution_provenance: dict[str, Any] = {
        "solver_kind": "transient",
        "nfev": int(transient.nfev),
        "method": transient.method,
        "rtol": float(transient.rtol),
        "max_step": float(transient.max_step),
        "used_log_state": bool(transient.used_log_state),
        "message": transient.message,
    }
    if transient.particle_closure_relative is not None:
        solution_provenance["max_particle_closure_relative"] = float(
            np.max(transient.particle_closure_relative)
        )
        solution_provenance["max_energy_closure_relative"] = float(
            np.max(transient.energy_closure_relative)
        )
    return _build_state(
        model,
        kind="transient",
        states=transient.states,
        time_s=transient.time_s,
        te_values=transient.electron_temperature_eV,
        mean_energy_values=transient.mean_electron_energy_eV,
        eedf=None,
        mode=mode,
        state_id=state_id,
        voltage_V=voltage_V,
        current_A=current_A,
        power_coupling_efficiency=power_coupling_efficiency,
        uncertainty=uncertainty,
        applicability=applicability,
        provenance_extra=provenance_extra,
        solution_provenance=solution_provenance,
    )


def _metal_rates_provenance(model: ArMetalGlobalModel) -> dict[str, Any]:
    return {
        "ar": _dataset_provenance(model.ar_rates),
        "metal": _dataset_provenance(model.metal_rates),
    }


def _metal_within_validity(model: ArMetalGlobalModel, te_values: np.ndarray) -> bool | None:
    validity = model.rates_validity_electron_temperature_eV
    if validity is None:
        return None
    return bool(np.all((te_values >= validity[0]) & (te_values <= validity[1])))


def _check_metal_mode_b(
    model: ArMetalGlobalModel,
    mode_norm: str,
    n_times: int,
    voltage_V,
    current_A,
    eta: float,
) -> tuple[np.ndarray | None, np.ndarray | None, np.ndarray | None]:
    if mode_norm != "B":
        if (voltage_V is None) != (current_A is None):
            raise ValueError("voltage_V and current_A must be provided together (or both omitted)")
        if voltage_V is None:
            return None, None, None
        v_arr = _timeseries_2d(voltage_V, "voltage_V", n_times)
        i_arr = _timeseries_2d(current_A, "current_A", n_times, nonnegative=True)
        return v_arr, i_arr, None
    if voltage_V is None or current_A is None:
        raise ValueError("mode 'B' requires both voltage_V and current_A (DC mean values)")
    v_arr = _timeseries_2d(voltage_V, "voltage_V", n_times)
    i_arr = _timeseries_2d(current_A, "current_A", n_times, nonnegative=True)
    p_elec = np.array(
        [absorbed_power_from_electrical(v_arr[t, 0], i_arr[t, 0], eta) for t in range(n_times)],
        dtype=float,
    )
    p_model = float(model.params.absorbed_power_W)
    if (
        not math.isclose(float(np.mean(p_elec)), p_model, rel_tol=1.0e-9, abs_tol=1.0e-12)
        or np.max(np.abs(p_elec - p_model)) > 1.0e-9 * max(p_model, 1.0)
    ):
        raise ValueError(
            "mode 'B' electrical input does not match model absorbed_power_W: "
            f"η|V|I={float(np.mean(p_elec)):.12g} vs model {p_model:.12g}"
        )
    target_current_model = float(model.target_current_from_flux_A)
    if np.max(np.abs(i_arr[:, 0] - target_current_model)) > 1.0e-9 * max(target_current_model, 1.0):
        raise ValueError(
            "mode 'B' current_A does not match target current implied by model target_ion_flux and "
            f"secondary-electron yield: I={float(np.mean(i_arr[:, 0])):.12g} A vs "
            f"e A_t (1+gamma) Gamma_t={target_current_model:.12g} A"
        )
    return v_arr, i_arr, p_elec


def _build_metal_state(
    model: ArMetalGlobalModel,
    *,
    kind: str,
    states: np.ndarray,
    time_s: np.ndarray,
    te_values: np.ndarray,
    mean_energy_values: np.ndarray,
    eedf,
    mode: str,
    state_id: str | None,
    voltage_V,
    current_A,
    power_coupling_efficiency: float,
    uncertainty: Mapping[str, Any] | None,
    applicability: Mapping[str, Any] | None,
    provenance_extra: Mapping[str, Any] | None,
    solution_provenance: Mapping[str, Any],
    additional_credibility_components: Sequence[Mapping[str, Any]] | None = None,
) -> PlasmaState:
    if not isinstance(model, ArMetalGlobalModel):
        raise TypeError("model must be an ArMetalGlobalModel")
    mode_norm = _normalize_mode(mode)
    n_times = int(time_s.size)
    if states.ndim != 2 or states.shape[0] != n_times or states.shape[1] != model.state_size:
        raise ValueError(f"states shape {states.shape} is incompatible with time grid and model")
    params = model.params
    target = model.target
    eta = float(power_coupling_efficiency)
    v_arr, i_arr, p_elec = _check_metal_mode_b(
        model, mode_norm, n_times, voltage_V, current_A, eta
    )
    if mode_norm == "A" and p_elec is not None:
        p_elec = None
    absorbed_power = np.full((n_times, 1), float(params.absorbed_power_W), dtype=float)
    if p_elec is not None:
        absorbed_power[:, 0] = p_elec

    species: dict[str, np.ndarray] = {
        "Ar": states[:, 0:1].copy(),
        "Ar+": states[:, 1:2].copy(),
        target.neutral_species_id: states[:, 2:3].copy(),
        target.ion_species_id: states[:, 3:4].copy(),
    }
    n_e = (states[:, 1] + states[:, 3]).reshape(n_times, 1).copy()
    te_arr = np.asarray(te_values, dtype=float).reshape(n_times, 1)
    mean_arr = np.asarray(mean_energy_values, dtype=float).reshape(n_times, 1)
    gas_pressure = np.full((n_times, 1), float(params.gas_pressure_Pa), dtype=float)
    gas_temperature = np.full((n_times, 1), float(params.gas_temperature_K), dtype=float)

    zone = Zone(
        id="chamber",
        volume_m3=float(params.volume_m3),
        target_area_m2=float(params.target_area_m2),
        wall_loss_area_m2=float(params.effective_wall_loss_area_m2),
        description=(
            f"0D Ar-{target.element} global-model zone; wall_loss_area_m2 is the effective loss area "
            f"(edge_to_center_ratio={params.edge_to_center_ratio:g}); target_area_m2 is the "
            "sputtering/ion-loss target area"
        ),
    )
    within = _metal_within_validity(model, te_arr[:, 0])
    chemistry = f"Ar/Ar+/{target.element}/{target.ion_species_id}/e"
    if "Ar*" in species:
        chemistry = f"Ar/Ar+/Ar*/{target.element}/{target.ion_species_id}/e"
    closure_parameters = {
        "power_coupling_efficiency_or_assumed_eta": eta,
        "gas_exchange_frequency_per_s": float(params.gas_exchange_frequency_per_s),
        "metal_loss_frequency_per_s": float(params.metal_loss_frequency_per_s),
        "edge_to_center_ratio": float(params.edge_to_center_ratio),
        "target_edge_to_center_ratio": float(params.target_edge_to_center_ratio),
        "wall_kinetic_energy_factor": float(params.wall_kinetic_energy_factor),
        "wall_sheath_energy_eV": float(params.wall_sheath_energy_eV),
        "target_ion_flux_m2_s": float(params.target_ion_flux_m2_s),
        "ion_impact_energy_eV": float(params.ion_impact_energy_eV),
    }
    credibility = assemble_model_credibility(
        ar_rates=model.ar_rates,
        metal_rates=model.metal_rates,
        target=target,
        closure_parameters=closure_parameters,
        model_id="ar_metal_0d_global_model",
        extra_components=additional_credibility_components or (),
    )
    capability = capability_reference("ar_metal_0d_global_model")
    base_applicability: dict[str, Any] = {
        "status": credibility["status"],
        "model": "ar_metal_0d_global_model",
        "data_credibility": credibility,
        "model_capability": capability,
        "physical_validation": {
            "status": "not_validated",
            "validated_domain": None,
            "note": capability["physical_validation"],
        },
        "uncertainty_status": (
            "supplied_uncertainty_or_assimilation_1sigma"
            if uncertainty
            else "not_calibrated_no_measurement_uncertainty"
        ),
        "chemistry": chemistry,
        "target_element": target.element,
        "target_closure_origin": target.origin,
        "target_source_class": target.source_class,
        "eedf": "maxwellian",
        "ar_rates_origin": model.ar_rates.origin,
        "ar_rates_dataset_id": model.ar_rates.dataset_id,
        "metal_rates_origin": model.metal_rates.origin,
        "metal_rates_dataset_id": model.metal_rates.dataset_id,
        "within_rates_validity": within,
        "rates_validity_electron_temperature_eV": (
            list(model.rates_validity_electron_temperature_eV)
            if model.rates_validity_electron_temperature_eV is not None
            else None
        ),
        "electron_temperature_eV_range": [float(np.min(te_arr)), float(np.max(te_arr))],
        "validated_domain": None,
        "metal_spectra_or_cr_included": False,
        "notes": (
            "Phase 2 Ar-metal 0D DCMS global-model output (effective sputter/SEE closures). "
            "No real-device quantitative validation; bundled metal rates/targets are synthetic and "
            "are not evaluated material data. Metal CR/spectra are out of scope."
        ),
    }
    if applicability:
        base_applicability.update(dict(applicability))

    created = _utc_now()
    if state_id is None:
        stamp = created.replace("-", "").replace(":", "")
        state_id = f"ar-{target.element.lower()}-metal-global-{kind}-{stamp}"
    provenance: dict[str, Any] = {
        "producer": "pvdplasmatwin",
        "producer_version": __version__,
        "created_utc": created,
        "model": "ar_metal_0d_global_model",
        "model_kind": kind,
        "mode": mode_norm,
        "chemistry": chemistry,
        "eedf": "maxwellian" if eedf is not None else "not_stored_for_transient",
        "wall_loss_closure": "bohm_flux_with_explicit_effective_area_and_edge_to_center_ratio",
        "target_closure": "imposed_total_target_ion_flux_with_sputter_and_see_yields",
        "target_current_closure": "I = e * A_t * (1 + gamma_see) * Gamma_t (ion-dominated DC)",
        "neutral_gas_closure": "linear_reservoir_exchange",
        "power_input": (
            "mode_B_dc_eta_abs_V_I"
            if mode_norm == "B"
            else ("mode_C_assimilated_absorbed_power" if mode_norm == "C" else "mode_A_direct_absorbed_power")
        ),
        "power_coupling_efficiency": eta if mode_norm == "B" else None,
        "parameters": asdict(params),
        "target": target.to_dict(),
        "data_credibility": credibility,
        "model_capability": capability,
        "electrical_operating_point": {
            "ion_impact_energy_eV": float(params.ion_impact_energy_eV),
            "sputter_yield": float(model.sputter_yield),
            "secondary_electron_yield": float(model.secondary_electron_yield),
            "target_ion_flux_m2_s": float(params.target_ion_flux_m2_s),
            "target_current_from_flux_A": float(model.target_current_from_flux_A),
            "target_bohm_current_A": float(model.diagnostics(states[0]).target_bohm_current_A),
            "target_bohm_to_imposed_current_ratio": float(
                model.diagnostics(states[0]).target_current_ratio_bohm_to_measured
            ),
            "input_voltage_V": None if v_arr is None else [float(x) for x in np.ravel(v_arr[:, 0])],
            "input_current_A": None if i_arr is None else [float(x) for x in np.ravel(i_arr[:, 0])],
            "consistency": {
                "imposed_target_current_closure": "I = e * A_t * (1 + gamma_see) * Gamma_t",
                "input_current_matches_implied_current": bool(
                    i_arr is None
                    or np.all(
                        np.abs(i_arr[:, 0] - float(model.target_current_from_flux_A))
                        <= 1.0e-9 * max(abs(float(model.target_current_from_flux_A)), 1.0)
                    )
                ),
                "bohm_current_is_diagnostic_only": True,
                "note": (
                    "Mode B imposes Gamma_t from target current and SEE; the Bohm target current "
                    "computed from the 0D plasma state is reported as a diagnostic ratio and is not "
                    "forced equal to the imposed current."
                ),
            },
        },
        "rates": _metal_rates_provenance(model),
        "solution": dict(solution_provenance),
        "assumptions": [
            "0D well-mixed plasma; quasineutrality n_e = n_Ar+ + n_M+ (two singly charged ion species)",
            "Species-specific Bohm wall loss; target ion loss and sputtered metal source set by imposed target ion flux",
            "DC target current is treated as ion-dominated with secondary-electron multiplication (1 + gamma_see); no waveform decomposition",
            "Sputter yield and secondary-electron yield are effective energy-dependent closures; bundled values are synthetic",
            "Metal ionization energy loss is included; metal elastic/excitation and charge-exchange processes are not included in Phase 2",
            "Ar+ lost to walls/target returns to ground Ar; metal atoms/ions lost leave the plasma (deposited/removed)",
            "Maxwellian EEDF; rate coefficients from the referenced Ar and metal W1 datasets",
            "Absorbed power heats electrons; no separate secondary-electron sheath heating term is added",
            "Metal CR and optical emission spectra are out of scope (separate task)",
        ],
        "data_sources": list(model.ar_rates.sources) + list(model.metal_rates.sources),
    }
    if provenance_extra:
        provenance.update(dict(provenance_extra))
    return PlasmaState(
        state_id=state_id,
        mode=mode_norm,
        time_s=np.asarray(time_s, dtype=float),
        zones=[zone],
        species_densities_m3=species,
        electron_density_m3=n_e,
        electron_temperature_eV=te_arr,
        mean_electron_energy_eV=mean_arr,
        eedf=eedf,
        gas_pressure_Pa=gas_pressure,
        gas_temperature_K=gas_temperature,
        voltage_V=v_arr,
        current_A=i_arr,
        absorbed_power_W=absorbed_power,
        uncertainty={} if uncertainty is None else dict(uncertainty),
        applicability=base_applicability,
        provenance=provenance,
    )


def metal_steady_to_plasma_state(
    model: ArMetalGlobalModel,
    steady: ArMetalSteadySolution,
    *,
    mode: str = "A",
    state_id: str | None = None,
    voltage_V: float | None = None,
    current_A: float | None = None,
    power_coupling_efficiency: float = 1.0,
    uncertainty: Mapping[str, Any] | None = None,
    applicability: Mapping[str, Any] | None = None,
    provenance_extra: Mapping[str, Any] | None = None,
    additional_credibility_components: Sequence[Mapping[str, Any]] | None = None,
) -> PlasmaState:
    """Export an Ar-metal steady solution (mode A or DCMS mode B) to PlasmaState v0.1."""
    if not isinstance(model, ArMetalGlobalModel):
        raise TypeError("model must be an ArMetalGlobalModel")
    if not isinstance(steady, ArMetalSteadySolution):
        raise TypeError("steady must be an ArMetalSteadySolution")
    te = float(steady.electron_temperature_eV)
    eedf = maxwellian_eedf(te, n_points=model.params.eedf_n_points)
    solution_provenance = {
        "solver_kind": "steady",
        "relative_residual": float(steady.relative_residual),
        "residual_tolerance": float(steady.residual_tolerance),
        "nfev": int(steady.nfev),
        "stable": bool(steady.stable),
        "max_real_eigenvalue_per_s": float(steady.max_real_eigenvalue),
        "message": steady.message,
    }
    return _build_metal_state(
        model,
        kind="steady",
        states=steady.state.reshape(1, -1),
        time_s=np.array([0.0], dtype=float),
        te_values=np.array([te], dtype=float),
        mean_energy_values=np.array([float(steady.mean_electron_energy_eV)], dtype=float),
        eedf=eedf,
        mode=mode,
        state_id=state_id,
        voltage_V=voltage_V,
        current_A=current_A,
        power_coupling_efficiency=power_coupling_efficiency,
        uncertainty=uncertainty,
        applicability=applicability,
        provenance_extra=provenance_extra,
        solution_provenance=solution_provenance,
        additional_credibility_components=additional_credibility_components,
    )


def metal_transient_to_plasma_state(
    model: ArMetalGlobalModel,
    transient: ArMetalTransientSolution,
    *,
    mode: str = "A",
    state_id: str | None = None,
    voltage_V: float | np.ndarray | None = None,
    current_A: float | np.ndarray | None = None,
    power_coupling_efficiency: float = 1.0,
    uncertainty: Mapping[str, Any] | None = None,
    applicability: Mapping[str, Any] | None = None,
    provenance_extra: Mapping[str, Any] | None = None,
    additional_credibility_components: Sequence[Mapping[str, Any]] | None = None,
) -> PlasmaState:
    """Export an Ar-metal transient solution (mode A or DC mode B) to PlasmaState v0.1."""
    if not isinstance(model, ArMetalGlobalModel):
        raise TypeError("model must be an ArMetalGlobalModel")
    if not isinstance(transient, ArMetalTransientSolution):
        raise TypeError("transient must be an ArMetalTransientSolution")
    solution_provenance: dict[str, Any] = {
        "solver_kind": "transient",
        "nfev": int(transient.nfev),
        "method": transient.method,
        "rtol": float(transient.rtol),
        "max_step": float(transient.max_step),
        "used_log_state": bool(transient.used_log_state),
        "message": transient.message,
    }
    if transient.electron_particle_closure_relative is not None:
        solution_provenance["max_electron_particle_closure_relative"] = float(
            np.max(transient.electron_particle_closure_relative)
        )
        solution_provenance["max_argon_nuclei_closure_relative"] = float(
            np.max(transient.argon_nuclei_closure_relative)
        )
        solution_provenance["max_metal_nuclei_closure_relative"] = float(
            np.max(transient.metal_nuclei_closure_relative)
        )
        solution_provenance["max_energy_closure_relative"] = float(
            np.max(transient.energy_closure_relative)
        )
    return _build_metal_state(
        model,
        kind="transient",
        states=transient.states,
        time_s=transient.time_s,
        te_values=transient.electron_temperature_eV,
        mean_energy_values=1.5 * transient.electron_temperature_eV,
        eedf=None,
        mode=mode,
        state_id=state_id,
        voltage_V=voltage_V,
        current_A=current_A,
        power_coupling_efficiency=power_coupling_efficiency,
        uncertainty=uncertainty,
        applicability=applicability,
        provenance_extra=provenance_extra,
        solution_provenance=solution_provenance,
        additional_credibility_components=additional_credibility_components,
    )


def hipims_periodic_to_plasma_state(
    model: HipimsIrmModel,
    solution: HipimsPeriodicSolution,
    *,
    mode: str = "B",
    state_id: str | None = None,
    uncertainty: Mapping[str, Any] | None = None,
    applicability: Mapping[str, Any] | None = None,
    provenance_extra: Mapping[str, Any] | None = None,
) -> PlasmaState:
    """Export one resolved periodic IRM period as a two-zone time-resolved PlasmaState.

    PlasmaState v0.1 supports multiple zones and time grids but only one EEDF per
    state; therefore ``eedf`` is left empty for this time/zone-resolved output
    (see ADR-0005) and the schema version is unchanged.
    """
    if not isinstance(model, HipimsIrmModel):
        raise TypeError("model must be a HipimsIrmModel")
    if not isinstance(solution, HipimsPeriodicSolution):
        raise TypeError("solution must be a HipimsPeriodicSolution")
    mode_norm = _normalize_mode(mode)
    if mode_norm != "B":
        raise ValueError("hipims_periodic_to_plasma_state supports mode 'B' (waveform-constrained)")
    times = np.asarray(solution.time_s, dtype=float).reshape(-1)
    states = np.asarray(solution.states, dtype=float)
    if states.ndim != 2 or states.shape != (times.size, model.state_size):
        raise ValueError(f"solution.states shape {states.shape} is incompatible with time grid/model state size")
    if times.size < 2 or np.any(np.diff(times) <= 0.0):
        raise ValueError("solution.time_s must be a strictly increasing transient grid")
    params = model.params
    target = model.target
    diag = solution.diagnostics
    n_times = times.size

    voltage_wave, input_current_wave = model.waveform.sampled(times)
    if "voltage_V" in diag.columns:
        voltage_out = diag["voltage_V"].to_numpy(dtype=float)
    else:
        voltage_out = voltage_wave
    if "effective_current_A" in diag.columns:
        current_out = diag["effective_current_A"].to_numpy(dtype=float)
    else:
        current_out = input_current_wave
    voltage_2d = np.column_stack([voltage_out, voltage_out])
    current_2d = np.column_stack([current_out, current_out])

    resolved_time_series: dict[str, Any] | None = None
    level_populations: dict[str, dict[str, np.ndarray]] | None = None
    species: dict[str, np.ndarray] = {
        "Ar": np.column_stack([states[:, 0], states[:, 5]]),
        "Ar+": np.column_stack([states[:, 1], states[:, 6]]),
        target.neutral_species_id: np.column_stack([states[:, 2], states[:, 7]]),
        target.ion_species_id: np.column_stack([states[:, 3], states[:, 8]]),
    }
    if params.metal_level_model == "resolved_cu":
        cu_2d5 = np.column_stack([states[:, 10], states[:, 12]])
        cu_2d3 = np.column_stack([states[:, 11], states[:, 13]])
        cu_2p = np.column_stack(
            [
                diag["cu_2p_density_ir_m3"].to_numpy(dtype=float),
                diag["cu_2p_density_bulk_m3"].to_numpy(dtype=float),
            ]
        )
        ground_cu = np.column_stack([states[:, 2], states[:, 7]])
        total_neutral_cu = ground_cu + cu_2d5 + cu_2d3 + cu_2p
        # PlasmaState v0.1 species registry defines Cu as ground-state Cu.
        # Keep the ground-state density in the canonical species field and
        # retain total neutral + level decomposition time series in provenance.
        species[target.neutral_species_id] = ground_cu
        level_populations = {
            "Cu": {
                "2S1_2_ground": ground_cu,
                "2D5_2": cu_2d5,
                "2D3_2": cu_2d3,
                "2P": cu_2p,
            }
        }
        resolved_time_series = {
            "Cu_ground_2S_m3": ground_cu.tolist(),
            "Cu_2D5_2_m3": cu_2d5.tolist(),
            "Cu_2D3_2_m3": cu_2d3.tolist(),
            "Cu_2P_m3": cu_2p.tolist(),
            "Cu_total_neutral_m3": total_neutral_cu.tolist(),
            "neutral_total_check_definition": "Cu_total_neutral_m3 = ground + 2D5/2 + 2D3/2 + 2P; canonical Cu species = ground 2S1/2",
        }
    n_e = solution.electron_density_m3
    te = solution.electron_temperature_eV
    mean_e = solution.mean_electron_energy_eV
    absorbed = np.column_stack(
        [
            diag["heating_ir_power_W"].to_numpy(dtype=float),
            diag["heating_bulk_power_W"].to_numpy(dtype=float),
        ]
    )
    total_absorbed = np.sum(absorbed, axis=1)
    if not np.allclose(total_absorbed, diag["absorbed_heating_power_W"], rtol=1.0e-9, atol=1.0e-12):
        raise ValueError("zone absorbed powers do not sum to model absorbed heating power")
    if np.any(absorbed < -1.0e-12):
        raise ValueError("absorbed power must be non-negative")
    absorbed = np.maximum(absorbed, 0.0)

    gas_pressure = np.full((n_times, 2), float(params.gas_pressure_Pa), dtype=float)
    gas_temp = np.full((n_times, 2), float(params.gas_temperature_K), dtype=float)
    gas_density: np.ndarray | None = None
    gas_internal_energy: np.ndarray | None = None
    ar_star_density: np.ndarray | None = None
    electron_groups: dict[str, Any] | None = None
    extension_enabled = bool(
        params.couple_neutral_gas_dynamic
        or params.couple_ar_star_penning
        or params.couple_two_group_electrons
    )
    if extension_enabled:
        if params.couple_neutral_gas_dynamic:
            gas_density = np.zeros((n_times, 2), dtype=float)
            gas_temp = np.zeros((n_times, 2), dtype=float)
            gas_internal_energy = np.zeros((n_times, 2), dtype=float)
        if params.couple_ar_star_penning:
            ar_star_density = np.zeros((n_times, 2), dtype=float)
        if params.couple_two_group_electrons:
            hot_density = np.zeros((n_times, 2), dtype=float)
            cold_density = np.zeros((n_times, 2), dtype=float)
            hot_temp = np.zeros((n_times, 2), dtype=float)
            cold_temp = np.zeros((n_times, 2), dtype=float)
            hot_energy = np.zeros((n_times, 2), dtype=float)
            cold_energy = np.zeros((n_times, 2), dtype=float)
        for t_index in range(n_times):
            quantities = model.state_quantities(states[t_index])
            if params.couple_neutral_gas_dynamic:
                gas_density[t_index, :] = np.asarray(
                    quantities["ground_ar_density_m3"], dtype=float
                )
                gas_temp[t_index, :] = np.asarray(quantities["gas_temperature_K"], dtype=float)
                gas_internal_energy[t_index, :] = np.asarray(
                    quantities["gas_internal_energy_density_J_m3"], dtype=float
                )
                gas_pressure[t_index, :] = (
                    gas_density[t_index, :] * KB_J_PER_K * gas_temp[t_index, :]
                )
            if params.couple_ar_star_penning:
                ar_star_density[t_index, :] = np.asarray(
                    quantities["ar_star_density_m3"], dtype=float
                )
            if params.couple_two_group_electrons:
                hot_density[t_index, :] = np.asarray(
                    quantities["hot_electron_density_m3"], dtype=float
                )
                n_e_row = np.asarray(quantities["electron_density_m3"], dtype=float)
                cold_density[t_index, :] = n_e_row - hot_density[t_index, :]
                hot_temp[t_index, :] = np.asarray(
                    quantities["hot_electron_temperature_eV"], dtype=float
                )
                cold_temp[t_index, :] = np.asarray(
                    quantities["cold_electron_temperature_eV"], dtype=float
                )
                hot_energy[t_index, :] = np.asarray(
                    quantities["hot_electron_energy_density_J_m3"], dtype=float
                )
                total_w = np.asarray(
                    quantities["electron_energy_density_J_m3"], dtype=float
                )
                cold_energy[t_index, :] = np.maximum(
                    total_w - hot_energy[t_index, :], 0.0
                )
        if ar_star_density is not None:
            species["Ar*"] = ar_star_density
        if params.couple_two_group_electrons:
            electron_groups = {
                "model": "two_group_effective",
                "hot_density_m3": hot_density,
                "cold_density_m3": cold_density,
                "hot_temperature_eV": hot_temp,
                "cold_temperature_eV": cold_temp,
                "hot_energy_density_J_m3": hot_energy,
                "cold_energy_density_J_m3": cold_energy,
            }

    element_symbols = sorted({get_species_spec(sid).symbol for sid in species})
    species_totals: dict[str, np.ndarray] = {}
    for element in element_symbols:
        neutral_total = np.zeros((n_times, 2), dtype=float)
        ion_total = np.zeros((n_times, 2), dtype=float)
        for sid, arr in species.items():
            spec = get_species_spec(sid)
            if spec.symbol != element:
                continue
            if spec.charge == 0:
                neutral_total = neutral_total + arr
            elif spec.charge > 0:
                ion_total = ion_total + spec.charge * arr
        if element == "Cu" and level_populations is not None:
            neutral_total = sum(level_populations["Cu"].values())
        species_totals[f"{element}_total_neutral"] = neutral_total
        species_totals[f"{element}_total_ion"] = ion_total
    ar_total_key = "Ar_total"
    if "Ar_total_neutral" in species_totals and "Ar_total_ion" in species_totals:
        species_totals[ar_total_key] = (
            species_totals["Ar_total_neutral"] + species_totals["Ar_total_ion"]
        )
    metal_neutral_total = np.zeros((n_times, 2), dtype=float)
    metal_ion_total = np.zeros((n_times, 2), dtype=float)
    for element in element_symbols:
        if element == "Ar":
            continue
        metal_neutral_total = metal_neutral_total + species_totals[f"{element}_total_neutral"]
        metal_ion_total = metal_ion_total + species_totals[f"{element}_total_ion"]
    species_totals["metal_total_neutral"] = metal_neutral_total
    species_totals["metal_total_ion"] = metal_ion_total

    zones = [
        Zone(
            id="IR",
            volume_m3=float(params.volume_ir_m3),
            target_area_m2=float(params.target_area_m2),
            wall_loss_area_m2=(
                float(params.effective_wall_loss_area_ir_m2)
                if params.effective_wall_loss_area_ir_m2 > 0.0
                else None
            ),
            description=(
                "Ionization region adjacent to the target; target ion loss and sputtering source; "
                f"effective_wall_loss_area_ir_m2={params.effective_wall_loss_area_ir_m2:g}"
            ),
        ),
        Zone(
            id="bulk",
            volume_m3=float(params.volume_bulk_m3),
            target_area_m2=None,
            wall_loss_area_m2=float(params.effective_wall_loss_area_bulk_m2),
            description=(
                "Bulk/drift region; Bohm wall losses, gas reservoir exchange and metal neutral sink; "
                f"effective_wall_loss_area_bulk_m2={params.effective_wall_loss_area_bulk_m2:g}"
            ),
        ),
    ]

    created = _utc_now()
    if state_id is None:
        stamp = created.replace("-", "").replace(":", "")
        state_id = f"ar-{target.element.lower()}-hipims-irm-periodic-{stamp}"
    chemistry = f"Ar/Ar+/{target.element}/{target.ion_species_id}/e"
    if "Ar*" in species:
        chemistry = f"Ar/Ar+/Ar*/{target.element}/{target.ion_species_id}/e"
    validity = model.rates_validity_electron_temperature_eV
    within = solution.summary.get("within_rates_validity")
    summary = dict(solution.summary)
    period_metrics = dict(solution.period_metrics)
    closure_parameters = {
        "gas_exchange_frequency_per_s": float(params.gas_exchange_frequency_per_s),
        "metal_loss_frequency_per_s": float(params.metal_loss_frequency_per_s),
        "ir_bulk_exchange_frequency_per_s": float(params.ir_bulk_exchange_frequency_per_s),
        "electron_energy_exchange_frequency_per_s": float(params.electron_energy_exchange_frequency_per_s),
        "rarefaction_coupling": float(params.rarefaction_coupling),
        "see_heating_efficiency": float(params.see_heating_efficiency),
        "other_heating_efficiency": float(params.other_heating_efficiency),
        "other_heating_ir_fraction": float(params.other_heating_ir_fraction),
        "power_deposition_model": str(params.power_deposition_model),
        "fast_secondary_recapture_fraction": float(params.fast_secondary_recapture_fraction),
        "fast_secondary_bulk_fraction": float(params.fast_secondary_bulk_fraction),
        "current_closure": str(params.current_closure),
        "self_sputter_yield_ratio": float(params.self_sputter_yield_ratio),
        "plasma_potential_V": float(params.plasma_potential_V),
        "edge_to_center_ratio": float(params.edge_to_center_ratio),
        "wall_kinetic_energy_factor": float(params.wall_kinetic_energy_factor),
        "wall_sheath_energy_eV": float(params.wall_sheath_energy_eV),
        "metal_level_model": str(params.metal_level_model),
        "include_theoretical_metal_elastic": bool(params.include_theoretical_metal_elastic),
    }
    credibility = assemble_model_credibility(
        ar_rates=model.ar_rates,
        metal_rates=model.metal_rates,
        target=target,
        waveform=model.waveform,
        closure_parameters=closure_parameters,
        model_id="ar_metal_hipims_irm_0d_two_zone",
    )
    capability = capability_reference("ar_metal_hipims_irm_0d_two_zone")
    discharge_credibility = dict(summary.get("credibility") or {})
    afterglow = dict(summary.get("afterglow") or {})
    base_applicability: dict[str, Any] = {
        "status": credibility["status"],
        "model": "ar_metal_hipims_irm_0d_two_zone",
        "data_credibility": credibility,
        "model_capability": capability,
        "physical_validation": {
            "status": "not_validated",
            "validated_domain": None,
            "note": capability["physical_validation"],
        },
        "uncertainty_status": (
            "supplied_uncertainty" if uncertainty else "not_calibrated_no_measurement_uncertainty"
        ),
        "afterglow_extrapolation_flagged": bool(
            summary.get("afterglow_extrapolation_flagged")
            or float(summary.get("within_rates_validity_fraction_all_zones", 1.0)) < 1.0
        ),
        "discharge_credibility": discharge_credibility,
        "physical_validity_status": discharge_credibility.get("physical_validity_status"),
        "status_flags": list(discharge_credibility.get("status_flags") or []),
        "warnings": list(discharge_credibility.get("warnings") or []),
        "credible_for_main_current_phase_analysis": bool(
            discharge_credibility.get("credible_for_main_current_phase_analysis", False)
        ),
        "credible_for_active_phase_analysis": bool(
            discharge_credibility.get("credible_for_active_phase_analysis", False)
        ),
        "credible_for_full_period_analysis": bool(
            discharge_credibility.get("credible_for_full_period_analysis", False)
        ),
        "device_validation_eligible": False,
        "low_temperature_rate_model": str(params.low_te_collision_model),
        "low_temperature_extension_floor_eV": float(params.low_te_extension_floor_eV),
        "published_rates_validity_electron_temperature_eV": discharge_credibility.get(
            "published_rates_validity_electron_temperature_eV"
        ),
        "within_published_rates_validity_full_period": discharge_credibility.get(
            "within_published_rates_validity_full_period"
        ),
        "credible_for_full_period_published_fit_scope": bool(
            discharge_credibility.get("credible_for_full_period_published_fit_scope", False)
        ),
        "current_closure": str(params.current_closure),
        "power_deposition_model": str(params.power_deposition_model),
        "current_maintained_full_waveform": bool(
            summary.get("current_maintained_full_waveform", False)
        ),
        "current_maintained_during_active_phase": bool(
            discharge_credibility.get("current_maintained_during_active_phase", False)
        ),
        "current_maintained_during_main_current_phase": bool(
            discharge_credibility.get("current_maintained_during_main_current_phase", False)
        ),
        "current_supply_deficit_fraction_during_active_current": summary.get(
            "current_supply_deficit_fraction_during_active_current"
        ),
        "within_rates_validity_active_phase": bool(
            discharge_credibility.get("within_rates_validity_active_phase", False)
        ),
        "within_rates_validity_main_current_phase": bool(
            discharge_credibility.get("within_rates_validity_main_current_phase", False)
        ),
        "within_rates_validity_afterglow": bool(
            discharge_credibility.get("within_rates_validity_afterglow", False)
        ),
        "within_rates_validity_fraction_active_phase": summary.get(
            "within_rates_validity_fraction_active_phase"
        ),
        "within_rates_validity_fraction_main_current_phase": summary.get(
            "within_rates_validity_fraction_main_current_phase"
        ),
        "within_rates_validity_fraction_afterglow": summary.get(
            "within_rates_validity_fraction_afterglow"
        ),
        "afterglow": afterglow,
        "chemistry": chemistry,
        "zones": ["IR", "bulk"],
        "target_element": target.element,
        "target_closure_origin": target.origin,
        "target_source_class": target.source_class,
        "eedf": "not_stored_for_time_and_zone_resolved_output",
        "ar_rates_origin": model.ar_rates.origin,
        "ar_rates_dataset_id": model.ar_rates.dataset_id,
        "metal_rates_origin": model.metal_rates.origin,
        "metal_rates_dataset_id": model.metal_rates.dataset_id,
        "within_rates_validity": within,
        "within_rates_validity_fraction_all_zones": summary.get(
            "within_rates_validity_fraction_all_zones"
        ),
        "rates_validity_electron_temperature_eV": list(validity) if validity is not None else None,
        "electron_temperature_eV_range": [float(np.min(te)), float(np.max(te))],
        "validated_domain": None,
        "metal_spectra_or_cr_included": False,
        "metal_level_model": str(params.metal_level_model),
        "phase15_integrated_coupling": {
            "enabled": bool(
                params.couple_neutral_gas_dynamic
                or params.couple_ar_star_penning
                or params.couple_two_group_electrons
            ),
            "neutral_gas_dynamic": bool(params.couple_neutral_gas_dynamic),
            "ar_star_penning": bool(params.couple_ar_star_penning),
            "two_group_electrons": bool(params.couple_two_group_electrons),
            "state_size": int(model.state_size),
            "state_names": list(model.state_names),
            "plasma_state_schema_version": SCHEMA_VERSION,
            "extension_fields_exported_in_plasma_state": extension_enabled,
            "exported_extension_fields": {
                "dynamic_neutral_gas": bool(params.couple_neutral_gas_dynamic),
                "ar_star_effective_pool": bool(params.couple_ar_star_penning),
                "two_group_electrons": bool(params.couple_two_group_electrons),
                "resolved_metal_level_populations": bool(
                    params.metal_level_model == "resolved_cu"
                ),
            },
            "note": (
                "Phase 15 optional extension states are exported through additive PlasmaState "
                "v0.2 fields when enabled: dynamic gas_temperature_K/gas_pressure_Pa/gas_density_m3/"
                "gas_internal_energy_density_J_m3, Ar* as an effective lumped non-spectroscopic species, "
                "electron_groups (hot+cold closes to electron_density_m3 without double counting), "
                "species_totals_m3 and resolved Cu level_populations_m3. When disabled the base fields "
                "remain backward compatible with v0.1 semantics."
            ),
        },
        "time_resolved_periodic": True,
        "notes": (
            "Reduced two-zone HiPIMS IRM periodic steady-state output. Not device or experimental "
            "validation; rate-validity windows (full period, active current, main current, afterglow), "
            "current-maintenance capability and model-scope credibility are carried explicitly in "
            "discharge_credibility/status_flags, and device_validation_eligible is false. "
            "PlasmaState v0.2 stores no per-time/per-zone EEDF (eedf=None); Ar* remains an effective "
            "lumped non-spectroscopic pool; metal CR/spectra are out of scope."
        ),
    }
    if applicability:
        base_applicability.update(dict(applicability))

    provenance: dict[str, Any] = {
        "producer": "pvdplasmatwin",
        "producer_version": __version__,
        "created_utc": created,
        "model": "ar_metal_hipims_irm_0d_two_zone",
        "model_kind": "periodic",
        "mode": mode_norm,
        "phase15_integrated_coupling": dict(base_applicability["phase15_integrated_coupling"]),
        "chemistry": chemistry,
        "eedf": "not_stored_for_time_and_zone_resolved_output",
        "zone_ids": ["IR", "bulk"],
        "wall_loss_closure": "bohm_flux_with_explicit_effective_areas_and_edge_to_center_ratio",
        "transport_closure": "ir_bulk_density_exchange_conserving_particles_and_electron_energy",
        "target_closure": (
            "bohm_limited_effective_target_ion_flux: I_eff=min(I_input, e A_t (1+gamma) h_t (n_iA u_bA + n_iM u_bM))"
            if params.current_closure == "bohm_limited"
            else (
                "predicted_current: I_eff=e A_t (1+gamma) h_t (n_iA u_bA + n_iM u_bM) on negative-voltage waveform samples (V_target<0; series resistance included when configured)"
                if params.current_closure == "predicted"
                else "imposed_periodic_target_ion_flux_from_I(t)/(e A_t (1+gamma_see(E_i(t))))"
            )
        ),
        "electrical_export_semantics": {
            "current_A_field": "actual effective target current from diagnostics.effective_current_A",
            "voltage_V_field": "applied target voltage from diagnostics.voltage_V",
            "input_waveform_current_A_time_series": input_current_wave.tolist(),
            "effective_current_A_time_series": current_out.tolist(),
            "bohm_supply_current_A_time_series": (
                diag["bohm_supply_current_A"].to_numpy(dtype=float).tolist()
                if "bohm_supply_current_A" in diag.columns else None
            ),
            "electrical_power_W_time_series": (
                diag["electrical_power_W"].to_numpy(dtype=float).tolist()
                if "electrical_power_W" in diag.columns else None
            ),
            "absorbed_power_W_time_series": (
                diag["absorbed_heating_power_W"].to_numpy(dtype=float).tolist()
                if "absorbed_heating_power_W" in diag.columns else None
            ),
            "supply_voltage_V_time_series": (
                diag["supply_voltage_V"].to_numpy(dtype=float).tolist()
                if "supply_voltage_V" in diag.columns else None
            ),
            "electrical_power_from_supply_W_time_series": (
                diag["electrical_power_from_supply_W"].to_numpy(dtype=float).tolist()
                if "electrical_power_from_supply_W" in diag.columns else None
            ),
            "series_resistor_loss_W_time_series": (
                diag["series_resistor_loss_W"].to_numpy(dtype=float).tolist()
                if "series_resistor_loss_W" in diag.columns else None
            ),
            "note": "current_A is effective target current; input waveform current, supply voltage and circuit losses are retained separately for imposed/bohm_limited/predicted distinction.",
        },
        "target_current_closure": (
            "I_eff = min(I_input, I_Bohm_supply) with current-limited flag per sample (Phase 10)"
            if params.current_closure == "bohm_limited"
            else (
                "I_eff = I_Bohm_supply predicted from plasma state on active voltage samples (Phase 12)"
                if params.current_closure == "predicted"
                else "I = e * A_t * (1 + gamma_see) * Gamma_t per waveform sample (ion-dominated)"
            )
        ),
        "current_closure": {
            "mode": str(params.current_closure),
            "current_limited_any": summary.get("current_limited_any"),
            "current_limited_fraction_during_active_current": summary.get(
                "current_limited_fraction_during_active_current"
            ),
            "mean_current_maintenance_ratio_during_active_current": summary.get(
                "mean_current_maintenance_ratio_during_active_current"
            ),
            "min_current_maintenance_ratio_during_active_current": summary.get(
                "min_current_maintenance_ratio_during_active_current"
            ),
            "min_current_maintenance_ratio_during_main_current_phase": summary.get(
                "min_current_maintenance_ratio_during_main_current_phase"
            ),
            "current_supply_deficit_fraction_during_active_current": summary.get(
                "current_supply_deficit_fraction_during_active_current"
            ),
            "peak_bohm_supply_current_A": summary.get("peak_bohm_supply_current_A"),
            "current_maintained_full_waveform": summary.get("current_maintained_full_waveform"),
            "current_maintained_during_active_phase": discharge_credibility.get(
                "current_maintained_during_active_phase"
            ),
            "current_maintained_during_main_current_phase": discharge_credibility.get(
                "current_maintained_during_main_current_phase"
            ),
            "criterion": discharge_credibility.get("current_maintenance_criterion"),
        },
        "discharge_credibility": discharge_credibility,
        "power_input": "mode_B_periodic_waveform_eta_see_eta_other",
        "power_deposition_model": str(params.power_deposition_model),
        "heating_partition": {
            "P_elec": "abs(V) I_eff",
            "P_sheath_total": "I_eff * E_i",
            "P_ion_target": "I_eff * E_i / (1 + gamma)",
            "P_see_sheath": "I_eff * E_i * gamma / (1 + gamma)",
            "P_plasma_potential": "V_plasma * I_eff",
            "P_fast_secondary_recapture": "r_recapture * P_see_sheath_external (two_channel only)",
            "P_see_heating": "(1-r_recapture) * eta_see * P_see_sheath_external; split fast_ir/fast_bulk (simplified: all IR)",
            "P_other_heating": "eta_other * (P_elec - P_see_sheath_external), split by other_heating_ir_fraction",
            "P_abs": "P_see_heating + P_other_heating <= P_elec",
        },
        "secondary_electron_heating": {
            "power_deposition_model": str(params.power_deposition_model),
            "see_heating_efficiency": float(params.see_heating_efficiency),
            "other_heating_efficiency": float(params.other_heating_efficiency),
            "other_heating_ir_fraction": float(params.other_heating_ir_fraction),
            "fast_secondary_recapture_fraction": float(params.fast_secondary_recapture_fraction),
            "fast_secondary_bulk_fraction": float(params.fast_secondary_bulk_fraction),
            "plasma_potential_V": float(params.plasma_potential_V),
        },
        "gas_rarefaction_closure": {
            "form": "nu_rarefy = rarefaction_coupling * S_M / n_res; IR Ar loss matched by bulk gain",
            "rarefaction_coupling": float(params.rarefaction_coupling),
            "effective_closure": True,
        },
        "self_sputtering_closure": {
            "form": "Y_eff = (1-f_M) Y_M(E_i) + f_M * self_sputter_yield_ratio * Y_M(E_i)",
            "self_sputter_yield_ratio": float(params.self_sputter_yield_ratio),
        },
        "resolved_metal_levels": {
            "enabled": bool(params.metal_level_model == "resolved_cu"),
            "model": str(params.metal_level_model),
            "levels": (
                ["2S1/2", "2D5/2", "2D3/2", "2P", "Cu+"] if params.metal_level_model == "resolved_cu" else None
            ),
            "peak_2D5_ir_m3": (
                float(np.max(states[:, 10])) if model.state_size >= 14 else None
            ),
            "peak_2D3_ir_m3": (
                float(np.max(states[:, 11])) if model.state_size >= 14 else None
            ),
            "peak_2P_ir_m3": (
                float(diag["cu_2p_density_ir_m3"].max())
                if params.metal_level_model == "resolved_cu" and "cu_2p_density_ir_m3" in diag.columns
                else None
            ),
            "zones": ["IR", "bulk"],
            "time_s": times.tolist(),
            "time_series": resolved_time_series,
            "note": (
                "PlasmaState v0.2 species registry keeps canonical Cu = ground-state 2S1/2 and Cu+; "
                "resolved neutral Cu level populations are also exported in level_populations_m3['Cu'] "
                "and total neutral/ion Cu in species_totals_m3, while this provenance time_series is retained."
            ),
        },
        "parameters": asdict(params),
        "target": target.to_dict(),
        "waveform": model.waveform.to_dict(),
        "data_credibility": credibility,
        "model_capability": capability,
        "rate_validity_and_extrapolation": {
            "validity_electron_temperature_eV": list(validity) if validity is not None else None,
            "within_rates_validity": within,
            "within_rates_validity_fraction_all_zones": summary.get(
                "within_rates_validity_fraction_all_zones"
            ),
            "within_rates_validity_active_phase": discharge_credibility.get(
                "within_rates_validity_active_phase"
            ),
            "within_rates_validity_main_current_phase": discharge_credibility.get(
                "within_rates_validity_main_current_phase"
            ),
            "within_rates_validity_afterglow": discharge_credibility.get(
                "within_rates_validity_afterglow"
            ),
            "within_rates_validity_fraction_active_phase": summary.get(
                "within_rates_validity_fraction_active_phase"
            ),
            "within_rates_validity_fraction_main_current_phase": summary.get(
                "within_rates_validity_fraction_main_current_phase"
            ),
            "within_rates_validity_fraction_afterglow": summary.get(
                "within_rates_validity_fraction_afterglow"
            ),
            "afterglow": afterglow,
            "note": (
                "Te outside the declared rate validity range is evaluated by time/zone rate-table "
                "extrapolation (cold-limit zero below the table floor) and flagged; it is not "
                "supported by evaluated atomic data. Phase-scoped fractions are reported separately."
            ),
        },
        "rates": _metal_rates_provenance(model),
        "periodicity": build_periodicity_metadata(
            times,
            is_periodic=True,
            periodic_converged=bool(summary.get("periodic_converged", solution.converged)),
            period_s=float(solution.period_s),
            n_periods_iterated=int(solution.n_periods),
            source="hipims_periodic_to_plasma_state:resolved_period_solution",
        ),
        "plasma_state_semantics_version": "0.2.0-unified-effective-lumped-neutral-inclusive",
        "solution": {
            "converged": bool(solution.converged),
            "n_periods_iterated": int(solution.n_periods),
            "period_s": float(solution.period_s),
            "time_samples": int(n_times),
            "period_metrics": period_metrics,
            "summary": summary,
            "message": solution.message,
        },
        "integrated_extension_state_export": {
            "plasma_state_schema_version": SCHEMA_VERSION,
            "extension_enabled": extension_enabled,
            "dynamic_neutral_gas": (
                {
                    "gas_density_m3_semantics": "ground Ar density n_g per zone used by ideal-gas closure",
                    "gas_pressure_closure": "P = gas_density_m3 * k_B * gas_temperature_K",
                    "gas_internal_energy_closure": "u = 1.5 * gas_density_m3 * k_B * gas_temperature_K",
                    "fixed_parameters_not_used_for_dynamic_cases": {
                        "params_gas_pressure_Pa": float(params.gas_pressure_Pa),
                        "params_gas_temperature_K": float(params.gas_temperature_K),
                    },
                    "gas_temperature_K_range": [float(np.min(gas_temp)), float(np.max(gas_temp))],
                    "gas_pressure_Pa_range": [float(np.min(gas_pressure)), float(np.max(gas_pressure))],
                }
                if params.couple_neutral_gas_dynamic
                else None
            ),
            "ar_star_effective_pool": (
                {
                    "species_id": "Ar*",
                    "effective_lumped": True,
                    "is_spectroscopic_level": False,
                    "range_m3": [float(np.min(ar_star_density)), float(np.max(ar_star_density))],
                }
                if ar_star_density is not None
                else None
            ),
            "two_group_electrons": (
                {
                    "model": "two_group_effective",
                    "closure": "cold_density = electron_density - hot_density; cold_energy = total_energy - hot_energy; no extra electron population added",
                    "hot_density_range_m3": [
                        float(np.min(electron_groups["hot_density_m3"])),
                        float(np.max(electron_groups["hot_density_m3"])),
                    ],
                    "hot_temperature_eV_range": [
                        float(np.min(electron_groups["hot_temperature_eV"])),
                        float(np.max(electron_groups["hot_temperature_eV"])),
                    ],
                    "cold_temperature_eV_range": [
                        float(np.min(electron_groups["cold_temperature_eV"])),
                        float(np.max(electron_groups["cold_temperature_eV"])),
                    ],
                }
                if electron_groups is not None
                else None
            ),
            "level_populations": (
                {
                    "species": "Cu",
                    "levels": list(level_populations["Cu"].keys()),
                    "canonical_species_Cu_semantics": "ground-state 2S1/2 only; level_populations_m3['Cu'] gives full resolved population set",
                    "effective_Ar_star_mapped_to_levels": False,
                }
                if level_populations is not None
                else None
            ),
            "species_totals_keys": sorted(species_totals.keys()),
        },
        "assumptions": [
            "Reduced 0D two-zone model (IR + bulk), no spatial resolution or PIC-MCC",
            "Quasineutrality per zone: n_e,z = n_Ar+,z + n_M+,z; electron energy density evolved per zone",
            "Periodic target waveform V(t), I(t) treated as ion-dominated DC target current with secondary-electron multiplication (1+gamma_see) at each sample",
            "Secondary electrons accelerated across the target sheath heat IR electrons with effective efficiency eta_see; remaining effective electron heating is split between IR and bulk",
            "Sputter yield and secondary-electron yield are effective synthetic closures; self-sputtering uses an effective yield ratio",
            "Gas rarefaction is a reduced effective closure expelling Ar from IR to bulk proportional to sputtered metal source; not first-principles gas heating/expansion",
            "Metal ionization energy loss and Ar inelastic/elastic losses are included; metal elastic/excitation, charge exchange, self-sputter ion energy deposition and surface chemistry are omitted",
            "Bulk ground Ar exchanges with a reservoir; metal neutrals are removed in bulk with an effective loss frequency",
            "PlasmaState v0.2 stores one EEDF per state; time/zone resolved output has eedf=None (ADR-0005)",
            "Ar* remains an effective lumped pool and is never mapped to a spectroscopic level",
            "Metal CR and optical emission spectra are out of scope (separate task); no ArSpecTwin coupling",
        ],
        "data_sources": list(model.ar_rates.sources) + list(model.metal_rates.sources),
    }
    if provenance_extra:
        provenance.update(dict(provenance_extra))

    return PlasmaState(
        state_id=state_id,
        mode=mode_norm,
        time_s=times,
        zones=zones,
        species_densities_m3=species,
        electron_density_m3=n_e,
        electron_temperature_eV=te,
        mean_electron_energy_eV=mean_e,
        eedf=None,
        gas_pressure_Pa=gas_pressure,
        gas_temperature_K=gas_temp,
        voltage_V=voltage_2d,
        current_A=current_2d,
        absorbed_power_W=absorbed,
        gas_density_m3=gas_density,
        gas_internal_energy_density_J_m3=gas_internal_energy,
        electron_groups=electron_groups,
        species_totals_m3=species_totals,
        level_populations_m3=level_populations,
        uncertainty={} if uncertainty is None else dict(uncertainty),
        applicability=base_applicability,
        provenance=provenance,
    )
