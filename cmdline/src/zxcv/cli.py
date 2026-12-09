from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Optional

import typer

from . import __version__
from . import ui
from .config import (
    DEFAULT_PARTS,
    DEFAULT_SYNT_URL,
    config_path,
    default_config,
    get_hack_root,
    get_server_device_id,
    get_syncthing,
    get_team_devices,
    load_config,
    normalize_config,
    save_config,
)
from .parts import (
    current_dir,
    default_kind_for,
    folder_id,
    folder_label,
    list_parts,
    parse_folder_id,
    part_dir,
    resolve_part_name,
    scaffold_part,
    stable_dir,
    tests_dir,
    validate_event_name,
    validate_part_name,
)
from .syncthing import SyncthingError, make_client

app = typer.Typer(add_completion=False, help="zxcv - hackathon team workflow on Syncthing.", no_args_is_help=True)
team_app = typer.Typer(add_completion=False, help="Manage team devices.", no_args_is_help=True)
part_app = typer.Typer(add_completion=False, help="Manage parts.", no_args_is_help=True)
app.add_typer(team_app, name="team")
app.add_typer(part_app, name="part")

# Canonical top-level verbs for prefix resolution.
CANONICAL_VERBS = [
    "init",
    "new",
    "use",
    "team",
    "part",
    "parts",
    "sync",
    "promote",
    "release",
    "take",
    "status",
    "demo",  # stretch, may not be fully implemented
]


def _version_callback(value: bool) -> None:
    if value:
        ui.console.print(f"zxcv {__version__}")
        raise typer.Exit()


@app.callback()
def main(
    ctx: typer.Context,
    plain: bool = typer.Option(False, "--plain", help="Plain output (no color, no boxes/spinners)."),
    version: bool = typer.Option(False, "--version", help="Show version and exit.", callback=_version_callback, is_eager=True),
) -> None:
    ui.configure(plain=plain)


# ----------------------------- helpers ---------------------------------------

def _load_cfg() -> dict:
    return load_config()


def _save_cfg(cfg: dict) -> None:
    save_config(cfg)


def _require_cfg() -> dict:
    cfg = _load_cfg()
    p = config_path()
    if not p.exists():
        # allow running with defaults, but some commands need init
        pass
    return cfg


def _hack_root(cfg: dict) -> Path:
    return get_hack_root(cfg)


def _infer_event_part(cfg: dict, part: Optional[str], *, need_part: bool) -> tuple[str, Optional[str]]:
    """Infer event/part from cwd or config. Returns (event, part_or_none)."""
    cwd = Path.cwd().resolve()
    root = _hack_root(cfg).resolve()
    event = None
    part_from_cwd = None

    try:
        rel = cwd.relative_to(root)
        parts = rel.parts
        # expected: <event>/<part>/(current|stable|tests)/...
        if len(parts) >= 2:
            event = parts[0]
            part_from_cwd = parts[1]
    except Exception:
        pass

    if not event:
        event = (cfg.get("active_event") or "").strip() or None

    if part is None:
        part = part_from_cwd

    if not event:
        ui.print_failure(
            "Could not determine the active event.",
            hint_line="run 'zxcv use <event>' or cd inside hack/<event>/<part>/...",
        )
        raise typer.Exit(2)

    if need_part and not part:
        ui.print_failure(
            "Could not determine the part.",
            hint_line="pass a part name (e.g. 'zxcv promote landing') or cd inside the part folder.",
        )
        raise typer.Exit(2)

    return event, part


def _resolve_part_arg(cfg: dict, event: str, part: str) -> str:
    existing = list_parts(_hack_root(cfg), event)
    aliases = cfg.get("part_aliases") or {}
    try:
        return resolve_part_name(part, existing=existing, part_aliases=aliases)
    except ValueError as e:
        ui.print_failure(str(e), hint_line="run 'zxcv parts' to see available parts.")
        raise typer.Exit(2)


def _syn_client(cfg: dict):
    return make_client(cfg)


