"""Command-line entry points for repository checks, pure-Ar and Ar-metal global-model cases."""

from __future__ import annotations

import argparse
from dataclasses import replace
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import subprocess
import sys
from typing import Any

import numpy as np
import pandas as pd

from pvdplasmatwin import __version__
from pvdplasmatwin.capabilities import (
    get_model_capability,
    load_model_capabilities,
)
from pvdplasmatwin.data import (
    RATE_DATA_VERSION,
    RATE_MANIFEST_VERSION,
    get_bundled_synthetic_target,
    get_literature_benchmark,
    ingest_rate_dataset,
    load_bundled_synthetic_dataset,
    load_bundled_synthetic_metal_dataset,
    load_data_requirement_registry,
    load_rate_dataset,
    load_target_manifest,
    physical_validation_status,
    requirement_summary,
    sha256_file,
)
from pvdplasmatwin.discharge.waveform_io import (
    WaveformImportSpec,
    import_waveform_csv,
)
from pvdplasmatwin.batch import (
    BatchError,
    check_batch_compatibility,
    load_batch_spec,
    load_batch_status,
    run_batch,
    validate_batch_spec,
)
from pvdplasmatwin.interop import (
    build_arspec_cr_request,
    load_arspec_cr_request,
    write_arspec_cr_request,
)
from pvdplasmatwin.spectral_pipeline import (
    SpectralPipelineError,
    run_spectral_pipeline,
)
from pvdplasmatwin.standard_cases import (
    STANDARD_CASES,
    run_aline_handoff_spectral,
    run_standard_cases,
)
from pvdplasmatwin.workflows import (
    load_condition_config,
    load_device_config,
    run_condition_config,
)
from pvdplasmatwin.discharge import (
    ArGlobalModel,
    ArGlobalParameters,
    ArMetalGlobalModel,
    ArMetalParameters,
    HipimsIrmModel,
    HipimsPeriodicSolveError,
    HipimsWaveform,
    IrmParameters,
    MetalSteadySolveError,
    MetalTransientSolveError,
    build_trapezoidal_pulse_waveform,
    SteadySolveError,
    TransientSolveError,
    absorbed_power_from_electrical,
    build_mode_b_model,
    run_metal_voltage_scan,
    run_steady_scan,
    simulate_metal_transient,
    simulate_transient,
    solve_periodic_hipims,
    solve_periodic_hipims_continuation,
    solve_steady,
    solve_steady_metal,
)
from pvdplasmatwin.export import (
    hipims_periodic_to_plasma_state,
    metal_steady_to_plasma_state,
    metal_transient_to_plasma_state,
    steady_to_plasma_state,
    transient_to_plasma_state,
)
from pvdplasmatwin.surface import (
    CASE_INFO,
    CoupledSolveError,
    al_n2_synthetic_case,
    compute_steady_branch,
    find_steady_states,
    get_case,
    solve_coupled_plasma_surface,
)
from pvdplasmatwin.state import (
    PHASE1_OPTIONAL_SPECIES,
    PHASE1_REQUIRED_SPECIES,
    SCHEMA_VERSION,
    PlasmaState,
    Zone,
    load_plasma_state,
    maxwellian_eedf,
    save_plasma_state,
)
from pvdplasmatwin.state.io import to_jsonable


def make_demo_state() -> PlasmaState:
    """Return a clearly marked synthetic demo state (not a discharge solution)."""
    created = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    te = 3.0
    return PlasmaState(
        state_id="demo-synthetic-ar-steady",
        mode="A",
        time_s=[0.0],
        zones=[Zone(id="chamber", volume_m3=0.01, target_area_m2=0.005, wall_loss_area_m2=0.05, description="demo zone")],
        species_densities_m3={"Ar": [[1.0e20]], "Ar+": [[1.0e16]], "Ar*": [[1.0e14]]},
        electron_density_m3=[[1.0e16]],
        electron_temperature_eV=[[te]],
        mean_electron_energy_eV=[[1.5 * te]],
        eedf=maxwellian_eedf(te),
        gas_pressure_Pa=[[0.5]],
        gas_temperature_K=[[300.0]],
        voltage_V=[[-300.0]],
        current_A=[[1.0]],
        absorbed_power_W=[[250.0]],
        uncertainty={"electron_density_m3": [[1.0e14]]},
        applicability={"status": "demo_only", "validated_domain": None},
        provenance={
            "producer": "pvdplasmatwin",
            "producer_version": __version__,
            "created_utc": created,
            "model": "demo_only_no_discharge_solver",
            "assumptions": [
                "Synthetic placeholder used to exercise the PlasmaState v0.1 contract; not a physical discharge calculation."
            ],
            "data_sources": [],
        },
    )


