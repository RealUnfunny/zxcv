from __future__ import annotations

import os
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:
    import tomllib
except ModuleNotFoundError:  # pragma: no cover
    import tomli as tomllib  # type: ignore


EXCLUDED_NAMES = {"node_modules", ".git", "__pycache__", ".venv", "dist", "build"}
PRESERVE_NAMES = {".stfolder", ".stignore", ".stversions", ".promoted_at"}


def is_excluded(name: str) -> bool:
    if name in EXCLUDED_NAMES:
        return True
    if name.startswith(".env"):
        # .env, .env.local, .env.* 
        return True
    return False


def is_preserved(name: str) -> bool:
    return name in PRESERVE_NAMES


def load_toml(path: Path) -> dict[str, Any]:
    with path.open("rb") as f:
        return tomllib.load(f)


def read_zxcv_toml(current: Path) -> dict[str, Any]:
    p = current / "zxcv.toml"
    if not p.exists():
        return {}
    return load_toml(p)


def _retry_op(fn, *, attempts: int = 3, delay: float = 0.2):
    last = None
    for i in range(attempts):
        try:
            return fn()
        except PermissionError as e:
            last = e
            if i < attempts - 1:
                time.sleep(delay * (i + 1))
    raise last  # type: ignore[misc]


def copy_file_atomic(src: Path, dst: Path) -> None:
    """Copy src to dst via temp file + os.replace. Retries on PermissionError."""
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_name(dst.name + ".zxcvtmp")

    def _do():
        shutil.copy2(src, tmp)
        os.replace(tmp, dst)

    try:
        _retry_op(_do)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except Exception:
                pass


def mirror_current_to_stable(current: Path, stable: Path) -> dict[str, list[str]]:
    """Mirror current -> stable.

    - copy changed/new files via temp+os.replace
    - delete files in stable not in current
    - NEVER touch .stfolder/.stignore/.stversions/.promoted_at
    - skip excluded dirs/names (.env*, node_modules, .git, __pycache__, .venv, dist, build)

    Returns report dict with keys: copied, deleted, skipped, errors.
    """
    report: dict[str, list[str]] = {"copied": [], "deleted": [], "skipped": [], "errors": []}
    current = current.resolve()
    stable = stable.resolve()
    stable.mkdir(parents=True, exist_ok=True)

    # Walk current and copy
    seen_rel: set[str] = set()
    for root, dirs, files in os.walk(current):
        root_path = Path(root)
        rel_root = root_path.relative_to(current)

        # filter dirs in-place
        kept_dirs = []
        for d in dirs:
            if is_excluded(d) or is_preserved(d):
                report["skipped"].append(str((rel_root / d).as_posix()) + "/")
                continue
            kept_dirs.append(d)
        dirs[:] = kept_dirs

        for name in files:
            if is_excluded(name) or is_preserved(name):
                report["skipped"].append((rel_root / name).as_posix())
                continue
            src = root_path / name
            rel = (rel_root / name).as_posix()
            seen_rel.add(rel)
            dst = stable / rel_root / name
            try:
                # copy only if changed (size/mtime quick check) - but still safe to copy
                needs_copy = True
                if dst.exists():
                    try:
                        sst = src.stat()
                        dstst = dst.stat()
                        if sst.st_size == dstst.st_size and int(sst.st_mtime) == int(dstst.st_mtime):
                            needs_copy = False
                    except Exception:
                        needs_copy = True
                if needs_copy:
                    copy_file_atomic(src, dst)
                    report["copied"].append(rel)
            except PermissionError as e:
                report["errors"].append(f"{rel}: PermissionError (locked?) - skipped")
            except Exception as e:
                report["errors"].append(f"{rel}: {e}")

    # Delete files in stable that are not in current (except preserved)
    for root, dirs, files in os.walk(stable, topdown=True):
        root_path = Path(root)
        rel_root = root_path.relative_to(stable)

        # don't descend into preserved dirs
        kept_dirs = []
        for d in dirs:
            if is_preserved(d):
                # never touch
                continue
            if is_excluded(d):
                # excluded dirs in stable that are not from current: leave alone? 
                # spec says "skip excluded dirs..." for the mirror; safer to leave them alone.
                # but if they exist in stable and not in current, deleting could be dangerous.
                # We'll skip (leave alone).
                continue
            kept_dirs.append(d)
        dirs[:] = kept_dirs

        for name in files:
            if is_preserved(name):
                continue
            if is_excluded(name):
                continue
            rel = (rel_root / name).as_posix()
            if rel not in seen_rel:
                target = root_path / name
                try:
                    def _do():
                        target.unlink()
                    _retry_op(_do)
                    report["deleted"].append(rel)
                except PermissionError:
                    report["errors"].append(f"{rel}: PermissionError deleting - skipped")
                except Exception as e:
                    report["errors"].append(f"{rel}: delete failed: {e}")

    # Clean up empty dirs in stable (except preserved/excluded)
    for root, dirs, files in os.walk(stable, topdown=False):
        root_path = Path(root)
        rel_root = root_path.relative_to(stable)
        if rel_root == Path('.'):
            continue
        name = root_path.name
        if is_preserved(name) or is_excluded(name):
            continue
        try:
            if not any(root_path.iterdir()):
                root_path.rmdir()
        except Exception:
            pass

    return report


def write_promoted_at(stable: Path) -> Path:
    p = stable / ".promoted_at"
    ts = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
    tmp = p.with_name(p.name + ".zxcvtmp")
    tmp.write_text(ts + "\n", encoding="utf-8")
    os.replace(tmp, p)
    return p


def read_promoted_at(stable: Path) -> str | None:
    p = stable / ".promoted_at"
    if not p.exists():
        return None
    try:
        return p.read_text(encoding="utf-8").strip() or None
    except Exception:
        return None
