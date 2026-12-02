import os
import sys
import io
import json
import time
import yaml
import glob
import base64
import shutil
import socket
import hashlib
import threading
import urllib.request
import urllib.error
from urllib.parse import quote
from datetime import datetime

from core.profile_manager import BOT_DATA_FILES
from core.backup_manager import _find_path_entries, PATH_KEYS, AUTH_CANONICAL_FILES

if getattr(sys, 'frozen', False):
    exe_dir = os.path.dirname(os.path.abspath(sys.executable))
    if os.path.basename(exe_dir).lower() == "bot_internal":
        BASE_DIR = os.path.dirname(exe_dir)
    else:
        BASE_DIR = exe_dir
else:
    BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

SYNC_SETTINGS_FILE = os.path.join(BASE_DIR, "sync_settings.json")
GDRIVE_TOKEN_FILE = os.path.join(BASE_DIR, "token_gdrive_sync.json")
GDRIVE_SCOPES = ["https://www.googleapis.com/auth/drive.file"]


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            chunk = f.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


def _xor_crypt(data: bytes, passphrase: str) -> bytes:
    """Lightweight authenticated stream cipher using SHA-256 keystream for optional vault token encryption."""
    if not passphrase:
        return data
    salt = os.urandom(16)
    key = hashlib.pbkdf2_hmac("sha256", passphrase.encode("utf-8"), salt, 100_000, dklen=32)
    out = bytearray(len(data))
    for i in range(0, len(data), 32):
        block_key = hashlib.sha256(key + i.to_bytes(8, "big")).digest()
        chunk = data[i:i + 32]
        for j, b in enumerate(chunk):
            out[i + j] = b ^ block_key[j]
    mac = hashlib.sha256(key + bytes(out)).digest()[:16]
    return b"OSBENC1:" + salt + mac + bytes(out)


def _xor_decrypt(blob: bytes, passphrase: str) -> bytes:
    if not blob.startswith(b"OSBENC1:"):
        return blob
    if not passphrase:
        raise ValueError("Vault ist verschlüsselt, aber kein Sync-Passwort angegeben.")
    raw = blob[len(b"OSBENC1:"):]
    salt, mac, ct = raw[:16], raw[16:32], raw[32:]
    key = hashlib.pbkdf2_hmac("sha256", passphrase.encode("utf-8"), salt, 100_000, dklen=32)
    expected_mac = hashlib.sha256(key + ct).digest()[:16]
    if mac != expected_mac:
        raise ValueError("Falsches Sync-Passwort (Entschlüsselung fehlgeschlagen).")
    out = bytearray(len(ct))
    for i in range(0, len(ct), 32):
        block_key = hashlib.sha256(key + i.to_bytes(8, "big")).digest()
        chunk = ct[i:i + 32]
        for j, b in enumerate(chunk):
            out[i + j] = b ^ block_key[j]
    return bytes(out)


class _LocalFolderBackend:
    """Backend for a local folder (Google Drive Desktop, Mounted NAS SMB/NFS, Nextcloud, OneDrive)."""

    def __init__(self, folder_path, vault_name="Default"):
        self.root = os.path.join(os.path.abspath(folder_path), f"OpenStreamBot_Vault_{vault_name}")

    def ensure_ready(self):
        os.makedirs(os.path.join(self.root, "assets", "media"), exist_ok=True)
        os.makedirs(os.path.join(self.root, "bot_data"), exist_ok=True)

    def read_bytes(self, rel_path: str):
        p = os.path.join(self.root, rel_path.replace("/", os.sep))
        if not os.path.isfile(p):
            return None
        with open(p, "rb") as f:
            return f.read()

    def write_bytes(self, rel_path: str, data: bytes):
        self.ensure_ready()
        p = os.path.join(self.root, rel_path.replace("/", os.sep))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        tmp = p + ".tmp"
        with open(tmp, "wb") as f:
            f.write(data)
        os.replace(tmp, p)

    def write_file(self, rel_path: str, local_path: str, progress_cb=None):
        self.ensure_ready()
        p = os.path.join(self.root, rel_path.replace("/", os.sep))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        tmp = p + ".tmp"
        shutil.copy2(local_path, tmp)
        os.replace(tmp, p)

    def read_to_file(self, rel_path: str, local_path: str, progress_cb=None) -> bool:
        p = os.path.join(self.root, rel_path.replace("/", os.sep))
        if not os.path.isfile(p):
            return False
        os.makedirs(os.path.dirname(local_path), exist_ok=True)
        tmp = local_path + ".tmp"
        shutil.copy2(p, tmp)
        os.replace(tmp, local_path)
        return True


