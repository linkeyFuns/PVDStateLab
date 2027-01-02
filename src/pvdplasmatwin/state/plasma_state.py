"""Versioned PlasmaState v0.2 contract: validation and in-memory objects."""

from __future__ import annotations

from dataclasses import dataclass, field
import math
from typing import Any, Mapping, Sequence

import numpy as np

from pvdplasmatwin.state.eedf import EEDF
from pvdplasmatwin.state.species import (
    ELECTRON_SPECIES_ID,
    canonical_species_id,
    get_species_spec,
)

SCHEMA_VERSION = "0.2.0"
PLASMA_STATE_SEMANTICS_VERSION = "0.2.0-unified-effective-lumped-neutral-inclusive"
# Unified species_totals_m3 semantics (Phase 16C, compatible within v0.2):
# - <Element>_total_neutral includes every neutral species of that element,
#   including the effective lumped Ar* pool (but resolved Cu levels replace the
#   neutral sum when level_populations_m3['Cu'] is present).
# - <Element>_total_ion is the charge-weighted ion density sum(z_i * n_i).
# - <Element>_total = <Element>_total_neutral + <Element>_total_ion.
# - metal_total_neutral / metal_total_ion aggregate non-Ar elements.
SPECIES_TOTALS_SEMANTICS = {
    "semantics_version": PLASMA_STATE_SEMANTICS_VERSION,
    "element_total_neutral": "sum of all neutral species of the element including effective lumped Ar*; resolved Cu level_populations_m3 replace the neutral sum when present",
    "element_total_ion": "sum of charge * density over all ions of the element",
    "element_total": "element_total_neutral + element_total_ion",
    "effective_ar_star_in_neutral_total": True,
    "effective_ar_star_in_element_total": True,
    "effective_ar_star_in_level_populations": False,
    "metal_total_neutral": "sum of non-Ar element_total_neutral",
    "metal_total_ion": "sum of non-Ar element_total_ion",
}
SUPPORTED_ELECTRON_GROUP_MODELS = ("two_group_effective",)
# Additive optional v0.2 fields (gas density/internal energy, electron groups,
# species totals, level populations) may be absent from v0.2 payloads and are
# migrated as absent when loading legacy v0.1 manifests.
SUPPORTED_LOAD_SCHEMA_VERSIONS = ("0.1.0", "0.2.0")
VALID_MODES = ("A", "B", "C", "unspecified")
_KB_J_PER_K = 1.380649e-23
_ELEMENTARY_CHARGE_C = 1.602176634e-19
_ELECTRON_GROUP_DENSITY_KEYS = ("hot_density_m3", "cold_density_m3")
_ELECTRON_GROUP_TEMPERATURE_KEYS = ("hot_temperature_eV", "cold_temperature_eV")
_ELECTRON_GROUP_ENERGY_KEYS = ("hot_energy_density_J_m3", "cold_energy_density_J_m3")


@dataclass(frozen=True)
class Zone:
    id: str
    volume_m3: float
    target_area_m2: float | None = None
    wall_loss_area_m2: float | None = None
    description: str = ""

    def __post_init__(self) -> None:
        zone_id = str(self.id).strip()
        if not zone_id:
            raise ValueError("zone id must not be empty")
        volume = float(self.volume_m3)
        if not math.isfinite(volume) or volume <= 0.0:
            raise ValueError(f"zone {zone_id!r}: volume_m3 must be finite and > 0")
        for name in ("target_area_m2", "wall_loss_area_m2"):
            value = getattr(self, name)
            if value is not None:
                value = float(value)
                if not math.isfinite(value) or value <= 0.0:
                    raise ValueError(f"zone {zone_id!r}: {name} must be finite and > 0 when set")
                object.__setattr__(self, name, value)
        object.__setattr__(self, "id", zone_id)
        object.__setattr__(self, "volume_m3", volume)
        object.__setattr__(self, "description", str(self.description))


def _validate_array(
    name: str,
    value: np.ndarray,
    n_times: int,
    n_zones: int,
    *,
    nonnegative: bool = False,
    positive: bool = False,
) -> np.ndarray:
    arr = np.asarray(value, dtype=float)
    if arr.shape != (n_times, n_zones):
        raise ValueError(f"{name} must have shape (n_times, n_zones)=({n_times}, {n_zones}); got {arr.shape}")
    if not np.all(np.isfinite(arr)):
        raise ValueError(f"{name} must contain only finite values")
    if nonnegative and np.any(arr < 0.0):
        raise ValueError(f"{name} must be non-negative")
    if positive and np.any(arr <= 0.0):
        raise ValueError(f"{name} must be strictly positive")
    return arr


