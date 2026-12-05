"""Configuration loading: repo defaults + per-project overrides."""

from __future__ import annotations

import copy
import os
import tomllib
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
PROJECTS = ROOT / "projects"
LOGS = ROOT / ".logs"


def deep_merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def load(project: str | None = None) -> dict[str, Any]:
    cfg = tomllib.loads((ROOT / "config.toml").read_text())
    if project:
        p = PROJECTS / project / "project.toml"
        if p.exists():
            cfg = deep_merge(cfg, tomllib.loads(p.read_text()))
    return cfg


def project_dir(project: str) -> Path:
    d = PROJECTS / project
    if not d.exists():
        raise SystemExit(f"no such project: {project} (try: sb init {project})")
    return d


def expand(p: str) -> Path:
    return Path(os.path.expanduser(p)).resolve()