def _folder_devices(cfg: dict) -> list[dict[str, str]]:
    """Devices to share a folder with: all team devices + server device (if configured)."""
    devices: list[dict[str, str]] = []
    seen: set[str] = set()
    for name, did in get_team_devices(cfg).items():
        did = did.strip()
        if not did or did in seen:
            continue
        devices.append({"deviceID": did, "introducedBy": ""})
        seen.add(did)
    server = get_server_device_id(cfg)
    if server and server not in seen:
        devices.append({"deviceID": server, "introducedBy": ""})
        seen.add(server)
    return devices


def _ensure_syncthing_folder(cfg: dict, *, event: str, part: str, ftype: str) -> str:
    """Create or update the Syncthing folder for stable/. Returns folder ID."""
    client = _syn_client(cfg)
    fid = folder_id(event, part)
    label = folder_label(event, part)
    path = str(stable_dir(_hack_root(cfg), event, part))

    # make sure devices exist in syncthing config (best effort for team+server)
    for dev in _folder_devices(cfg):
        did = dev["deviceID"]
        try:
            # try to ensure device exists; name unknown here
            client.ensure_device(did)
        except SyncthingError:
            # non-fatal; folder share may still fail but we report clearly
            pass

    my_id = None
    try:
        my_id = client.my_id()
    except SyncthingError:
        pass

    devices = []
    if my_id:
        devices.append({"deviceID": my_id, "introducedBy": ""})
    # include sharing devices (team + server)
    existing_ids = {d["deviceID"] for d in devices}
    for d in _folder_devices(cfg):
        if d["deviceID"] not in existing_ids:
            devices.append(d)
            existing_ids.add(d["deviceID"])

    folder = {
        "id": fid,
        "label": label,
        "path": path,
        "type": ftype,  # sendonly / receiveonly
        "devices": devices,
        "fsWatcherEnabled": True,
        "fsWatcherDelayS": 10,
        "rescanIntervalS": 3600,
        "paused": False,
    }

    existing = client.get_folder(fid)
    if existing is None:
        client.put_folder(folder)
        return fid

    # patch relevant fields (keep other user settings)
    patch = {
        "label": label,
        "path": path,
        "type": ftype,
        "devices": devices,
        "paused": False,
    }
    client.patch_folder(fid, patch)
    return fid


def _set_folder_type(cfg: dict, *, event: str, part: str, ftype: str) -> None:
    client = _syn_client(cfg)
    fid = folder_id(event, part)
    existing = client.get_folder(fid)
    if existing is None:
        # create if missing
        _ensure_syncthing_folder(cfg, event=event, part=part, ftype=ftype)
        return
    client.patch_folder(fid, {"type": ftype})


def _local_role_from_type(ftype: str) -> str:
    if ftype == "sendonly":
        return "OWNER"
    if ftype == "receiveonly":
        return "RECEIVER"
    if ftype == "sendreceive":
        return "SENDRECV"
    return (ftype or "unknown").upper()

# ----------------------------- milestone 1 -----------------------------------


def _guess_syncthing_api_key() -> Optional[str]:
    """Try to auto-read the API key from Syncthing's config.xml."""
    candidates: list[Path] = []
    home = Path.home()
    if sys.platform.startswith("win"):
        local = os.environ.get("LOCALAPPDATA")
        if local:
            candidates.append(Path(local) / "Syncthing" / "config.xml")
        candidates.append(home / "AppData" / "Local" / "Syncthing" / "config.xml")
    else:
        candidates.append(home / ".local" / "state" / "syncthing" / "config.xml")
        candidates.append(home / ".config" / "syncthing" / "config.xml")
        # mac-ish fallback, harmless
        candidates.append(home / "Library" / "Application Support" / "Syncthing" / "config.xml")

    for p in candidates:
        try:
            if not p.exists():
                continue
            text = p.read_text(encoding="utf-8", errors="ignore")
            # very small parse: look for <apikey>...</apikey>
            import re

            m = re.search(r"<apikey>([^<]+)</apikey>", text)
            if m:
                key = m.group(1).strip()
                if key:
                    return key
        except Exception:
            continue
    return None


