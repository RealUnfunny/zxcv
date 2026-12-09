from __future__ import annotations

import os
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .config import DEFAULT_PART_KINDS

PART_NAME_RE = re.compile(r"^[A-Za-z0-9_-]+$")


def validate_part_name(name: str) -> str:
    name = name.strip()
    if not name:
        raise ValueError("Part name cannot be empty.")
    if not PART_NAME_RE.match(name):
        raise ValueError(
            f"Invalid part name {name!r}. Use only letters, numbers, '-' and '_' (no dots or slashes)."
        )
    return name


def validate_event_name(name: str) -> str:
    name = name.strip()
    if not name:
        raise ValueError("Event name cannot be empty.")
    if not PART_NAME_RE.match(name):
        raise ValueError(
            f"Invalid event name {name!r}. Use only letters, numbers, '-' and '_' (no dots or slashes)."
        )
    return name


def folder_id(event: str, part: str) -> str:
    return f"hack.{event}.{part}"


def folder_label(event: str, part: str) -> str:
    return f"{event}/{part}"


def parse_folder_id(fid: str) -> tuple[str, str] | None:
    # hack.<event>.<part>
    if not fid.startswith("hack."):
        return None
    rest = fid[len("hack."):]
    # split into event and part (part may not contain dots by our validation, but be safe)
    if "." not in rest:
        return None
    event, part = rest.split(".", 1)
    if not event or not part:
        return None
    return event, part


def event_dir(hack_root: Path, event: str) -> Path:
    return hack_root / event


def part_dir(hack_root: Path, event: str, part: str) -> Path:
    return event_dir(hack_root, event) / part


def current_dir(hack_root: Path, event: str, part: str) -> Path:
    return part_dir(hack_root, event, part) / "current"


def stable_dir(hack_root: Path, event: str, part: str) -> Path:
    return part_dir(hack_root, event, part) / "stable"


def tests_dir(hack_root: Path, event: str, part: str) -> Path:
    return part_dir(hack_root, event, part) / "tests"


def list_parts(hack_root: Path, event: str) -> list[str]:
    edir = event_dir(hack_root, event)
    if not edir.exists():
        return []
    parts = []
    for child in sorted(edir.iterdir()):
        if child.is_dir():
            # consider it a part if it looks like one
            parts.append(child.name)
    return parts


class PartResolutionError(ValueError):
    pass


def resolve_part_name(
    name: str,
    *,
    existing: list[str],
    part_aliases: dict[str, str] | None = None,
) -> str:
    """
    Resolve a part argument.

    Order:
      1. explicit [part_aliases] entry
      2. exact name
      3. unique prefix among the event's existing parts
      4. error listing the candidates
    """
    raw = name.strip()
    if not raw:
        raise PartResolutionError("Part name is empty.")

    aliases = part_aliases or {}

    # 1. explicit alias
    if raw in aliases:
        return str(aliases[raw])

    # 2. exact name
    if raw in existing:
        return raw

    # 3. unique prefix among existing parts
    matches = [p for p in existing if p.startswith(raw)]
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        raise PartResolutionError(
            f"Ambiguous part {raw!r}; matches: {', '.join(matches)}. Be more specific."
        )

    # 4. no match
    if existing:
        raise PartResolutionError(
            f"Unknown part {raw!r}. Known parts: {', '.join(existing)}"
        )
    raise PartResolutionError(f"Unknown part {raw!r}. No parts exist for this event yet.")


def default_kind_for(part: str) -> str:
    return DEFAULT_PART_KINDS.get(part, "static")


def starter_toml(part: str, kind: str) -> str:
    # minimal, documented schema
    lines = [
        "[part]",
        f'name = "{part}"',
        f'kind = "{kind}"',
        "",
        "[test]",
        '# optional: command run with cwd=current at promote',
        'cmd = "python ../tests/run.py"',
        "",
        "[build]",
        '# command run by the server/builder; out = static output dir',
    ]
    if kind == "node":
        lines.append('cmd = "npm ci && npm run build"')
        lines.append('out = "dist"')
    elif kind == "python":
        lines.append('cmd = "python -m pip install -r requirements.txt && python build.py"')
        lines.append('out = "dist"')
    else:
        # static / custom default
        lines.append('cmd = "echo no-build"')
        lines.append('out = "."')
    lines.append("")
    return "\n".join(lines)


def starter_test_py(part: str) -> str:
    return f"""#!/usr/bin/env python3
\"\"\"Local checks for {part}.

Runs with cwd=current at `zxcv promote`.
Exit 0 = pass, non-zero = fail (promote will abort).
\"\"\"

from __future__ import annotations

import sys
from pathlib import Path


def main() -> int:
    # TODO: replace with real checks.
    # Example: ensure an index.html exists for static parts.
    cwd = Path.cwd()
    print(f"[zxcv] running tests for {part} in {{cwd}}")
    # Minimal smoke check: current dir exists and is readable.
    if not cwd.exists():
        print("current dir missing", file=sys.stderr)
        return 1
    print("[zxcv] ok (stub)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
"""


def default_stignore() -> str:
    return """# zxcv default ignores
.git
node_modules
__pycache__
.venv
"""


def scaffold_part(hack_root: Path, event: str, part: str, *, kind: str | None = None) -> dict[str, Path]:
    """Create current/stable/tests for a part. Idempotent (won't overwrite existing files)."""
    part = validate_part_name(part)
    event = validate_event_name(event)
    kind = kind or default_kind_for(part)

    pdir = part_dir(hack_root, event, part)
    cdir = pdir / "current"
    sdir = pdir / "stable"
    tdir = pdir / "tests"
    for d in (cdir, sdir, tdir):
        d.mkdir(parents=True, exist_ok=True)

    toml_path = cdir / "zxcv.toml"
    if not toml_path.exists():
        toml_path.write_text(starter_toml(part, kind), encoding="utf-8")

    test_path = tdir / "run.py"
    if not test_path.exists():
        test_path.write_text(starter_test_py(part), encoding="utf-8")

    stignore_path = sdir / ".stignore"
    if not stignore_path.exists():
        stignore_path.write_text(default_stignore(), encoding="utf-8")

    return {"part": pdir, "current": cdir, "stable": sdir, "tests": tdir}