def cmd_info(args: argparse.Namespace) -> int:
    payload = {
        "package": "pvdplasmatwin",
        "version": __version__,
        "plasma_state_schema": SCHEMA_VERSION,
        "rate_manifest_version": RATE_MANIFEST_VERSION,
        "rate_data_version": RATE_DATA_VERSION,
        "phase": "Phase 0-6 complete; Phase 7-16C software/model/platform scope delivered (synthetic/protocol, standard cases and module-level local benchmarks); device-level physical validation blocked",
        "phase1_required_species": list(PHASE1_REQUIRED_SPECIES),
        "phase1_optional_species": list(PHASE1_OPTIONAL_SPECIES),
        "phase2_metal_species": ["Al", "Al+", "Cu", "Cu+"],
        "phase3_models": ["ar_metal_hipims_irm_0d_two_zone_periodic"],
        "phase4_models": ["berg_reactive_sputtering_surface", "plasma_surface_two_way_coupling"],
        "phase6_models": ["model_capabilities_v0.1", "device_condition_config_runner", "csv_waveform_import", "arspec_cr_request_adapter_v0.1"],
        "phase15_models": [
            "integrated_neutral_gas_dynamic",
            "dynamic_ar_star_penning",
            "optional_two_group_electrons",
            "fixed_charge_state_spectral_consistency",
            "adaptive_operating_domain_scan",
        ],
        "phase15_status": "model_scope_validation_with_explicit_blocked_data_and_multispecies_gaps; device validation BLOCKED",
        "phase16b_models": [
            "plasma_state_v0.2_dynamic_gas_and_species_totals",
            "fixed_charge_state_spectral_consistency_v0.2",
            "spectral_pipeline_multi_time_dual_zone_aggregation",
            "batch_orchestration_cache_resume",
        ],
        "phase16b_status": "numerical/software scope with synthetic contract-test spectra and explicitly domain-limited local real pipeline cases; device validation BLOCKED",
        "phase16c_models": [
            "unified_plasma_state_v0.2_semantics_and_phase16a_handoff",
            "eedf_two_group_consumer_protocol_phase16c_v1",
            "content_code_config_fingerprints_cache_invalidation",
            "strict_explicit_periodicity_resolution",
            "standard_cases_spectral_pipeline",
            "workbench_task_recovery_diagnostics_export",
        ],
        "phase16c_status": "software platform and synthetic/standard-case scope with strict EEDF/periodicity/fingerprint protocols; local-only external physical spectrum restricted to in-domain subset; device validation BLOCKED",
        "arspec_dependency": "none (independent development; versioned file adapter only)",
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


def cmd_demo_state(args: argparse.Namespace) -> int:
    state = make_demo_state()
    manifest = save_plasma_state(state, Path(args.output))
    print(json.dumps({"manifest": str(manifest), "summary": state.summary()}, ensure_ascii=False, indent=2))
    return 0


def cmd_validate_state(args: argparse.Namespace) -> int:
    state = load_plasma_state(Path(args.path))
    state.validate()
    print(json.dumps(state.summary(), ensure_ascii=False, indent=2))
    return 0


def cmd_rates(args: argparse.Namespace) -> int:
    dataset = _load_cli_rates(args)
    te_values = [float(value) for value in args.te]
    payload = {
        "dataset_id": dataset.dataset_id,
        "origin": dataset.origin,
        "redistributable": dataset.redistributable,
        "manifest_path": str(dataset.manifest_path) if dataset.manifest_path else None,
        "species_ids": list(dataset.species_ids),
        "validity": dict(dataset.validity),
        "processes": [
            {
                "process_id": proc.process_id,
                "kind": proc.kind,
                "reaction": proc.reaction,
                "threshold_eV": proc.threshold_eV,
                "energy_loss_eV": proc.energy_loss_eV,
                "energy_loss_rule": proc.energy_loss_rule,
                "n_points": int(proc.energy_eV.size),
            }
            for proc in dataset.processes.values()
        ],
        "maxwellian_rate_coefficients_m3_s": {
            f"{te:g}": dataset.maxwellian_rate_coefficients(te, n_points=args.n_points)
            for te in te_values
        },
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    return 0


def cmd_ingest_rates(args: argparse.Namespace) -> int:
    manifest = ingest_rate_dataset(
        args.spec,
        args.output_dir,
        enforce_restricted_location=not args.allow_restricted_elsewhere,
    )
    dataset = load_rate_dataset(manifest, allow_restricted_local=True)
    print(
        json.dumps(
            {
                "manifest": str(manifest),
                "manifest_sha256": sha256_file(manifest),
                "dataset_id": dataset.dataset_id,
                "origin": dataset.origin,
                "redistributable": dataset.redistributable,
                "process_ids": list(dataset.processes),
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


# ---------------------------------------------------------------------------
# Pure-Ar global-model CLI cases (W4)
# ---------------------------------------------------------------------------


def _load_cli_rates(args: argparse.Namespace):
    if getattr(args, "manifest", None):
        return load_rate_dataset(
            args.manifest,
            allow_restricted_local=bool(getattr(args, "allow_restricted_local", False)),
        )
    return load_bundled_synthetic_dataset()


def _global_params_from_args(args: argparse.Namespace) -> ArGlobalParameters:
    include_pool = bool(args.include_excited_pool)
    star_quench = args.star_quench_per_s
    if include_pool and star_quench is None:
        raise ValueError("--star-quench-per-s is required when --include-excited-pool is set")
    if not include_pool and star_quench is not None and star_quench > 0.0:
        raise ValueError("--star-quench-per-s requires --include-excited-pool")
    if args.mode == "B":
        if args.voltage_V is None or args.current_A is None:
            raise ValueError("--mode B requires --voltage-V and --current-A")
        absorbed_power = absorbed_power_from_electrical(
            args.voltage_V, args.current_A, args.efficiency
        )
    else:
        if args.voltage_V is not None or args.current_A is not None:
            raise ValueError("--voltage-V/--current-A/--efficiency are only used with --mode B")
        absorbed_power = args.power_W
    return ArGlobalParameters(
        volume_m3=args.volume_L * 1.0e-3,
        effective_wall_loss_area_m2=args.wall_loss_area_cm2 * 1.0e-4,
        absorbed_power_W=absorbed_power,
        gas_pressure_Pa=args.pressure_Pa,
        gas_temperature_K=args.gas_temp_K,
        gas_exchange_frequency_per_s=args.gas_exchange_per_s,
        edge_to_center_ratio=args.edge_to_center,
        wall_kinetic_energy_factor=args.wall_kinetic_factor,
        wall_sheath_energy_eV=args.wall_sheath_eV,
        include_excited_pool=include_pool,
        star_quench_frequency_per_s=0.0 if star_quench is None else star_quench,
        stepwise_ionization_process_id=args.stepwise_process_id,
        elastic_process_id=args.elastic_process_id,
        ionization_process_id=args.ionization_process_id,
        excitation_process_id=args.excitation_process_id,
    )


def _export_kwargs_from_args(args: argparse.Namespace) -> dict:
    if args.mode == "B":
        return {
            "mode": "B",
            "voltage_V": args.voltage_V,
            "current_A": args.current_A,
            "power_coupling_efficiency": args.efficiency,
        }
    return {"mode": "A"}


def cmd_global_steady(args: argparse.Namespace) -> int:
    rates = _load_cli_rates(args)
    params = _global_params_from_args(args)
    model = ArGlobalModel(rates, params)
    steady = solve_steady(model, te_guesses=args.te_guesses)
    state = steady_to_plasma_state(
        model,
        steady,
        state_id=args.state_id,
        **_export_kwargs_from_args(args),
    )
    payload = {
        "model": "pure_ar_0d_global_model",
        "rates_dataset_id": rates.dataset_id,
        "rates_origin": rates.origin,
        "steady": steady.to_row(),
        "data_credibility": state.applicability.get("data_credibility"),
        "state_id": state.state_id,
        "state_summary": state.summary(),
        "state_manifest": None,
    }
    if args.state_out:
        manifest = save_plasma_state(state, Path(args.state_out))
        payload["state_manifest"] = str(manifest)
    print(json.dumps(to_jsonable(payload), ensure_ascii=False, indent=2))
    return 0


def cmd_global_transient(args: argparse.Namespace) -> int:
    rates = _load_cli_rates(args)
    params = _global_params_from_args(args)
    base_model = ArGlobalModel(rates, params)
    initial = solve_steady(base_model, te_guesses=args.te_guesses)
    step_power = args.step_to_power_W
    if step_power is not None:
        if args.mode == "B":
            raise ValueError("--step-to-power-W is only supported in mode A; mode B fixes DC V/I")
        if step_power <= 0.0:
            raise ValueError("--step-to-power-W must be > 0")
        run_params = replace(params, absorbed_power_W=float(step_power))
        run_model = ArGlobalModel(rates, run_params)
    else:
        run_model = base_model
    if args.duration_s <= 0.0:
        raise ValueError("--duration-s must be > 0")
    if args.n_times < 2:
        raise ValueError("--n-times must be >= 2")
    times = np.linspace(0.0, float(args.duration_s), int(args.n_times))
    transient = simulate_transient(
        run_model,
        initial.state,
        times,
        method=args.method,
        rtol=args.rtol,
        track_conservation=not args.no_conservation,
    )
    state = transient_to_plasma_state(
        run_model,
        transient,
        state_id=args.state_id,
        **_export_kwargs_from_args(args),
    )
    payload = {
        "model": "pure_ar_0d_global_model",
        "rates_dataset_id": rates.dataset_id,
        "rates_origin": rates.origin,
        "initial_steady": initial.to_row(),
        "step_to_power_W": None if step_power is None else float(step_power),
        "duration_s": float(args.duration_s),
        "n_times": int(args.n_times),
        "final_state": transient.final_state.tolist(),
        "final_electron_temperature_eV": transient.final_electron_temperature_eV,
        "nfev": transient.nfev,
        "method": transient.method,
        "rtol": transient.rtol,
        "max_particle_closure_relative": (
            None if transient.particle_closure_relative is None else float(np.max(transient.particle_closure_relative))
        ),
        "max_energy_closure_relative": (
            None if transient.energy_closure_relative is None else float(np.max(transient.energy_closure_relative))
        ),
        "data_credibility": state.applicability.get("data_credibility"),
        "state_id": state.state_id,
        "state_summary": state.summary(),
        "state_manifest": None,
    }
    if args.state_out:
        manifest = save_plasma_state(state, Path(args.state_out))
        payload["state_manifest"] = str(manifest)
    print(json.dumps(to_jsonable(payload), ensure_ascii=False, indent=2))
    return 0


def cmd_global_scan(args: argparse.Namespace) -> int:
    rates = _load_cli_rates(args)
    params = _global_params_from_args(args)
    if args.mode == "B" and args.parameter == "absorbed_power_W":
        raise ValueError(
            "mode B fixes absorbed power from DC V/I; scan another parameter or use mode A for power scans"
        )
    scan = run_steady_scan(rates, params, args.parameter, [float(v) for v in args.values])
    payload = {
        "model": "pure_ar_0d_global_model",
        "rates_dataset_id": rates.dataset_id,
        "parameter": args.parameter,
        "rows": scan.to_dict(orient="records"),
        "csv_out": None,
    }
    if args.csv_out:
        path = Path(args.csv_out)
        path.parent.mkdir(parents=True, exist_ok=True)
        scan.to_csv(path, index=False, encoding="utf-8-sig")
        payload["csv_out"] = str(path)
    print(json.dumps(to_jsonable(payload), ensure_ascii=False, indent=2))
    return 0


# ---------------------------------------------------------------------------
# Phase 2 Ar-metal DCMS CLI cases (Mode B electrical constraints / Mode A)
# ---------------------------------------------------------------------------


def _load_cli_metal_sources(args: argparse.Namespace):
    allow = bool(getattr(args, "allow_restricted_local", False))
    if getattr(args, "ar_manifest", None):
        ar_rates = load_rate_dataset(args.ar_manifest, allow_restricted_local=allow)
    else:
        ar_rates = load_bundled_synthetic_dataset()
    if getattr(args, "metal_manifest", None):
        metal_rates = load_rate_dataset(args.metal_manifest, allow_restricted_local=allow)
    else:
        metal_rates = load_bundled_synthetic_metal_dataset()
    target_manifest = getattr(args, "target_manifest", None)
    if target_manifest:
        targets = load_target_manifest(target_manifest, allow_restricted_local=allow)
        if args.target not in targets:
            raise ValueError(
                f"target manifest {Path(target_manifest).name} lacks target {args.target!r}; "
                f"available: {sorted(targets)}"
            )
        target = targets[args.target]
    else:
        target = get_bundled_synthetic_target(args.target)
    return ar_rates, metal_rates, target


def _metal_model_from_args(args: argparse.Namespace):
    ar_rates, metal_rates, target = _load_cli_metal_sources(args)
    common = {
        "volume_m3": args.volume_L * 1.0e-3,
        "effective_wall_loss_area_m2": args.wall_loss_area_cm2 * 1.0e-4,
        "target_area_m2": args.target_area_cm2 * 1.0e-4,
        "gas_pressure_Pa": args.pressure_Pa,
        "gas_temperature_K": args.gas_temp_K,
        "gas_exchange_frequency_per_s": args.gas_exchange_per_s,
        "metal_loss_frequency_per_s": args.metal_loss_per_s,
        "edge_to_center_ratio": args.edge_to_center,
        "target_edge_to_center_ratio": args.target_edge_to_center,
        "wall_kinetic_energy_factor": args.wall_kinetic_factor,
        "wall_sheath_energy_eV": args.wall_sheath_eV,
    }
    if args.mode == "B":
        model, _, operating_point = build_mode_b_model(
            ar_rates,
            metal_rates,
            target,
            voltage_V=args.voltage_V,
            current_A=args.current_A,
            power_coupling_efficiency=args.efficiency,
            plasma_potential_V=args.plasma_potential_V,
            **common,
        )
        return ar_rates, metal_rates, target, model, operating_point
    missing = [
        flag
        for flag, value in (
            ("--power-W", args.power_W),
            ("--target-ion-flux-m2-s", args.target_ion_flux_m2_s),
            ("--ion-impact-energy-eV", args.ion_impact_energy_eV),
        )
        if value is None
    ]
    if missing:
        raise ValueError("mode A requires " + ", ".join(missing))
    params = ArMetalParameters(
        absorbed_power_W=float(args.power_W),
        target_ion_flux_m2_s=float(args.target_ion_flux_m2_s),
        ion_impact_energy_eV=float(args.ion_impact_energy_eV),
        **common,
    )
    model = ArMetalGlobalModel(ar_rates, metal_rates, target, params)
    operating_point = None
    return ar_rates, metal_rates, target, model, operating_point


def _metal_export_kwargs_from_args(args: argparse.Namespace) -> dict:
    if args.mode == "B":
        return {
            "mode": "B",
            "voltage_V": args.voltage_V,
            "current_A": args.current_A,
            "power_coupling_efficiency": args.efficiency,
        }
    return {"mode": "A"}


def cmd_metal_steady(args: argparse.Namespace) -> int:
    ar_rates, metal_rates, target, model, operating_point = _metal_model_from_args(args)
    steady = solve_steady_metal(model, te_guesses=args.te_guesses)
    state = metal_steady_to_plasma_state(
        model,
        steady,
        state_id=args.state_id,
        **_metal_export_kwargs_from_args(args),
    )
    payload = {
        "model": "ar_metal_0d_global_model",
        "target": target.to_dict(),
        "ar_rates_dataset_id": ar_rates.dataset_id,
        "ar_rates_origin": ar_rates.origin,
        "metal_rates_dataset_id": metal_rates.dataset_id,
        "metal_rates_origin": metal_rates.origin,
        "mode": args.mode,
        "operating_point": operating_point,
        "steady": steady.to_row(),
        "data_credibility": state.applicability.get("data_credibility"),
        "state_id": state.state_id,
        "state_summary": state.summary(),
        "state_manifest": None,
    }
    if args.state_out:
        manifest = save_plasma_state(state, Path(args.state_out))
        payload["state_manifest"] = str(manifest)
    print(json.dumps(to_jsonable(payload), ensure_ascii=False, indent=2))
    return 0


def cmd_metal_transient(args: argparse.Namespace) -> int:
    ar_rates, metal_rates, target, model, operating_point = _metal_model_from_args(args)
    initial = solve_steady_metal(model, te_guesses=args.te_guesses)
    if args.duration_s <= 0.0:
        raise ValueError("--duration-s must be > 0")
    if args.n_times < 2:
        raise ValueError("--n-times must be >= 2")
    times = np.linspace(0.0, float(args.duration_s), int(args.n_times))
    transient = simulate_metal_transient(
        model,
        initial.state,
        times,
        method=args.method,
        rtol=args.rtol,
        track_conservation=not args.no_conservation,
    )
    state = metal_transient_to_plasma_state(
        model,
        transient,
        state_id=args.state_id,
        **_metal_export_kwargs_from_args(args),
    )
    payload = {
        "model": "ar_metal_0d_global_model",
        "target_element": target.element,
        "mode": args.mode,
        "operating_point": operating_point,
        "initial_steady": initial.to_row(),
        "duration_s": float(args.duration_s),
        "n_times": int(args.n_times),
        "final_state": transient.final_state.tolist(),
        "final_electron_temperature_eV": transient.final_electron_temperature_eV,
        "nfev": transient.nfev,
        "method": transient.method,
        "rtol": transient.rtol,
        "max_electron_particle_closure_relative": (
            None
            if transient.electron_particle_closure_relative is None
            else float(np.max(transient.electron_particle_closure_relative))
        ),
        "max_argon_nuclei_closure_relative": (
            None
            if transient.argon_nuclei_closure_relative is None
            else float(np.max(transient.argon_nuclei_closure_relative))
        ),
        "max_metal_nuclei_closure_relative": (
            None
            if transient.metal_nuclei_closure_relative is None
            else float(np.max(transient.metal_nuclei_closure_relative))
        ),
        "max_energy_closure_relative": (
            None
            if transient.energy_closure_relative is None
            else float(np.max(transient.energy_closure_relative))
        ),
        "data_credibility": state.applicability.get("data_credibility"),
        "state_id": state.state_id,
        "state_summary": state.summary(),
        "state_manifest": None,
    }
    if args.state_out:
        manifest = save_plasma_state(state, Path(args.state_out))
        payload["state_manifest"] = str(manifest)
    print(json.dumps(to_jsonable(payload), ensure_ascii=False, indent=2))
    return 0


def cmd_metal_scan(args: argparse.Namespace) -> int:
    if args.mode != "B":
        raise ValueError("metal-scan currently supports Mode B DC voltage scans only")
    ar_rates, metal_rates, target = _load_cli_metal_sources(args)
    scan = run_metal_voltage_scan(
        ar_rates,
        metal_rates,
        target,
        [float(v) for v in args.voltages],
        current_A=args.current_A,
        target_area_m2=args.target_area_cm2 * 1.0e-4,
        volume_m3=args.volume_L * 1.0e-3,
        effective_wall_loss_area_m2=args.wall_loss_area_cm2 * 1.0e-4,
        gas_pressure_Pa=args.pressure_Pa,
        gas_temperature_K=args.gas_temp_K,
        gas_exchange_frequency_per_s=args.gas_exchange_per_s,
        metal_loss_frequency_per_s=args.metal_loss_per_s,
        power_coupling_efficiency=args.efficiency,
        plasma_potential_V=args.plasma_potential_V,
        edge_to_center_ratio=args.edge_to_center,
        target_edge_to_center_ratio=args.target_edge_to_center,
        wall_kinetic_energy_factor=args.wall_kinetic_factor,
        wall_sheath_energy_eV=args.wall_sheath_eV,
    )
    payload = {
        "model": "ar_metal_0d_global_model",
        "target_element": target.element,
        "ar_rates_dataset_id": ar_rates.dataset_id,
        "metal_rates_dataset_id": metal_rates.dataset_id,
        "mode": "B",
        "rows": scan.to_dict(orient="records"),
        "csv_out": None,
    }
    if args.csv_out:
        path = Path(args.csv_out)
        path.parent.mkdir(parents=True, exist_ok=True)
        scan.to_csv(path, index=False, encoding="utf-8-sig")
        payload["csv_out"] = str(path)
    print(json.dumps(to_jsonable(payload), ensure_ascii=False, indent=2))
    return 0


# ---------------------------------------------------------------------------
# Phase 3 HiPIMS IRM CLI case
# ---------------------------------------------------------------------------


def _hipims_model_from_args(args: argparse.Namespace):
    ar_rates, metal_rates, target = _load_cli_metal_sources(args)
    if getattr(args, "waveform_csv", None):
        spec = WaveformImportSpec(
            time_column=args.waveform_time_column,
            voltage_column=args.waveform_voltage_column,
            current_column=args.waveform_current_column,
            time_unit=args.waveform_time_unit,
            voltage_polarity=args.waveform_voltage_polarity,
            current_polarity=args.waveform_current_polarity,
            period_s=args.waveform_period_s,
            resample_n=args.waveform_resample_n,
            endpoint_policy=args.waveform_endpoint_policy,
            outlier_policy=args.waveform_outlier_policy,
            max_abs_voltage_V=args.waveform_max_abs_voltage_V,
            max_abs_current_A=args.waveform_max_abs_current_A,
            notes="Imported via CLI hipims-periodic --waveform-csv; source license/class must be tracked separately.",
        )
        wave_result = import_waveform_csv(args.waveform_csv, spec)
        waveform = wave_result.waveform
    else:
        waveform = build_trapezoidal_pulse_waveform(
            period_s=args.period_us * 1.0e-6,
            on_voltage_V=args.on_voltage_V,
            on_current_A=args.on_current_A,
            pulse_duration_s=args.pulse_us * 1.0e-6,
            rise_s=args.rise_us * 1.0e-6,
            fall_s=args.fall_us * 1.0e-6,
            current_delay_s=args.current_delay_us * 1.0e-6,
            n_uniform=args.n_uniform,
        )
    params = IrmParameters(
        volume_ir_m3=args.volume_ir_L * 1.0e-3,
        volume_bulk_m3=args.volume_bulk_L * 1.0e-3,
        target_area_m2=args.target_area_cm2 * 1.0e-4,
        effective_wall_loss_area_bulk_m2=args.wall_loss_area_bulk_cm2 * 1.0e-4,
        effective_wall_loss_area_ir_m2=args.wall_loss_area_ir_cm2 * 1.0e-4,
        gas_pressure_Pa=args.pressure_Pa,
        gas_temperature_K=args.gas_temp_K,
        gas_exchange_frequency_per_s=args.gas_exchange_per_s,
        metal_loss_frequency_per_s=args.metal_loss_per_s,
        ir_bulk_exchange_frequency_per_s=args.ir_bulk_exchange_per_s,
        electron_energy_exchange_frequency_per_s=args.electron_energy_exchange_per_s,
        rarefaction_coupling=args.rarefaction_coupling,
        see_heating_efficiency=args.see_efficiency,
        other_heating_efficiency=args.other_efficiency,
        other_heating_ir_fraction=args.other_ir_fraction,
        power_deposition_model=args.power_deposition_model,
        fast_secondary_recapture_fraction=args.fast_secondary_recapture_fraction,
        fast_secondary_bulk_fraction=args.fast_secondary_bulk_fraction,
        self_sputter_yield_ratio=args.self_sputter_ratio,
        plasma_potential_V=args.plasma_potential_V,
        edge_to_center_ratio=args.edge_to_center,
        target_edge_to_center_ratio=args.target_edge_to_center,
        wall_kinetic_energy_factor=args.wall_kinetic_factor,
        wall_sheath_energy_eV=args.wall_sheath_eV,
        current_closure=args.current_closure,
        metal_level_model=args.metal_level_model,
        include_theoretical_metal_elastic=args.include_theoretical_metal_elastic,
        low_te_collision_model=args.low_te_collision_model,
        low_te_extension_floor_eV=args.low_te_extension_floor_eV,
        control_mode=args.control_mode,
        circuit_model=args.circuit_model,
        series_resistance_ohm=args.series_resistance_ohm,
        couple_neutral_gas_dynamic=args.couple_neutral_gas_dynamic,
        neutral_gas_refill_frequency_per_s=args.neutral_gas_refill_frequency_per_s,
        neutral_gas_pressure_exchange_volume_flow_m3_s=args.neutral_gas_exchange_flow_m3_s,
        neutral_gas_wall_energy_loss_frequency_per_s=args.neutral_gas_wall_loss_frequency_per_s,
        couple_ar_star_penning=args.couple_ar_star_penning,
        ar_star_initial_density_m3=args.ar_star_initial_density_m3,
        ar_star_quenching_frequency_per_s=args.ar_star_quenching_frequency_per_s,
        ar_star_wall_loss_frequency_per_s=args.ar_star_wall_loss_frequency_per_s,
        ar_star_stepwise_rate_m3_s=args.ar_star_stepwise_rate_m3_s,
        ar_star_penning_rate_m3_s=args.ar_star_penning_rate_m3_s,
        couple_two_group_electrons=args.couple_two_group_electrons,
        two_group_hot_fraction=args.two_group_hot_fraction,
        two_group_input_hot_fraction=args.two_group_input_hot_fraction,
        two_group_intergroup_exchange_frequency_per_s=args.two_group_intergroup_exchange_frequency_per_s,
        two_group_cold_ionization_rate_m3_s=args.two_group_cold_ionization_rate_m3_s,
        two_group_hot_ionization_rate_m3_s=args.two_group_hot_ionization_rate_m3_s,
    )
    low_te_rates = None
    if args.low_te_collision_model == "cross_section_extension":
        if not args.low_te_metal_manifest:
            raise ValueError(
                "--low-te-collision-model cross_section_extension requires --low-te-metal-manifest "
                "(ALADDIN Cu I cross-section dataset)"
            )
        low_te_rates = load_rate_dataset(
            args.low_te_metal_manifest, allow_restricted_local=bool(args.allow_restricted_local)
        )
    model = HipimsIrmModel(ar_rates, metal_rates, target, params, waveform, low_te_metal_rates=low_te_rates)
    return ar_rates, metal_rates, target, model


def cmd_hipims_periodic(args: argparse.Namespace) -> int:
    ar_rates, metal_rates, target, model = _hipims_model_from_args(args)
    continuation_payload = None
    active_model = model
    if args.continuation_target_scale is not None:
        target_scale = float(args.continuation_target_scale)

        def factory(scale: float):
            scaled_waveform = HipimsWaveform(
                time_s=model.waveform.time_s.copy(),
                current_A=model.waveform.current_A * float(scale),
                voltage_V=model.waveform.voltage_V.copy(),
            )
            return HipimsIrmModel(
                model.ar_rates,
                model.metal_rates,
                model.target,
                model.params,
                scaled_waveform,
                low_te_metal_rates=getattr(model, "_low_te_metal_rates", None),
            )

        checkpoint_path = Path(args.checkpoint) if args.checkpoint else None
        cont = solve_periodic_hipims_continuation(
            factory,
            start=float(args.continuation_start_scale),
            target=target_scale,
            initial_step=float(args.continuation_initial_step),
            max_step=float(args.continuation_max_step),
            max_total_attempts=int(args.continuation_max_attempts),
            solve_kwargs={
                "periodic_tolerance": args.periodic_tolerance,
                "closure_tolerance": args.closure_tolerance,
                "max_periods": args.max_periods,
                "rtol": args.rtol,
                "final_rtol": args.final_rtol,
                "outputs_per_period": args.outputs_per_period,
                "method": args.method,
            },
            checkpoint_path=checkpoint_path,
            resume_from_checkpoint=bool(args.resume_checkpoint),
        )
        active_model = factory(float(cont.reached_parameter))
        if cont.last_converged_solution is not None:
            solution = cont.last_converged_solution
        elif cont.converged and cont.last_converged_state is not None:
            solution = solve_periodic_hipims(
                active_model,
                initial_state=cont.last_converged_state,
                periodic_tolerance=args.periodic_tolerance,
                closure_tolerance=args.closure_tolerance,
                max_periods=args.max_periods,
                rtol=args.rtol,
                final_rtol=args.final_rtol,
                outputs_per_period=args.outputs_per_period,
                method=args.method,
            )
        else:
            raise ValueError(
                f"continuation did not converge to target {target_scale}: reached {cont.reached_parameter} ({cont.message})"
            )
        continuation_payload = {
            "converged": bool(cont.converged),
            "start_parameter": float(cont.start_parameter),
            "target_parameter": float(cont.target_parameter),
            "reached_parameter": float(cont.reached_parameter),
            "resumed_from_parameter": cont.resumed_from_parameter,
            "checkpoint_saves": int(cont.checkpoint_saves),
            "message": cont.message,
            "attempts": [
                {
                    "parameter_value": float(a.parameter_value),
                    "status": a.status,
                    "converged": bool(a.converged),
                    "elapsed_s": float(a.elapsed_s),
                    "n_periods": a.n_periods,
                    "error_type": a.error_type,
                    "error_message": a.error_message,
                    "period_index": a.period_index,
                }
                for a in cont.attempts
            ],
        }
    else:
        solution = solve_periodic_hipims(
            model,
            periodic_tolerance=args.periodic_tolerance,
            closure_tolerance=args.closure_tolerance,
            max_periods=args.max_periods,
            rtol=args.rtol,
            final_rtol=args.final_rtol,
            outputs_per_period=args.outputs_per_period,
            method=args.method,
        )
    state = hipims_periodic_to_plasma_state(
        active_model,
        solution,
        mode="B",
        state_id=args.state_id,
    )
    payload = {
        "model": "ar_metal_hipims_irm_0d_two_zone",
        "target": target.to_dict(),
        "ar_rates_dataset_id": ar_rates.dataset_id,
        "ar_rates_origin": ar_rates.origin,
        "ar_rates_source_class": ar_rates.source_class,
        "metal_rates_dataset_id": metal_rates.dataset_id,
        "metal_rates_origin": metal_rates.origin,
        "metal_rates_source_class": metal_rates.source_class,
        "waveform": active_model.waveform.to_dict(),
        "periodic": {
            "converged": solution.converged,
            "n_periods_iterated": solution.n_periods,
            "period_s": solution.period_s,
            "period_metrics": solution.period_metrics,
            "summary": solution.summary,
            "message": solution.message,
        },
        "phase15_coupling": {
            "neutral_gas_dynamic": bool(active_model.params.couple_neutral_gas_dynamic),
            "ar_star_penning": bool(active_model.params.couple_ar_star_penning),
            "two_group_electrons": bool(active_model.params.couple_two_group_electrons),
            "state_size": int(active_model.state_size),
            "state_names": list(active_model.state_names),
        },
        "continuation": continuation_payload,
        "data_credibility": state.applicability.get("data_credibility"),
        "state_id": state.state_id,
        "state_summary": state.summary(),
        "state_manifest": None,
        "periods_csv_out": None,
    }
    if args.periods_csv_out:
        path = Path(args.periods_csv_out)
        path.parent.mkdir(parents=True, exist_ok=True)
        solution.period_summaries.to_csv(path, index=False, encoding="utf-8-sig")
        payload["periods_csv_out"] = str(path)
    if args.state_out:
        manifest = save_plasma_state(state, Path(args.state_out))
        payload["state_manifest"] = str(manifest)
    print(json.dumps(to_jsonable(payload), ensure_ascii=False, indent=2))
    return 0


# ---------------------------------------------------------------------------
# Phase 4 Berg reactive-sputtering CLI cases
# ---------------------------------------------------------------------------


def cmd_berg_branch(args: argparse.Namespace) -> int:
    params = get_case(args.case)
    branch = compute_steady_branch(params)
    payload: dict = {
        "model": "berg_reactive_sputtering_surface",
        "case": args.case,
        "case_info": CASE_INFO.get(args.case, {}),
        "parameters": params.to_dict(),
        "metrics": branch.metrics,
        "folds": branch.folds,
        "roots": [],
        "csv_out": None,
    }
    if args.flow_sccm is not None:
        states = find_steady_states(params, float(args.flow_sccm))
        payload["flow_sccm"] = float(args.flow_sccm)
        payload["roots"] = [state.to_row() for state in states]
    if args.csv_out:
        path = Path(args.csv_out)
        path.parent.mkdir(parents=True, exist_ok=True)
        pd.DataFrame(
            {
                "p_Pa": branch.p_Pa,
                "q_sccm": branch.q_sccm,
                "theta_target": branch.theta_target,
                "theta_collector": branch.theta_collector,
                "relative_deposition_flux": branch.relative_deposition_flux,
                "max_real_eigenvalue": branch.max_real_eigenvalue,
                "stable": branch.stable,
            }
        ).to_csv(path, index=False, encoding="utf-8-sig")
        payload["csv_out"] = str(path)
    print(json.dumps(to_jsonable(payload), ensure_ascii=False, indent=2))
    return 0


def cmd_berg_coupled(args: argparse.Namespace) -> int:
    ar_rates, metal_rates, target = _load_cli_metal_sources(args)
    gas_params = al_n2_synthetic_case()
    target_area_m2 = args.target_area_cm2 * 1.0e-4
    if not math.isclose(target_area_m2, gas_params.target_area_m2, rel_tol=1.0e-9, abs_tol=1.0e-12):
        gas_params = gas_params.with_updates(target_area_m2=target_area_m2)
    discharge_config = {
        "voltage_V": args.voltage_V,
        "current_A": args.current_A,
        "target_area_m2": target_area_m2,
        "volume_m3": args.volume_L * 1.0e-3,
        "effective_wall_loss_area_m2": args.wall_loss_area_cm2 * 1.0e-4,
        "gas_pressure_Pa": args.pressure_Pa,
        "gas_temperature_K": args.gas_temp_K,
        "gas_exchange_frequency_per_s": args.gas_exchange_per_s,
        "metal_loss_frequency_per_s": args.metal_loss_per_s,
        "power_coupling_efficiency": args.efficiency,
        "edge_to_center_ratio": args.edge_to_center,
        "target_edge_to_center_ratio": args.target_edge_to_center,
        "wall_kinetic_energy_factor": args.wall_kinetic_factor,
        "wall_sheath_energy_eV": args.wall_sheath_eV,
    }
    result = solve_coupled_plasma_surface(
        ar_rates,
        metal_rates,
        target,
        discharge_config,
        gas_params,
        args.flow_sccm,
        branch=args.branch,
        compound_to_metal_see_ratio=args.compound_see_ratio,
        reference_ion_energy_eV=args.reference_ion_energy_eV,
        max_iterations=args.max_iterations,
        tolerance=args.tolerance,
        state_id=args.state_id,
    )
    payload = {
        "model": "berg_reactive_sputtering_surface_two_way_coupling",
        "target": target.to_dict(),
        "summary": result.summary(),
        "iterations": result.iterations.to_dict(orient="records"),
        "data_credibility": result.plasma_state.applicability.get("data_credibility"),
        "state_id": result.plasma_state.state_id,
        "state_summary": result.plasma_state.summary(),
        "state_manifest": None,
        "iterations_csv_out": None,
    }
    if args.iterations_csv_out:
        path = Path(args.iterations_csv_out)
        path.parent.mkdir(parents=True, exist_ok=True)
        result.iterations.to_csv(path, index=False, encoding="utf-8-sig")
        payload["iterations_csv_out"] = str(path)
    if args.state_out:
        manifest = save_plasma_state(result.plasma_state, Path(args.state_out))
        payload["state_manifest"] = str(manifest)
    print(json.dumps(to_jsonable(payload), ensure_ascii=False, indent=2))
    return 0


def cmd_run_case(args: argparse.Namespace) -> int:
    result = run_condition_config(
        args.config,
        output_dir=args.output_dir,
        state_out=args.state_out,
        run_record_out=args.record_out,
        extra_csv_out=args.extra_csv_out,
    )
    print(json.dumps(to_jsonable(result), ensure_ascii=False, indent=2))
    return 0


def cmd_validate_config(args: argparse.Namespace) -> int:
    payload: dict[str, Any] = {}
    device = load_device_config(args.device_config)
    payload["device_config"] = device.to_dict()
    if args.condition_config:
        condition = load_condition_config(args.condition_config)
        payload["condition_config"] = condition.to_dict()
    print(json.dumps(to_jsonable(payload), ensure_ascii=False, indent=2))
    return 0


def cmd_data_requirements(args: argparse.Namespace) -> int:
    registry = load_data_requirement_registry()
    payload = {
        "registry_version": registry["registry_version"],
        "summary": requirement_summary(registry),
        "requirements": registry["requirements"],
    }
    print(json.dumps(to_jsonable(payload), ensure_ascii=False, indent=2))
    return 0


def cmd_model_capabilities(args: argparse.Namespace) -> int:
    payload = load_model_capabilities()
    if args.model:
        payload = get_model_capability(args.model)
    print(json.dumps(to_jsonable(payload), ensure_ascii=False, indent=2))
    return 0


def cmd_literature_benchmarks(args: argparse.Namespace) -> int:
    payload = {
        "physical_validation_status": physical_validation_status(),
        "benchmark": get_literature_benchmark(args.benchmark_id),
    }
    print(json.dumps(to_jsonable(payload), ensure_ascii=False, indent=2))
    return 0


def cmd_arspec_request(args: argparse.Namespace) -> int:
    if args.input == "demo":
        state = make_demo_state()
    else:
        state = load_plasma_state(Path(args.input))
    request = build_arspec_cr_request(state, request_id=args.request_id)
    output_path = None
    if args.output:
        output_path = write_arspec_cr_request(request, Path(args.output))
    payload = {
        "schema": request["schema"],
        "schema_version": request["schema_version"],
        "request_id": request["request_id"],
        "n_records": len(request["records"]),
        "output": None if output_path is None else str(output_path),
        "summary": {
            "source_state": request["source_state"],
            "handling": request["handling"],
            "spectral_forward_included": request["spectral_forward"]["included"],
            "warnings": request["warnings"],
        },
    }
    print(json.dumps(to_jsonable(payload), ensure_ascii=False, indent=2))
    return 0


def cmd_validate_arspec_request(args: argparse.Namespace) -> int:
    request = load_arspec_cr_request(Path(args.path))
    print(
        json.dumps(
            {
                "schema": request["schema"],
                "schema_version": request["schema_version"],
                "request_id": request["request_id"],
                "source_state": request["source_state"],
                "n_records": len(request["records"]),
                "spectral_forward": request["spectral_forward"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    return 0


def _spectral_backend_config_from_args(args: argparse.Namespace) -> dict[str, Any]:
    backend_config: dict[str, Any] = {}
    for key, value in (
        ("model_id", getattr(args, "model_id", None)),
        ("python_executable", getattr(args, "python_executable", None)),
        ("asset_root", getattr(args, "asset_root", None)),
        ("arspectwin_src", getattr(args, "arspectwin_src", None)),
        ("consumer_script", getattr(args, "consumer_script", None)),
        ("cache_dir", getattr(args, "cache_dir", None)),
        ("response_dir", getattr(args, "response_dir", None)),
        ("eedf_policy", getattr(args, "eedf_policy", None)),
        ("temperature_policy", getattr(args, "temperature_policy", None)),
        ("min_nm", getattr(args, "min_nm", None)),
        ("max_nm", getattr(args, "max_nm", None)),
        ("los_m", getattr(args, "los_m", None)),
        ("target_tolerance", getattr(args, "target_tolerance", None)),
    ):
        if value is not None:
            backend_config[key] = value
    response_paths = getattr(args, "response_paths", None)
    if response_paths:
        backend_config["response_paths"] = list(response_paths)
    return backend_config


def _zone_weights_from_json(raw: str | None) -> dict[str, float] | None:
    if raw is None:
        return None
    parsed = json.loads(raw)
    if not isinstance(parsed, dict):
        raise ValueError("--zone-weights-json must be a JSON object mapping zone id to weight")
    return {str(key): float(value) for key, value in parsed.items()}


def cmd_spectral_standard_cases(args: argparse.Namespace) -> int:
    backend_config = _spectral_backend_config_from_args(args)
    summary = run_standard_cases(
        Path(args.output_dir),
        case_ids=args.case_ids,
        backend=args.backend,
        backend_config=backend_config,
        time_indices=args.time_indices,
        zone_ids=args.zone_ids,
        zone_weights=_zone_weights_from_json(args.zone_weights_json),
        include_transitions=not args.no_transitions,
        write_csv=not args.no_csv,
        rel_tol=args.rel_tol,
    )
    if args.summary_out:
        summary_path = Path(args.summary_out)
        summary_path.parent.mkdir(parents=True, exist_ok=True)
        summary_path.write_text(
            json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
            encoding="utf-8",
        )
    payload = {
        "schema": summary.get("schema"),
        "schema_version": summary.get("schema_version"),
        "backend": summary.get("backend"),
        "cases_requested": summary.get("cases_requested"),
        "n_cases": summary.get("n_cases"),
        "n_passed": summary.get("n_passed"),
        "n_failed": summary.get("n_failed"),
        "all_ok": summary.get("all_ok"),
        "cases": [
            {
                "case_id": item.get("case_id"),
                "ok": item.get("ok"),
                "error": item.get("error"),
                "discharge_type": item.get("discharge_type"),
                "expected_complete_period": item.get("expected_complete_period"),
                "periodicity_checks": item.get("periodicity_checks"),
                "complete_period": ((item.get("pipeline") or {}).get("periodicity") or {}).get("complete_period"),
                "pulse_applicable": ((item.get("pipeline") or {}).get("pulse_integrated") or {}).get("applicable"),
                "validation": (item.get("pipeline") or {}).get("validation"),
                "pulse_integrated": (item.get("pipeline") or {}).get("pulse_integrated"),
                "top_integrated_lines": (item.get("pipeline") or {}).get("top_integrated_lines"),
                "state": item.get("state"),
                "artifact_files": (item.get("pipeline") or {}).get("artifact_files"),
                "elapsed_s": item.get("elapsed_s"),
            }
            for item in (summary.get("cases") or [])
        ],
        "elapsed_s": summary.get("elapsed_s"),
        "limitations": summary.get("limitations"),
    }
    print(json.dumps(to_jsonable(payload), ensure_ascii=False, indent=2, allow_nan=False))
    return 0 if summary.get("all_ok") else 5


def cmd_spectral_aline_handoff(args: argparse.Namespace) -> int:
    backend_config = _spectral_backend_config_from_args(args)
    summary = run_aline_handoff_spectral(
        Path(args.handoff),
        Path(args.output_dir),
        backend=args.backend,
        backend_config=backend_config,
        time_indices=args.time_indices,
        zone_ids=args.zone_ids,
        zone_weights=_zone_weights_from_json(args.zone_weights_json),
        request_id=args.request_id,
        created_utc=args.created_utc,
        include_transitions=not args.no_transitions,
        write_csv=not args.no_csv,
        rel_tol=args.rel_tol,
        save_state=args.save_state,
    )
    if args.summary_out:
        summary_path = Path(args.summary_out)
        summary_path.parent.mkdir(parents=True, exist_ok=True)
        summary_path.write_text(
            json.dumps(to_jsonable(summary), ensure_ascii=False, indent=2, allow_nan=False) + "\n",
            encoding="utf-8",
        )
    payload = {
        "schema": summary.get("schema"),
        "schema_version": summary.get("schema_version"),
        "case_id": summary.get("case_id"),
        "ok": summary.get("ok"),
        "source_handoff_sha256": summary.get("source_handoff_sha256"),
        "state": summary.get("state"),
        "periodicity_checks": summary.get("periodicity_checks"),
        "pipeline": {
            "ok": (summary.get("pipeline") or {}).get("ok"),
            "backend": (summary.get("pipeline") or {}).get("backend"),
            "selection": (summary.get("pipeline") or {}).get("selection"),
            "validation": (summary.get("pipeline") or {}).get("validation"),
            "periodicity": (summary.get("pipeline") or {}).get("periodicity"),
            "pulse_integrated": (summary.get("pipeline") or {}).get("pulse_integrated"),
            "top_integrated_lines": (summary.get("pipeline") or {}).get("top_integrated_lines"),
            "artifact_files": (summary.get("pipeline") or {}).get("artifact_files"),
        },
        "elapsed_s": summary.get("elapsed_s"),
    }
    print(json.dumps(to_jsonable(payload), ensure_ascii=False, indent=2, allow_nan=False))
    return 0 if summary.get("ok") else 5


def cmd_spectral_run(args: argparse.Namespace) -> int:
    backend_config = _spectral_backend_config_from_args(args)
    if args.zone_weights_json is not None:
        zone_weights = json.loads(args.zone_weights_json)
        if not isinstance(zone_weights, dict):
            raise ValueError("--zone-weights-json must be a JSON object mapping zone id to weight")
    else:
        zone_weights = None
    result = run_spectral_pipeline(
        Path(args.state),
        backend=args.backend,
        backend_config=backend_config,
        request_id=args.request_id,
        created_utc=args.created_utc,
        request_path=args.request_path,
        time_indices=args.time_indices,
        zone_ids=args.zone_ids,
        zone_weights=zone_weights,
        output_dir=args.output_dir,
        include_transitions=not args.no_transitions,
        rel_tol=args.rel_tol,
        write_csv=not args.no_csv,
    )
    aggregation = result.get("aggregation") or {}
    payload = {
        "schema": result.get("schema"),
        "version": result.get("version"),
        "ok": bool((result.get("validation") or {}).get("all_records_ok")),
        "request_id": result.get("request_id"),
        "request_content_sha256": result.get("request_content_sha256"),
        "source_state": result.get("source_state"),
        "backend": result.get("backend"),
        "selection": result.get("selection"),
        "validation": result.get("validation"),
        "aggregation": {
            "period_s": aggregation.get("period_s"),
            "complete_period": aggregation.get("complete_period"),
            "integration_method": aggregation.get("integration_method"),
            "integration_span_s": aggregation.get("integration_span_s"),
            "selected_time_indices": aggregation.get("selected_time_indices"),
            "selected_zone_ids": aggregation.get("selected_zone_ids"),
            "zone_weights_normalized": aggregation.get("zone_weights_normalized"),
            "top_integrated_lines": aggregation.get("top_integrated_lines"),
            "pulse_integrated": aggregation.get("pulse_integrated"),
        },
        "periodicity": result.get("periodicity"),
        "fingerprints": result.get("fingerprints"),
        "artifact_paths": result.get("artifact_paths"),
        "limitations": result.get("limitations"),
        "state_modified": result.get("state_modified"),
        "arspec_repository_modified": result.get("arspec_repository_modified"),
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False))
    return 0


def cmd_batch_validate(args: argparse.Namespace) -> int:
    spec_path = Path(args.spec)
    spec = load_batch_spec(spec_path)
    validation = validate_batch_spec(spec, spec_path=spec_path)
    compatibility = check_batch_compatibility(spec, spec_path=spec_path)
    payload = {
        "validation": validation,
        "compatibility": compatibility,
        "ok": bool(compatibility["ok"]),
        "prerequisites_ok": bool(compatibility["prerequisites_ok"]),
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False))
    return 0 if compatibility["ok"] and compatibility["prerequisites_ok"] else 3


def cmd_batch_run(args: argparse.Namespace) -> int:
    result = run_batch(
        Path(args.spec),
        output_dir=args.output_dir,
        resume=not args.no_resume,
        only_tasks=args.only_tasks,
        max_retries_override=args.max_retries,
    )
    payload = {
        "batch_id": result.get("batch_id"),
        "output_root": result.get("output_root"),
        "status_path": result.get("status_path"),
        "counts": result.get("counts"),
        "tasks": {
            task_id: {
                "task_id": entry.get("task_id"),
                "kind": entry.get("kind"),
                "status": entry.get("status"),
                "cache_hit": entry.get("cache_hit"),
                "attempts_total": entry.get("attempts_total"),
                "error": entry.get("error"),
                "cache_key": entry.get("cache_key"),
            }
            for task_id, entry in (result.get("tasks") or {}).items()
        },
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False))
    failed = bool((result.get("counts") or {}).get("failed")) or bool((result.get("counts") or {}).get("skipped"))
    return 0 if not failed else 4


def cmd_batch_status(args: argparse.Namespace) -> int:
    status = load_batch_status(Path(args.output_dir))
    payload = {
        "schema": status.get("schema"),
        "version": status.get("version"),
        "batch_id": status.get("batch_id"),
        "counts": status.get("counts"),
        "updated_utc": status.get("updated_utc"),
        "tasks": {
            task_id: {
                "task_id": entry.get("task_id"),
                "kind": entry.get("kind"),
                "status": entry.get("status"),
                "cache_hit": entry.get("cache_hit"),
                "attempts_total": entry.get("attempts_total"),
                "error": entry.get("error"),
            }
            for task_id, entry in (status.get("tasks") or {}).items()
        },
    }
    print(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False))
    return 0


def cmd_app(args: argparse.Namespace) -> int:
    root = Path(__file__).resolve().parents[2]
    return subprocess.call([sys.executable, "-m", "streamlit", "run", str(root / "app.py")])


def _add_rates_source_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--manifest", default=None, help="Rate manifest JSON (default: built-in synthetic benchmark)")
    parser.add_argument(
        "--allow-restricted-local",
        action="store_true",
        help="Allow loading a non-redistributable manifest from data_local/",
    )


def _add_global_model_args(parser: argparse.ArgumentParser) -> None:
    _add_rates_source_args(parser)
    parser.add_argument("--mode", choices=["A", "B"], default="A", help="A: direct absorbed power; B: DC eta|V|I")
    parser.add_argument("--power-W", type=float, default=200.0, help="Absorbed power [W] for mode A")
    parser.add_argument("--voltage-V", type=float, default=None, help="DC target/discharge voltage [V], mode B")
    parser.add_argument("--current-A", type=float, default=None, help="DC discharge current magnitude [A], mode B")
    parser.add_argument("--efficiency", type=float, default=1.0, help="Effective power coupling eta_abs for mode B")
    parser.add_argument("--pressure-Pa", type=float, default=0.5)
    parser.add_argument("--volume-L", type=float, default=10.0)
    parser.add_argument("--wall-loss-area-cm2", type=float, default=500.0)
    parser.add_argument("--gas-temp-K", type=float, default=300.0)
    parser.add_argument("--gas-exchange-per-s", type=float, default=10.0)
    parser.add_argument("--edge-to-center", type=float, default=1.0)
    parser.add_argument("--wall-kinetic-factor", type=float, default=2.0)
    parser.add_argument("--wall-sheath-eV", type=float, default=0.0)
    parser.add_argument("--include-excited-pool", action="store_true")
    parser.add_argument("--star-quench-per-s", type=float, default=None)
    parser.add_argument("--stepwise-process-id", default=None)
    parser.add_argument("--elastic-process-id", default="ar_elastic_momentum_transfer")
    parser.add_argument("--ionization-process-id", default="ar_ionization")
    parser.add_argument("--excitation-process-id", default="ar_excitation_lumped")
    parser.add_argument("--te-guesses", nargs="+", type=float, default=None)
    parser.add_argument("--state-id", default=None)
    parser.add_argument("--state-out", default=None, help="Write full PlasmaState v0.1 manifest+.npz to this path")


def _add_metal_model_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--target", choices=["Al", "Cu"], default="Al", help="Metal target element")
    parser.add_argument("--target-manifest", default=None, help="Explicit target manifest JSON (default: bundled synthetic target manifest)")
    parser.add_argument("--ar-manifest", default=None, help="Ar rate manifest JSON (default: built-in synthetic benchmark)")
    parser.add_argument("--metal-manifest", default=None, help="Metal rate manifest JSON (default: built-in synthetic metal benchmark)")
    parser.add_argument("--allow-restricted-local", action="store_true", help="Allow loading non-redistributable manifests from data_local/")
    parser.add_argument("--mode", choices=["A", "B"], default="B", help="B: DC V/I target constraints; A: direct power/target flux/energy")
    parser.add_argument("--voltage-V", type=float, default=-350.0, help="DC target voltage [V], mode B")
    parser.add_argument("--current-A", type=float, default=2.0, help="DC discharge current magnitude [A], mode B")
    parser.add_argument("--efficiency", type=float, default=0.7, help="Effective power coupling eta_abs for mode B")
    parser.add_argument("--plasma-potential-V", type=float, default=0.0, help="Optional plasma potential correction for ion impact energy")
    parser.add_argument("--power-W", type=float, default=None, help="Mode A absorbed power [W]")
    parser.add_argument("--target-ion-flux-m2-s", type=float, default=None, help="Mode A total target ion flux density [m^-2 s^-1]")
    parser.add_argument("--ion-impact-energy-eV", type=float, default=None, help="Mode A ion impact energy [eV]")
    parser.add_argument("--pressure-Pa", type=float, default=0.5)
    parser.add_argument("--volume-L", type=float, default=10.0)
    parser.add_argument("--wall-loss-area-cm2", type=float, default=500.0)
    parser.add_argument("--target-area-cm2", type=float, default=50.0)
    parser.add_argument("--gas-temp-K", type=float, default=300.0)
    parser.add_argument("--gas-exchange-per-s", type=float, default=10.0)
    parser.add_argument("--metal-loss-per-s", type=float, default=200.0, help="Effective metal neutral loss frequency [s^-1]")
    parser.add_argument("--edge-to-center", type=float, default=1.0)
    parser.add_argument("--target-edge-to-center", type=float, default=1.0)
    parser.add_argument("--wall-kinetic-factor", type=float, default=2.0)
    parser.add_argument("--wall-sheath-eV", type=float, default=0.0)
    parser.add_argument("--te-guesses", nargs="+", type=float, default=None)
    parser.add_argument("--state-id", default=None)
    parser.add_argument("--state-out", default=None, help="Write full PlasmaState v0.1 manifest+.npz to this path")


def _add_hipims_model_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--target", choices=["Al", "Cu"], default="Al", help="Metal target element")
    parser.add_argument("--target-manifest", default=None, help="Explicit target manifest JSON (default: bundled synthetic target manifest)")
    parser.add_argument("--ar-manifest", default=None)
    parser.add_argument("--metal-manifest", default=None)
    parser.add_argument("--allow-restricted-local", action="store_true")
    parser.add_argument("--waveform-csv", default=None, help="Use a CSV waveform (one period, voltage/current columns) instead of the synthetic trapezoid")
    parser.add_argument("--waveform-time-column", default="time")
    parser.add_argument("--waveform-voltage-column", default="voltage")
    parser.add_argument("--waveform-current-column", default="current")
    parser.add_argument("--waveform-time-unit", choices=["s", "ms", "us", "ns"], default="s")
    parser.add_argument("--waveform-voltage-polarity", choices=["as_recorded", "invert"], default="as_recorded")
    parser.add_argument("--waveform-current-polarity", choices=["as_recorded", "invert"], default="as_recorded")
    parser.add_argument("--waveform-period-s", type=float, default=None)
    parser.add_argument("--waveform-resample-n", type=int, default=None)
    parser.add_argument("--waveform-endpoint-policy", choices=["require", "average"], default="require")
    parser.add_argument("--waveform-outlier-policy", choices=["error", "clip"], default="error")
    parser.add_argument("--waveform-max-abs-voltage-V", type=float, default=None)
    parser.add_argument("--waveform-max-abs-current-A", type=float, default=None)
    parser.add_argument("--period-us", type=float, default=1000.0, help="Waveform period [us]")
    parser.add_argument("--pulse-us", type=float, default=100.0, help="Voltage pulse duration [us]")
    parser.add_argument("--rise-us", type=float, default=10.0, help="Rise time [us]")
    parser.add_argument("--fall-us", type=float, default=10.0, help="Fall time [us]")
    parser.add_argument("--current-delay-us", type=float, default=10.0, help="Current pulse onset delay within voltage pulse [us]")
    parser.add_argument("--on-voltage-V", type=float, default=-600.0, help="On-pulse target voltage [V]")
    parser.add_argument("--on-current-A", type=float, default=10.0, help="Peak on-pulse current magnitude [A]")
    parser.add_argument("--n-uniform", type=int, default=101)
    parser.add_argument("--volume-ir-L", type=float, default=1.0)
    parser.add_argument("--volume-bulk-L", type=float, default=9.0)
    parser.add_argument("--target-area-cm2", type=float, default=50.0)
    parser.add_argument("--wall-loss-area-bulk-cm2", type=float, default=500.0)
    parser.add_argument("--wall-loss-area-ir-cm2", type=float, default=0.0)
    parser.add_argument("--pressure-Pa", type=float, default=0.5)
    parser.add_argument("--gas-temp-K", type=float, default=300.0)
    parser.add_argument("--gas-exchange-per-s", type=float, default=1000.0)
    parser.add_argument("--metal-loss-per-s", type=float, default=200.0)
    parser.add_argument("--ir-bulk-exchange-per-s", type=float, default=1000.0)
    parser.add_argument("--electron-energy-exchange-per-s", type=float, default=5000.0)
    parser.add_argument("--rarefaction-coupling", type=float, default=10.0)
    parser.add_argument("--see-efficiency", type=float, default=0.7)
    parser.add_argument("--other-efficiency", type=float, default=0.1)
    parser.add_argument("--other-ir-fraction", type=float, default=0.5)
    parser.add_argument(
        "--power-deposition-model",
        choices=["simplified", "two_channel"],
        default="simplified",
        help="Power deposition routing model (Phase 10)",
    )
    parser.add_argument("--fast-secondary-recapture-fraction", type=float, default=0.0)
    parser.add_argument("--fast-secondary-bulk-fraction", type=float, default=0.0)
    parser.add_argument(
        "--current-closure",
        choices=["imposed", "bohm_limited", "predicted"],
        default="imposed",
        help="Target current closure: imposed I(t), Bohm-supply-limited min(I_input,I_supply), or predicted self-consistent I_Bohm",
    )
    parser.add_argument(
        "--metal-level-model",
        choices=["lumped", "resolved_cu"],
        default="lumped",
        help="Metal neutral level treatment: legacy lumped excitation or resolved Cu(2S,2D5,2D3,2P,Cu+)",
    )
    parser.add_argument(
        "--include-theoretical-metal-elastic",
        action="store_true",
        help="Include explicit theoretical screened-Coulomb Born metal elastic energy loss (Cu/Al; not evaluated data)",
    )
    parser.add_argument(
        "--low-te-collision-model",
        choices=["published_only", "cross_section_extension"],
        default="published_only",
        help="Low-temperature rate treatment: published Table 1 fits only, or explicit cross-section extension (resolved Cu; needs --low-te-metal-manifest)",
    )
    parser.add_argument(
        "--low-te-extension-floor-eV",
        type=float,
        default=0.01,
        help="Claimed lower validity floor for explicit low-temperature cross-section extension [eV]",
    )
    parser.add_argument(
        "--low-te-metal-manifest",
        default=None,
        help="Local ALADDIN Cu I cross-section manifest used for low-Te ionization extension",
    )
    parser.add_argument(
        "--control-mode",
        choices=["auto", "current", "voltage"],
        default="auto",
        help="Electrical control interpretation: waveform current, voltage-controlled predicted current, or auto",
    )
    parser.add_argument(
        "--circuit-model",
        choices=["ideal_waveform", "series_resistance"],
        default="ideal_waveform",
        help="External circuit model: ideal waveform or series resistance with predicted current",
    )
    parser.add_argument("--series-resistance-ohm", type=float, default=0.0, help="External series resistance [ohm]")
    parser.add_argument("--couple-neutral-gas-dynamic", action="store_true", help="Phase 15: couple dynamic neutral gas density/internal-energy extension states")
    parser.add_argument("--neutral-gas-refill-frequency-per-s", type=float, default=1000.0)
    parser.add_argument("--neutral-gas-exchange-flow-m3-s", type=float, default=1.0e-4)
    parser.add_argument("--neutral-gas-wall-loss-frequency-per-s", type=float, default=0.0)
    parser.add_argument("--couple-ar-star-penning", action="store_true", help="Phase 15: couple dynamic Ar* pool, stepwise ionization and Penning pathway")
    parser.add_argument("--ar-star-initial-density-m3", type=float, default=1.0e12)
    parser.add_argument("--ar-star-quenching-frequency-per-s", type=float, default=1.0e5)
    parser.add_argument("--ar-star-wall-loss-frequency-per-s", type=float, default=2.0e4)
    parser.add_argument("--ar-star-stepwise-rate-m3-s", type=float, default=0.0)
    parser.add_argument("--ar-star-penning-rate-m3-s", type=float, default=4.2e-15)
    parser.add_argument("--couple-two-group-electrons", action="store_true", help="Phase 15: optional two-group hot/cold electron partition")
    parser.add_argument("--two-group-hot-fraction", type=float, default=0.05)
    parser.add_argument("--two-group-input-hot-fraction", type=float, default=0.5)
    parser.add_argument("--two-group-intergroup-exchange-frequency-per-s", type=float, default=1.0e3)
    parser.add_argument("--two-group-cold-ionization-rate-m3-s", type=float, default=1.0e-16)
    parser.add_argument("--two-group-hot-ionization-rate-m3-s", type=float, default=1.0e-15)
    parser.add_argument("--continuation-start-scale", type=float, default=0.15, help="Phase 15: initial current/waveform scale for continuation")
    parser.add_argument("--continuation-target-scale", type=float, default=None, help="Phase 15: run current-scale continuation to this target (e.g. 1.0)")
    parser.add_argument("--continuation-initial-step", type=float, default=0.2)
    parser.add_argument("--continuation-max-step", type=float, default=0.2)
    parser.add_argument("--continuation-max-attempts", type=int, default=12)
    parser.add_argument("--checkpoint", default=None, help="Phase 15: continuation checkpoint JSON path")
    parser.add_argument("--resume-checkpoint", action="store_true", help="Phase 15: resume continuation from --checkpoint at target")
    parser.add_argument("--self-sputter-ratio", type=float, default=1.2)
    parser.add_argument("--plasma-potential-V", type=float, default=0.0)
    parser.add_argument("--edge-to-center", type=float, default=0.5)
    parser.add_argument("--target-edge-to-center", type=float, default=1.0, help="Diagnostic target edge-to-center ratio h_t for Bohm target-current comparison")
    parser.add_argument("--wall-kinetic-factor", type=float, default=2.0)
    parser.add_argument("--wall-sheath-eV", type=float, default=0.0)
    parser.add_argument("--periodic-tolerance", type=float, default=1.0e-4)
    parser.add_argument("--closure-tolerance", type=float, default=1.0e-5)
    parser.add_argument("--max-periods", type=int, default=40)
    parser.add_argument("--rtol", type=float, default=1.0e-6)
    parser.add_argument("--final-rtol", type=float, default=1.0e-7)
    parser.add_argument("--outputs-per-period", type=int, default=201)
    parser.add_argument("--method", default="BDF", choices=["BDF", "Radau", "LSODA"])
    parser.add_argument("--periods-csv-out", default=None)
    parser.add_argument("--state-id", default=None)
    parser.add_argument("--state-out", default=None)


def _add_berg_branch_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--case",
        choices=["al_n2_synthetic", "legacy_synthetic_o2", "legacy_literature_o2"],
        default="al_n2_synthetic",
    )
    parser.add_argument("--flow-sccm", type=float, default=None, help="Optional reactive-gas flow for steady roots")
    parser.add_argument("--csv-out", default=None)


def _add_berg_coupled_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--target", choices=["Al", "Cu"], default="Al")
    parser.add_argument("--target-manifest", default=None)
    parser.add_argument("--ar-manifest", default=None)
    parser.add_argument("--metal-manifest", default=None)
    parser.add_argument("--allow-restricted-local", action="store_true")
    parser.add_argument("--flow-sccm", type=float, default=0.80, help="N2 reactive-gas flow [sccm]")
    parser.add_argument("--branch", choices=["low_p", "high_p", "auto"], default="low_p")
    parser.add_argument("--compound-see-ratio", type=float, default=0.7)
    parser.add_argument("--reference-ion-energy-eV", type=float, default=300.0)
    parser.add_argument("--max-iterations", type=int, default=25)
    parser.add_argument("--tolerance", type=float, default=1.0e-5)
    parser.add_argument("--voltage-V", type=float, default=-350.0)
    parser.add_argument("--current-A", type=float, default=0.32)
    parser.add_argument("--efficiency", type=float, default=0.7)
    parser.add_argument("--pressure-Pa", type=float, default=0.5)
    parser.add_argument("--volume-L", type=float, default=10.0)
    parser.add_argument("--wall-loss-area-cm2", type=float, default=500.0)
    parser.add_argument("--target-area-cm2", type=float, default=80.0)
    parser.add_argument("--gas-temp-K", type=float, default=300.0)
    parser.add_argument("--gas-exchange-per-s", type=float, default=50.0)
    parser.add_argument("--metal-loss-per-s", type=float, default=200.0)
    parser.add_argument("--edge-to-center", type=float, default=0.5)
    parser.add_argument("--target-edge-to-center", type=float, default=0.5)
    parser.add_argument("--wall-kinetic-factor", type=float, default=2.0)
    parser.add_argument("--wall-sheath-eV", type=float, default=0.0)
    parser.add_argument("--state-id", default=None)
    parser.add_argument("--state-out", default=None)
    parser.add_argument("--iterations-csv-out", default=None)


def _add_spectral_selection_args(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--time-indices", nargs="+", type=int, default=None)
    parser.add_argument("--zone-ids", nargs="+", default=None)
    parser.add_argument("--zone-weights-json", default=None)
    parser.add_argument("--no-transitions", action="store_true")
    parser.add_argument("--no-csv", action="store_true")
    parser.add_argument("--rel-tol", type=float, default=1.0e-6)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="pvdplasmatwin", description="PVDPlasmaTwin CLI")
    sub = parser.add_subparsers(dest="command", required=True)

    p_info = sub.add_parser("info", help="Print package, schema and Phase 1 scope information")
    p_info.set_defaults(func=cmd_info)

    p_demo = sub.add_parser("demo-state", help="Write a synthetic PlasmaState v0.1 demo manifest + NPZ")
    p_demo.add_argument("--output", required=True, help="Manifest path, e.g. out/plasma_state.json")
    p_demo.set_defaults(func=cmd_demo_state)

    p_validate = sub.add_parser("validate-state", help="Load, validate and summarize a PlasmaState manifest")
    p_validate.add_argument("path", help="Path to plasma_state.json")
    p_validate.set_defaults(func=cmd_validate_state)

    p_rates = sub.add_parser("rates", help="Inspect a rate dataset and compute Maxwellian rate coefficients")
    _add_rates_source_args(p_rates)
    p_rates.add_argument("--te", nargs="+", type=float, default=[2.0, 3.0, 4.0], help="Electron temperatures in eV")
    p_rates.add_argument("--n-points", type=int, default=600, help="Number of EEDF grid points")
    p_rates.set_defaults(func=cmd_rates)

    p_ingest = sub.add_parser("ingest-rates", help="Build a local rate dataset manifest from an ingest spec + CSVs")
    p_ingest.add_argument("--spec", required=True, help="Path to local ingest spec JSON")
    p_ingest.add_argument("--output-dir", required=True, help="Output directory (use data_local/ for restricted data)")
    p_ingest.add_argument(
        "--allow-restricted-elsewhere",
        action="store_true",
        help="Explicitly allow non-redistributable output outside a data_local/ directory",
    )
    p_ingest.set_defaults(func=cmd_ingest_rates)

    p_steady = sub.add_parser("global-steady", help="Solve steady pure-Ar 0D global model and optionally export PlasmaState")
    _add_global_model_args(p_steady)
    p_steady.set_defaults(func=cmd_global_steady)

    p_trans = sub.add_parser("global-transient", help="Run pure-Ar global model transient (hold or power step)")
    _add_global_model_args(p_trans)
    p_trans.add_argument("--duration-s", type=float, default=0.5)
    p_trans.add_argument("--n-times", type=int, default=21)
    p_trans.add_argument("--step-to-power-W", type=float, default=None, help="Mode A only: optional new absorbed power after t=0")
    p_trans.add_argument("--method", default="Radau", choices=["Radau", "BDF", "LSODA"])
    p_trans.add_argument("--rtol", type=float, default=1.0e-7)
    p_trans.add_argument("--no-conservation", action="store_true", help="Disable cumulative closure diagnostic states")
    p_trans.set_defaults(func=cmd_global_transient)

    p_scan = sub.add_parser("global-scan", help="Run a steady parameter scan for the pure-Ar global model")
    _add_global_model_args(p_scan)
    p_scan.add_argument("--parameter", default="absorbed_power_W", help="ArGlobalParameters numeric field to scan")
    p_scan.add_argument("--values", nargs="+", type=float, required=True, help="Parameter values")
    p_scan.add_argument("--csv-out", default=None)
    p_scan.set_defaults(func=cmd_global_scan)

    p_metal_steady = sub.add_parser("metal-steady", help="Solve steady Ar-metal 0D DCMS model (Mode B V/I or Mode A) and export")
    _add_metal_model_args(p_metal_steady)
    p_metal_steady.set_defaults(func=cmd_metal_steady)

    p_metal_trans = sub.add_parser("metal-transient", help="Run Ar-metal transient around its steady state with closure diagnostics")
    _add_metal_model_args(p_metal_trans)
    p_metal_trans.add_argument("--duration-s", type=float, default=5.0e-3)
    p_metal_trans.add_argument("--n-times", type=int, default=11)
    p_metal_trans.add_argument("--method", default="BDF", choices=["Radau", "BDF", "LSODA"])
    p_metal_trans.add_argument("--rtol", type=float, default=1.0e-7)
    p_metal_trans.add_argument("--no-conservation", action="store_true", help="Disable cumulative closure diagnostic states")
    p_metal_trans.set_defaults(func=cmd_metal_transient)

    p_metal_scan = sub.add_parser("metal-scan", help="Mode B DC voltage scan at fixed current for the Ar-metal model")
    _add_metal_model_args(p_metal_scan)
    p_metal_scan.add_argument("--voltages", nargs="+", type=float, required=True, help="DC target voltages [V]")
    p_metal_scan.add_argument("--csv-out", default=None)
    p_metal_scan.set_defaults(func=cmd_metal_scan)

    p_hipims = sub.add_parser("hipims-periodic", help="Solve periodic two-zone HiPIMS IRM with pulse waveform and export time-resolved state")
    _add_hipims_model_args(p_hipims)
    p_hipims.set_defaults(func=cmd_hipims_periodic)

    p_berg_branch = sub.add_parser("berg-branch", help="Compute Berg steady branch, hysteresis folds and optional roots")
    _add_berg_branch_args(p_berg_branch)
    p_berg_branch.set_defaults(func=cmd_berg_branch)

    p_berg_coupled = sub.add_parser("berg-coupled", help="Solve two-way PlasmaState <-> Berg reactive-sputtering coupling (Ar-N2-Al synthetic)")
    _add_berg_coupled_args(p_berg_coupled)
    p_berg_coupled.set_defaults(func=cmd_berg_coupled)

    p_run_case = sub.add_parser("run-case", help="Run a standardized device/condition config case with reproducible run record")
    p_run_case.add_argument("--config", required=True, help="Condition config JSON")
    p_run_case.add_argument("--output-dir", default=None)
    p_run_case.add_argument("--state-out", default=None)
    p_run_case.add_argument("--record-out", default=None)
    p_run_case.add_argument("--extra-csv-out", default=None)
    p_run_case.set_defaults(func=cmd_run_case)

    p_validate_cfg = sub.add_parser("validate-config", help="Validate device/condition configuration JSON files")
    p_validate_cfg.add_argument("--device-config", required=True)
    p_validate_cfg.add_argument("--condition-config", default=None)
    p_validate_cfg.set_defaults(func=cmd_validate_config)

    p_req = sub.add_parser("data-requirements", help="Print the machine-readable data/closure requirement registry")
    p_req.set_defaults(func=cmd_data_requirements)

    p_caps = sub.add_parser("model-capabilities", help="Print model capability/applicability declarations")
    p_caps.add_argument("--model", default=None)
    p_caps.set_defaults(func=cmd_model_capabilities)

    p_lit = sub.add_parser("literature-benchmarks", help="Print literature/physical benchmark status and blockers")
    p_lit.add_argument("--benchmark-id", default="ar_al_dcms_literature_v0.1")
    p_lit.set_defaults(func=cmd_literature_benchmarks)

    p_arspec = sub.add_parser("arspec-request", help="Export a versioned PlasmaState->ArSpecTwin CR request JSON (file adapter only)")
    p_arspec.add_argument("--input", default="demo", help="PlasmaState manifest path or 'demo'")
    p_arspec.add_argument("--output", default=None)
    p_arspec.add_argument("--request-id", default=None)
    p_arspec.set_defaults(func=cmd_arspec_request)

    p_arspec_val = sub.add_parser("validate-arspec-request", help="Validate a versioned ArSpecTwin CR request JSON")
    p_arspec_val.add_argument("path")
    p_arspec_val.set_defaults(func=cmd_validate_arspec_request)

    p_spectral = sub.add_parser(
        "spectral-run",
        help="Run multi-timepoint dual-zone spectral pipeline for a PlasmaState",
    )
    p_spectral.add_argument("--state", required=True, help="PlasmaState manifest JSON path")
    p_spectral.add_argument("--output-dir", default=None)
    p_spectral.add_argument("--backend", choices=["contract_test", "precomputed", "external_consumer"], default="contract_test")
    p_spectral.add_argument("--model-id", default=None)
    p_spectral.add_argument("--python-executable", default=None)
    p_spectral.add_argument("--asset-root", default=None)
    p_spectral.add_argument("--arspectwin-src", default=None)
    p_spectral.add_argument("--consumer-script", default=None)
    p_spectral.add_argument("--cache-dir", default=None)
    p_spectral.add_argument("--response-dir", default=None)
    p_spectral.add_argument("--response-paths", nargs="+", default=None)
    p_spectral.add_argument("--request-id", default=None)
    p_spectral.add_argument("--created-utc", default=None)
    p_spectral.add_argument("--request-path", default=None)
    p_spectral.add_argument("--eedf-policy", default=None, choices=["auto_strict", "acknowledged_mean_temperature_approximation", "require_tabulated_eedf", "require_two_group_effective"])
    p_spectral.add_argument("--temperature-policy", default=None)
    p_spectral.add_argument("--min-nm", type=float, default=None)
    p_spectral.add_argument("--max-nm", type=float, default=None)
    p_spectral.add_argument("--los-m", type=float, default=None)
    p_spectral.add_argument("--target-tolerance", type=float, default=None)
    _add_spectral_selection_args(p_spectral)
    p_spectral.set_defaults(func=cmd_spectral_run)

    p_std = sub.add_parser(
        "standard-cases",
        help="Run the four Phase 16C standard cases through the spectral pipeline",
    )
    p_std.add_argument("--output-dir", required=True)
    p_std.add_argument("--case-id", dest="case_ids", nargs="+", choices=[item["case_id"] for item in STANDARD_CASES], default=None)
    p_std.add_argument("--backend", choices=["contract_test", "precomputed", "external_consumer"], default="contract_test")
    p_std.add_argument("--model-id", default=None)
    p_std.add_argument("--python-executable", default=None)
    p_std.add_argument("--asset-root", default=None)
    p_std.add_argument("--arspectwin-src", default=None)
    p_std.add_argument("--consumer-script", default=None)
    p_std.add_argument("--cache-dir", default=None)
    p_std.add_argument("--response-dir", default=None)
    p_std.add_argument("--response-paths", nargs="+", default=None)
    p_std.add_argument("--eedf-policy", default=None, choices=["auto_strict", "acknowledged_mean_temperature_approximation", "require_tabulated_eedf", "require_two_group_effective"])
    p_std.add_argument("--temperature-policy", default=None)
    p_std.add_argument("--min-nm", type=float, default=None)
    p_std.add_argument("--max-nm", type=float, default=None)
    p_std.add_argument("--los-m", type=float, default=None)
    p_std.add_argument("--target-tolerance", type=float, default=None)
    p_std.add_argument("--summary-out", default=None)
    _add_spectral_selection_args(p_std)
    p_std.set_defaults(func=cmd_spectral_standard_cases)

    p_aline = sub.add_parser(
        "spectral-aline-handoff",
        help="Run the spectral pipeline on an existing Phase 16A handoff JSON via the unified v0.2 adapter",
    )
    p_aline.add_argument("--handoff", required=True, help="Phase 16A periodic state handoff JSON")
    p_aline.add_argument("--output-dir", required=True)
    p_aline.add_argument("--backend", choices=["contract_test", "precomputed", "external_consumer"], default="external_consumer")
    p_aline.add_argument("--model-id", default=None)
    p_aline.add_argument("--python-executable", default=None)
    p_aline.add_argument("--asset-root", default=None)
    p_aline.add_argument("--arspectwin-src", default=None)
    p_aline.add_argument("--consumer-script", default=None)
    p_aline.add_argument("--cache-dir", default=None)
    p_aline.add_argument("--response-dir", default=None)
    p_aline.add_argument("--response-paths", nargs="+", default=None)
    p_aline.add_argument("--eedf-policy", default=None, choices=["auto_strict", "acknowledged_mean_temperature_approximation", "require_tabulated_eedf", "require_two_group_effective"])
    p_aline.add_argument("--temperature-policy", default=None)
    p_aline.add_argument("--min-nm", type=float, default=None)
    p_aline.add_argument("--max-nm", type=float, default=None)
    p_aline.add_argument("--los-m", type=float, default=None)
    p_aline.add_argument("--target-tolerance", type=float, default=None)
    p_aline.add_argument("--request-id", default=None)
    p_aline.add_argument("--created-utc", default=None)
    p_aline.add_argument("--save-state", action="store_true")
    p_aline.add_argument("--summary-out", default=None)
    _add_spectral_selection_args(p_aline)
    p_aline.set_defaults(func=cmd_spectral_aline_handoff)

    p_batch_val = sub.add_parser("batch-validate", help="Validate a batch spec and check model/state/backend compatibility")
    p_batch_val.add_argument("--spec", required=True)
    p_batch_val.set_defaults(func=cmd_batch_validate)

    p_batch_run = sub.add_parser("batch-run", help="Run a batch spec with caching, status tracking and failure recovery")
    p_batch_run.add_argument("--spec", required=True)
    p_batch_run.add_argument("--output-dir", default=None)
    p_batch_run.add_argument("--no-resume", action="store_true")
    p_batch_run.add_argument("--only-tasks", nargs="+", default=None)
    p_batch_run.add_argument("--max-retries", type=int, default=None)
    p_batch_run.set_defaults(func=cmd_batch_run)

    p_batch_status = sub.add_parser("batch-status", help="Print persisted batch status for an output directory")
    p_batch_status.add_argument("--output-dir", required=True)
    p_batch_status.set_defaults(func=cmd_batch_status)

    p_app = sub.add_parser("app", help="Launch the Streamlit research workbench")
    p_app.set_defaults(func=cmd_app)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except (
        ValueError,
        FileNotFoundError,
        SteadySolveError,
        TransientSolveError,
        MetalSteadySolveError,
        MetalTransientSolveError,
        HipimsPeriodicSolveError,
        CoupledSolveError,
        BatchError,
        SpectralPipelineError,
    ) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