def _prompt(label: str, default: str = "", *, secret: bool = False) -> str:
    prompt = f"{label}"
    if default:
        prompt += f" [{default}]"
    prompt += ": "
    if secret:
        # typer.prompt hides input when hide_input=True
        val = typer.prompt(prompt.rstrip(": "), default=default, hide_input=True, show_default=bool(default))
    else:
        val = typer.prompt(prompt.rstrip(": "), default=default, show_default=bool(default))
    return str(val).strip()


@app.command("init")
def init_cmd() -> None:
    """Initialize zxcv config (interactive)."""
    cfg = _load_cfg()
    ui.rule("zxcv init")
    ui.info("Setting up zxcv config.")
    ui.hint(f"Config path: {config_path()}")
    ui.console.print()

    default_root = str(cfg.get("hack_root") or (Path.home() / "hack"))
    hack_root = _prompt("Hack root directory", default=default_root)
    me = _prompt("Your name", default=str(cfg.get("me") or ""))
    detected_key = _guess_syncthing_api_key()
    api_key_default = str((cfg.get("syncthing") or {}).get("api_key") or detected_key or "")
    if detected_key and not (cfg.get("syncthing") or {}).get("api_key"):
        ui.success("Found Syncthing API key from local config.xml.")
    api_key = _prompt("Syncthing API key", default=api_key_default)
    server_device_id = _prompt("Server device ID (Syncthing)", default=str((cfg.get("syncthing") or {}).get("server_device_id") or ""))

    cfg["hack_root"] = hack_root
    cfg["me"] = me
    syn = cfg.setdefault("syncthing", {})
    syn["url"] = syn.get("url") or DEFAULT_SYNT_URL
    syn["api_key"] = api_key
    syn["server_device_id"] = server_device_id
    cfg = normalize_config(cfg)
    p = _save_cfg(cfg)

    ui.console.print()
    ui.success(f"Config saved to {p}")
    ui.hint("Next: 'zxcv new <event>' to create an event, or 'zxcv use <event>' to select one.")

# ----------------------------- milestone 2 -----------------------------------


@app.command("new")
def new_cmd(
    event: str = typer.Argument(..., help="Event name."),
    no_defaults: bool = typer.Option(False, "--no-defaults", help="Do not scaffold default parts."),
) -> None:
    """Create a new event and set it active."""
    cfg = _load_cfg()
    try:
        event = validate_event_name(event)
    except ValueError as e:
        ui.print_failure(str(e), hint_line="use a simple name like 'myhack' (letters/numbers/-/_).")
        raise typer.Exit(2)

    root = _hack_root(cfg)
    edir = root / event
    edir.mkdir(parents=True, exist_ok=True)
    cfg["active_event"] = event
    _save_cfg(cfg)

    ui.success(f"Event created: {event}")
    ui.print_kv("Path", str(edir))
    ui.print_kv("Active event", event)

    if no_defaults:
        ui.hint("No default parts created (--no-defaults). Use 'zxcv part add <name>' to add parts.")
        return

    # Scaffold default parts (milestone 3 wires this; implemented here).
    defaults = (cfg.get("defaults") or {}).get("parts") or DEFAULT_PARTS
    created = []
    for part in defaults:
        part = str(part)
        kind = default_kind_for(part)
        try:
            scaffold_part(root, event, part, kind=kind)
            # create syncthing folder as SENDONLY, shared with team+server
            try:
                _ensure_syncthing_folder(cfg, event=event, part=part, ftype="sendonly")
                syn_msg = "synced"
            except SyncthingError as e:
                syn_msg = f"local only (Syncthing: {e})"
            created.append((part, kind, syn_msg))
        except Exception as e:
            created.append((part, kind, f"error: {e}"))

    if created:
        ui.console.print()
        ui.info("Default parts scaffolded (you are initial OWNER/sendonly):")
        for part, kind, syn_msg in created:
            ui.console.print(f"  - {part} ({kind})  [{syn_msg}]")
        ui.hint("Teammates run 'zxcv sync' to receive them (receive-only until they release/take).")


