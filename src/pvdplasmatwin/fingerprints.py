"""Content, code and configuration fingerprints for reproducible cache invalidation.

All functions return serializable data without local absolute paths.  Content
hashes are memoised per process by path/size/mtime so repeated cache lookups in
one batch run do not re-read large model assets.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
from typing import Any, Mapping

from pvdplasmatwin import __version__

_FINGERPRINT_CACHE: dict[tuple[str, int, int], str] = {}
_DIRECTORY_CACHE: dict[tuple[str, int], dict[str, Any]] = {}

PIPELINE_FINGERPRINT_SCHEMA = "pvdplasmatwin_content_fingerprints_v1"


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_json(payload: Any) -> str:
    canonical = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def sha256_file(path: str | Path) -> str | None:
    source = Path(path)
    if not source.is_file():
        return None
    stat = source.stat()
    key = (str(source.resolve()), int(stat.st_size), int(stat.st_mtime_ns))
    cached = _FINGERPRINT_CACHE.get(key)
    if cached is not None:
        return cached
    digest = hashlib.sha256()
    with source.open("rb") as handle:
        for chunk in iter(lambda: handle.read(4 * 1024 * 1024), b""):
            digest.update(chunk)
    value = digest.hexdigest()
    _FINGERPRINT_CACHE[key] = value
    return value


def path_content_sha256(path: str | Path) -> dict[str, Any]:
    """Return deterministic content hash/statistics for a file or directory tree."""
    source = Path(path)
    if source.is_file():
        return {
            "exists": True,
            "kind": "file",
            "file_count": 1,
            "total_bytes": int(source.stat().st_size),
            "content_sha256": sha256_file(source),
        }
    if not source.is_dir():
        return {
            "exists": False,
            "kind": "missing",
            "file_count": 0,
            "total_bytes": 0,
            "content_sha256": None,
        }
    digest = hashlib.sha256()
    file_count = 0
    total_bytes = 0
    latest_mtime_ns = 0
    entries: list[tuple[str, str, int]] = []
    for item in sorted(source.rglob("*"), key=lambda p: p.relative_to(source).as_posix()):
        if item.is_file():
            rel = item.relative_to(source).as_posix()
            stat = item.stat()
            content = sha256_file(item)
            entries.append((rel, str(content), int(stat.st_size)))
            file_count += 1
            total_bytes += int(stat.st_size)
            latest_mtime_ns = max(latest_mtime_ns, int(stat.st_mtime_ns))
    dir_key = (str(source.resolve()), latest_mtime_ns)
    cached = _DIRECTORY_CACHE.get(dir_key)
    if cached is not None and cached.get("file_count") == file_count and cached.get("total_bytes") == total_bytes:
        return dict(cached)
    for rel, content, size in entries:
        digest.update(rel.encode("utf-8"))
        digest.update(b"\x00")
        digest.update(content.encode("ascii"))
        digest.update(b"\x00")
        digest.update(str(size).encode("ascii"))
        digest.update(b"\n")
    result = {
        "exists": True,
        "kind": "directory",
        "file_count": file_count,
        "total_bytes": total_bytes,
        "content_sha256": digest.hexdigest(),
    }
    _DIRECTORY_CACHE[dir_key] = dict(result)
    return result


def package_code_fingerprint() -> dict[str, Any]:
    """Fingerprint of the installed PVDPlasmaTwin Python sources + version."""
    package_root = Path(__file__).resolve().parent
    digest = hashlib.sha256()
    files = sorted(package_root.rglob("*.py"), key=lambda p: p.relative_to(package_root).as_posix())
    for item in files:
        rel = item.relative_to(package_root).as_posix()
        digest.update(rel.encode("utf-8"))
        digest.update(b"\x00")
        digest.update(str(sha256_file(item)).encode("ascii"))
        digest.update(b"\n")
    return {
        "package_version": __version__,
        "package_code_sha256": digest.hexdigest(),
        "python_file_count": len(files),
        "fingerprint_schema": PIPELINE_FINGERPRINT_SCHEMA,
    }


def model_asset_fingerprint(asset_root: str | Path | None, model_id: str | None) -> dict[str, Any]:
    """Content fingerprint of a local external model asset directory/file."""
    if asset_root is None or not str(asset_root).strip():
        return {
            "model_id": model_id,
            "asset_present": False,
            "asset_kind": "not_provided",
            "asset_version": None,
            "asset_content_sha256": None,
            "asset_file_count": 0,
            "asset_total_bytes": 0,
        }
    root = Path(str(asset_root))
    if not root.exists():
        return {
            "model_id": model_id,
            "asset_present": False,
            "asset_kind": "asset_root_missing",
            "asset_version": None,
            "asset_content_sha256": None,
            "asset_file_count": 0,
            "asset_total_bytes": 0,
        }
    model_name = str(model_id or "").strip()
    if model_name:
        relative = Path(model_name)
        if relative.is_absolute() or any(part in ("", ".", "..") for part in relative.parts):
            return {
                "model_id": model_id,
                "asset_present": False,
                "asset_kind": "model_missing",
                "asset_version": None,
                "asset_content_sha256": None,
                "asset_file_count": 0,
                "asset_total_bytes": 0,
            }
        target = root / relative
        if not target.exists() or not (target.is_file() or target.is_dir()):
            return {
                "model_id": model_id,
                "asset_present": False,
                "asset_kind": "model_missing",
                "asset_version": None,
                "asset_content_sha256": None,
                "asset_file_count": 0,
                "asset_total_bytes": 0,
            }
    else:
        target = root
    content = path_content_sha256(target)
    version: str | None = None
    for metadata_name in ("asset_version.json", "model_version.json", "version.json"):
        metadata_path = target / metadata_name if target.is_dir() else target.parent / metadata_name
        if metadata_path.is_file():
            try:
                payload = json.loads(metadata_path.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001 - optional metadata
                continue
            if isinstance(payload, Mapping):
                for key in ("asset_version", "model_version", "version"):
                    if payload.get(key):
                        version = str(payload[key])
                        break
            if version:
                break
    return {
        "model_id": model_id,
        "asset_present": True,
        "asset_kind": content["kind"],
        "asset_name": target.name,
        "asset_version": version,
        "asset_content_sha256": content["content_sha256"],
        "asset_file_count": content["file_count"],
        "asset_total_bytes": content["total_bytes"],
    }


def arspectwin_code_fingerprint(arspectwin_src: str | Path | None) -> dict[str, Any]:
    """Read-only fingerprint of an external ArSpecTwin source checkout (never imported)."""
    if arspectwin_src is None or not str(arspectwin_src).strip():
        return {
            "provided": False,
            "version": None,
            "code_sha256": None,
            "pyproject_sha256": None,
            "python_file_count": 0,
        }
    src_path = Path(str(arspectwin_src))
    if not src_path.exists():
        return {
            "provided": True,
            "present": False,
            "version": None,
            "code_sha256": None,
            "pyproject_sha256": None,
            "python_file_count": 0,
        }
    root = src_path if src_path.is_dir() else src_path.parent
    project_root = root.parent if root.name == "src" else root
    pyproject = project_root / "pyproject.toml"
    version = None
    if pyproject.is_file():
        try:
            match = re.search(
                r'(?m)^\s*version\s*=\s*["\']([^"\']+)["\']',
                pyproject.read_text(encoding="utf-8"),
            )
            if match:
                version = match.group(1)
        except OSError:
            version = None
    package_dir = root / "arspectwin" if (root / "arspectwin").is_dir() else root
    digest = hashlib.sha256()
    files = sorted(package_dir.rglob("*.py"), key=lambda p: p.relative_to(package_dir).as_posix())
    for item in files:
        rel = item.relative_to(package_dir).as_posix()
        digest.update(rel.encode("utf-8"))
        digest.update(b"\x00")
        digest.update(str(sha256_file(item)).encode("ascii"))
        digest.update(b"\n")
    return {
        "provided": True,
        "present": True,
        "version": version,
        "code_sha256": digest.hexdigest() if files else None,
        "pyproject_sha256": sha256_file(pyproject) if pyproject.is_file() else None,
        "python_file_count": len(files),
    }


def config_fingerprint(config: Mapping[str, Any]) -> str:
    """Deterministic SHA-256 over a JSON-compatible configuration mapping."""
    return sha256_json(dict(config))
