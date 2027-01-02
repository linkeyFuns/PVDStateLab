"""Charge-state, identity, applicability and residual acceptance for PVD -> ArSpecTwin spectra.

The consumer must preserve the requested Ar I and Ar II particle numbers,
preserve the complete ion charge ledger and true electron density (including
inactive background ions in mixed Ar-Al/Cu states), report quasi-neutrality,
emit exact species identifiers on every line, and distinguish constraint-row
residuals from the external source/sink associated with replaced equilibrium
equations.

Version 0.1.0 responses remain readable for backwards compatibility; version
0.2.0 responses require strict request identity, data version, applicability
domain, constraint/residual separation and explicit finite checks.
"""

from __future__ import annotations

from collections import defaultdict
import math
import numbers
import re
from typing import Any, Mapping

from pvdplasmatwin.interop import validate_arspec_cr_request
from pvdplasmatwin.state import canonical_species_id, get_species_spec

FIXED_STATE_SPECTRUM_SCHEMA = "arspec_fixed_charge_state_spectrum"
FIXED_STATE_SPECTRUM_VERSION = "0.1.0"  # legacy readable version
FIXED_STATE_SPECTRUM_LATEST_VERSION = "0.2.0"
FIXED_STATE_SPECTRUM_SUPPORTED_VERSIONS = ("0.1.0", "0.2.0")

REQUIRED_SOLVER_ACCEPTANCE = (
    "full_matrix_residual_ok",
    "nonnegative_ok",
    "particle_number_conservation_ok",
    "fixed_charge_state_conservation_ok",
    "charge_neutrality_ok",
    "all_imposed_targets_exact",
)

REQUIRED_V02_SOLVER_ACCEPTANCE = (
    "request_identity_ok",
    "data_version_ok",
    "applicability_domain_ok",
    "charge_ledger_complete_ok",
    "constraint_residual_ok",
    "equilibrium_rows_residual_ok",
    "replaced_row_source_sink_distinguished_ok",
)

EXACT_SPECTRAL_SPECIES = ("ArI", "ArII")
_HEX64_RE = re.compile(r"^[0-9a-fA-F]{64}$")


def _species_matches_line(line: Mapping[str, Any], species: str) -> bool:
    if line.get("species") != species:
        return False
    transition_id = str(line.get("transition_id", ""))
    if not transition_id.startswith("rad:") and "_rad:" not in transition_id:
        return False
    # ArSpecTwin dataset transition ids sometimes omit the species token (for
    # example rad:MC250NIST:047->023). When a species token is present it must
    # match the declared species; level ids are always checked explicitly.
    tokens = set(transition_id.replace("->", ":").split(":"))
    explicit_species_tokens = tokens & {"ArI", "ArII", "ArIII"}
    if explicit_species_tokens and species not in explicit_species_tokens:
        return False
    for key in ("upper_level_id", "lower_level_id"):
        level_id = line.get(key)
        if level_id is None or not str(level_id).startswith(f"{species}:"):
            return False
    return True


def _scan_non_finite(value: Any, path: str, out: list[str]) -> None:
    if value is None or isinstance(value, (str, bool)):
        return
    if isinstance(value, numbers.Real):
        if not math.isfinite(float(value)):
            out.append(path)
        return
    if isinstance(value, Mapping):
        for key, item in value.items():
            _scan_non_finite(item, f"{path}.{key}", out)
        return
    if isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            _scan_non_finite(item, f"{path}[{index}]", out)
        return
    out.append(f"{path} (unsupported type {type(value).__name__})")


def _float_value(value: Any, label: str, failures: list[str]) -> float | None:
    try:
        result = float(value)
    except (TypeError, ValueError):
        failures.append(f"{label} must be a finite number")
        return None
    if not math.isfinite(result):
        failures.append(f"{label} must be finite")
        return None
    return result


def _close(a: float, b: float, *, rel_tol: float, abs_tol: float = 0.0) -> bool:
    return abs(a - b) <= max(rel_tol * max(abs(a), abs(b)), abs_tol)