@app.command("use")
def use_cmd(event: str = typer.Argument(..., help="Event name to set active.")) -> None:
    """Set the active event."""
    cfg = _load_cfg()
    try:
        event = validate_event_name(event)
    except ValueError as e:
        ui.print_failure(str(e))
        raise typer.Exit(2)
    root = _hack_root(cfg)
    edir = root / event
    if not edir.exists():
        ui.warn(f"Event folder does not exist yet: {edir}")
        ui.hint("It will still be set active. Create it with 'zxcv new <event>' if needed.")
    cfg["active_event"] = event
    _save_cfg(cfg)
    ui.success(f"Active event set to: {event}")

# ----------------------------- team ------------------------------------------


@team_app.command("add")
def team_add_cmd(
    name: str = typer.Argument(..., help="Friendly team member name."),
    device_id: str = typer.Argument(..., help="Syncthing device ID."),
) -> None:
    """Register a team device in Syncthing and local config."""
    cfg = _load_cfg()
    name = name.strip()
    device_id = device_id.strip()
    if not name:
        ui.print_failure("Name cannot be empty.")
        raise typer.Exit(2)
    if not device_id:
        ui.print_failure("Device ID cannot be empty.")
        raise typer.Exit(2)

    # register in Syncthing
    try:
        client = _syn_client(cfg)
        client.ensure_device(device_id, name=name)
        syn_ok = True
    except SyncthingError as e:
        syn_ok = False
        ui.warn(f"Could not register device in Syncthing now: {e}")
        ui.hint("The device will still be saved in config; fix Syncthing and re-run if needed.")

    team = cfg.setdefault("team", {}).setdefault("devices", {})
    team[name] = device_id
    _save_cfg(cfg)

    if syn_ok:
        ui.success(f"Team device added: {name} -> {device_id}")
    else:
        ui.success(f"Team device saved in config: {name} -> {device_id}")


@team_app.command("list")
def team_list_cmd() -> None:
    """List configured team devices."""
    cfg = _load_cfg()
    devices = get_team_devices(cfg)
    if not devices:
        ui.warn("No team devices configured.")
        ui.hint("Add one with: zxcv team add <name> <deviceID>")
        return
    rows = [[name, did] for name, did in devices.items()]
    ui.print_table("Team devices", ["Name", "Device ID"], rows)

# ----------------------------- milestone 3 -----------------------------------


@part_app.command("add")
def part_add_cmd(
    part: str = typer.Argument(..., help="Part name."),
    kind: str = typer.Option("static", "--kind", help="Part kind: static|python|node|custom"),
    event: Optional[str] = typer.Option(None, "--event", help="Event name (defaults to active/cwd event)."),
) -> None:
    """Add a part to an event (creates dirs + Syncthing folder)."""
    cfg = _load_cfg()
    if event is None:
        event, _ = _infer_event_part(cfg, None, need_part=False)
    try:
        event = validate_event_name(event)
        part = validate_part_name(part)
    except ValueError as e:
        ui.print_failure(str(e))
        raise typer.Exit(2)

    kind = kind.strip().lower() or "static"
    if kind not in {"static", "python", "node", "custom"}:
        ui.print_failure(f"Unknown kind {kind!r}.", hint_line="use one of: static, python, node, custom")
        raise typer.Exit(2)

    root = _hack_root(cfg)
    paths = scaffold_part(root, event, part, kind=kind)
    ui.success(f"Part scaffolded: {event}/{part} ({kind})")
    ui.print_kv("current", str(paths["current"]))
    ui.print_kv("stable", str(paths["stable"]))
    ui.print_kv("tests", str(paths["tests"]))

    # Create Syncthing folder for stable as SENDONLY, shared with team + server.
    try:
        fid = _ensure_syncthing_folder(cfg, event=event, part=part, ftype="sendonly")
        ui.success(f"Syncthing folder configured: {fid} (sendonly)")
        ui.hint("Shared with team devices + server device (if configured).")
    except SyncthingError as e:
        ui.warn(f"Part created locally, but Syncthing folder was not configured: {e}")
        ui.hint("Check Syncthing is running and API key is set (zxcv init). Then re-run 'zxcv part add' or configure manually.")


