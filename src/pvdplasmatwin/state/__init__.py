"""PlasmaState v0.2 contract: canonical species, EEDF, additive v0.2 fields and JSON+NPZ I/O."""

from pvdplasmatwin.state.eedf import (
    EEDF,
    EEDF_NORMALIZATION_TOLERANCE,
    maxwellian_eedf,
)
from pvdplasmatwin.state.io import (
    STATE_KIND,
    load_plasma_state,
    save_plasma_state,
    to_jsonable,
)
from pvdplasmatwin.state.plasma_state import (
    SCHEMA_VERSION,
    SUPPORTED_LOAD_SCHEMA_VERSIONS,
    VALID_MODES,
    PlasmaState,
    Zone,
)
from pvdplasmatwin.state.species import (
    ELECTRON_SPECIES_ID,
    PHASE1_OPTIONAL_SPECIES,
    PHASE1_REQUIRED_SPECIES,
    SPECIES_ALIASES,
    SPECIES_REGISTRY,
    SpeciesSpec,
    canonical_species_id,
    get_species_spec,
    is_known_species,
    phase1_species_issues,
)

__all__ = [
    "SCHEMA_VERSION",
    "SUPPORTED_LOAD_SCHEMA_VERSIONS",
    "VALID_MODES",
    "STATE_KIND",
    "EEDF",
    "EEDF_NORMALIZATION_TOLERANCE",
    "PlasmaState",
    "Zone",
    "maxwellian_eedf",
    "load_plasma_state",
    "save_plasma_state",
    "to_jsonable",
    "SPECIES_REGISTRY",
    "SPECIES_ALIASES",
    "SpeciesSpec",
    "ELECTRON_SPECIES_ID",
    "PHASE1_REQUIRED_SPECIES",
    "PHASE1_OPTIONAL_SPECIES",
    "canonical_species_id",
    "get_species_spec",
    "is_known_species",
    "phase1_species_issues",
]
