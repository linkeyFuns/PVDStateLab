"""Configurable batch orchestration for PVD condition and spectral pipeline tasks (Phase 16B).

A batch spec lists homogeneous condition tasks (existing ``run_condition_config``
configs) and/or spectral pipeline tasks (``run_spectral_pipeline`` on a supplied
state or on a dependency task's exported state).  The orchestrator adds:

- strict spec validation with dependency ordering and cycle detection;
- model/state/backend compatibility checks;
- deterministic per-task cache keys and integrity-checked cache entries;
- atomic per-task status tracking and resumable failure recovery;
- bounded retries per task while keeping remaining tasks runnable.

The batch runner never invents physics, never changes A-line equations and never
imports ArSpecTwin; external spectra always go through the standalone consumer
subprocess configured in the task.
"""

from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import time
import traceback
from typing import Any, Mapping, Sequence

from pvdplasmatwin import __version__
from pvdplasmatwin.capabilities import (
    CapabilityError,
    capability_reference,
)
from pvdplasmatwin.fingerprints import (
    PIPELINE_FINGERPRINT_SCHEMA,
    arspectwin_code_fingerprint,
    model_asset_fingerprint,
    package_code_fingerprint,
    sha256_file as fingerprint_sha256_file,
)
from pvdplasmatwin.interop import (
    ArspecAdapterError,
    build_arspec_cr_request,
)
from pvdplasmatwin.spectral_pipeline import (
    DEFAULT_CONSUMER_SCRIPT,
    SUPPORTED_BACKENDS,
    run_spectral_pipeline,
)
from pvdplasmatwin.state import (
    SUPPORTED_LOAD_SCHEMA_VERSIONS,
    load_plasma_state,
)
from pvdplasmatwin.workflows import (
    ConfigError,
    MODEL_CAPABILITY_IDS,
    load_condition_config,
    load_device_config,
    run_condition_config,
)

BATCH_SPEC_SCHEMA = "pvdplasmatwin_batch_spec"
BATCH_SPEC_VERSION = "0.1.0"
BATCH_STATUS_SCHEMA = "pvdplasmatwin_batch_status"
BATCH_STATUS_VERSION = "0.1.0"
BATCH_CACHE_SCHEMA = "pvdplasmatwin_batch_cache_entry"
BATCH_CACHE_VERSION = "0.2.0"
TASK_KINDS = ("condition", "spectral")
_TASK_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
_PATH_KEYS = ("python_executable", "asset_root", "consumer_script", "arspectwin_src", "cache_dir", "response_dir")
_TOP_FIELDS = {"schema", "schema_version", "batch_id", "description", "notes", "defaults", "tasks"}
_DEFAULT_FIELDS = {"max_retries"}
_COMMON_TASK_FIELDS = {"task_id", "kind", "description", "depends_on", "output_subdir", "max_retries"}
_CONDITION_TASK_FIELDS = _COMMON_TASK_FIELDS | {"config_path"}
_SPECTRAL_TASK_FIELDS = _COMMON_TASK_FIELDS | {
    "state_path",
    "state_from_task",
    "backend",
    "backend_config",
    "request_id",
    "created_utc",
    "request_path",
    "time_indices",
    "zone_ids",
    "zone_weights",
    "include_transitions",
    "write_csv",
    "rel_tol",
}


class BatchError(ValueError):
    """Invalid batch specification or unrecoverable orchestration state."""


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def _reject_json_constant(token: str) -> Any:
    raise BatchError(f"non-finite JSON numeric constant {token!r} is not allowed")