@app.command("parts")
def parts_cmd(
    event: Optional[str] = typer.Argument(None, help="Event name (defaults to active/cwd event)."),
) -> None:
    """List parts for an event."""
    cfg = _load_cfg()
    if event is None:
        event, _ = _infer_event_part(cfg, None, need_part=False)
    try:
        event = validate_event_name(event)
    except ValueError as e:
        ui.print_failure(str(e))
        raise typer.Exit(2)

    root = _hack_root(cfg)
    existing = list_parts(root, event)
    if not existing:
        ui.warn(f"No parts found for event '{event}'.")
        ui.hint("Create one with: zxcv part add <name>")
        return

    defaults = set((cfg.get("defaults") or {}).get("parts") or DEFAULT_PARTS)
    rows: list[list[str | object]] = []
    for p in existing:
        mark = "yes" if p in defaults else ""
        # show local role if we can detect it from syncthing config? best-effort
        role = "-"
        try:
            client = _syn_client(cfg)
            folder = client.get_folder(folder_id(event, p))
            if folder:
                role = _local_role_from_type(str(folder.get("type", "")))
        except Exception:
            role = "-"
        rows.append([p, mark, role, str(stable_dir(root, event, p))])
    # role_text styling
    styled_rows: list[list[str | object]] = []
    for p, mark, role, path in rows:
        r = role
        if isinstance(r, str) and r in ("OWNER", "RECEIVER", "SENDONLY", "RECEIVEONLY", "SENDRECV"):
            r = ui.role_badge(r)
        styled_rows.append([p, ("default" if mark else ""), r, path])
    ui.print_table(f"Parts ({event})", ["Part", "Default", "Role", "Stable path"], styled_rows)

# ----------------------------- milestone 4 -----------------------------------


@app.command("sync")
def sync_cmd() -> None:
    """Accept pending hack.* folders from Syncthing and show local part overview."""
    cfg = _load_cfg()
    client = _syn_client(cfg)
    root = _hack_root(cfg)

    try:
        pending = client.pending_folders()
    except SyncthingError as e:
        ui.print_failure(f"Could not fetch pending folders: {e}", hint_line="check Syncthing is running and your API key (zxcv init).")
        raise typer.Exit(1)

    # pending shape: {folderID: {deviceID: {...}, ...}, ...}
    hack_pending = []
    for fid, info in (pending or {}).items():
        if isinstance(fid, str) and fid.startswith("hack."):
            hack_pending.append((fid, info))

    if not hack_pending:
        ui.info("No pending hack.* folders.")
    else:
        ui.info(f"Found {len(hack_pending)} pending hack.* folder(s). Accepting...")
        accepted = 0
        for fid, _info in sorted(hack_pending):
            parsed = parse_folder_id(fid)
            if not parsed:
                ui.warn(f"Skipping malformed folder ID: {fid}")
                continue
            event, part = parsed
            # create local dirs
            sdir = stable_dir(root, event, part)
            cdir = current_dir(root, event, part)
            tdir = tests_dir(root, event, part)
            for d in (sdir, cdir, tdir):
                d.mkdir(parents=True, exist_ok=True)
            # ensure .stignore exists
            stignore = sdir / ".stignore"
            if not stignore.exists():
                stignore.write_text("# zxcv default ignores\n.git\nnode_modules\n__pycache__\n.venv\n", encoding="utf-8")
            # create/accept folder as receiveonly
            try:
                _ensure_syncthing_folder(cfg, event=event, part=part, ftype="receiveonly")
                ui.success(f"Accepted {fid} -> {sdir} (receiveonly)")
                accepted += 1
            except SyncthingError as e:
                ui.warn(f"Failed to accept {fid}: {e}")
        ui.print_kv("Accepted", str(accepted))

    # Overview of known parts with local role
    ui.console.print()
    ui.rule("Known hack.* folders")
    try:
        folders = client.list_folders()
    except SyncthingError as e:
        ui.warn(f"Could not list Syncthing folders: {e}")
        return

    hack_folders = [f for f in folders if str(f.get("id", "")).startswith("hack.")]
    if not hack_folders:
        ui.hint("No hack.* folders configured locally yet.")
        return

    rows = []
    for f in sorted(hack_folders, key=lambda x: str(x.get("id", ""))):
        fid = str(f.get("id", ""))
        ftype = str(f.get("type", ""))
        label = str(f.get("label", ""))
        path = str(f.get("path", ""))
        state = "-"
        try:
            st = client.folder_status(fid)
            if st:
                state = str(st.get("state", "-"))
        except Exception:
            state = "-"
        rows.append([label or fid, ui.role_badge(_local_role_from_type(ftype)), ui.state_text(state), path, fid])

    ui.print_table("Local parts", ["Part", "Role", "Sync state", "Path", "Folder ID"], rows)
    ui.hint("After sync, parts are receive-only until you 'zxcv release'/'zxcv take' the ones you own.")

