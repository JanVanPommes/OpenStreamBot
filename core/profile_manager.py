import os
import glob
import shutil
import yaml

PROFILE_DIR = "profiles"
CONFIG_FILE = "config.yaml"
ACTIONS_FILE = "actions.yaml"

BOT_DATA_FILES = [
    CONFIG_FILE,
    ACTIONS_FILE,
    "client_secret.json",
    "token_youtube.json",
    "token_twitch.json",
    "shorts_available.json",
    "shorts_history.json",
    "youtube_quota.json",
    "youtube_active_chat.json",
    "available_rewards.json",
    ".group_state.json",
    "variables.json",
    "elevenlabs_voices.json",
]

class ProfileManager:
    def __init__(self, profile_dir=PROFILE_DIR, base_dir="."):
        self.base_dir = os.path.abspath(base_dir)
        self.profile_dir = profile_dir if os.path.isabs(profile_dir) else os.path.join(self.base_dir, profile_dir)
        if not os.path.exists(self.profile_dir):
            os.makedirs(self.profile_dir)

    def get_profiles(self):
        """Returns a list of available profile names."""
        if not os.path.exists(self.profile_dir):
            return []
        
        profiles = []
        for entry in os.scandir(self.profile_dir):
            if entry.is_dir():
                profiles.append(entry.name)
        return sorted(profiles)

    def save_profile(self, profile_name):
        """Saves the current root config and bot data files to the specified profile folder."""
        target_dir = os.path.join(self.profile_dir, profile_name)
        if not os.path.exists(target_dir):
            os.makedirs(target_dir)

        for fname in BOT_DATA_FILES:
            src_path = os.path.join(self.base_dir, fname)
            if os.path.isfile(src_path):
                shutil.copy2(src_path, os.path.join(target_dir, fname))

        # Also save any custom configured client_secret_file / token_file from config.yaml
        cfg_path = os.path.join(self.base_dir, CONFIG_FILE)
        if os.path.isfile(cfg_path):
            try:
                with open(cfg_path, "r", encoding="utf-8") as f:
                    cfg = yaml.safe_load(f) or {}
                yt_cfg = cfg.get("youtube", {}) if isinstance(cfg.get("youtube"), dict) else {}
                tw_cfg = cfg.get("twitch", {}) if isinstance(cfg.get("twitch"), dict) else {}
                custom_auth_files = [
                    (yt_cfg.get("client_secret_file"), "client_secret.json"),
                    (yt_cfg.get("token_file"), "token_youtube.json"),
                    (tw_cfg.get("token_file"), "token_twitch.json"),
                ]
                for custom_p, canonical_name in custom_auth_files:
                    if custom_p and isinstance(custom_p, str):
                        resolved = custom_p if os.path.isabs(custom_p) else os.path.join(self.base_dir, custom_p)
                        if os.path.isfile(resolved):
                            shutil.copy2(resolved, os.path.join(target_dir, canonical_name))
            except Exception as e:
                print(f"[ProfileManager] Warning checking custom auth files: {e}")

        # Save counter_*.txt files
        for counter_file in glob.glob(os.path.join(self.base_dir, "counter_*.txt")):
            if os.path.isfile(counter_file):
                shutil.copy2(counter_file, os.path.join(target_dir, os.path.basename(counter_file)))

        print(f"[ProfileManager] Profile '{profile_name}' saved.")

    def load_profile(self, profile_name):
        """Loads a profile by copying its files to the root directory."""
        source_dir = os.path.join(self.profile_dir, profile_name)
        if not os.path.exists(source_dir):
            raise FileNotFoundError(f"Profile '{profile_name}' not found.")

        for fname in BOT_DATA_FILES:
            src_file = os.path.join(source_dir, fname)
            if os.path.isfile(src_file):
                shutil.copy2(src_file, os.path.join(self.base_dir, fname))

        for counter_file in glob.glob(os.path.join(source_dir, "counter_*.txt")):
            if os.path.isfile(counter_file):
                shutil.copy2(counter_file, os.path.join(self.base_dir, os.path.basename(counter_file)))

        # Ensure config.yaml points to standard root auth files if they exist in base_dir
        dst_cfg = os.path.join(self.base_dir, CONFIG_FILE)
        if os.path.isfile(dst_cfg):
            try:
                with open(dst_cfg, "r", encoding="utf-8") as f:
                    cfg = yaml.safe_load(f) or {}
                changed = False
                if isinstance(cfg.get("youtube"), dict):
                    if os.path.isfile(os.path.join(self.base_dir, "client_secret.json")):
                        if cfg["youtube"].get("client_secret_file") != "client_secret.json":
                            cfg["youtube"]["client_secret_file"] = "client_secret.json"
                            changed = True
                    if os.path.isfile(os.path.join(self.base_dir, "token_youtube.json")):
                        if cfg["youtube"].get("token_file") != "token_youtube.json":
                            cfg["youtube"]["token_file"] = "token_youtube.json"
                            changed = True
                if changed:
                    with open(dst_cfg, "w", encoding="utf-8") as f:
                        yaml.dump(cfg, f, default_flow_style=False, sort_keys=False)
            except Exception as e:
                print(f"[ProfileManager] Warning normalizing config auth paths: {e}")

        print(f"[ProfileManager] Profile '{profile_name}' loaded.")
        
    def create_default_profile(self):
        """Creates a 'Default' profile if no profiles exist."""
        if not self.get_profiles():
            self.save_profile("Default")