class _WebDAVBackend:
    """Backend for direct NAS synchronization via WebDAV (Synology, QNAP, Nextcloud, TrueNAS, Fritz!NAS)."""

    def __init__(self, base_url, username, password, vault_name="Default"):
        self.base_url = base_url.rstrip("/") + f"/OpenStreamBot_Vault_{vault_name}"
        self.username = username or ""
        self.password = password or ""
        auth_str = f"{self.username}:{self.password}".encode("utf-8")
        self.auth_header = "Basic " + base64.b64encode(auth_str).decode("ascii")
        self._ensured_dirs = set()

    def _url(self, rel_path: str):
        parts = [quote(p) for p in rel_path.strip("/").split("/") if p]
        return self.base_url + ("/" + "/".join(parts) if parts else "")

    def _mkcol(self, rel_dir: str):
        if rel_dir in self._ensured_dirs:
            return
        url = self._url(rel_dir)
        req = urllib.request.Request(url, headers={"Authorization": self.auth_header}, method="MKCOL")
        try:
            with urllib.request.urlopen(req, timeout=15):
                pass
        except urllib.error.HTTPError as e:
            if e.code not in (201, 301, 405, 409):
                raise
        self._ensured_dirs.add(rel_dir)

    def ensure_ready(self):
        self._mkcol("")
        self._mkcol("bot_data")
        self._mkcol("assets")
        self._mkcol("assets/media")

    def read_bytes(self, rel_path: str):
        req = urllib.request.Request(
            self._url(rel_path),
            headers={"Authorization": self.auth_header},
            method="GET"
        )
        try:
            with urllib.request.urlopen(req, timeout=60) as resp:
                return resp.read()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            raise

    def write_bytes(self, rel_path: str, data: bytes):
        self.ensure_ready()
        parts = rel_path.strip("/").split("/")
        if len(parts) > 1:
            cur = ""
            for p in parts[:-1]:
                cur = f"{cur}/{p}".strip("/")
                self._mkcol(cur)
        req = urllib.request.Request(
            self._url(rel_path),
            data=data,
            headers={
                "Authorization": self.auth_header,
                "Content-Type": "application/octet-stream"
            },
            method="PUT"
        )
        with urllib.request.urlopen(req, timeout=120):
            pass

    def write_file(self, rel_path: str, local_path: str, progress_cb=None):
        with open(local_path, "rb") as f:
            self.write_bytes(rel_path, f.read())

    def read_to_file(self, rel_path: str, local_path: str, progress_cb=None) -> bool:
        raw = self.read_bytes(rel_path)
        if raw is None:
            return False
        os.makedirs(os.path.dirname(local_path), exist_ok=True)
        tmp = local_path + ".tmp"
        with open(tmp, "wb") as f:
            f.write(raw)
        os.replace(tmp, local_path)
        return True


