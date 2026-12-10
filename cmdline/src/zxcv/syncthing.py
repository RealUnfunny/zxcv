from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import requests
import urllib3


class SyncthingError(RuntimeError):
    pass


@dataclass
class SyncthingClient:
    base_url: str
    api_key: str
    timeout: float | tuple[float, float] = (3.0, 30.0)  # (connect, read)
    verify: bool = False  # local Syncthing often uses a self-signed cert (HTTPS)
    _session: requests.Session = field(init=False, repr=False)

    def __post_init__(self) -> None:
        s = requests.Session()
        # Ignore system/env proxies (.netrc, HTTP_PROXY, etc.) so localhost calls
        # don't get routed through a proxy and "hang".
        s.trust_env = False
        s.headers["X-API-Key"] = self.api_key
        s.verify = self.verify
        if not self.verify:
            urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
        self._session = s

    def _url(self, path: str) -> str:
        return self.base_url.rstrip("/") + path

    def _request(self, method: str, path: str, **kwargs: Any) -> requests.Response:
        if not self.api_key:
            raise SyncthingError("Syncthing API key is not configured. Run 'zxcv init'.")
        kwargs.setdefault("timeout", self.timeout)
        try:
            resp = self._session.request(method, self._url(path), **kwargs)
        except requests.RequestException as e:
            raise SyncthingError(f"Could not reach Syncthing at {self.base_url}: {e}") from e
        return resp

    def _json(self, method: str, path: str, **kwargs: Any) -> Any:
        resp = self._request(method, path, **kwargs)
        if resp.status_code >= 400:
            text = resp.text.strip()
            # avoid leaking secrets; body shouldn't contain them but be safe
            if len(text) > 500:
                text = text[:500] + "..."
            raise SyncthingError(f"Syncthing API {method} {path} failed ({resp.status_code}): {text}")
        if not resp.content:
            return None
        ct = resp.headers.get("content-type", "")
        if "json" in ct or resp.text[:1] in "[{":
            try:
                return resp.json()
            except Exception:
                return resp.text
        return resp.text

    # -- system --
    def status(self) -> dict[str, Any]:
        return self._json("GET", "/rest/system/status")

    def my_id(self) -> str:
        # Prefer a lightweight endpoint; /rest/system/status can hang on some setups.
        resp = self._request("GET", "/rest/system/ping")
        sid = resp.headers.get("X-Syncthing-Id") or resp.headers.get("X-Syncthing-ID")
        if sid:
            return str(sid).strip()
        # Fallback: status (may be slow on some broken setups, but last resort).
        data = self.status()
        return str(data.get("myID", ""))

    # -- config --
    def get_folder(self, folder_id: str) -> dict[str, Any] | None:
        resp = self._request("GET", f"/rest/config/folders/{folder_id}")
        if resp.status_code == 404:
            return None
        if resp.status_code >= 400:
            raise SyncthingError(f"GET folder {folder_id} failed ({resp.status_code}): {resp.text[:500]}")
        return resp.json()

    def put_folder(self, folder: dict[str, Any]) -> Any:
        folder_id = folder["id"]
        # Try PUT (create/replace). If it doesn't exist on older versions, POST.
        resp = self._request("PUT", f"/rest/config/folders/{folder_id}", json=folder)
        if resp.status_code == 404:
            # Some versions want POST to /rest/config/folders
            return self._json("POST", "/rest/config/folders", json=folder)
        if resp.status_code >= 400:
            raise SyncthingError(f"PUT folder {folder_id} failed ({resp.status_code}): {resp.text[:500]}")
        return None

    def patch_folder(self, folder_id: str, patch: dict[str, Any]) -> Any:
        return self._json("PATCH", f"/rest/config/folders/{folder_id}", json=patch)

    def ensure_device(self, device_id: str, name: str = "") -> Any:
        # check if exists
        resp = self._request("GET", f"/rest/config/devices/{device_id}")
        if resp.status_code == 200:
            # update name only if provided and different
            if name:
                try:
                    current = resp.json()
                except Exception:
                    current = {}
                if current.get("name") != name:
                    self._json("PATCH", f"/rest/config/devices/{device_id}", json={"name": name})
            return None
        if resp.status_code not in (404,):
            raise SyncthingError(f"GET device failed ({resp.status_code}): {resp.text[:500]}")
        body = {"deviceID": device_id, "name": name or device_id[:7], "addresses": ["dynamic"]}
        resp2 = self._request("PUT", f"/rest/config/devices/{device_id}", json=body)
        if resp2.status_code == 404:
            return self._json("POST", "/rest/config/devices", json=body)
        if resp2.status_code >= 400:
            raise SyncthingError(f"PUT device failed ({resp2.status_code}): {resp2.text[:500]}")
        return None

    def list_folders(self) -> list[dict[str, Any]]:
        data = self._json("GET", "/rest/config/folders")
        return list(data or [])

    def list_devices(self) -> list[dict[str, Any]]:
        data = self._json("GET", "/rest/config/devices")
        return list(data or [])

    # -- cluster --
    def pending_folders(self) -> dict[str, Any]:
        data = self._json("GET", "/rest/cluster/pending/folders")
        # returns {folderID: {deviceID: {...}}} or sometimes list depending on version
        if data is None:
            return {}
        if isinstance(data, dict):
            return data
        return {}

    # -- db --
    def override(self, folder_id: str) -> Any:
        return self._json("POST", "/rest/db/override", params={"folder": folder_id})

    def revert(self, folder_id: str) -> Any:
        return self._json("POST", "/rest/db/revert", params={"folder": folder_id})

    def scan(self, folder_id: str, sub: str | None = None) -> Any:
        params: dict[str, str] = {"folder": folder_id}
        if sub:
            params["sub"] = sub
        return self._json("POST", "/rest/db/scan", params=params)

    def folder_status(self, folder_id: str) -> dict[str, Any] | None:
        resp = self._request("GET", "/rest/db/status", params={"folder": folder_id})
        if resp.status_code == 404:
            return None
        if resp.status_code >= 400:
            return None
        try:
            return resp.json()
        except Exception:
            return None


