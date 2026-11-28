import os
import glob
import shutil
import zipfile
import json
import yaml
from datetime import datetime
from core.profile_manager import BOT_DATA_FILES, ProfileManager

CONFIG_FILE = "config.yaml"
ACTIONS_FILE = "actions.yaml"
PROFILES_DIR = "profiles"

# Only media/script keys should be treated as relocatable assets (NOT client_secret_file or token_file!)
PATH_KEYS = {
    "file", "path", "folder", "sound", "sound_path",
    "script_path", "image_path"
}

AUTH_CANONICAL_FILES = {"client_secret.json", "token_youtube.json", "token_twitch.json"}


def _find_path_entries(obj, path_keys=PATH_KEYS):
    """
    Recursively scans dicts/lists and yields tuples of (container_dict, key, path_value)
    for any keys matching path_keys where path_value is a non-empty string.
    """
    if isinstance(obj, dict):
        for k, v in obj.items():
            if k in path_keys and isinstance(v, str) and v.strip():
                yield (obj, k, v.strip())
            elif isinstance(v, (dict, list)):
                yield from _find_path_entries(v, path_keys)
    elif isinstance(obj, list):
        for item in obj:
            if isinstance(item, (dict, list)):
                yield from _find_path_entries(item, path_keys)


class BackupManager:
    """
    Manages Full Backup Export and Import for OpenStreamBot profiles,
    including all bot data (YouTube/Twitch tokens, client_secret, shorts cache,
    global variables, rewards) and all referenced media files (audio, scripts, assets)
    with cross-platform path resolution and path rewriting.
    """

    def __init__(self, base_dir="."):
        self.base_dir = os.path.abspath(base_dir)

    def scan_referenced_paths(self, actions_path, config_path):
        """
        Scans actions.yaml and config.yaml to find all referenced local media files,
        directories, and assets.
        Returns a tuple of (referenced_files_set, referenced_folders_set, path_items_list).
        """
        files_to_pack = set()
        folders_to_pack = set()
        path_items = []  # list of (raw_path, abs_path, is_dir)

        bot_data_basenames = set(BOT_DATA_FILES) | AUTH_CANONICAL_FILES

        def register_path(raw_path):
            if not raw_path or not isinstance(raw_path, str):
                return
            p_abs = os.path.abspath(raw_path)
            if os.path.basename(p_abs) in bot_data_basenames:
                return
            if os.path.isfile(p_abs):
                files_to_pack.add(p_abs)
                path_items.append((raw_path, p_abs, False))
            elif os.path.isdir(p_abs):
                folders_to_pack.add(p_abs)
                path_items.append((raw_path, p_abs, True))
                for root, _, filenames in os.walk(p_abs):
                    for fname in filenames:
                        files_to_pack.add(os.path.abspath(os.path.join(root, fname)))

        # 1. Scan actions.yaml
        if os.path.exists(actions_path):
            try:
                with open(actions_path, "r", encoding="utf-8") as f:
                    data = yaml.safe_load(f) or {}
                for _, _, val in _find_path_entries(data):
                    register_path(val)
            except Exception as e:
                print(f"[BackupManager] Error scanning actions file: {e}")

        # 2. Scan config.yaml
        if os.path.exists(config_path):
            try:
                with open(config_path, "r", encoding="utf-8") as f:
                    cfg_data = yaml.safe_load(f) or {}
                for _, _, val in _find_path_entries(cfg_data):
                    register_path(val)
            except Exception as e:
                print(f"[BackupManager] Error scanning config file: {e}")

        # 3. Check assets/ directory if exists (excluding accidentally placed auth files)
        assets_dir = os.path.join(self.base_dir, "assets")
        if os.path.isdir(assets_dir):
            for root, _, filenames in os.walk(assets_dir):
                for fname in filenames:
                    if fname in bot_data_basenames:
                        continue
                    files_to_pack.add(os.path.abspath(os.path.join(root, fname)))

        return files_to_pack, folders_to_pack, path_items

    def _resolve_bot_data_sources(self, profile_dir, cfg_path):
        """
        Finds all bot data files (config, actions, YouTube/Twitch tokens & client_secret,
        shorts cache, rewards, variables, counters) from profile_dir with fallback to base_dir.
        Returns dict mapping {zip_root_filename: local_abs_source_path}.
        """
        sources = {}
        has_profile_dir = bool(profile_dir and os.path.isdir(profile_dir))

        for fname in BOT_DATA_FILES:
            if fname in (CONFIG_FILE, ACTIONS_FILE):
                continue
            cand_prof = os.path.join(profile_dir, fname) if has_profile_dir else None
            cand_root = os.path.join(self.base_dir, fname)
            # Prefer root for live state/tokens if newer or if missing in profile_dir
            if cand_prof and os.path.isfile(cand_prof) and os.path.isfile(cand_root):
                chosen = cand_root if os.path.getmtime(cand_root) >= os.path.getmtime(cand_prof) else cand_prof
                sources[fname] = chosen
            elif cand_prof and os.path.isfile(cand_prof):
                sources[fname] = cand_prof
            elif os.path.isfile(cand_root):
                sources[fname] = cand_root

        # Also inspect config.yaml for custom paths to client_secret_file / token_file
        if cfg_path and os.path.isfile(cfg_path):
            try:
                with open(cfg_path, "r", encoding="utf-8") as f:
                    cfg = yaml.safe_load(f) or {}
                yt_cfg = cfg.get("youtube", {}) if isinstance(cfg.get("youtube"), dict) else {}
                tw_cfg = cfg.get("twitch", {}) if isinstance(cfg.get("twitch"), dict) else {}
                custom_map = [
                    (yt_cfg.get("client_secret_file"), "client_secret.json"),
                    (yt_cfg.get("token_file"), "token_youtube.json"),
                    (tw_cfg.get("token_file"), "token_twitch.json"),
                ]
                for raw_p, canonical in custom_map:
                    if canonical not in sources and raw_p and isinstance(raw_p, str):
                        for base_cand in ([profile_dir, self.base_dir] if has_profile_dir else [self.base_dir]):
                            p_cand = raw_p if os.path.isabs(raw_p) else os.path.join(base_cand, raw_p)
                            if os.path.isfile(p_cand):
                                sources[canonical] = p_cand
                                break
            except Exception as e:
                print(f"[BackupManager] Warning reading auth file paths from config: {e}")

        # Collect counter_*.txt files from root and profile_dir
        search_dirs = [self.base_dir]
        if has_profile_dir:
            search_dirs.insert(0, profile_dir)
        for sdir in search_dirs:
            for cpath in glob.glob(os.path.join(sdir, "counter_*.txt")):
                if os.path.isfile(cpath):
                    sources[os.path.basename(cpath)] = cpath

        return sources

    def export_backup(self, profile_name="Default", export_filepath=None, prefer_active_root=True):
        """Exports a complete profile with all bot data, YouTube/Twitch credentials, and media files to a .osbbackup ZIP archive."""
        if not export_filepath:
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            export_filepath = os.path.join(self.base_dir, f"backup_{profile_name}_{timestamp}.osbbackup")

        profile_dir = os.path.join(self.base_dir, PROFILES_DIR, profile_name)
        root_cfg = os.path.join(self.base_dir, CONFIG_FILE)
        root_act = os.path.join(self.base_dir, ACTIONS_FILE)

        if os.path.isdir(profile_dir) and not prefer_active_root:
            cfg_path = os.path.join(profile_dir, CONFIG_FILE)
            act_path = os.path.join(profile_dir, ACTIONS_FILE)
            if not os.path.isfile(cfg_path):
                cfg_path = root_cfg
            if not os.path.isfile(act_path):
                act_path = root_act
        elif os.path.isdir(profile_dir):
            # Sync active root files if they are newer or if profile lacks config
            prof_cfg = os.path.join(profile_dir, CONFIG_FILE)
            prof_act = os.path.join(profile_dir, ACTIONS_FILE)
            cfg_path = root_cfg if (os.path.isfile(root_cfg) and (not os.path.isfile(prof_cfg) or os.path.getmtime(root_cfg) >= os.path.getmtime(prof_cfg))) else prof_cfg
            act_path = root_act if (os.path.isfile(root_act) and (not os.path.isfile(prof_act) or os.path.getmtime(root_act) >= os.path.getmtime(prof_act))) else prof_act
        else:
            cfg_path = root_cfg
            act_path = root_act

        files_to_pack, folders_to_pack, path_items = self.scan_referenced_paths(act_path, cfg_path)
        bot_data_sources = self._resolve_bot_data_sources(profile_dir, cfg_path)

        path_mappings = {}  # orig_path_str -> relative_zip_path (forward slashes)
        used_zip_paths = set()

        # Build mapping for folder paths first
        for folder_abs in folders_to_pack:
            folder_base = os.path.basename(folder_abs.rstrip("/\\")) or "folder"
            zip_dir = f"assets/media/{folder_base}"
            counter = 1
            while zip_dir in used_zip_paths:
                zip_dir = f"assets/media/{folder_base}_{counter}"
                counter += 1
            used_zip_paths.add(zip_dir)
            path_mappings[folder_abs] = zip_dir.replace("\\", "/")

        manifest = {
            "version": "0.6.5",
            "created_at": datetime.now().isoformat(),
            "profile_name": profile_name,
            "path_mappings": {},
            "bot_data_files": [CONFIG_FILE, ACTIONS_FILE] + sorted(bot_data_sources.keys()),
            "assets": []
        }

        with zipfile.ZipFile(export_filepath, "w", zipfile.ZIP_DEFLATED) as zipf:
            # 1. Add normalized config.yaml (ensuring client_secret_file and token_file are root-relative)
            if os.path.isfile(cfg_path):
                try:
                    with open(cfg_path, "r", encoding="utf-8") as f:
                        cfg_obj = yaml.safe_load(f) or {}
                    if isinstance(cfg_obj.get("youtube"), dict):
                        if "client_secret.json" in bot_data_sources or cfg_obj["youtube"].get("client_secret_file"):
                            cfg_obj["youtube"]["client_secret_file"] = "client_secret.json"
                        if "token_youtube.json" in bot_data_sources or cfg_obj["youtube"].get("token_file"):
                            cfg_obj["youtube"]["token_file"] = "token_youtube.json"
                    zipf.writestr(CONFIG_FILE, yaml.dump(cfg_obj, default_flow_style=False, sort_keys=False))
                except Exception:
                    zipf.write(cfg_path, CONFIG_FILE)

            # 2. Add actions.yaml
            if os.path.isfile(act_path):
                zipf.write(act_path, ACTIONS_FILE)

            # 3. Add all bot data files (YouTube/Twitch tokens, client_secret, shorts cache, variables, counters, rewards)
            for zip_name, src_abs in bot_data_sources.items():
                if os.path.isfile(src_abs):
                    zipf.write(src_abs, zip_name)
                    used_zip_paths.add(zip_name)

            # 4. Add media & script asset files
            for file_abs in files_to_pack:
                if not os.path.isfile(file_abs):
                    continue

                zip_target = None

                # Check if file is inside base_dir
                try:
                    rel_to_base = os.path.relpath(file_abs, self.base_dir)
                    if not rel_to_base.startswith("..") and not os.path.isabs(rel_to_base):
                        if rel_to_base.startswith("assets"):
                            zip_target = rel_to_base
                        else:
                            zip_target = os.path.join("assets", rel_to_base)
                except ValueError:
                    pass

                # Check if file is inside one of the scanned folder_abs
                if not zip_target:
                    for folder_abs in folders_to_pack:
                        if file_abs.startswith(folder_abs):
                            rel_inside = os.path.relpath(file_abs, folder_abs)
                            zip_target = os.path.join(path_mappings[folder_abs], rel_inside)
                            break

                # Fallback for standalone external files
                if not zip_target:
                    fname = os.path.basename(file_abs)
                    zip_target = os.path.join("assets", "media", fname)

                # Ensure unique zip_target path
                zip_target_norm = zip_target.replace("\\", "/")
                counter = 1
                base_target = zip_target_norm
                while zip_target_norm in used_zip_paths:
                    parts = base_target.rsplit(".", 1)
                    if len(parts) == 2:
                        zip_target_norm = f"{parts[0]}_{counter}.{parts[1]}"
                    else:
                        zip_target_norm = f"{base_target}_{counter}"
                    counter += 1

                used_zip_paths.add(zip_target_norm)
                zipf.write(file_abs, zip_target_norm)

                path_mappings[file_abs] = zip_target_norm
                manifest["assets"].append({
                    "original_path": file_abs,
                    "zip_path": zip_target_norm
                })

            # Save mapping into manifest
            for raw_orig, abs_orig, _ in path_items:
                if abs_orig in path_mappings:
                    manifest["path_mappings"][raw_orig] = path_mappings[abs_orig]
                    manifest["path_mappings"][abs_orig] = path_mappings[abs_orig]
                    manifest["path_mappings"][abs_orig.replace("\\", "/")] = path_mappings[abs_orig]

            zipf.writestr("manifest.json", json.dumps(manifest, indent=2))

        print(f"[BackupManager] Successfully exported backup to: {export_filepath}")
        return export_filepath

    def _resolve_imported_path(self, orig_val, path_mappings):
        """
        Attempts to map an original path to its extracted location in self.base_dir.
        """
        if not orig_val or not isinstance(orig_val, str):
            return None

        val_clean = orig_val.strip()
        val_norm = os.path.normpath(val_clean)
        val_slash = val_clean.replace("\\", "/")

        # 1. Exact match in path_mappings
        rel_zip = (
            path_mappings.get(val_clean) or
            path_mappings.get(val_norm) or
            path_mappings.get(val_slash)
        )

        if not rel_zip:
            for k, v in path_mappings.items():
                if k.lower() in [val_clean.lower(), val_norm.lower(), val_slash.lower()]:
                    rel_zip = v
                    break

        if rel_zip:
            local_target = os.path.abspath(os.path.join(self.base_dir, rel_zip))
            return local_target

        # 2. Heuristic fallback: check if assets/media/<basename> or assets/<basename> exists
        basename = os.path.basename(val_clean.rstrip("/\\"))
        if basename:
            candidates = [
                os.path.abspath(os.path.join(self.base_dir, "assets", "media", basename)),
                os.path.abspath(os.path.join(self.base_dir, "assets", basename)),
            ]
            for candidate in candidates:
                if os.path.exists(candidate):
                    return candidate

        return None

    def import_backup(self, backup_filepath, target_profile_name=None, activate_profile=True):
        """
        Imports a .osbbackup archive, extracts all bot data (YouTube/Twitch auth, shorts cache,
        variables, counters) and assets, rewrites paths for the local OS, and optionally activates
        the profile in self.base_dir.
        """
        if not os.path.isfile(backup_filepath):
            raise FileNotFoundError(f"Backup file not found: {backup_filepath}")

        with zipfile.ZipFile(backup_filepath, "r") as zipf:
            namelist = zipf.namelist()
            manifest = {}
            if "manifest.json" in namelist:
                try:
                    manifest = json.loads(zipf.read("manifest.json").decode("utf-8"))
                except Exception as e:
                    print(f"[BackupManager] Warning reading manifest.json: {e}")

            import_profile_name = target_profile_name or manifest.get("profile_name", "Imported_Profile")
            target_dir = os.path.join(self.base_dir, PROFILES_DIR, import_profile_name)
            os.makedirs(target_dir, exist_ok=True)

            path_mappings = manifest.get("path_mappings", {})

            if not path_mappings and "assets" in manifest:
                for a in manifest["assets"]:
                    orig = a.get("original_path")
                    zp = a.get("zip_path")
                    if orig and zp:
                        path_mappings[orig] = zp
                        path_mappings[orig.replace("\\", "/")] = zp

            known_bot_files = set(BOT_DATA_FILES) | set(manifest.get("bot_data_files", []))

            # Extract assets & configuration
            for member in namelist:
                if member == "manifest.json":
                    continue
                member_base = os.path.basename(member)
                is_counter = member_base.startswith("counter_") and member_base.endswith(".txt")

                if member in known_bot_files or (not "/" in member and is_counter):
                    zipf.extract(member, target_dir)
                elif member.startswith("assets/") and member_base in AUTH_CANONICAL_FILES:
                    # Recover auth files from older 0.6.2-0.6.4 backups where they were put under assets/
                    with open(os.path.join(target_dir, member_base), "wb") as out_f:
                        out_f.write(zipf.read(member))
                elif member.startswith("assets/"):
                    zipf.extract(member, self.base_dir)

            # Rewrite paths in actions.yaml
            target_act_path = os.path.join(target_dir, ACTIONS_FILE)
            if os.path.isfile(target_act_path):
                try:
                    with open(target_act_path, "r", encoding="utf-8") as f:
                        act_data = yaml.safe_load(f) or {}

                    for container, key, val in _find_path_entries(act_data):
                        new_p = self._resolve_imported_path(val, path_mappings)
                        if new_p:
                            container[key] = new_p

                    with open(target_act_path, "w", encoding="utf-8") as f:
                        yaml.dump(act_data, f, default_flow_style=False, sort_keys=False)
                    print(f"[BackupManager] Rewrote asset paths in {target_act_path}")
                except Exception as e:
                    print(f"[BackupManager] Error rewriting actions.yaml: {e}")

            # Rewrite paths in config.yaml and normalize YouTube/Twitch auth file paths
            target_cfg_path = os.path.join(target_dir, CONFIG_FILE)
            if os.path.isfile(target_cfg_path):
                try:
                    with open(target_cfg_path, "r", encoding="utf-8") as f:
                        cfg_data = yaml.safe_load(f) or {}

                    for container, key, val in _find_path_entries(cfg_data):
                        new_p = self._resolve_imported_path(val, path_mappings)
                        if new_p:
                            container[key] = new_p

                    if isinstance(cfg_data.get("youtube"), dict):
                        cfg_data["youtube"]["client_secret_file"] = "client_secret.json"
                        cfg_data["youtube"]["token_file"] = "token_youtube.json"
                    if isinstance(cfg_data.get("twitch"), dict) and "token_file" in cfg_data["twitch"]:
                        cfg_data["twitch"]["token_file"] = "token_twitch.json"

                    with open(target_cfg_path, "w", encoding="utf-8") as f:
                        yaml.dump(cfg_data, f, default_flow_style=False, sort_keys=False)
                    print(f"[BackupManager] Rewrote asset paths in {target_cfg_path}")
                except Exception as e:
                    print(f"[BackupManager] Error rewriting config.yaml: {e}")

            if activate_profile:
                pm = ProfileManager(base_dir=self.base_dir)
                pm.load_profile(import_profile_name)

            print(f"[BackupManager] Successfully imported backup as profile '{import_profile_name}'")
            return import_profile_name


