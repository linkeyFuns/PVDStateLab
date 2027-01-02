"""PlasmaState v0.2 contract: canonical species, EEDF, extended fields, validation and JSON+NPZ I/O."""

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
    PLASMA_STATE_SEMANTICS_VERSION,
    SCHEMA_VERSION,
    SPECIES_TOTALS_SEMANTICS,
    SUPPORTED_ELECTRON_GROUP_MODELS,
    SUPPORTED_LOAD_SCHEMA_VERSIONS,
    VALID_MODES,
    PlasmaState,
    Zone,
    recompute_unified_species_totals,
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
    "PLASMA_STATE_SEMANTICS_VERSION",
    "SPECIES_TOTALS_SEMANTICS",
    "SUPPORTED_ELECTRON_GROUP_MODELS",
    "SUPPORTED_LOAD_SCHEMA_VERSIONS",
    "VALID_MODES",
    "STATE_KIND",
    "EEDF",
    "EEDF_NORMALIZATION_TOLERANCE",
    "PlasmaState",
    "Zone",
    "recompute_unified_species_totals",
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