# ----------------------------- milestone 5 -----------------------------------


def _run_shell(cmd: str, *, cwd: Path, label: str) -> tuple[int, str]:
    """Run a shell command, capture combined output, return (returncode, output)."""
    try:
        proc = subprocess.run(
            cmd,
            shell=True,
            cwd=str(cwd),
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
        )
        return proc.returncode, proc.stdout or ""
    except Exception as e:
        return 1, f"{label} failed to start: {e}"


@app.command("promote")
def promote_cmd(
    part: Optional[str] = typer.Argument(None, help="Part name (inferred from cwd if omitted)."),
) -> None:
    """Run tests (if any) then mirror current -> stable."""
    cfg = _load_cfg()
    event, part = _infer_event_part(cfg, part, need_part=True)
    assert part is not None
    part = _resolve_part_arg(cfg, event, part)

    root = _hack_root(cfg)
    cdir = current_dir(root, event, part)
    sdir = stable_dir(root, event, part)

    if not cdir.exists():
        ui.print_failure(f"Current dir does not exist: {cdir}", hint_line="check the event/part name or create it with 'zxcv part add'.")
        raise typer.Exit(2)
    sdir.mkdir(parents=True, exist_ok=True)

    # Load zxcv.toml
    from .ops import read_zxcv_toml, mirror_current_to_stable, write_promoted_at

    meta = read_zxcv_toml(cdir)
    test_cfg = (meta.get("test") or {}) if isinstance(meta, dict) else {}
    test_cmd = str(test_cfg.get("cmd") or "").strip()

    ui.rule(f"promote {event}/{part}")

    # Run tests if configured
    if test_cmd:
        ui.info(f"Running tests: {test_cmd}")
        with ui.spinner("Running tests..."):
            code, out = _run_shell(test_cmd, cwd=cdir, label="test")
        if code != 0:
            ui.print_failure(
                f"Tests failed for {event}/{part} (exit {code}). Stable was NOT changed.",
                detail=out,
                hint_line=f"fix the issue in {cdir} and run 'zxcv promote {part}' again.",
            )
            raise typer.Exit(1)
        ui.success("Tests passed.")
    else:
        ui.hint("No [test].cmd configured; skipping tests.")

    # Mirror current -> stable
    with ui.spinner("Mirroring current -> stable..."):
        report = mirror_current_to_stable(cdir, sdir)
        promoted_at = write_promoted_at(sdir)

    ui.success(f"Promoted {event}/{part} -> stable")
    ui.print_kv("Copied", str(len(report.get("copied", []))))
    ui.print_kv("Deleted", str(len(report.get("deleted", []))))
    skipped = report.get("skipped", [])
    if skipped:
        ui.print_kv("Skipped", str(len(skipped)))
    errors = report.get("errors", [])
    if errors:
        ui.warn(f"{len(errors)} file(s) could not be copied/deleted:")
        for e in errors[:10]:
            ui.console.print(f"  - {e}")
        if len(errors) > 10:
            ui.console.print(f"  ... and {len(errors) - 10} more")
        ui.hint("Close programs locking these files and promote again.")
    ui.print_kv("Promoted at", promoted_at.read_text(encoding='utf-8').strip())
    ui.hint("Syncthing will sync stable/ to teammates/server.")


