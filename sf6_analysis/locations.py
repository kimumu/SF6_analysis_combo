"""Resolve per-machine data directories without changing which code or instructions run."""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def locations(root=ROOT, *, project_root=None, move_logs=None):
    """An explicit data root isolates both stores. Relative config paths use the app folder."""
    root = root.resolve()
    file = root / "sf6.local.json"
    config = {}
    if project_root is None and file.exists():
        config = json.loads(file.read_text(encoding="utf-8-sig"))
        if (not isinstance(config, dict) or config.keys() - {"data_root", "move_logs"}
                or any(not isinstance(v, str) or not v.strip() for v in config.values())):
            raise ValueError("sf6.local.json の data_root と move_logs はパスで指定してください。")
    data = (project_root or root / config.get("data_root", ".")).resolve()
    if not data.is_dir():
        raise ValueError("試合データを置くフォルダが見つかりません。")
    moves = move_logs or (root / config["move_logs"] if "move_logs" in config else data / "move_logs")
    if moves.exists() and not moves.is_dir():
        raise ValueError("技振りの保存先にはフォルダを指定してください。")
    return data, moves.resolve()
