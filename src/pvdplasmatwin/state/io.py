"""JSON manifest + NPZ serialization for PlasmaState v0.2 (with v0.1 load migration)."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
from typing import Any, Mapping

import numpy as np

from pvdplasmatwin.state.eedf import EEDF
from pvdplasmatwin.state.plasma_state import (
    PLASMA_STATE_SEMANTICS_VERSION,
    SCHEMA_VERSION,
    SPECIES_TOTALS_SEMANTICS,
    SUPPORTED_LOAD_SCHEMA_VERSIONS,
    PlasmaState,
    Zone,
    recompute_unified_species_totals,
)

STATE_KIND = "PlasmaState"
DEFAULT_MANIFEST_NAME = "plasma_state.json"


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _reject_json_constant(token: str) -> Any:
    raise ValueError(f"non-finite JSON numeric constant {token!r} is not allowed in PlasmaState files")


def _load_json_strict(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"), parse_constant=_reject_json_constant)


_ELECTRON_GROUP_UNITS = {
    "hot_density_m3": "m^-3",
    "cold_density_m3": "m^-3",
    "hot_temperature_eV": "eV",
    "cold_temperature_eV": "eV",
    "hot_energy_density_J_m3": "J m^-3",
    "cold_energy_density_J_m3": "J m^-3",
}


def to_jsonable(value: Any) -> Any:
    if value is None or isinstance(value, (str, bool, int)):
        return value
    if isinstance(value, float):
        return value if np.isfinite(value) else None
    if isinstance(value, np.floating):
        number = float(value)
        return number if np.isfinite(number) else None
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, np.bool_):
        return bool(value)
    if isinstance(value, np.ndarray):
        return [to_jsonable(item) for item in value.tolist()]
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, Mapping):
        return {str(key): to_jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [to_jsonable(item) for item in value]
    if hasattr(value, "item"):
        try:
            return to_jsonable(value.item())
        except Exception:  # noqa: BLE001
            pass
    return str(value)


def _manifest_path(path: str | Path) -> Path:
    manifest = Path(path)
    if manifest.exists() and manifest.is_dir():
        manifest = manifest / DEFAULT_MANIFEST_NAME
    elif manifest.suffix == "":
        manifest = manifest.with_suffix(".json")
    if manifest.suffix.lower() != ".json":
        raise ValueError(f"PlasmaState manifest path must end with .json (or be a directory): {manifest}")
    return manifest


def save_plasma_state(state: PlasmaState, path: str | Path) -> Path:
    """Write a PlasmaState as ``<stem>.json`` manifest plus ``<stem>.npz`` arrays."""
    state.validate()
    manifest_path = _manifest_path(path)
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    arrays_path = manifest_path.with_suffix(".npz")

    arrays: dict[str, np.ndarray] = {"time_s": np.asarray(state.time_s, dtype=float)}
    fields: dict[str, dict[str, Any]] = {
        "time_s": {"npz_key": "time_s", "shape": list(arrays["time_s"].shape), "unit": "s"}
    }

    def add_field(name: str, arr: np.ndarray, unit: str) -> None:
        key = name
        arrays[key] = np.asarray(arr, dtype=float)
        fields[name] = {"npz_key": key, "shape": list(arrays[key].shape), "unit": unit}

    add_field("electron_density_m3", state.electron_density_m3, "m^-3")
    add_field("electron_temperature_eV", state.electron_temperature_eV, "eV")
    add_field("gas_pressure_Pa", state.gas_pressure_Pa, "Pa")
    add_field("gas_temperature_K", state.gas_temperature_K, "K")
    optional_units = {
        "mean_electron_energy_eV": "eV",
        "voltage_V": "V",
        "current_A": "A",
        "absorbed_power_W": "W",
        "gas_density_m3": "m^-3",
        "gas_internal_energy_density_J_m3": "J m^-3",
    }
    for name, unit in optional_units.items():
        arr = getattr(state, name)
        if arr is not None:
            add_field(name, arr, unit)

    species_meta: list[dict[str, Any]] = []
    for sid, arr in state.species_densities_m3.items():
        key = f"species/{sid}"
        arrays[key] = np.asarray(arr, dtype=float)
        species_meta.append({"id": sid, "npz_key": key, "shape": list(arrays[key].shape), "unit": "m^-3"})

    uncertainty_meta: list[dict[str, Any]] = []
    for name, arr in state.uncertainty.items():
        key = f"uncertainty/{name}"
        arrays[key] = np.asarray(arr, dtype=float)
        uncertainty_meta.append({"name": name, "npz_key": key, "shape": list(arrays[key].shape)})

    eedf_meta: dict[str, Any] | None = None
    if state.eedf is not None:
        arrays["eedf/energy_eV"] = np.asarray(state.eedf.energy_eV, dtype=float)
        arrays["eedf/probability_per_eV"] = np.asarray(state.eedf.probability_per_eV, dtype=float)
        eedf_meta = {
            "npz_key_energy_eV": "eedf/energy_eV",
            "npz_key_probability_per_eV": "eedf/probability_per_eV",
            "n_points": int(state.eedf.energy_eV.size),
            "source": state.eedf.source,
            "description": state.eedf.description,
            "normalization": "integral probability_per_eV d(energy_eV) = 1",
        }

    electron_groups_meta: dict[str, Any] | None = None
    if state.electron_groups is not None:
        group_fields: dict[str, Any] = {}
        for key, value in state.electron_groups.items():
            if key == "model":
                continue
            if key not in _ELECTRON_GROUP_UNITS:
                raise ValueError(f"unsupported electron_groups field {key!r} in serialization")
            npz_key = f"electron_groups/{key}"
            arrays[npz_key] = np.asarray(value, dtype=float)
            group_fields[key] = {
                "npz_key": npz_key,
                "shape": list(arrays[npz_key].shape),
                "unit": _ELECTRON_GROUP_UNITS[key],
            }
        electron_groups_meta = {
            "model": str(state.electron_groups["model"]),
            "fields": group_fields,
        }

    species_totals_meta: list[dict[str, Any]] = []
    for label, arr in state.species_totals_m3.items():
        npz_key = f"species_totals/{label}"
        arrays[npz_key] = np.asarray(arr, dtype=float)
        species_totals_meta.append(
            {
                "label": str(label),
                "npz_key": npz_key,
                "shape": list(arrays[npz_key].shape),
                "unit": "m^-3",
            }
        )

    level_populations_meta: list[dict[str, Any]] = []
    if state.level_populations_m3 is not None:
        for species_id, levels in state.level_populations_m3.items():
            level_entries: list[dict[str, Any]] = []
            for level_id, arr in levels.items():
                npz_key = f"level_populations/{species_id}/{level_id}"
                arrays[npz_key] = np.asarray(arr, dtype=float)
                level_entries.append(
                    {
                        "level_id": str(level_id),
                        "npz_key": npz_key,
                        "shape": list(arrays[npz_key].shape),
                        "unit": "m^-3",
                    }
                )
            level_populations_meta.append({"species": str(species_id), "levels": level_entries})

    manifest: dict[str, Any] = {
        "kind": STATE_KIND,
        "schema_version": state.schema_version,
        "plasma_state_semantics_version": PLASMA_STATE_SEMANTICS_VERSION,
        "species_totals_semantics": dict(SPECIES_TOTALS_SEMANTICS),
        "written_utc": _utc_now(),
        "state_id": state.state_id,
        "mode": state.mode,
        "arrays_file": arrays_path.name,
        "zones": [
            {
                "id": zone.id,
                "volume_m3": zone.volume_m3,
                "target_area_m2": zone.target_area_m2,
                "wall_loss_area_m2": zone.wall_loss_area_m2,
                "description": zone.description,
            }
            for zone in state.zones
        ],
        "fields": fields,
        "species": species_meta,
        "uncertainty": uncertainty_meta,
        "eedf": eedf_meta,
        "applicability": to_jsonable(state.applicability),
        "provenance": to_jsonable(state.provenance),
    }
    if electron_groups_meta is not None:
        manifest["electron_groups"] = electron_groups_meta
    if species_totals_meta:
        manifest["species_totals"] = species_totals_meta
    if level_populations_meta:
        manifest["level_populations"] = level_populations_meta
    np.savez_compressed(arrays_path, **arrays)
    manifest_path.write_text(
        json.dumps(to_jsonable(manifest), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return manifest_path


def load_plasma_state(path: str | Path) -> PlasmaState:
    """Load and validate a PlasmaState; v0.1 manifests migrate via additive defaults."""
    manifest_path = _manifest_path(path)
    if not manifest_path.exists():
        raise FileNotFoundError(f"PlasmaState manifest not found: {manifest_path}")
    try:
        manifest = _load_json_strict(manifest_path)
    except ValueError as exc:
        raise ValueError(f"invalid PlasmaState manifest {manifest_path}: {exc}") from exc
    if not isinstance(manifest, Mapping):
        raise ValueError("PlasmaState manifest root must be a JSON object")
    if manifest.get("kind") != STATE_KIND:
        raise ValueError(f"not a PlasmaState manifest: kind={manifest.get('kind')!r}")
    source_schema_version = str(manifest.get("schema_version"))
    if source_schema_version not in SUPPORTED_LOAD_SCHEMA_VERSIONS:
        raise ValueError(
            f"unsupported PlasmaState schema_version {manifest.get('schema_version')!r}; "
            f"this package reads {list(SUPPORTED_LOAD_SCHEMA_VERSIONS)!r}"
        )
    arrays_path = manifest_path.parent / str(manifest["arrays_file"])
    if not arrays_path.exists():
        raise FileNotFoundError(f"PlasmaState arrays file not found: {arrays_path}")

    def get_array(key: str, shape: list[int] | None = None) -> np.ndarray:
        if key not in npz.files:
            raise ValueError(f"missing array key {key!r} in {arrays_path.name}")
        arr = np.asarray(npz[key], dtype=float)
        if shape is not None and list(arr.shape) != list(shape):
            raise ValueError(f"array {key!r} shape {arr.shape} does not match manifest shape {shape}")
        return arr

    with np.load(arrays_path, allow_pickle=False) as npz:
        fields = manifest.get("fields")
        if not isinstance(fields, Mapping):
            raise ValueError("PlasmaState manifest missing fields mapping")
        time_s = get_array(fields["time_s"]["npz_key"], fields["time_s"]["shape"])
        electron_density = get_array(
            fields["electron_density_m3"]["npz_key"], fields["electron_density_m3"]["shape"]
        )
        electron_temperature = get_array(
            fields["electron_temperature_eV"]["npz_key"], fields["electron_temperature_eV"]["shape"]
        )
        gas_pressure = get_array(fields["gas_pressure_Pa"]["npz_key"], fields["gas_pressure_Pa"]["shape"])
        gas_temperature = get_array(
            fields["gas_temperature_K"]["npz_key"], fields["gas_temperature_K"]["shape"]
        )
        optional: dict[str, np.ndarray | None] = {}
        for name in (
            "mean_electron_energy_eV",
            "voltage_V",
            "current_A",
            "absorbed_power_W",
            "gas_density_m3",
            "gas_internal_energy_density_J_m3",
        ):
            optional[name] = get_array(fields[name]["npz_key"], fields[name]["shape"]) if name in fields else None
        species = {
            entry["id"]: get_array(entry["npz_key"], entry["shape"]) for entry in manifest.get("species", [])
        }
        uncertainty = {
            entry["name"]: get_array(entry["npz_key"], entry["shape"])
            for entry in manifest.get("uncertainty", [])
        }
        electron_groups: dict[str, Any] | None = None
        electron_groups_meta = manifest.get("electron_groups")
        if electron_groups_meta is not None:
            if not isinstance(electron_groups_meta, Mapping):
                raise ValueError("manifest electron_groups must be an object or null")
            group_fields = electron_groups_meta.get("fields")
            if not isinstance(group_fields, Mapping):
                raise ValueError("manifest electron_groups.fields must be a mapping")
            electron_groups = {"model": str(electron_groups_meta.get("model", "two_group_effective"))}
            for key, meta in group_fields.items():
                electron_groups[str(key)] = get_array(meta["npz_key"], meta["shape"])
        species_totals: dict[str, np.ndarray] = {}
        for entry in manifest.get("species_totals", []) or []:
            species_totals[str(entry["label"])] = get_array(entry["npz_key"], entry["shape"])
        level_populations: dict[str, dict[str, np.ndarray]] | None = None
        level_entries = manifest.get("level_populations")
        if level_entries is not None:
            if not isinstance(level_entries, list):
                raise ValueError("manifest level_populations must be a list or null")
            level_populations = {}
            for entry in level_entries:
                species_id = str(entry["species"])
                level_populations[species_id] = {
                    str(level["level_id"]): get_array(level["npz_key"], level["shape"])
                    for level in entry.get("levels", [])
                }
        eedf_meta = manifest.get("eedf")
        eedf: EEDF | None = None
        if eedf_meta is not None:
            eedf = EEDF(
                energy_eV=get_array(eedf_meta["npz_key_energy_eV"]),
                probability_per_eV=get_array(eedf_meta["npz_key_probability_per_eV"]),
                source=str(eedf_meta.get("source", "unspecified")),
                description=str(eedf_meta.get("description", "")),
            )

    zones = tuple(Zone(**zone) for zone in manifest.get("zones", []))
    provenance = dict(manifest.get("provenance") or {})
    if source_schema_version != SCHEMA_VERSION:
        migrations = list(provenance.get("schema_migrations") or [])
        migrations.append(
            {
                "from_schema_version": source_schema_version,
                "to_schema_version": SCHEMA_VERSION,
                "strategy": "additive_optional_extensions_absent_in_source",
                "migrated_utc": _utc_now(),
            }
        )
        provenance["schema_migrations"] = migrations
        provenance["migrated_from_schema_version"] = source_schema_version
        provenance["migrated_to_schema_version"] = SCHEMA_VERSION
    declared_semantics = manifest.get("plasma_state_semantics_version")
    semantics_migration: dict[str, Any] = {
        "from_semantics_version": declared_semantics,
        "to_semantics_version": PLASMA_STATE_SEMANTICS_VERSION,
        "migrated_utc": _utc_now(),
    }
    if species_totals:
        migrated_totals = False
        if declared_semantics != PLASMA_STATE_SEMANTICS_VERSION:
            # Legacy Phase 16A/B v0.2 manifests declared Ar_total_neutral as
            # ground Ar only (excluding the effective lumped Ar* pool).  Detect
            # that legacy convention numerically and migrate aggregate totals;
            # never rewrite inconsistent data silently when it does not match.
            ar_star_arr = species.get("Ar*")
            ar_arr = species.get("Ar")
            if (
                ar_star_arr is not None
                and ar_arr is not None
                and "Ar_total_neutral" in species_totals
            ):
                declared_neutral = species_totals["Ar_total_neutral"]
                ground_only = np.allclose(declared_neutral, ar_arr, rtol=1.0e-6, atol=1.0e-12)
                inclusive = np.allclose(
                    declared_neutral, ar_arr + ar_star_arr, rtol=1.0e-6, atol=1.0e-12
                )
                if ground_only and not inclusive:
                    recomputed = recompute_unified_species_totals(
                        species,
                        level_populations,
                        int(time_s.size),
                        len(zones),
                        element_total_elements=("Ar",),
                        preserve_keys=list(species_totals.keys()),
                    )
                    for label in list(species_totals.keys()):
                        if label in recomputed:
                            species_totals[label] = recomputed[label]
                    migrated_totals = True
                    semantics_migration["strategy"] = (
                        "unified_species_totals_effective_ar_star_inclusive"
                    )
                    semantics_migration["details"] = (
                        "legacy Ar_total_neutral closed to ground Ar only; recomputed aggregate "
                        "totals under unified semantics including effective lumped Ar*"
                    )
        if "strategy" not in semantics_migration:
            semantics_migration["strategy"] = (
                "metadata_only_declared_semantics_matches_or_cast_additive"
            )
        provenance["plasma_state_semantics"] = semantics_migration
        if migrated_totals:
            existing = list(provenance.get("schema_migrations") or [])
            existing.append(
                {
                    "from_schema_version": source_schema_version,
                    "to_schema_version": SCHEMA_VERSION,
                    "strategy": "unified_species_totals_effective_ar_star_inclusive",
                    "migrated_utc": _utc_now(),
                }
            )
            provenance["schema_migrations"] = existing
    elif declared_semantics != PLASMA_STATE_SEMANTICS_VERSION:
        semantics_migration["strategy"] = (
            "metadata_only_species_totals_absent_in_source"
        )
        provenance["plasma_state_semantics"] = semantics_migration
    elif declared_semantics == PLASMA_STATE_SEMANTICS_VERSION:
        provenance.setdefault("plasma_state_semantics_version", declared_semantics)
    return PlasmaState(
        state_id=str(manifest["state_id"]),
        mode=str(manifest["mode"]),
        time_s=time_s,
        zones=zones,
        species_densities_m3=species,
        electron_density_m3=electron_density,
        electron_temperature_eV=electron_temperature,
        gas_pressure_Pa=gas_pressure,
        gas_temperature_K=gas_temperature,
        mean_electron_energy_eV=optional["mean_electron_energy_eV"],
        eedf=eedf,
        voltage_V=optional["voltage_V"],
        current_A=optional["current_A"],
        absorbed_power_W=optional["absorbed_power_W"],
        gas_density_m3=optional["gas_density_m3"],
        gas_internal_energy_density_J_m3=optional["gas_internal_energy_density_J_m3"],
        electron_groups=electron_groups,
        species_totals_m3=species_totals,
        level_populations_m3=level_populations,
        uncertainty=uncertainty,
        applicability=manifest.get("applicability", {}),
        provenance=provenance,
        schema_version=SCHEMA_VERSION,
    )