def _as_2d(
    name: str,
    value,
    n_times: int,
    n_zones: int,
    *,
    nonnegative: bool = False,
    positive: bool = False,
) -> np.ndarray:
    """Normalise scalar / length-1-broadcastable input to shape (n_times, n_zones)."""
    arr = np.asarray(value, dtype=float)
    if arr.ndim == 0:
        arr = np.full((n_times, n_zones), float(arr), dtype=float)
    elif arr.ndim == 1:
        if n_times == 1 and arr.size == n_zones:
            arr = arr.reshape(1, n_zones)
        elif n_zones == 1 and arr.size == n_times:
            arr = arr.reshape(n_times, 1)
        else:
            raise ValueError(
                f"{name} 1-D input must be broadcastable to (n_times, n_zones)=({n_times}, {n_zones}); "
                "pass a 2-D array when both dimensions are > 1"
            )
    arr = _validate_array(name, arr, n_times, n_zones, nonnegative=nonnegative, positive=positive)
    return arr.copy()


def _normalize_electron_groups(
    raw: Mapping[str, Any] | None,
    electron_density: np.ndarray,
    electron_temperature: np.ndarray,
    n_times: int,
    n_zones: int,
    *,
    rel_tol: float = 1.0e-6,
) -> dict[str, Any] | None:
    if raw is None:
        return None
    if not isinstance(raw, Mapping):
        raise ValueError("electron_groups must be a mapping or None")
    allowed_keys = {
        "model",
        *_ELECTRON_GROUP_DENSITY_KEYS,
        *_ELECTRON_GROUP_TEMPERATURE_KEYS,
        *_ELECTRON_GROUP_ENERGY_KEYS,
    }
    unknown_keys = sorted(str(key) for key in raw.keys() if key not in allowed_keys)
    if unknown_keys:
        raise ValueError(
            f"electron_groups contains unsupported key(s) {unknown_keys}; "
            f"expected subset of {sorted(allowed_keys)}"
        )
    model = str(raw.get("model", "two_group_effective")).strip()
    if not model:
        raise ValueError("electron_groups.model must not be empty")
    if model not in SUPPORTED_ELECTRON_GROUP_MODELS:
        raise ValueError(
            f"unsupported electron_groups.model {model!r}; supported: {list(SUPPORTED_ELECTRON_GROUP_MODELS)!r}"
        )
    cleaned: dict[str, Any] = {"model": model}
    for key in _ELECTRON_GROUP_DENSITY_KEYS:
        if key not in raw:
            raise ValueError(f"electron_groups missing required density field {key!r}")
        cleaned[key] = _as_2d(
            f"electron_groups[{key!r}]", raw[key], n_times, n_zones, nonnegative=True
        )
    for key in _ELECTRON_GROUP_TEMPERATURE_KEYS:
        if key not in raw:
            raise ValueError(f"electron_groups missing required temperature field {key!r}")
        cleaned[key] = _as_2d(
            f"electron_groups[{key!r}]", raw[key], n_times, n_zones, nonnegative=True
        )
    if np.any((cleaned["hot_density_m3"] > 0.0) & (cleaned["hot_temperature_eV"] <= 0.0)):
        raise ValueError("electron_groups.hot_temperature_eV must be > 0 where hot_density_m3 > 0")
    if np.any((cleaned["cold_density_m3"] > 0.0) & (cleaned["cold_temperature_eV"] <= 0.0)):
        raise ValueError("electron_groups.cold_temperature_eV must be > 0 where cold_density_m3 > 0")
    total_density = cleaned["hot_density_m3"] + cleaned["cold_density_m3"]
    density_scale = np.maximum(np.abs(electron_density), 1.0e-30)
    if np.any(np.abs(total_density - electron_density) > rel_tol * density_scale):
        raise ValueError(
            "electron_groups hot_density_m3 + cold_density_m3 must close to electron_density_m3"
        )
    weighted_temperature = (
        cleaned["hot_density_m3"] * cleaned["hot_temperature_eV"]
        + cleaned["cold_density_m3"] * cleaned["cold_temperature_eV"]
    ) / density_scale
    if np.any(np.abs(weighted_temperature - electron_temperature) > rel_tol * np.maximum(electron_temperature, 1.0e-30)):
        raise ValueError(
            "electron_groups density-weighted temperatures must close to electron_temperature_eV"
        )
    has_hot_energy = "hot_energy_density_J_m3" in raw
    has_cold_energy = "cold_energy_density_J_m3" in raw
    if has_hot_energy != has_cold_energy:
        raise ValueError(
            "electron_groups must provide both hot_energy_density_J_m3 and cold_energy_density_J_m3 or neither"
        )
    if has_hot_energy:
        for key in _ELECTRON_GROUP_ENERGY_KEYS:
            cleaned[key] = _as_2d(
                f"electron_groups[{key!r}]", raw[key], n_times, n_zones, nonnegative=True
            )
        expected_hot = 1.5 * _ELEMENTARY_CHARGE_C * cleaned["hot_density_m3"] * cleaned["hot_temperature_eV"]
        expected_cold = 1.5 * _ELEMENTARY_CHARGE_C * cleaned["cold_density_m3"] * cleaned["cold_temperature_eV"]
        if np.any(
            np.abs(cleaned["hot_energy_density_J_m3"] - expected_hot)
            > rel_tol * np.maximum(expected_hot, 1.0e-30)
        ):
            raise ValueError("electron_groups.hot_energy_density_J_m3 inconsistent with hot density/temperature")
        if np.any(
            np.abs(cleaned["cold_energy_density_J_m3"] - expected_cold)
            > rel_tol * np.maximum(expected_cold, 1.0e-30)
        ):
            raise ValueError("electron_groups.cold_energy_density_J_m3 inconsistent with cold density/temperature")
    return cleaned