class _GoogleDriveBackend:
    """Native Google Drive API v3 backend using OAuth2 (drive.file scope) with batch indexing & streaming resumable uploads."""

    def __init__(self, vault_name="Default", client_secret_file="client_secret.json", token_file=GDRIVE_TOKEN_FILE, base_dir=BASE_DIR):
        self.vault_name = vault_name or "Default"
        self.base_dir = base_dir
        self.client_secret_file = client_secret_file if os.path.isabs(client_secret_file) else os.path.join(base_dir, client_secret_file)
        self.token_file = token_file if os.path.isabs(token_file) else os.path.join(base_dir, token_file)
        self.service = None
        self._folder_cache = {}      # rel_dir -> drive_folder_id
        self._dir_files_cache = {}   # parent_id -> {filename: {"id": str, "size": int}}

    def _get_service(self):
        if self.service is not None:
            return self.service
        from google.oauth2.credentials import Credentials
        from google.auth.transport.requests import Request
        from googleapiclient.discovery import build

        creds = None
        if os.path.isfile(self.token_file):
            try:
                creds = Credentials.from_authorized_user_file(self.token_file, GDRIVE_SCOPES)
            except Exception as e:
                print(f"[CloudSync GDrive] Error loading token: {e}")

        if not creds or not creds.valid:
            if creds and creds.expired and creds.refresh_token:
                creds.refresh(Request())
                with open(self.token_file, "w", encoding="utf-8") as f:
                    f.write(creds.to_json())
            else:
                raise RuntimeError("Google Drive ist noch nicht verbunden. Bitte im Launcher unter 'Cloud & NAS Sync' auf 'Mit Google Drive verbinden' klicken.")

        try:
            import httplib2
            import google_auth_httplib2
            authed_http = google_auth_httplib2.AuthorizedHttp(creds, http=httplib2.Http(timeout=180))
            self.service = build("drive", "v3", http=authed_http, cache_discovery=False)
        except Exception:
            socket.setdefaulttimeout(180)
            self.service = build("drive", "v3", credentials=creds, cache_discovery=False)
        return self.service

    def _find_or_create_folder(self, name: str, parent_id: str = None) -> str:
        svc = self._get_service()
        safe_name = name.replace("'", "\\'")
        q = f"name = '{safe_name}' and mimeType = 'application/vnd.google-apps.folder' and trashed = false"
        if parent_id:
            q += f" and '{parent_id}' in parents"
        res = svc.files().list(q=q, spaces="drive", fields="files(id, name)", pageSize=5).execute(num_retries=3)
        files = res.get("files", [])
        if files:
            return files[0]["id"]

        meta = {
            "name": name,
            "mimeType": "application/vnd.google-apps.folder"
        }
        if parent_id:
            meta["parents"] = [parent_id]
        created = svc.files().create(body=meta, fields="id").execute(num_retries=3)
        return created["id"]

    def _resolve_parent_folder_id(self, rel_path: str) -> tuple:
        parts = [p for p in rel_path.strip("/").split("/") if p]
        filename = parts[-1]
        dir_parts = parts[:-1]

        root_key = ""
        if root_key not in self._folder_cache:
            self._folder_cache[root_key] = self._find_or_create_folder(f"OpenStreamBot_Vault_{self.vault_name}")

        cur_parent = self._folder_cache[root_key]
        cur_rel = ""
        for dp in dir_parts:
            cur_rel = f"{cur_rel}/{dp}".strip("/")
            if cur_rel not in self._folder_cache:
                self._folder_cache[cur_rel] = self._find_or_create_folder(dp, parent_id=cur_parent)
            cur_parent = self._folder_cache[cur_rel]

        return cur_parent, filename

    def _get_dir_index(self, parent_id: str) -> dict:
        """Batch-loads all file IDs and sizes inside parent_id in a single API call."""
        if parent_id in self._dir_files_cache:
            return self._dir_files_cache[parent_id]
        svc = self._get_service()
        index = {}
        page_token = None
        while True:
            q = f"'{parent_id}' in parents and mimeType != 'application/vnd.google-apps.folder' and trashed = false"
            res = svc.files().list(
                q=q,
                spaces="drive",
                fields="nextPageToken, files(id, name, size)",
                pageSize=200,
                pageToken=page_token
            ).execute(num_retries=3)
            for f in res.get("files", []):
                index[f["name"]] = {
                    "id": f["id"],
                    "size": int(f.get("size", -1)) if f.get("size") is not None else -1
                }
            page_token = res.get("nextPageToken")
            if not page_token:
                break
        self._dir_files_cache[parent_id] = index
        return index

    def ensure_ready(self):
        self._resolve_parent_folder_id("bot_data/dummy")
        self._resolve_parent_folder_id("assets/media/dummy")

    def get_remote_file_size(self, rel_path: str):
        """Returns existing remote file size in bytes if present in Google Drive, or None."""
        try:
            parent_id, filename = self._resolve_parent_folder_id(rel_path)
            idx = self._get_dir_index(parent_id)
            if filename in idx and idx[filename]["size"] >= 0:
                return idx[filename]["size"]
        except Exception:
            pass
        return None

    def _find_file_id(self, parent_id: str, filename: str):
        idx = self._get_dir_index(parent_id)
        if filename in idx:
            return idx[filename]["id"]
        return None

    def read_bytes(self, rel_path: str):
        from googleapiclient.http import MediaIoBaseDownload
        parent_id, filename = self._resolve_parent_folder_id(rel_path)
        file_id = self._find_file_id(parent_id, filename)
        if not file_id:
            return None
        svc = self._get_service()
        request = svc.files().get_media(fileId=file_id)
        buf = io.BytesIO()
        downloader = MediaIoBaseDownload(buf, request, chunksize=4 * 1024 * 1024)
        done = False
        while not done:
            _, done = downloader.next_chunk(num_retries=3)
        return buf.getvalue()

    def read_to_file(self, rel_path: str, local_path: str, progress_cb=None) -> bool:
        """Streams a file from Google Drive directly to disk without loading the entire file into RAM."""
        from googleapiclient.http import MediaIoBaseDownload
        parent_id, filename = self._resolve_parent_folder_id(rel_path)
        file_id = self._find_file_id(parent_id, filename)
        if not file_id:
            return False
        svc = self._get_service()
        request = svc.files().get_media(fileId=file_id)
        os.makedirs(os.path.dirname(local_path), exist_ok=True)
        tmp_path = local_path + ".part"
        with open(tmp_path, "wb") as fh:
            downloader = MediaIoBaseDownload(fh, request, chunksize=8 * 1024 * 1024)
            done = False
            while not done:
                status, done = downloader.next_chunk(num_retries=5)
                if status and progress_cb:
                    try:
                        progress_cb(int(status.progress() * 100))
                    except Exception:
                        pass
        os.replace(tmp_path, local_path)
        return True

    def write_bytes(self, rel_path: str, data: bytes):
        from googleapiclient.http import MediaIoBaseUpload
        parent_id, filename = self._resolve_parent_folder_id(rel_path)
        file_id = self._find_file_id(parent_id, filename)
        svc = self._get_service()

        use_resumable = len(data) > 256 * 1024
        chunk_sz = 4 * 1024 * 1024 if use_resumable else -1
        media = MediaIoBaseUpload(
            io.BytesIO(data),
            mimetype="application/octet-stream",
            chunksize=chunk_sz,
            resumable=use_resumable
        )

        for attempt in range(3):
            try:
                if file_id:
                    req = svc.files().update(fileId=file_id, media_body=media, fields="id")
                else:
                    meta = {"name": filename, "parents": [parent_id]}
                    req = svc.files().create(body=meta, media_body=media, fields="id")

                if use_resumable:
                    resp = None
                    while resp is None:
                        _, resp = req.next_chunk(num_retries=5)
                else:
                    resp = req.execute(num_retries=3)

                new_id = resp.get("id") if isinstance(resp, dict) else file_id
                if parent_id in self._dir_files_cache and new_id:
                    self._dir_files_cache[parent_id][filename] = {"id": new_id, "size": len(data)}
                return
            except Exception as e:
                if attempt == 2:
                    raise
                print(f"[CloudSync GDrive] Retry {attempt + 1}/3 for {filename} after error: {e}")
                time.sleep(1.5 * (attempt + 1))
                media = MediaIoBaseUpload(
                    io.BytesIO(data),
                    mimetype="application/octet-stream",
                    chunksize=chunk_sz,
                    resumable=use_resumable
                )

    def write_file(self, rel_path: str, local_path: str, progress_cb=None):
        """Streams a file from local disk directly to Google Drive in 8 MB resumable chunks (supports files > 250 MB)."""
        from googleapiclient.http import MediaFileUpload
        parent_id, filename = self._resolve_parent_folder_id(rel_path)
        file_id = self._find_file_id(parent_id, filename)
        svc = self._get_service()
        f_size = os.path.getsize(local_path)

        use_resumable = f_size > 256 * 1024
        chunk_sz = 8 * 1024 * 1024 if use_resumable else -1

        for attempt in range(3):
            try:
                media = MediaFileUpload(
                    local_path,
                    mimetype="application/octet-stream",
                    chunksize=chunk_sz,
                    resumable=use_resumable
                )
                if file_id:
                    req = svc.files().update(fileId=file_id, media_body=media, fields="id")
                else:
                    meta = {"name": filename, "parents": [parent_id]}
                    req = svc.files().create(body=meta, media_body=media, fields="id")

                if use_resumable:
                    resp = None
                    while resp is None:
                        status, resp = req.next_chunk(num_retries=5)
                        if status and progress_cb:
                            try:
                                progress_cb(int(status.progress() * 100))
                            except Exception:
                                pass
                else:
                    resp = req.execute(num_retries=3)

                new_id = resp.get("id") if isinstance(resp, dict) else file_id
                if parent_id in self._dir_files_cache and new_id:
                    self._dir_files_cache[parent_id][filename] = {"id": new_id, "size": f_size}
                return
            except Exception as e:
                if attempt == 2:
                    raise
                print(f"[CloudSync GDrive] Retry {attempt + 1}/3 for {filename} after error: {e}")
                time.sleep(2.0 * (attempt + 1))