def _validate_v02_identity_and_version(
    request_payload: Mapping[str, Any],
    record: Mapping[str, Any],
    spectrum_result: Mapping[str, Any],
    record_index: int,
    *,
    rel_tol: float,
    targets: Mapping[str, float],
    add_failure,
) -> tuple[dict[str, Any], dict[str, Any]]:
    if spectrum_result.get("request_id") != request_payload.get("request_id"):
        add_failure("request_id does not match request", "identity")
    if spectrum_result.get("request_schema") != request_payload.get("schema"):
        add_failure("request_schema does not match request schema", "identity")
    if str(spectrum_result.get("request_schema_version")) != str(request_payload.get("schema_version")):
        add_failure("request_schema_version does not match request schema_version", "identity")
    request_hash = request_payload.get("request_content_sha256")
    if not isinstance(request_hash, str) or not _HEX64_RE.match(request_hash):
        add_failure("request is missing a valid request_content_sha256 for v0.2 response verification", "identity")
    elif spectrum_result.get("request_content_sha256") != request_hash:
        add_failure("request_content_sha256 does not match request identity", "identity")
    source_state = request_payload.get("source_state")
    source_state_id = source_state.get("state_id") if isinstance(source_state, Mapping) else None
    if spectrum_result.get("source_state_id") != source_state_id:
        add_failure("source_state_id does not match request source_state.state_id", "identity")
    if spectrum_result.get("request_record_index") != record_index:
        add_failure(
            f"request_record_index={spectrum_result.get('request_record_index')!r} does not match selected record {record_index}",
            "identity",
        )
    time_value = _float_value(
        spectrum_result.get("record_time_s"), "record_time_s", []
    )
    record_time = float(record["time_s"])
    if time_value is None or not _close(time_value, record_time, rel_tol=1.0e-12, abs_tol=1.0e-15):
        add_failure("record_time_s does not match request record time_s", "identity")
    if spectrum_result.get("record_zone_id") != record.get("zone_id"):
        add_failure("record_zone_id does not match request record zone_id", "identity")
    te_response = _float_value(
        spectrum_result.get("electron_temperature_eV"), "electron_temperature_eV", []
    )
    te_request = float(record["electron_temperature_eV"])
    if te_response is None or not _close(te_response, te_request, rel_tol=rel_tol):
        add_failure("electron_temperature_eV does not match request record", "identity")
    ne_response = _float_value(
        spectrum_result.get("electron_density_m3"), "electron_density_m3", []
    )
    ne_request = float(record["electron_density_m3"])
    if ne_response is None or not _close(ne_response, ne_request, rel_tol=rel_tol):
        add_failure("electron_density_m3 does not match request record true ne", "identity")
    ar_star_response = spectrum_result.get("ar_star_effective_lumped_m3")
    ar_star_float = _float_value(ar_star_response, "ar_star_effective_lumped_m3", [])
    expected_star = float(targets["ar_star_effective_lumped_m3"])
    if ar_star_float is None or not _close(
        ar_star_float, expected_star, rel_tol=rel_tol, abs_tol=1.0e-12 * max(expected_star, 1.0)
    ):
        add_failure("ar_star_effective_lumped_m3 does not match request record", "identity")
    if spectrum_result.get("ar_star_is_spectroscopic_level") is not False:
        add_failure("ar_star_is_spectroscopic_level must be false; effective Ar* is not a spectroscopic level", "identity")
    if spectrum_result.get("metal_cr_included") is not False:
        add_failure("metal_cr_included must be false; only Ar I / Ar II active spectral species are allowed", "identity")
    if spectrum_result.get("background_spectral_species_included") is not False:
        add_failure(
            "background_spectral_species_included must be false; background ions are ledger-only",
            "identity",
        )

    # Data version contract.
    model_id = spectrum_result.get("model_id")
    dataset_sha = spectrum_result.get("dataset_sha256")
    temperature_policy = spectrum_result.get("temperature_policy")
    data_version = spectrum_result.get("data_version")
    data_version_info: dict[str, Any] = {}
    if not isinstance(model_id, str) or not model_id.strip():
        add_failure("model_id must be a non-empty string", "data_version")
    if not isinstance(dataset_sha, str) or not _HEX64_RE.match(dataset_sha):
        add_failure("dataset_sha256 must be a 64-character hex digest", "data_version")
    if not isinstance(temperature_policy, str) or not temperature_policy.strip():
        add_failure("temperature_policy must be a non-empty string", "data_version")
    if not isinstance(data_version, Mapping):
        add_failure("data_version mapping is required for v0.2 spectrum response", "data_version")
    else:
        data_version_info = dict(data_version)
        for key, expected in (
            ("model_id", model_id),
            ("dataset_sha256", dataset_sha),
            ("temperature_policy", temperature_policy),
        ):
            if data_version.get(key) != expected:
                add_failure(f"data_version.{key} must match top-level {key}", "data_version")
        consumer_version = data_version.get("consumer_version")
        if not isinstance(consumer_version, str) or not consumer_version.strip():
            add_failure("data_version.consumer_version must be a non-empty string", "data_version")
        schema_ver = data_version.get("request_schema_version")
        if schema_ver is not None and str(schema_ver) != str(request_payload.get("schema_version")):
            add_failure("data_version.request_schema_version must match request schema_version", "data_version")

    # Spectral applicability contract.
    applicability = spectrum_result.get("applicability")
    applicability_info: dict[str, Any] = {}
    wavelength_range: list[float] | None = None
    if not isinstance(applicability, Mapping):
        add_failure("applicability mapping is required for v0.2 spectrum response", "applicability")
    else:
        applicability_info = dict(applicability)
        for key, expected in (
            ("model_id", model_id),
            ("dataset_sha256", dataset_sha),
            ("temperature_policy", temperature_policy),
        ):
            if applicability.get(key) != expected:
                add_failure(f"applicability.{key} must match top-level {key}", "applicability")
        if applicability.get("simulation_assumption_only") is not True:
            add_failure("applicability.simulation_assumption_only must be true", "applicability")
        if applicability.get("experimental_validation") is not False:
            add_failure("applicability.experimental_validation must be false", "applicability")
        if spectrum_result.get("simulation_assumption_only") is not True:
            add_failure("simulation_assumption_only must be true", "applicability")
        if spectrum_result.get("experimental_validation") is not False:
            add_failure("experimental_validation must be false", "applicability")
        wl_meta = applicability.get("wavelength_range_nm")
        if (
            not isinstance(wl_meta, (list, tuple))
            or len(wl_meta) != 2
            or any(isinstance(v, bool) or not isinstance(v, numbers.Real) or not math.isfinite(float(v)) for v in wl_meta)
        ):
            add_failure("applicability.wavelength_range_nm must be two finite numbers", "applicability")
        else:
            lo, hi = float(wl_meta[0]), float(wl_meta[1])
            if lo <= 0.0 or hi <= lo:
                add_failure("applicability.wavelength_range_nm must satisfy 0 < min < max", "applicability")
            else:
                wavelength_range = [lo, hi]
                top_range = spectrum_result.get("wavelength_range_nm")
                if not isinstance(top_range, (list, tuple)) or len(top_range) != 2:
                    add_failure("wavelength_range_nm must match applicability", "applicability")
                else:
                    try:
                        if not (
                            math.isclose(float(top_range[0]), lo, rel_tol=1.0e-12, abs_tol=1.0e-12)
                            and math.isclose(float(top_range[1]), hi, rel_tol=1.0e-12, abs_tol=1.0e-12)
                        ):
                            add_failure("wavelength_range_nm must match applicability", "applicability")
                    except (TypeError, ValueError):
                        add_failure("wavelength_range_nm must contain finite numbers", "applicability")
        los_meta = _float_value(applicability.get("los_m"), "applicability.los_m", [])
        los_top = _float_value(spectrum_result.get("los_m"), "los_m", [])
        if los_meta is None or los_meta <= 0.0:
            add_failure("applicability.los_m must be finite and > 0", "applicability")
        if los_top is None or los_top <= 0.0:
            add_failure("los_m must be finite and > 0", "applicability")
        if los_meta is not None and los_top is not None and not _close(los_meta, los_top, rel_tol=1.0e-12):
            add_failure("los_m must match applicability.los_m", "applicability")

        domain_status = applicability.get("domain_status")
        allowed_statuses = (
            "within_declared_validity_domain",
            "not_declared_by_spectral_dataset",
            "outside_declared_validity_domain",
        )
        if domain_status not in allowed_statuses:
            add_failure(f"applicability.domain_status must be one of {allowed_statuses}", "applicability")
        validity_domain = applicability.get("validity_domain")
        if validity_domain is None:
            if domain_status != "not_declared_by_spectral_dataset":
                add_failure(
                    "applicability.domain_status must be 'not_declared_by_spectral_dataset' when validity_domain is null",
                    "applicability",
                )
            warnings = applicability.get("warnings")
            if not isinstance(warnings, list) or not any(
                isinstance(item, str) and ("valid" in item.lower() or "domain" in item.lower())
                for item in warnings
            ):
                add_failure(
                    "applicability.warnings must explicitly flag the undeclared validity domain",
                    "applicability",
                )
        elif not isinstance(validity_domain, Mapping):
            add_failure("applicability.validity_domain must be a mapping or null", "applicability")
        else:
            supported_domain_keys = ("electron_temperature_eV", "electron_density_m3")
            unknown_domain_keys = sorted(
                str(key) for key in validity_domain.keys() if key not in supported_domain_keys
            )
            if unknown_domain_keys:
                add_failure(
                    f"applicability.validity_domain contains unsupported key(s) {unknown_domain_keys}; "
                    f"expected {list(supported_domain_keys)}",
                    "applicability",
                )
            if not validity_domain:
                add_failure(
                    "applicability.validity_domain must not be an empty mapping when not null",
                    "applicability",
                )
            checked_any = False
            outside = False
            for key, response_key in (
                ("electron_temperature_eV", "electron_temperature_eV"),
                ("electron_density_m3", "electron_density_m3"),
            ):
                if key not in validity_domain:
                    continue
                bounds = validity_domain[key]
                if (
                    not isinstance(bounds, (list, tuple))
                    or len(bounds) != 2
                    or any(
                        isinstance(v, bool) or not isinstance(v, numbers.Real) or not math.isfinite(float(v))
                        for v in bounds
                    )
                ):
                    add_failure(f"applicability.validity_domain.{key} must be two finite numbers", "applicability")
                    continue
                lo, hi = float(bounds[0]), float(bounds[1])
                if lo <= 0.0 or hi <= lo:
                    add_failure(f"applicability.validity_domain.{key} must satisfy 0 < min < max", "applicability")
                    continue
                checked_any = True
                value = float(record[response_key])
                if value < lo or value > hi:
                    outside = True
                    add_failure(
                        f"input {key}={value:.6e} is outside declared spectral applicability domain [{lo:.6e}, {hi:.6e}]",
                        "applicability",
                    )
            if not checked_any:
                add_failure(
                    "applicability.validity_domain must declare at least one valid positive finite [min, max] "
                    "bound for electron_temperature_eV or electron_density_m3",
                    "applicability",
                )
            if checked_any and not outside and domain_status != "within_declared_validity_domain":
                add_failure(
                    "applicability.domain_status must be 'within_declared_validity_domain' when input lies within declared bounds",
                    "applicability",
                )
            if outside and domain_status != "outside_declared_validity_domain":
                add_failure(
                    "applicability.domain_status must record 'outside_declared_validity_domain'",
                    "applicability",
                )
    return data_version_info, {"applicability": applicability_info, "wavelength_range_nm": wavelength_range}


PHASE16C_FINGERPRINT_SCHEMA = "pvdplasmatwin_content_fingerprints_v1"
PHASE16C_EEDF_PROTOCOL_VERSION = "phase16c_v1"
PHASE16C_EEDF_POLICIES = (
    "auto_strict",
    "acknowledged_mean_temperature_approximation",
    "require_tabulated_eedf",
    "require_two_group_effective",
)
PHASE16C_CONTRACT_TEST_EEDF_POLICY = "contract_test_synthetic_not_physical"


