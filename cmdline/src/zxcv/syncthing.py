from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import requests


class SyncthingError(RuntimeError):
    pass


@dataclass
class SyncthingClient:
    base_url: str
    api_key: str
    timeout: float = 10.0

    def _headers(self) -> dict[str, str]:
        return {"X-API-Key": self.api_key}

    def _url(self, path: str) -> str:
        return self.base_url.rstrip("/") + path

    def _request(self, method: str, path: str, **kwargs: Any) -> requests.Response:
        if not self.api_key:
            raise SyncthingError("Syncthing API key is not configured. Run 'zxcv init'.")
        kwargs.setdefault("headers", {})
        kwargs["headers"].update(self._headers())
        kwargs.setdefault("timeout", self.timeout)
        try:
            resp = requests.request(method, self._url(path), **kwargs)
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
        # Try PUT (create/replace). If it exists, PATCH works too; but PUT is fine.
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
            # update name if provided
            if name:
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
        return self._json("POST", f"/rest/db/override?folder={folder_id}")

    def folder_status(self, folder_id: str) -> dict[str, Any] | None:
        resp = self._request("GET", f"/rest/db/status?folder={folder_id}")
        if resp.status_code == 404:
            return None
        if resp.status_code >= 400:
            return None
        try:
            return resp.json()
        except Exception:
            return None


def make_client(cfg: dict[str, Any]) -> SyncthingClient:
    syn = cfg.get("syncthing") or {}
    url = (syn.get("url") or "http://127.0.0.1:8384").rstrip("/")
    api_key = (syn.get("api_key") or "").strip()
    return SyncthingClient(base_url=url, api_key=api_key)
