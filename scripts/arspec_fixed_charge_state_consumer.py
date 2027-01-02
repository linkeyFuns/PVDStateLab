"""Read-only fixed-charge-state ArSpecTwin spectrum consumer (Phase 16B protocol).

Run with the ArSpecTwin Python environment. This script never modifies the
ArSpecTwin repository; it reads a versioned arspec_cr_request file, loads the
existing local ArSpecTwin dataset, imposes exact Ar I / Ar II population
constraints by replacing one steady-state balance row per species block, and
reports residual/charge-state/quasi-neutrality diagnostics plus thin line
radiances. Ar III levels are excluded (population fixed to zero).

Request versions 0.1.0 and 0.2.0 are accepted. Version 0.2.0 requests produce a
0.2.0 response with strict request identity, data-version, applicability-domain,
complete mixed-background ion charge ledger and constraint-residual versus
replaced-equation external-source/sink separation. Background ions (for example
Al+ or Cu+ in a mixed Ar-Al/Cu discharge) are preserved in the charge ledger and
in the true electron density but are never turned into metal CR or metal
spectral lines.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import numbers
import sys
from pathlib import Path
from typing import Any

import numpy as np

REQUEST_SCHEMA = "arspec_cr_request"
SUPPORTED_REQUEST_VERSIONS = ("0.1.0", "0.2.0")
RESPONSE_SCHEMA = "arspec_fixed_charge_state_spectrum"
CONSUMER_VERSION = "0.2.0"
FINGERPRINT_SCHEMA = "pvdplasmatwin_content_fingerprints_v1"
EEDF_POLICIES = (
    "auto_strict",
    "acknowledged_mean_temperature_approximation",
    "require_tabulated_eedf",
    "require_two_group_effective",
)
EXACT_ION_CHARGES = {"Al+": 1, "Cu+": 1, "Ar+": 1}


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--request", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--asset-root", required=True, type=Path)
    parser.add_argument("--model-id", default="crv13_mcelroy45_r494_integrated_research_candidate")
    parser.add_argument("--record-index", type=int, default=0)
    parser.add_argument("--temperature-policy", default="continuous_upsilon_logte_v1")
    parser.add_argument("--eedf-policy", default="auto_strict", choices=list(EEDF_POLICIES))
    parser.add_argument("--min-nm", type=float, default=300.0)
    parser.add_argument("--max-nm", type=float, default=900.0)
    parser.add_argument("--los-m", type=float, default=0.05)
    parser.add_argument("--arspectwin-src", type=Path, default=None)
    parser.add_argument("--target-tolerance", type=float, default=1.0e-8)
    return parser.parse_args()


def _reject_json_constant(token: str) -> Any:
    raise ValueError(f"non-finite JSON numeric constant {token!r} is not allowed")


def _loads_strict(text: str) -> Any:
    return json.loads(text, parse_constant=_reject_json_constant)


def _assert_finite_payload(value: Any, path: str = "payload") -> None:
    if value is None or isinstance(value, (str, bool)):
        return
    if isinstance(value, numbers.Real):
        if not math.isfinite(float(value)):
            raise SystemExit(f"non-finite numeric value at {path}")
        return
    if isinstance(value, dict):
        for key, item in value.items():
            _assert_finite_payload(item, f"{path}.{key}")
        return
    if isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            _assert_finite_payload(item, f"{path}[{index}]")
        return
    raise SystemExit(f"unsupported payload type at {path}: {type(value).__name__}")


def _request_content_sha256(payload: dict[str, Any]) -> str:
    canonical = {key: value for key, value in payload.items() if key != "request_content_sha256"}
    text = json.dumps(canonical, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()




def _sha256_file(path: Path) -> str | None:
    if not path.is_file():
        return None
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(4 * 1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _canonical_sha256(payload: Any) -> str:
    text = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _python_tree_sha256(package_dir: Path) -> tuple[str | None, int]:
    digest = hashlib.sha256()
    files = sorted(package_dir.rglob("*.py"), key=lambda item: item.relative_to(package_dir).as_posix())
    for item in files:
        rel = item.relative_to(package_dir).as_posix()
        digest.update(rel.encode("utf-8"))
        digest.update(b"\x00")
        digest.update(str(_sha256_file(item)).encode("ascii"))
        digest.update(b"\n")
    return (digest.hexdigest() if files else None, len(files))


def _arspectwin_code_fingerprint(arspectwin_src: Path | None) -> dict[str, Any]:
    import arspectwin

    package_file = Path(arspectwin.__file__).resolve()
    package_dir = package_file.parent
    project_root = package_dir.parents[1] if package_dir.parent.name == "src" else package_dir.parent
    version = getattr(arspectwin, "__version__", None)
    if not version:
        pyproject = project_root / "pyproject.toml"
        if pyproject.is_file():
            import re

            match = re.search(
                r'(?m)^\s*version\s*=\s*["\']([^"\']+)["\']',
                pyproject.read_text(encoding="utf-8"),
            )
            if match:
                version = match.group(1)
    code_sha, file_count = _python_tree_sha256(package_dir)
    provided_checked = False
    provided_matches: bool | None = None
    if arspectwin_src is not None:
        candidate = Path(arspectwin_src)
        candidate_package: Path | None = None
        if candidate.is_dir():
            for option in (candidate / "arspectwin", candidate / "src" / "arspectwin", candidate):
                if option.is_dir() and any(option.glob("*.py")):
                    candidate_package = option
                    break
        if candidate_package is not None:
            provided_checked = True
            provided_sha, _ = _python_tree_sha256(candidate_package)
            provided_matches = bool(provided_sha is not None and provided_sha == code_sha)
    return {
        "version": str(version) if version else None,
        "code_sha256": code_sha,
        "python_file_count": file_count,
        "provided_src_checked": provided_checked,
        "provided_src_matches_active": provided_matches,
    }


def _resolve_legacy_v01_eedf_context(policy: str) -> dict[str, Any]:
    if policy not in EEDF_POLICIES:
        raise SystemExit(f"unsupported eedf policy {policy!r}; allowed: {EEDF_POLICIES}")
    if policy == "require_tabulated_eedf":
        raise SystemExit(
            "legacy v0.1 request has no tabulated EEDF support; "
            "require_tabulated_eedf selected and this consumer does not consume tabulated EEDF"
        )
    if policy == "require_two_group_effective":
        raise SystemExit(
            "legacy v0.1 request has no two-group electron data; require_two_group_effective selected"
        )
    return {
        "protocol_active": False,
        "representation": "legacy_v0_1_request",
        "tabulated_eedf_available": False,
        "electron_groups_available": False,
        "electron_groups_model": None,
        "policy": policy,
        "warnings": [
            "legacy v0.1 request has no phase16c_v1 EEDF protocol; scalar mean-temperature "
            f"approximation applied under policy {policy}"
        ],
        "explicit_approximation_acknowledged": True,
    }


def _validate_and_resolve_eedf_protocol(
    request: dict[str, Any],
    record: dict[str, Any],
    policy: str,
) -> dict[str, Any]:
    """Strictly validate EEDF/groups request fields and resolve no-silent-ignore policy."""
    if policy not in EEDF_POLICIES:
        raise SystemExit(f"unsupported eedf policy {policy!r}; allowed: {EEDF_POLICIES}")
    eedf = request.get("eedf")
    if not isinstance(eedf, dict):
        raise SystemExit("request eedf must be a mapping")
    protocol_active = eedf.get("protocol_version") == "phase16c_v1"
    raw_available = eedf.get("available")
    if raw_available is not None and not isinstance(raw_available, bool):
        raise SystemExit("request eedf.available must be boolean")
    tabulated_available = raw_available is True
    groups_available = False
    model = None
    if not protocol_active:
        if isinstance(record.get("electron_groups"), dict):
            raise SystemExit(
                "record declares electron_groups without eedf.protocol_version='phase16c_v1'"
            )
        if policy == "require_tabulated_eedf":
            raise SystemExit(
                "legacy request without phase16c_v1 EEDF protocol cannot satisfy require_tabulated_eedf; "
                "this consumer does not consume tabulated EEDF samples"
            )
        if policy == "require_two_group_effective":
            raise SystemExit(
                "legacy request without phase16c_v1 EEDF protocol has no two-group electron data; "
                "require_two_group_effective selected"
            )
        if policy == "auto_strict" and tabulated_available:
            raise SystemExit(
                "legacy request provides tabulated EEDF support; auto_strict refuses silent "
                "single-temperature collapse. Pass --eedf-policy "
                "acknowledged_mean_temperature_approximation to explicitly record the approximation."
            )
        if tabulated_available:
            warning = (
                "legacy request without phase16c_v1 EEDF protocol provides tabulated EEDF support; "
                "single-temperature model evaluation is an explicitly acknowledged "
                "mean-temperature approximation, not consumption of the full EEDF"
            )
        else:
            warning = (
                "legacy request without phase16c_v1 EEDF protocol; scalar mean-temperature "
                "distribution assumed"
            )
        return {
            "protocol_active": False,
            "representation": "legacy_unclassified",
            "tabulated_eedf_available": tabulated_available,
            "electron_groups_available": False,
            "electron_groups_model": None,
            "policy": policy,
            "warnings": [warning],
            "explicit_approximation_acknowledged": bool(
                policy == "acknowledged_mean_temperature_approximation"
                or not tabulated_available
            ),
        }
    representation = eedf.get("representation")
    allowed = (
        "tabulated_eedf",
        "two_group_effective",
        "scalar_mean_temperature_only",
        "tabulated_eedf_plus_two_group_effective",
    )
    if representation not in allowed:
        raise SystemExit(f"eedf.representation invalid: {representation!r}")
    if eedf.get("tabulated_eedf_available") is not tabulated_available or eedf.get(
        "tabulated_eedf_real_support"
    ) is not tabulated_available:
        raise SystemExit("eedf tabulated support flags inconsistent")
    groups_available = eedf.get("electron_groups_available") is True
    if eedf.get("electron_groups_available") not in (True, False):
        raise SystemExit("eedf.electron_groups_available must be boolean")
    if eedf.get("electron_groups_real_support") is not groups_available:
        raise SystemExit("eedf.electron_groups_real_support must match availability")
    expected_representation = (
        "tabulated_eedf_plus_two_group_effective"
        if tabulated_available and groups_available
        else "tabulated_eedf"
        if tabulated_available
        else "two_group_effective"
        if groups_available
        else "scalar_mean_temperature_only"
    )
    if representation != expected_representation:
        raise SystemExit(
            f"eedf.representation={representation!r} inconsistent with support flags; expected {expected_representation!r}"
        )
    if eedf.get("single_temperature_consumers_must_not_silently_ignore_groups") is not True:
        raise SystemExit("request must forbid silent electron-group ignoring")
    if eedf.get("single_temperature_consumers_must_record_approximation") is not True:
        raise SystemExit("request must require explicit mean-temperature approximation recording")
    if eedf.get("single_temperature_approx_is_real_eedf_support") is not False:
        raise SystemExit("single-temperature approximation must not be marked as real EEDF support")
    if eedf.get("scalar_mean_electron_temperature_available") is not True:
        raise SystemExit("scalar mean electron temperature must be available")
    record_eedf = record.get("eedf")
    if not isinstance(record_eedf, dict):
        raise SystemExit("record eedf summary missing")
    for key, expected in (
        ("protocol_version", "phase16c_v1"),
        ("representation", representation),
        ("tabulated_eedf_available", tabulated_available),
        ("electron_groups_available", groups_available),
        ("scalar_mean_temperature_available", True),
    ):
        if record_eedf.get(key) != expected:
            raise SystemExit(f"record eedf.{key} inconsistent with top-level eedf")
    if record_eedf.get("available") is not tabulated_available:
        raise SystemExit("record eedf.available inconsistent with top-level eedf")
    record_groups = record.get("electron_groups")
    if not isinstance(record_groups, dict):
        raise SystemExit("record electron_groups mapping missing in phase16c_v1 request")
    if groups_available:
        top_groups = eedf.get("electron_groups")
        if not isinstance(top_groups, dict) or top_groups.get("available") is not True:
            raise SystemExit("top-level eedf.electron_groups declaration missing")
        if record_groups.get("available") is not True:
            raise SystemExit("record electron_groups.available must be true")
        model = record_groups.get("model")
        if model != top_groups.get("model") or model != "two_group_effective":
            raise SystemExit("electron_groups.model inconsistent")
        if record_groups.get("real_group_support") is not True or record_groups.get("is_single_mean_temperature") is not False:
            raise SystemExit("electron_groups support flags inconsistent")
        if record_eedf.get("electron_groups_model") != model:
            raise SystemExit("record eedf.electron_groups_model inconsistent")
        ne = float(record["electron_density_m3"])
        te = float(record["electron_temperature_eV"])
        vals = {}
        for key in ("hot_density_m3", "cold_density_m3", "hot_temperature_eV", "cold_temperature_eV"):
            if key not in record_groups:
                raise SystemExit(f"record electron_groups missing {key}")
            value = float(record_groups[key])
            if not math.isfinite(value) or value < 0.0:
                raise SystemExit(f"record electron_groups.{key} must be finite >= 0")
            vals[key] = value
        if (vals["hot_density_m3"] > 0.0 and vals["hot_temperature_eV"] <= 0.0) or (
            vals["cold_density_m3"] > 0.0 and vals["cold_temperature_eV"] <= 0.0
        ):
            raise SystemExit("electron group temperature must be > 0 where group density > 0")
        if abs(vals["hot_density_m3"] + vals["cold_density_m3"] - ne) > 1.0e-6 * max(ne, 1.0e-30):
            raise SystemExit("electron_groups densities do not close to electron_density_m3")
        weighted = (
            vals["hot_density_m3"] * vals["hot_temperature_eV"]
            + vals["cold_density_m3"] * vals["cold_temperature_eV"]
        ) / max(ne, 1.0e-30)
        if abs(weighted - te) > 1.0e-6 * max(te, 1.0e-30):
            raise SystemExit("electron_groups density-weighted temperature does not close to electron_temperature_eV")
        if record_groups.get("closure_ok") is not True:
            raise SystemExit("electron_groups.closure_ok must be true")
        if "hot_energy_density_J_m3" in record_groups or "cold_energy_density_J_m3" in record_groups:
            if "hot_energy_density_J_m3" not in record_groups or "cold_energy_density_J_m3" not in record_groups:
                raise SystemExit("electron_groups must provide both energy densities or neither")
            expected_hot = 1.5 * 1.602176634e-19 * vals["hot_density_m3"] * vals["hot_temperature_eV"]
            expected_cold = 1.5 * 1.602176634e-19 * vals["cold_density_m3"] * vals["cold_temperature_eV"]
            if abs(float(record_groups["hot_energy_density_J_m3"]) - expected_hot) > 1.0e-6 * max(expected_hot, 1.0e-30):
                raise SystemExit("hot_energy_density_J_m3 inconsistent with group density/temperature")
            if abs(float(record_groups["cold_energy_density_J_m3"]) - expected_cold) > 1.0e-6 * max(expected_cold, 1.0e-30):
                raise SystemExit("cold_energy_density_J_m3 inconsistent with group density/temperature")
    else:
        if record_groups.get("available") is not False:
            raise SystemExit("record electron_groups must be unavailable when top-level groups unavailable")
        if record_eedf.get("electron_groups_model") is not None:
            raise SystemExit("record eedf.electron_groups_model must be null when groups unavailable")

    if policy == "require_tabulated_eedf":
        raise SystemExit(
            "this fixed-charge-state ArSpecTwin consumer evaluates its CR model through a single-temperature "
            "policy and does not consume tabulated EEDF samples; refusing to silently ignore or pretend support"
        )
    if policy == "require_two_group_effective":
        if not groups_available:
            raise SystemExit("request has no two-group electron data but require_two_group_effective selected")
        raise SystemExit(
            "this ArSpecTwin CR matrix evaluator consumes one electron temperature and cannot evaluate a "
            "two-group distribution; refusing silent collapse to mean temperature"
        )
    warnings: list[str] = []
    if groups_available or tabulated_available:
        if policy == "auto_strict":
            raise SystemExit(
                "request provides real two-group/tabulated electron support; auto_strict refuses silent "
                "single-temperature use. Pass --eedf-policy acknowledged_mean_temperature_approximation "
                "to explicitly record the approximation, or require_two_group_effective/require_tabulated_eedf "
                "to reject unsupported consumption."
            )
        warnings.append(
            "real electron distribution support present (tabulated_eedf_available="
            f"{tabulated_available}, electron_groups_available={groups_available}) but this consumer evaluates "
            "a single Maxwellian via temperature_policy; result is an explicitly acknowledged mean-temperature "
            "approximation, not consumption of the full EEDF/groups"
        )
    explicit = bool(
        policy == "acknowledged_mean_temperature_approximation"
        or (not groups_available and not tabulated_available)
    )
    return {
        "protocol_active": True,
        "representation": representation,
        "tabulated_eedf_available": tabulated_available,
        "electron_groups_available": groups_available,
        "electron_groups_model": model,
        "policy": policy,
        "warnings": warnings,
        "explicit_approximation_acknowledged": explicit,
    }


def _ion_charge(species_id: str) -> int:
    if species_id in EXACT_ION_CHARGES:
        return EXACT_ION_CHARGES[species_id]
    raise SystemExit(f"unsupported background ion species {species_id!r}")


def _background_ion_densities(record: dict[str, Any]) -> dict[str, float]:
    raw = record.get("background_ion_densities_m3")
    if raw is None:
        return {}
    if not isinstance(raw, dict):
        raise SystemExit("background_ion_densities_m3 must be a mapping")
    result: dict[str, float] = {}
    for species_id, density_raw in sorted(raw.items()):
        if species_id == "Ar+":
            raise SystemExit("background_ion_densities_m3 must not include Ar+")
        _ion_charge(str(species_id))
        density = float(density_raw)
        if not math.isfinite(density) or density < 0.0:
            raise SystemExit(f"invalid background ion density for {species_id!r}")
        result[str(species_id)] = density
    return result


def _validate_request_identity_and_ledger(
    request: dict[str, Any],
    record: dict[str, Any],
    request_version: str,
) -> tuple[str | None, dict[str, float], float, float]:
    ne_m3 = float(record["electron_density_m3"])
    ar_ion_target = float(record["ar_ion_m3"])
    background = _background_ion_densities(record)
    background_charge = sum(float(_ion_charge(sid)) * density for sid, density in background.items())
    ar_charge = ar_ion_target  # Ar III is fixed to zero in this consumer
    total_charge = ar_charge + background_charge
    if not math.isfinite(ne_m3) or ne_m3 <= 0.0:
        raise SystemExit("request electron_density_m3 must be finite and > 0")
    if abs(total_charge - ne_m3) / max(ne_m3, 1.0e-30) > 1.0e-6:
        raise SystemExit(
            "request complete ion charge ledger is not neutral with true electron_density_m3: "
            f"total_ion_charge={total_charge:.6e} ne={ne_m3:.6e}"
        )
    if request_version != "0.2.0":
        return None, background, background_charge, ar_charge
    declared_hash = request.get("request_content_sha256")
    if not isinstance(declared_hash, str) or len(declared_hash) != 64:
        raise SystemExit("request_content_sha256 missing or invalid in v0.2 request")
    computed_hash = _request_content_sha256(request)
    if computed_hash != declared_hash:
        raise SystemExit("request_content_sha256 does not match request content")
    if record.get("ar_star_is_spectroscopic_level") is not False:
        raise SystemExit("Ar* must not be declared a spectroscopic level")
    if record.get("metal_cr_included") is not False or request.get("mapping", {}).get("metal_cr_included") is not False:
        raise SystemExit("metal CR is explicitly excluded from this fixed-charge-state consumer")
    ledger = record.get("charge_ledger_m3")
    if not isinstance(ledger, dict) or not isinstance(ledger.get("ion_densities_m3"), dict):
        raise SystemExit("v0.2 request record must include a complete charge_ledger_m3")
    if ledger.get("includes_all_state_ions") is not True or ledger.get("ar_star_in_charge_ledger") is not False:
        raise SystemExit("v0.2 request charge ledger flags are inconsistent")
    if ledger.get("electron_density_m3") != ne_m3 and abs(
        float(ledger.get("electron_density_m3")) - ne_m3
    ) > 1.0e-6 * max(ne_m3, 1.0e-30):
        raise SystemExit("request charge ledger electron_density_m3 does not match true ne")
    request_ions = ledger["ion_densities_m3"]
    if set(request_ions.keys()) != ({*background.keys(), "Ar+"}):
        raise SystemExit("request charge ledger ion keys must be Ar+ plus all background ions")
    if abs(float(request_ions.get("Ar+", 0.0)) - ar_ion_target) > 1.0e-6 * max(ar_ion_target, 1.0e-30):
        raise SystemExit("request charge ledger Ar+ density does not match ar_ion_m3")
    recomputed_ledger_charge = 0.0
    for species_id, density_raw in request_ions.items():
        density = float(density_raw)
        charge = _ion_charge(str(species_id))
        if species_id in background:
            expected = background[str(species_id)]
            if abs(density - expected) > 1.0e-6 * max(expected, 1.0e-30):
                raise SystemExit(f"request charge ledger density mismatch for {species_id!r}")
        recomputed_ledger_charge += float(charge) * density
    if abs(float(ledger.get("total_ion_charge_density_m3", recomputed_ledger_charge)) - recomputed_ledger_charge) > 1.0e-6 * max(recomputed_ledger_charge, 1.0e-30):
        raise SystemExit("request charge ledger total_ion_charge_density_m3 is inconsistent")
    return declared_hash, background, background_charge, ar_charge


def _load_arspectwin_modules(arspectwin_src: Path | None):
    if arspectwin_src is not None:
        sys.path.insert(0, str(arspectwin_src))
    from arspectwin.kinetics.atomic_dataset_solver import (
        _dataset_component_matrices_with_diagnostics,
        _dataset_matrix,
    )
    from arspectwin.simulate.cr_research import load_cr_research_model
    from arspectwin.spectra.cr_observables import KEY_LINES, thin_line_radiances

    return (
        load_cr_research_model,
        _dataset_component_matrices_with_diagnostics,
        _dataset_matrix,
        thin_line_radiances,
        KEY_LINES,
    )


def main() -> int:
    args = _parse_args()
    if not (math.isfinite(float(args.min_nm)) and math.isfinite(float(args.max_nm))) or not (0.0 < float(args.min_nm) < float(args.max_nm)):
        raise SystemExit("wavelength range must satisfy 0 < min_nm < max_nm")
    if not math.isfinite(float(args.los_m)) or float(args.los_m) <= 0.0:
        raise SystemExit("los_m must be finite and > 0")
    if not math.isfinite(float(args.target_tolerance)) or float(args.target_tolerance) <= 0.0:
        raise SystemExit("target_tolerance must be finite and > 0")
    if args.record_index < 0:
        raise SystemExit("record index out of range")

    request = _loads_strict(args.request.read_text(encoding="utf-8"))
    if not isinstance(request, dict):
        raise SystemExit("request must be a JSON object")
    _assert_finite_payload(request, "request")
    if request.get("schema") != REQUEST_SCHEMA or str(request.get("schema_version")) not in SUPPORTED_REQUEST_VERSIONS:
        raise SystemExit(f"request must be {REQUEST_SCHEMA} with version in {SUPPORTED_REQUEST_VERSIONS}")
    if request.get("mapping", {}).get("ar_star_is_spectroscopic_level") is not False:
        raise SystemExit("Ar* must not be declared a spectroscopic level")
    if request.get("mapping", {}).get("ar_excited_level_populations_m3") is not None:
        raise SystemExit("effective/excited Ar level populations must not be mapped as spectroscopic levels")
    request_version = str(request.get("schema_version"))
    response_version = "0.2.0" if request_version == "0.2.0" else "0.1.0"
    records = request.get("records") or []
    if not (0 <= args.record_index < len(records)):
        raise SystemExit("record index out of range")
    record = records[args.record_index]
    if record.get("ar_star_is_spectroscopic_level") is not False:
        raise SystemExit("Ar* must not be declared a spectroscopic level")
    if request.get("mapping", {}).get("metal_cr_included") is not None or request_version == "0.2.0":
        if request.get("mapping", {}).get("metal_cr_included") is not False and request_version == "0.2.0":
            raise SystemExit("metal_cr_included must be false")

    te_eV = float(record["electron_temperature_eV"])
    ne_m3 = float(record["electron_density_m3"])
    ar_i_target = float(record["ar_ground_m3"])
    ar_ii_target = float(record["ar_ion_m3"])
    total_requested = float(record["total_ar_m3"])
    ar_star = record.get("ar_star_effective_lumped_m3")
    ar_star_m3 = 0.0 if ar_star is None else float(ar_star)
    if not math.isfinite(te_eV) or te_eV <= 0.0:
        raise SystemExit("electron_temperature_eV must be finite and > 0")
    for name, value in (
        ("ar_ground_m3", ar_i_target),
        ("ar_ion_m3", ar_ii_target),
        ("total_ar_m3", total_requested),
        ("ar_star_effective_lumped_m3", ar_star_m3),
    ):
        if not math.isfinite(value) or value < 0.0:
            raise SystemExit(f"{name} must be finite and >= 0")
    if request_version == "0.2.0":
        time_s = float(record.get("time_s", 0.0))
        if not math.isfinite(time_s):
            raise SystemExit("record time_s must be finite")
    declared_hash, background_densities, background_charge, _ = _validate_request_identity_and_ledger(
        request, record, request_version
    )
    if request_version == "0.2.0":
        eedf_context = _validate_and_resolve_eedf_protocol(request, record, args.eedf_policy)
    else:
        eedf_context = _resolve_legacy_v01_eedf_context(args.eedf_policy)
    background_species = [
        {
            "species_id": species_id,
            "charge": int(_ion_charge(species_id)),
            "density_m3": float(density),
            "role": "inactive_background_ion_preserved_in_charge_ledger_not_solved",
            "metal_cr_included": False,
        }
        for species_id, density in sorted(background_densities.items())
    ]
    background_ids = sorted(background_densities.keys())

    (
        load_cr_research_model,
        component_matrices,
        dataset_matrix,
        thin_line_radiances,
        key_line_specs,
    ) = _load_arspectwin_modules(args.arspectwin_src)

    model = load_cr_research_model(args.model_id, asset_root=args.asset_root)
    dataset = model.dataset
    dataset_sha = str(model.entry.get("dataset_sha256"))
    model_id_out = str(model.entry.get("model_id", args.model_id))
    asset_root = Path(args.asset_root)
    dataset_file: Path | None = None
    for candidate in (
        asset_root / model_id_out / "dataset.json",
        asset_root / str(args.model_id) / "dataset.json",
        asset_root / "dataset.json",
    ):
        if candidate.is_file():
            dataset_file = candidate
            break
    if dataset_file is None:
        raise SystemExit(
            "dataset.json not found under asset_root for model; cannot verify actual data content hash"
        )
    dataset_sha_actual = _sha256_file(dataset_file)
    if not dataset_sha_actual or not dataset_sha or len(dataset_sha) != 64:
        raise SystemExit("dataset_sha256 missing/invalid; cannot verify actual dataset content hash")
    if dataset_sha_actual != dataset_sha:
        raise SystemExit(
            "dataset content hash mismatch: declared dataset_sha256="
            f"{dataset_sha} actual={dataset_sha_actual}"
        )
    try:
        dataset_rel_path = dataset_file.resolve().relative_to(asset_root.resolve()).as_posix()
    except ValueError:
        dataset_rel_path = dataset_file.name
    dataset_file_bytes = int(dataset_file.stat().st_size)
    arspec_fp = _arspectwin_code_fingerprint(args.arspectwin_src)
    if arspec_fp.get("provided_src_checked") and arspec_fp.get("provided_src_matches_active") is False:
        raise SystemExit(
            "--arspectwin-src does not match the active imported arspectwin package code fingerprint"
        )
    model_asset_version_raw = (
        model.entry.get("version_label")
        or model.entry.get("asset_id")
        or model.entry.get("model_id")
        or model_id_out
    )
    model_asset_version = str(model_asset_version_raw)
    model_asset_id = (
        None if model.entry.get("asset_id") is None else str(model.entry.get("asset_id"))
    )
    raw_temp_bounds = model.entry.get("temperature_bounds_eV")
    model_temp_bounds: list[float] | None = None
    if isinstance(raw_temp_bounds, (list, tuple)) and len(raw_temp_bounds) == 2:
        try:
            lo_bound = float(raw_temp_bounds[0])
            hi_bound = float(raw_temp_bounds[1])
            if math.isfinite(lo_bound) and math.isfinite(hi_bound) and 0.0 < lo_bound < hi_bound:
                model_temp_bounds = [lo_bound, hi_bound]
        except (TypeError, ValueError):
            model_temp_bounds = None
    validity_domain: dict[str, Any] | None = None
    domain_status = "not_declared_by_spectral_dataset"
    domain_ok = True
    domain_warnings: list[str] = []
    if model_temp_bounds is not None:
        validity_domain = {"electron_temperature_eV": list(model_temp_bounds)}
        if model_temp_bounds[0] <= te_eV <= model_temp_bounds[1]:
            domain_status = "within_declared_validity_domain"
        else:
            domain_status = "outside_declared_validity_domain"
            domain_ok = False
            domain_warnings.append(
                f"input electron_temperature_eV={te_eV:.6e} is outside model dataset temperature bounds "
                f"[{model_temp_bounds[0]:.6e}, {model_temp_bounds[1]:.6e}]"
            )
    else:
        domain_warnings.append(
            "spectral validity domain is not declared by the local ArSpecTwin dataset/model; "
            "this response is a simulation assumption only and does not assert experimental validation"
        )
    consumer_script_sha = _sha256_file(Path(__file__).resolve())
    if not consumer_script_sha:
        raise SystemExit("unable to compute consumer script content hash")
    consumer_config_fingerprint_payload = {
        "consumer_version": CONSUMER_VERSION,
        "consumer_script_sha256": consumer_script_sha,
        "arspectwin_code_version": arspec_fp.get("version"),
        "arspectwin_code_sha256": arspec_fp.get("code_sha256"),
        "model_id": model_id_out,
        "model_asset_id": model_asset_id,
        "model_asset_version": model_asset_version,
        "model_temperature_bounds_eV": model_temp_bounds,
        "dataset_sha256_declared": dataset_sha,
        "dataset_sha256_actual": dataset_sha_actual,
        "temperature_policy": args.temperature_policy,
        "eedf_policy": args.eedf_policy,
        "min_nm": float(args.min_nm),
        "max_nm": float(args.max_nm),
        "los_m": float(args.los_m),
        "target_tolerance": float(args.target_tolerance),
        "wavelength_range_nm": [float(args.min_nm), float(args.max_nm)],
        "request_schema_version": request_version,
    }
    config_fingerprint = _canonical_sha256(consumer_config_fingerprint_payload)
    fingerprints = {
        "schema": FINGERPRINT_SCHEMA,
        "consumer": "pvd_fixed_charge_state_read_only_reader",
        "consumer_version": CONSUMER_VERSION,
        "consumer_script_sha256": consumer_script_sha,
        "arspectwin_code_version": arspec_fp.get("version"),
        "arspectwin_code_sha256": arspec_fp.get("code_sha256"),
        "arspectwin_python_file_count": int(arspec_fp.get("python_file_count") or 0),
        "arspectwin_provided_src_checked": bool(arspec_fp.get("provided_src_checked")),
        "arspectwin_provided_src_matches_active": arspec_fp.get("provided_src_matches_active"),
        "model_id": model_id_out,
        "model_asset_id": model_asset_id,
        "model_asset_version": model_asset_version,
        "model_temperature_bounds_eV": model_temp_bounds,
        "dataset_sha256_declared": dataset_sha,
        "dataset_sha256_actual": dataset_sha_actual,
        "dataset_sha256_verified": True,
        "dataset_file_relative_path": dataset_rel_path,
        "dataset_file_bytes": dataset_file_bytes,
        "config_fingerprint": config_fingerprint,
        "eedf_policy": args.eedf_policy,
    }
    state_ids, matrices, _eval_diag, _evaluations = component_matrices(
        dataset,
        te_eV,
        temperature_policy=args.temperature_policy,
    )
    matrix = dataset_matrix(matrices, ne_m3)
    levels = {level.level_id: level for level in dataset.snapshot.levels}
    level_species = [str(level.species) for level in dataset.snapshot.levels]
    side = {sid: idx for idx, sid in enumerate(state_ids)}
    species_by_state = [level_species[side[sid]] if side[sid] < len(level_species) else "" for sid in state_ids]

    selected = [idx for idx, sp in enumerate(species_by_state) if sp in ("ArI", "ArII")]
    selected_ids = [state_ids[idx] for idx in selected]
    reduced = matrix[np.ix_(selected, selected)]
    reduced_species = [species_by_state[idx] for idx in selected]
    constrained = reduced.copy()
    rhs = np.zeros(len(selected), dtype=np.float64)
    targets = {"ArI": ar_i_target, "ArII": ar_ii_target, "ArIII": 0.0}
    constraint_rows: dict[str, int] = {}
    for species in ("ArI", "ArII"):
        cols = [j for j, sp in enumerate(reduced_species) if sp == species]
        if not cols:
            raise SystemExit(f"dataset has no levels for {species}")
        row = cols[0]
        constraint_rows[species] = row
        constrained[row, :] = 0.0
        constrained[row, cols] = 1.0
        rhs[row] = targets[species]

    try:
        population = np.linalg.solve(constrained, rhs)
    except np.linalg.LinAlgError as exc:
        raise SystemExit(f"fixed charge-state linear solve failed: {exc}") from exc
    finite_ok = bool(np.all(np.isfinite(population)))
    if not finite_ok:
        raise SystemExit("fixed charge-state linear solve produced non-finite populations")

    residual = reduced @ population
    constraint_row_set = set(constraint_rows.values())
    nonconstraint_mask = np.ones(len(selected), dtype=bool)
    for row in constraint_row_set:
        nonconstraint_mask[row] = False
    nonconstraint_residual = residual[nonconstraint_mask]
    nonconstraint_row_count = int(nonconstraint_residual.size)
    max_abs_residual = float(np.max(np.abs(nonconstraint_residual))) if nonconstraint_row_count else 0.0
    matrix_scale = float(np.max(np.abs(reduced))) if reduced.size else 0.0
    pop_scale = float(np.max(np.abs(population))) if population.size else 0.0
    normalized_residual = max_abs_residual / max(matrix_scale * pop_scale, 1.0e-300)
    if not (math.isfinite(max_abs_residual) and math.isfinite(normalized_residual)):
        raise SystemExit("non-finite residual encountered in fixed charge-state solve")
    removed_row_balance_residual = {
        species: float(residual[row]) for species, row in constraint_rows.items()
    }
    # A p + S_ext = 0 on each replaced steady-state balance row, so the
    # external source/sink that replaces that equilibrium equation is -A p.
    external_source_sink = {
        species: float(-removed_row_balance_residual[species])
        for species in ("ArI", "ArII")
    }

    species_totals = {
        species: float(sum(population[j] for j, sp in enumerate(reduced_species) if sp == species))
        for species in ("ArI", "ArII", "ArIII")
    }
    if not all(math.isfinite(value) and value >= 0.0 for value in species_totals.values()):
        raise SystemExit("non-finite or negative species total encountered")
    constraint_residuals_by_species = {
        species: float(species_totals[species] - targets[species]) for species in ("ArI", "ArII", "ArIII")
    }
    constraint_relative_by_species = {
        species: (
            abs(constraint_residuals_by_species[species]) / max(abs(targets[species]), 1.0e-30)
            if targets[species] > 0.0
            else abs(constraint_residuals_by_species[species])
        )
        for species in ("ArI", "ArII", "ArIII")
    }
    species_rel_errors = {
        species: float(constraint_relative_by_species[species]) for species in ("ArI", "ArII")
    }
    target_tol = float(args.target_tolerance)
    nonnegative_ok = bool(np.all(population >= 0.0))
    targets_exact = bool(
        all(constraint_relative_by_species[species] <= target_tol for species in ("ArI", "ArII", "ArIII"))
    )
    constraint_residual_ok = targets_exact
    total_accounted = species_totals["ArI"] + species_totals["ArII"] + species_totals["ArIII"]
    accounted_expected = total_requested - ar_star_m3
    total_accounting_rel_error = abs(total_accounted - accounted_expected) / max(accounted_expected, 1.0e-30)
    ar_charge_density = species_totals["ArII"] + 2.0 * species_totals["ArIII"]
    charge_density = ar_charge_density + background_charge
    charge_neutrality_rel_error = abs(charge_density - ne_m3) / max(ne_m3, 1.0e-30)
    charge_neutrality_ok = bool(charge_neutrality_rel_error <= 1.0e-6)
    residual_ok = bool(finite_ok and normalized_residual <= 1.0e-8 and nonconstraint_row_count > 0)
    particle_conservation_ok = bool(targets_exact and total_accounting_rel_error <= 1.0e-6)
    ledger_ion_densities = {
        **{species_id: float(density) for species_id, density in sorted(background_densities.items())},
        "Ar+": float(species_totals["ArII"]),
    }
    ledger_ion_charges = {sid: int(_ion_charge(sid)) for sid in ledger_ion_densities}
    ledger_ion_charge_densities = {
        sid: float(ledger_ion_charges[sid] * ledger_ion_densities[sid]) for sid in ledger_ion_densities
    }
    ledger_total_charge = float(sum(ledger_ion_charge_densities.values()))
    complete_ledger_ok = bool(
        charge_neutrality_ok
        and math.isclose(ledger_total_charge, charge_density, rel_tol=1.0e-12, abs_tol=1.0e-9)
    )

    pop_map = {sid: 0.0 for sid in state_ids}
    for j, sid in enumerate(selected_ids):
        pop_map[sid] = float(population[j])
    radiance_by_id = thin_line_radiances(dataset, pop_map, line_of_sight_m=float(args.los_m))
    lines: list[dict[str, Any]] = []
    line_counts = {"ArI": 0, "ArII": 0, "ArIII": 0}
    for transition in dataset.snapshot.transitions:
        wavelength = float(transition.wavelength_nm)
        if not (args.min_nm <= wavelength <= args.max_nm):
            continue
        upper_level = levels[transition.upper_level_id]
        species = str(upper_level.species)
        if species not in line_counts:
            continue
        radiance = float(radiance_by_id.get(transition.transition_id, 0.0))
        if radiance <= 0.0 or not math.isfinite(radiance):
            continue
        line_counts[species] += 1
        lines.append(
            {
                "transition_id": transition.transition_id,
                "upper_level_id": transition.upper_level_id,
                "lower_level_id": transition.lower_level_id,
                "species": species,
                "wavelength_nm": wavelength,
                "radiance_W_m2_sr": radiance,
            }
        )
    lines.sort(key=lambda item: item["radiance_W_m2_sr"], reverse=True)

    transitions_by_id = {t.transition_id: t for t in dataset.snapshot.transitions}
    key_lines: list[dict[str, Any]] = []
    for name, spec in key_line_specs.items():
        tid = str(spec["transition_id"])
        transition = transitions_by_id.get(tid)
        if transition is None:
            if response_version == "0.1.0":
                key_lines.append({
                    "name": name, "transition_id": tid, "species": str(spec["species"]),
                    "wavelength_nm": float(spec["vacuum_nm"]), "radiance_W_m2_sr": None,
                    "status": "missing_transition",
                })
            continue
        species = str(levels[transition.upper_level_id].species)
        if species not in ("ArI", "ArII"):
            continue
        radiance = float(radiance_by_id.get(tid, 0.0))
        if not math.isfinite(radiance) or radiance <= 0.0:
            if response_version == "0.1.0":
                key_lines.append({
                    "name": name,
                    "transition_id": tid,
                    "upper_level_id": transition.upper_level_id,
                    "lower_level_id": transition.lower_level_id,
                    "species": species,
                    "wavelength_nm": float(transition.wavelength_nm),
                    "radiance_W_m2_sr": radiance if math.isfinite(radiance) else None,
                    "status": "invalid",
                })
            continue
        key_lines.append({
            "name": name,
            "transition_id": tid,
            "upper_level_id": transition.upper_level_id,
            "lower_level_id": transition.lower_level_id,
            "species": species,
            "wavelength_nm": float(transition.wavelength_nm),
            "radiance_W_m2_sr": radiance,
            "status": "defined",
        })

    acceptance: dict[str, Any] = {
        "full_matrix_residual_ok": residual_ok,
        "nonnegative_ok": nonnegative_ok,
        "particle_number_conservation_ok": particle_conservation_ok,
        "fixed_charge_state_conservation_ok": bool(targets_exact),
        "charge_neutrality_ok": charge_neutrality_ok,
        "all_imposed_targets_exact": bool(targets_exact),
    }
    if response_version == "0.2.0":
        eedf_protocol_response = {
            "request_protocol_version": (
                "phase16c_v1" if eedf_context.get("protocol_active") else None
            ),
            "policy": args.eedf_policy,
            "representation": eedf_context.get("representation"),
            "tabulated_eedf_available": bool(eedf_context.get("tabulated_eedf_available")),
            "tabulated_eedf_consumed": False,
            "electron_groups_available": bool(eedf_context.get("electron_groups_available")),
            "electron_groups_model": eedf_context.get("electron_groups_model"),
            "electron_groups_consumed": False,
            "real_group_support_distinguished": True,
            "mean_temperature_approximation_acknowledged": bool(
                eedf_context.get("explicit_approximation_acknowledged")
            ),
            "evaluation_basis": (
                "single_electron_temperature_cr_matrix_via_temperature_policy"
                if not (
                    eedf_context.get("tabulated_eedf_available")
                    or eedf_context.get("electron_groups_available")
                )
                else "single_electron_temperature_cr_matrix_explicit_mean_temperature_approximation_not_full_distribution"
            ),
            "warnings": list(eedf_context.get("warnings") or []),
        }
        acceptance.update(
            {
                "request_identity_ok": True,
                "data_version_ok": bool(
                    fingerprints["dataset_sha256_verified"]
                    and fingerprints["consumer_script_sha256"]
                    and fingerprints["arspectwin_code_sha256"]
                    and fingerprints["config_fingerprint"]
                ),
                "applicability_domain_ok": bool(domain_ok),
                "eedf_policy_explicit_ok": True,
                "fingerprints_present_ok": True,
                "charge_ledger_complete_ok": bool(complete_ledger_ok),
                "constraint_residual_ok": bool(constraint_residual_ok),
                "equilibrium_rows_residual_ok": bool(residual_ok),
                "replaced_row_source_sink_distinguished_ok": True,
            }
        )
    else:
        eedf_protocol_response = None

    result: dict[str, Any] = {
        "schema": RESPONSE_SCHEMA,
        "schema_version": response_version,
        "consumer": "pvd_fixed_charge_state_read_only_reader",
        "consumer_version": CONSUMER_VERSION,
        "consumer_note": (
            "Read-only ArSpecTwin dataset/rate-matrix consumer; one balance row per "
            "Ar I / Ar II block is replaced by an exact particle-number constraint. "
            "No ArSpecTwin repository modification, no PVD runtime dependency, no metal CR, "
            "and effective Ar* is never mapped to a spectroscopic level."
        ),
        "request_id": request.get("request_id"),
        "request_schema": request.get("schema"),
        "request_schema_version": request.get("schema_version"),
        "request_record_index": int(args.record_index),
        "model_id": model_id_out,
        "dataset_sha256": dataset_sha,
        "temperature_policy": args.temperature_policy,
        "electron_temperature_eV": te_eV,
        "electron_density_m3": ne_m3,
        "ar_star_effective_lumped_m3": ar_star_m3,
        "ar_star_note": "effective lumped pool is excluded from spectroscopic levels",
        "ar_star_is_spectroscopic_level": False,
        "metal_cr_included": False,
        "background_spectral_species_included": False,
        "input_targets_m3": {**targets, "total_ar_m3": total_requested},
        "species_totals_m3": species_totals,
        "species_relative_errors": species_rel_errors,
        "species_charge_fractions": {
            "ArI": species_totals["ArI"] / max(total_accounted, 1.0e-300),
            "ArII": species_totals["ArII"] / max(total_accounted, 1.0e-300),
            "ArIII": species_totals["ArIII"] / max(total_accounted, 1.0e-300),
        },
        "accounted_total_ar_m3": total_accounted,
        "accounted_total_ar_expected_m3": accounted_expected,
        "accounted_total_ar_relative_error": float(total_accounting_rel_error),
        "ar_charge_density_m3": float(ar_charge_density),
        "background_ion_densities_m3": background_densities,
        "background_ion_charge_density_m3": float(background_charge),
        "background_species": background_species,
        "background_ids": background_ids,
        "charge_density_m3": float(charge_density),
        "charge_neutrality_relative_error": float(charge_neutrality_rel_error),
        "charge_neutrality_ok": charge_neutrality_ok,
        "fixed_constraint_rows": constraint_rows,
        "removed_row_external_source_m3_s": (
            removed_row_balance_residual if response_version == "0.1.0" else external_source_sink
        ),
        "removed_row_balance_residual_m3_s": removed_row_balance_residual,
        "full_matrix_normalized_residual": float(normalized_residual),
        "full_matrix_max_abs_nonconstraint_residual_m3_s": max_abs_residual,
        "min_population_m3": float(np.min(population)),
        "max_population_m3": float(np.max(population)),
        "level_count_solved": int(len(selected)),
        "solver_acceptance": acceptance,
        "line_count": len(lines),
        "line_counts_by_species": line_counts,
        "lines": lines,
        "key_lines": key_lines,
        "wavelength_range_nm": [float(args.min_nm), float(args.max_nm)],
        "los_m": float(args.los_m),
        "populations_m3": {sid: float(pop_map[sid]) for sid in state_ids},
        "simulation_assumption_only": True,
        "experimental_validation": False,
    }
    if response_version == "0.2.0":
        source_state = request.get("source_state", {})
        result.update(
            {
                "request_content_sha256": declared_hash,
                "source_state_id": source_state.get("state_id"),
                "record_time_s": float(record.get("time_s", 0.0)),
                "record_zone_id": record.get("zone_id"),
                "data_version": {
                    "model_id": model_id_out,
                    "dataset_sha256": dataset_sha,
                    "dataset_sha256_declared": dataset_sha,
                    "dataset_sha256_actual": dataset_sha_actual,
                    "dataset_sha256_verified": True,
                    "temperature_policy": args.temperature_policy,
                    "consumer_version": CONSUMER_VERSION,
                    "request_schema_version": request_version,
                    "model_id_asset": model_asset_id,
                    "model_asset_version": model_asset_version,
                    "model_temperature_bounds_eV": model_temp_bounds,
                    "consumer_script_sha256": consumer_script_sha,
                    "arspectwin_code_version": arspec_fp.get("version"),
                    "arspectwin_code_sha256": arspec_fp.get("code_sha256"),
                    "config_fingerprint": config_fingerprint,
                    "fingerprint_schema": FINGERPRINT_SCHEMA,
                },
                "applicability": {
                    "model_id": model_id_out,
                    "dataset_sha256": dataset_sha,
                    "temperature_policy": args.temperature_policy,
                    "wavelength_range_nm": [float(args.min_nm), float(args.max_nm)],
                    "los_m": float(args.los_m),
                    "validity_domain": validity_domain,
                    "domain_status": domain_status,
                    "model_temperature_bounds_eV": model_temp_bounds,
                    "simulation_assumption_only": True,
                    "experimental_validation": False,
                    "warnings": domain_warnings,
                },
                "constraint_residuals": {
                    "by_species_m3": constraint_residuals_by_species,
                    "relative_by_species": {
                        species: float(value) for species, value in constraint_relative_by_species.items()
                    },
                    "tolerance_relative": target_tol,
                    "ok": bool(constraint_residual_ok),
                    "semantics": (
                        "Constraint-row residuals: solved species population total minus the imposed particle-number "
                        "target for each Ar species block; distinct from steady-state equilibrium equation residuals."
                    ),
                    "distinct_from_replaced_equilibrium_rows": True,
                },
                "equilibrium_residuals": {
                    "nonconstraint_max_abs_m3_s": max_abs_residual,
                    "nonconstraint_normalized": float(normalized_residual),
                    "row_count": nonconstraint_row_count,
                    "ok": bool(residual_ok),
                    "semantics": (
                        "Residuals of the full reduced Ar I/Ar II rate matrix A p on non-constraint steady-state "
                        "balance rows only; replaced constraint rows are excluded."
                    ),
                },
                "provenance": {
                    "fingerprint_schema": FINGERPRINT_SCHEMA,
                    "consumer_script_sha256": consumer_script_sha,
                    "arspectwin_code_version": arspec_fp.get("version"),
                    "arspectwin_code_sha256": arspec_fp.get("code_sha256"),
                    "model_asset_id": model_asset_id,
                    "model_asset_version": model_asset_version,
                    "model_temperature_bounds_eV": model_temp_bounds,
                    "dataset_sha256_declared": dataset_sha,
                    "dataset_sha256_actual": dataset_sha_actual,
                    "dataset_sha256_verified": True,
                    "dataset_file_relative_path": dataset_rel_path,
                    "config_fingerprint": config_fingerprint,
                    "request_content_sha256": declared_hash,
                    "simulation_assumption_only": True,
                    "experimental_validation": False,
                },
                "replaced_equilibrium_equations": {
                    "replaced_rows_by_species": {species: int(row) for species, row in constraint_rows.items()},
                    "replaced_row_balance_residual_Ap_m3_s": removed_row_balance_residual,
                    "external_source_sink_term_S_m3_s": external_source_sink,
                    "sign_convention": "A p + S_ext = 0 on each replaced balance row; S_ext = -A p",
                    "distinct_from_constraint_residuals": True,
                    "semantics": (
                        "External source/sink term associated with replacing one steady-state balance row per Ar species "
                        "with an exact particle-number constraint. This is the negative of the removed-row equilibrium "
                        "balance residual A p and is not a constraint residual (population total minus target)."
                    ),
                },
                "eedf_protocol": eedf_protocol_response,
                "fingerprints": fingerprints,
                "charge_ledger_m3": {
                    "ion_densities_m3": ledger_ion_densities,
                    "ion_charge_densities_m3": ledger_ion_charge_densities,
                    "ion_charges": ledger_ion_charges,
                    "total_ion_charge_density_m3": ledger_total_charge,
                    "electron_density_m3": ne_m3,
                    "charge_neutrality_relative_error": float(
                        abs(ledger_total_charge - ne_m3) / max(ne_m3, 1.0e-30)
                    ),
                    "ar_charge_density_m3": float(ar_charge_density),
                    "background_ion_charge_density_m3": float(background_charge),
                    "includes_all_state_ions": True,
                    "ar_star_in_charge_ledger": False,
                    "background_policy": "inactive_background_ions_preserved_not_solved_metal_cr_excluded",
                    "definition": (
                        "Complete ion charge ledger: solved Ar+ plus all non-Ar+ background ions preserved from the "
                        "PlasmaState request; compared against the true electron density without redefining ne."
                    ),
                },
            }
        )

    _assert_finite_payload(result, "response")
    text = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
