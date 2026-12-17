from __future__ import annotations

import hashlib
import importlib.metadata
import json
import platform
import subprocess
from pathlib import Path

import av


def file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def json_hash(value: object) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False).encode("utf-8")).hexdigest()


def code_provenance() -> dict:
    root = Path(__file__).resolve().parents[1]
    paths = list((root / "sf6_analysis").rglob("*.py")) + [root / "pyproject.toml", root / "uv.lock"]
    hashes = {p.relative_to(root).as_posix(): file_hash(p) for p in sorted(paths) if p.is_file()}
    try:
        revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True,
                                           stderr=subprocess.DEVNULL, timeout=5).strip()
    except (OSError, subprocess.SubprocessError):
        revision = None
    versions = {}
    for package in ("av", "numpy", "opencv-python", "websocket-client"):
        try:
            versions[package] = importlib.metadata.version(package)
        except importlib.metadata.PackageNotFoundError:
            versions[package] = None
    return {"git_revision": revision, "source_files": hashes, "source_sha256": json_hash(hashes),
            "python": platform.python_version(), "platform": platform.platform(),
            "dependencies": versions, "ffmpeg_libraries": av.library_versions}