@app.command("release")
def release_cmd(
    part: Optional[str] = typer.Argument(None, help="Part name (inferred from cwd if omitted)."),
) -> None:
    """Release ownership: flip local stable folder to receiveonly."""
    cfg = _load_cfg()
    event, part = _infer_event_part(cfg, part, need_part=True)
    assert part is not None
    part = _resolve_part_arg(cfg, event, part)

    try:
        _set_folder_type(cfg, event=event, part=part, ftype="receiveonly")
    except SyncthingError as e:
        ui.print_failure(f"Could not switch folder to receiveonly: {e}", hint_line="check Syncthing is running and API key is set.")
        raise typer.Exit(1)

    ui.success(f"Released {event}/{part}: local stable is now receiveonly.")
    ui.hint("A teammate can now 'zxcv take {part}' to become owner.")


@app.command("take")
def take_cmd(
    part: Optional[str] = typer.Argument(None, help="Part name (inferred from cwd if omitted)."),
) -> None:
    """Take ownership: copy stable -> current if current is empty, flip to sendonly."""
    cfg = _load_cfg()
    event, part = _infer_event_part(cfg, part, need_part=True)
    assert part is not None
    part = _resolve_part_arg(cfg, event, part)

    root = _hack_root(cfg)
    cdir = current_dir(root, event, part)
    sdir = stable_dir(root, event, part)

    if not sdir.exists():
        ui.print_failure(f"Stable dir does not exist: {sdir}", hint_line="run 'zxcv sync' first or check the part name.")
        raise typer.Exit(2)
    cdir.mkdir(parents=True, exist_ok=True)

    # Copy stable -> current if current is empty (ignoring zxcv.toml? no - "copy stable -> current if current is empty")
    # Define "empty" as no user files/dirs except maybe nothing. We'll consider empty if no entries.
    current_entries = [p for p in cdir.iterdir() if p.name not in {".DS_Store", "Thumbs.db"}]
    if not current_entries:
        ui.info("Current is empty; copying stable -> current...")
        # copy everything except syncthing internals
        copied = 0
        for src in sdir.rglob("*"):
            rel = src.relative_to(sdir)
            # skip syncthing internal dirs/files
            if any(part_name in {".stfolder", ".stversions"} for part_name in rel.parts):
                continue
            if src.is_dir():
                (cdir / rel).mkdir(parents=True, exist_ok=True)
                continue
            if src.name == ".stignore":
                # don't copy .stignore into current
                continue
            dst = cdir / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            try:
                shutil.copy2(src, dst)
                copied += 1
            except Exception as e:
                ui.warn(f"Could not copy {rel}: {e}")
        ui.print_kv("Copied files", str(copied))
    else:
        ui.warn("Current is not empty; leaving it as-is (no copy from stable).")

    ui.warn("Make sure the previous owner has run 'zxcv release' first to avoid conflicts.")

    try:
        _set_folder_type(cfg, event=event, part=part, ftype="sendonly")
    except SyncthingError as e:
        ui.print_failure(f"Could not switch folder to sendonly: {e}", hint_line="check Syncthing is running and API key is set.")
        raise typer.Exit(1)

    ui.success(f"Took ownership of {event}/{part}: local stable is now sendonly.")
    ui.hint("You are now the owner. Work in current/, then 'zxcv promote' when ready.")


