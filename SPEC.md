# zxcv SPEC (shared contract)

This is the small shared contract between the CLI (`cmdline/`) and the server/builder (`docker/`).

## Folder / naming convention

- Root on each machine: `hack/` (configurable via `hack_root`).
- Layout per event+part:
  - `hack/<event>/<part>/current/` — owner works here. **Never synced.**
  - `hack/<event>/<part>/stable/` — Syncthing folder. Owner: `sendonly`. Everyone else: `receiveonly`.
  - `hack/<event>/<part>/tests/` — local only, never synced. Owner's checks live here.
- Syncthing folder ID: `hack.<event>.<part>`
- Syncthing folder label: `<event>/<part>`
- The server/builder accepts only folder IDs starting with `hack.`

## `zxcv.toml` schema

Lives at `current/zxcv.toml`. Copied into `stable/` on promote so the server can read it.

```toml
[part]
name = "landing"   # part name (string)
kind = "static"    # "static" | "python" | "node" | "custom"

[test]             # optional; local only
cmd = "python ../tests/run.py"  # runs with cwd=current at promote

[build]            # used by the server/builder
cmd = "npm ci && npm run build" # shell command
out = "dist"       # static output dir, relative to the build working dir
```

Notes:
- `[test]` is optional. If missing, `promote` skips tests.
- `[build].out` is the directory copied into `site/<part>/` on success.
- Unknown keys are ignored.

## `config.toml` schema (CLI)

Path:
- Linux: `~/.config/zxcv/config.toml` (or `$XDG_CONFIG_HOME/zxcv/config.toml`)
- Windows: `%APPDATA%\zxcv\config.toml`

```toml
hack_root = "/home/me/hack"
me = "aryan"
active_event = "myhack"

[syncthing]
url = "https://127.0.0.1:8384"
api_key = "..."
server_device_id = "ABC123-..."   # the server's Syncthing device ID

[ntfy]
url = "https://ntfy.sh"
topic = "mytopic"

[defaults]
parts = ["landing", "backend", "frontend"]

[part_aliases]
# l = "landing"

[aliases]
# wb = "promote web"

[team.devices]
# alice = "DEVICEID-..."
```

Notes:
- `team.devices` maps name -> Syncthing device ID.
- `aliases` maps short alias -> full command string (expanded before parsing).
- `part_aliases` maps shorthand -> part name.

## Ambiguities / choices

- **Part name validation**: kept simple — allow `[a-zA-Z0-9_-]`, reject empty / dots / slashes (dots would break folder ID convention). Noted here, enforced in CLI.
- **`zxcv new` without `--no-defaults`**: scaffolds default parts with kinds `landing=static, backend=python, frontend=static` (per spec). Default parts are created as `part add` would.
- **Promote mirror**: "copy changed files" is implemented as copy-then-atomic-replace for all files (simple, safe); deletion of files not in current is applied. Excluded names: `node_modules`, `.git`, `__pycache__`, `.venv`, `dist`, `build`, and any name matching `.env*`. Also always preserve `.stfolder`, `.stignore`, `.stversions`.
- **`sync`**: creates folders locally as `receiveonly` and also creates sibling `current/` and `tests/` dirs for convenience (idempotent). Only accepts IDs starting with `hack.`.
- **Syncthing device addresses**: when registering a team device we only set the device ID/name via REST; addresses left as default (`dynamic`) unless user configures otherwise. Server device ID is stored in config and used when sharing folders.
- **Test command runs with `cwd=current`** as specified.
- **Builder**: uses stdlib + `requests` (requests is common; allowed by spec spirit "stdlib + requests").
- **Python version for builder image**: python:3.12-slim as specified.
- **Funnel port**: default to 8443 (one of the supported ports) and make it configurable; user can override. Documented in README.