_detect_cache: dict[str, str] | None = None


def _detect_syncthing_gui() -> dict[str, str]:
    # Best-effort read of local Syncthing GUI address/api key from config.xml.
    global _detect_cache
    if _detect_cache is not None:
        return dict(_detect_cache)

    import os
    import sys
    import xml.etree.ElementTree as ET
    from pathlib import Path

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
        candidates.append(home / "Library" / "Application Support" / "Syncthing" / "config.xml")

    for p in candidates:
        try:
            if not p.exists():
                continue
            tree = ET.parse(p)
            gui = tree.getroot().find("gui")
            if gui is None:
                continue
            apikey = (gui.findtext("apikey") or "").strip()
            addr = (gui.findtext("address") or "").strip()
            tls = str(gui.get("tls", "false")).lower() == "true"
            if not addr:
                continue
            # normalize address
            if addr.startswith("http://") or addr.startswith("https://"):
                url = addr
            else:
                scheme = "https" if tls else "http"
                # 127.0.0.1:8384 or 0.0.0.0:8384
                if addr.startswith(":"):
                    hostport = "127.0.0.1" + addr
                else:
                    hostport = addr.replace("0.0.0.0", "127.0.0.1").replace("[::]", "127.0.0.1")
                url = f"{scheme}://{hostport}"
            out = {"url": url}
            if apikey:
                out["api_key"] = apikey
            _detect_cache = dict(out)
            return out
        except Exception:
            continue
    _detect_cache = {}
    return {}


def make_client(cfg: dict[str, Any]) -> SyncthingClient:
    syn = cfg.get("syncthing") or {}
    url = (syn.get("url") or "").strip().rstrip("/")
    api_key = (syn.get("api_key") or "").strip()

    # Auto-detect from local Syncthing config.xml when missing.
    if not api_key or not url:
        detected = _detect_syncthing_gui()
        if not url:
            url = (detected.get("url") or "https://127.0.0.1:8384").rstrip("/")
        if not api_key:
            api_key = (detected.get("api_key") or "").strip()

    return SyncthingClient(base_url=url, api_key=api_key)
