from __future__ import annotations

import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

try:
    import tomllib  # py>=3.11
except ModuleNotFoundError:  # pragma: no cover
    import tomli as tomllib  # type: ignore


DEFAULT_SYNT_URL = "https://127.0.0.1:8384"
DEFAULT_NTFY_URL = "https://ntfy.sh"
DEFAULT_PARTS = ["landing", "backend", "frontend"]
DEFAULT_PART_KINDS = {"landing": "static", "backend": "python", "frontend": "static"}


def config_dir() -> Path:
    if sys.platform.startswith("win"):
        base = os.environ.get("APPDATA")
        if base:
            return Path(base) / "zxcv"
        return Path.home() / "AppData" / "Roaming" / "zxcv"
    xdg = os.environ.get("XDG_CONFIG_HOME")
    if xdg:
        return Path(xdg) / "zxcv"
    return Path.home() / ".config" / "zxcv"


def config_path() -> Path:
    return config_dir() / "config.toml"


def _toml_str(s: str) -> str:
    # minimal escaping for our simple values
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _toml_value(v: Any) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return str(v)
    if isinstance(v, str):
        return _toml_str(v)
    if isinstance(v, list):
        return "[" + ", ".join(_toml_value(x) for x in v) + "]"
    raise TypeError(f"unsupported toml value: {type(v)!r}")


def dumps_config(cfg: dict[str, Any]) -> str:
    """Serialize our config dict to TOML (small, schema-specific)."""
    lines: list[str] = []

    # top-level scalar keys
    for key in ["hack_root", "me", "active_event"]:
        if key in cfg and cfg[key] is not None:
            lines.append(f"{key} = {_toml_value(cfg[key])}")
    if lines:
        lines.append("")

    # [syncthing]
    syn = cfg.get("syncthing", {})
    if syn:
        lines.append("[syncthing]")
        for key in ["url", "api_key", "server_device_id"]:
            if key in syn and syn[key] is not None:
                lines.append(f"{key} = {_toml_value(syn[key])}")
        lines.append("")

    # [ntfy]
    ntfy = cfg.get("ntfy", {})
    if ntfy:
        lines.append("[ntfy]")
        for key in ["url", "topic"]:
            if key in ntfy and ntfy[key] is not None:
                lines.append(f"{key} = {_toml_value(ntfy[key])}")
        lines.append("")

    # [defaults]
    defaults = cfg.get("defaults", {})
    lines.append("[defaults]")
    parts = defaults.get("parts", DEFAULT_PARTS)
    lines.append(f"parts = {_toml_value(parts)}")
    lines.append("")

    # [part_aliases]
    part_aliases = cfg.get("part_aliases", {})
    lines.append("[part_aliases]")
    for k, v in part_aliases.items():
        lines.append(f"{k} = {_toml_value(v)}")
    lines.append("")

    # [aliases]
    aliases = cfg.get("aliases", {})
    lines.append("[aliases]")
    for k, v in aliases.items():
        lines.append(f"{k} = {_toml_value(v)}")
    lines.append("")

    # [team.devices]
    team = cfg.get("team", {})
    devices = team.get("devices", {}) if isinstance(team, dict) else {}
    lines.append("[team.devices]")
    for k, v in devices.items():
        lines.append(f"{_toml_str(k) if not k.isidentifier() else k} = {_toml_value(v)}")
    lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def load_config(path: Path | None = None) -> dict[str, Any]:
    p = path or config_path()
    if not p.exists():
        return default_config()
    with p.open("rb") as f:
        data = tomllib.load(f)
    # normalize
    return normalize_config(data)


def normalize_config(data: dict[str, Any] | None) -> dict[str, Any]:
    cfg = dict(data or {})
    cfg.setdefault("hack_root", "")
    cfg.setdefault("me", "")
    cfg.setdefault("active_event", "")

    syn = dict(cfg.get("syncthing") or {})
    syn.setdefault("url", DEFAULT_SYNT_URL)
    syn.setdefault("api_key", "")
    syn.setdefault("server_device_id", "")
    cfg["syncthing"] = syn

    ntfy = dict(cfg.get("ntfy") or {})
    ntfy.setdefault("url", DEFAULT_NTFY_URL)
    ntfy.setdefault("topic", "")
    cfg["ntfy"] = ntfy

    defaults = dict(cfg.get("defaults") or {})
    defaults.setdefault("parts", list(DEFAULT_PARTS))
    cfg["defaults"] = defaults

    cfg.setdefault("part_aliases", dict(cfg.get("part_aliases") or {}))
    cfg.setdefault("aliases", dict(cfg.get("aliases") or {}))

    team = dict(cfg.get("team") or {})
    team.setdefault("devices", dict(team.get("devices") or {}))
    cfg["team"] = team
    return cfg


def default_config() -> dict[str, Any]:
    return normalize_config({})


def save_config(cfg: dict[str, Any], path: Path | None = None) -> Path:
    p = path or config_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    text = dumps_config(normalize_config(cfg))
    # atomic-ish write
    tmp = p.with_suffix(".toml.tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, p)
    return p


def get_hack_root(cfg: dict[str, Any]) -> Path:
    root = (cfg.get("hack_root") or "").strip()
    if not root:
        # fallback default
        return Path.home() / "hack"
    return Path(os.path.expandvars(os.path.expanduser(root)))


def get_syncthing(cfg: dict[str, Any]) -> tuple[str, str]:
    syn = cfg.get("syncthing") or {}
    return (syn.get("url") or DEFAULT_SYNT_URL).rstrip("/"), (syn.get("api_key") or "").strip()


def get_server_device_id(cfg: dict[str, Any]) -> str:
    return ((cfg.get("syncthing") or {}).get("server_device_id") or "").strip()


def get_team_devices(cfg: dict[str, Any]) -> dict[str, str]:
    team = cfg.get("team") or {}
    devices = team.get("devices") or {}
    # normalize to str->str
    return {str(k): str(v) for k, v in devices.items()}
