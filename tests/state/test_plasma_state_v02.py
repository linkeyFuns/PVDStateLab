"""Phase 16C PlasmaState v0.2 contract and v0.1 load migration tests."""

from __future__ import annotations

import copy
import json

import pytest

from pvdplasmatwin.state import (
    SCHEMA_VERSION,
    SUPPORTED_LOAD_SCHEMA_VERSIONS,
    PlasmaState,
    Zone,
    load_plasma_state,
    save_plasma_state,
)


def _v02_state() -> PlasmaState:
    return PlasmaState(
        state_id="phase16c-v02-state",
        mode="B",
        time_s=[0.0],
        zones=[Zone(id="chamber", volume_m3=0.01, target_area_m2=0.005)],
        species_densities_m3={
            "Ar": [[1.0e20]],
            "Ar+": [[1.0e16]],
            "Ar*": [[2.0e14]],
            "Cu": [[1.0e15]],
            "Cu+": [[1.0e14]],
        },
        electron_density_m3=[[1.01e16]],
        electron_temperature_eV=[[2.5]],
        gas_pressure_Pa=[[0.5]],
        gas_temperature_K=[[300.0]],
        gas_density_m3=[[0.5 / (1.380649e-23 * 300.0)]],
        gas_internal_energy_density_J_m3=[
            [1.5 * (0.5 / (1.380649e-23 * 300.0)) * 1.380649e-23 * 300.0]
        ],
        electron_groups={
            "model": "two_group_effective",
            "hot_density_m3": [[1.0e15]],
            "cold_density_m3": [[9.1e15]],
            "hot_temperature_eV": [[7.0]],
            "cold_temperature_eV": [[2.0054945054945055]],
        },
        species_totals_m3={"Ar_total": [[1.0e20 + 1.0e16 + 2.0e14]], "metal_total_ion": [[1.0e14]]},
        level_populations_m3={"Cu": {"2S1_2_ground": [[1.0e15]], "2D5_2": [[2.0e13]]}},
    )


def test_state_v02_migrates_v01_and_validates_extensions(tmp_path):
    state = _v02_state()
    assert state.schema_version == SCHEMA_VERSION == "0.2.0"
    assert SUPPORTED_LOAD_SCHEMA_VERSIONS == ("0.1.0", "0.2.0")
    state.validate()
    manifest_path = save_plasma_state(state, tmp_path / "state.json")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["schema_version"] == "0.2.0"
    assert "electron_groups" in manifest and "level_populations" in manifest
    loaded = load_plasma_state(manifest_path)
    assert loaded.species_totals_m3["Ar_total"][0, 0] == pytest.approx(1.0e20 + 1.0e16 + 2.0e14)
    assert loaded.level_populations_m3["Cu"]["2D5_2"][0, 0] == pytest.approx(2.0e13)
    assert loaded.electron_groups["hot_density_m3"][0, 0] == pytest.approx(1.0e15)

    legacy_manifest = copy.deepcopy(manifest)
    legacy_manifest["schema_version"] = "0.1.0"
    for key in ("electron_groups", "species_totals", "level_populations"):
        legacy_manifest.pop(key, None)
    for key in ("gas_density_m3", "gas_internal_energy_density_J_m3"):
        legacy_manifest["fields"].pop(key, None)
    legacy_path = tmp_path / "legacy_state.json"
    legacy_path.write_text(json.dumps(legacy_manifest), encoding="utf-8")
    migrated = load_plasma_state(legacy_path)
    assert migrated.schema_version == "0.2.0"
    assert migrated.gas_density_m3 is None
    assert migrated.species_totals_m3 == {}
    migrations = migrated.provenance["schema_migrations"]
    assert migrations[-1]["from_schema_version"] == "0.1.0"
    assert migrations[-1]["to_schema_version"] == "0.2.0"
    assert migrations[-1]["strategy"] == "additive_optional_extensions_absent_in_source"


def test_state_v02_rejects_invalid_gas_groups_levels_and_strict_json(tmp_path):
    density = 0.5 / (1.380649e-23 * 300.0)
    with pytest.raises(ValueError, match="ideal-gas"):
        PlasmaState(
            state_id="bad-gas",
            mode="A",
            time_s=[0.0],
            zones=[Zone(id="chamber", volume_m3=0.01)],
            species_densities_m3={"Ar": [[1.0e20]], "Ar+": [[1.0e16]]},
            electron_density_m3=[[1.0e16]],
            electron_temperature_eV=[[2.0]],
            gas_pressure_Pa=1.0,
            gas_temperature_K=300.0,
            gas_density_m3=[[density]],
        )

    with pytest.raises(ValueError, match="Ar\\*"):
        PlasmaState(
            state_id="ar-star-level",
            mode="A",
            time_s=[0.0],
            zones=[Zone(id="chamber", volume_m3=0.01)],
            species_densities_m3={"Ar": [[1.0e20]], "Ar+": [[1.0e16]], "Ar*": [[1.0e14]]},
            electron_density_m3=[[1.0e16]],
            electron_temperature_eV=[[2.0]],
            gas_pressure_Pa=0.5,
            gas_temperature_K=300.0,
            level_populations_m3={"Ar*": {"Ar*_effective": [[1.0e14]]}},
        )

    with pytest.raises(ValueError, match="electron_groups"):
        PlasmaState(
            state_id="bad-groups",
            mode="A",
            time_s=[0.0],
            zones=[Zone(id="chamber", volume_m3=0.01)],
            species_densities_m3={"Ar": [[1.0e20]], "Ar+": [[1.0e16]]},
            electron_density_m3=[[1.0e16]],
            electron_temperature_eV=[[2.0]],
            gas_pressure_Pa=0.5,
            gas_temperature_K=300.0,
            electron_groups={
                "model": "two_group_effective",
                "hot_density_m3": [[1.0e16]],
                "cold_density_m3": [[1.0e16]],
                "hot_temperature_eV": [[8.0]],
                "cold_temperature_eV": [[2.0]],
            },
        )

    with pytest.raises(ValueError, match="unsupported key"):
        PlasmaState(
            state_id="unknown-group-key",
            mode="A",
            time_s=[0.0],
            zones=[Zone(id="chamber", volume_m3=0.01)],
            species_densities_m3={"Ar": [[1.0e20]], "Ar+": [[1.0e16]]},
            electron_density_m3=[[1.0e16]],
            electron_temperature_eV=[[2.0]],
            gas_pressure_Pa=0.5,
            gas_temperature_K=300.0,
            electron_groups={
                "model": "two_group_effective",
                "hot_density_m3": [[1.0e15]],
                "cold_density_m3": [[9.0e15]],
                "hot_temperature_eV": [[8.0]],
                "cold_temperature_eV": [[2.0]],
                "unexpected_extra_group": [[1.0e14]],
            },
        )

    state = _v02_state()
    manifest_path = save_plasma_state(state, tmp_path / "strict.json")
    text = manifest_path.read_text(encoding="utf-8").replace('"mode": "B"', '"mode": "B", "bad": NaN', 1)
    strict_path = tmp_path / "strict_nan.json"
    strict_path.write_text(text, encoding="utf-8")
    with pytest.raises(ValueError, match="non-finite JSON"):
        load_plasma_state(strict_path)
