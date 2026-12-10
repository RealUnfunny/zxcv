#!/usr/bin/env python3
from __future__ import annotations

import json
import os
import queue
import shutil
import subprocess
import threading
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests

try:
    import tomllib
except ModuleNotFoundError:  # pragma: no cover
    import tomli as tomllib  # type: ignore


SYNCTHING_URL = os.environ.get("SYNCTHING_URL", "http://syncthing:8384").rstrip("/")
SYNCTHING_API_KEY = os.environ.get("SYNCTHING_API_KEY", "").strip()
NTFY_URL = os.environ.get("NTFY_URL", "https://ntfy.sh").rstrip("/")
NTFY_TOPIC = os.environ.get("NTFY_TOPIC", "zxcv-builds").strip()
DATA_DIR = Path(os.environ.get("DATA_DIR", "/data"))
# Path as seen by the Syncthing container (same bind mount, different mount point).
SYNCTHING_DATA_DIR = os.environ.get("SYNCTHING_DATA_DIR", "/var/syncthing").rstrip("/")
POLL_SECONDS = int(os.environ.get("BUILDER_POLL_SECONDS", "15"))
BUILD_TIMEOUT_SECONDS = int(os.environ.get("BUILD_TIMEOUT_SECONDS", "600"))  # 10 min
DEBOUNCE_SECONDS = 10

BUILD_QUEUE: "queue.Queue[tuple[str, str]]" = queue.Queue()
QUEUED: set[tuple[str, str]] = set()
QUEUED_LOCK = threading.Lock()
LAST_BUILD: dict[tuple[str, str], float] = {}


def log(msg: str) -> None:
    ts = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
    print(f"[{ts}] {msg}", flush=True)


def syn_headers() -> dict[str, str]:
    return {"X-API-Key": SYNCTHING_API_KEY}


def syn_get(path: str, **kwargs: Any) -> requests.Response:
    return requests.get(SYNCTHING_URL + path, headers=syn_headers(), timeout=30, **kwargs)


def syn_post(path: str, **kwargs: Any) -> requests.Response:
    return requests.post(SYNCTHING_URL + path, headers=syn_headers(), timeout=30, **kwargs)


def syn_put(path: str, **kwargs: Any) -> requests.Response:
    return requests.put(SYNCTHING_URL + path, headers=syn_headers(), timeout=30, **kwargs)


def syn_patch(path: str, **kwargs: Any) -> requests.Response:
    return requests.patch(SYNCTHING_URL + path, headers=syn_headers(), timeout=30, **kwargs)


def parse_folder_id(fid: str) -> tuple[str, str] | None:
    if not fid.startswith("hack."):
        return None
    rest = fid[len("hack."):]
    if "." not in rest:
        return None
    event, part = rest.split(".", 1)
    if not event or not part:
        return None
    return event, part


def local_stable_dir(event: str, part: str) -> Path:
    return DATA_DIR / event / part / "stable"


def syncthing_stable_path(event: str, part: str) -> str:
    # Path as seen inside the syncthing container.
    return f"{SYNCTHING_DATA_DIR}/{event}/{part}/stable"


