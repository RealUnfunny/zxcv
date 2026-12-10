# zxcv docker (server/builder)

Runs the Syncthing receiver + build worker + demo static server for `zxcv`.

Services (dedicated `zxcv` docker network, no host networking, no docker socket):
- `syncthing` (`syncthing/syncthing:latest`) — receives `hack.*` folders, GUI bound to `127.0.0.1:8384`.
- `builder` (python:3.12-slim + Node 20) — accepts pending `hack.*` folders, builds on idle, publishes to `site/`, sends ntfy.
- `demo` (`caddy:alpine`) — static file server on `127.0.0.1:${DEMO_PORT:-8081}`.

## First run

1. **Create config**

   ```bash
   cd docker
   cp .env.example .env
   ```

   Edit `.env`:
   - `PUID`/`PGID` = the `co-worker` user/group IDs (`id co-worker`).
   - `HACK_DIR` = host path for data (default `./data`).
   - `SYNCTHING_API_KEY` = Syncthing GUI/API key (set after Syncthing starts, see below).
   - `NTFY_TOPIC` = a random/private topic name (ntfy is public-by-obscurity).

2. **Start Syncthing first (to get API key / device ID)**

   ```bash
   docker compose up -d syncthing
   docker compose logs -f syncthing
   ```

   Open the GUI via localhost on the server: `http://127.0.0.1:8384` (or SSH tunnel: `ssh -L 8384:127.0.0.1:8384 co-worker@server`).

   - In Syncthing GUI: Actions → Settings → General, copy the **API Key** into `.env` as `SYNCTHING_API_KEY`.
   - Actions → Show ID: copy the server **Device ID** (you’ll use it in `zxcv init` on clients as `server_device_id`).

3. **Add device IDs / pairing**
   - On each client machine, run `zxcv init` and set the server device ID.
   - On each client, `zxcv team add <name> <device-id>` for teammates.
   - Make sure devices are added/accepted in Syncthing (client <-> server). For Tailscale, set the server device address to `tcp://<tailscale-ip-or-magicdns>:22000`.
   - The builder auto-accepts pending `hack.*` folders as receiveonly (staggered versioning).

4. **Start everything**

   ```bash
   docker compose up -d --build
   ```

## Common commands

```bash
# start / update
docker compose up -d --build

# logs
docker compose logs -f
docker compose logs -f builder
docker compose logs -f syncthing

# status
docker compose ps

# stop
docker compose down
```

## Verify end to end

1. On your laptop (client), create/promote a part:
   ```bash
   zxcv new demo
   # (or zxcv part add landing --kind static)
   # put a file in hack/demo/landing/current/
   zxcv promote landing
   ```
2. Server Syncthing receives `hack.demo.landing` stable files (builder also auto-accepts pending `hack.*` folders).
3. Builder detects idle after changes, runs `[build].cmd` from `zxcv.toml`, copies `out` to `site/`.
4. Check logs / output:
   ```bash
   docker compose logs -f builder
   ls ./data/demo/site/landing/
   curl http://127.0.0.1:8081/demo/site/landing/
   ```
5. You should get an ntfy notification: `<event>/<part> build PASSED|FAILED`.

## Tailscale / Funnel notes (for demo)

The demo server listens on localhost only (`127.0.0.1:8081`). To expose it with Tailscale Funnel (manual / milestone 9):

- One-time on server: `sudo tailscale set --operator=co-worker` and enable Funnel for the node in the Tailscale admin console.
- Run: `ssh -t co-worker@server tailscale funnel --bg 8443 http://127.0.0.1:8081` (verify flags with `tailscale funnel --help` on that host; Funnel supports 443/8443/10000).

## Notes

- No docker socket is mounted. Builder runs with `cap_drop: ALL`, `no-new-privileges`, memory/CPU limits.
- Builder keeps build logs in `HACK_DIR/<event>/build/<part>/build.log`.
- Syncthing data is the bind-mounted `HACK_DIR` (same dir the builder reads).
- If you need to reset, stop compose and remove the specific event folder inside `HACK_DIR` (be careful not to delete unrelated data).
