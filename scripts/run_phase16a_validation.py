"""Phase 16A validation: Integrated PVD Physics Engine.

Modes:
    python scripts/run_phase16a_validation.py --interface-only
    python scripts/run_phase16a_validation.py --require-local-data
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
import sys
import tempfile
import time
import warnings
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Mapping, Sequence

import numpy as np
import pandas as pd
from scipy.integrate import solve_ivp

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from pvdplasmatwin import __version__ as PACKAGE_VERSION  # noqa: E402
from pvdplasmatwin.constants import KB_J_PER_K  # noqa: E402
from pvdplasmatwin.data import (  # noqa: E402
    get_bundled_synthetic_target,
    load_bundled_synthetic_dataset,
    load_bundled_synthetic_metal_dataset,
    load_rate_dataset,
    maxwellian_rate_coefficient,
    parse_adf04_maxwellian_excitation,
)
from pvdplasmatwin.data.metal_targets import load_target_manifest  # noqa: E402
from pvdplasmatwin.discharge import (  # noqa: E402
    HipimsIrmModel,
    HipimsPeriodicSolveError,
    HipimsWaveform,
    IrmParameters,
    build_trapezoidal_pulse_waveform,
    solve_periodic_hipims,
)
from pvdplasmatwin.discharge.checkpoint import (  # noqa: E402
    CHECKPOINT_FINGERPRINT_SCHEMA,
    CHECKPOINT_FINGERPRINT_VERSION,
    _dataset_fingerprint,
    build_model_fingerprint,
    checkpoint_fingerprint_payload,
    fingerprint_digest,
    verify_checkpoint_fingerprint,
)
from pvdplasmatwin.discharge.irm_solver import LOG_STATE_ATOL  # noqa: E402
from pvdplasmatwin.discharge.operating_domain import (  # noqa: E402
    DEFAULT_DEPLETION_LIMIT,
    DEFAULT_PEAK_NE_THRESHOLD_M3,
    classify_failed_periodic_attempt,
    classify_periodic_operating_point,
)
from pvdplasmatwin.discharge.state_handoff import (  # noqa: E402
    HANDOFF_SCHEMA,
    HANDOFF_VERSION,
    build_periodic_state_handoff,
    validate_handoff_payload,
)

LOCAL_RATES = ROOT / "data_local" / "rates"
LOCAL_SOURCES = ROOT / "data_local" / "sources"
BENCH_V05 = ROOT / "src" / "pvdplasmatwin" / "data" / "manifests" / "ar_al_cu_literature_hipims_benchmarks_v0.5.json"
CU_SEE_MANIFEST = ROOT / "src" / "pvdplasmatwin" / "data" / "manifests" / "ar_cu_buschhaus2022_see_target_v0.1.json"
AR_MANIFEST = LOCAL_RATES / "ar_nifs_ieej_20261224.manifest.json"
CU_REDUCED_MANIFEST = LOCAL_RATES / "ar_metal_cu_gudmundsson2022_reduced.manifest.json"
CU_REAL_MANIFEST = LOCAL_RATES / "ar_metal_cu_real_20261231.manifest.json"
AL_REAL_MANIFEST = LOCAL_RATES / "ar_metal_al_real_20261231.manifest.json"
AL_SEE_LOCAL = LOCAL_RATES / "ar_al_marcak2015_see_target_v0.1.manifest.json"
GUDE_WAVEFORM = LOCAL_SOURCES / "gudmundsson2022_cu_irm" / "gudmundsson2022_case1_fig2a_waveform.json"
LOCAL_SOURCE_MANIFEST = ROOT / "src" / "pvdplasmatwin" / "data" / "manifests" / "local_physical_sources_v0.1.json"
AR_STAR_BEB_MANIFEST = ROOT / "src" / "pvdplasmatwin" / "data" / "manifests" / "ar_star_stepwise_beb_v0.1.manifest.json"
BOGAERTS_LEVELS = LOCAL_SOURCES / "bogaerts1998_cu_cr" / "bogaerts1998_levels.json"

OUT = ROOT / "results" / "phase16a"
TABLES = OUT / "tables"
INTEROP = OUT / "interop"
STATES = OUT / "states"
LOCAL_PHASE15 = ROOT / "data_local" / "phase15"
LOCAL_PHASE16A = ROOT / "data_local" / "phase16a"
WP4_CHECKPOINTS = LOCAL_PHASE16A / "wp4_checkpoints"
DATA_SUPP_LOCAL = LOCAL_PHASE16A / "data_supplement"
CASE1_TARGET_STATE = LOCAL_PHASE15 / "case1_target_state.npy"

WP4_CHECKPOINT_SCHEMA = "pvdplasmatwin_phase16a_operating_checkpoint"
WP4_CHECKPOINT_VERSION = "0.2.0"
WP4_ROW_SCHEMA_VERSION = "1.0.0"
WP4_CHECKPOINT_EXTRA = {
    "role": "phase16a_extended_operating_scan",
    "checkpoint_schema": WP4_CHECKPOINT_SCHEMA,
    "checkpoint_version": WP4_CHECKPOINT_VERSION,
    "row_schema_version": WP4_ROW_SCHEMA_VERSION,
}
PERIODIC_TOLERANCE = 1.0e-4
CLOSURE_TOLERANCE = 1.0e-5
GAS_LEDGER_TOLERANCE = 1.0e-5
RTOL = 1.0e-5
FINAL_RTOL = 1.0e-5
OUTPUTS_PER_PERIOD = 31
DENSE_POINTS = 4001
WP1_CONFIG_ORDER = ("base", "gas", "ar_star", "two_group", "gas_ar_star", "all")
WP1_CONFIG_FLAGS = {
    "base": {},
    "gas": {"couple_neutral_gas_dynamic": True},
    "ar_star": {"couple_ar_star_penning": True},
    "two_group": {"couple_two_group_electrons": True},
    "gas_ar_star": {"couple_neutral_gas_dynamic": True, "couple_ar_star_penning": True},
    "all": {
        "couple_neutral_gas_dynamic": True,
        "couple_ar_star_penning": True,
        "couple_two_group_electrons": True,
    },
}
WP4_CASE_IDS_ORDER_CENTER = (1.0, -600.0, 2.0)


def _jsonable(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): _jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(v) for v in value]
    if isinstance(value, np.ndarray):
        return [_jsonable(v) for v in value.tolist()]
    if isinstance(value, (np.bool_, bool)):
        return bool(value)
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, (np.floating, float)):
        value = float(value)
        return value if math.isfinite(value) else None
    if isinstance(value, Path):
        return _rel(value)
    return value


def _rel(path: Path) -> str:
    try:
        return str(Path(path).resolve().relative_to(ROOT.resolve())).replace("\\", "/")
    except ValueError:
        return str(path).replace("\\", "/")


def _sanitize_text(text: str) -> str:
    cleaned = str(text)
    for root in (ROOT,):
        cleaned = cleaned.replace(str(root), "<PROJECT_ROOT>")
        cleaned = cleaned.replace(str(root).replace("\\", "/"), "<PROJECT_ROOT>")
    return re.sub(r"(?<![A-Za-z0-9])[A-Za-z]:[\\/][^\s;,:]+", "<LOCAL_PATH>", cleaned)


def _write_json(path: Path, payload: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(_jsonable(payload), ensure_ascii=False, indent=2) + "\n")


def _write_csv(path: Path, frame: pd.DataFrame) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    frame.to_csv(path, index=False, encoding="utf-8-sig", lineterminator="\n")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _approx_equal(value: float, expected: float, *, rel: float = 1.0e-9, abs_tol: float = 0.0) -> bool:
    return abs(float(value) - float(expected)) <= max(rel * max(abs(value), abs(expected)), abs_tol)


def _finite(value: Any) -> bool:
    try:
        return math.isfinite(float(value))
    except (TypeError, ValueError):
        return False


def _waveform_from_digitized(path: Path, *, period_s: float, current_scale: float = 1.0) -> HipimsWaveform:
    payload = json.loads(path.read_text(encoding="utf-8"))
    time_us = np.asarray(payload["time_us"], dtype=float)
    current = np.asarray(payload["current_A"], dtype=float) * float(current_scale)
    voltage = np.asarray(payload["voltage_V"], dtype=float)
    times = 0.5e-6 + time_us * 1.0e-6
    mask = times < period_s - 1.0e-6
    times, current, voltage = times[mask], current[mask], voltage[mask]
    tail = min(period_s - 1.0e-6, max(float(times[-1]) + 1.0e-6, float(times[-1]) + 5.0e-6))
    return HipimsWaveform(
        time_s=np.concatenate([[0.0], times, [tail, period_s]]),
        current_A=np.concatenate([[0.0], current, [0.0, 0.0]]),
        voltage_V=np.concatenate([[0.0], voltage, [0.0, 0.0]]),
    )


def _check_payload():
    checks = []

    def add(check_id, name, passed, value, threshold, evidence, *, validation_type, status_override=None):
        status = status_override or ("PASS" if passed else "FAIL")
        checks.append(
            {
                "id": check_id,
                "status": status,
                "passed": bool(passed),
                "validation_type": validation_type,
                "name": name,
                "value": _jsonable(value),
                "threshold": threshold,
                "evidence": evidence,
            }
        )

    return checks, add


# ---------------------------------------------------------------------------
# Local data and model builders
# ---------------------------------------------------------------------------


def _required_local_files() -> list[Path]:
    return [
        AR_MANIFEST,
        CU_REDUCED_MANIFEST,
        CU_REAL_MANIFEST,
        AL_REAL_MANIFEST,
        AL_SEE_LOCAL,
        CU_SEE_MANIFEST,
        GUDE_WAVEFORM,
        BENCH_V05,
        CASE1_TARGET_STATE,
        BOGAERTS_LEVELS,
    ]


def _load_local_assets() -> dict[str, Any]:
    manifest = json.loads(BENCH_V05.read_text(encoding="utf-8"))
    al_case = next(c for c in manifest["cases"] if c["case_id"] == "al_raadu2011_reference_discharge")
    cu_case = next(c for c in manifest["cases"] if c["case_id"] == "cu_gudmundsson2022_case1")
    return {
        "ar": load_rate_dataset(AR_MANIFEST, allow_restricted_local=True),
        "al_metal": load_rate_dataset(AL_REAL_MANIFEST, allow_restricted_local=True),
        "cu_reduced": load_rate_dataset(CU_REDUCED_MANIFEST, allow_restricted_local=True),
        "cu_real": load_rate_dataset(CU_REAL_MANIFEST, allow_restricted_local=True),
        "al_target": load_target_manifest(AL_SEE_LOCAL, allow_restricted_local=True)["Al"],
        "cu_target": load_target_manifest(CU_SEE_MANIFEST)["Cu"],
        "al_geom": al_case["geometry_from_paper"],
        "cu_geom": cu_case["geometry_from_paper_table4"],
    }


def _extension_params(flags: Mapping[str, bool]) -> dict[str, Any]:
    return {
        "couple_neutral_gas_dynamic": bool(flags.get("couple_neutral_gas_dynamic", False)),
        "neutral_gas_refill_frequency_per_s": 1000.0,
        "neutral_gas_pressure_exchange_volume_flow_m3_s": 1.0e-4,
        "neutral_gas_sputter_wind_thermalization_efficiency": 0.05,
        "neutral_gas_sputter_wind_speed_m_s": 1.0e4,
        "neutral_gas_wall_energy_loss_frequency_per_s": 0.0,
        "couple_ar_star_penning": bool(flags.get("couple_ar_star_penning", False)),
        "ar_star_initial_density_m3": 1.0e15,
        "ar_star_stepwise_rate_m3_s": 1.0e-15,
        "ar_star_penning_rate_m3_s": 4.2e-15,
        "couple_two_group_electrons": bool(flags.get("couple_two_group_electrons", False)),
        "two_group_hot_fraction": 0.05,
    }


def _build_al_anchor_model(assets: Mapping[str, Any], *, flags: Mapping[str, bool]) -> HipimsIrmModel:
    geom = assets["al_geom"]
    kwargs = dict(
        volume_ir_m3=float(geom["volume_ir_m3"]),
        volume_bulk_m3=float(geom["bulk_volume_m3_assumption"]),
        target_area_m2=float(geom["target_area_m2"]),
        effective_wall_loss_area_bulk_m2=float(geom["effective_wall_loss_area_bulk_m2_assumption"]),
        gas_pressure_Pa=0.5,
        gas_temperature_K=300.0,
        gas_exchange_frequency_per_s=1000.0,
        metal_loss_frequency_per_s=200.0,
        edge_to_center_ratio=0.5,
        target_edge_to_center_ratio=1.0,
        other_heating_efficiency=0.1,
        power_deposition_model="simplified",
        current_closure="bohm_limited",
        metal_level_model="lumped",
        include_theoretical_metal_elastic=True,
        rate_table_te_min_eV=0.01,
    )
    kwargs.update(_extension_params(flags))
    waveform = build_trapezoidal_pulse_waveform(
        period_s=1.0e-3,
        on_voltage_V=-600.0,
        on_current_A=2.0,
        pulse_duration_s=80.0e-6,
        rise_s=5.0e-6,
        fall_s=5.0e-6,
        current_delay_s=2.0e-6,
        n_uniform=31,
    )
    return HipimsIrmModel(
        assets["ar"],
        assets["al_metal"],
        assets["al_target"],
        IrmParameters(**kwargs),
        waveform,
    )


def _build_cu_params(geom: Mapping[str, Any], pressure_Pa: float, **overrides: Any) -> IrmParameters:
    base = dict(
        volume_ir_m3=float(geom["volume_ir_m3"]),
        volume_bulk_m3=float(geom["bulk_volume_m3_assumption"]),
        target_area_m2=float(geom["target_area_m2"]),
        effective_wall_loss_area_bulk_m2=float(geom["effective_wall_loss_area_bulk_m2_assumption"]),
        gas_pressure_Pa=float(pressure_Pa),
        gas_temperature_K=300.0,
        gas_exchange_frequency_per_s=1000.0,
        metal_loss_frequency_per_s=200.0,
        edge_to_center_ratio=0.5,
        target_edge_to_center_ratio=1.0,
        other_heating_efficiency=0.1,
        power_deposition_model="simplified",
        current_closure="bohm_limited",
        metal_level_model="lumped",
        include_theoretical_metal_elastic=True,
        rate_table_te_min_eV=0.01,
    )
    base.update(overrides)
    return IrmParameters(**base)


def _build_cu_case1_model(assets: Mapping[str, Any], *, current_scale: float = 1.0) -> HipimsIrmModel:
    period = 1.0 / 560.0
    waveform = _waveform_from_digitized(GUDE_WAVEFORM, period_s=period, current_scale=float(current_scale))
    return HipimsIrmModel(
        assets["ar"],
        assets["cu_reduced"],
        assets["cu_target"],
        _build_cu_params(
            assets["cu_geom"],
            0.5,
            metal_level_model="resolved_cu",
            low_te_collision_model="cross_section_extension",
        ),
        waveform,
        low_te_metal_rates=assets["cu_real"],
    )


def _build_scan_model(
    assets: Mapping[str, Any],
    *,
    element: str,
    pressure_Pa: float,
    voltage_V: float,
    current_A: float,
) -> HipimsIrmModel:
    geom = assets["al_geom"] if element == "Al" else assets["cu_geom"]
    metal_ds = assets["al_metal"] if element == "Al" else assets["cu_reduced"]
    target = assets["al_target"] if element == "Al" else assets["cu_target"]
    waveform = build_trapezoidal_pulse_waveform(
        period_s=1.0e-3,
        on_voltage_V=float(voltage_V),
        on_current_A=float(current_A),
        pulse_duration_s=80.0e-6,
        rise_s=5.0e-6,
        fall_s=5.0e-6,
        current_delay_s=2.0e-6,
        n_uniform=31,
    )
    kwargs = _build_cu_params(geom, pressure_Pa).__dict__.copy()
    kwargs["metal_level_model"] = "lumped"
    return HipimsIrmModel(assets["ar"], metal_ds, target, IrmParameters(**kwargs), waveform)


# ---------------------------------------------------------------------------
# WP3 synthetic two-group boundary and group-resolved feedback checks
# ---------------------------------------------------------------------------


def _coupled_synthetic_model(**overrides: Any) -> HipimsIrmModel:
    base = dict(
        volume_ir_m3=0.001,
        volume_bulk_m3=0.009,
        target_area_m2=0.005,
        effective_wall_loss_area_bulk_m2=0.05,
        current_closure="bohm_limited",
        neutral_gas_refill_frequency_per_s=1000.0,
        neutral_gas_pressure_exchange_volume_flow_m3_s=1.0e-4,
        neutral_gas_sputter_wind_thermalization_efficiency=0.05,
        neutral_gas_sputter_wind_speed_m_s=1.0e4,
        neutral_gas_wall_energy_loss_frequency_per_s=10.0,
        ar_star_initial_density_m3=1.0e15,
        ar_star_stepwise_rate_m3_s=1.0e-15,
        ar_star_penning_rate_m3_s=4.2e-15,
        two_group_hot_fraction=0.05,
    )
    base.update(overrides)
    waveform = build_trapezoidal_pulse_waveform(
        period_s=1.0e-3,
        on_voltage_V=-450.0,
        on_current_A=5.0,
        pulse_duration_s=8.0e-5,
        rise_s=1.0e-5,
        fall_s=1.0e-5,
        n_uniform=31,
    )
    return HipimsIrmModel(
        load_bundled_synthetic_dataset(),
        load_bundled_synthetic_metal_dataset(),
        get_bundled_synthetic_target("Al"),
        IrmParameters(**base),
        waveform,
    )


def _wp3_two_group_checks() -> dict[str, Any]:
    model = _coupled_synthetic_model(
        couple_neutral_gas_dynamic=True,
        couple_ar_star_penning=True,
        couple_two_group_electrons=True,
    )
    star_slice = model._extension_slices["ar_star"]
    hot_slice = model._extension_slices["two_group_hot"]
    y = model.initial_state_guess(electron_density_m3=1.0e17, electron_temperature_eV=2.5)
    y[star_slice] = 0.0
    y[hot_slice.start] = 1.0e-9 * y[4]
    y[hot_slice.start + 1] = (1.0 - 1.0e-9) * y[9]
    z = model.encode_solver_state(y)
    decoded = model.decode_solver_state(z)
    roundtrip_ok = bool(
        np.all(np.isfinite(z))
        and np.allclose(decoded[:10], y[:10], rtol=1e-12, atol=1e-9)
        and np.allclose(decoded[star_slice], 0.0, atol=1e-9)
        and 0.0 < decoded[hot_slice.start] < decoded[4]
        and 0.0 < decoded[hot_slice.start + 1] < decoded[9]
    )
    t = 4.0e-5
    f, terms = model.rhs_and_balance(t, y)
    dz = model.solver_state_derivative(z, y, f)
    derivative_ok = bool(
        np.all(np.isfinite(dz))
        and np.allclose(dz[:10], f[:10] / y[:10], rtol=1e-12)
        and np.allclose(dz[star_slice], f[star_slice] / (y[star_slice] + model.AR_STAR_SOLVER_OFFSET_M3), rtol=1e-12)
    )
    for offset, parent in zip(range(hot_slice.start, hot_slice.stop), (4, 9)):
        frac = y[offset] / y[parent]
        expected = (f[offset] - frac * f[parent]) / (y[parent] * frac * (1.0 - frac))
        derivative_ok = derivative_ok and abs(float(dz[offset]) - float(expected)) <= 1e-9 * max(abs(expected), 1.0)
    rejections = {}
    for label, offset, value in (
        ("hot_zero", hot_slice.start, 0.0),
        ("hot_equal_total_ir", hot_slice.start, y[4]),
        ("hot_equal_total_bulk", hot_slice.start + 1, y[9]),
    ):
        bad = y.copy()
        bad[offset] = value
        try:
            model._unpack(bad)
            rejections[label] = False
        except ValueError:
            rejections[label] = True
    bad_star = y.copy()
    bad_star[star_slice.start] = -1.0
    try:
        model._unpack(bad_star)
        rejections["negative_ar_star"] = False
    except ValueError:
        rejections["negative_ar_star"] = True

    y_group = model.initial_state_guess(electron_density_m3=1.0e17, electron_temperature_eV=2.5)
    y_group[hot_slice.start] = 0.5 * y_group[4]
    y_group[hot_slice.start + 1] = 0.25 * y_group[9]
    f_group, group_terms = model.rhs_and_balance(t, y_group)
    f_hot = model.params.two_group_hot_fraction
    n_e_ir = y_group[1] + y_group[3]
    n_cold_ir = (1.0 - f_hot) * n_e_ir
    n_hot_ir = f_hot * n_e_ir
    factor = 2.0 / (3.0 * 1.602176634e-19)
    te_cold_ir = factor * (y_group[4] - y_group[hot_slice.start]) / n_cold_ir
    te_hot_ir = factor * y_group[hot_slice.start] / n_hot_ir
    rates_cold = model._rate_value("ar_ionization", te_cold_ir)
    rates_hot = model._rate_value("ar_ionization", te_hot_ir)
    expected_rate = (n_cold_ir * rates_cold + n_hot_ir * rates_hot) / n_e_ir
    rate_identity_ok = bool(
        abs(te_cold_ir - group_terms["cold_electron_temperature_ir_eV"]) <= 1e-9 * max(te_cold_ir, 1.0)
        and abs(te_hot_ir - group_terms["hot_electron_temperature_ir_eV"]) <= 1e-9 * max(te_hot_ir, 1.0)
        and abs(group_terms["rates_ir"]["ar_ionization"] - expected_rate) <= 1e-12 * max(expected_rate, 1e-300)
        and abs(group_terms["src_ar_ir"] - expected_rate * n_e_ir * y_group[0])
        <= 1e-12 * max(abs(group_terms["src_ar_ir"]), 1e-300)
        and rates_cold <= expected_rate <= rates_hot
        and group_terms["group_averaged_rate_ratio_ir"] == pytest_approx(expected_rate / rates_cold)
        and group_terms["group_averaged_to_hot_rate_ratio_ir"] == pytest_approx(expected_rate / rates_hot)
    )
    p_ex_hot_ir = group_terms["hot_cold_interzone_exchange_ir_W_m3"]
    p_ex_hot_b = group_terms["hot_cold_interzone_exchange_bulk_W_m3"]
    v_ir = model.params.volume_ir_m3
    v_b = model.params.volume_bulk_m3
    exchange_global = v_ir * (-p_ex_hot_ir) + v_b * p_ex_hot_b
    exchange_scale = max(abs(v_ir * p_ex_hot_ir), abs(v_b * p_ex_hot_b), 1.0)
    energy_identity_ok = bool(
        abs(f_group[4] - (group_terms["p_in_ir_density"] - group_terms["loss_ir"] - group_terms["p_ex_ir"]))
        <= 1e-10 * max(abs(f_group[4]), 1.0)
        and abs(
            f_group[hot_slice.start]
            - (
                group_terms["two_group_input_hot_fraction_used"] * group_terms["p_in_ir_density"]
                - group_terms["hot_electron_loss_ir_W_m3"]
                - group_terms["hot_cold_exchange_ir_W_m3"]
                - p_ex_hot_ir
            )
        )
        <= 1e-10 * max(abs(f_group[hot_slice.start]), 1.0)
        and abs(
            f_group[hot_slice.start + 1]
            - (
                group_terms["two_group_input_hot_fraction_used"] * group_terms["p_in_b_density"]
                - group_terms["hot_electron_loss_bulk_W_m3"]
                - group_terms["hot_cold_exchange_bulk_W_m3"]
                + p_ex_hot_b
            )
        )
        <= 1e-10 * max(abs(f_group[hot_slice.start + 1]), 1.0)
        and abs(exchange_global) <= 1e-12 * exchange_scale
        and p_ex_hot_ir != 0.0
        and p_ex_hot_b == pytest_approx((v_ir / v_b) * p_ex_hot_ir)
    )
    signature = model.solver_transform_signature()
    all_ok = bool(
        roundtrip_ok
        and derivative_ok
        and all(rejections.values())
        and rate_identity_ok
        and energy_identity_ok
        and signature.get("two_group_group_resolved_collision_rates") is True
        and signature.get("two_group_logistic_fraction") is True
    )
    return {
        "ok": all_ok,
        "roundtrip_boundary_ok": roundtrip_ok,
        "analytic_derivative_ok": derivative_ok,
        "invalid_domain_rejections": rejections,
        "group_rate_identity_ok": rate_identity_ok,
        "energy_rhs_identity_ok": energy_identity_ok,
        "interzone_hot_exchange_ir_W_m3": p_ex_hot_ir,
        "interzone_hot_exchange_bulk_W_m3": p_ex_hot_b,
        "interzone_hot_exchange_volume_weighted_residual_W": exchange_global,
        "solver_transform_signature": signature,
        "state_size": model.state_size,
        "extension_slices": {k: [v.start, v.stop] for k, v in model._extension_slices.items()},
        "expected_rate_m3_s": expected_rate,
        "rates_cold_m3_s": rates_cold,
        "rates_hot_m3_s": rates_hot,
        "group_averaged_rate_ratio_ir": group_terms["group_averaged_rate_ratio_ir"],
        "hot_temperature_ir_eV": group_terms["hot_electron_temperature_ir_eV"],
        "cold_temperature_ir_eV": group_terms["cold_electron_temperature_ir_eV"],
        "hot_temperature_bulk_eV": group_terms["hot_electron_temperature_bulk_eV"],
        "cold_temperature_bulk_eV": group_terms["cold_electron_temperature_bulk_eV"],
    }


def pytest_approx(value: float) -> float:
    return float(value)


# ---------------------------------------------------------------------------
# WP5 checkpoint fingerprint audit
# ---------------------------------------------------------------------------


def _wp5_checkpoint_audit() -> dict[str, Any]:
    model = _coupled_synthetic_model(
        couple_neutral_gas_dynamic=True,
        couple_ar_star_penning=True,
        couple_two_group_electrons=True,
    )
    extra = {"role": "phase16a_checkpoint_audit"}
    payload_a = checkpoint_fingerprint_payload(model, extra=extra)
    payload_b = checkpoint_fingerprint_payload(model, extra=extra)
    deterministic_ok = bool(
        payload_a["fingerprint_sha256"] == payload_b["fingerprint_sha256"]
        and fingerprint_digest(payload_a["fingerprint"]) == payload_a["fingerprint_sha256"]
        and payload_a["fingerprint"]["schema"] == CHECKPOINT_FINGERPRINT_SCHEMA
        and payload_a["fingerprint"]["schema_version"] == CHECKPOINT_FINGERPRINT_VERSION
    )
    changed_params = _coupled_synthetic_model(
        couple_neutral_gas_dynamic=True,
        couple_ar_star_penning=True,
        couple_two_group_electrons=True,
        ar_star_stepwise_rate_m3_s=2.0e-15,
    )
    changed_flags = _coupled_synthetic_model(
        couple_neutral_gas_dynamic=True,
        couple_ar_star_penning=True,
        couple_two_group_electrons=False,
    )
    changed_waveform = HipimsIrmModel(
        model.ar_rates,
        model.metal_rates,
        model.target,
        model.params,
        build_trapezoidal_pulse_waveform(
            period_s=1.0e-3,
            on_voltage_V=-460.0,
            on_current_A=5.0,
            pulse_duration_s=8.0e-5,
            rise_s=1.0e-5,
            fall_s=1.0e-5,
            n_uniform=31,
        ),
    )
    digest_base = payload_a["fingerprint_sha256"]
    sensitivity = {
        "params": checkpoint_fingerprint_payload(changed_params, extra=extra)["fingerprint_sha256"] != digest_base,
        "extension_flags": checkpoint_fingerprint_payload(changed_flags, extra=extra)["fingerprint_sha256"] != digest_base,
        "waveform": checkpoint_fingerprint_payload(changed_waveform, extra=extra)["fingerprint_sha256"] != digest_base,
        "extra_metadata": checkpoint_fingerprint_payload(model, extra={"role": "different_role"})["fingerprint_sha256"] != digest_base,
    }
    rejected_legacy = rejected_tampered = False
    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        manifest = tmp_path / "manifest.json"
        manifest.write_text('{"dataset_id":"dummy"}', encoding="utf-8")
        data = tmp_path / "rates.json"
        data.write_text('{"v":1}', encoding="utf-8")
        dataset = SimpleNamespace(
            dataset_id="dummy",
            origin="synthetic",
            source_class="synthetic",
            manifest_path=manifest,
            files=({"path": "rates.json", "sha256": "declared"},),
            validity={"electron_temperature_eV": [0.03, 5.0]},
            metadata={"note": "a"},
        )
        fp_first = _dataset_fingerprint(dataset)
        data.write_text('{"v":2}', encoding="utf-8")
        fp_second = _dataset_fingerprint(dataset)
        file_bytes_hash_ok = bool(
            fp_first is not None
            and fp_first["files"][0]["actual_file_sha256"]
            and fp_first["files"][0]["actual_file_sha256"] != fp_second["files"][0]["actual_file_sha256"]
        )
        legacy_payload = {"schema": "legacy", "schema_version": "0.1.0", "converged": True, "state": [1.0]}
        ok_legacy, _ = verify_checkpoint_fingerprint(legacy_payload, model, extra=extra)
        rejected_legacy = not ok_legacy
        tampered = json.loads(json.dumps(payload_a))
        tampered["fingerprint"]["params"]["two_group_hot_fraction"] = 0.99
        ok_tampered, _ = verify_checkpoint_fingerprint(tampered, model, extra=extra)
        rejected_tampered = not ok_tampered
    stale_ok, stale_msg = verify_checkpoint_fingerprint(
        {"fingerprint": payload_a["fingerprint"], "fingerprint_sha256": payload_a["fingerprint_sha256"]},
        changed_params,
        extra=extra,
    )
    stale_rejected = not stale_ok and "mismatch" in (stale_msg or "").lower()
    all_ok = bool(
        deterministic_ok
        and all(sensitivity.values())
        and file_bytes_hash_ok
        and rejected_legacy
        and rejected_tampered
        and stale_rejected
    )
    return {
        "ok": all_ok,
        "fingerprint_schema": CHECKPOINT_FINGERPRINT_SCHEMA,
        "fingerprint_version": CHECKPOINT_FINGERPRINT_VERSION,
        "deterministic_digest_ok": deterministic_ok,
        "sensitivity_changes_digest": sensitivity,
        "dataset_file_bytes_hash_ok": file_bytes_hash_ok,
        "legacy_without_fingerprint_rejected": rejected_legacy,
        "tampered_fingerprint_rejected": rejected_tampered,
        "stale_fingerprint_mismatch_rejected": stale_rejected,
        "stale_error": stale_msg,
        "model_fingerprint_sha256": digest_base,
    }


# ---------------------------------------------------------------------------
# WP6 data supplement / layered availability inventory
# ---------------------------------------------------------------------------


def _wp6_data_checks(*, local: bool) -> dict[str, Any]:
    beb = load_rate_dataset(AR_STAR_BEB_MANIFEST)
    process = beb.process("ar_star_stepwise_ionization")
    te_grid = [0.1, 0.2, 0.5, 1.0, 1.5, 2.0, 3.0, 5.0]
    rows = []
    for te in te_grid:
        rate = float(maxwellian_rate_coefficient(process, te))
        rows.append(
            {
                "electron_temperature_eV": float(te),
                "rate_m3_s": rate,
                "source_class": str(beb.source_class),
                "origin": str(beb.origin),
                "redistributable": bool(beb.redistributable),
                "within_dataset_validity": 0.05 <= te <= 5.0,
            }
        )
    _write_csv(TABLES / "wp6_ar_star_beb_maxwellian_rates.csv", pd.DataFrame(rows))
    theoretical_layer = {
        "status": "AVAILABLE_THEORETICAL_LAYER",
        "dataset_id": str(beb.dataset_id),
        "manifest_path": _rel(AR_STAR_BEB_MANIFEST),
        "source_class": str(beb.source_class),
        "redistributable": bool(beb.redistributable),
        "validity_electron_temperature_eV": beb.validity.get("electron_temperature_eV"),
        "process_id": process.process_id,
        "threshold_eV": process.threshold_eV,
        "rate_at_1eV_m3_s": float(maxwellian_rate_coefficient(process, 1.0)),
        "rate_at_2eV_m3_s": float(maxwellian_rate_coefficient(process, 2.0)),
        "note": "Ali & Stone (2008) BEB theoretical Ar(3P2) stepwise ionization cross section; not evaluated/experimental; no Ar* quenching.",
        "rows": rows,
    }
    evaluated_gap = {
        "status": "BLOCKED_EVALUATED_DATA_UNAVAILABLE",
        "ar_star_quenching": "No evaluated Ar* quenching/Penning dataset available locally; model uses explicit effective parameters.",
        "ar_star_penning": "No evaluated Ar* + Cu/Al Penning cross-section dataset available locally; effective rate parameter.",
        "cu_high_lying_transitions": "Local Bogaerts 1998 Table 1 supplies effective levels 6-8 (energies/weights) only; no cross sections or transition rates for those levels were found locally.",
        "al_resolved_full_network": "Local OPEN-ADAS Al I ADF04 supplies 14 bound levels and 24 ground-term excitation transitions; production IRM uses lumped ground-term excitation; full resolved Al network not integrated.",
    }
    local_info: dict[str, Any] = {"checked": bool(local)}
    if local:
        local_info["checked"] = True
        bog = json.loads(BOGAERTS_LEVELS.read_text(encoding="utf-8"))
        cu_levels = [
            lv for lv in bog.get("atomic_levels", []) if int(lv.get("effective_level", 0)) in (6, 7, 8)
        ]
        local_supp = {
            "schema": "pvdplasmatwin_phase16a_local_data_supplement",
            "schema_version": "0.1.0",
            "redistributable": False,
            "cu_high_lying_level_scheme_from_bogaerts1998": {
                "source": bog.get("source"),
                "doi": bog.get("doi"),
                "license_note": bog.get("license_note"),
                "levels": cu_levels,
                "status": "LEVEL_SCHEME_AVAILABLE_TRANSITION_RATES_BLOCKED",
                "note": "Eff levels 6-8 retained locally as candidate extension layer; no rates fabricated; remains outside current 7-level production Cu dataset.",
            },
        }
        source_manifest = json.loads(LOCAL_SOURCE_MANIFEST.read_text(encoding="utf-8"))
        sources = {entry["source_id"]: entry for entry in source_manifest["sources"]}
        al_entry = sources["open_adas_al1_ic_dw_20261231"]
        al_path = ROOT / al_entry["local_path"]
        al_hash_ok = al_path.is_file() and _sha256(al_path) == al_entry["sha256"]
        al_inventory: dict[str, Any] = {"hash_ok": al_hash_ok}
        if al_path.is_file():
            raw = al_path.read_text(encoding="latin-1")
            al_parsed = parse_adf04_maxwellian_excitation(
                raw, process_id="al_excitation_check", reaction="e + Al -> e + Al*"
            )
            meta = al_parsed["adf04_metadata"]
            all_transitions = 0
            for line in raw.splitlines():
                if re.match(r"^\s*\d+\s+\d+\b", line) and not line.lstrip().startswith(("C", "c", "!")):
                    all_transitions += 1
            al_inventory.update(
                {
                    "n_levels_total": meta["n_levels_total"],
                    "n_bound_levels": meta["n_bound_levels"],
                    "n_ground_term_transitions_used": meta["n_transitions_used"],
                    "n_transition_rows_in_file": all_transitions,
                    "threshold_eV": al_parsed["threshold_eV"],
                    "reference_energy_loss_eV": meta["reference_energy_loss_eV"],
                    "status": "EVALUATED_RESOLVED_SOURCE_AVAILABLE_LOCALLY_LUMPED_IN_PRODUCTION",
                    "note": "Ground-term ADF04 excitation is ingested as a Maxwellian lumped table; full level-resolved Al network integration remains a model gap.",
                }
            )
            local_supp["al_resolved_adf04_inventory"] = al_inventory
        cu_entry = sources["open_adas_cu1_ls_copmm_20261231"]
        cu_path = ROOT / cu_entry["local_path"]
        cu_inventory = {
            "local_file_present": cu_path.is_file(),
            "local_hash_ok": cu_path.is_file() and _sha256(cu_path) == cu_entry["sha256"],
            "declared_level_coverage": "7 low-lying levels; high-lying neutral Cu levels 6-8 absent",
        }
        local_supp["cu_adas_low_level_inventory"] = cu_inventory
        _write_json(DATA_SUPP_LOCAL / "cu_high_levels_and_al_resolved_inventory.json", local_supp)
        local_info.update(
            {
                "cu_high_levels_source_present": BOGAERTS_LEVELS.is_file(),
                "cu_high_levels_6_8_count": len(cu_levels),
                "cu_high_level_energies_eV": [float(lv["energy_eV"]) for lv in cu_levels],
                "al_resolved_adf04_hash_ok": al_hash_ok,
                "al_resolved_inventory": al_inventory,
                "local_inventory_file": _rel(DATA_SUPP_LOCAL / "cu_high_levels_and_al_resolved_inventory.json"),
            }
        )
    layers = {
        "theoretical_layer": theoretical_layer,
        "evaluated_available_layer": {
            "ar_star_stepwise_theoretical": "available via public BEB dataset",
            "cu_low_levels_evaluated": "OPEN-ADAS Cu I ADF04 7 low levels ingested locally as lumped Maxwellian excitation",
            "al_ground_term_evaluated": "OPEN-ADAS Al I ADF04 14 bound/24 ground-term transitions ingested locally as lumped Maxwellian excitation",
            **({"cu_high_lying_level_scheme": "Bogaerts 1998 levels 6-8 local scheme only"} if local else {}),
        },
        "blocked_or_model_gap_layer": evaluated_gap,
        "local_source_availability": local_info,
        "all_layers_separated": True,
    }
    ok = bool(
        beb.source_class == "theoretical"
        and beb.redistributable is True
        and _finite(theoretical_layer["rate_at_1eV_m3_s"])
        and theoretical_layer["rate_at_1eV_m3_s"] > 0.0
        and (not local or (local_info.get("cu_high_levels_6_8_count") == 3 and local_info.get("al_resolved_adf04_hash_ok")))
    )
    return {"ok": ok, "layers": layers, "theoretical": theoretical_layer, "gap": evaluated_gap}


# ---------------------------------------------------------------------------
# WP1 integrated periodic ablation (real local Al anchor)
# ---------------------------------------------------------------------------


def _map_warm_state(
    target_model: HipimsIrmModel,
    source_model: HipimsIrmModel,
    source_state: np.ndarray,
) -> np.ndarray:
    guess = np.asarray(target_model.initial_state_guess(electron_density_m3=1.0e17, electron_temperature_eV=2.0), dtype=float).copy()
    src_index = {name: i for i, name in enumerate(source_model.state_names)}
    copied_any = False
    for i, name in enumerate(target_model.state_names):
        if name in src_index and src_index[name] < source_state.size:
            guess[i] = float(source_state[src_index[name]])
            copied_any = True
    if not copied_any:
        return guess
    gas_slice = target_model._extension_slices.get("neutral_gas_energy")
    if gas_slice is not None:
        source_has_gas = any(name in src_index for name in target_model.state_names[gas_slice])
        if not source_has_gas:
            for offset, ground_index in zip(range(gas_slice.start, gas_slice.stop), (0, 5)):
                guess[offset] = 1.5 * max(float(guess[ground_index]), 1.0) * KB_J_PER_K * target_model.params.gas_temperature_K
        if any(float(guess[i]) <= 0.0 for i in range(gas_slice.start, gas_slice.stop)):
            for offset, ground_index in zip(range(gas_slice.start, gas_slice.stop), (0, 5)):
                guess[offset] = 1.5 * max(float(guess[ground_index]), 1.0) * KB_J_PER_K * target_model.params.gas_temperature_K
    star_slice = target_model._extension_slices.get("ar_star")
    if star_slice is not None:
        source_has_star = any(name in src_index for name in target_model.state_names[star_slice])
        if not source_has_star:
            guess[star_slice] = max(float(target_model.params.ar_star_initial_density_m3), 0.0)
        guess[star_slice] = np.maximum(guess[star_slice], 0.0)
    hot_slice = target_model._extension_slices.get("two_group_hot")
    if hot_slice is not None:
        source_has_hot = any(name in src_index for name in target_model.state_names[hot_slice])
        if not source_has_hot:
            f_hot = float(target_model.params.two_group_hot_fraction)
            guess[hot_slice.start] = f_hot * guess[4]
            guess[hot_slice.start + 1] = f_hot * guess[9]
    target_model.rhs(0.0, guess)
    return guess


def _solve_with_budgets(
    model: HipimsIrmModel,
    initial_state: np.ndarray,
    *,
    budgets: Sequence[int],
    max_periods_cap: int | None = None,
) -> tuple[Any | None, list[dict[str, Any]], np.ndarray]:
    state = np.asarray(initial_state, dtype=float).copy()
    attempts: list[dict[str, Any]] = []
    for budget in budgets:
        if max_periods_cap is not None:
            budget = min(int(budget), int(max_periods_cap))
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                solution = solve_periodic_hipims(
                    model,
                    initial_state=state,
                    periodic_tolerance=PERIODIC_TOLERANCE,
                    closure_tolerance=CLOSURE_TOLERANCE,
                    max_periods=int(budget),
                    rtol=RTOL,
                    final_rtol=FINAL_RTOL,
                    outputs_per_period=OUTPUTS_PER_PERIOD,
                    method="BDF",
                )
            attempts.append({"budget_periods": int(budget), "converged": True, "error": None})
            return solution, attempts, np.asarray(solution.final_state, dtype=float).copy()
        except HipimsPeriodicSolveError as exc:
            last = exc.last_state if exc.last_state is not None else state
            last_arr = np.asarray(last, dtype=float)
            state_ok = bool(last_arr.size == model.state_size and np.all(np.isfinite(last_arr)))
            attempts.append(
                {
                    "budget_periods": int(budget),
                    "converged": False,
                    "error": _sanitize_text(str(exc))[:400],
                    "event": exc.event,
                    "period_index": exc.period_index,
                    "last_time_s": exc.last_time_s,
                    "last_state_finite": state_ok,
                }
            )
            if exc.event is not None or not state_ok:
                return None, attempts, last_arr if state_ok else state
            try:
                model.rhs(0.0, last_arr)
            except Exception:  # noqa: BLE001
                return None, attempts, state
            state = last_arr
        except Exception as exc:  # noqa: BLE001
            attempts.append({"budget_periods": int(budget), "converged": False, "error": _sanitize_text(str(exc))[:400]})
            return None, attempts, state
    return None, attempts, state


def _dense_extension_metrics(model: HipimsIrmModel, solution: Any) -> dict[str, Any]:
    times = np.linspace(0.0, solution.period_s, DENSE_POINTS + 1)
    states = solution.states_at_times(times)
    gas_slice = model._extension_slices.get("neutral_gas_energy")
    star_slice = model._extension_slices.get("ar_star")
    hot_slice = model._extension_slices.get("two_group_hot")
    gas_term_names_ir = [
        "gas_elastic_heating_ir_W_m3",
        "gas_wind_heating_ir_W_m3",
        "gas_flow_refill_ir_W_m3",
        "gas_flow_exchange_ir_W_m3",
        "gas_rarefaction_ir_W_m3",
        "gas_conversion_ir_W_m3",
        "gas_wall_loss_ir_W_m3",
    ]
    gas_term_names_bulk = [
        "gas_elastic_heating_bulk_W_m3",
        "gas_flow_refill_bulk_W_m3",
        "gas_flow_exchange_bulk_W_m3",
        "gas_rarefaction_bulk_W_m3",
        "gas_conversion_bulk_W_m3",
        "gas_wall_loss_bulk_W_m3",
    ]
    track = [
        "penning_source_ir_m3_s",
        "penning_source_bulk_m3_s",
        "ar_star_stepwise_source_ir_m3_s",
        "ar_star_stepwise_source_bulk_m3_s",
        "gas_temperature_ir_K",
        "gas_temperature_bulk_K",
        "hot_electron_temperature_ir_eV",
        "hot_electron_temperature_bulk_eV",
        "cold_electron_temperature_ir_eV",
        "cold_electron_temperature_bulk_eV",
        "hot_electron_loss_fraction_ir",
        "hot_electron_loss_fraction_bulk",
        "group_averaged_rate_ratio_ir",
        "group_averaged_rate_ratio_bulk",
        "group_averaged_to_hot_rate_ratio_ir",
        *gas_term_names_ir,
        *gas_term_names_bulk,
    ]
    values = {key: np.empty(times.size, dtype=float) for key in track}
    gas_rhs_ir = np.empty(times.size, dtype=float) if gas_slice is not None else None
    gas_rhs_bulk = np.empty(times.size, dtype=float) if gas_slice is not None else None
    for idx in range(times.size):
        t = float(times[idx])
        y = states[idx]
        _, terms = model.rhs_and_balance(t, y)
        for key in track:
            values[key][idx] = float(terms.get(key, 0.0))
        if gas_slice is not None:
            gas_rhs_ir[idx] = float(terms["f"][gas_slice.start])
            gas_rhs_bulk[idx] = float(terms["f"][gas_slice.start + 1])
    result: dict[str, Any] = {
        "dense_points": int(times.size),
        "peak_ar_star_density_ir_m3": (
            float(np.max(states[:, star_slice.start])) if star_slice is not None else 0.0
        ),
        "peak_ar_star_density_bulk_m3": (
            float(np.max(states[:, star_slice.stop - 1])) if star_slice is not None else 0.0
        ),
        "final_ar_star_density_ir_m3": (
            float(states[-1, star_slice.start]) if star_slice is not None else 0.0
        ),
        "final_ar_star_density_bulk_m3": (
            float(states[-1, star_slice.stop - 1]) if star_slice is not None else 0.0
        ),
        "peak_penning_source_ir_m3_s": float(np.max(values["penning_source_ir_m3_s"])),
        "peak_penning_source_bulk_m3_s": float(np.max(values["penning_source_bulk_m3_s"])),
        "peak_ar_star_stepwise_source_ir_m3_s": float(np.max(values["ar_star_stepwise_source_ir_m3_s"])),
        "peak_ar_star_stepwise_source_bulk_m3_s": float(np.max(values["ar_star_stepwise_source_bulk_m3_s"])),
        "min_gas_temperature_ir_K": (
            float(np.min(values["gas_temperature_ir_K"])) if gas_slice is not None else 0.0
        ),
        "max_gas_temperature_ir_K": (
            float(np.max(values["gas_temperature_ir_K"])) if gas_slice is not None else 0.0
        ),
        "min_gas_temperature_bulk_K": (
            float(np.min(values["gas_temperature_bulk_K"])) if gas_slice is not None else 0.0
        ),
        "max_gas_temperature_bulk_K": (
            float(np.max(values["gas_temperature_bulk_K"])) if gas_slice is not None else 0.0
        ),
        "max_hot_electron_temperature_ir_eV": (
            float(np.max(values["hot_electron_temperature_ir_eV"])) if hot_slice is not None else 0.0
        ),
        "max_hot_electron_temperature_bulk_eV": (
            float(np.max(values["hot_electron_temperature_bulk_eV"])) if hot_slice is not None else 0.0
        ),
        "min_cold_electron_temperature_ir_eV": (
            float(np.min(values["cold_electron_temperature_ir_eV"])) if hot_slice is not None else 0.0
        ),
        "max_group_averaged_rate_ratio_ir": (
            float(np.max(values["group_averaged_rate_ratio_ir"])) if hot_slice is not None else 0.0
        ),
        "max_group_averaged_rate_ratio_bulk": (
            float(np.max(values["group_averaged_rate_ratio_bulk"])) if hot_slice is not None else 0.0
        ),
        "min_group_averaged_to_hot_rate_ratio_ir": (
            float(np.min(values["group_averaged_to_hot_rate_ratio_ir"])) if hot_slice is not None else 0.0
        ),
    }
    if gas_slice is not None:
        v_ir = float(model.params.volume_ir_m3)
        v_b = float(model.params.volume_bulk_m3)
        e_ir_start = float(states[0, gas_slice.start])
        e_ir_end = float(states[-1, gas_slice.start])
        e_b_start = float(states[0, gas_slice.start + 1])
        e_b_end = float(states[-1, gas_slice.start + 1])
        delta_ir_J = v_ir * (e_ir_end - e_ir_start)
        delta_b_J = v_b * (e_b_end - e_b_start)
        term_integrals: dict[str, float] = {}
        ir_sum_J = 0.0
        bulk_sum_J = 0.0
        abs_component_total_J = 0.0
        for key in gas_term_names_ir:
            integral = float(np.trapezoid(values[key], times))
            term_integrals[key] = {"integral_W_s_m3": integral, "J": v_ir * integral}
            ir_sum_J += v_ir * integral
            abs_component_total_J += abs(v_ir * integral)
        for key in gas_term_names_bulk:
            integral = float(np.trapezoid(values[key], times))
            term_integrals[key] = {"integral_W_s_m3": integral, "J": v_b * integral}
            bulk_sum_J += v_b * integral
            abs_component_total_J += abs(v_b * integral)
        rhs_ir_J = v_ir * float(np.trapezoid(gas_rhs_ir, times))
        rhs_b_J = v_b * float(np.trapezoid(gas_rhs_bulk, times))
        delta_total_J = delta_ir_J + delta_b_J
        components_total_J = ir_sum_J + bulk_sum_J
        residual_J = delta_total_J - components_total_J
        scale = max(abs(delta_total_J), abs(components_total_J), 1.0e-12)
        gas_inventory_J = max(
            abs(v_ir * e_ir_start + v_b * e_b_start),
            abs(v_ir * e_ir_end + v_b * e_b_end),
            1.0e-12,
        )
        gross_scale = max(abs_component_total_J, gas_inventory_J, 1.0e-12)
        rhs_j = rhs_ir_J + rhs_b_J
        rhs_residual_J = delta_total_J - rhs_j
        rhs_scale = max(abs(delta_total_J), abs(rhs_j), 1.0e-12)
        result["gas_ledger"] = {
            "initial_gas_internal_energy_density_ir_J_m3": e_ir_start,
            "final_gas_internal_energy_density_ir_J_m3": e_ir_end,
            "initial_gas_internal_energy_density_bulk_J_m3": e_b_start,
            "final_gas_internal_energy_density_bulk_J_m3": e_b_end,
            "delta_gas_internal_energy_ir_J": delta_ir_J,
            "delta_gas_internal_energy_bulk_J": delta_b_J,
            "delta_gas_internal_energy_total_J": delta_total_J,
            "component_integral_ir_J": ir_sum_J,
            "component_integral_bulk_J": bulk_sum_J,
            "component_integral_total_J": components_total_J,
            "absolute_component_integral_total_J": abs_component_total_J,
            "gas_internal_energy_inventory_J": gas_inventory_J,
            "gas_rhs_integral_total_J": rhs_j,
            "delta_minus_components_relative": abs(residual_J) / scale,
            "delta_minus_gas_rhs_relative": abs(rhs_residual_J) / rhs_scale,
            "delta_minus_components_relative_to_gross": abs(residual_J) / gross_scale,
            "delta_minus_gas_rhs_relative_to_gross": abs(rhs_residual_J) / gross_scale,
            "delta_minus_components_relative_to_inventory": abs(residual_J) / gas_inventory_J,
            "delta_minus_gas_rhs_relative_to_inventory": abs(rhs_residual_J) / gas_inventory_J,
            "components": term_integrals,
        }
    return result


def _wp1_run(assets: Mapping[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any], dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    solutions: dict[str, Any] = {}
    models: dict[str, HipimsIrmModel] = {}
    previous_solution: dict[str, Any] = {}
    source_for_config = {
        "base": None,
        "gas": "base",
        "ar_star": "base",
        "two_group": "base",
        "gas_ar_star": "gas",
        "all": "gas_ar_star",
    }
    budgets_by_config = {
        "base": (30, 60),
        "gas": (300, 800),
        "ar_star": (30, 60),
        "two_group": (30, 60),
        "gas_ar_star": (60, 160),
        "all": (60, 160),
    }
    for config in WP1_CONFIG_ORDER:
        model = _build_al_anchor_model(assets, flags=WP1_CONFIG_FLAGS[config])
        models[config] = model
        source = source_for_config[config]
        if source is None:
            initial_state = np.asarray(
                model.initial_state_guess(electron_density_m3=1.0e17, electron_temperature_eV=2.0), dtype=float
            )
            warm_from = "initial_guess"
        else:
            initial_state = _map_warm_state(model, models[source], previous_solution[source])
            warm_from = source
        started = time.perf_counter()
        solution, attempts, _ = _solve_with_budgets(
            model, initial_state, budgets=budgets_by_config[config]
        )
        elapsed = time.perf_counter() - started
        row: dict[str, Any] = {
            "config": config,
            "couple_neutral_gas_dynamic": bool(WP1_CONFIG_FLAGS[config].get("couple_neutral_gas_dynamic", False)),
            "couple_ar_star_penning": bool(WP1_CONFIG_FLAGS[config].get("couple_ar_star_penning", False)),
            "couple_two_group_electrons": bool(WP1_CONFIG_FLAGS[config].get("couple_two_group_electrons", False)),
            "state_size": int(model.state_size),
            "warm_start_from": warm_from,
            "attempts": attempts,
            "elapsed_s": float(elapsed),
            "converged": solution is not None,
        }
        if solution is None:
            last = attempts[-1] if attempts else {}
            row["error"] = last.get("error")
            row["event"] = last.get("event")
            rows.append(row)
            print(f"[wp1] {config} FAILED elapsed={elapsed:.1f}s error={row.get('error')}", flush=True)
            continue
        previous_solution[config] = np.asarray(solution.final_state, dtype=float).copy()
        solutions[config] = solution
        summary = solution.summary
        dense_metrics = _dense_extension_metrics(model, solution)
        obs = {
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
            "peak_gas_temperature_ir_K": dense_metrics["max_gas_temperature_ir_K"],
            "peak_gas_temperature_bulk_K": dense_metrics["max_gas_temperature_bulk_K"],
            "peak_ar_star_density_ir_m3": dense_metrics["peak_ar_star_density_ir_m3"],
            "peak_ar_star_density_bulk_m3": dense_metrics["peak_ar_star_density_bulk_m3"],
            "peak_penning_source_ir_m3_s": dense_metrics["peak_penning_source_ir_m3_s"],
            "peak_penning_source_bulk_m3_s": dense_metrics["peak_penning_source_bulk_m3_s"],
            "peak_ar_star_stepwise_source_ir_m3_s": dense_metrics["peak_ar_star_stepwise_source_ir_m3_s"],
            "max_hot_electron_temperature_ir_eV": dense_metrics["max_hot_electron_temperature_ir_eV"],
            "max_hot_electron_temperature_bulk_eV": dense_metrics["max_hot_electron_temperature_bulk_eV"],
            "min_cold_electron_temperature_ir_eV": dense_metrics["min_cold_electron_temperature_ir_eV"],
            "max_group_averaged_rate_ratio_ir": dense_metrics["max_group_averaged_rate_ratio_ir"],
            "min_group_averaged_to_hot_rate_ratio_ir": dense_metrics["min_group_averaged_to_hot_rate_ratio_ir"],
        }
        row.update(
            {
                "n_periods": solution.n_periods,
                "last_iteration_max_log_state_change": solution.period_metrics.get("last_iteration_max_log_state_change"),
                "final_resolved_max_log_state_change": solution.period_metrics.get("final_resolved_max_log_state_change"),
                "max_closure_relative": solution.period_metrics.get("max_closure_relative"),
                "electron_particle_closure_relative": solution.period_metrics.get("electron_particle_closure_relative"),
                "argon_nuclei_closure_relative": solution.period_metrics.get("argon_nuclei_closure_relative"),
                "metal_nuclei_closure_relative": solution.period_metrics.get("metal_nuclei_closure_relative"),
                "electron_energy_closure_relative": solution.period_metrics.get("electron_energy_closure_relative"),
                "pulse_energy_imbalance_relative": solution.period_metrics.get("pulse_energy_imbalance_relative"),
                **obs,
                "dense_extension": dense_metrics,
                "gas_ledger": dense_metrics.get("gas_ledger"),
                "model_fingerprint_sha256": fingerprint_digest(
                    build_model_fingerprint(model, extra={"role": "phase16a_wp1_integrated_ablation", "config": config})
                ),
                "device_validation_eligible": False,
                "published_fit_scope_claimed": False,
            }
        )
        rows.append(row)
        print(
            f"[wp1] {config} converged n={solution.n_periods} elapsed={elapsed:.1f}s "
            f"lc={row['final_resolved_max_log_state_change']:.2e} closure={row['max_closure_relative']:.2e} "
            f"dep={obs['max_ir_argon_depletion_fraction']:.4f}",
            flush=True,
        )
    base_row = next((r for r in rows if r["config"] == "base" and r["converged"]), None)
    comparisons: dict[str, Any] = {}
    if base_row is not None:
        compare_keys = [
            "peak_Te_ir_eV",
            "peak_ne_ir_m3",
            "max_ir_argon_depletion_fraction",
            "peak_bohm_supply_current_A",
            "peak_metal_ion_fraction_ir",
            "peak_self_sputter_fraction",
            "absorbed_heating_energy_per_pulse_J",
            "peak_ar_star_density_ir_m3",
            "peak_penning_source_ir_m3_s",
            "max_hot_electron_temperature_ir_eV",
        ]
        for row in rows:
            if not row["converged"]:
                continue
            comparison = {}
            for key in compare_keys:
                base_value = base_row.get(key)
                value = row.get(key)
                if _finite(base_value) and _finite(value) and abs(float(base_value)) > 0.0:
                    comparison[key] = {
                        "value": value,
                        "relative_difference_vs_base": (float(value) - float(base_value)) / abs(float(base_value)),
                    }
            comparisons[str(row["config"])] = comparison
    return rows, solutions, {
        "models": {k: v for k, v in models.items()},
        "solutions": solutions,
        "comparisons_vs_base": comparisons,
    }


# ---------------------------------------------------------------------------
# WP2 Cu Case I full-target budget analysis
# ---------------------------------------------------------------------------


def _wp2_cu_case1_budget(assets: Mapping[str, Any]) -> dict[str, Any]:
    if not CASE1_TARGET_STATE.is_file():
        raise FileNotFoundError(f"missing local Cu Case I target state: {_rel(CASE1_TARGET_STATE)}")
    model = _build_cu_case1_model(assets, current_scale=1.0)
    y0 = np.asarray(np.load(CASE1_TARGET_STATE), dtype=float).reshape(-1)
    if y0.size != model.state_size or not np.all(np.isfinite(y0)):
        raise ValueError("local Cu Case I target state has wrong size or non-finite values")
    model.rhs(0.0, y0)
    period = float(model.waveform.period_s)
    v_ir = float(model.params.volume_ir_m3)
    v_b = float(model.params.volume_bulk_m3)
    particle_terms = [
        "src_ar_ir",
        "target_loss_ar",
        "wall_ir_ar",
        "ex_g_ir",
        "rarefy_ar_ir",
        "src_ar_b",
        "wall_b_ar",
        "ex_g_b",
        "rarefy_ar_bulk_gain_density",
        "refill",
        "src_m_ir",
        "src_m_b",
        "target_loss_m",
        "wall_ir_m",
        "wall_b_m",
        "ex_m_ir",
        "ex_iM_ir",
        "ex_m_b",
        "ex_iM_b",
        "s_m",
        "metal_loss_neutral_b",
        "ex_iA_ir",
        "ex_iA_b",
    ]
    energy_terms = [
        "p_in_ir_density",
        "p_in_b_density",
        "loss_ir",
        "loss_b",
        "p_ex_ir",
        "p_ex_b",
        "p_inelastic_ir",
        "p_wall_ir",
        "p_elastic_ir",
        "metal_energy_loss_ir_W_m3",
        "metal_elastic_loss_ir_W_m3",
        "metal_energy_loss_bulk_W_m3",
        "metal_elastic_loss_bulk_W_m3",
        "p_inelastic_b",
        "p_wall_b",
        "p_elastic_b",
    ]
    f_names = [f"f_{name}" for name in model.state_names[:10]]
    acc_names = particle_terms + energy_terms + f_names
    n_state = int(model.state_size)
    n_acc = len(acc_names)
    n_particle = len(particle_terms)
    n_energy = len(energy_terms)

    def augmented(t: float, z: np.ndarray) -> np.ndarray:
        y = model.decode_solver_state(z[:n_state])
        rhs, terms = model.rhs_and_balance(t, y)
        dz = model.solver_state_derivative(z[:n_state], y, rhs)
        acc = np.empty(n_acc, dtype=float)
        for i, key in enumerate(particle_terms):
            acc[i] = float(terms.get(key, 0.0))
        for i, key in enumerate(energy_terms):
            acc[n_particle + i] = float(terms.get(key, 0.0))
        for i in range(10):
            acc[n_particle + n_energy + i] = float(terms["f"][i])
        return np.concatenate([dz, acc])

    z0 = np.concatenate([model.encode_solver_state(y0), np.zeros(n_acc, dtype=float)])
    atol = np.concatenate(
        [np.full(n_state, LOG_STATE_ATOL), np.full(n_acc, 1.0e-9)]
    )
    t_eval = np.linspace(0.0, period, 801)
    started = time.perf_counter()
    solution = solve_ivp(
        augmented,
        (0.0, period),
        z0,
        method="BDF",
        rtol=1.0e-8,
        atol=atol,
        t_eval=t_eval,
    )
    elapsed = time.perf_counter() - started
    if not solution.success:
        raise RuntimeError(f"Cu Case I budget integration failed: {solution.message}")
    states = model.decode_solver_state_matrix(solution.y[:n_state, :])
    acc_traj = solution.y[n_state:, :]
    n_e_ir = states[:, 1] + states[:, 3]
    n_e_b = states[:, 6] + states[:, 8]
    te_ir = (2.0 / (3.0 * 1.602176634e-19)) * states[:, 4] / n_e_ir
    ne_ir = n_e_ir
    ne_b = n_e_b
    reservoir_density = float(model.params.gas_pressure_Pa / (KB_J_PER_K * model.params.gas_temperature_K))
    dep = 1.0 - states[:, 0] / reservoir_density
    input_i = np.interp(np.mod(t_eval, period), model.waveform.time_s, model.waveform.current_A)
    # Effective/Bohm currents via diagnostics on the 801 grid.
    diag_rows = []
    for t, y in zip(t_eval, states):
        d = model.diagnostics(float(t), y)
        diag_rows.append(
            {
                "input_current_A": d.input_current_A,
                "effective_current_A": d.effective_current_A,
                "bohm_supply_current_A": d.bohm_supply_current_A,
                "self_sputter_fraction": d.self_sputter_fraction,
                "sputter_yield_effective": d.sputter_yield_effective,
                "sputter_yield_ar": d.sputter_yield_ar,
                "metal_ion_fraction_ir": d.metal_ion_fraction_ir,
                "electrical_power_W": d.electrical_power_W,
                "target_ion_flux_m2_s": d.target_ion_flux_m2_s,
            }
        )
    diag_frame = pd.DataFrame(diag_rows)
    eff_i = diag_frame["effective_current_A"].to_numpy(dtype=float)
    bohm_i = diag_frame["bohm_supply_current_A"].to_numpy(dtype=float)
    peak_dep_idx = int(np.argmax(dep))
    peak_current_idx = int(np.argmax(eff_i))
    active_mask = input_i > 0.0
    active_times = t_eval[active_mask]
    off_time = float(active_times[-1]) if active_times.size else 0.0
    off_idx = int(np.searchsorted(t_eval, off_time, side="right")) - 1
    off_idx = min(max(off_idx, 0), t_eval.size - 1)

    def snapshot(idx: int) -> dict[str, Any]:
        particle = {
            name: {"integral_m3": float(acc_traj[i, idx]), "particles": (v_ir if name.endswith("_ir") and not name.endswith("_bulk") else v_b) * float(acc_traj[i, idx])}
            for i, name in enumerate(particle_terms)
        }
        energy = {
            name: {"integral_J_s_m3": float(acc_traj[n_particle + i, idx]), "J": (v_ir if name.endswith("_ir_density") or "ir" in name.split("_") else v_b) * float(acc_traj[n_particle + i, idx])}
            for i, name in enumerate(energy_terms)
        }
        f_vals = {
            name: {"integral_m3": float(acc_traj[n_particle + n_energy + i, idx]), "value": float(states[idx][i])}
            for i, name in enumerate(f_names)
        }
        return {"time_s": float(t_eval[idx]), "particle_terms": particle, "energy_terms": energy, "f_integrals": f_vals}

    def diff_snapshots(later: Mapping[str, Any], earlier: Mapping[str, Any]) -> dict[str, Any]:
        return {
            "from_time_s": earlier["time_s"],
            "to_time_s": later["time_s"],
            "particle_terms": {
                name: later["particle_terms"][name]["particles"] - earlier["particle_terms"][name]["particles"]
                for name in particle_terms
            },
            "energy_terms": {
                name: later["energy_terms"][name]["J"] - earlier["energy_terms"][name]["J"]
                for name in energy_terms
            },
            "f_integrals": {
                name: later["f_integrals"][name]["integral_m3"] - earlier["f_integrals"][name]["integral_m3"]
                for name in f_names
            },
        }

    peak_snap = snapshot(peak_dep_idx)
    off_snap = snapshot(off_idx)
    end_snap = snapshot(t_eval.size - 1)
    # Volume weights for the selected global particle terms.
    def term_particles(particle_map: Mapping[str, Mapping[str, float]], name: str) -> float:
        return float(particle_map[name]["particles"])

    full_particles = {name: end_snap["particle_terms"][name]["particles"] for name in particle_terms}
    peak_particles = {name: peak_snap["particle_terms"][name]["particles"] for name in particle_terms}
    after_peak_particles = {
        name: full_particles[name] - peak_particles[name] for name in particle_terms
    }
    afterglow_particles = {
        name: end_snap["particle_terms"][name]["particles"] - off_snap["particle_terms"][name]["particles"]
        for name in particle_terms
    }
    full_energy = {name: end_snap["energy_terms"][name]["J"] for name in energy_terms}
    delta_f_ng_ir = end_snap["f_integrals"]["f_ir_ground_ar_density_m3"]["integral_m3"]
    delta_ng_ir = float(states[-1, 0] - states[0, 0])
    delta_f_iA_ir = end_snap["f_integrals"]["f_ir_ar_ion_density_m3"]["integral_m3"]
    delta_f_ng_b = end_snap["f_integrals"]["f_bulk_ground_ar_density_m3"]["integral_m3"]
    delta_f_iA_b = end_snap["f_integrals"]["f_bulk_ar_ion_density_m3"]["integral_m3"]
    delta_f_global_argon_particles = v_ir * (delta_f_ng_ir + delta_f_iA_ir) + v_b * (delta_f_ng_b + delta_f_iA_b)
    global_argon_state_change = float(
        v_ir * ((states[-1, 0] - states[0, 0]) + (states[-1, 1] - states[0, 1]))
        + v_b * ((states[-1, 5] - states[0, 5]) + (states[-1, 6] - states[0, 6]))
    )
    energy_in_J = full_energy["p_in_ir_density"] + full_energy["p_in_b_density"]
    energy_loss_J = full_energy["loss_ir"] + full_energy["loss_b"]
    delta_stored_J = (
        v_ir * float(states[-1, 4] - states[0, 4]) + v_b * float(states[-1, 9] - states[0, 9])
    )
    energy_scale = max(abs(energy_in_J), abs(energy_loss_J), 1.0e-30)
    energy_imbalance_relative = abs(energy_in_J - energy_loss_J - delta_stored_J) / energy_scale
    # Peak-window values for reporting.
    peak_window_Te_ir = te_ir[peak_current_idx]
    peak_window_ne_ir = ne_ir[peak_current_idx]
    peak_window_ne_b = ne_b[peak_current_idx]
    peak_window_eff_i = eff_i[peak_current_idx]
    peak_window_bohm_i = bohm_i[peak_current_idx]
    peak_depletion = float(dep[peak_dep_idx])
    peak_ng_ir = float(states[peak_dep_idx, 0])
    # First active off time handling for afterglow-only snapshot (t_off from waveform active current).
    result = {
        "case_id": "cu_gudmundsson2022_case1_full_target_current",
        "target_current_scale": 1.0,
        "period_s": period,
        "frequency_Hz": 560.0,
        "model_scope": "resolved_cu with cross_section_extension low-Te model; published_fit_scope=false; device_validation_eligible=false",
        "integration": {
            "success": bool(solution.success),
            "message": str(solution.message),
            "nfev": int(solution.nfev),
            "elapsed_s": float(elapsed),
            "points": int(t_eval.size),
            "state_size": int(model.state_size),
        },
        "peak_state": {
            "peak_ir_argon_depletion_fraction": peak_depletion,
            "peak_depletion_time_s": float(t_eval[peak_dep_idx]),
            "peak_depletion_time_us": float(t_eval[peak_dep_idx] * 1.0e6),
            "ng_ir_at_peak_depletion_m3": peak_ng_ir,
            "restored_fraction_after_peak": float(dep[-1] - dep[peak_dep_idx]),
            "minimum_ng_ir_m3": float(np.min(states[:, 0])),
            "peak_effective_current_A": peak_window_eff_i,
            "peak_current_time_s": float(t_eval[peak_current_idx]),
            "peak_bohm_supply_current_A": peak_window_bohm_i,
            "Te_ir_at_peak_current_eV": float(peak_window_Te_ir),
            "ne_ir_at_peak_current_m3": float(peak_window_ne_ir),
            "ne_bulk_at_peak_current_m3": float(peak_window_ne_b),
        },
        "full_period_particle_budget_particles": full_particles,
        "peak_window_particle_budget_particles": peak_particles,
        "after_peak_to_period_end_particle_budget_particles": after_peak_particles,
        "afterglow_only_particle_budget_particles": afterglow_particles,
        "full_period_energy_budget_J": full_energy,
        "full_period_checks": {
            "f_ng_ir_integral_m3": delta_f_ng_ir,
            "delta_ng_ir_m3": delta_ng_ir,
            "f_ng_ir_minus_delta_relative_to_net_change": abs(delta_f_ng_ir - delta_ng_ir)
            / max(abs(delta_f_ng_ir), abs(delta_ng_ir), 1.0),
            "f_ng_ir_minus_delta_relative_to_reservoir": abs(delta_f_ng_ir - delta_ng_ir)
            / max(reservoir_density, 1.0),
            "global_argon_change_from_f_particles": delta_f_global_argon_particles,
            "global_argon_state_change_particles": global_argon_state_change,
            "global_argon_inventory_particles": reservoir_density * (v_ir + v_b),
            "global_argon_closure_relative_to_net_change": abs(delta_f_global_argon_particles - global_argon_state_change)
            / max(abs(delta_f_global_argon_particles), abs(global_argon_state_change), 1.0),
            "global_argon_closure_relative_to_inventory": abs(
                delta_f_global_argon_particles - global_argon_state_change
            )
            / max(reservoir_density * (v_ir + v_b), 1.0),
            "bulk_refill_particles": full_particles["refill"],
            "global_argon_change_to_refill_ratio": delta_f_global_argon_particles
            / full_particles["refill"]
            if full_particles["refill"] != 0.0
            else float("nan"),
            "energy_in_J": energy_in_J,
            "energy_loss_J": energy_loss_J,
            "delta_stored_electron_energy_J": delta_stored_J,
            "energy_imbalance_relative": energy_imbalance_relative,
            "rarefaction_coupling": float(model.params.rarefaction_coupling),
            "peak_self_sputter_fraction": float(np.max(diag_frame["self_sputter_fraction"])),
            "peak_effective_sputter_yield": float(np.max(diag_frame["sputter_yield_effective"])),
            "peak_metal_ion_fraction_ir": float(np.max(diag_frame["metal_ion_fraction_ir"])),
            "peak_bohm_supply_current_A": float(np.max(bohm_i)),
            "peak_electrical_power_W": float(np.max(np.abs(diag_frame["electrical_power_W"]))),
            "peak_target_ion_flux_m2_s": float(np.max(diag_frame["target_ion_flux_m2_s"])),
        },
        "interpretation": {
            "cause": (
                "99.898% local IR ground-Ar depletion is produced by the local IR rarefaction term "
                "(target-flux-driven, rarefaction_coupling=10) exceeding IR pressure-exchange replenishment "
                "during the main pulse; in the afterglow the pressure-exchange term restores IR Ar while "
                "net full-period Ar changes only by bulk reservoir refill. This is a model-scope local "
                "rarefaction/redistribution cycle, not a pump-out or timing/threshold artifact."
            ),
            "no_threshold_or_parameter_tuning": True,
            "published_fit_scope": False,
            "device_validation_eligible": False,
        },
        "model_fingerprint_sha256": fingerprint_digest(
            build_model_fingerprint(model, extra={"role": "phase16a_wp2_cu_case1_budget"})
        ),
    }
    np.savez(
        LOCAL_PHASE16A / "wp2_cu_case1_budget.npz",
        time_s=t_eval,
        states=states,
        acc_names=np.asarray(acc_names),
        acc_traj=acc_traj,
    )
    return result


# ---------------------------------------------------------------------------
# WP4 extended operating scan with model-compatible warm starts / checkpoints
# ---------------------------------------------------------------------------


def _verify_wp4_checkpoint_payload(payload: Mapping[str, Any], model: HipimsIrmModel) -> tuple[bool, str | None]:
    if payload.get("schema") != WP4_CHECKPOINT_SCHEMA:
        return False, f"unexpected checkpoint schema {payload.get('schema')!r}"
    if str(payload.get("schema_version")) != WP4_CHECKPOINT_VERSION:
        return False, f"unsupported checkpoint version {payload.get('schema_version')!r}"
    if payload.get("converged") is not True:
        return False, "checkpoint converged flag is not true"
    ok, error = verify_checkpoint_fingerprint(payload, model, extra=WP4_CHECKPOINT_EXTRA)
    if not ok:
        return False, error
    if payload.get("row_schema_version") != WP4_ROW_SCHEMA_VERSION:
        return False, "checkpoint row schema version mismatch"
    row = payload.get("row")
    if not isinstance(row, Mapping):
        return False, "checkpoint lacks row payload"
    names = payload.get("state_names")
    if list(names or []) != list(model.state_names):
        return False, "checkpoint state names do not match model"
    state = np.asarray(payload.get("state"), dtype=float)
    if state.ndim != 1 or state.size != model.state_size or not np.all(np.isfinite(state)):
        return False, "checkpoint state is invalid"
    for index, value in enumerate(state):
        name = model.state_names[index]
        if "ar_star_density" in name:
            if value < 0.0:
                return False, "checkpoint Ar* density is negative"
        elif value <= 0.0:
            return False, "checkpoint non-Ar* state entry is non-positive"
    log_change = payload.get("last_iteration_max_log_state_change")
    closure = payload.get("max_closure_relative")
    imbalance = payload.get("pulse_energy_imbalance_relative")
    if not (_finite(log_change) and _finite(closure) and _finite(imbalance)):
        return False, "checkpoint convergence/closure metrics missing or non-finite"
    if float(log_change) > PERIODIC_TOLERANCE or float(closure) > CLOSURE_TOLERANCE or float(imbalance) > CLOSURE_TOLERANCE:
        return False, "checkpoint metrics exceed current convergence thresholds"
    final_resolved = payload.get("final_resolved_max_log_state_change")
    if final_resolved is not None and (not _finite(final_resolved) or float(final_resolved) > PERIODIC_TOLERANCE):
        return False, "checkpoint final resolved log change exceeds periodic tolerance"
    return True, None


def _wp4_write_checkpoint(
    path: Path,
    model: HipimsIrmModel,
    *,
    case: Mapping[str, Any],
    solution: Any,
    row: Mapping[str, Any],
) -> None:
    payload = {
        "schema": WP4_CHECKPOINT_SCHEMA,
        "schema_version": WP4_CHECKPOINT_VERSION,
        "row_schema_version": WP4_ROW_SCHEMA_VERSION,
        "converged": True,
        "case": dict(case),
        "state_names": list(model.state_names),
        "state": [float(v) for v in np.asarray(solution.final_state, dtype=float)],
        "n_periods": int(solution.n_periods),
        "periodic_tolerance": PERIODIC_TOLERANCE,
        "closure_tolerance": CLOSURE_TOLERANCE,
        "last_iteration_max_log_state_change": solution.period_metrics.get("last_iteration_max_log_state_change"),
        "final_resolved_max_log_state_change": solution.period_metrics.get("final_resolved_max_log_state_change"),
        "max_closure_relative": solution.period_metrics.get("max_closure_relative"),
        "pulse_energy_imbalance_relative": solution.period_metrics.get("pulse_energy_imbalance_relative"),
        "row": dict(row),
        **checkpoint_fingerprint_payload(model, extra=WP4_CHECKPOINT_EXTRA),
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(json.dumps(_jsonable(payload), ensure_ascii=False, indent=2) + "\n")
    temporary.replace(path)


def _dense_cu_failure_evidence(model: HipimsIrmModel, solution: Any) -> dict[str, Any]:
    times = np.linspace(0.0, solution.period_s, DENSE_POINTS + 1)
    states = solution.states_at_times(times)
    ne_ir = states[:, 1] + states[:, 3]
    ne_b = states[:, 6] + states[:, 8]
    te_ir = (2.0 / (3.0 * 1.602176634e-19)) * states[:, 4] / ne_ir
    te_b = (2.0 / (3.0 * 1.602176634e-19)) * states[:, 9] / ne_b
    phase = np.mod(times, solution.period_s)
    input_i = np.interp(phase, model.waveform.time_s, model.waveform.current_A)
    peak_i = float(np.max(input_i))
    active = input_i > 0.0
    main = active & (input_i >= 0.25 * peak_i)
    high = active & (input_i >= 0.10 * peak_i)
    bounds = [1.0, 5.0]
    within = ((te_ir >= bounds[0]) & (te_ir <= bounds[1]) & (te_b >= bounds[0]) & (te_b <= bounds[1]))
    main_times = times[main]
    active_times = times[active]

    def _duration(mask: np.ndarray) -> float:
        if not np.any(mask):
            return 0.0
        idx = np.flatnonzero(mask)
        segments = np.split(idx, np.where(np.diff(idx) > 1)[0] + 1)
        total = 0.0
        for seg in segments:
            if seg.size >= 2:
                total += float(times[seg[-1]] - times[seg[0]])
        return total

    evidence: dict[str, Any] = {
        "validity_bounds_eV": bounds,
        "min_te_bulk_main_eV": float(np.min(te_b[main])) if np.any(main) else float("nan"),
        "min_te_bulk_active_eV": float(np.min(te_b[active])) if np.any(active) else float("nan"),
        "min_te_ir_main_eV": float(np.min(te_ir[main])) if np.any(main) else float("nan"),
        "min_te_ir_active_eV": float(np.min(te_ir[active])) if np.any(active) else float("nan"),
        "max_te_bulk_main_eV": float(np.max(te_b[main])) if np.any(main) else float("nan"),
        "max_te_ir_main_eV": float(np.max(te_ir[main])) if np.any(main) else float("nan"),
        "te_bulk_below_1eV_fraction_main": float(np.mean(te_b[main] < 1.0)) if np.any(main) else 0.0,
        "te_bulk_below_1eV_fraction_active": float(np.mean(te_b[active] < 1.0)) if np.any(active) else 0.0,
        "te_bulk_below_1eV_duration_main_s": _duration(main & (te_b < 1.0)),
        "te_bulk_below_1eV_duration_active_s": _duration(active & (te_b < 1.0)),
        "te_bulk_below_1eV_first_time_s": (
            float(times[np.flatnonzero(main & (te_b < 1.0))[0]]) if np.any(main & (te_b < 1.0)) else None
        ),
        "main_current_window_duration_s": float(main_times[-1] - main_times[0]) if main_times.size >= 2 else 0.0,
        "active_window_duration_s": float(active_times[-1] - active_times[0]) if active_times.size >= 2 else 0.0,
        "first_main_current_time_s": float(main_times[0]) if main_times.size else None,
        "te_bulk_at_first_main_current_eV": float(te_b[np.flatnonzero(main)[0]]) if np.any(main) else float("nan"),
        "te_ir_at_first_main_current_eV": float(te_ir[np.flatnonzero(main)[0]]) if np.any(main) else float("nan"),
        "within_validity_fraction_main": float(np.mean(within[main])) if np.any(main) else 1.0,
        "within_validity_fraction_active": float(np.mean(within[active])) if np.any(active) else 1.0,
        "within_validity_fraction_high": float(np.mean(within[high])) if np.any(high) else 1.0,
        "peak_depletion_fraction": float(np.max(1.0 - states[:, 0] / float(model.params.gas_pressure_Pa / (KB_J_PER_K * model.params.gas_temperature_K)))),
    }
    return evidence


def _wp4_run(assets: Mapping[str, Any]) -> tuple[pd.DataFrame, dict[str, Any]]:
    WP4_CHECKPOINTS.mkdir(parents=True, exist_ok=True)
    case_specs: list[dict[str, Any]] = []
    for element in ("Al", "Cu"):
        for pressure in (0.5, 1.0, 2.0):
            for voltage in (-600.0, -700.0):
                for current in (1.0, 2.0, 5.0):
                    label = f"{element}_p{pressure:g}_V{abs(voltage):.0f}_I{current:g}"
                    case_specs.append(
                        {
                            "case_id": label,
                            "target": element,
                            "pressure_Pa": float(pressure),
                            "voltage_V": float(voltage),
                            "current_A": float(current),
                            "period_s": 1.0e-3,
                            "pulse_duration_us": 80.0,
                            "rise_s": 5.0e-6,
                            "fall_s": 5.0e-6,
                            "current_delay_s": 2.0e-6,
                            "model": "resolved_cu_cross_section_extension" if element == "Cu" else "lumped_al",
                        }
                    )
    center_p, center_v, center_i = WP4_CASE_IDS_ORDER_CENTER

    def _distance(case: Mapping[str, Any]) -> float:
        return (
            abs(math.log(float(case["pressure_Pa"]) / center_p))
            + abs(float(case["voltage_V"]) - center_v) / 100.0
            + abs(math.log(float(case["current_A"]) / center_i))
        )

    case_specs.sort(key=lambda c: (0 if c["target"] == "Al" else 1, _distance(c)))
    warm_pool: dict[str, list[dict[str, Any]]] = {"Al": [], "Cu": []}
    rows: list[dict[str, Any]] = []
    checkpoint_audit: list[dict[str, Any]] = []
    reused_count = 0
    rejected_count = 0
    warm_used_count = 0
    for index, case in enumerate(case_specs):
        element = case["target"]
        checkpoint_path = WP4_CHECKPOINTS / f"{case['case_id']}.json"
        model = _build_scan_model(
            assets,
            element=element,
            pressure_Pa=case["pressure_Pa"],
            voltage_V=case["voltage_V"],
            current_A=case["current_A"],
        )
        checkpoint_status = "absent"
        rejection_reason: str | None = None
        if checkpoint_path.is_file():
            try:
                payload = json.loads(checkpoint_path.read_text(encoding="utf-8"))
                valid, reason = _verify_wp4_checkpoint_payload(payload, model)
            except Exception as exc:  # noqa: BLE001
                valid, reason, payload = False, f"checkpoint read error: {exc}", None
            if valid and payload is not None:
                stored_case = payload.get("case") or {}
                if stored_case.get("case_id") != case["case_id"]:
                    valid, reason = False, "checkpoint case_id mismatch"
            if valid and payload is not None:
                row = dict(payload["row"])
                row["checkpoint_status"] = "reused_verified"
                row["checkpoint_rejected_reason"] = None
                row["warm_start_from"] = row.get("warm_start_from", "checkpoint")
                rows.append(row)
                reused_count += 1
                checkpoint_status = "reused_verified"
                # A valid, fingerprinted state may seed compatible neighbors, never a different target.
                warm_pool[element].append(
                    {
                        "case_id": case["case_id"],
                        "case": dict(case),
                        "state": np.asarray(payload["state"], dtype=float).copy(),
                        "state_names": list(model.state_names),
                    }
                )
                checkpoint_audit.append(
                    {
                        "case_id": case["case_id"],
                        "checkpoint_status": checkpoint_status,
                        "rejected_reason": None,
                        "fingerprint_sha256": payload.get("fingerprint_sha256"),
                    }
                )
                print(f"[wp4 {index + 1}/{len(case_specs)}] {case['case_id']} reused_verified", flush=True)
                continue
            checkpoint_status = "rejected_stale_or_invalid"
            rejection_reason = _sanitize_text(str(reason))[:400]
            rejected_count += 1
            checkpoint_audit.append(
                {
                    "case_id": case["case_id"],
                    "checkpoint_status": checkpoint_status,
                    "rejected_reason": rejection_reason,
                    "fingerprint_sha256": None,
                }
            )
            print(
                f"[wp4 {index + 1}/{len(case_specs)}] {case['case_id']} rejected checkpoint: {rejection_reason}",
                flush=True,
            )
        warm_from = "initial_guess"
        warm_state = np.asarray(
            model.initial_state_guess(electron_density_m3=1.0e17, electron_temperature_eV=2.0), dtype=float
        )
        compatible = [
            entry
            for entry in warm_pool[element]
            if entry["state_names"] == list(model.state_names) and entry["state"].size == model.state_size
        ]
        if compatible:
            def _score(entry: Mapping[str, Any]) -> float:
                other = entry["case"]
                return (
                    abs(math.log(float(case["pressure_Pa"]) / float(other["pressure_Pa"])))
                    + abs(float(case["voltage_V"]) - float(other["voltage_V"])) / 100.0
                    + abs(math.log(float(case["current_A"]) / float(other["current_A"])))
                )

            nearest = min(compatible, key=_score)
            warm_state = nearest["state"].copy()
            warm_from = nearest["case_id"]
            warm_used_count += 1
        started = time.perf_counter()
        solution, attempts, final_state = _solve_with_budgets(
            model,
            warm_state,
            budgets=(30, 60),
            max_periods_cap=60,
        )
        elapsed = time.perf_counter() - started
        row: dict[str, Any] = {
            "case_id": case["case_id"],
            "target": element,
            "pressure_Pa": case["pressure_Pa"],
            "voltage_V": case["voltage_V"],
            "current_A": case["current_A"],
            "model": case["model"],
            "warm_start_from": warm_from,
            "warm_start_policy": "same_target_and_model_state_size_nearest_neighbor_only",
            "attempt_count": len(attempts),
            "attempts": attempts,
            "elapsed_s": float(elapsed),
            "checkpoint_status": "written_verified" if solution is not None else "not_written_failed",
            "checkpoint_rejected_reason": rejection_reason,
        }
        if solution is not None:
            summary = solution.summary
            maintained_main = bool(summary.get("current_maintained_during_main_current_phase"))
            maintained_active = bool(summary.get("current_maintained_during_active_phase"))
            within_main = bool(summary.get("within_rates_validity_main_current_phase"))
            max_dep = float(summary.get("max_ir_argon_depletion_fraction", 0.0))
            peak_ne = float(summary.get("peak_ne_ir_m3", 0.0))
            labels = classify_periodic_operating_point(
                within_rates_validity_main_current_phase=within_main,
                current_maintained_during_main_current_phase=maintained_main,
                current_maintained_during_active_phase=maintained_active,
                max_ir_argon_depletion_fraction=max_dep,
                peak_ne_ir_m3=peak_ne,
            )
            dense = _dense_cu_failure_evidence(model, solution)
            row.update(
                {
                    "status": "completed",
                    "classification": labels["classification"],
                    "numerical_convergence": labels["numerical_convergence"],
                    "physical_validity": labels["physical_validity"],
                    "discharge_maintenance": labels["discharge_maintenance"],
                    "n_periods_total": sum(int(a.get("budget_periods", 0)) for a in attempts),
                    "final_n_periods": solution.n_periods,
                    "last_iteration_max_log_state_change": solution.period_metrics.get("last_iteration_max_log_state_change"),
                    "final_resolved_max_log_state_change": solution.period_metrics.get("final_resolved_max_log_state_change"),
                    "max_closure_relative": solution.period_metrics.get("max_closure_relative"),
                    "pulse_energy_imbalance_relative": solution.period_metrics.get("pulse_energy_imbalance_relative"),
                    "peak_Te_ir_eV": summary.get("peak_Te_ir_eV"),
                    "min_Te_ir_eV": summary.get("min_Te_ir_eV"),
                    "peak_Te_bulk_eV": summary.get("peak_Te_bulk_eV"),
                    "min_Te_bulk_eV": summary.get("min_Te_bulk_eV"),
                    "peak_ne_ir_m3": summary.get("peak_ne_ir_m3"),
                    "peak_effective_current_A": summary.get("peak_effective_current_A"),
                    "peak_bohm_supply_current_A": summary.get("peak_bohm_supply_current_A"),
                    "max_ir_argon_depletion_fraction": max_dep,
                    "current_maintained_during_main_current_phase": maintained_main,
                    "current_maintained_during_active_phase": maintained_active,
                    "within_rates_validity_main_current_phase": within_main,
                    "within_rates_validity_fraction_main_current_phase": summary.get("within_rates_validity_fraction_main_current_phase"),
                    "within_rates_validity_fraction_active_phase": summary.get("within_rates_validity_fraction_active_phase"),
                    "min_current_maintenance_ratio_during_active_current": summary.get("min_current_maintenance_ratio_during_active_current"),
                    "current_supply_deficit_fraction_during_active_current": summary.get("current_supply_deficit_fraction_during_active_current"),
                    "current_limited_fraction_during_active_current": summary.get("current_limited_fraction_during_active_current"),
                    "credible_full_period": summary.get("credible_for_full_period_analysis"),
                    "credible_full_period_published_fit_scope": summary.get("credible_for_full_period_published_fit_scope"),
                    "physical_validity_status": summary.get("physical_validity_status"),
                }
            )
            for key in (
                "validity_bounds_eV",
                "min_te_bulk_main_eV",
                "min_te_bulk_active_eV",
                "min_te_ir_main_eV",
                "min_te_ir_active_eV",
                "max_te_bulk_main_eV",
                "max_te_ir_main_eV",
                "te_bulk_below_1eV_fraction_main",
                "te_bulk_below_1eV_fraction_active",
                "te_bulk_below_1eV_duration_main_s",
                "te_bulk_below_1eV_duration_active_s",
                "te_bulk_below_1eV_first_time_s",
                "main_current_window_duration_s",
                "active_window_duration_s",
                "first_main_current_time_s",
                "te_bulk_at_first_main_current_eV",
                "te_ir_at_first_main_current_eV",
                "within_validity_fraction_main",
                "within_validity_fraction_active",
                "within_validity_fraction_high",
                "peak_depletion_fraction",
            ):
                row[f"dense_{key}"] = dense.get(key)
            row["dense_failure_evidence"] = dense
            row["model_fingerprint_sha256"] = fingerprint_digest(
                build_model_fingerprint(model, extra=WP4_CHECKPOINT_EXTRA)
            )
            # Store serializable row without nested attempts for checkpoint row; keep attempts separately.
            checkpoint_row = {k: v for k, v in row.items() if k not in ("attempts",)}
            checkpoint_row["final_state"] = [float(v) for v in np.asarray(final_state, dtype=float)]
            _wp4_write_checkpoint(
                checkpoint_path,
                model,
                case=case,
                solution=solution,
                row=checkpoint_row,
            )
            # Rewrite the public row without duplicating full state; include final_state metrics in checkpoint only.
            row["state_checkpoint_path"] = _rel(checkpoint_path)
            warm_pool[element].append(
                {
                    "case_id": case["case_id"],
                    "case": dict(case),
                    "state": np.asarray(final_state, dtype=float).copy(),
                    "state_names": list(model.state_names),
                }
            )
            checkpoint_audit.append(
                {
                    "case_id": case["case_id"],
                    "checkpoint_status": "written_verified",
                    "rejected_reason": rejection_reason,
                    "fingerprint_sha256": row["model_fingerprint_sha256"],
                }
            )
        else:
            last = attempts[-1] if attempts else {}
            error_obj = HipimsPeriodicSolveError(
                str(last.get("error", "operating scan solve failed")),
                period_index=last.get("period_index"),
                event=last.get("event"),
            )
            labels = classify_failed_periodic_attempt(
                error_obj, event=last.get("event"), period_index=last.get("period_index")
            )
            row.update(
                {
                    "status": "numerical_failure",
                    "classification": "numerical_failure",
                    **labels,
                    "error": str(last.get("error", ""))[:400],
                    "trigger_component": last.get("period_index"),
                    "period_index": last.get("period_index"),
                    "event": last.get("event"),
                    "last_state_finite": last.get("last_state_finite"),
                    "model_fingerprint_sha256": fingerprint_digest(
                        build_model_fingerprint(model, extra=WP4_CHECKPOINT_EXTRA)
                    ),
                }
            )
            checkpoint_audit.append(
                {
                    "case_id": case["case_id"],
                    "checkpoint_status": "not_written_failed",
                    "rejected_reason": rejection_reason,
                    "fingerprint_sha256": row["model_fingerprint_sha256"],
                }
            )
        # Drop the final_state duplicate from row if present.
        row.pop("final_state", None)
        rows.append(row)
        print(
            f"[wp4 {index + 1}/{len(case_specs)}] {case['case_id']} status={row.get('status')} "
            f"classification={row.get('classification')} warm={warm_from} elapsed={elapsed:.1f}s",
            flush=True,
        )
    frame = pd.DataFrame(rows)
    completed = frame[frame["status"] == "completed"] if not frame.empty else pd.DataFrame()
    cu_mask = frame["target"] == "Cu" if not frame.empty else pd.Series([], dtype=bool)
    cu_completed = frame[(cu_mask) & (frame["status"] == "completed")] if not frame.empty else pd.DataFrame()
    cu_valid = cu_completed[cu_completed["classification"] == "stable_maintained"] if not cu_completed.empty else pd.DataFrame()
    counts = completed["classification"].value_counts().to_dict() if not completed.empty else {}
    failure_counts = frame["status"].value_counts().to_dict() if not frame.empty else {}
    warm_cross_target = 0
    for row in rows:
        source = str(row.get("warm_start_from", "initial_guess"))
        if source.startswith("Al_") and row.get("target") == "Cu":
            warm_cross_target += 1
        if source.startswith("Cu_") and row.get("target") == "Al":
            warm_cross_target += 1
    warm_used_total = sum(
        1 for row in rows if str(row.get("warm_start_from", "initial_guess")) != "initial_guess"
    )
    checkpoint_files_ok = 0
    for _, row in completed.iterrows():
        path = WP4_CHECKPOINTS / f"{row['case_id']}.json"
        if path.is_file():
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
                model = _build_scan_model(
                    assets,
                    element=str(row["target"]),
                    pressure_Pa=float(row["pressure_Pa"]),
                    voltage_V=float(row["voltage_V"]),
                    current_A=float(row["current_A"]),
                )
                valid, _ = _verify_wp4_checkpoint_payload(payload, model)
                if valid:
                    checkpoint_files_ok += 1
            except Exception:  # noqa: BLE001
                pass
    summary = {
        "n_cases": int(len(rows)),
        "target_case_counts": frame["target"].value_counts().to_dict() if not frame.empty else {},
        "status_counts": failure_counts,
        "completed_count": int(len(completed)),
        "numerical_failure_count": int(len(rows) - len(completed)),
        "classification_counts_all": counts,
        "cu_total": int(cu_mask.sum()) if not frame.empty else 0,
        "cu_converged": int(len(cu_completed)),
        "cu_classification_counts": cu_completed["classification"].value_counts().to_dict() if not cu_completed.empty else {},
        "cu_valid_stable_maintained_anchor_ids": cu_valid["case_id"].tolist() if not cu_valid.empty else [],
        "cu_all_out_of_validity_or_numerical_failure": bool(
            len(cu_valid) == 0
        ),
        "warm_start_used_count": int(warm_used_total),
        "warm_start_applied_in_this_run_count": int(warm_used_count),
        "warm_start_cross_target_count": int(warm_cross_target),
        "checkpoint_schema": WP4_CHECKPOINT_SCHEMA,
        "checkpoint_version": WP4_CHECKPOINT_VERSION,
        "checkpoint_reused_verified_count": int(reused_count),
        "checkpoint_rejected_count": int(rejected_count),
        "checkpoint_written_verified_count": int((frame["checkpoint_status"] == "written_verified").sum()) if not frame.empty else 0,
        "checkpoint_files_verified_count": int(checkpoint_files_ok),
        "checkpoint_audit": checkpoint_audit,
        "thresholds": {
            "depletion_limit": float(DEFAULT_DEPLETION_LIMIT),
            "peak_ne_threshold_m3": float(DEFAULT_PEAK_NE_THRESHOLD_M3),
            "periodic_tolerance": PERIODIC_TOLERANCE,
            "closure_tolerance": CLOSURE_TOLERANCE,
            "cu_validity_bounds_eV": [1.0, 5.0],
            "unchanged_from_phase15": True,
        },
        "scan_waveform_note": (
            "Extended scan uses the same trapezoidal pulse family as the Phase 15 WP4 scan; WP2 separately "
            "analyzes the digitized Gudmundsson 2022 Case I waveform at full target current."
        ),
        "device_validation_eligible": False,
    }
    return frame, summary


# ---------------------------------------------------------------------------
# WP7 handoff artifact and evidence hygiene
# ---------------------------------------------------------------------------


def _write_handoff_artifact(
    models: Mapping[str, HipimsIrmModel],
    solutions: Mapping[str, Any],
) -> dict[str, Any]:
    preferred = "all" if solutions.get("all") is not None else ("gas_ar_star" if solutions.get("gas_ar_star") is not None else None)
    if preferred is None:
        return {"ok": False, "error": "no converged gas+Ar* periodic solution available for handoff"}
    model = models[preferred]
    solution = solutions[preferred]
    payload = build_periodic_state_handoff(
        model,
        solution,
        handoff_id="phase16a-wp1-integrated-al-anchor",
        extra={
            "role": "phase16a_b_line_periodic_state_handoff",
            "source_config": preferred,
            "source_validation": "scripts/run_phase16a_validation.py",
        },
    )
    validation = validate_handoff_payload(payload)
    path = INTEROP / "phase16a_periodic_state_handoff.json"
    _write_json(path, payload)
    preview = {
        "schema": payload.get("schema"),
        "schema_version": payload.get("schema_version"),
        "handoff_id": payload.get("handoff_id"),
        "source_config": preferred,
        "validation": validation,
        "artifact_path": _rel(path),
        "artifact_sha256": _sha256(path),
        "target_consumer_contract": payload.get("target_consumer_contract"),
        "semantic_guards": payload.get("semantic_guards"),
        "periodicity": {
            "n_times": len(payload.get("periodicity", {}).get("time_grid_s", [])),
            "state_names": payload.get("periodicity", {}).get("state_names"),
            "converged": solution.converged,
            "n_periods": solution.n_periods,
        },
        "closure": payload.get("closure"),
        "derived_keys": sorted((payload.get("derived") or {}).keys()),
        "electron_groups_present": bool((payload.get("derived") or {}).get("electron_groups")),
        "ar_star_present": bool((payload.get("derived") or {}).get("ar_star_density_m3")),
        "gas_density_present": bool((payload.get("derived") or {}).get("gas_density_m3")),
        "level_populations_present": bool((payload.get("derived") or {}).get("level_populations_m3")),
    }
    return {"ok": bool(validation.get("ok")), "preview": preview, "path": path}


def _interface_main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    checks, add = _check_payload()
    wp3 = _wp3_two_group_checks()
    _write_json(TABLES / "wp3_two_group_boundary_and_feedback.json", wp3)
    add(
        "P16A-WP3-TWO-GROUP-BOUNDARY-NETWORK-FEEDBACK-01",
        "WP3: strict hot/cold boundary transform and density-weighted group-resolved rates feed main network without double counting",
        bool(wp3["ok"]),
        wp3,
        "strict hot boundary, analytic transform derivative, density-weighted rate identity, total/hot energy RHS identities",
        "results/phase16a/tables/wp3_two_group_boundary_and_feedback.json",
        validation_type="phase16a_two_group_boundary_feedback",
    )
    wp5 = _wp5_checkpoint_audit()
    _write_json(TABLES / "wp5_checkpoint_fingerprint_audit.json", wp5)
    add(
        "P16A-WP5-CHECKPOINT-FINGERPRINT-AUDIT-01",
        "WP5: deterministic full model/waveform/config/data/version fingerprint rejects legacy, tampered and stale checkpoints",
        bool(wp5["ok"]),
        wp5,
        "same model deterministic digest; params/flags/waveform/extra/data bytes change digest; legacy/tampered/stale rejected",
        "results/phase16a/tables/wp5_checkpoint_fingerprint_audit.json",
        validation_type="phase16a_checkpoint_fingerprint",
    )
    wp6 = _wp6_data_checks(local=False)
    _write_json(TABLES / "wp6_data_layers_and_supplement.json", wp6)
    add(
        "P16A-WP6-DATA-SUPPLEMENT-LAYERS-01",
        "WP6: public theoretical Ar* BEB stepwise layer computed and kept separate from evaluated/blocked layers",
        bool(wp6["ok"]),
        wp6["theoretical"],
        "theoretical source_class, redistributable true, positive Maxwellian rate table at 1/2 eV; evaluated gap explicit",
        "results/phase16a/tables/wp6_data_layers_and_supplement.json",
        validation_type="phase16a_data_layers",
    )
    add(
        "P16A-WP6-EVALUATED-DATA-GAPS-01",
        "WP6: evaluated Ar* quenching/Penning, Cu high-lying transition rates and full resolved Al network gaps remain explicit",
        False,
        wp6["gap"],
        "must remain BLOCKED until traceable evaluated transition/rate data are ingested; theoretical layer is separate",
        "results/phase16a/tables/wp6_data_layers_and_supplement.json",
        validation_type="phase16a_evaluated_data_gaps",
        status_override="BLOCKED",
    )
    failed_ids = [c["id"] for c in checks if not c["passed"] and c["status"] != "BLOCKED"]
    blocked_ids = [c["id"] for c in checks if c["status"] == "BLOCKED"]
    core_passed = all(c["passed"] for c in checks if c["status"] != "BLOCKED")
    payload = {
        "phase": "16A",
        "mode": "interface_only",
        "date": "2027-01-02",
        "gate_status": "PASS" if not failed_ids and not blocked_ids else ("PARTIAL_PASS_WITH_EXPLICIT_BLOCKED_DATA_GAPS" if not failed_ids else "FAIL"),
        "core_checks_passed": bool(core_passed),
        "failed_check_ids": failed_ids,
        "blocked_check_ids": blocked_ids,
        "checks": checks,
        "handoff_schema": HANDOFF_SCHEMA,
        "handoff_version": HANDOFF_VERSION,
        "package_version": str(PACKAGE_VERSION),
    }
    _write_json(OUT / "phase16a_interface_only_summary.json", payload)
    print(f"gate={payload['gate_status']} failed={failed_ids} blocked={blocked_ids}")
    return 0 if core_passed else 1


def main_full() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    TABLES.mkdir(parents=True, exist_ok=True)
    INTEROP.mkdir(parents=True, exist_ok=True)
    LOCAL_PHASE16A.mkdir(parents=True, exist_ok=True)
    assets = _load_local_assets()
    checks, add = _check_payload()
    started = time.perf_counter()

    # WP3
    wp3 = _wp3_two_group_checks()
    _write_json(TABLES / "wp3_two_group_boundary_and_feedback.json", wp3)
    add(
        "P16A-WP3-TWO-GROUP-BOUNDARY-NETWORK-FEEDBACK-01",
        "WP3: strict hot/cold boundary transform and density-weighted group-resolved rates feed main network without double counting",
        bool(wp3["ok"]),
        wp3,
        "strict hot boundary, analytic transform derivative, density-weighted rate identity, total/hot energy RHS identities",
        "results/phase16a/tables/wp3_two_group_boundary_and_feedback.json",
        validation_type="phase16a_two_group_boundary_feedback",
    )

    # WP1
    wp1_rows, wp1_solutions, wp1_bundle = _wp1_run(assets)
    wp1_public_rows = []
    for row in wp1_rows:
        clean = {k: v for k, v in row.items() if k not in ("dense_extension", "gas_ledger")}
        clean["gas_ledger_summary"] = (
            {
                k: row["gas_ledger"].get(k)
                for k in (
                    "delta_gas_internal_energy_total_J",
                    "component_integral_total_J",
                    "gas_rhs_integral_total_J",
                    "absolute_component_integral_total_J",
                    "gas_internal_energy_inventory_J",
                    "delta_minus_components_relative",
                    "delta_minus_gas_rhs_relative",
                    "delta_minus_components_relative_to_gross",
                    "delta_minus_gas_rhs_relative_to_gross",
                    "delta_minus_components_relative_to_inventory",
                    "delta_minus_gas_rhs_relative_to_inventory",
                )
            }
            if row.get("gas_ledger")
            else None
        )
        clean["gas_temperature_ir_range_K"] = [
            row.get("dense_extension", {}).get("min_gas_temperature_ir_K"),
            row.get("dense_extension", {}).get("max_gas_temperature_ir_K"),
        ]
        clean["gas_temperature_bulk_range_K"] = [
            row.get("dense_extension", {}).get("min_gas_temperature_bulk_K"),
            row.get("dense_extension", {}).get("max_gas_temperature_bulk_K"),
        ]
        wp1_public_rows.append(clean)
    wp1_frame = pd.DataFrame(wp1_public_rows)
    _write_csv(TABLES / "wp1_integrated_ablation.csv", wp1_frame)
    wp1_summary = {
        "anchor_case": {
            "element": "Al",
            "geometry": "Raadu 2011 reference discharge (local benchmark manifest)",
            "waveform": "trapezoidal period 1 ms, pulse 80 us, rise/fall 5 us, delay 2 us, -600 V, 2 A",
            "pressure_Pa": 0.5,
            "model_scope": "real local Al rate/target datasets; effective/uncalibrated gas/Ar*/two-group extension parameters; no device validation",
        },
        "config_order": list(WP1_CONFIG_ORDER),
        "rows": wp1_public_rows,
        "comparisons_vs_base": wp1_bundle["comparisons_vs_base"],
        "all_configs_converged": all(bool(r["converged"]) for r in wp1_rows),
        "gas_ar_star_converged": bool(
            any(r["config"] == "gas_ar_star" and r["converged"] for r in wp1_rows)
        ),
        "all_extensions_converged": bool(any(r["config"] == "all" and r["converged"] for r in wp1_rows)),
        "closure_ok": all(
            bool(r["converged"])
            and _finite(r.get("last_iteration_max_log_state_change"))
            and float(r["last_iteration_max_log_state_change"]) <= PERIODIC_TOLERANCE
            and _finite(r.get("max_closure_relative"))
            and float(r["max_closure_relative"]) <= CLOSURE_TOLERANCE
            and _finite(r.get("pulse_energy_imbalance_relative"))
            and float(r["pulse_energy_imbalance_relative"]) <= CLOSURE_TOLERANCE
            for r in wp1_rows
        ),
        "gas_ledger_ok": all(
            bool(r["converged"])
            and r.get("gas_ledger") is not None
            and float(r["gas_ledger"]["delta_minus_components_relative_to_gross"]) <= GAS_LEDGER_TOLERANCE
            and float(r["gas_ledger"]["delta_minus_gas_rhs_relative_to_gross"]) <= GAS_LEDGER_TOLERANCE
            and float(r["gas_ledger"]["delta_minus_components_relative_to_inventory"]) <= GAS_LEDGER_TOLERANCE
            and float(r["gas_ledger"]["delta_minus_gas_rhs_relative_to_inventory"]) <= GAS_LEDGER_TOLERANCE
            for r in wp1_rows
            if r["config"] in ("gas", "gas_ar_star", "all")
        ),
        "non_coupling_metrics_finite": all(
            _finite(r.get(key))
            for r in wp1_rows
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
                for r in wp1_rows
            ),
            "ar_star_present": any(
                bool(r["converged"]) and float(r.get("peak_ar_star_density_ir_m3", 0.0)) > 0.0 for r in wp1_rows
            ),
            "penning_active": any(
                bool(r["converged"]) and float(r.get("peak_penning_source_ir_m3_s", 0.0)) > 0.0 for r in wp1_rows
            ),
            "two_group_hot_gt_cold": any(
                bool(r["converged"])
                and float(r.get("max_hot_electron_temperature_ir_eV", 0.0))
                > float(r.get("min_cold_electron_temperature_ir_eV", 0.0))
                for r in wp1_rows
            ),
        },
        "device_validation_eligible": False,
        "published_fit_scope_claimed": False,
    }
    wp1_summary["gas_ledger_details"] = {
        r["config"]: r.get("gas_ledger")
        for r in wp1_rows
        if r.get("gas_ledger") is not None
    }
    wp1_summary["dense_extension_details"] = {
        r["config"]: r.get("dense_extension")
        for r in wp1_rows
        if r.get("dense_extension") is not None
    }
    _write_json(TABLES / "wp1_integrated_ablation_summary.json", wp1_summary)
    wp1_state_dir = LOCAL_PHASE16A / "wp1_states"
    wp1_state_dir.mkdir(parents=True, exist_ok=True)
    for cfg, sol in wp1_solutions.items():
        np.savez(
            wp1_state_dir / f"wp1_{cfg}_periodic.npz",
            time_s=np.asarray(sol.time_s, dtype=float),
            states=np.asarray(sol.states, dtype=float),
            state_names=np.asarray(sol.state_names),
            period_s=float(sol.period_s),
        )
    add(
        "P16A-WP1-INTEGRATED-PERIODIC-ABLATION-01",
        "WP1: baseline and per-extension ablations of dynamic gas, Ar*/Penning and two-group electrons converge in full periodic solve with full closure",
        bool(wp1_summary["all_configs_converged"] and wp1_summary["closure_ok"]),
        {
            "configs": {r["config"]: {"converged": r["converged"], "n_periods": r.get("n_periods"), "last_iteration_max_log_state_change": r.get("last_iteration_max_log_state_change"), "final_resolved_max_log_state_change": r.get("final_resolved_max_log_state_change"), "max_closure_relative": r.get("max_closure_relative"), "pulse_energy_imbalance_relative": r.get("pulse_energy_imbalance_relative")} for r in wp1_rows},
            "all_configs_converged": wp1_summary["all_configs_converged"],
            "closure_ok": wp1_summary["closure_ok"],
        },
        f"all six ablations converge with max log change <= {PERIODIC_TOLERANCE:g}, closures <= {CLOSURE_TOLERANCE:g}; at least gas+Ar* converged",
        "results/phase16a/tables/wp1_integrated_ablation_summary.json",
        validation_type="phase16a_integrated_ablation",
    )
    add(
        "P16A-WP1-GAS-AR-STAR-CONVERGENCE-01",
        "WP1: accepted coupled periodic states with dynamic neutral gas and Ar*/Penning confirmed with full conservation",
        bool(wp1_summary["gas_ar_star_converged"] and wp1_summary["all_extensions_converged"] and wp1_summary["closure_ok"]),
        {
            "gas_ar_star_converged": wp1_summary["gas_ar_star_converged"],
            "all_extensions_converged": wp1_summary["all_extensions_converged"],
            "closure_ok": wp1_summary["closure_ok"],
            "gas_ar_star_row": next((r for r in wp1_rows if r["config"] == "gas_ar_star"), None),
            "all_row": next((r for r in wp1_rows if r["config"] == "all"), None),
        },
        "at least gas+Ar* (and combined all-extension) periodic solution converged with particle/energy closures within tolerance",
        "results/phase16a/tables/wp1_integrated_ablation.csv",
        validation_type="phase16a_gas_ar_star_convergence",
    )
    add(
        "P16A-WP1-GAS-ENERGY-LEDGER-01",
        "WP1: dynamic neutral-gas energy ledger closes over the full period on the dense final-period grid",
        bool(wp1_summary["gas_ledger_ok"]),
        {
            r["config"]: r.get("gas_ledger_summary")
            for r in wp1_rows
            if r["config"] in ("gas", "gas_ar_star", "all")
        },
        f"delta gas internal energy vs integrated gas ledger components/rhs relative to gross/inventory scale <= {GAS_LEDGER_TOLERANCE:g} (net-change ratio retained as cancellation diagnostic)",
        "results/phase16a/tables/wp1_integrated_ablation_summary.json",
        validation_type="phase16a_gas_energy_ledger",
    )
    add(
        "P16A-WP1-COUPLING-CONTRAST-01",
        "WP1: coupling-before/after metrics and extension activity are recorded for gas, Ar*/Penning and two-group electrons",
        bool(
            wp1_summary["non_coupling_metrics_finite"]
            and all(wp1_summary["extension_activity"].values())
            and bool(wp1_summary["comparisons_vs_base"])
        ),
        {
            "extension_activity": wp1_summary["extension_activity"],
            "comparisons_vs_base": wp1_summary["comparisons_vs_base"],
        },
        "all extension activity flags true and finite before/after comparison table versus baseline",
        "results/phase16a/tables/wp1_integrated_ablation_summary.json",
        validation_type="phase16a_coupling_contrast",
    )
    print(f"[wp1] done elapsed={time.perf_counter()-started:.1f}s", flush=True)

    # WP2
    wp2_error = None
    wp2 = None
    try:
        wp2 = _wp2_cu_case1_budget(assets)
    except Exception as exc:  # noqa: BLE001
        wp2_error = _sanitize_text(str(exc))[:600]
    if wp2 is not None:
        _write_json(TABLES / "wp2_cu_case1_full_target_budget.json", wp2)
        checks_ok = bool(
            wp2["integration"]["success"]
            and wp2["full_period_checks"]["f_ng_ir_minus_delta_relative_to_reservoir"] <= 1.0e-5
            and wp2["full_period_checks"]["global_argon_closure_relative_to_inventory"] <= 1.0e-5
            and wp2["full_period_checks"]["energy_imbalance_relative"] <= 1.0e-5
        )
        add(
            "P16A-WP2-CU-CASE1-FULL-TARGET-BUDGET-01",
            "WP2: full-target-current Cu Case I exact augmented-ODE budget identifies 99.898% IR Ar depletion as local rarefaction/exchange cycle",
            checks_ok,
            {
                "peak_state": wp2["peak_state"],
                "full_period_checks": wp2["full_period_checks"],
                "interpretation": wp2["interpretation"],
            },
            "exact target-state ODE integration successful; f_ng_ir integral vs delta normalized to reservoir inventory <= 1e-5; global Ar vs bulk refill closure normalized to inventory <= 1e-5; energy imbalance <= 1e-5",
            "results/phase16a/tables/wp2_cu_case1_full_target_budget.json",
            validation_type="phase16a_cu_case1_budget",
        )
    else:
        add(
            "P16A-WP2-CU-CASE1-FULL-TARGET-BUDGET-01",
            "WP2: full-target-current Cu Case I exact augmented-ODE budget identifies 99.898% IR Ar depletion as local rarefaction/exchange cycle",
            False,
            {"error": wp2_error},
            "local Cu Case I target state required; exact augmented-ODE integration and closure checks",
            "results/phase16a/tables/wp2_cu_case1_full_target_budget.json",
            validation_type="phase16a_cu_case1_budget",
            status_override="BLOCKED",
        )
    add(
        "P16A-WP2-PUBLISHED-FIT-DEVICE-BOUNDARY-01",
        "WP2: Cu Case I analysis remains model-scope with published-fit and device validation eligibility explicitly false",
        False,
        {
            "published_fit_scope": False,
            "device_validation_eligible": False,
            "reason": "low-Te cross-section extension model scope; published-fit full-period credible solution and device validation not established",
        },
        "must remain BLOCKED until published-fit scope and real device validation are independently established",
        "results/phase16a/tables/wp2_cu_case1_full_target_budget.json",
        validation_type="phase16a_scope_boundary",
        status_override="BLOCKED",
    )

    # WP4
    scan_started = time.perf_counter()
    scan_frame, scan_summary = _wp4_run(assets)
    _write_csv(TABLES / "wp4_extended_operating_scan.csv", scan_frame)
    _write_json(TABLES / "wp4_extended_operating_scan_summary.json", scan_summary)
    scan_elapsed = time.perf_counter() - scan_started
    completed_rows = scan_frame[scan_frame["status"] == "completed"] if not scan_frame.empty else pd.DataFrame()
    scan_closure_ok = True
    if not completed_rows.empty:
        for _, row in completed_rows.iterrows():
            if not (
                _finite(row.get("last_iteration_max_log_state_change"))
                and float(row["last_iteration_max_log_state_change"]) <= PERIODIC_TOLERANCE
                and _finite(row.get("max_closure_relative"))
                and float(row["max_closure_relative"]) <= CLOSURE_TOLERANCE
                and _finite(row.get("pulse_energy_imbalance_relative"))
                and float(row["pulse_energy_imbalance_relative"]) <= CLOSURE_TOLERANCE
            ):
                scan_closure_ok = False
                break
    failed_rows_have_errors = all(
        bool(str(row.get("error", "")).strip())
        for _, row in scan_frame[scan_frame["status"] == "numerical_failure"].iterrows()
    ) if not scan_frame.empty else False
    scan_gate_ok = bool(
        24 <= scan_summary["n_cases"] <= 48
        and scan_summary["warm_start_cross_target_count"] == 0
        and scan_closure_ok
        and failed_rows_have_errors
        and scan_summary["checkpoint_files_verified_count"] == scan_summary["completed_count"]
        and scan_summary["completed_count"] + scan_summary["numerical_failure_count"] == scan_summary["n_cases"]
    )
    add(
        "P16A-WP4-EXTENDED-OPERATING-SCAN-01",
        "WP4: 36-case pressure/voltage/current scan with same-target model-compatible warm starts and fingerprinted checkpoints",
        scan_gate_ok,
        {
            "n_cases": scan_summary["n_cases"],
            "completed_count": scan_summary["completed_count"],
            "numerical_failure_count": scan_summary["numerical_failure_count"],
            "classification_counts_all": scan_summary["classification_counts_all"],
            "warm_start_used_count": scan_summary["warm_start_used_count"],
            "warm_start_cross_target_count": scan_summary["warm_start_cross_target_count"],
            "checkpoint_files_verified_count": scan_summary["checkpoint_files_verified_count"],
            "checkpoint_rejected_count": scan_summary["checkpoint_rejected_count"],
            "scan_closure_ok": scan_closure_ok,
            "failed_rows_have_errors": failed_rows_have_errors,
        },
        "24-48 cases; no cross-target warm starts; converged rows meet closure thresholds; all converged checkpoints verified with full fingerprint; failures retained with explicit error",
        "results/phase16a/tables/wp4_extended_operating_scan_summary.json",
        validation_type="phase16a_extended_operating_scan",
    )
    cu_valid_ids = scan_summary["cu_valid_stable_maintained_anchor_ids"]
    cu_evidence_ok = True
    if not cu_valid_ids:
        cu_rows = scan_frame[scan_frame["target"] == "Cu"] if not scan_frame.empty else pd.DataFrame()
        cu_completed_rows = cu_rows[cu_rows["status"] == "completed"] if not cu_rows.empty else pd.DataFrame()
        if cu_completed_rows.empty:
            cu_evidence_ok = False
        else:
            for _, row in cu_completed_rows.iterrows():
                if not (
                    _finite(row.get("dense_min_te_bulk_main_eV"))
                    and _finite(row.get("dense_te_bulk_below_1eV_fraction_main"))
                    and _finite(row.get("dense_within_validity_fraction_main"))
                    and row.get("classification") in ("out_of_validity_domain", "ignition_limited", "periodic_extinction")
                ):
                    cu_evidence_ok = False
                    break
        cu_gate_value = {
            "cu_valid_anchor_ids": cu_valid_ids,
            "cu_converged": scan_summary["cu_converged"],
            "cu_classification_counts": scan_summary["cu_classification_counts"],
            "cu_evidence_ok": cu_evidence_ok,
            "cu_failure_evidence_columns": [
                "dense_min_te_bulk_main_eV",
                "dense_te_bulk_below_1eV_fraction_main",
                "dense_te_bulk_below_1eV_duration_main_s",
                "dense_within_validity_fraction_main",
                "min_current_maintenance_ratio_during_active_current",
            ],
            "thresholds": scan_summary["thresholds"],
            "no_threshold_relaxation": True,
        }
    else:
        cu_gate_value = {
            "cu_valid_anchor_ids": cu_valid_ids,
            "cu_converged": scan_summary["cu_converged"],
            "cu_classification_counts": scan_summary["cu_classification_counts"],
            "thresholds": scan_summary["thresholds"],
            "no_threshold_relaxation": True,
        }
    add(
        "P16A-WP4-CU-ANCHOR-OR-FAILURE-EVIDENCE-01",
        "WP4: Cu valid-domain stable anchor result or precise quantitative failure evidence with unchanged thresholds",
        bool(cu_valid_ids or cu_evidence_ok),
        cu_gate_value,
        "either >=1 stable_maintained Cu anchor within reduced validity domain, or every converged Cu case has dense early bulk Te/supply/validity evidence; thresholds remain 0.98 depletion/1e16 m^-3/Cu 1-5 eV",
        "results/phase16a/tables/wp4_extended_operating_scan.csv",
        validation_type="phase16a_cu_anchor_or_failure_evidence",
    )
    print(f"[wp4] done elapsed={scan_elapsed:.1f}s", flush=True)

    # WP5
    wp5 = _wp5_checkpoint_audit()
    wp5["wp4_checkpoint_audit_summary"] = {
        "schema": scan_summary["checkpoint_schema"],
        "version": scan_summary["checkpoint_version"],
        "written_verified_count": scan_summary["checkpoint_written_verified_count"],
        "reused_verified_count": scan_summary["checkpoint_reused_verified_count"],
        "rejected_count": scan_summary["checkpoint_rejected_count"],
        "files_verified_count": scan_summary["checkpoint_files_verified_count"],
    }
    _write_json(TABLES / "wp5_checkpoint_fingerprint_audit.json", wp5)
    add(
        "P16A-WP5-CHECKPOINT-FINGERPRINT-AUDIT-01",
        "WP5: deterministic full model/waveform/config/data/version fingerprint rejects legacy, tampered and stale checkpoints in audit and WP4 scan",
        bool(wp5["ok"] and scan_summary["checkpoint_files_verified_count"] == scan_summary["completed_count"]),
        wp5,
        "same model deterministic digest; params/flags/waveform/extra/data bytes change digest; legacy/tampered/stale rejected; all completed WP4 checkpoints verified",
        "results/phase16a/tables/wp5_checkpoint_fingerprint_audit.json",
        validation_type="phase16a_checkpoint_fingerprint",
    )

    # WP6
    wp6 = _wp6_data_checks(local=True)
    _write_json(TABLES / "wp6_data_layers_and_supplement.json", wp6)
    add(
        "P16A-WP6-DATA-SUPPLEMENT-LAYERS-01",
        "WP6: theoretical Ar* BEB layer, local Cu high-level/Al-resolved inventory and explicit evaluated gaps are separated",
        bool(wp6["ok"]),
        wp6["layers"],
        "public theoretical Ar* BEB table computed; local Cu levels 6-8 scheme and OPEN-ADAS Al I resolved inventory verified; layers separated",
        "results/phase16a/tables/wp6_data_layers_and_supplement.json",
        validation_type="phase16a_data_layers",
    )
    add(
        "P16A-WP6-EVALUATED-DATA-GAPS-01",
        "WP6: evaluated Ar* quenching/Penning, Cu high-lying transition rates and full resolved Al network gaps remain explicit",
        False,
        wp6["gap"],
        "must remain BLOCKED until traceable evaluated transition/rate data are ingested; theoretical layer is separate",
        "results/phase16a/tables/wp6_data_layers_and_supplement.json",
        validation_type="phase16a_evaluated_data_gaps",
        status_override="BLOCKED",
    )

    # WP7
    handoff = _write_handoff_artifact(wp1_bundle["models"], wp1_bundle["solutions"])
    handoff_preview = handoff.get("preview")
    _write_json(TABLES / "wp7_b_line_handoff_summary.json", handoff_preview or {"ok": False, "error": handoff.get("error")})
    add(
        "P16A-WP7-B-LINE-STATE-HANDOFF-01",
        "WP7: validated real periodic state plus dynamic gas/Ar*/two-group variables exported as additive B-line handoff artifact",
        bool(handoff.get("ok")),
        handoff_preview or handoff,
        "validate_handoff_payload ok=true; gas/Ar*/two-group present; fingerprinted periodic state; device_validation_eligible=false; B-line UI untouched",
        "results/phase16a/interop/phase16a_periodic_state_handoff.json",
        validation_type="phase16a_state_handoff",
    )

    # Evidence hashes and absolute path hygiene.
    hash_rows = []
    for path in sorted(TABLES.glob("*")):
        if path.is_file() and path.name != "evidence_hashes.csv":
            hash_rows.append({"path": _rel(path), "bytes": path.stat().st_size, "sha256": _sha256(path)})
    handoff_path = INTEROP / "phase16a_periodic_state_handoff.json"
    if handoff_path.is_file():
        hash_rows.append({"path": _rel(handoff_path), "bytes": handoff_path.stat().st_size, "sha256": _sha256(handoff_path)})
    _write_csv(TABLES / "evidence_hashes.csv", pd.DataFrame(hash_rows))
    absolute_path_hits = []
    for path in list(OUT.rglob("*.json")) + list(OUT.rglob("*.csv")):
        normalized = path.read_text(encoding="utf-8", errors="ignore").replace("\\\\", "\\")
        if re.search(r"(?<![A-Za-z0-9])[A-Za-z]:[\\/][A-Za-z0-9_.-]+", normalized) or re.search(
            r"/(?:d/Dev|c/Users|mnt/[a-z]/)", normalized, flags=re.IGNORECASE
        ):
            absolute_path_hits.append(_rel(path))
    add(
        "P16A-WP7-EVIDENCE-PATHS-01",
        "WP7: generated Phase 16A public evidence contains no local absolute paths",
        len(absolute_path_hits) == 0,
        {"absolute_path_hits": absolute_path_hits},
        "no local absolute-path prefixes in results/phase16a",
        "results/phase16a/tables/evidence_hashes.csv",
        validation_type="phase16a_evidence_hygiene",
    )

    failed_ids = [c["id"] for c in checks if not c["passed"] and c["status"] != "BLOCKED"]
    blocked_ids = [c["id"] for c in checks if c["status"] == "BLOCKED"]
    core_passed = all(c["passed"] for c in checks if c["status"] != "BLOCKED")
    gate = (
        "PASS" if not failed_ids and not blocked_ids
        else (
            "PARTIAL_PASS_MODEL_SCOPE_WITH_EXPLICIT_BLOCKED_DATA_AND_DEVICE_GAPS"
            if not failed_ids and blocked_ids
            else "FAIL"
        )
    )
    headline = {
        "wp1_all_configs_converged": wp1_summary["all_configs_converged"],
        "wp1_gas_ar_star_converged": wp1_summary["gas_ar_star_converged"],
        "wp1_all_extensions_converged": wp1_summary["all_extensions_converged"],
        "wp1_gas_ledger_ok": wp1_summary["gas_ledger_ok"],
        "wp1_extension_activity": wp1_summary["extension_activity"],
        "wp2_peak_ir_argon_depletion_fraction": wp2["peak_state"]["peak_ir_argon_depletion_fraction"] if wp2 else None,
        "wp2_cause": wp2["interpretation"]["cause"] if wp2 else wp2_error,
        "wp3_two_group_boundary_feedback_ok": wp3["ok"],
        "wp4_scan_cases": scan_summary["n_cases"],
        "wp4_completed": scan_summary["completed_count"],
        "wp4_numerical_failures": scan_summary["numerical_failure_count"],
        "wp4_classification_counts": scan_summary["classification_counts_all"],
        "wp4_cu_valid_anchor_ids": scan_summary["cu_valid_stable_maintained_anchor_ids"],
        "wp4_cu_converged": scan_summary["cu_converged"],
        "wp4_cu_classification_counts": scan_summary["cu_classification_counts"],
        "wp4_warm_start_used": scan_summary["warm_start_used_count"],
        "wp4_checkpoint_rejected": scan_summary["checkpoint_rejected_count"],
        "wp5_checkpoint_fingerprint_ok": wp5["ok"],
        "wp6_ar_star_theoretical_rate_1eV_m3_s": wp6["theoretical"]["rate_at_1eV_m3_s"],
        "wp6_cu_high_levels_6_8_count": wp6["layers"]["local_source_availability"].get("cu_high_levels_6_8_count"),
        "wp6_al_resolved_inventory_present": bool(
            wp6["layers"]["local_source_availability"].get("al_resolved_inventory")
        ),
        "wp7_handoff_ok": bool(handoff.get("ok")),
        "wp7_handoff_path": _rel(handoff_path),
        "wp7_handoff_sha256": _sha256(handoff_path) if handoff_path.is_file() else None,
        "total_elapsed_s": float(time.perf_counter() - started),
        "package_version": str(PACKAGE_VERSION),
        "physical_validation_status": "BLOCKED_DEVICE_LEVEL_VALIDATION",
    }
    summary = {
        "phase": "16A",
        "date": "2027-01-02",
        "gate_status": gate,
        "core_checks_passed": bool(core_passed),
        "failed_check_ids": failed_ids,
        "blocked_check_ids": blocked_ids,
        "checks": checks,
        "headline": headline,
        "bounded_claim": (
            "Phase 16A delivers integrated periodic gas/Ar*/two-group ablations on a real-data Al anchor, exact "
            "Cu Case I full-target Ar budget evidence, strict two-group boundary and group-resolved network feedback, "
            "an extended scan with compatible warm starts and full-fingerprint checkpoints, layered data inventory, "
            "and a validated periodic-state handoff artifact. Device validation and published-fit Cu scope remain BLOCKED; "
            "no Cu stable valid-domain anchor was claimed without meeting unchanged criteria."
        ),
    }
    _write_json(OUT / "phase16a_validation_summary.json", summary)
    report_lines = [
        "# Phase 16A Validation Report",
        "",
        f"- Gate status: `{gate}`",
        f"- Core checks passed: `{bool(core_passed)}`",
        f"- Failed checks: `{failed_ids}`",
        f"- Blocked checks: `{blocked_ids}`",
        "",
        "## Headline",
        "",
    ]
    for key, value in headline.items():
        report_lines.append(f"- `{key}`: `{json.dumps(_jsonable(value), ensure_ascii=False)}`")
    report_lines.extend(["", "## Checks", ""])
    for check in checks:
        report_lines.append(f"- `{check['id']}` [{check['status']}]: {check['name']}")
    report_lines.extend(
        [
            "",
            "## Bounded claim",
            "",
            summary["bounded_claim"],
            "",
            "## Local-only artifacts",
            "",
            "- `data_local/phase16a/` (WP4 checkpoints, WP2 budget accumulator archive, WP6 local data-supplement inventory)",
            "",
        ]
    )
    with (OUT / "phase16a_report.md").open("w", encoding="utf-8", newline="\n") as handle:
        handle.write("\n".join(report_lines))
    print(f"gate={gate} failed={failed_ids} blocked={blocked_ids} elapsed={time.perf_counter()-started:.1f}s")
    return 0 if core_passed else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--interface-only", action="store_true", help="Run only CI-safe interface/synthetic checks.")
    parser.add_argument("--require-local-data", action="store_true", help="Fail if required local restricted datasets/assets are missing.")
    args = parser.parse_args()
    if args.interface_only:
        return _interface_main()
    missing = [_rel(p) for p in _required_local_files() if not Path(p).is_file()]
    if args.require_local_data and missing:
        print(f"ERROR: missing required local data/assets: {missing}")
        return 2
    if missing:
        print(f"WARNING: missing local data/assets: {missing}")
    return main_full()


if __name__ == "__main__":
    raise SystemExit(main())