def ensure_pending_hack_folders() -> None:
    """Accept pending hack.* folders as receiveonly with staggered versioning."""
    try:
        r = syn_get("/rest/cluster/pending/folders")
        if r.status_code >= 400:
            log(f"pending folders: HTTP {r.status_code}")
            return
        pending = r.json() or {}
    except Exception as e:
        log(f"pending folders error: {e}")
        return

    if not isinstance(pending, dict):
        return

    for fid in sorted(pending.keys()):
        if not isinstance(fid, str) or not fid.startswith("hack."):
            continue
        parsed = parse_folder_id(fid)
        if not parsed:
            log(f"skip malformed folder id: {fid}")
            continue
        event, part = parsed
        local_dir = local_stable_dir(event, part)
        local_dir.mkdir(parents=True, exist_ok=True)
        # also ensure sibling dirs exist (convenience)
        (DATA_DIR / event / part / "current").mkdir(parents=True, exist_ok=True)
        (DATA_DIR / event / part / "tests").mkdir(parents=True, exist_ok=True)

        # check if folder exists
        try:
            gr = syn_get(f"/rest/config/folders/{fid}")
        except Exception as e:
            log(f"get folder {fid} error: {e}")
            continue

        folder_body = {
            "id": fid,
            "label": f"{event}/{part}",
            "path": syncthing_stable_path(event, part),
            "type": "receiveonly",
            "paused": False,
            "fsWatcherEnabled": True,
            "fsWatcherDelayS": 10,
            "rescanIntervalS": 3600,
            "versioning": {
                "type": "staggered",
                "params": {
                    "cleanInterval": "3600",
                    "maxAge": "31536000",  # 365 days
                    "versionsPath": "",
                },
            },
        }

        # preserve existing devices if present; otherwise include only local device
        if gr.status_code == 200:
            try:
                existing = gr.json()
            except Exception:
                existing = {}
            # Skip no-op patches (config writes can stress/hang Syncthing).
            existing_ver = (existing.get("versioning") or {})
            if (
                existing.get("type") == "receiveonly"
                and existing.get("paused") is False
                and existing.get("path") == syncthing_stable_path(event, part)
                and existing_ver.get("type") == "staggered"
            ):
                continue
            patch = dict(folder_body)
            if existing.get("devices"):
                patch["devices"] = existing["devices"]
            try:
                pr = syn_patch(f"/rest/config/folders/{fid}", json=patch)
                if pr.status_code >= 400:
                    log(f"patch folder {fid} failed: {pr.status_code} {pr.text[:200]}")
                else:
                    log(f"accepted/updated pending folder {fid}")
            except Exception as e:
                log(f"patch folder {fid} error: {e}")
            continue

        # create new folder (need local device id)
        my_id = None
        try:
            pr = syn_get("/rest/system/ping")
            my_id = pr.headers.get("X-Syncthing-Id") or pr.headers.get("X-Syncthing-ID")
        except Exception:
            my_id = None
        if not my_id:
            try:
                sr = syn_get("/rest/system/status")
                sr.raise_for_status()
                my_id = sr.json().get("myID")
            except Exception as e:
                log(f"cannot determine local device id: {e}")
                continue
        if not my_id:
            log("cannot determine local device id; skipping folder create")
            continue

        folder_body["devices"] = [{"deviceID": my_id, "introducedBy": ""}]
        try:
            cr = syn_put(f"/rest/config/folders/{fid}", json=folder_body)
            if cr.status_code == 404:
                cr = syn_post("/rest/config/folders", json=folder_body)
            if cr.status_code >= 400:
                log(f"create folder {fid} failed: {cr.status_code} {cr.text[:200]}")
            else:
                log(f"accepted pending folder {fid} -> {local_dir}")
        except Exception as e:
            log(f"create folder {fid} error: {e}")


def enqueue_build(event: str, part: str, delay: float = 0.0) -> None:
    key = (event, part)

    def _do():
        if delay > 0:
            time.sleep(delay)
        with QUEUED_LOCK:
            if key in QUEUED:
                return
            QUEUED.add(key)
        BUILD_QUEUE.put(key)
        log(f"queued build: {event}/{part}")

    if delay > 0:
        t = threading.Thread(target=_do, daemon=True, name=f"debounce-{event}-{part}")
        t.start()
    else:
        _do()


def read_zxcv_toml(stable_dir: Path) -> dict[str, Any]:
    p = stable_dir / "zxcv.toml"
    if not p.exists():
        return {}
    try:
        with p.open("rb") as f:
            return tomllib.load(f)
    except Exception:
        return {}


def copy_tree(src: Path, dst: Path) -> None:
    """Copy src tree into dst (replace dst contents)."""
    if dst.exists():
        shutil.rmtree(dst)
    shutil.copytree(src, dst, ignore=shutil.ignore_patterns('.stfolder', '.stversions', '.tmp'))


def tail_lines(text: str, n: int = 15) -> str:
    lines = text.splitlines()
    if len(lines) <= n:
        return "\n".join(lines)
    return "\n".join(lines[-n:])


def send_ntfy(title: str, message: str, *, tags: str = "") -> None:
    if not NTFY_TOPIC:
        return
    url = f"{NTFY_URL}/{NTFY_TOPIC}"
    headers = {"Title": title[:200]}
    if tags:
        headers["Tags"] = tags
    # Do not put secrets in messages. Topic is already "public-by-obscurity".
    data = message.encode("utf-8", errors="replace")[:8000]
    try:
        r = requests.post(url, data=data, headers=headers, timeout=15)
        if r.status_code >= 400:
            log(f"ntfy failed: {r.status_code} {r.text[:200]}")
    except Exception as e:
        log(f"ntfy error: {e}")