def _validate_phase16c_extensions(
    request_payload: Mapping[str, Any],
    record: Mapping[str, Any],
    spectrum_result: Mapping[str, Any],
    add_failure,
) -> dict[str, Any]:
    """Validate Phase 16C EEDF real-support protocol and content fingerprints.

    Only active for phase16c_v1 requests or responses carrying new fingerprint
    fields, so historical handcrafted v0.2 fixtures remain readable while new
    responses are strictly checked for explicit mean-temperature approximation
    acknowledgement and anti-stale content/config/code fingerprints.
    """
    info: dict[str, Any] = {
        "protocol_active": False,
        "eedf_protocol": {},
        "fingerprints": {},
    }
    request_eedf = request_payload.get("eedf")
    protocol_active = (
        isinstance(request_eedf, Mapping)
        and request_eedf.get("protocol_version") == PHASE16C_EEDF_PROTOCOL_VERSION
    )
    data_version = spectrum_result.get("data_version")
    data_version_has_fp = isinstance(data_version, Mapping) and (
        "fingerprint_schema" in data_version or "config_fingerprint" in data_version
    )
    response_fp = spectrum_result.get("fingerprints")
    acceptance = spectrum_result.get("solver_acceptance")
    acceptance = acceptance if isinstance(acceptance, Mapping) else {}
    contract_test_backend = spectrum_result.get("contract_test_backend") is True
    if (
        not protocol_active
        and response_fp is None
        and not data_version_has_fp
        and not isinstance(spectrum_result.get("eedf_protocol"), Mapping)
    ):
        return info
    info["protocol_active"] = bool(protocol_active)

    if not protocol_active and isinstance(spectrum_result.get("eedf_protocol"), Mapping):
        legacy_response_eedf = spectrum_result["eedf_protocol"]
        info["eedf_protocol"] = dict(legacy_response_eedf)
        legacy_request_tabulated = (
            isinstance(request_eedf, Mapping) and request_eedf.get("available") is True
        )
        legacy_policy = legacy_response_eedf.get("policy")
        legacy_allowed = (
            [PHASE16C_CONTRACT_TEST_EEDF_POLICY]
            if contract_test_backend
            else list(PHASE16C_EEDF_POLICIES)
        )
        if legacy_policy not in legacy_allowed:
            add_failure(
                f"legacy response eedf_protocol.policy={legacy_policy!r} must be one of {legacy_allowed}",
                "eedf_protocol",
            )
        elif legacy_policy in ("require_tabulated_eedf", "require_two_group_effective"):
            add_failure(
                f"legacy response must not claim success under eedf policy {legacy_policy!r}",
                "eedf_protocol",
            )
        if legacy_request_tabulated:
            if legacy_response_eedf.get("tabulated_eedf_available") is not True:
                add_failure(
                    "legacy response eedf_protocol.tabulated_eedf_available must match request eedf.available=true",
                    "eedf_protocol",
                )
            if legacy_policy == "auto_strict":
                add_failure(
                    "legacy request provides tabulated EEDF support; auto_strict cannot silently accept "
                    "single-temperature collapse",
                    "eedf_protocol",
                )
            if legacy_response_eedf.get("mean_temperature_approximation_acknowledged") is not True:
                add_failure(
                    "legacy request with tabulated EEDF support requires explicit mean-temperature "
                    "approximation acknowledgement",
                    "eedf_protocol",
                )
            legacy_warnings = legacy_response_eedf.get("warnings")
            if not isinstance(legacy_warnings, list) or not any(
                isinstance(item, str)
                and (
                    "approx" in item.lower()
                    or "not consumed" in item.lower()
                    or "synthetic" in item.lower()
                )
                for item in legacy_warnings
            ):
                add_failure(
                    "legacy response eedf_protocol.warnings must explicitly record the mean-temperature "
                    "approximation/not-consumed status",
                    "eedf_protocol",
                )

    if protocol_active:
        request_rep = request_eedf.get("representation")
        request_tabulated = request_eedf.get("tabulated_eedf_available") is True
        request_groups = request_eedf.get("electron_groups_available") is True
        request_groups_model = request_eedf.get("electron_groups_model")
        if request_eedf.get("tabulated_eedf_available") is not request_tabulated:
            add_failure("request eedf.tabulated_eedf_available must be boolean", "eedf_protocol")
        if request_eedf.get("electron_groups_available") not in (True, False):
            add_failure("request eedf.electron_groups_available must be boolean", "eedf_protocol")
        expected_rep = (
            "tabulated_eedf_plus_two_group_effective"
            if request_tabulated and request_groups
            else "tabulated_eedf"
            if request_tabulated
            else "two_group_effective"
            if request_groups
            else "scalar_mean_temperature_only"
        )
        if request_rep != expected_rep:
            add_failure(
                f"request eedf.representation={request_rep!r} inconsistent with support flags (expected {expected_rep!r})",
                "eedf_protocol",
            )
        if request_eedf.get("scalar_mean_electron_temperature_available") is not True:
            add_failure("request eedf.scalar_mean_electron_temperature_available must be true", "eedf_protocol")
        if request_eedf.get("single_temperature_consumers_must_not_silently_ignore_groups") is not True:
            add_failure("request eedf must forbid silent electron-group ignoring", "eedf_protocol")
        if request_eedf.get("single_temperature_consumers_must_record_approximation") is not True:
            add_failure("request eedf must require explicit approximation recording", "eedf_protocol")
        if request_eedf.get("single_temperature_approx_is_real_eedf_support") is not False:
            add_failure("request eedf single-temperature approximation must not claim real EEDF support", "eedf_protocol")
        record_groups = record.get("electron_groups")
        record_groups_available = (
            isinstance(record_groups, Mapping) and record_groups.get("available") is True
        )
        if record_groups_available != request_groups:
            add_failure("request record electron_groups availability inconsistent with top-level eedf", "eedf_protocol")
        if request_groups and isinstance(record_groups, Mapping):
            if record_groups.get("real_group_support") is not True:
                add_failure("request electron_groups lacks real_group_support=true", "eedf_protocol")
            if record_groups.get("is_single_mean_temperature") is not False:
                add_failure("request electron_groups must not be labelled single mean temperature", "eedf_protocol")

        response_eedf = spectrum_result.get("eedf_protocol")
        if not isinstance(response_eedf, Mapping):
            add_failure("response eedf_protocol mapping required for phase16c_v1 request", "eedf_protocol")
        else:
            info["eedf_protocol"] = dict(response_eedf)
            if response_eedf.get("request_protocol_version") != PHASE16C_EEDF_PROTOCOL_VERSION:
                if not (contract_test_backend and response_eedf.get("request_protocol_version") is None):
                    add_failure(
                        "response eedf_protocol.request_protocol_version must be 'phase16c_v1'",
                        "eedf_protocol",
                    )
            if response_eedf.get("representation") != request_rep:
                add_failure("response eedf_protocol.representation does not match request", "eedf_protocol")
            if response_eedf.get("tabulated_eedf_available") is not request_tabulated:
                add_failure(
                    "response eedf_protocol.tabulated_eedf_available does not match request",
                    "eedf_protocol",
                )
            if response_eedf.get("electron_groups_available") is not request_groups:
                add_failure(
                    "response eedf_protocol.electron_groups_available does not match request",
                    "eedf_protocol",
                )
            if response_eedf.get("electron_groups_model") != request_groups_model:
                add_failure("response eedf_protocol.electron_groups_model does not match request", "eedf_protocol")
            if response_eedf.get("tabulated_eedf_consumed") is not False:
                add_failure(
                    "single-temperature consumer must explicitly record tabulated_eedf_consumed=false",
                    "eedf_protocol",
                )
            if response_eedf.get("electron_groups_consumed") is not False:
                add_failure(
                    "single-temperature consumer must explicitly record electron_groups_consumed=false",
                    "eedf_protocol",
                )
            if response_eedf.get("real_group_support_distinguished") is not True:
                add_failure(
                    "response must distinguish real EEDF/group support from mean-temperature approximation",
                    "eedf_protocol",
                )
            policy = response_eedf.get("policy")
            allowed_policies = (
                [PHASE16C_CONTRACT_TEST_EEDF_POLICY]
                if contract_test_backend
                else list(PHASE16C_EEDF_POLICIES)
            )
            if policy not in allowed_policies:
                add_failure(
                    f"response eedf_protocol.policy={policy!r} must be one of {allowed_policies}",
                    "eedf_protocol",
                )
            elif policy in ("require_tabulated_eedf", "require_two_group_effective"):
                add_failure(
                    f"response must not claim success under eedf policy {policy!r} when the consumer cannot consume that representation",
                    "eedf_protocol",
                )
            if request_tabulated or request_groups:
                if response_eedf.get("mean_temperature_approximation_acknowledged") is not True:
                    add_failure(
                        "consumer silently ignored real tabulated EEDF/electron-group support: "
                        "mean_temperature_approximation_acknowledged must be true",
                        "eedf_protocol",
                    )
                warnings = response_eedf.get("warnings")
                if not isinstance(warnings, list) or not any(
                    isinstance(item, str)
                    and (
                        "approx" in item.lower()
                        or "not consumed" in item.lower()
                        or "synthetic" in item.lower()
                    )
                    for item in warnings
                ):
                    add_failure(
                        "response eedf_protocol.warnings must explicitly record mean-temperature approximation/not-consumed status",
                        "eedf_protocol",
                    )
                if acceptance.get("eedf_policy_explicit_ok") is not True:
                    add_failure(
                        "solver_acceptance.eedf_policy_explicit_ok must be true when real EEDF/groups are present",
                        "eedf_protocol",
                    )
                explicit = response_eedf.get("mean_temperature_approximation_acknowledged") is True
                if not explicit:
                    add_failure(
                        "explicit acknowledgement required for mean-temperature approximation on rich EEDF/group request",
                        "eedf_protocol",
                    )

    if contract_test_backend:
        if not isinstance(response_fp, Mapping):
            add_failure("contract-test response must carry synthetic fingerprints mapping", "fingerprints")
        else:
            info["fingerprints"] = dict(response_fp)
            if response_fp.get("schema") != PHASE16C_FINGERPRINT_SCHEMA:
                add_failure(
                    f"contract-test fingerprints.schema must be {PHASE16C_FINGERPRINT_SCHEMA!r}",
                    "fingerprints",
                )
            if response_fp.get("contract_test_backend") is not True:
                add_failure("contract-test fingerprints must declare contract_test_backend=true", "fingerprints")
            if response_fp.get("physical_spectrum") is not False:
                add_failure("contract-test fingerprints must declare physical_spectrum=false", "fingerprints")
            for key in ("synthetic_identity_sha256", "config_fingerprint"):
                value = response_fp.get(key)
                if not isinstance(value, str) or not _HEX64_RE.match(value):
                    add_failure(f"contract-test fingerprints.{key} must be a 64-char hex digest", "fingerprints")
            if acceptance.get("fingerprints_present_ok") is not True:
                add_failure("solver_acceptance.fingerprints_present_ok must be true", "fingerprints")
        if protocol_active and acceptance.get("eedf_policy_explicit_ok") is not True:
            add_failure("solver_acceptance.eedf_policy_explicit_ok must be true", "eedf_protocol")
        return info

    if not isinstance(response_fp, Mapping):
        if protocol_active or data_version_has_fp:
            add_failure(
                "response fingerprints mapping required for phase16c_v1/external-consumer response",
                "fingerprints",
            )
        return info
    info["fingerprints"] = dict(response_fp)
    if response_fp.get("schema") != PHASE16C_FINGERPRINT_SCHEMA:
        add_failure(f"fingerprints.schema must be {PHASE16C_FINGERPRINT_SCHEMA!r}", "fingerprints")
    for key in (
        "consumer_script_sha256",
        "arspectwin_code_sha256",
        "dataset_sha256_declared",
        "dataset_sha256_actual",
        "config_fingerprint",
    ):
        value = response_fp.get(key)
        if not isinstance(value, str) or not _HEX64_RE.match(value):
            add_failure(f"fingerprints.{key} must be a 64-char hex digest", "fingerprints")
    for key in ("arspectwin_code_version", "model_asset_version", "model_id"):
        value = response_fp.get(key)
        if not isinstance(value, str) or not value.strip():
            add_failure(f"fingerprints.{key} must be a non-empty string", "fingerprints")
    if response_fp.get("model_id") != spectrum_result.get("model_id"):
        add_failure("fingerprints.model_id must match response model_id", "fingerprints")
    if response_fp.get("dataset_sha256_verified") is not True:
        add_failure("fingerprints.dataset_sha256_verified must be true", "fingerprints")
    if response_fp.get("dataset_sha256_actual") != spectrum_result.get("dataset_sha256"):
        add_failure("fingerprints.dataset_sha256_actual must equal response dataset_sha256", "fingerprints")
    if response_fp.get("dataset_sha256_declared") != spectrum_result.get("dataset_sha256"):
        add_failure("fingerprints.dataset_sha256_declared must equal response dataset_sha256", "fingerprints")
    rel_path = response_fp.get("dataset_file_relative_path")
    if rel_path is not None:
        if not isinstance(rel_path, str) or not rel_path.strip() or rel_path.startswith("/") or ":" in rel_path:
            add_failure(
                "fingerprints.dataset_file_relative_path must be a relative path without local absolute paths",
                "fingerprints",
            )
    if isinstance(data_version, Mapping):
        for key in (
            "dataset_sha256_actual",
            "consumer_script_sha256",
            "arspectwin_code_version",
            "arspectwin_code_sha256",
            "config_fingerprint",
            "fingerprint_schema",
            "model_asset_version",
        ):
            if key not in data_version:
                add_failure(f"data_version.{key} required for fingerprinted v0.2 response", "fingerprints")
        if data_version.get("dataset_sha256_actual") != response_fp.get("dataset_sha256_actual"):
            add_failure("data_version.dataset_sha256_actual inconsistent with fingerprints", "fingerprints")
        if data_version.get("dataset_sha256_verified") is not True:
            add_failure("data_version.dataset_sha256_verified must be true", "fingerprints")
        if data_version.get("consumer_script_sha256") != response_fp.get("consumer_script_sha256"):
            add_failure("data_version.consumer_script_sha256 inconsistent with fingerprints", "fingerprints")
        if data_version.get("arspectwin_code_sha256") != response_fp.get("arspectwin_code_sha256"):
            add_failure("data_version.arspectwin_code_sha256 inconsistent with fingerprints", "fingerprints")
        if data_version.get("arspectwin_code_version") != response_fp.get("arspectwin_code_version"):
            add_failure("data_version.arspectwin_code_version inconsistent with fingerprints", "fingerprints")
        if data_version.get("config_fingerprint") != response_fp.get("config_fingerprint"):
            add_failure("data_version.config_fingerprint inconsistent with fingerprints", "fingerprints")
        if data_version.get("fingerprint_schema") != PHASE16C_FINGERPRINT_SCHEMA:
            add_failure("data_version.fingerprint_schema must match fingerprint schema", "fingerprints")
        if data_version.get("model_asset_version") != response_fp.get("model_asset_version"):
            add_failure("data_version.model_asset_version inconsistent with fingerprints", "fingerprints")
    provenance = spectrum_result.get("provenance")
    if not isinstance(provenance, Mapping):
        add_failure("provenance mapping with fingerprints required for fingerprinted v0.2 response", "fingerprints")
    else:
        if provenance.get("fingerprint_schema") != PHASE16C_FINGERPRINT_SCHEMA:
            add_failure("provenance.fingerprint_schema must match fingerprint schema", "fingerprints")
        for key in ("config_fingerprint", "dataset_sha256_actual", "consumer_script_sha256"):
            if provenance.get(key) != response_fp.get(key):
                add_failure(f"provenance.{key} inconsistent with fingerprints", "fingerprints")
        if provenance.get("dataset_sha256_verified") is not True:
            add_failure("provenance.dataset_sha256_verified must be true", "fingerprints")
    if acceptance.get("fingerprints_present_ok") is not True:
        add_failure("solver_acceptance.fingerprints_present_ok must be true", "fingerprints")
    return info