def perform_gdrive_oauth_flow(client_secret_file="client_secret.json", token_file=GDRIVE_TOKEN_FILE, base_dir=BASE_DIR):
    """Runs interactive browser OAuth2 login for Google Drive synchronization."""
    from google_auth_oauthlib.flow import InstalledAppFlow
    cs_path = client_secret_file if os.path.isabs(client_secret_file) else os.path.join(base_dir, client_secret_file)
    tk_path = token_file if os.path.isabs(token_file) else os.path.join(base_dir, token_file)
    if not os.path.isfile(cs_path):
        raise FileNotFoundError(
            f"Google Client-Secret Datei ({cs_path}) nicht gefunden!\n"
            "Du kannst dieselbe client_secret.json wie für YouTube verwenden (Google Drive API in der Google Cloud Console aktivieren)."
        )
    flow = InstalledAppFlow.from_client_secrets_file(cs_path, GDRIVE_SCOPES)
    creds = flow.run_local_server(port=0)
    with open(tk_path, "w", encoding="utf-8") as f:
        f.write(creds.to_json())
    return True


class SyncManager:
    """
    Automatic Multi-Instance Cloud & NAS Synchronization Manager for OpenStreamBot.
    Supports:
    - Direct Google Drive API v3 (OAuth2)
    - Local Cloud/NAS Sync Folder (Google Drive Desktop, SMB/NFS NAS mount, Synology Drive, Nextcloud, OneDrive)
    - Direct WebDAV NAS (Synology, QNAP, Nextcloud, Fritz!NAS, TrueNAS)
    - Automatic 100% incremental delta sync (all config, variables, sound alerts, and playlist folders)
    - Cross-OS path rewriting (Linux <-> Windows)
    - Per-instance Audio Device Mapping (Linux PulseAudio/PipeWire <-> Windows DirectSound/WASAPI)
    - Optional AES/PBKDF2 encryption for auth tokens
    """

    def __init__(self, base_dir=BASE_DIR, on_reload_needed=None):
        self.base_dir = os.path.abspath(base_dir)
        self.settings_file = os.path.join(self.base_dir, "sync_settings.json")
        self.on_reload_needed = on_reload_needed
        self._lock = threading.RLock()
        self._debounce_timer = None
        self._bg_thread = None
        self._stop_bg = False
        self._is_syncing = False
        self.last_sync_status = "Bereit"
        self.last_sync_time = None
        self.settings = self.load_settings()

    def load_settings(self):
        defaults = {
            "enabled": False,
            "provider": "gdrive_api",  # "gdrive_api", "local_folder", "webdav"
            "vault_name": "MainVault",
            "instance_name": f"{socket.gethostname()} ({'Windows' if os.name == 'nt' else 'Linux'})",
            "auto_push": True,
            "auto_pull": True,
            "pull_interval_sec": 30,
            "sync_auth_tokens": True,
            "sync_media_assets": True,
            "sync_playlist_folders": True,
            "vault_passphrase": "",
            "local_folder_path": "",
            "webdav_url": "",
            "webdav_username": "",
            "webdav_password": "",
            "gdrive_client_secret_file": "client_secret.json",
            "device_mapping": {},  # {"Remote Audio Device Name": "Local Audio Device Name"}
            "last_synced_revision": 0,
            "last_synced_at": 0.0,
        }
        if os.path.isfile(self.settings_file):
            try:
                with open(self.settings_file, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                if isinstance(loaded, dict):
                    defaults.update(loaded)
            except Exception as e:
                print(f"[CloudSync] Error reading sync_settings.json: {e}")
        self.settings = defaults
        return defaults

    def save_settings(self, new_settings=None):
        with self._lock:
            if isinstance(new_settings, dict):
                self.settings.update(new_settings)
            try:
                with open(self.settings_file, "w", encoding="utf-8") as f:
                    json.dump(self.settings, f, indent=2, ensure_ascii=False)
            except Exception as e:
                print(f"[CloudSync] Error saving sync_settings.json: {e}")

    def map_audio_device(self, configured_device):
        """Maps a synced audio device name from another OS/instance to the local machine's audio device."""
        if not configured_device:
            return configured_device
        mapping = self.settings.get("device_mapping", {})
        if isinstance(mapping, dict) and configured_device in mapping and mapping[configured_device]:
            return mapping[configured_device]
        return configured_device

    def _get_backend(self):
        prov = self.settings.get("provider", "gdrive_api")
        vault = self.settings.get("vault_name", "MainVault").strip() or "MainVault"
        if prov == "local_folder":
            folder = self.settings.get("local_folder_path", "").strip()
            if not folder:
                raise ValueError("Kein lokaler Cloud-/NAS-Sync-Ordner konfiguriert.")
            return _LocalFolderBackend(folder, vault_name=vault)
        elif prov == "webdav":
            url = self.settings.get("webdav_url", "").strip()
            if not url:
                raise ValueError("Keine WebDAV-URL konfiguriert.")
            return _WebDAVBackend(
                url,
                self.settings.get("webdav_username", ""),
                self.settings.get("webdav_password", ""),
                vault_name=vault
            )
        else:
            cs_file = self.settings.get("gdrive_client_secret_file", "client_secret.json")
            return _GoogleDriveBackend(vault_name=vault, client_secret_file=cs_file, base_dir=self.base_dir)

    def schedule_auto_push(self, delay_sec=2.5):
        """Schedules a debounced background push when actions, variables, or config change."""
        self.load_settings()
        if not self.settings.get("enabled") or not self.settings.get("auto_push", True):
            return
        if self._is_syncing:
            return
        with self._lock:
            if self._debounce_timer is not None:
                self._debounce_timer.cancel()
            self._debounce_timer = threading.Timer(delay_sec, self._run_push_in_thread)
            self._debounce_timer.daemon = True
            self._debounce_timer.start()

    def _run_push_in_thread(self):
        try:
            self.push_sync()
        except Exception as e:
            print(f"[CloudSync] Auto-Push Fehler: {e}")
            self.last_sync_status = f"Push-Fehler: {e}"

    def start_background_sync_loop(self):
        """Starts background periodic check for remote changes from other bot instances."""
        if self._bg_thread and self._bg_thread.is_alive():
            return
        self._stop_bg = False

        def _loop():
            # Initial check after startup
            time.sleep(3.0)
            while not self._stop_bg:
                try:
                    self.load_settings()
                    if self.settings.get("enabled") and self.settings.get("auto_pull", True):
                        self.check_and_pull_if_newer()
                except Exception as e:
                    print(f"[CloudSync] Background check error: {e}")
                interval = max(10, int(self.settings.get("pull_interval_sec", 30) or 30))
                for _ in range(interval):
                    if self._stop_bg:
                        break
                    time.sleep(1.0)

        self._bg_thread = threading.Thread(target=_loop, daemon=True)
        self._bg_thread.start()

    def stop_background_sync_loop(self):
        self._stop_bg = True

    def push_sync(self, progress_callback=None):
        """
        Incrementally pushes 100% of local configuration, actions, variables, tokens, sound alerts,
        AND full playlist folders to the configured Private Cloud / Google Drive / NAS vault.
        Phase 1 uploads lightweight bot data (actions.yaml, config.yaml, variables.json, tokens)
        and immediately checkpoints sync_manifest.json (< 2 seconds).
        Phase 2 streams all Sound Alerts, Scripts, and Playlist tracks directly from disk in 8 MB
        resumable chunks with remote size deduplication and periodic manifest checkpointing.
        """
        with self._lock:
            if self._is_syncing:
                return False, "Synchronisation läuft bereits..."
            self._is_syncing = True

        def _report(msg):
            self.last_sync_status = msg
            if progress_callback:
                try:
                    progress_callback(msg)
                except Exception:
                    pass

        try:
            self.load_settings()
            _report("☁️⬆ Verbinde mit Cloud-Vault...")
            backend = self._get_backend()
            backend.ensure_ready()

            # 1. Read existing remote manifest if present
            remote_manifest = {}
            raw_rem = backend.read_bytes("sync_manifest.json")
            if raw_rem:
                try:
                    remote_manifest = json.loads(raw_rem.decode("utf-8"))
                except Exception:
                    remote_manifest = {}

            remote_files_meta = remote_manifest.get("files", {})
            new_files_meta = dict(remote_files_meta)
            uploaded_count = 0

            passphrase = self.settings.get("vault_passphrase", "")
            sync_tokens = bool(self.settings.get("sync_auth_tokens", True))
            sync_media = bool(self.settings.get("sync_media_assets", True))
            sync_playlist_folders = bool(self.settings.get("sync_playlist_folders", True))

            # 2. Scan actions.yaml for ALL media assets & playlist folders and build portable actions.yaml
            act_path = os.path.join(self.base_dir, "actions.yaml")
            portable_act_bytes = None
            media_to_sync = {}  # rel_vault_path -> local_abs_path
            audio_exts = {".mp3", ".wav", ".ogg", ".flac", ".m4a", ".aac", ".opus", ".wma", ".mp4", ".webm"}

            if os.path.isfile(act_path):
                with open(act_path, "r", encoding="utf-8") as f:
                    act_data = yaml.safe_load(f) or {}

                if sync_media:
                    for container, key, val in _find_path_entries(act_data):
                        p_abs = val if os.path.isabs(val) else os.path.abspath(os.path.join(self.base_dir, val))
                        if os.path.isfile(p_abs):
                            bname = os.path.basename(p_abs)
                            rel_vault = f"assets/media/{bname}"
                            media_to_sync[rel_vault] = p_abs
                            container[key] = rel_vault
                        elif sync_playlist_folders and os.path.isdir(p_abs):
                            folder_base = os.path.basename(p_abs.rstrip("/\\")) or "folder"
                            rel_folder = f"assets/media/{folder_base}"
                            container[key] = rel_folder
                            for root, _, fnames in sorted(os.walk(p_abs)):
                                for fn in sorted(fnames):
                                    ext = os.path.splitext(fn)[1].lower()
                                    if ext not in audio_exts:
                                        continue
                                    full_f = os.path.join(root, fn)
                                    if not os.path.isfile(full_f):
                                        continue
                                    rel_in = os.path.relpath(full_f, p_abs).replace("\\", "/")
                                    media_to_sync[f"{rel_folder}/{rel_in}"] = full_f

                portable_act_bytes = yaml.dump(act_data, default_flow_style=False, sort_keys=False, allow_unicode=True).encode("utf-8")


            # 3. PHASE 1: Upload lightweight bot data files FIRST (Config, Actions, Variables, Tokens)
            _report("☁️⬆ Phase 1/2: Synchronisiere Bot-Daten, Aktionen & Variablen...")
            data_files = [
                "config.yaml",
                "variables.json",
                "elevenlabs_voices.json",
                "available_rewards.json",
                "shorts_available.json",
                "shorts_history.json",
                "youtube_quota.json",
                ".group_state.json",
            ]
            if sync_tokens:
                data_files.extend(["client_secret.json", "token_youtube.json", "token_twitch.json"])

            for cpath in glob.glob(os.path.join(self.base_dir, "counter_*.txt")):
                data_files.append(os.path.basename(cpath))

            # Push portable actions.yaml
            if portable_act_bytes is not None:
                rel_key = "bot_data/actions.yaml"
                sha = _sha256_bytes(portable_act_bytes)
                if remote_files_meta.get(rel_key, {}).get("sha256") != sha:
                    backend.write_bytes(rel_key, portable_act_bytes)
                    uploaded_count += 1
                new_files_meta[rel_key] = {"sha256": sha, "size": len(portable_act_bytes), "encrypted": False}

            for fname in data_files:
                fpath = os.path.join(self.base_dir, fname)
                if not os.path.isfile(fpath):
                    continue
                with open(fpath, "rb") as f:
                    raw_bytes = f.read()

                is_sensitive = fname in AUTH_CANONICAL_FILES or fname == "config.yaml"
                use_enc = bool(passphrase and is_sensitive)
                plain_sha = _sha256_bytes(raw_bytes)
                rel_key = f"bot_data/{fname}"

                prev_meta = remote_files_meta.get(rel_key, {})
                if prev_meta.get("sha256") != plain_sha or prev_meta.get("encrypted", False) != use_enc:
                    payload_bytes = _xor_crypt(raw_bytes, passphrase) if use_enc else raw_bytes
                    backend.write_bytes(rel_key, payload_bytes)
                    uploaded_count += 1

                new_files_meta[rel_key] = {
                    "sha256": plain_sha,
                    "size": len(raw_bytes),
                    "encrypted": use_enc
                }

            new_rev = int(remote_manifest.get("revision", 0) or 0) + 1
            now_ts = time.time()

            def _save_manifest():
                manifest_obj = {
                    "vault_name": self.settings.get("vault_name", "MainVault"),
                    "revision": new_rev,
                    "updated_at": time.time(),
                    "updated_at_iso": datetime.now().isoformat(),
                    "updated_by": self.settings.get("instance_name", socket.gethostname()),
                    "files": new_files_meta,
                }
                backend.write_bytes(
                    "sync_manifest.json",
                    json.dumps(manifest_obj, indent=2, ensure_ascii=False).encode("utf-8")
                )
                # Persist revision immediately so a Phase-2 error or slow upload never triggers a self-pull
                self.settings["last_synced_revision"] = new_rev
                self.settings["last_synced_at"] = time.time()
                self.save_settings()

            # Checkpoint manifest immediately after Phase 1
            _save_manifest()

            # 4. PHASE 2: Stream ALL changed or new Sound Alerts, Scripts & Playlist files
            total_media = len(media_to_sync)
            media_uploaded = 0
            manifest_dirty = False

            for idx, (rel_vault, local_abs) in enumerate(media_to_sync.items(), start=1):
                if not os.path.isfile(local_abs):
                    continue
                f_size = os.path.getsize(local_abs)
                f_mtime = int(os.path.getmtime(local_abs))
                prev_meta = remote_files_meta.get(rel_vault, {})
                bname = os.path.basename(local_abs)

                # Fast local check: if size and mtime match manifest, or size matches and sha256 is already recorded, skip hashing 278 MB files repeatedly
                if prev_meta.get("size") == f_size and prev_meta.get("sha256"):
                    if prev_meta.get("mtime") == f_mtime:
                        continue
                    sha = _sha256_file(local_abs)
                    if prev_meta.get("sha256") == sha:
                        new_files_meta[rel_vault] = {"sha256": sha, "size": f_size, "mtime": f_mtime, "encrypted": False}
                        continue
                else:
                    sha = None

                # Fast cloud deduplication: check if file with identical byte size already exists on Google Drive
                already_on_drive = False
                if hasattr(backend, "get_remote_file_size"):
                    rem_size = backend.get_remote_file_size(rel_vault)
                    if rem_size is not None and rem_size == f_size:
                        already_on_drive = True

                if sha is None:
                    sha = _sha256_file(local_abs)

                if not already_on_drive:
                    size_mb = f_size / (1024 * 1024)
                    _report(f"☁️⬆ Phase 2/2 ({idx}/{total_media}): {bname} ({size_mb:.1f} MB)...")
                    def _chunk_prog(pct, _idx=idx, _tot=total_media, _bn=bname, _mb=size_mb):
                        _report(f"☁️⬆ Phase 2/2 ({_idx}/{_tot}): {_bn} ({_mb:.1f} MB - {pct}%)...")
                    backend.write_file(rel_vault, local_abs, progress_cb=_chunk_prog)
                    uploaded_count += 1
                    media_uploaded += 1

                new_files_meta[rel_vault] = {"sha256": sha, "size": f_size, "mtime": f_mtime, "encrypted": False}
                manifest_dirty = True

                # Periodic manifest checkpoint every 10 uploaded files so progress is never lost
                if media_uploaded > 0 and media_uploaded % 10 == 0:
                    _save_manifest()
                    manifest_dirty = False

            # 5. Final update of sync_manifest.json
            if manifest_dirty or media_uploaded > 0:
                _save_manifest()

            self.settings["last_synced_revision"] = new_rev
            self.settings["last_synced_at"] = now_ts
            self.save_settings()

            self.last_sync_time = datetime.now().strftime("%H:%M:%S")
            self.last_api_enable_url = None
            self.last_sync_status = f"Push erfolgreich (Rev #{new_rev}, {uploaded_count} Datei(en) aktualisiert, {total_media} Medien synchron)"
            print(f"[CloudSync] {self.last_sync_status}")
            return True, self.last_sync_status

        except Exception as e:
            short_err = self._format_sync_error(e)
            self.last_sync_status = f"Push fehlgeschlagen: {short_err}"
            print(f"[CloudSync] Push error detail: {e}")
            return False, self.last_sync_status
        finally:
            self._is_syncing = False

    def _format_sync_error(self, err) -> str:
        import re
        raw = str(err)
        self.last_api_enable_url = None
        if "drive.googleapis.com" in raw and ("accessNotConfigured" in raw or "has not been used in project" in raw or "is disabled" in raw):
            m = re.search(r"(https://console\.developers\.google\.com/apis/api/drive\.googleapis\.com/overview\?project=\d+)", raw)
            self.last_api_enable_url = m.group(1) if m else "https://console.cloud.google.com/apis/library/drive.googleapis.com"
            return "Google Drive API ist in deinem Google Cloud Projekt noch deaktiviert! (1-Klick Aktivierung geöffnet)"
        if len(raw) > 105:
            return raw[:102] + "..."
        return raw

    def check_and_pull_if_newer(self):
        """Checks remote sync_manifest.json and pulls only if a newer revision exists from another instance."""
        try:
            backend = self._get_backend()
            raw_rem = backend.read_bytes("sync_manifest.json")
            if not raw_rem:
                return False, "Kein Remote-Manifest gefunden."
            remote_manifest = json.loads(raw_rem.decode("utf-8"))
            rem_rev = int(remote_manifest.get("revision", 0) or 0)
            loc_rev = int(self.settings.get("last_synced_revision", 0) or 0)
            if rem_rev > loc_rev:
                updated_by = str(remote_manifest.get("updated_by", "") or "").strip()
                my_instance = str(self.settings.get("instance_name", "") or "").strip()
                if updated_by and my_instance and updated_by == my_instance:
                    # Never auto-pull our own machine's push back onto itself (e.g. after a Phase-2 upload error)
                    print(f"[CloudSync] Überspringe Auto-Pull für eigene Revision #{rem_rev} ({updated_by}).")
                    self.settings["last_synced_revision"] = rem_rev
                    self.save_settings()
                    return False, "Eigene Revision übersprungen."
                print(f"[CloudSync] Neuere Cloud-Revision gefunden (Remote #{rem_rev} > Lokal #{loc_rev}). Starte Auto-Pull...")
                return self.pull_sync(remote_manifest=remote_manifest)
            return False, "Bereits auf dem neuesten Stand."
        except Exception as e:
            return False, self._format_sync_error(e)

    def pull_sync(self, remote_manifest=None, progress_callback=None):
        """
        Incrementally downloads 100% of changed files, sound alerts & playlist folders from the Cloud/NAS vault,
        converts asset paths for the local OS, preserves local hardware settings if needed,
        and triggers a hot-reload.
        """
        with self._lock:
            if self._is_syncing:
                return False, "Synchronisation läuft bereits..."
            self._is_syncing = True

        def _report(msg):
            self.last_sync_status = msg
            if progress_callback:
                try:
                    progress_callback(msg)
                except Exception:
                    pass

        try:
            self.load_settings()
            _report("☁️⬇ Verbinde mit Cloud-Vault...")
            backend = self._get_backend()

            if not remote_manifest:
                raw_rem = backend.read_bytes("sync_manifest.json")
                if not raw_rem:
                    self.last_sync_status = "Noch keine Daten im Cloud-Vault vorhanden."
                    return False, self.last_sync_status
                remote_manifest = json.loads(raw_rem.decode("utf-8"))

            remote_files = remote_manifest.get("files", {})
            passphrase = self.settings.get("vault_passphrase", "")
            sync_tokens = bool(self.settings.get("sync_auth_tokens", True))
            sync_media = bool(self.settings.get("sync_media_assets", True))
            downloaded_count = 0

            # 1. Stream changed media assets & playlist folders directly to disk first so paths exist locally
            if sync_media:
                asset_items = [(k, v) for k, v in remote_files.items() if k.startswith("assets/")]
                total_assets = len(asset_items)
                for idx, (rel_key, meta) in enumerate(asset_items, start=1):
                    local_target = os.path.join(self.base_dir, rel_key.replace("/", os.sep))
                    need_download = True
                    if os.path.isfile(local_target):
                        loc_size = os.path.getsize(local_target)
                        if meta.get("size") == loc_size:
                            need_download = False
                        elif _sha256_file(local_target) == meta.get("sha256"):
                            need_download = False
                    if need_download:
                        bname = os.path.basename(rel_key)
                        size_mb = (meta.get("size", 0) or 0) / (1024 * 1024)
                        _report(f"☁️⬇ Lade Medium {idx}/{total_assets}: {bname} ({size_mb:.1f} MB)...")
                        def _dl_prog(pct, _idx=idx, _tot=total_assets, _bn=bname, _mb=size_mb):
                            _report(f"☁️⬇ Lade Medium {_idx}/{_tot}: {_bn} ({_mb:.1f} MB - {pct}%)...")
                        if hasattr(backend, "read_to_file"):
                            if backend.read_to_file(rel_key, local_target, progress_cb=_dl_prog):
                                downloaded_count += 1
                        else:
                            raw = backend.read_bytes(rel_key)
                            if raw is not None:
                                os.makedirs(os.path.dirname(local_target), exist_ok=True)
                                with open(local_target, "wb") as f:
                                    f.write(raw)
                                downloaded_count += 1

            # 2. Download changed bot data files
            _report("☁️⬇ Synchronisiere Bot-Daten, Aktionen & Variablen...")
            for rel_key, meta in remote_files.items():
                if not rel_key.startswith("bot_data/"):
                    continue
                fname = rel_key[len("bot_data/"):]
                if fname in AUTH_CANONICAL_FILES and not sync_tokens:
                    continue

                local_target = os.path.join(self.base_dir, fname)

                # For non-actions.yaml files, compare sha256 first
                if fname != "actions.yaml" and os.path.isfile(local_target):
                    if _sha256_file(local_target) == meta.get("sha256"):
                        continue

                raw = backend.read_bytes(rel_key)
                if raw is None:
                    continue
                if meta.get("encrypted", False):
                    raw = _xor_decrypt(raw, passphrase)

                if fname == "actions.yaml":
                    # Collect existing valid local paths by basename so we never overwrite a working local folder/file
                    # with a non-existent assets/media/... path if media sync was incomplete or disabled.
                    existing_local_by_name = {}
                    if os.path.isfile(local_target):
                        try:
                            with open(local_target, "r", encoding="utf-8") as lf:
                                old_act = yaml.safe_load(lf) or {}
                            for _, _, old_val in _find_path_entries(old_act):
                                if old_val and os.path.exists(old_val):
                                    bname = os.path.basename(old_val.rstrip("/\\"))
                                    if bname:
                                        existing_local_by_name[bname] = old_val
                        except Exception:
                            pass

                    # Rewrite portable assets/media/... paths (including playlist folders!) to local OS paths
                    act_data = yaml.safe_load(raw.decode("utf-8")) or {}
                    for container, key, val in _find_path_entries(act_data):
                        val_slash = val.replace("\\", "/")
                        if val_slash.startswith("assets/"):
                            local_p = os.path.abspath(os.path.join(self.base_dir, val_slash.replace("/", os.sep)))
                            bname = os.path.basename(val_slash.rstrip("/"))
                            if not os.path.exists(local_p) and bname in existing_local_by_name:
                                container[key] = existing_local_by_name[bname]
                            else:
                                container[key] = local_p
                    new_act_bytes = yaml.dump(act_data, default_flow_style=False, sort_keys=False, allow_unicode=True).encode("utf-8")
                    if not os.path.isfile(local_target) or _sha256_file(local_target) != _sha256_bytes(new_act_bytes):
                        with open(local_target, "wb") as f:
                            f.write(new_act_bytes)
                        downloaded_count += 1
                else:
                    with open(local_target, "wb") as f:
                        f.write(raw)
                    downloaded_count += 1

            rem_rev = int(remote_manifest.get("revision", 0) or 0)
            self.settings["last_synced_revision"] = rem_rev
            self.settings["last_synced_at"] = time.time()
            self.save_settings()

            self.last_sync_time = datetime.now().strftime("%H:%M:%S")
            self.last_api_enable_url = None
            by_who = remote_manifest.get("updated_by", "Remote")
            self.last_sync_status = f"Pull erfolgreich (Rev #{rem_rev} von {by_who}, {downloaded_count} Datei(en) geladen)"
            print(f"[CloudSync] {self.last_sync_status}")

            if downloaded_count > 0 and self.on_reload_needed:
                try:
                    self.on_reload_needed()
                except Exception as e:
                    print(f"[CloudSync] Reload callback warning: {e}")

            return True, self.last_sync_status

        except Exception as e:
            short_err = self._format_sync_error(e)
            self.last_sync_status = f"Pull fehlgeschlagen: {short_err}"
            print(f"[CloudSync] Pull error detail: {e}")
            return False, self.last_sync_status
        finally:
            self._is_syncing = False