def run_build(event: str, part: str) -> None:
    started = time.time()
    stable = local_stable_dir(event, part)
    build_dir = DATA_DIR / event / "build" / part
    site_part_dir = DATA_DIR / event / "site" / part
    build_dir.mkdir(parents=True, exist_ok=True)
    site_part_dir.parent.mkdir(parents=True, exist_ok=True)

    log_path = build_dir / "build.log"

    def write_log(text: str) -> None:
        stamp = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
        with log_path.open("a", encoding="utf-8") as f:
            f.write(f"\n===== {stamp} {event}/{part} =====\n")
            f.write(text)
            if not text.endswith("\n"):
                f.write("\n")

    if not stable.exists():
        msg = f"stable dir missing: {stable}"
        write_log(msg)
        send_ntfy(f"{event}/{part} build FAILED", tail_lines(msg), tags="x")
        log(msg)
        return

    # Assemble stable -> build dir (copy)
    work_dir = build_dir / "src"
    try:
        if work_dir.exists():
            shutil.rmtree(work_dir)
        # copy stable contents into work_dir
        shutil.copytree(stable, work_dir, ignore=shutil.ignore_patterns('.stfolder', '.stversions'))
    except Exception as e:
        msg = f"Failed to assemble build dir: {e}\n{traceback.format_exc()}"
        write_log(msg)
        send_ntfy(f"{event}/{part} build FAILED", tail_lines(msg), tags="x")
        log(f"assemble failed for {event}/{part}: {e}")
        return

    meta = read_zxcv_toml(work_dir)
    build_cfg = (meta.get("build") or {}) if isinstance(meta, dict) else {}
    cmd = str(build_cfg.get("cmd") or "").strip()
    out = str(build_cfg.get("out") or "").strip() or "."

    if not cmd:
        msg = "No [build].cmd in zxcv.toml; nothing to build."
        write_log(msg)
        send_ntfy(f"{event}/{part} build FAILED", tail_lines(msg), tags="warning")
        log(f"{event}/{part}: {msg}")
        return

    log(f"building {event}/{part}: {cmd}")
    try:
        proc = subprocess.run(
            cmd,
            shell=True,
            cwd=str(work_dir),
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=BUILD_TIMEOUT_SECONDS,
            env={**os.environ},
        )
        output = proc.stdout or ""
        ok = proc.returncode == 0
    except subprocess.TimeoutExpired as e:
        output = (e.stdout or "") + f"\n[timeout after {BUILD_TIMEOUT_SECONDS}s]"
        ok = False
    except Exception as e:
        output = f"build failed to start: {e}\n{traceback.format_exc()}"
        ok = False

    duration = time.time() - started
    status = "PASSED" if ok else "FAILED"
    header = f"status={status} exit={'0' if ok else 'nonzero'} duration={duration:.1f}s cmd={cmd}\n"
    write_log(header + output + f"\n{status}\n")

    if ok:
        # copy out dir to site
        out_dir = (work_dir / out).resolve()
        # safety: ensure out_dir is inside work_dir
        try:
            out_dir.relative_to(work_dir.resolve())
        except Exception:
            msg = f"Build output dir escapes build dir: {out_dir}"
            write_log(msg)
            send_ntfy(f"{event}/{part} build FAILED", tail_lines(msg), tags="x")
            return
        if not out_dir.exists():
            msg = f"Build succeeded but output dir not found: {out}"
            write_log(msg)
            send_ntfy(f"{event}/{part} build FAILED", tail_lines(msg), tags="x")
            return
        try:
            if site_part_dir.exists():
                shutil.rmtree(site_part_dir)
            shutil.copytree(out_dir, site_part_dir)
        except Exception as e:
            msg = f"Failed to publish build output: {e}\n{traceback.format_exc()}"
            write_log(msg)
            send_ntfy(f"{event}/{part} build FAILED", tail_lines(msg), tags="x")
            return
        send_ntfy(f"{event}/{part} build PASSED", f"Built in {duration:.1f}s", tags="white_check_mark")
        log(f"build PASSED: {event}/{part} ({duration:.1f}s)")
    else:
        send_ntfy(f"{event}/{part} build FAILED", tail_lines(output, 15), tags="x")
        log(f"build FAILED: {event}/{part} ({duration:.1f}s)")


def build_marker_path(event: str, part: str) -> Path:
    return DATA_DIR / event / "build" / part / ".last_promoted_at"


def needs_build(event: str, part: str) -> bool:
    stable = local_stable_dir(event, part)
    promoted = stable / ".promoted_at"
    if not promoted.exists():
        return False
    marker = build_marker_path(event, part)
    try:
        promoted_mtime = promoted.stat().st_mtime
    except Exception:
        return False
    try:
        marker_mtime = marker.stat().st_mtime
    except Exception:
        return True
    return promoted_mtime > marker_mtime