def _normalize_species_totals(
    raw: Mapping[str, Any] | None, n_times: int, n_zones: int
) -> dict[str, np.ndarray]:
    if raw is None:
        return {}
    if not isinstance(raw, Mapping):
        raise ValueError("species_totals_m3 must be a mapping")
    cleaned: dict[str, np.ndarray] = {}
    for raw_key, values in raw.items():
        key = str(raw_key).strip()
        if not key:
            raise ValueError("species_totals_m3 keys must be non-empty")
        if key in cleaned:
            raise ValueError(f"duplicate species_totals_m3 key {key!r}")
        cleaned[key] = _as_2d(
            f"species_totals_m3[{key!r}]", values, n_times, n_zones, nonnegative=True
        )
    return cleaned


def recompute_unified_species_totals(
    species: Mapping[str, np.ndarray],
    level_populations: Mapping[str, Mapping[str, np.ndarray]] | None,
    n_times: int,
    n_zones: int,
    *,
    element_total_elements: Sequence[str] = ("Ar",),
    include_metal_totals: bool = True,
    preserve_keys: Sequence[str] | None = None,
) -> dict[str, np.ndarray]:
    """Compute canonical aggregate species totals under unified v0.2 semantics.

    ``Ar_total_neutral`` (and every element neutral total) includes effective
    lumped neutral pools such as ``Ar*``; resolved neutral level populations
    replace the neutral species sum for that element; ions are charge-weighted.
    """
    zeros = np.zeros((n_times, n_zones), dtype=float)
    totals: dict[str, np.ndarray] = {}
    element_symbols = sorted({get_species_spec(sid).symbol for sid in species})
    for element in element_symbols:
        neutral = zeros.copy()
        ion = zeros.copy()
        for sid, arr in species.items():
            spec = get_species_spec(sid)
            if spec.symbol != element:
                continue
            values = np.asarray(arr, dtype=float)
            if spec.charge == 0:
                neutral = neutral + values
            elif spec.charge > 0:
                ion = ion + float(spec.charge) * values
        if level_populations and element in level_populations:
            neutral = zeros.copy()
            for value in level_populations[element].values():
                neutral = neutral + np.asarray(value, dtype=float)
        totals[f"{element}_total_neutral"] = neutral
        totals[f"{element}_total_ion"] = ion
        if element in element_total_elements or (preserve_keys and f"{element}_total" in preserve_keys):
            totals[f"{element}_total"] = neutral + ion
    if include_metal_totals or (
        preserve_keys and {"metal_total_neutral", "metal_total_ion"} & set(preserve_keys)
    ):
        metal_neutral = zeros.copy()
        metal_ion = zeros.copy()
        for element in element_symbols:
            if element == "Ar":
                continue
            metal_neutral = metal_neutral + totals[f"{element}_total_neutral"]
            metal_ion = metal_ion + totals[f"{element}_total_ion"]
        if include_metal_totals or (preserve_keys and "metal_total_neutral" in preserve_keys):
            totals["metal_total_neutral"] = metal_neutral
        if include_metal_totals or (preserve_keys and "metal_total_ion" in preserve_keys):
            totals["metal_total_ion"] = metal_ion
    return totals