def _load_json_strict(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"), parse_constant=_reject_json_constant)
    except BatchError:
        raise
    except Exception as exc:  # noqa: BLE001
        raise BatchError(f"failed to read strict JSON {path}: {exc}") from exc


def _assert_finite(value: Any, path: str = "payload") -> None:
    if value is None or isinstance(value, (str, bool)):
        return
    if isinstance(value, (int, float)):
        if not math.isfinite(float(value)):
            raise BatchError(f"non-finite numeric value at {path}")
        return
    if isinstance(value, Mapping):
        for key, item in value.items():
            _assert_finite(item, f"{path}.{key}")
        return
    if isinstance(value, (list, tuple)):
        for index, item in enumerate(value):
            _assert_finite(item, f"{path}[{index}]")
        return
    raise BatchError(f"unsupported value type at {path}: {type(value).__name__}")


def _atomic_write_json(path: Path, payload: Mapping[str, Any]) -> None:
    _assert_finite(payload)
    path.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    tmp = path.with_name(f"{path.name}.tmp-{os.getpid()}")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    os.replace(tmp, path)


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _sha256_json(payload: Any) -> str:
    text = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _resolve_relative(value: Any, base_dir: Path) -> Path:
    path = Path(str(value))
    if not path.is_absolute():
        path = (base_dir / path).resolve()
    return path


def _validate_output_subdir(value: Any, default: str, label: str) -> str:
    text = str(value if value is not None else default).strip()
    if not text:
        raise BatchError(f"{label}: output_subdir must not be empty")
    candidate = Path(text)
    if candidate.is_absolute() or ".." in candidate.parts:
        raise BatchError(f"{label}: output_subdir must be a relative path without '..'")
    normalized = candidate.as_posix()
    if normalized in {"", "."} or all(part == "." for part in PurePosixPath(normalized).parts):
        raise BatchError(f"{label}: output_subdir must name a task subdirectory, not the tasks root")
    return normalized


def load_batch_spec(path: str | Path) -> dict[str, Any]:
    source = Path(path)
    if not source.is_file():
        raise BatchError(f"batch spec not found: {source}")
    payload = _load_json_strict(source)
    if not isinstance(payload, Mapping):
        raise BatchError("batch spec root must be a JSON object")
    return dict(payload)


def _validate_task_fields(task: Mapping[str, Any], index: int) -> None:
    kind = task.get("kind")
    allowed = _CONDITION_TASK_FIELDS if kind == "condition" else _SPECTRAL_TASK_FIELDS if kind == "spectral" else None
    if allowed is None:
        raise BatchError(f"tasks[{index}].kind must be one of {list(TASK_KINDS)}, got {kind!r}")
    unknown = set(task) - allowed
    if unknown:
        raise BatchError(f"tasks[{index}] has unknown field(s) for kind {kind!r}: {sorted(unknown)}")
    task_id = str(task.get("task_id", "")).strip()
    if not task_id or not _TASK_ID_RE.match(task_id):
        raise BatchError(
            f"tasks[{index}].task_id must match {_TASK_ID_RE.pattern!r}, got {task.get('task_id')!r}"
        )
    depends = task.get("depends_on", [])
    if depends is None:
        depends = []
    if not isinstance(depends, list) or any(not isinstance(item, str) or not item.strip() for item in depends):
        raise BatchError(f"tasks[{index}].depends_on must be a list of non-empty task ids")
    if len(set(depends)) != len(depends):
        raise BatchError(f"tasks[{index}].depends_on contains duplicates")
    if task_id in depends:
        raise BatchError(f"tasks[{index}].depends_on must not include itself")
    max_retries = task.get("max_retries")
    if max_retries is not None and (
        isinstance(max_retries, bool) or not isinstance(max_retries, int) or max_retries < 0
    ):
        raise BatchError(f"tasks[{index}].max_retries must be a non-negative integer")
    if kind == "condition":
        if not isinstance(task.get("config_path"), str) or not task["config_path"].strip():
            raise BatchError(f"tasks[{index}] condition task requires non-empty config_path")
    else:
        backend = str(task.get("backend", "contract_test"))
        if backend not in SUPPORTED_BACKENDS:
            raise BatchError(
                f"tasks[{index}].backend must be one of {list(SUPPORTED_BACKENDS)}, got {backend!r}"
            )
        state_path = task.get("state_path")
        state_from_task = task.get("state_from_task")
        if (state_path is None) == (state_from_task is None):
            raise BatchError(
                f"tasks[{index}] spectral task requires exactly one of state_path or state_from_task"
            )
        if state_from_task is not None:
            if not isinstance(state_from_task, str) or not state_from_task.strip():
                raise BatchError(f"tasks[{index}].state_from_task must be a non-empty task id")
            if state_from_task not in (depends or []):
                raise BatchError(
                    f"tasks[{index}].state_from_task {state_from_task!r} must be listed in depends_on"
                )
        bc = task.get("backend_config", {})
        if bc is not None and not isinstance(bc, Mapping):
            raise BatchError(f"tasks[{index}].backend_config must be a JSON object")
        time_indices = task.get("time_indices")
        if time_indices is not None:
            if not isinstance(time_indices, list) or any(
                isinstance(v, bool) or not isinstance(v, int) for v in time_indices
            ):
                raise BatchError(f"tasks[{index}].time_indices must be a list of integers")
        zone_ids = task.get("zone_ids")
        if zone_ids is not None:
            if not isinstance(zone_ids, list) or any(not isinstance(v, str) for v in zone_ids):
                raise BatchError(f"tasks[{index}].zone_ids must be a list of strings")
        weights = task.get("zone_weights")
        if weights is not None:
            if not isinstance(weights, Mapping):
                raise BatchError(f"tasks[{index}].zone_weights must be a mapping")
            for zone_id, weight in weights.items():
                if isinstance(weight, bool) or not isinstance(weight, (int, float)) or not math.isfinite(float(weight)):
                    raise BatchError(f"tasks[{index}].zone_weights[{zone_id!r}] must be finite")
        rel_tol = task.get("rel_tol")
        if rel_tol is not None and (
            isinstance(rel_tol, bool) or not isinstance(rel_tol, (int, float)) or not math.isfinite(float(rel_tol)) or float(rel_tol) <= 0.0
        ):
            raise BatchError(f"tasks[{index}].rel_tol must be finite and > 0")


def validate_batch_spec(spec: Mapping[str, Any], *, spec_path: str | Path | None = None) -> dict[str, Any]:
    """Validate structural/schema rules, dependency graph and output path safety."""
    if not isinstance(spec, Mapping):
        raise BatchError("batch spec must be a JSON object")
    if spec.get("schema") != BATCH_SPEC_SCHEMA:
        raise BatchError(f"schema must be {BATCH_SPEC_SCHEMA!r}, got {spec.get('schema')!r}")
    if str(spec.get("schema_version")) != BATCH_SPEC_VERSION:
        raise BatchError(
            f"unsupported schema_version {spec.get('schema_version')!r}; expected {BATCH_SPEC_VERSION!r}"
        )
    unknown_top = set(spec) - _TOP_FIELDS
    if unknown_top:
        raise BatchError(f"unknown batch spec field(s): {sorted(unknown_top)}")
    batch_id = str(spec.get("batch_id", "")).strip()
    if not batch_id or not _TASK_ID_RE.match(batch_id):
        raise BatchError(f"batch_id must match {_TASK_ID_RE.pattern!r}, got {spec.get('batch_id')!r}")
    defaults = spec.get("defaults", {})
    if defaults is None:
        defaults = {}
    if not isinstance(defaults, Mapping):
        raise BatchError("defaults must be a JSON object")
    unknown_defaults = set(defaults) - _DEFAULT_FIELDS
    if unknown_defaults:
        raise BatchError(f"unknown defaults field(s): {sorted(unknown_defaults)}")
    if "max_retries" in defaults:
        mr = defaults["max_retries"]
        if isinstance(mr, bool) or not isinstance(mr, int) or mr < 0:
            raise BatchError("defaults.max_retries must be a non-negative integer")
    tasks = spec.get("tasks")
    if not isinstance(tasks, list) or not tasks:
        raise BatchError("tasks must be a non-empty list")
    task_map: dict[str, Mapping[str, Any]] = {}
    for index, task in enumerate(tasks):
        if not isinstance(task, Mapping):
            raise BatchError(f"tasks[{index}] must be a JSON object")
        _validate_task_fields(task, index)
        task_id = str(task["task_id"])
        if task_id in task_map:
            raise BatchError(f"duplicate task_id {task_id!r}")
        task_map[task_id] = task
    output_subdirs: set[str] = set()
    for task_id, task in task_map.items():
        for dep in task.get("depends_on", []) or []:
            if dep not in task_map:
                raise BatchError(f"task {task_id!r} depends on unknown task {dep!r}")
        subdir = _validate_output_subdir(task.get("output_subdir"), task_id, f"task {task_id!r}")
        if subdir in output_subdirs:
            raise BatchError(f"duplicate output_subdir {subdir!r}")
        subdir_path = PurePosixPath(subdir)
        for existing in output_subdirs:
            existing_path = PurePosixPath(existing)
            if existing_path in subdir_path.parents or subdir_path in existing_path.parents:
                raise BatchError(
                    f"overlapping output_subdir {subdir!r} conflicts with existing {existing!r}"
                )
        output_subdirs.add(subdir)

    # Topological order with explicit cycle detection.
    order: list[str] = []
    state: dict[str, int] = {task_id: 0 for task_id in task_map}

    def visit(task_id: str) -> None:
        status = state[task_id]
        if status == 2:
            return
        if status == 1:
            raise BatchError(f"dependency cycle detected involving task {task_id!r}")
        state[task_id] = 1
        for dep in task_map[task_id].get("depends_on", []) or []:
            visit(dep)
        state[task_id] = 2
        order.append(task_id)

    for task_id in task_map:
        visit(task_id)
    return {
        "ok": True,
        "batch_id": batch_id,
        "task_order": order,
        "n_tasks": len(task_map),
        "spec_path": str(Path(spec_path).resolve()) if spec_path is not None else None,
    }


def _compatibility_prerequisites(task: Mapping[str, Any], *, spec_dir: Path, state_path: Path | None) -> tuple[list[str], dict[str, Any]]:
    missing: list[str] = []
    details: dict[str, Any] = {}
    kind = task["kind"]
    if kind == "condition":
        config_path = _resolve_relative(task["config_path"], spec_dir)
        details["config_file"] = str(config_path)
        if not config_path.is_file():
            missing.append(f"condition config not found: {config_path}")
            return missing, details
        try:
            condition = load_condition_config(config_path)
            device_path = _resolve_relative(condition.device_config, config_path.parent)
            details["device_file"] = str(device_path)
            if not device_path.is_file():
                missing.append(f"device config not found: {device_path}")
            else:
                load_device_config(device_path)
            for key in ("ar_rate_manifest", "metal_rate_manifest", "target_manifest"):
                ref = condition.data.get(key)
                if ref:
                    resolved = _resolve_relative(ref, config_path.parent)
                    details[key] = str(resolved)
                    if not resolved.is_file():
                        missing.append(f"{key} not found: {resolved}")
            waveform = condition.parameters.get("waveform")
            if isinstance(waveform, Mapping) and waveform.get("csv_path"):
                csv_path = _resolve_relative(waveform["csv_path"], config_path.parent)
                details["waveform_csv"] = str(csv_path)
                if not csv_path.is_file():
                    missing.append(f"waveform CSV not found: {csv_path}")
        except (ConfigError, ValueError, OSError) as exc:
            details["config_error"] = str(exc)
        return missing, details

    backend = str(task.get("backend", "contract_test"))
    options = dict(task.get("backend_config") or {})
    if backend == "external_consumer":
        python_exec = options.get("python_executable")
        asset_root = options.get("asset_root")
        script = options.get("consumer_script")
        if not python_exec:
            missing.append("external_consumer backend_config.python_executable is required")
        else:
            exe_path = Path(str(python_exec))
            if not exe_path.is_absolute():
                exe_path = (spec_dir / exe_path).resolve()
            details["python_executable"] = str(exe_path)
            if not exe_path.is_file():
                missing.append(f"python_executable not found: {exe_path}")
        if not asset_root:
            missing.append("external_consumer backend_config.asset_root is required")
        else:
            asset_path = _resolve_relative(asset_root, spec_dir)
            details["asset_root"] = str(asset_path)
            if not asset_path.is_dir():
                missing.append(f"asset_root not found: {asset_path}")
        script_path = _resolve_relative(script, spec_dir) if script else DEFAULT_CONSUMER_SCRIPT
        details["consumer_script"] = str(script_path)
        details["consumer_script_source"] = "explicit" if script else "default"
        if not script_path.is_file():
            label = "consumer_script" if script else "default consumer_script"
            missing.append(f"{label} not found: {script_path}")
    elif backend == "precomputed":
        response_dir = options.get("response_dir")
        response_paths = options.get("response_paths")
        if not response_dir and not response_paths:
            missing.append("precomputed backend_config requires response_dir or response_paths")
        if response_dir:
            resolved = _resolve_relative(response_dir, spec_dir)
            details["response_dir"] = str(resolved)
            if not resolved.is_dir():
                missing.append(f"response_dir not found: {resolved}")
        if response_paths:
            resolved_paths = []
            if not isinstance(response_paths, list):
                missing.append("response_paths must be a list")
            else:
                for item in response_paths:
                    p = _resolve_relative(item, spec_dir)
                    resolved_paths.append(str(p))
                    if not p.is_file():
                        missing.append(f"response_path not found: {p}")
            details["response_paths"] = resolved_paths
    if state_path is not None and not state_path.is_file():
        missing.append(f"state manifest not found: {state_path}")
    return missing, details


def check_task_compatibility(
    task: Mapping[str, Any],
    *,
    spec_dir: str | Path,
    state_path: str | Path | None = None,
    dependency_pending: bool = False,
) -> dict[str, Any]:
    """Check hard model/contract/backend compatibility plus runtime prerequisites."""
    base = Path(spec_dir).resolve()
    failures: list[str] = []
    warnings: list[str] = []
    checks: dict[str, Any] = {}
    resolved_state: Path | None = Path(state_path).resolve() if state_path is not None else None
    if resolved_state is None and task.get("state_path") is not None:
        resolved_state = _resolve_relative(task["state_path"], base)
    if task["kind"] == "condition":
        config_path = _resolve_relative(task["config_path"], base)
        if not config_path.is_file():
            checks["condition_config_valid"] = False
        else:
            try:
                condition = load_condition_config(config_path)
                checks["condition_config_valid"] = True
                checks["condition_id"] = condition.condition_id
                checks["model"] = condition.model
                checks["task"] = condition.task
                device_path = _resolve_relative(condition.device_config, config_path.parent)
                if device_path.is_file():
                    load_device_config(device_path)
                    checks["device_config_valid"] = True
                else:
                    checks["device_config_valid"] = False
                model_id = MODEL_CAPABILITY_IDS.get(condition.model)
                checks["capability_model_id"] = model_id
                if model_id is None:
                    failures.append(f"model {condition.model!r} has no capability declaration")
                else:
                    capability = capability_reference(model_id)
                    checks["model_capability_found"] = True
                    checks["capability_status"] = capability.get("status")
                    checks["physical_validation"] = capability.get("physical_validation")
                    checks["device_validation_eligible"] = bool(
                        capability.get("device_validation_eligible", False)
                    )
                    checks["capability_excluded_features"] = list(capability.get("excluded_features") or [])
            except (ConfigError, CapabilityError, ValueError, OSError) as exc:
                checks["condition_config_valid"] = False
                failures.append(f"condition compatibility failed: {exc}")
        missing, prereq_details = _compatibility_prerequisites(task, spec_dir=base, state_path=None)
        checks["prerequisites"] = prereq_details
        return {
            "ok": not failures,
            "kind": "condition",
            "failures": failures,
            "warnings": warnings,
            "prerequisites_ok": not missing,
            "missing_prerequisites": missing,
            "checks": checks,
        }

    backend = str(task.get("backend", "contract_test"))
    checks["backend"] = backend
    checks["physical_spectrum_possible"] = backend != "contract_test"
    if backend not in SUPPORTED_BACKENDS:
        failures.append(f"unsupported spectral backend {backend!r}")
    if backend == "contract_test":
        warnings.append("contract_test backend produces synthetic protocol-test spectra, not physical spectra")
    options = dict(task.get("backend_config") or {})
    if backend == "external_consumer":
        if not isinstance(options.get("model_id"), str) or not options.get("model_id", "").strip():
            failures.append("external_consumer backend requires a non-empty model_id")
        checks["model_id"] = options.get("model_id")
        checks["temperature_policy"] = options.get("temperature_policy", "continuous_upsilon_logte_v1")
        checks["metal_cr_included"] = False
        warnings.append(
            "background ions are ledger-only; effective Ar* is not mapped to a spectroscopic level; "
            "simulation assumption only and not experimental validation"
        )
    elif backend == "precomputed":
        checks["precomputed_identity_validation"] = "exact request identity + record index on load"

    if task.get("state_from_task") is not None:
        checks["state_from_task"] = task["state_from_task"]
        checks["state_pending_from_dependency"] = bool(dependency_pending)
    if resolved_state is not None and resolved_state.is_file() and not dependency_pending:
        try:
            state = load_plasma_state(resolved_state)
            checks["state_schema_version"] = state.schema_version
            checks["state_schema_supported"] = state.schema_version in SUPPORTED_LOAD_SCHEMA_VERSIONS
            checks["state_id"] = state.state_id
            checks["n_times"] = state.n_times
            checks["n_zones"] = state.n_zones
            checks["zone_ids"] = list(state.zone_ids)
            checks["required_species_present"] = "Ar" in state.species_densities_m3 and "Ar+" in state.species_densities_m3
            checks["effective_ar_star_present"] = "Ar*" in state.species_densities_m3
            checks["dynamic_gas_fields_present"] = bool(
                state.gas_density_m3 is not None and state.gas_internal_energy_density_J_m3 is not None
            )
            checks["electron_groups_present"] = state.electron_groups is not None
            checks["species_totals_present"] = bool(state.species_totals_m3)
            checks["level_populations_species"] = sorted((state.level_populations_m3 or {}).keys())
            try:
                build_arspec_cr_request(
                    state,
                    request_id="phase16b-batch-compatibility-check",
                    created_utc="1970-01-01T00:00:00Z",
                )
                checks["state_to_arspec_request_compatible"] = True
            except (ArspecAdapterError, ValueError) as exc:
                checks["state_to_arspec_request_compatible"] = False
                failures.append(f"state is not compatible with ArSpec CR request contract: {exc}")
        except Exception as exc:  # noqa: BLE001
            checks["state_load_ok"] = False
            failures.append(f"failed to load/validate PlasmaState: {exc}")
    elif task.get("state_path") is not None and not dependency_pending:
        if resolved_state is None or not resolved_state.is_file():
            warnings.append("state manifest does not exist yet; state compatibility will be rechecked at execution")

    missing, prereq_details = _compatibility_prerequisites(task, spec_dir=base, state_path=None)
    checks["prerequisites"] = prereq_details
    return {
        "ok": not failures,
        "kind": "spectral",
        "failures": failures,
        "warnings": warnings,
        "prerequisites_ok": not missing,
        "missing_prerequisites": missing,
        "checks": checks,
    }


def check_batch_compatibility(spec: Mapping[str, Any], *, spec_path: str | Path) -> dict[str, Any]:
    validate_batch_spec(spec, spec_path=spec_path)
    spec_file = Path(spec_path).resolve()
    tasks = {str(task["task_id"]): task for task in spec["tasks"]}
    report: dict[str, Any] = {}
    all_hard_ok = True
    all_prereq_ok = True
    for task_id, task in tasks.items():
        compatibility = check_task_compatibility(
            task,
            spec_dir=spec_file.parent,
            dependency_pending=task.get("state_from_task") is not None,
        )
        report[task_id] = compatibility
        all_hard_ok = all_hard_ok and bool(compatibility["ok"])
        all_prereq_ok = all_prereq_ok and bool(compatibility["prerequisites_ok"])
    return {
        "schema": "pvdplasmatwin_batch_compatibility_report",
        "version": "0.1.0",
        "batch_id": str(spec["batch_id"]),
        "ok": all_hard_ok,
        "prerequisites_ok": all_prereq_ok,
        "tasks": report,
    }


def _hash_manifest_with_files(path: Path) -> str:
    digest = hashlib.sha256()
    digest.update(path.read_bytes())
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        files = payload.get("files") if isinstance(payload, Mapping) else None
        if isinstance(files, list):
            for item in files:
                if isinstance(item, Mapping) and item.get("path"):
                    data_path = path.parent / str(item["path"])
                    if data_path.is_file():
                        digest.update(str(item["path"]).encode("utf-8"))
                        digest.update(_sha256_file(data_path).encode("utf-8"))
    except Exception:  # noqa: BLE001 - not a manifest or unreadable; file hash is enough
        pass
    return digest.hexdigest()


def _resolve_backend_config(options: Mapping[str, Any], spec_dir: Path) -> dict[str, Any]:
    resolved: dict[str, Any] = {}
    for key, value in options.items():
        if key in _PATH_KEYS and isinstance(value, str) and value.strip():
            resolved[key] = str(_resolve_relative(value, spec_dir))
        elif key == "response_paths" and isinstance(value, list):
            resolved[key] = [str(_resolve_relative(item, spec_dir)) for item in value]
        else:
            resolved[key] = value
    return resolved


def _spectral_task_config(task: Mapping[str, Any], *, spec_dir: Path, state_path: Path | None) -> tuple[dict[str, Any], dict[str, Any]]:
    options = _resolve_backend_config(dict(task.get("backend_config") or {}), spec_dir)
    pipeline_kwargs: dict[str, Any] = {
        "backend": str(task.get("backend", "contract_test")),
        "backend_config": options,
    }
    if task.get("request_id") is not None:
        pipeline_kwargs["request_id"] = str(task["request_id"])
    if task.get("created_utc") is not None:
        pipeline_kwargs["created_utc"] = str(task["created_utc"])
    if task.get("request_path") is not None:
        pipeline_kwargs["request_path"] = str(_resolve_relative(task["request_path"], spec_dir))
    if task.get("time_indices") is not None:
        pipeline_kwargs["time_indices"] = [int(v) for v in task["time_indices"]]
    if task.get("zone_ids") is not None:
        pipeline_kwargs["zone_ids"] = [str(v) for v in task["zone_ids"]]
    if task.get("zone_weights") is not None:
        pipeline_kwargs["zone_weights"] = {str(k): float(v) for k, v in task["zone_weights"].items()}
    pipeline_kwargs["include_transitions"] = bool(task.get("include_transitions", False))
    pipeline_kwargs["write_csv"] = bool(task.get("write_csv", True))
    if task.get("rel_tol") is not None:
        pipeline_kwargs["rel_tol"] = float(task["rel_tol"])
    cache_material = {
        "task": {key: value for key, value in task.items() if key not in {"description"}},
        "state_path": str(state_path) if state_path is not None else None,
        "pipeline_kwargs": pipeline_kwargs,
    }
    return pipeline_kwargs, cache_material


def _normalize_state_manifest_for_cache(value: Any) -> Any:
    """Drop run-time timestamp metadata so identical state content keeps the same cache key."""
    if isinstance(value, Mapping):
        return {
            key: _normalize_state_manifest_for_cache(item)
            for key, item in value.items()
            if key not in {"written_utc", "created_utc", "migrated_utc"}
        }
    if isinstance(value, list):
        return [_normalize_state_manifest_for_cache(item) for item in value]
    return value


def _external_options_fingerprint(options: Mapping[str, Any], pipeline_kwargs: Mapping[str, Any]) -> dict[str, Any]:
    backend = pipeline_kwargs.get("backend")
    if backend != "external_consumer":
        return {}
    model_id = str(options.get("model_id") or "")
    asset_root = options.get("asset_root")
    arspectwin_src = options.get("arspectwin_src")
    asset_fp = model_asset_fingerprint(asset_root, model_id)
    arspec_fp = arspectwin_code_fingerprint(arspectwin_src)
    dataset_sha = None
    dataset_rel = None
    if asset_root:
        root = Path(str(asset_root))
        for candidate in (
            root / model_id / "dataset.json" if model_id else None,
            root / "dataset.json",
        ):
            if candidate is not None and candidate.is_file():
                dataset_sha = fingerprint_sha256_file(candidate)
                try:
                    dataset_rel = candidate.resolve().relative_to(root.resolve()).as_posix()
                except ValueError:
                    dataset_rel = candidate.name
                break
    consumer_script = options.get("consumer_script") or str(DEFAULT_CONSUMER_SCRIPT)
    script_sha = (
        fingerprint_sha256_file(Path(str(consumer_script)))
        if Path(str(consumer_script)).is_file()
        else None
    )
    return {
        "model_id": model_id or None,
        "model_asset_fingerprint": asset_fp,
        "model_asset_version": asset_fp.get("asset_version"),
        "model_asset_content_sha256": asset_fp.get("asset_content_sha256"),
        "dataset_sha256_actual": dataset_sha,
        "dataset_file_relative_path": dataset_rel,
        "consumer_script_sha256": script_sha,
        "arspectwin_code_fingerprint": arspec_fp,
        "arspectwin_code_version": arspec_fp.get("version"),
        "arspectwin_code_sha256": arspec_fp.get("code_sha256"),
        "eedf_policy": options.get("eedf_policy", "auto_strict"),
    }


def _task_cache_material(
    task: Mapping[str, Any], *, spec_dir: Path, state_path: Path | None
) -> dict[str, Any]:
    material: dict[str, Any] = {
        "producer_version": __version__,
        "batch_spec_version": BATCH_SPEC_VERSION,
        "batch_cache_version": BATCH_CACHE_VERSION,
        "task_id": str(task["task_id"]),
        "kind": str(task["kind"]),
    }
    if task["kind"] == "condition":
        config_path = _resolve_relative(task["config_path"], spec_dir)
        material["condition_config_sha256"] = _sha256_file(config_path) if config_path.is_file() else None
        material["condition_config_content_sha256"] = (
            fingerprint_sha256_file(config_path) if config_path.is_file() else None
        )
        if config_path.is_file():
            try:
                condition = load_condition_config(config_path)
                device_path = _resolve_relative(condition.device_config, config_path.parent)
                material["device_config_sha256"] = _sha256_file(device_path) if device_path.is_file() else None
                for key in ("ar_rate_manifest", "metal_rate_manifest", "target_manifest"):
                    ref = condition.data.get(key)
                    if ref:
                        resolved = _resolve_relative(ref, config_path.parent)
                        material[key] = _hash_manifest_with_files(resolved) if resolved.is_file() else None
                waveform = condition.parameters.get("waveform")
                if isinstance(waveform, Mapping) and waveform.get("csv_path"):
                    csv_path = _resolve_relative(waveform["csv_path"], config_path.parent)
                    material["waveform_csv_sha256"] = _sha256_file(csv_path) if csv_path.is_file() else None
                material["parameters"] = dict(condition.parameters)
                material["model"] = condition.model
                material["task"] = condition.task
            except Exception as exc:  # noqa: BLE001
                material["config_error"] = str(exc)
    else:
        pipeline_kwargs, cache_material = _spectral_task_config(task, spec_dir=spec_dir, state_path=state_path)
        material.update(cache_material)
        if state_path is not None and state_path.is_file():
            arrays_path = None
            try:
                manifest = _load_json_strict(state_path)
            except Exception as exc:  # noqa: BLE001
                material["state_manifest_sha256"] = _sha256_file(state_path)
                material["state_manifest_content_sha256"] = fingerprint_sha256_file(state_path)
                material["state_manifest_error"] = str(exc)
            else:
                if isinstance(manifest, Mapping):
                    material["state_manifest_sha256"] = _sha256_json(
                        _normalize_state_manifest_for_cache(manifest)
                    )
                    arrays_file = manifest.get("arrays_file")
                    if isinstance(arrays_file, str) and arrays_file:
                        material["state_arrays_file"] = arrays_file
                        arrays_path = (state_path.parent / arrays_file).resolve()
                    else:
                        material["state_arrays_file"] = None
                else:
                    material["state_manifest_sha256"] = _sha256_file(state_path)
                    material["state_manifest_content_sha256"] = fingerprint_sha256_file(state_path)
                    material["state_arrays_file"] = None
            material["state_arrays_sha256"] = (
                _sha256_file(arrays_path) if arrays_path is not None and arrays_path.is_file() else None
            )
        for key in ("request_path",):
            value = pipeline_kwargs.get(key)
            if value and Path(str(value)).is_file():
                material[f"{key}_sha256"] = _sha256_file(Path(str(value)))
        options = pipeline_kwargs.get("backend_config") or {}
        script_for_cache = options.get("consumer_script") or str(DEFAULT_CONSUMER_SCRIPT)
        if Path(str(script_for_cache)).is_file():
            material["consumer_script_sha256"] = _sha256_file(Path(str(script_for_cache)))
        external_fp = _external_options_fingerprint(options, pipeline_kwargs)
        if external_fp:
            material["external_consumer_fingerprints"] = external_fp
        if pipeline_kwargs["backend"] == "precomputed":
            response_files = []
            if options.get("response_dir"):
                response_files = sorted(Path(str(options["response_dir"])).rglob("*.json"))
            elif isinstance(options.get("response_paths"), list):
                response_files = sorted(Path(str(p)) for p in options["response_paths"])
            material["precomputed_response_hashes"] = {
                str(p): _sha256_file(p) if p.is_file() else None for p in response_files
            }
    config_fingerprint = _sha256_json(material)
    material["config_fingerprint"] = config_fingerprint
    material["package_code_fingerprint"] = package_code_fingerprint()
    return material


def _task_cache_key(task: Mapping[str, Any], *, spec_dir: Path, state_path: Path | None) -> str:
    return _sha256_json(_task_cache_material(task, spec_dir=spec_dir, state_path=state_path))


def _task_cache_fingerprints(material: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "schema": PIPELINE_FINGERPRINT_SCHEMA,
        "cache_entry_version": BATCH_CACHE_VERSION,
        "config_fingerprint": material.get("config_fingerprint"),
        "package_code_fingerprint": material.get("package_code_fingerprint"),
        "state_manifest_sha256": material.get("state_manifest_sha256"),
        "state_manifest_content_sha256": material.get("state_manifest_content_sha256"),
        "state_arrays_sha256": material.get("state_arrays_sha256"),
        "request_path_sha256": material.get("request_path_sha256"),
        "consumer_script_sha256": material.get("consumer_script_sha256"),
        "condition_config_sha256": material.get("condition_config_sha256"),
        "device_config_sha256": material.get("device_config_sha256"),
        "external_consumer_fingerprints": material.get("external_consumer_fingerprints"),
    }


def _task_cache_key_and_fingerprints(
    task: Mapping[str, Any], *, spec_dir: Path, state_path: Path | None
) -> tuple[str, dict[str, Any]]:
    material = _task_cache_material(task, spec_dir=spec_dir, state_path=state_path)
    key = _sha256_json(material)
    fingerprints = _task_cache_fingerprints(material)
    fingerprints["cache_key"] = key
    return key, fingerprints


def _task_output_dir(output_root: Path, task: Mapping[str, Any]) -> Path:
    subdir = _validate_output_subdir(task.get("output_subdir"), str(task["task_id"]), f"task {task['task_id']!r}")
    base = (output_root / "tasks").resolve()
    target = (base / subdir).resolve()
    try:
        target.relative_to(base)
    except ValueError as exc:
        raise BatchError(f"task output directory escapes batch tasks root: {target}") from exc
    return target


def _artifact_index(output_dir: Path, result: Mapping[str, Any] | None = None) -> dict[str, Any]:
    files: dict[str, str] = {}
    dirs: dict[str, dict[str, int]] = {}
    if output_dir.is_dir():
        for path in sorted(output_dir.rglob("*")):
            rel = path.relative_to(output_dir).as_posix()
            if path.is_dir():
                entries = [p for p in path.rglob("*") if p.is_file()]
                dirs[rel] = {
                    "file_count": len(entries),
                    "total_bytes": int(sum(p.stat().st_size for p in entries)),
                }
            elif path.is_file() and not path.name.startswith("."):
                files[rel] = _sha256_file(path)
    return {"files": files, "directories": dirs}


def _artifact_index_valid(output_dir: Path, index: Mapping[str, Any]) -> bool:
    if not output_dir.is_dir():
        return False
    files = index.get("files")
    dirs = index.get("directories")
    if not isinstance(files, Mapping) or not isinstance(dirs, Mapping):
        return False
    current = _artifact_index(output_dir)
    return current["files"] == dict(files) and current["directories"] == dict(dirs)


def _summarize_condition_result(result: Mapping[str, Any]) -> dict[str, Any]:
    outputs = dict(result.get("outputs") or {})
    solver = result.get("solver_summary") or {}
    summary: dict[str, Any] = {
        "model": result.get("model"),
        "task": result.get("task"),
        "condition_id": result.get("condition_id"),
        "outputs": outputs,
        "solver_summary": solver,
        "run_record_path": result.get("run_record_path"),
    }
    return summary


def _summarize_spectral_result(result: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "schema": result.get("schema"),
        "version": result.get("version"),
        "request_id": result.get("request_id"),
        "request_content_sha256": result.get("request_content_sha256"),
        "request_schema_version": result.get("request_schema_version"),
        "source_state": result.get("source_state"),
        "backend": result.get("backend"),
        "selection": result.get("selection"),
        "validation": result.get("validation"),
        "aggregation": {
            "period_s": (result.get("aggregation") or {}).get("period_s"),
            "complete_period": (result.get("aggregation") or {}).get("complete_period"),
            "integration_method": (result.get("aggregation") or {}).get("integration_method"),
            "integration_span_s": (result.get("aggregation") or {}).get("integration_span_s"),
            "selected_time_indices": (result.get("aggregation") or {}).get("selected_time_indices"),
            "selected_zone_ids": (result.get("aggregation") or {}).get("selected_zone_ids"),
            "zone_weights_normalized": (result.get("aggregation") or {}).get("zone_weights_normalized"),
            "top_integrated_lines": (result.get("aggregation") or {}).get("top_integrated_lines"),
        },
        "limitations": result.get("limitations"),
        "artifact_paths": result.get("artifact_paths"),
        "state_modified": result.get("state_modified"),
        "arspec_repository_modified": result.get("arspec_repository_modified"),
    }


def _cache_entry_path(output_root: Path, cache_key: str) -> Path:
    return output_root / "cache" / "entries" / f"{cache_key}.json"


def _read_cache_entry(output_root: Path, cache_key: str, task_id: str) -> dict[str, Any] | None:
    path = _cache_entry_path(output_root, cache_key)
    if not path.is_file():
        return None
    try:
        payload = _load_json_strict(path)
    except BatchError:
        return None
    if not isinstance(payload, Mapping):
        return None
    if payload.get("schema") != BATCH_CACHE_SCHEMA or str(payload.get("version")) != BATCH_CACHE_VERSION:
        return None
    if payload.get("cache_key") != cache_key or payload.get("task_id") != task_id:
        return None
    fingerprints = payload.get("fingerprints")
    if not isinstance(fingerprints, Mapping) or fingerprints.get("cache_key") != cache_key:
        return None
    return dict(payload)


def _write_cache_entry(output_root: Path, cache_key: str, payload: Mapping[str, Any]) -> Path:
    path = _cache_entry_path(output_root, cache_key)
    _atomic_write_json(path, payload)
    return path


def _task_error(exc: BaseException) -> dict[str, Any]:
    return {
        "type": type(exc).__name__,
        "message": str(exc)[:4000],
        "traceback_tail": traceback.format_exc()[-4000:],
    }


def _status_counts(tasks: Mapping[str, Mapping[str, Any]]) -> dict[str, int]:
    counts = {"pending": 0, "running": 0, "success": 0, "cached": 0, "failed": 0, "skipped": 0}
    for task in tasks.values():
        status = str(task.get("status", "pending"))
        counts[status] = counts.get(status, 0) + 1
    return counts


def _new_status(spec: Mapping[str, Any], spec_path: Path, output_root: Path) -> dict[str, Any]:
    now = _utc_now()
    tasks: dict[str, Any] = {}
    for task in spec["tasks"]:
        task_id = str(task["task_id"])
        tasks[task_id] = {
            "task_id": task_id,
            "kind": str(task["kind"]),
            "status": "pending",
            "attempts_total": 0,
            "cache_hit": False,
            "cache_key": None,
            "fingerprints": None,
            "output_subdir": _validate_output_subdir(task.get("output_subdir"), task_id, f"task {task_id!r}"),
            "started_utc": None,
            "finished_utc": None,
            "elapsed_s": None,
            "error": None,
            "summary": None,
            "compatibility": None,
            "history": [],
        }
    return {
        "schema": BATCH_STATUS_SCHEMA,
        "version": BATCH_STATUS_VERSION,
        "batch_id": str(spec["batch_id"]),
        "batch_spec_path": str(spec_path),
        "batch_spec_sha256": _sha256_file(spec_path),
        "output_root": str(output_root),
        "created_utc": now,
        "updated_utc": now,
        "counts": _status_counts(tasks),
        "tasks": tasks,
    }


def _write_status(output_root: Path, status: Mapping[str, Any]) -> Path:
    status["updated_utc"] = _utc_now()
    status["counts"] = _status_counts(status["tasks"])
    path = output_root / "batch_status.json"
    _atomic_write_json(path, status)
    return path


def load_batch_status(output_root: str | Path) -> dict[str, Any]:
    path = Path(output_root) / "batch_status.json"
    if not path.is_file():
        raise BatchError(f"batch status not found: {path}")
    payload = _load_json_strict(path)
    if not isinstance(payload, Mapping):
        raise BatchError("batch status root must be a JSON object")
    if payload.get("schema") != BATCH_STATUS_SCHEMA or str(payload.get("version")) != BATCH_STATUS_VERSION:
        raise BatchError("unsupported batch status schema/version")
    return dict(payload)


def _execute_task(
    task: Mapping[str, Any],
    *,
    spec_dir: Path,
    output_root: Path,
    task_dir: Path,
    state_path: Path | None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Run one task, returning (full result, compact task summary)."""
    if task_dir.exists():
        resolved_task_dir = task_dir.resolve()
        tasks_root = (output_root / "tasks").resolve()
        try:
            resolved_task_dir.relative_to(tasks_root)
        except ValueError as exc:
            raise BatchError(f"refusing to clear task directory outside batch tasks root: {task_dir}") from exc
        shutil.rmtree(task_dir)
    task_dir.mkdir(parents=True, exist_ok=True)

    if task["kind"] == "condition":
        config_path = _resolve_relative(task["config_path"], spec_dir)
        result = run_condition_config(config_path, output_dir=task_dir)
        summary = _summarize_condition_result(result)
        return dict(result), summary

    if state_path is None or not state_path.is_file():
        raise BatchError(f"spectral task state manifest not available: {state_path}")
    pipeline_kwargs, _ = _spectral_task_config(task, spec_dir=spec_dir, state_path=state_path)
    result = run_spectral_pipeline(state_path, output_dir=task_dir, **pipeline_kwargs)
    summary = _summarize_spectral_result(result)
    return dict(result), summary


def run_batch(
    spec_path: str | Path,
    *,
    output_dir: str | Path | None = None,
    resume: bool = True,
    only_tasks: Sequence[str] | None = None,
    max_retries_override: int | None = None,
) -> dict[str, Any]:
    """Execute a batch spec with caching, atomic status tracking and failure recovery."""
    spec_file = Path(spec_path).resolve()
    spec = load_batch_spec(spec_file)
    validation = validate_batch_spec(spec, spec_path=spec_file)
    spec_dir = spec_file.parent
    output_root = (
        Path(output_dir).resolve()
        if output_dir is not None
        else (spec_dir / f"batch_runs/{spec['batch_id']}").resolve()
    )
    output_root.mkdir(parents=True, exist_ok=True)
    tasks = {str(task["task_id"]): task for task in spec["tasks"]}
    order: list[str] = validation["task_order"]
    defaults = dict(spec.get("defaults") or {})
    selected_scope: set[str] | None = None
    if only_tasks is not None:
        selected_scope = {str(item) for item in only_tasks}
        unknown = selected_scope - set(tasks)
        if unknown:
            raise BatchError(f"unknown only_tasks task id(s): {sorted(unknown)}")

    status_file = output_root / "batch_status.json"
    if status_file.is_file() and resume:
        status = load_batch_status(output_root)
        if status.get("batch_id") != spec["batch_id"]:
            raise BatchError(
                f"output_dir {output_root} already contains batch {status.get('batch_id')!r}; "
                f"use a different output_dir or resume=False with a clean directory"
            )
        old_tasks = status.get("tasks") or {}
    else:
        if status_file.is_file() and not resume:
            raise BatchError(
                f"output_dir {output_root} already contains batch_status.json; remove it or use resume=True"
            )
        status = _new_status(spec, spec_file, output_root)
        old_tasks = {}

    # Rebuild task entries for the current spec while preserving compatible prior results.
    new_tasks: dict[str, Any] = {}
    for task in spec["tasks"]:
        task_id = str(task["task_id"])
        old = old_tasks.get(task_id) if isinstance(old_tasks, Mapping) else None
        entry = status["tasks"].get(task_id, {}) if isinstance(status.get("tasks"), Mapping) else {}
        base_entry = {
            "task_id": task_id,
            "kind": str(task["kind"]),
            "status": "pending",
            "attempts_total": int((old or {}).get("attempts_total", entry.get("attempts_total", 0)) or 0),
            "cache_hit": False,
            "cache_key": None,
            "fingerprints": None,
            "output_subdir": _validate_output_subdir(task.get("output_subdir"), task_id, f"task {task_id!r}"),
            "started_utc": None,
            "finished_utc": None,
            "elapsed_s": None,
            "error": None,
            "summary": (old or {}).get("summary"),
            "compatibility": None,
            "history": list((old or {}).get("history") or []),
        }
        new_tasks[task_id] = base_entry
    status["tasks"] = new_tasks
    status["batch_spec_path"] = str(spec_file)
    status["batch_spec_sha256"] = _sha256_file(spec_file)
    status["output_root"] = str(output_root)

    # Resolve state paths for spectral tasks, including dependency outputs.
    def _dependency_state_path(task: Mapping[str, Any]) -> Path | None:
        dep_id = task.get("state_from_task")
        if dep_id is None:
            return None
        dep_entry = status["tasks"].get(str(dep_id))
        dep_task = tasks.get(str(dep_id))
        if dep_entry is None or dep_task is None:
            return None
        dep_dir = _task_output_dir(output_root, dep_task)
        outputs = (dep_entry.get("summary") or {}).get("outputs") or {}
        manifest_rel = outputs.get("state_manifest")
        if not manifest_rel:
            return None
        return (dep_dir / str(manifest_rel)).resolve()

    for task_id in order:
        task = tasks[task_id]
        task_dir = _task_output_dir(output_root, task)
        defer_dependent_cache = task["kind"] == "spectral" and task.get("state_from_task") is not None
        state_path = None
        if not defer_dependent_cache and task["kind"] == "spectral":
            state_path = _dependency_state_path(task)
            if state_path is None and task.get("state_path") is not None:
                state_path = _resolve_relative(task["state_path"], spec_dir)
        if defer_dependent_cache:
            cache_key = None
            cache_fingerprints = None
        else:
            cache_key, cache_fingerprints = _task_cache_key_and_fingerprints(
                task, spec_dir=spec_dir, state_path=state_path
            )
        entry = status["tasks"][task_id]
        entry["cache_key"] = cache_key
        entry["fingerprints"] = cache_fingerprints
        entry["output_dir"] = str(task_dir)

        old = old_tasks.get(task_id) if isinstance(old_tasks, Mapping) else None
        preserve = False
        if (
            not defer_dependent_cache
            and resume
            and isinstance(old, Mapping)
            and old.get("status") in {"success", "cached"}
            and old.get("cache_key") == cache_key
        ):
            cache_entry = _read_cache_entry(output_root, cache_key, task_id)
            if cache_entry is not None and _artifact_index_valid(task_dir, cache_entry.get("artifact_index") or {}):
                preserve = True
                entry["status"] = "cached"
                entry["cache_hit"] = True
                entry["finished_utc"] = old.get("finished_utc")
                entry["summary"] = cache_entry.get("summary") or old.get("summary")
                entry["compatibility"] = cache_entry.get("compatibility") or old.get("compatibility")
                entry["fingerprints"] = cache_entry.get("fingerprints") or cache_fingerprints
                entry["error"] = None
                entry["history"] = list(old.get("history") or entry.get("history") or [])
        if not preserve and selected_scope is not None and task_id not in selected_scope:
            if isinstance(old, Mapping) and old.get("status") in {"success", "cached", "failed", "skipped"}:
                entry["status"] = old["status"]
                entry["summary"] = old.get("summary")
                entry["error"] = old.get("error")
                entry["finished_utc"] = old.get("finished_utc")
                entry["cache_hit"] = bool(old.get("cache_hit"))
                entry["fingerprints"] = old.get("fingerprints")
                entry["history"] = list(old.get("history") or entry.get("history") or [])
            else:
                entry["status"] = "skipped"
                entry["error"] = {"type": "NotSelected", "message": "task not selected by only_tasks"}
    _write_status(output_root, status)

    for task_id in order:
        task = tasks[task_id]
        entry = status["tasks"][task_id]
        if entry["status"] in {"success", "cached"}:
            continue
        if selected_scope is not None and task_id not in selected_scope:
            continue
        task_dir = _task_output_dir(output_root, task)
        entry["started_utc"] = _utc_now()
        entry["finished_utc"] = None
        entry["error"] = None
        entry["cache_hit"] = False
        started = time.perf_counter()

        # Dependency status gate.
        dep_failed = [
            dep for dep in (task.get("depends_on") or []) if status["tasks"][dep]["status"] not in {"success", "cached"}
        ]
        if dep_failed:
            entry["status"] = "skipped"
            entry["finished_utc"] = _utc_now()
            entry["elapsed_s"] = round(time.perf_counter() - started, 4)
            entry["error"] = {
                "type": "DependencyFailed",
                "message": f"dependency tasks not completed successfully: {dep_failed}",
            }
            entry["history"].append(
                {
                    "attempt": entry["attempts_total"],
                    "status": "skipped",
                    "finished_utc": entry["finished_utc"],
                    "error": entry["error"],
                }
            )
            _write_status(output_root, status)
            continue

        state_path = _dependency_state_path(task) if task["kind"] == "spectral" else None
        if task["kind"] == "spectral" and state_path is None and task.get("state_path") is not None:
            state_path = _resolve_relative(task["state_path"], spec_dir)
        cache_key, cache_fingerprints = _task_cache_key_and_fingerprints(
            task, spec_dir=spec_dir, state_path=state_path
        )
        entry["cache_key"] = cache_key
        entry["fingerprints"] = cache_fingerprints
        compatibility = check_task_compatibility(
            task,
            spec_dir=spec_dir,
            state_path=state_path,
            dependency_pending=False,
        )
        entry["compatibility"] = compatibility
        if not compatibility["ok"]:
            entry["status"] = "failed"
            entry["finished_utc"] = _utc_now()
            entry["elapsed_s"] = round(time.perf_counter() - started, 4)
            entry["error"] = {
                "type": "CompatibilityError",
                "message": "; ".join(compatibility["failures"]),
            }
            entry["history"].append(
                {
                    "attempt": entry["attempts_total"],
                    "status": "failed",
                    "finished_utc": entry["finished_utc"],
                    "error": entry["error"],
                }
            )
            _write_status(output_root, status)
            continue
        if not compatibility["prerequisites_ok"]:
            entry["status"] = "failed"
            entry["finished_utc"] = _utc_now()
            entry["elapsed_s"] = round(time.perf_counter() - started, 4)
            entry["error"] = {
                "type": "PrerequisiteError",
                "message": "; ".join(compatibility["missing_prerequisites"]),
            }
            entry["history"].append(
                {
                    "attempt": entry["attempts_total"],
                    "status": "failed",
                    "finished_utc": entry["finished_utc"],
                    "error": entry["error"],
                }
            )
            _write_status(output_root, status)
            continue

        cached_entry = _read_cache_entry(output_root, cache_key, task_id) if resume else None
        if cached_entry is not None and _artifact_index_valid(task_dir, cached_entry.get("artifact_index") or {}):
            entry["status"] = "cached"
            entry["cache_hit"] = True
            entry["finished_utc"] = _utc_now()
            entry["elapsed_s"] = round(time.perf_counter() - started, 4)
            entry["summary"] = cached_entry.get("summary")
            entry["fingerprints"] = cached_entry.get("fingerprints") or cache_fingerprints
            entry["error"] = None
            entry["history"].append(
                {
                    "attempt": entry["attempts_total"],
                    "status": "cached",
                    "finished_utc": entry["finished_utc"],
                    "cache_key": cache_key,
                }
            )
            _write_status(output_root, status)
            continue

        max_retries = (
            int(max_retries_override)
            if max_retries_override is not None
            else int(task.get("max_retries", defaults.get("max_retries", 0)))
        )
        if max_retries < 0:
            raise BatchError("max_retries_override must be >= 0")
        attempt_success = False
        for retry_index in range(max_retries + 1):
            entry["status"] = "running"
            entry["attempts_total"] = int(entry["attempts_total"]) + 1
            entry["finished_utc"] = None
            entry["error"] = None
            _write_status(output_root, status)
            try:
                result, summary = _execute_task(
                    task,
                    spec_dir=spec_dir,
                    output_root=output_root,
                    task_dir=task_dir,
                    state_path=state_path,
                )
                artifact_index = _artifact_index(task_dir)
                if not artifact_index["files"] and not artifact_index["directories"]:
                    raise BatchError(f"task {task_id!r} produced no output artifacts in {task_dir}")
                cache_payload = {
                    "schema": BATCH_CACHE_SCHEMA,
                    "version": BATCH_CACHE_VERSION,
                    "cache_key": cache_key,
                    "task_id": task_id,
                    "kind": str(task["kind"]),
                    "created_utc": _utc_now(),
                    "artifact_index": artifact_index,
                    "summary": summary,
                    "compatibility": compatibility,
                    "fingerprints": cache_fingerprints,
                }
                _write_cache_entry(output_root, cache_key, cache_payload)
                entry["status"] = "success"
                entry["summary"] = summary
                entry["cache_hit"] = False
                entry["finished_utc"] = _utc_now()
                entry["elapsed_s"] = round(time.perf_counter() - started, 4)
                entry["history"].append(
                    {
                        "attempt": entry["attempts_total"],
                        "status": "success",
                        "finished_utc": entry["finished_utc"],
                        "elapsed_s": entry["elapsed_s"],
                        "cache_key": cache_key,
                    }
                )
                _write_status(output_root, status)
                attempt_success = True
                break
            except Exception as exc:  # noqa: BLE001
                error = _task_error(exc)
                entry["error"] = error
                entry["history"].append(
                    {
                        "attempt": entry["attempts_total"],
                        "status": "failed_attempt",
                        "finished_utc": _utc_now(),
                        "error": error,
                    }
                )
                if retry_index >= max_retries:
                    entry["status"] = "failed"
                    entry["finished_utc"] = _utc_now()
                    entry["elapsed_s"] = round(time.perf_counter() - started, 4)
                    _write_status(output_root, status)
                else:
                    _write_status(output_root, status)
        if not attempt_success and entry["status"] != "failed":
            entry["status"] = "failed"
            entry["finished_utc"] = _utc_now()
            entry["elapsed_s"] = round(time.perf_counter() - started, 4)
            _write_status(output_root, status)

    status["updated_utc"] = _utc_now()
    status["counts"] = _status_counts(status["tasks"])
    status_path = _write_status(output_root, status)
    return {
        "batch_id": status["batch_id"],
        "output_root": str(output_root),
        "status_path": str(status_path),
        "counts": status["counts"],
        "tasks": status["tasks"],
        "status": status,
    }