def validate_spectral_charge_state_consistency(
    request_payload: Mapping[str, Any],
    spectrum_result: Mapping[str, Any],
    *,
    rel_tol: float = 1.0e-6,
    record_index: int | None = None,
) -> dict[str, Any]:
    """Validate exact Ar I/II conservation, charge ledger, identity, domain and residuals."""
    validate_arspec_cr_request(request_payload)
    failures: list[str] = []
    category_failures: dict[str, list[str]] = defaultdict(list)

    def add_failure(message: str, category: str = "general") -> None:
        failures.append(message)
        category_failures[category].append(message)

    if not isinstance(spectrum_result, Mapping):
        return {
            "ok": False,
            "failures": ["spectrum_result must be a mapping"],
            "record_index": record_index,
            "request_id": request_payload.get("request_id") if isinstance(request_payload, Mapping) else None,
        }

    non_finite_paths: list[str] = []
    _scan_non_finite(spectrum_result, "result", non_finite_paths)
    for path in non_finite_paths:
        add_failure(f"non-finite or unsupported numeric value at {path}", "finite")

    records = list(request_payload["records"])
    if record_index is None:
        raw_index = spectrum_result.get("request_record_index", 0)
        try:
            record_index = int(raw_index)
        except (TypeError, ValueError):
            add_failure(f"request_record_index must be an integer, got {raw_index!r}", "identity")
            record_index = 0
    if record_index < 0 or record_index >= len(records):
        raise ValueError(f"record_index {record_index} out of range for request with {len(records)} records")
    record = records[record_index]
    ar_star = record.get("ar_star_effective_lumped_m3")
    ar_star_value = 0.0 if ar_star is None else float(ar_star)
    targets = {
        "ArI": float(record["ar_ground_m3"]),
        "ArII": float(record["ar_ion_m3"]),
        "ArIII": 0.0,
        "total_ar_m3": float(record["total_ar_m3"]),
        "electron_density_m3": float(record["electron_density_m3"]),
        "ar_star_effective_lumped_m3": ar_star_value,
    }

    version = str(spectrum_result.get("schema_version"))
    if str(spectrum_result.get("schema")) != FIXED_STATE_SPECTRUM_SCHEMA:
        add_failure(
            f"schema must be {FIXED_STATE_SPECTRUM_SCHEMA!r}, got {spectrum_result.get('schema')!r}",
            "schema",
        )
    if version not in FIXED_STATE_SPECTRUM_SUPPORTED_VERSIONS:
        add_failure(
            f"schema_version must be one of {list(FIXED_STATE_SPECTRUM_SUPPORTED_VERSIONS)!r}, got {version!r}",
            "schema",
        )
    is_v02 = version == FIXED_STATE_SPECTRUM_LATEST_VERSION

    if spectrum_result.get("request_id") != request_payload.get("request_id"):
        add_failure("request_id does not match request", "identity")

    declared_targets = spectrum_result.get("input_targets_m3")
    if not isinstance(declared_targets, Mapping):
        add_failure("input_targets_m3 missing", "identity")
    else:
        for key in ("ArI", "ArII", "ArIII"):
            if key not in declared_targets:
                add_failure(f"input_targets_m3 missing {key}", "identity")
                continue
            got = _float_value(declared_targets[key], f"input_targets_m3[{key}]", failures)
            if got is None:
                continue
            expected = targets[key]
            if abs(got - expected) > rel_tol * max(abs(expected), 1.0e-30):
                add_failure(f"input_targets_m3[{key}] does not match request", "identity")
        if is_v02:
            if "total_ar_m3" not in declared_targets:
                add_failure("input_targets_m3 missing total_ar_m3", "identity")
            else:
                got_total = _float_value(
                    declared_targets["total_ar_m3"], "input_targets_m3[total_ar_m3]", failures
                )
                if got_total is not None and not _close(got_total, targets["total_ar_m3"], rel_tol=rel_tol):
                    add_failure("input_targets_m3[total_ar_m3] does not match request", "identity")

    totals = spectrum_result.get("species_totals_m3")
    if not isinstance(totals, Mapping):
        add_failure("species_totals_m3 missing", "particle_number")
        totals = {}
    species_rel_errors: dict[str, float] = {}
    species_totals_values: dict[str, float] = {}
    for key in ("ArI", "ArII", "ArIII"):
        if key not in totals:
            add_failure(f"species_totals_m3 missing {key}", "particle_number")
            species_totals_values[key] = 0.0
            continue
        value = _float_value(totals[key], f"species_totals_m3[{key}]", failures)
        if value is None:
            species_totals_values[key] = 0.0
            continue
        species_totals_values[key] = value
        if value < 0.0:
            add_failure(f"species_totals_m3[{key}] invalid: {value}", "particle_number")
        target = targets[key]
        rel = abs(value - target) / max(abs(target), 1.0e-30) if target > 0.0 else abs(value)
        species_rel_errors[key] = float(rel)
        if rel > rel_tol:
            add_failure(
                f"species_total[{key}]={value:.6e} does not preserve target {target:.6e} (rel={rel:.3e})",
                "particle_number",
            )

    accounted = (
        species_totals_values.get("ArI", 0.0)
        + species_totals_values.get("ArII", 0.0)
        + species_totals_values.get("ArIII", 0.0)
    )
    expected_accounted = targets["total_ar_m3"] - ar_star_value
    total_rel = abs(accounted - expected_accounted) / max(abs(expected_accounted), 1.0e-30)
    if total_rel > max(rel_tol, 10.0 * rel_tol):
        add_failure(
            f"accounted total Ar={accounted:.6e} != request total minus effective Ar*={expected_accounted:.6e}",
            "particle_number",
        )

    # Charge ledger / true-ne / mixed background handling.
    ne = _float_value(
        spectrum_result.get("electron_density_m3", targets["electron_density_m3"]),
        "electron_density_m3",
        failures,
    )
    if ne is None:
        ne = targets["electron_density_m3"]
    if ne <= 0.0:
        add_failure(f"electron_density_m3 invalid: {ne}", "charge")
    ar_charge_density = species_totals_values.get("ArII", 0.0) + 2.0 * species_totals_values.get("ArIII", 0.0)
    background_densities_response: dict[str, float] = {}
    background_ion_charge = 0.0
    if is_v02:
        request_background = record.get("background_ion_densities_m3")
        if not isinstance(request_background, Mapping):
            add_failure("request record missing background_ion_densities_m3", "charge_ledger")
            request_background = {}
        response_background = spectrum_result.get("background_ion_densities_m3")
        if not isinstance(response_background, Mapping):
            add_failure("background_ion_densities_m3 mapping required in v0.2 response", "charge_ledger")
            response_background = {}
        if set(response_background.keys()) != set(request_background.keys()):
            add_failure(
                "background_ion_densities_m3 keys must exactly preserve all non-Ar+ background ions",
                "charge_ledger",
            )
        for sid in sorted(set(response_background.keys()) & set(request_background.keys())):
            try:
                spec = get_species_spec(str(sid))
                canonical = canonical_species_id(str(sid))
            except ValueError:
                add_failure(f"background_ion_densities_m3 invalid ion {sid!r}", "charge_ledger")
                continue
            if canonical != str(sid) or spec.charge <= 0 or sid == "Ar+":
                add_failure(f"background_ion_densities_m3[{sid!r}] is not a canonical non-Ar+ ion", "charge_ledger")
                continue
            value = _float_value(
                response_background[sid], f"background_ion_densities_m3[{sid}]", failures
            )
            request_value = float(request_background[sid])
            if value is None or not _close(value, request_value, rel_tol=rel_tol, abs_tol=1.0e-12):
                add_failure(f"background_ion_densities_m3[{sid!r}] does not preserve request background", "charge_ledger")
                value = request_value
            background_densities_response[str(sid)] = value
            background_ion_charge += float(spec.charge) * value
        declared_bg_charge = _float_value(
            spectrum_result.get("background_ion_charge_density_m3"),
            "background_ion_charge_density_m3",
            failures,
        )
        if declared_bg_charge is None or not _close(
            declared_bg_charge, background_ion_charge, rel_tol=rel_tol, abs_tol=1.0e-9
        ):
            add_failure(
                "background_ion_charge_density_m3 inconsistent with preserved background ion ledger",
                "charge_ledger",
            )

        ledger_response = spectrum_result.get("charge_ledger_m3")
        if not isinstance(ledger_response, Mapping) or not isinstance(
            ledger_response.get("ion_densities_m3"), Mapping
        ):
            add_failure("charge_ledger_m3 complete ion ledger required in v0.2 response", "charge_ledger")
        else:
            response_ion_densities = ledger_response["ion_densities_m3"]
            request_ledger = record.get("charge_ledger_m3", {})
            request_ion_densities = request_ledger.get("ion_densities_m3", {}) if isinstance(request_ledger, Mapping) else {}
            if set(response_ion_densities.keys()) != set(request_ion_densities.keys()):
                add_failure(
                    "charge_ledger_m3.ion_densities_m3 keys must preserve every ion in the request ledger",
                    "charge_ledger",
                )
            if "Ar+" not in response_ion_densities:
                add_failure("charge_ledger_m3.ion_densities_m3 missing Ar+", "charge_ledger")
            else:
                ar_value = _float_value(
                    response_ion_densities["Ar+"], "charge_ledger_m3.ion_densities_m3[Ar+]", failures
                )
                if ar_value is None or not _close(
                    ar_value, species_totals_values.get("ArII", 0.0), rel_tol=rel_tol, abs_tol=1.0e-12
                ):
                    add_failure(
                        "charge_ledger_m3 Ar+ density inconsistent with solved ArII species total",
                        "charge_ledger",
                    )
            response_ion_charge_densities = ledger_response.get("ion_charge_densities_m3")
            response_ion_charges = ledger_response.get("ion_charges")
            if not isinstance(response_ion_charge_densities, Mapping):
                add_failure(
                    "charge_ledger_m3.ion_charge_densities_m3 mapping required in v0.2 response",
                    "charge_ledger",
                )
                response_ion_charge_densities = {}
            if not isinstance(response_ion_charges, Mapping):
                add_failure(
                    "charge_ledger_m3.ion_charges mapping required in v0.2 response",
                    "charge_ledger",
                )
                response_ion_charges = {}
            if set(response_ion_charge_densities.keys()) != set(response_ion_densities.keys()):
                add_failure(
                    "charge_ledger_m3.ion_charge_densities_m3 keys must match ion_densities_m3",
                    "charge_ledger",
                )
            if set(response_ion_charges.keys()) != set(response_ion_densities.keys()):
                add_failure(
                    "charge_ledger_m3.ion_charges keys must match ion_densities_m3",
                    "charge_ledger",
                )
            for sid, expected_density in background_densities_response.items():
                if sid not in response_ion_densities:
                    continue
                value = _float_value(
                    response_ion_densities[sid], f"charge_ledger_m3.ion_densities_m3[{sid}]", failures
                )
                if value is None or not _close(value, expected_density, rel_tol=rel_tol, abs_tol=1.0e-12):
                    add_failure(f"charge_ledger_m3 ion density for {sid!r} inconsistent", "charge_ledger")
            recomputed_ledger_charge = 0.0
            for sid, density_raw in response_ion_densities.items():
                sid_text = str(sid)
                try:
                    spec = get_species_spec(sid_text)
                    canonical = canonical_species_id(sid_text)
                except ValueError:
                    add_failure(f"charge_ledger_m3 invalid ion species {sid!r}", "charge_ledger")
                    continue
                if canonical != sid_text or spec.charge <= 0:
                    add_failure(f"charge_ledger_m3[{sid!r}] is not a canonical ion species", "charge_ledger")
                    continue
                density = _float_value(
                    density_raw, f"charge_ledger_m3.ion_densities_m3[{sid}]", failures
                )
                if sid in response_ion_charges:
                    charge_raw = response_ion_charges[sid]
                    if (
                        isinstance(charge_raw, bool)
                        or not isinstance(charge_raw, numbers.Integral)
                        or int(charge_raw) != int(spec.charge)
                    ):
                        add_failure(
                            f"charge_ledger_m3.ion_charges[{sid!r}] must equal canonical charge {spec.charge}",
                            "charge_ledger",
                        )
                if sid in response_ion_charge_densities:
                    declared_ion_charge = _float_value(
                        response_ion_charge_densities[sid],
                        f"charge_ledger_m3.ion_charge_densities_m3[{sid}]",
                        failures,
                    )
                    if declared_ion_charge is not None and density is not None and not _close(
                        declared_ion_charge,
                        float(spec.charge) * density,
                        rel_tol=rel_tol,
                        abs_tol=1.0e-12,
                    ):
                        add_failure(
                            f"charge_ledger_m3.ion_charge_densities_m3[{sid!r}] inconsistent with ion density and charge",
                            "charge_ledger",
                        )
                if density is None:
                    continue
                recomputed_ledger_charge += float(spec.charge) * density
            ledger_total = _float_value(
                ledger_response.get("total_ion_charge_density_m3"),
                "charge_ledger_m3.total_ion_charge_density_m3",
                failures,
            )
            if ledger_total is None or not _close(
                ledger_total, recomputed_ledger_charge, rel_tol=rel_tol, abs_tol=1.0e-9
            ):
                add_failure(
                    "charge_ledger_m3.total_ion_charge_density_m3 inconsistent with ion densities",
                    "charge_ledger",
                )
            ledger_ne = _float_value(
                ledger_response.get("electron_density_m3"),
                "charge_ledger_m3.electron_density_m3",
                failures,
            )
            if ledger_ne is None or not _close(ledger_ne, ne, rel_tol=rel_tol, abs_tol=1.0e-12):
                add_failure("charge_ledger_m3.electron_density_m3 must equal true ne", "charge_ledger")
            if "relative_error_to_true_ne" in ledger_response:
                add_failure(
                    "charge_ledger_m3.relative_error_to_true_ne is not a v0.2 field; "
                    "use charge_neutrality_relative_error",
                    "charge_ledger",
                )
            if "charge_neutrality_relative_error" not in ledger_response:
                add_failure(
                    "charge_ledger_m3.charge_neutrality_relative_error required in v0.2 response",
                    "charge_ledger",
                )
            else:
                ledger_rel = _float_value(
                    ledger_response.get("charge_neutrality_relative_error"),
                    "charge_ledger_m3.charge_neutrality_relative_error",
                    failures,
                )
                expected_ledger_rel = abs(recomputed_ledger_charge - ne) / max(abs(ne), 1.0e-30)
                if ledger_rel is not None and (
                    ledger_rel < 0.0 or abs(ledger_rel - expected_ledger_rel) > 1.0e-6
                ):
                    add_failure(
                        "charge_ledger_m3.charge_neutrality_relative_error inconsistent with ion ledger and true ne",
                        "charge_ledger",
                    )
            ledger_ar_charge = _float_value(
                ledger_response.get("ar_charge_density_m3"),
                "charge_ledger_m3.ar_charge_density_m3",
                failures,
            )
            if ledger_ar_charge is None or not _close(
                ledger_ar_charge, ar_charge_density, rel_tol=rel_tol, abs_tol=1.0e-9
            ):
                add_failure(
                    "charge_ledger_m3.ar_charge_density_m3 inconsistent with solved Ar species totals",
                    "charge_ledger",
                )
            ledger_bg_charge = _float_value(
                ledger_response.get("background_ion_charge_density_m3"),
                "charge_ledger_m3.background_ion_charge_density_m3",
                failures,
            )
            if ledger_bg_charge is None or not _close(
                ledger_bg_charge, background_ion_charge, rel_tol=rel_tol, abs_tol=1.0e-9
            ):
                add_failure(
                    "charge_ledger_m3.background_ion_charge_density_m3 inconsistent with preserved background ions",
                    "charge_ledger",
                )
            if (
                ledger_response.get("background_policy")
                != "inactive_background_ions_preserved_not_solved_metal_cr_excluded"
            ):
                add_failure(
                    "charge_ledger_m3.background_policy must declare inactive background ions without metal CR",
                    "charge_ledger",
                )
            if ledger_response.get("includes_all_state_ions") is not True:
                add_failure("charge_ledger_m3.includes_all_state_ions must be true", "charge_ledger")
            if ledger_response.get("ar_star_in_charge_ledger") is not False:
                add_failure("charge_ledger_m3.ar_star_in_charge_ledger must be false", "charge_ledger")
            if recomputed_ledger_charge < 0.0:
                add_failure("charge ledger total charge density must be non-negative", "charge_ledger")

    charge_density = ar_charge_density + background_ion_charge
    declared_charge_density_raw = spectrum_result.get("charge_density_m3")
    if declared_charge_density_raw is not None:
        declared_charge_density = _float_value(
            declared_charge_density_raw, "charge_density_m3", failures
        )
        if declared_charge_density is not None and not _close(
            declared_charge_density, charge_density, rel_tol=rel_tol, abs_tol=1.0e-9
        ):
            add_failure(
                "declared charge_density_m3 inconsistent with species totals and background ion ledger",
                "charge_ledger",
            )
    if is_v02:
        declared_ar_charge = spectrum_result.get("ar_charge_density_m3")
        if declared_ar_charge is None:
            add_failure("ar_charge_density_m3 required in v0.2 response", "charge_ledger")
        else:
            ar_value = _float_value(declared_ar_charge, "ar_charge_density_m3", failures)
            if ar_value is None or not _close(
                ar_value, ar_charge_density, rel_tol=rel_tol, abs_tol=1.0e-9
            ):
                add_failure("ar_charge_density_m3 inconsistent with Ar species totals", "charge_ledger")
        if "charge_density_m3" not in spectrum_result:
            add_failure("charge_density_m3 required in v0.2 response", "charge_ledger")

    charge_rel = abs(charge_density - ne) / max(abs(ne), 1.0e-30)
    if is_v02 and "charge_neutrality_relative_error" not in spectrum_result:
        add_failure("charge_neutrality_relative_error required in v0.2 response", "charge")
    declared_charge_rel = spectrum_result.get("charge_neutrality_relative_error")
    if declared_charge_rel is not None:
        declared_rel_float = _float_value(
            declared_charge_rel, "charge_neutrality_relative_error", failures
        )
        if declared_rel_float is not None and (
            declared_rel_float < 0.0 or abs(declared_rel_float - charge_rel) > 1.0e-6
        ):
            add_failure(
                "declared charge_neutrality_relative_error inconsistent with species totals/ne",
                "charge",
            )
    if charge_rel > rel_tol:
        add_failure(
            f"charge neutrality violated: total_ion_charge={charge_density:.6e} vs ne={ne:.6e} (rel={charge_rel:.3e})",
            "charge",
        )

    if is_v02 and isinstance(record.get("charge_ledger_m3"), Mapping):
        input_charge = float(record["charge_ledger_m3"]["total_ion_charge_density_m3"])
        input_charge_rel = abs(input_charge - ne) / max(abs(ne), 1.0e-30)
        if input_charge_rel > rel_tol:
            add_failure(
                f"input request charge ledger is not neutral with true ne (rel={input_charge_rel:.3e})",
                "charge",
            )
    else:
        input_charge = targets["ArII"]
        input_charge_rel = abs(targets["ArII"] - ne) / max(abs(ne), 1.0e-30)
        if input_charge_rel > rel_tol:
            add_failure(
                f"input request is not charge neutral for pure-Ar fixed-state solve: "
                f"Ar+={targets['ArII']:.6e} vs ne={ne:.6e} (rel={input_charge_rel:.3e})",
                "charge",
            )

    # Identity / data version / applicability (v0.2).
    data_version_info: dict[str, Any] = {}
    applicability_info: dict[str, Any] = {}
    wavelength_range: list[float] | None = None
    if is_v02:
        data_version_info, applicability_pack = _validate_v02_identity_and_version(
            request_payload,
            record,
            spectrum_result,
            record_index,
            rel_tol=rel_tol,
            targets=targets,
            add_failure=add_failure,
        )
        applicability_info = applicability_pack["applicability"]
        wavelength_range = applicability_pack["wavelength_range_nm"]

    phase16c_info: dict[str, Any] = {"protocol_active": False, "eedf_protocol": {}, "fingerprints": {}}
    if is_v02:
        phase16c_info = _validate_phase16c_extensions(
            request_payload, record, spectrum_result, add_failure
        )

    # Constraint residual vs replaced-equation external source/sink (v0.2).
    constraint_info: dict[str, Any] = {}
    equilibrium_info: dict[str, Any] = {}
    replaced_info: dict[str, Any] = {}
    if is_v02:
        constraint = spectrum_result.get("constraint_residuals")
        if not isinstance(constraint, Mapping):
            add_failure("constraint_residuals mapping required in v0.2 response", "constraint_residual")
            constraint = {}
        else:
            constraint_info = dict(constraint)
            by_species = constraint.get("by_species_m3")
            rel_by_species = constraint.get("relative_by_species")
            tolerance = _float_value(
                constraint.get("tolerance_relative"),
                "constraint_residuals.tolerance_relative",
                [],
            )
            semantics = constraint.get("semantics")
            if not isinstance(by_species, Mapping) or not isinstance(rel_by_species, Mapping):
                add_failure("constraint_residuals must report by_species_m3 and relative_by_species", "constraint_residual")
            else:
                for species in ("ArI", "ArII", "ArIII"):
                    if species not in by_species or species not in rel_by_species:
                        add_failure(f"constraint_residuals missing species {species}", "constraint_residual")
                        continue
                    declared_residual = _float_value(
                        by_species[species], f"constraint_residuals.by_species_m3[{species}]", failures
                    )
                    declared_rel = _float_value(
                        rel_by_species[species], f"constraint_residuals.relative_by_species[{species}]", failures
                    )
                    if declared_residual is None or declared_rel is None:
                        continue
                    recomputed_residual = species_totals_values.get(species, 0.0) - targets[species]
                    target = targets[species]
                    recomputed_rel = abs(recomputed_residual) / max(abs(target), 1.0e-30) if target > 0.0 else abs(recomputed_residual)
                    if not _close(
                        declared_residual,
                        recomputed_residual,
                        rel_tol=rel_tol,
                        abs_tol=max(1.0e-12, rel_tol * max(abs(target), 1.0)),
                    ):
                        add_failure(
                            f"constraint_residuals.by_species_m3[{species}] inconsistent with species total minus target",
                            "constraint_residual",
                        )
                    if not _close(
                        declared_rel,
                        recomputed_rel,
                        rel_tol=1.0e-6,
                        abs_tol=max(1.0e-12, rel_tol),
                    ):
                        add_failure(
                            f"constraint_residuals.relative_by_species[{species}] inconsistent",
                            "constraint_residual",
                        )
                    worst_rel = max(declared_rel, recomputed_rel)
                    if tolerance is not None and worst_rel > tolerance:
                        add_failure(
                            f"constraint residual for {species} exceeds tolerance ({worst_rel:.3e} > {tolerance:.3e})",
                            "constraint_residual",
                        )
            if tolerance is None or tolerance <= 0.0:
                add_failure("constraint_residuals.tolerance_relative must be finite > 0", "constraint_residual")
            if constraint.get("ok") is not True:
                add_failure("constraint_residuals.ok must be true", "constraint_residual")
            if not isinstance(semantics, str) or "constraint" not in semantics.lower():
                add_failure("constraint_residuals.semantics must explicitly describe constraint-row residual", "constraint_residual")

        equilibrium = spectrum_result.get("equilibrium_residuals")
        if not isinstance(equilibrium, Mapping):
            add_failure("equilibrium_residuals mapping required in v0.2 response", "equilibrium_residual")
            equilibrium = {}
        else:
            equilibrium_info = dict(equilibrium)
            max_abs = _float_value(
                equilibrium.get("nonconstraint_max_abs_m3_s"),
                "equilibrium_residuals.nonconstraint_max_abs_m3_s",
                failures,
            )
            normalized = _float_value(
                equilibrium.get("nonconstraint_normalized"),
                "equilibrium_residuals.nonconstraint_normalized",
                failures,
            )
            row_count_raw = equilibrium.get("row_count")
            semantics = equilibrium.get("semantics")
            if max_abs is None or max_abs < 0.0:
                add_failure("equilibrium_residuals.nonconstraint_max_abs_m3_s must be finite >= 0", "equilibrium_residual")
            if normalized is None or normalized < 0.0:
                add_failure("equilibrium_residuals.nonconstraint_normalized must be finite >= 0", "equilibrium_residual")
            if not isinstance(row_count_raw, int) or isinstance(row_count_raw, bool) or row_count_raw <= 0:
                add_failure("equilibrium_residuals.row_count must be a positive integer", "equilibrium_residual")
            if isinstance(semantics, str) and not semantics.strip():
                add_failure("equilibrium_residuals.semantics must not be empty", "equilibrium_residual")
            if not isinstance(semantics, str):
                add_failure("equilibrium_residuals.semantics is required", "equilibrium_residual")
            if equilibrium.get("ok") is not True:
                add_failure("equilibrium_residuals.ok must be true", "equilibrium_residual")
            if normalized is not None and normalized > 1.0e-8:
                add_failure(
                    f"nonconstraint equilibrium residual normalized {normalized:.3e} exceeds 1e-8",
                    "equilibrium_residual",
                )
            top_normalized = _float_value(
                spectrum_result.get("full_matrix_normalized_residual"),
                "full_matrix_normalized_residual",
                failures,
            )
            top_max_abs = _float_value(
                spectrum_result.get("full_matrix_max_abs_nonconstraint_residual_m3_s"),
                "full_matrix_max_abs_nonconstraint_residual_m3_s",
                failures,
            )
            if normalized is not None and top_normalized is not None and not _close(
                normalized, top_normalized, rel_tol=rel_tol, abs_tol=1.0e-15
            ):
                add_failure(
                    "equilibrium_residuals.nonconstraint_normalized inconsistent with full_matrix_normalized_residual",
                    "equilibrium_residual",
                )
            if max_abs is not None and top_max_abs is not None and not _close(
                max_abs, top_max_abs, rel_tol=rel_tol, abs_tol=1.0e-9
            ):
                add_failure(
                    "equilibrium_residuals.nonconstraint_max_abs_m3_s inconsistent with full_matrix_max_abs_nonconstraint_residual_m3_s",
                    "equilibrium_residual",
                )

        replaced = spectrum_result.get("replaced_equilibrium_equations")
        if not isinstance(replaced, Mapping):
            add_failure(
                "replaced_equilibrium_equations mapping required in v0.2 response",
                "replaced_equation",
            )
            replaced = {}
        else:
            replaced_info = dict(replaced)
            rows = replaced.get("replaced_rows_by_species")
            balance = replaced.get("replaced_row_balance_residual_Ap_m3_s")
            external = replaced.get("external_source_sink_term_S_m3_s")
            sign_convention = replaced.get("sign_convention")
            semantics = replaced.get("semantics")
            if not isinstance(rows, Mapping) or not isinstance(balance, Mapping) or not isinstance(external, Mapping):
                add_failure(
                    "replaced_equilibrium_equations must report replaced_rows_by_species, replaced_row_balance_residual_Ap_m3_s and external_source_sink_term_S_m3_s",
                    "replaced_equation",
                )
            else:
                for species in ("ArI", "ArII"):
                    if species not in rows or species not in balance or species not in external:
                        add_failure(
                            f"replaced_equilibrium_equations missing species {species}",
                            "replaced_equation",
                        )
                        continue
                    row = rows[species]
                    if not isinstance(row, int) or isinstance(row, bool) or row < 0:
                        add_failure(
                            f"replaced_equilibrium_equations.replaced_rows_by_species[{species}] must be a non-negative integer",
                            "replaced_equation",
                        )
                    balance_value = _float_value(
                        balance[species],
                        f"replaced_equilibrium_equations.replaced_row_balance_residual_Ap_m3_s[{species}]",
                        failures,
                    )
                    external_value = _float_value(
                        external[species],
                        f"replaced_equilibrium_equations.external_source_sink_term_S_m3_s[{species}]",
                        failures,
                    )
                    if balance_value is not None and external_value is not None and not _close(
                        external_value, -balance_value, rel_tol=1.0e-9, abs_tol=1.0e-9
                    ):
                        add_failure(
                            f"replaced_equilibrium_equations external source/sink for {species} must equal -A p",
                            "replaced_equation",
                        )
            top_external = spectrum_result.get("removed_row_external_source_m3_s")
            if "removed_row_external_source_m3_s" not in spectrum_result:
                add_failure(
                    "removed_row_external_source_m3_s alias required in v0.2 response",
                    "replaced_equation",
                )
            elif not isinstance(top_external, Mapping):
                add_failure(
                    "removed_row_external_source_m3_s must be a mapping with ArI and ArII",
                    "replaced_equation",
                )
            else:
                if set(top_external.keys()) != {"ArI", "ArII"}:
                    add_failure(
                        "removed_row_external_source_m3_s must contain exactly ArI and ArII",
                        "replaced_equation",
                    )
                if isinstance(external, Mapping):
                    for species in ("ArI", "ArII"):
                        if species not in external or species not in top_external:
                            continue
                        external_value = _float_value(
                            external[species],
                            f"replaced_equilibrium_equations.external_source_sink_term_S_m3_s[{species}]",
                            failures,
                        )
                        top_value = _float_value(
                            top_external[species],
                            f"removed_row_external_source_m3_s[{species}]",
                            failures,
                        )
                        if external_value is not None and top_value is not None and not _close(
                            top_value, external_value, rel_tol=rel_tol, abs_tol=1.0e-9
                        ):
                            add_failure(
                                f"removed_row_external_source_m3_s[{species}] must equal external_source_sink_term_S_m3_s",
                                "replaced_equation",
                            )
            if replaced.get("distinct_from_constraint_residuals") is not True:
                add_failure(
                    "replaced_equilibrium_equations.distinct_from_constraint_residuals must be true",
                    "replaced_equation",
                )
            if not isinstance(sign_convention, str) or not sign_convention.strip():
                add_failure("replaced_equilibrium_equations.sign_convention is required", "replaced_equation")
            if not isinstance(semantics, str) or "constraint" not in semantics.lower():
                add_failure(
                    "replaced_equilibrium_equations.semantics must distinguish replaced-equation source/sink from constraint residuals",
                    "replaced_equation",
                )

    acceptance = spectrum_result.get("solver_acceptance")
    if not isinstance(acceptance, Mapping):
        add_failure("solver_acceptance missing", "solver_acceptance")
        acceptance = {}
    for key in REQUIRED_SOLVER_ACCEPTANCE:
        if acceptance.get(key) is not True:
            add_failure(f"solver_acceptance[{key}] must be true, got {acceptance.get(key)!r}", "solver_acceptance")
    computed_flags = {
        "request_identity_ok": not category_failures["identity"],
        "data_version_ok": not category_failures["data_version"],
        "applicability_domain_ok": not category_failures["applicability"],
        "charge_ledger_complete_ok": not category_failures["charge_ledger"] and not category_failures["charge"],
        "constraint_residual_ok": not category_failures["constraint_residual"],
        "equilibrium_rows_residual_ok": not category_failures["equilibrium_residual"],
        "replaced_row_source_sink_distinguished_ok": not category_failures["replaced_equation"],
    }
    if is_v02:
        for key in REQUIRED_V02_SOLVER_ACCEPTANCE:
            if acceptance.get(key) is not True:
                add_failure(f"solver_acceptance[{key}] must be true, got {acceptance.get(key)!r}", "solver_acceptance")
            elif not computed_flags[key]:
                add_failure(
                    f"solver_acceptance[{key}] declared true but validation detected related failures",
                    "solver_acceptance",
                )

    lines = spectrum_result.get("lines")
    if not isinstance(lines, list) or not lines:
        add_failure("lines must be a non-empty list", "lines")
        lines = []
    line_counts = {"ArI": 0, "ArII": 0, "ArIII": 0}
    bad_species_lines = 0
    for line in lines:
        if not isinstance(line, Mapping):
            bad_species_lines += 1
            continue
        species = line.get("species")
        if species not in line_counts:
            bad_species_lines += 1
            continue
        if not _species_matches_line(line, str(species)):
            bad_species_lines += 1
            continue
        radiance_raw = line.get("radiance_W_m2_sr")
        if isinstance(radiance_raw, bool) or not isinstance(radiance_raw, numbers.Real):
            bad_species_lines += 1
            continue
        radiance = float(radiance_raw)
        if not math.isfinite(radiance) or radiance < 0.0:
            bad_species_lines += 1
            continue
        if is_v02:
            wavelength = _float_value(line.get("wavelength_nm"), "line.wavelength_nm", failures)
            if wavelength is None or wavelength <= 0.0:
                bad_species_lines += 1
                continue
            if wavelength_range is not None and not (
                wavelength_range[0] - 1.0e-9 <= wavelength <= wavelength_range[1] + 1.0e-9
            ):
                add_failure(
                    f"line wavelength {wavelength} nm outside declared applicability wavelength_range_nm {wavelength_range}",
                    "applicability",
                )
        if radiance > 0.0:
            line_counts[str(species)] += 1
    if bad_species_lines:
        add_failure(
            f"{bad_species_lines} spectral lines lack exact, consistent species identifiers",
            "lines",
        )
    for species in EXACT_SPECTRAL_SPECIES:
        if line_counts[species] <= 0:
            add_failure(
                f"no positive-radiance spectral lines with exact species identifier {species!r}",
                "lines",
            )

    declared_counts = spectrum_result.get("line_counts_by_species")
    if isinstance(declared_counts, Mapping):
        for species in EXACT_SPECTRAL_SPECIES:
            try:
                declared_count = int(declared_counts.get(species, 0))
            except (TypeError, ValueError):
                add_failure(f"line_counts_by_species[{species}] must be an integer", "lines")
                continue
            if declared_count != line_counts[species]:
                add_failure(
                    f"declared line_counts_by_species[{species}]="
                    f"{declared_counts.get(species)!r} != observed {line_counts[species]}",
                    "lines",
                )
    else:
        add_failure("line_counts_by_species missing", "lines")

    key_lines = spectrum_result.get("key_lines")
    key_species: set[str] = set()
    if not isinstance(key_lines, list) or not key_lines:
        add_failure("key_lines must be a non-empty list", "lines")
        key_lines = []
    for line in key_lines:
        if not isinstance(line, Mapping):
            add_failure("key_lines entry is not an object", "lines")
            continue
        species = line.get("species")
        radiance_raw = line.get("radiance_W_m2_sr")
        if species not in EXACT_SPECTRAL_SPECIES:
            add_failure(f"key line lacks exact species identifier: {species!r}", "lines")
            continue
        if not _species_matches_line(line, str(species)):
            add_failure(f"key line species/transition mismatch for {species!r}", "lines")
            continue
        if (
            isinstance(radiance_raw, bool)
            or not isinstance(radiance_raw, numbers.Real)
            or not math.isfinite(float(radiance_raw))
            or float(radiance_raw) <= 0.0
        ):
            add_failure(f"key line {line.get('name')!r} has invalid radiance", "lines")
            continue
        if is_v02:
            wavelength = _float_value(line.get("wavelength_nm"), "key_line.wavelength_nm", failures)
            if wavelength is None or wavelength <= 0.0:
                add_failure(f"key line {line.get('name')!r} has invalid wavelength", "lines")
                continue
            if wavelength_range is not None and not (
                wavelength_range[0] - 1.0e-9 <= wavelength <= wavelength_range[1] + 1.0e-9
            ):
                add_failure(
                    f"key line wavelength {wavelength} nm outside declared applicability range",
                    "applicability",
                )
        key_species.add(str(species))
    for species in EXACT_SPECTRAL_SPECIES:
        if species not in key_species:
            add_failure(f"key_lines has no positive exact-species line for {species!r}", "lines")

    return {
        "ok": len(failures) == 0,
        "failures": failures,
        "schema_version": version,
        "is_v02": is_v02,
        "record_index": int(record_index),
        "request_id": request_payload.get("request_id"),
        "request_content_sha256": request_payload.get("request_content_sha256"),
        "input_targets_m3": targets,
        "species_totals_m3": {
            "ArI": species_totals_values.get("ArI", 0.0),
            "ArII": species_totals_values.get("ArII", 0.0),
            "ArIII": species_totals_values.get("ArIII", 0.0),
        },
        "species_relative_errors": species_rel_errors,
        "accounted_total_ar_relative_error": float(total_rel),
        "charge_density_m3": float(charge_density),
        "ar_charge_density_m3": float(ar_charge_density),
        "background_ion_densities_m3": background_densities_response,
        "background_ion_charge_density_m3": float(background_ion_charge),
        "electron_density_m3": float(ne),
        "charge_neutrality_relative_error": float(charge_rel),
        "input_charge_density_m3": float(input_charge),
        "input_charge_neutrality_relative_error": float(input_charge_rel),
        "line_counts_by_species": line_counts,
        "key_line_species": sorted(key_species),
        "bad_species_line_count": int(bad_species_lines),
        "solver_acceptance": dict(acceptance),
        "data_version": data_version_info,
        "applicability": applicability_info,
        "wavelength_range_nm": wavelength_range,
        "constraint_residuals": constraint_info,
        "equilibrium_residuals": equilibrium_info,
        "replaced_equilibrium_equations": replaced_info,
        "phase16c_protocol_active": bool(phase16c_info.get("protocol_active")),
        "eedf_protocol": phase16c_info.get("eedf_protocol", {}),
        "fingerprints": phase16c_info.get("fingerprints", {}),
        "computed_acceptance_flags": computed_flags,
    }