def mark_built(event: str, part: str) -> None:
    promoted = local_stable_dir(event, part) / ".promoted_at"
    marker = build_marker_path(event, part)
    marker.parent.mkdir(parents=True, exist_ok=True)
    try:
        if promoted.exists():
            shutil.copy2(promoted, marker)
        else:
            marker.write_text(str(time.time()), encoding="utf-8")
    except Exception:
        try:
            marker.write_text(str(time.time()), encoding="utf-8")
        except Exception:
            pass


def scan_for_builds() -> None:
    """Fallback: build any stable part whose .promoted_at is newer than last build."""
    if not DATA_DIR.exists():
        return
    for event_dir in sorted(DATA_DIR.iterdir()):
        if not event_dir.is_dir():
            continue
        event = event_dir.name
        # skip obvious non-event dirs
        if event.startswith(".") or event in {"config", "index-v0.14.0.db", "index-v2"}:
            continue
        for part_dir in sorted(event_dir.iterdir()):
            if not part_dir.is_dir():
                continue
            part = part_dir.name
            if part in {"site", "build"}:
                continue
            if needs_build(event, part):
                log(f"scan detected pending build: {event}/{part}")
                enqueue_build(event, part, delay=2)


def builder_worker() -> None:
    while True:
        key = BUILD_QUEUE.get()
        try:
            event, part = key
            run_build(event, part)
            mark_built(*key)
        except Exception as e:
            log(f"worker error: {e}\n{traceback.format_exc()}")
        finally:
            with QUEUED_LOCK:
                QUEUED.discard(key)
            BUILD_QUEUE.task_done()


def event_loop() -> None:
    # Determine starting event id
    since = 0
    try:
        r = syn_get("/rest/events", params={"since": 0, "limit": 1})
        if r.status_code == 200:
            evs = r.json() or []
            if evs:
                since = int(evs[-1].get("id", 0))
    except Exception as e:
        log(f"could not get initial event id: {e}")

    changed_folders: set[str] = set()
    last_pending_check = 0.0
    last_scan_check = 0.0

    log(f"event loop started (since={since})")
    while True:
        now = time.time()
        if now - last_pending_check > POLL_SECONDS:
            ensure_pending_hack_folders()
            last_pending_check = now
        if now - last_scan_check > POLL_SECONDS:
            scan_for_builds()
            last_scan_check = now

        try:
            r = syn_get(
                "/rest/events",
                params={"since": since, "timeout": 30, "limit": 100},
                timeout=40,
            )
            if r.status_code != 200:
                log(f"events poll HTTP {r.status_code}: {r.text[:200]}")
                time.sleep(2)
                continue
            events = r.json() or []
        except Exception as e:
            log(f"events poll error: {e}")
            time.sleep(2)
            continue

        for ev in events:
            try:
                since = int(ev.get("id", since))
            except Exception:
                pass
            etype = ev.get("type")
            data = ev.get("data") or {}
            folder = str(data.get("folder") or data.get("id") or "")

            if not folder.startswith("hack."):
                continue
            parsed = parse_folder_id(folder)
            if not parsed:
                continue
            event, part = parsed

            if etype == "ItemFinished":
                changed_folders.add(folder)
                # also debounce-build in case we miss the idle transition
                # (but prefer waiting for idle)
            elif etype == "StateChanged":
                to_state = str(data.get("to") or "")
                if to_state.lower() == "idle" and folder in changed_folders:
                    changed_folders.discard(folder)
                    key = (event, part)
                    last = LAST_BUILD.get(key, 0)
                    if time.time() - last < 5:
                        continue
                    LAST_BUILD[key] = time.time()
                    log(f"folder idle after changes: {event}/{part} -> debounce {DEBOUNCE_SECONDS}s")
                    enqueue_build(event, part, delay=DEBOUNCE_SECONDS)
                elif to_state.lower() in {"syncing", "scanning", "scan-waiting", "sync-waiting"}:
                    # mark as active so a later idle triggers build
                    changed_folders.add(folder)
            elif etype == "FolderSummary":
                # sometimes summary gives state; ignore
                pass

        if not events:
            # no events; still loop
            pass


def main() -> None:
    log("zxcv builder starting")
    log(f"SYNCTHING_URL={SYNCTHING_URL}")
    log(f"DATA_DIR={DATA_DIR}")
    log(f"SYNCTHING_DATA_DIR={SYNCTHING_DATA_DIR}")
    if not SYNCTHING_API_KEY:
        log("WARNING: SYNCTHING_API_KEY is empty; builder cannot talk to Syncthing")

    DATA_DIR.mkdir(parents=True, exist_ok=True)

    # initial accept pass
    ensure_pending_hack_folders()

    t = threading.Thread(target=builder_worker, daemon=True, name="builder-worker")
    t.start()

    event_loop()


if __name__ == "__main__":
    main()