_KNOWN_SPECIES_TOTALS_KEYS = {
    "Ar_total_neutral",
    "Ar_total_ion",
    "Ar_total",
    "Al_total_neutral",
    "Al_total_ion",
    "Al_total",
    "Cu_total_neutral",
    "Cu_total_ion",
    "Cu_total",
    "metal_total_neutral",
    "metal_total_ion",
}
_ELEMENT_SYMBOLS = ("Ar", "Al", "Cu")


def _validate_species_totals_semantics(
    totals: Mapping[str, np.ndarray],
    species: Mapping[str, np.ndarray],
    level_populations: Mapping[str, Mapping[str, np.ndarray]] | None,
    n_times: int,
    n_zones: int,
    *,
    rel_tol: float = 1.0e-6,
) -> None:
    """Validate canonical aggregate keys against species/level populations.

    This enforces the unified Phase 16C v0.2 semantics: effective lumped Ar* is
    part of neutral-element totals and element totals, but never a spectroscopic
    level.  Arbitrary aggregate keys are rejected so silent semantic drift
    between A-line handoff data and B-line exports cannot recur.
    """
    if not totals:
        return
    registry_ids = {"Ar", "Ar+", "Ar*", "Al", "Al+", "Cu", "Cu+"}
    allowed = _KNOWN_SPECIES_TOTALS_KEYS | registry_ids
    unknown = sorted(key for key in totals if key not in allowed)
    if unknown:
        raise ValueError(
            f"species_totals_m3 contains unsupported key(s) {unknown}; expected canonical species ids "
            f"or declared aggregate keys {sorted(_KNOWN_SPECIES_TOTALS_KEYS)}"
        )
    zeros = np.zeros((n_times, n_zones), dtype=float)
    for key in registry_ids & set(totals):
        if key not in species:
            raise ValueError(f"species_totals_m3[{key!r}] present but species_densities_m3 lacks {key!r}")
        if not np.allclose(totals[key], species[key], rtol=rel_tol, atol=1.0e-12):
            raise ValueError(
                f"species_totals_m3[{key!r}] must equal species_densities_m3[{key!r}]"
            )

    element_totals: dict[str, dict[str, np.ndarray]] = {}
    for element in _ELEMENT_SYMBOLS:
        neutral = np.zeros((n_times, n_zones), dtype=float)
        ion = np.zeros((n_times, n_zones), dtype=float)
        has_element = False
        for sid, arr in species.items():
            spec = get_species_spec(sid)
            if spec.symbol != element:
                continue
            has_element = True
            if spec.charge == 0:
                neutral = neutral + arr
            elif spec.charge > 0:
                ion = ion + float(spec.charge) * arr
        if element in (level_populations or {}):
            has_element = True
            # Resolved neutral level subset replaces the neutral species sum
            # (Cu export convention: species Cu is ground 2S1/2 and levels
            # include ground + excited neutral levels).
            neutral = np.zeros((n_times, n_zones), dtype=float)
            for level_value in (level_populations or {})[element].values():
                neutral = neutral + level_value
        if not has_element:
            continue
        element_totals[element] = {"neutral": neutral, "ion": ion, "total": neutral + ion}

    for element, parts in element_totals.items():
        for suffix, expected in (("neutral", parts["neutral"]), ("ion", parts["ion"]), ("total", parts["total"])):
            key = f"{element}_total_{suffix}" if suffix != "total" else f"{element}_total"
            if key not in totals:
                continue
            if not np.allclose(totals[key], expected, rtol=rel_tol, atol=1.0e-12):
                raise ValueError(
                    f"species_totals_m3[{key!r}] violates unified Phase 16C semantics "
                    f"(effective lumped Ar* included in neutral/element totals; ion total is charge-weighted)"
                )
    if "metal_total_neutral" in totals or "metal_total_ion" in totals:
        metal_neutral = zeros.copy()
        metal_ion = zeros.copy()
        for element in ("Al", "Cu"):
            parts = element_totals.get(element)
            if parts is not None:
                metal_neutral = metal_neutral + parts["neutral"]
                metal_ion = metal_ion + parts["ion"]
        if "metal_total_neutral" in totals and not np.allclose(
            totals["metal_total_neutral"], metal_neutral, rtol=rel_tol, atol=1.0e-12
        ):
            raise ValueError("species_totals_m3['metal_total_neutral'] inconsistent with Al/Cu neutral totals")
        if "metal_total_ion" in totals and not np.allclose(
            totals["metal_total_ion"], metal_ion, rtol=rel_tol, atol=1.0e-12
        ):
            raise ValueError("species_totals_m3['metal_total_ion'] inconsistent with Al/Cu ion totals")