@app.command("status")
def status_cmd(
    event: Optional[str] = typer.Argument(None, help="Event name (defaults to active/cwd event)."),
) -> None:
    """Show parts, roles, sync state, and last promote time."""
    cfg = _load_cfg()
    if event is None:
        event, _ = _infer_event_part(cfg, None, need_part=False)
    try:
        event = validate_event_name(event)
    except ValueError as e:
        ui.print_failure(str(e))
        raise typer.Exit(2)

    root = _hack_root(cfg)
    existing = list_parts(root, event)
    if not existing:
        ui.warn(f"No parts found for event '{event}'.")
        ui.hint("Create one with: zxcv part add <name> (or 'zxcv new <event>').")
        return

    # Try to get syncthing info
    client = None
    try:
        client = _syn_client(cfg)
    except Exception:
        client = None

    rows: list[list[object]] = []
    for p in existing:
        fid = folder_id(event, p)
        role = "-"
        sync_state = "-"
        if client:
            try:
                folder = client.get_folder(fid)
                if folder:
                    role = _local_role_from_type(str(folder.get("type", "")))
                st = client.folder_status(fid)
                if st:
                    sync_state = str(st.get("state", "-"))
            except Exception:
                # keep defaults
                pass

        from .ops import read_promoted_at
        promoted = read_promoted_at(stable_dir(root, event, p)) or "-"

        # build result if known (from build.log / site marker?) - best effort
        build_result = "-"
        build_log = root / event / "build" / p / "build.log"
        if build_log.exists():
            try:
                text = build_log.read_text(encoding="utf-8", errors="ignore")
                # look for last PASSED/FAILED marker
                if "PASSED" in text.splitlines()[-1:] or "\nPASSED" in text[-200:]:
                    build_result = "PASSED"
                if "FAILED" in text.splitlines()[-1:] or "\nFAILED" in text[-200:]:
                    build_result = "FAILED"
                # better heuristic
                for line in reversed(text.splitlines()[-30:]):
                    if "PASSED" in line.upper():
                        build_result = "PASSED"
                        break
                    if "FAILED" in line.upper():
                        build_result = "FAILED"
                        break
            except Exception:
                pass

        role_cell = ui.role_badge(role) if role != "-" else "-"
        state_cell = ui.state_text(sync_state) if sync_state != "-" else "-"
        build_cell = ui.state_text(build_result) if build_result != "-" else "-"
        rows.append([p, role_cell, state_cell, promoted, build_cell])

    ui.print_table(f"Status: {event}", ["Part", "Role", "Sync state", "Last promoted", "Last build"], rows)
    ui.hint("Roles are from local Syncthing folder type (OWNER=sendonly, RECEIVER=receiveonly).")


# ----------------------------- argv preprocessing ----------------------------


def _expand_aliases_and_prefixes(argv: list[str]) -> list[str]:
    """Expand config aliases and unique verb prefixes.

    - Aliases (from config [aliases]) are expanded when the first positional token
      matches an alias key exactly. The alias value is split with shlex.
    - Verb prefixes are resolved against canonical top-level commands.
    """
    if not argv:
        return argv

    # load aliases (best effort; don't break --help if config is broken)
    aliases: dict[str, str] = {}
    try:
        cfg = load_config()
        aliases = dict((cfg.get("aliases") or {}))
    except Exception:
        aliases = {}

    # find index of first positional token (skip global options)
    idx = None
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--":
            if i + 1 < len(argv):
                idx = i + 1
            break
        if a.startswith("--"):
            # options that take a value? --plain is a flag; no others defined globally
            # --version is a flag
            i += 1
            continue
        if a.startswith("-") and a != "-":
            i += 1
            continue
        idx = i
        break

    if idx is None:
        return argv

    verb = argv[idx]

    # alias expansion (exact match)
    if verb in aliases:
        replacement = str(aliases[verb])
        try:
            repl_parts = shlex.split(replacement)
        except Exception:
            repl_parts = replacement.split()
        argv = argv[:idx] + repl_parts + argv[idx + 1:]
        # re-locate verb after expansion
        # idx stays the same; verb becomes repl_parts[0] if any
        if not repl_parts:
            return argv
        verb = argv[idx]

    # prefix resolution for the verb (top-level only)
    # Build candidate list: canonical verbs plus any typer-registered command names
    candidates = list(CANONICAL_VERBS)
    # include actual click command names if available
    try:
        # typer app -> click command
        click_cmd = typer.main.get_command(app)
        for name in click_cmd.list_commands(ctx=None):  # type: ignore[arg-type]
            if name not in candidates:
                candidates.append(name)
    except Exception:
        pass

    if verb not in candidates:
        matches = [c for c in candidates if c.startswith(verb)]
        if len(matches) == 1:
            argv = argv[:idx] + [matches[0]] + argv[idx + 1:]

    return argv


def run() -> None:
    argv = sys.argv[1:]
    argv = _expand_aliases_and_prefixes(argv)
    # Rebuild sys.argv so Typer/Click sees the expanded args.
    sys.argv = [sys.argv[0]] + argv
    app()
