# zxcv (CLI)

Small cross-platform Python CLI for a hackathon team workflow built on Syncthing.

## Dev / run with uv

Requires [uv](https://docs.astral.sh/uv/).

```bash
cd cmdline
uv sync                  # install deps (creates/uses .venv)
uv run zxcv --help       # run from source
uv run pytest            # run tests
```

## Install for daily use

```bash
cd cmdline
uv tool install .
# then:
zxcv --help
```

To upgrade after changes:

```bash
uv tool install --force .
```

## Notes

- Config: Linux `~/.config/zxcv/config.toml`, Windows `%APPDATA%\zxcv\config.toml`.
- Use `--plain` for non-colored/pipable output (also respects `NO_COLOR`).
- Commands accept unique prefixes (e.g. `zxcv pro` for `promote`).
- After `sync`, received parts are `receiveonly` on your machine until you `release`/`take` the ones you own.