def _normalize_level_populations(
    raw: Mapping[str, Any] | None, n_times: int, n_zones: int
) -> dict[str, dict[str, np.ndarray]] | None:
    if raw is None:
        return None
    if not isinstance(raw, Mapping) or not raw:
        raise ValueError("level_populations_m3 must be a non-empty mapping or None")
    cleaned: dict[str, dict[str, np.ndarray]] = {}
    for raw_species, levels in raw.items():
        species = canonical_species_id(raw_species)
        if species == ELECTRON_SPECIES_ID:
            raise ValueError("level_populations_m3 must not contain electrons")
        if get_species_spec(species).effective_lumped or species == "Ar*":
            raise ValueError(
                f"level_populations_m3[{raw_species!r}]: effective lumped species Ar* cannot be "
                "mapped to real spectroscopic/level-resolved populations"
            )
        if species in cleaned:
            raise ValueError(f"duplicate level_populations_m3 species {species!r}")
        if not isinstance(levels, Mapping) or not levels:
            raise ValueError(f"level_populations_m3[{species!r}] must be a non-empty mapping")
        level_clean: dict[str, np.ndarray] = {}
        for raw_level, values in levels.items():
            level_id = str(raw_level).strip()
            if not level_id:
                raise ValueError(f"level_populations_m3[{species!r}] level id must not be empty")
            if level_id == "Ar*" or level_id.startswith("Ar*"):
                raise ValueError(
                    f"level_populations_m3[{species!r}] level {level_id!r}: effective Ar* pool "
                    "must never be treated as a real spectroscopic level"
                )
            if level_id in level_clean:
                raise ValueError(f"duplicate level id {level_id!r} for species {species!r}")
            level_clean[level_id] = _as_2d(
                f"level_populations_m3[{species!r}][{level_id!r}]",
                values,
                n_times,
                n_zones,
                nonnegative=True,
            )
        cleaned[species] = level_clean
    return cleaned


def _normalize_mode(mode: str) -> str:
    text = str(mode).strip()
    if text.upper() in {"A", "B", "C"}:
        return text.upper()
    if text.lower() == "unspecified":
        return "unspecified"
    raise ValueError("mode must be one of 'A', 'B', 'C' or 'unspecified'")


