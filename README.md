# zxcv

A small cross-platform CLI and Syncthing-backed workflow for hackathon teams.

- CLI source & developer docs: [cmdline/README.md](cmdline/README.md)
- Server / builder Docker setup: [docker/README.md](docker/README.md)
- Shared contract & config schema: [SPEC.md](SPEC.md)

---

## Installing on Windows (run `zxcv` without `.exe`)

If you downloaded `zxcv-windows-x86_64.exe` or built the `.exe` yourself, Windows will not let you type `zxcv` from anywhere until the file is named `zxcv.exe` and placed in a folder on your `PATH`.

### Option 1: Run the install script (Recommended)

From the repository root in **PowerShell**:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\install_windows.ps1
```

If your `.exe` is in a custom location (for example, a downloaded release in `Downloads`), pass `-BinaryPath`:

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\install_windows.ps1 -BinaryPath "$env:USERPROFILE\Downloads\zxcv-windows-x86_64.exe"
```

What this script does:
1. Copies the binary as `zxcv.exe` to `%LOCALAPPDATA%\Programs\zxcv\zxcv.exe`.
2. Adds `%LOCALAPPDATA%\Programs\zxcv` to your Windows User `PATH` (if not already present).
3. Verifies `zxcv.exe --version`.

After it finishes, **open a new terminal** (PowerShell, Command Prompt, or Windows Terminal) and run:

```powershell
zxcv --help
```

### Option 2: Manual step-by-step setup on Windows

1. **Create an install folder** (for example, `%LOCALAPPDATA%\Programs\zxcv`):
   - Press `Win + R`, paste `%LOCALAPPDATA%\Programs`, and press Enter.
   - Create a new folder named `zxcv`.
2. **Copy and rename the executable**:
   - Copy `zxcv-windows-x86_64.exe` (from `dist/` or your Downloads folder) into `%LOCALAPPDATA%\Programs\zxcv`.
   - Rename it to `zxcv.exe`.
3. **Add the folder to your User `PATH`**:
   - Press the Windows key and search for **"Edit environment variables for your account"**, then open it.
   - Under **User variables**, select **Path** and click **Edit...**.
   - Click **New** and add:
     ```text
     %LOCALAPPDATA%\Programs\zxcv
     ```
   - Click **OK** on all dialogs to save.
4. **Restart your terminal** and verify:
   ```powershell
   zxcv --help
   ```

> **Note:** If you previously installed `zxcv` via `uv tool install .`, `uv` puts a shim in `%USERPROFILE%\.local\bin\zxcv.exe`. If you want to use the standalone `.exe` instead, run `uv tool uninstall zxcv`.

### Option 3: Install with `uv` (if you have Python / `uv`)

```powershell
cd cmdline
uv tool install .
zxcv --help
```

---

## Installing on Linux

If you have `dist/zxcv-linux-x86_64`:

```bash
chmod +x dist/zxcv-linux-x86_64
mkdir -p ~/.local/bin
cp dist/zxcv-linux-x86_64 ~/.local/bin/zxcv
```

Make sure `~/.local/bin` is in your `PATH`, then run:

```bash
zxcv --help
```

---

## Building standalone binaries from source

Requires [uv](https://docs.astral.sh/uv/).

- **Windows (PowerShell):**
  ```powershell
  .\scripts\build_windows.ps1
  ```
  Pass `-Install` to build and immediately install into your User `PATH`:
  ```powershell
  .\scripts\build_windows.ps1 -Install
  ```

- **Linux (bash):**
  ```bash
  ./scripts/build_linux.sh
  ```