@dataclass(frozen=True)
class PlasmaState:
    """A validated, self-describing plasma state (steady or time/zone resolved).

    Per-zone/per-time quantities have shape (n_times, n_zones).  A scalar is
    broadcast to that shape; a 1-D input is accepted only when one of the
    dimensions equals 1.  All dimensional quantities are in SI units except
    temperatures/energies explicitly in eV (electron_temperature_eV,
    mean_electron_energy_eV, EEDF energy) and gas temperature in K.
    """

    state_id: str
    mode: str
    time_s: np.ndarray
    zones: Sequence[Zone]
    species_densities_m3: Mapping[str, np.ndarray]
    electron_density_m3: np.ndarray
    electron_temperature_eV: np.ndarray
    gas_pressure_Pa: np.ndarray
    gas_temperature_K: np.ndarray
    mean_electron_energy_eV: np.ndarray | None = None
    eedf: EEDF | None = None
    voltage_V: np.ndarray | None = None
    current_A: np.ndarray | None = None
    absorbed_power_W: np.ndarray | None = None
    gas_density_m3: np.ndarray | None = None
    gas_internal_energy_density_J_m3: np.ndarray | None = None
    electron_groups: Mapping[str, Any] | None = None
    species_totals_m3: Mapping[str, np.ndarray] = field(default_factory=dict)
    level_populations_m3: Mapping[str, Mapping[str, np.ndarray]] | None = None
    uncertainty: Mapping[str, np.ndarray] = field(default_factory=dict)
    applicability: Mapping[str, Any] = field(default_factory=dict)
    provenance: Mapping[str, Any] = field(default_factory=dict)
    schema_version: str = SCHEMA_VERSION

    def __post_init__(self) -> None:
        if str(self.schema_version) != SCHEMA_VERSION:
            raise ValueError(
                f"unsupported PlasmaState schema_version {self.schema_version!r}; "
                f"this package implements {SCHEMA_VERSION!r}"
            )
        state_id = str(self.state_id).strip()
        if not state_id:
            raise ValueError("state_id must not be empty")
        object.__setattr__(self, "state_id", state_id)
        object.__setattr__(self, "mode", _normalize_mode(self.mode))

        time = np.atleast_1d(np.asarray(self.time_s, dtype=float))
        if time.ndim != 1 or time.size == 0:
            raise ValueError("time_s must be a non-empty 1-D array")
        if not np.all(np.isfinite(time)):
            raise ValueError("time_s must be finite")
        if np.any(time < 0.0):
            raise ValueError("time_s must be non-negative")
        if time.size > 1 and np.any(np.diff(time) <= 0.0):
            raise ValueError("time_s must be strictly increasing for transient states")
        time = time.copy()
        zones_raw = list(self.zones) if self.zones is not None else []
        n_t, n_z = int(time.size), len(zones_raw)
        if n_z == 0:
            raise ValueError("at least one Zone is required")

        zones: list[Zone] = []
        for zone in zones_raw:
            if isinstance(zone, Zone):
                zone_obj = zone
            elif isinstance(zone, Mapping):
                zone_obj = Zone(**dict(zone))
            else:
                raise ValueError(f"zones entries must be Zone or mapping, got {type(zone).__name__}")
            zones.append(zone_obj)
        zone_ids = [zone.id for zone in zones]
        if len(set(zone_ids)) != len(zone_ids):
            raise ValueError(f"zone ids must be unique; got {zone_ids}")
        zones_tuple = tuple(zones)

        if not isinstance(self.species_densities_m3, Mapping) or len(self.species_densities_m3) == 0:
            raise ValueError("species_densities_m3 must be a non-empty mapping of canonical species id -> array")
        species_clean: dict[str, np.ndarray] = {}
        for raw_id, values in self.species_densities_m3.items():
            canonical = canonical_species_id(raw_id)
            if canonical == ELECTRON_SPECIES_ID:
                raise ValueError("do not put electrons in species_densities_m3; use electron_density_m3")
            if canonical in species_clean:
                raise ValueError(f"species {canonical!r} provided more than once (possibly via alias)")
            species_clean[canonical] = _as_2d(
                f"species_densities_m3[{canonical!r}]", values, n_t, n_z, nonnegative=True
            )

        electron_density = _as_2d("electron_density_m3", self.electron_density_m3, n_t, n_z, nonnegative=True)
        electron_temperature = _as_2d(
            "electron_temperature_eV", self.electron_temperature_eV, n_t, n_z, positive=True
        )
        gas_pressure = _as_2d("gas_pressure_Pa", self.gas_pressure_Pa, n_t, n_z, positive=True)
        gas_temperature = _as_2d("gas_temperature_K", self.gas_temperature_K, n_t, n_z, positive=True)

        def optional_2d(name: str, value, **kwargs):
            if value is None:
                return None
            return _as_2d(name, value, n_t, n_z, **kwargs)

        mean_energy = optional_2d(
            "mean_electron_energy_eV", self.mean_electron_energy_eV, nonnegative=True
        )
        voltage = optional_2d("voltage_V", self.voltage_V)
        current = optional_2d("current_A", self.current_A)
        absorbed = optional_2d("absorbed_power_W", self.absorbed_power_W, nonnegative=True)
        gas_density = optional_2d("gas_density_m3", self.gas_density_m3, positive=True)
        gas_internal = optional_2d(
            "gas_internal_energy_density_J_m3",
            self.gas_internal_energy_density_J_m3,
            positive=True,
        )
        if gas_density is not None:
            expected_gas_pressure = gas_density * _KB_J_PER_K * gas_temperature
            if np.any(
                np.abs(gas_pressure - expected_gas_pressure)
                > 1.0e-6 * np.maximum(np.abs(gas_pressure), 1.0e-30)
            ):
                raise ValueError(
                    "gas_pressure_Pa must satisfy ideal-gas closure P = gas_density_m3 * k_B * gas_temperature_K"
                )
        if gas_internal is not None:
            if gas_density is None:
                raise ValueError(
                    "gas_internal_energy_density_J_m3 requires gas_density_m3 for closure validation"
                )
            expected_internal = 1.5 * gas_density * _KB_J_PER_K * gas_temperature
            if np.any(
                np.abs(gas_internal - expected_internal)
                > 1.0e-6 * np.maximum(np.abs(expected_internal), 1.0e-30)
            ):
                raise ValueError(
                    "gas_internal_energy_density_J_m3 must satisfy monatomic ideal-gas relation "
                    "u = 1.5 * gas_density_m3 * k_B * gas_temperature_K"
                )
        electron_groups_clean = _normalize_electron_groups(
            self.electron_groups, electron_density, electron_temperature, n_t, n_z
        )
        species_totals_clean = _normalize_species_totals(self.species_totals_m3, n_t, n_z)
        level_populations_clean = _normalize_level_populations(
            self.level_populations_m3, n_t, n_z
        )
        _validate_species_totals_semantics(
            species_totals_clean, species_clean, level_populations_clean, n_t, n_z
        )

        uncertainty_clean: dict[str, np.ndarray] = {}
        for name, values in dict(self.uncertainty).items():
            uncertainty_clean[str(name)] = _as_2d(
                f"uncertainty[{name!r}]", values, n_t, n_z, nonnegative=True
            )

        if self.eedf is not None and not isinstance(self.eedf, EEDF):
            raise ValueError("eedf must be an EEDF instance or None")

        object.__setattr__(self, "time_s", time)
        object.__setattr__(self, "zones", zones_tuple)
        object.__setattr__(self, "species_densities_m3", species_clean)
        object.__setattr__(self, "electron_density_m3", electron_density)
        object.__setattr__(self, "electron_temperature_eV", electron_temperature)
        object.__setattr__(self, "gas_pressure_Pa", gas_pressure)
        object.__setattr__(self, "gas_temperature_K", gas_temperature)
        object.__setattr__(self, "mean_electron_energy_eV", mean_energy)
        object.__setattr__(self, "voltage_V", voltage)
        object.__setattr__(self, "current_A", current)
        object.__setattr__(self, "absorbed_power_W", absorbed)
        object.__setattr__(self, "gas_density_m3", gas_density)
        object.__setattr__(self, "gas_internal_energy_density_J_m3", gas_internal)
        object.__setattr__(self, "electron_groups", electron_groups_clean)
        object.__setattr__(self, "species_totals_m3", species_totals_clean)
        object.__setattr__(
            self,
            "level_populations_m3",
            None
            if level_populations_clean is None
            else {sid: dict(levels) for sid, levels in level_populations_clean.items()},
        )
        object.__setattr__(self, "uncertainty", uncertainty_clean)
        object.__setattr__(self, "applicability", dict(self.applicability))
        object.__setattr__(self, "provenance", dict(self.provenance))

    @property
    def n_times(self) -> int:
        return int(self.time_s.size)

    @property
    def n_zones(self) -> int:
        return len(self.zones)

    @property
    def is_steady(self) -> bool:
        return self.n_times == 1

    @property
    def zone_ids(self) -> tuple[str, ...]:
        return tuple(zone.id for zone in self.zones)

    @property
    def species_ids(self) -> tuple[str, ...]:
        return tuple(self.species_densities_m3.keys())

    def validate(self) -> None:
        """Re-check invariants (e.g. before writing to disk)."""
        n_t, n_z = self.n_times, self.n_zones
        time = np.asarray(self.time_s, dtype=float)
        if time.shape != (n_t,) or np.any(time < 0.0) or np.any(~np.isfinite(time)):
            raise ValueError("invalid time_s")
        if n_t > 1 and np.any(np.diff(time) <= 0.0):
            raise ValueError("time_s must be strictly increasing")
        _validate_array("electron_density_m3", self.electron_density_m3, n_t, n_z, nonnegative=True)
        _validate_array("electron_temperature_eV", self.electron_temperature_eV, n_t, n_z, positive=True)
        _validate_array("gas_pressure_Pa", self.gas_pressure_Pa, n_t, n_z, positive=True)
        _validate_array("gas_temperature_K", self.gas_temperature_K, n_t, n_z, positive=True)
        for sid, arr in self.species_densities_m3.items():
            canonical = canonical_species_id(sid)
            if canonical != sid or canonical == ELECTRON_SPECIES_ID:
                raise ValueError(f"invalid stored species id {sid!r}")
            _validate_array(f"species_densities_m3[{sid!r}]", arr, n_t, n_z, nonnegative=True)
        for name, arr in self.uncertainty.items():
            _validate_array(f"uncertainty[{name!r}]", arr, n_t, n_z, nonnegative=True)
        if self.mean_electron_energy_eV is not None:
            _validate_array("mean_electron_energy_eV", self.mean_electron_energy_eV, n_t, n_z, nonnegative=True)
        if self.voltage_V is not None:
            _validate_array("voltage_V", self.voltage_V, n_t, n_z)
        if self.current_A is not None:
            _validate_array("current_A", self.current_A, n_t, n_z)
        if self.absorbed_power_W is not None:
            _validate_array("absorbed_power_W", self.absorbed_power_W, n_t, n_z, nonnegative=True)
        if self.gas_density_m3 is not None:
            _validate_array("gas_density_m3", self.gas_density_m3, n_t, n_z, positive=True)
        if self.gas_internal_energy_density_J_m3 is not None:
            if self.gas_density_m3 is None:
                raise ValueError(
                    "gas_internal_energy_density_J_m3 requires gas_density_m3 for closure validation"
                )
            _validate_array(
                "gas_internal_energy_density_J_m3",
                self.gas_internal_energy_density_J_m3,
                n_t,
                n_z,
                positive=True,
            )
            expected_internal = 1.5 * self.gas_density_m3 * _KB_J_PER_K * self.gas_temperature_K
            if np.any(
                np.abs(self.gas_internal_energy_density_J_m3 - expected_internal)
                > 1.0e-6 * np.maximum(np.abs(expected_internal), 1.0e-30)
            ):
                raise ValueError("gas_internal_energy_density_J_m3 closure violated")
        if self.gas_density_m3 is not None:
            expected_pressure = self.gas_density_m3 * _KB_J_PER_K * self.gas_temperature_K
            if np.any(
                np.abs(self.gas_pressure_Pa - expected_pressure)
                > 1.0e-6 * np.maximum(np.abs(self.gas_pressure_Pa), 1.0e-30)
            ):
                raise ValueError("gas_pressure_Pa ideal-gas closure violated")
        if self.electron_groups is not None:
            _normalize_electron_groups(
                self.electron_groups,
                self.electron_density_m3,
                self.electron_temperature_eV,
                n_t,
                n_z,
            )
        for label, arr in self.species_totals_m3.items():
            if not str(label).strip():
                raise ValueError("species_totals_m3 labels must be non-empty")
            _validate_array(f"species_totals_m3[{label!r}]", arr, n_t, n_z, nonnegative=True)
        if self.level_populations_m3 is not None:
            _normalize_level_populations(self.level_populations_m3, n_t, n_z)
        if self.eedf is not None:
            self.eedf.validate()

    def total_element_density_m3(self, element: str) -> np.ndarray:
        """Sum densities of all registered species of an element (e.g. 'Ar', 'Al', 'Cu')."""
        element_clean = str(element).strip()
        selected = [
            arr
            for sid, arr in self.species_densities_m3.items()
            if get_species_spec(sid).symbol == element_clean
        ]
        if not selected:
            raise ValueError(f"no species of element {element_clean!r} present in this state")
        total = np.zeros((self.n_times, self.n_zones), dtype=float)
        for arr in selected:
            total = total + arr
        return total

    def total_argon_density_m3(self) -> np.ndarray:
        """Total argon nuclei density n_Ar + n_Ar* + n_Ar+."""
        return self.total_element_density_m3("Ar")

    def summary(self) -> dict[str, Any]:
        def rng(arr: np.ndarray | None) -> list[float] | None:
            if arr is None:
                return None
            return [float(np.min(arr)), float(np.max(arr))]

        argon_range = None
        if any(get_species_spec(sid).symbol == "Ar" for sid in self.species_ids):
            argon_range = rng(self.total_argon_density_m3())
        electron_groups_summary = None
        if self.electron_groups is not None:
            electron_groups_summary = {
                "model": self.electron_groups["model"],
                "hot_density_m3_range": rng(self.electron_groups["hot_density_m3"]),
                "cold_density_m3_range": rng(self.electron_groups["cold_density_m3"]),
                "hot_temperature_eV_range": rng(self.electron_groups["hot_temperature_eV"]),
                "cold_temperature_eV_range": rng(self.electron_groups["cold_temperature_eV"]),
                "has_energy_density": "hot_energy_density_J_m3" in self.electron_groups,
            }
        return {
            "state_id": self.state_id,
            "schema_version": self.schema_version,
            "mode": self.mode,
            "n_times": self.n_times,
            "n_zones": self.n_zones,
            "zone_ids": list(self.zone_ids),
            "time_s_range": rng(self.time_s),
            "species_ids": list(self.species_ids),
            "electron_density_m3_range": rng(self.electron_density_m3),
            "electron_temperature_eV_range": rng(self.electron_temperature_eV),
            "gas_pressure_Pa_range": rng(self.gas_pressure_Pa),
            "gas_temperature_K_range": rng(self.gas_temperature_K),
            "gas_density_m3_range": rng(self.gas_density_m3),
            "gas_internal_energy_density_J_m3_range": rng(self.gas_internal_energy_density_J_m3),
            "electron_groups": electron_groups_summary,
            "species_totals_keys": sorted(self.species_totals_m3.keys()),
            "level_resolved_species": (
                sorted(self.level_populations_m3.keys())
                if self.level_populations_m3 is not None
                else []
            ),
            "total_argon_density_m3_range": argon_range,
            "has_eedf": self.eedf is not None,
            "eedf_source": self.eedf.source if self.eedf is not None else None,
            "uncertainty_keys": sorted(self.uncertainty.keys()),
            "applicability": dict(self.applicability),
        }
