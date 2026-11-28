import aiohttp
import os
import sys
import json
import yaml
import tempfile
import logging

logger = logging.getLogger("ElevenLabsTTS")

if getattr(sys, 'frozen', False):
    exe_dir = os.path.dirname(os.path.abspath(sys.executable))
    if os.path.basename(exe_dir).lower() == "bot_internal":
        BASE_DIR = os.path.dirname(exe_dir)
    else:
        BASE_DIR = exe_dir
else:
    BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

VOICES_CONFIG_FILE = os.path.join(BASE_DIR, "elevenlabs_voices.json")

# Built-in fallback model versions (V2, V2.5, V3, V4)
ELEVENLABS_MODELS = [
    {"model_id": "eleven_multilingual_v2", "name": "Eleven Multilingual v2 (Standard)"},
    {"model_id": "eleven_flash_v2_5", "name": "Eleven Flash v2.5 (Ultra-Low Latency)"},
    {"model_id": "eleven_turbo_v2_5", "name": "Eleven Turbo v2.5"},
    {"model_id": "eleven_v3", "name": "Eleven v3 (Expressive)"},
    {"model_id": "eleven_v4", "name": "Eleven v4 (Latest Flagship)"},
    {"model_id": "eleven_flash_v2", "name": "Eleven Flash v2"},
    {"model_id": "eleven_turbo_v2", "name": "Eleven Turbo v2"},
]


def load_saved_voices_config() -> dict:
    """Loads persisted voice activation & model assignments from elevenlabs_voices.json or config.yaml."""
    if os.path.isfile(VOICES_CONFIG_FILE):
        try:
            with open(VOICES_CONFIG_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    return data
        except Exception as e:
            print(f"[ElevenLabs] Error loading {VOICES_CONFIG_FILE}: {e}")

    cfg_path = os.path.join(BASE_DIR, "config.yaml")
    if os.path.isfile(cfg_path):
        try:
            with open(cfg_path, "r", encoding="utf-8") as f:
                cfg = yaml.safe_load(f) or {}
            el = cfg.get("elevenlabs", {})
            if isinstance(el.get("voices_config"), dict):
                return el["voices_config"]
        except Exception:
            pass
    return {"voices": {}, "models": ELEVENLABS_MODELS, "include_premade": False}


def save_voices_config(data: dict):
    """Persists voice activation & model assignments to elevenlabs_voices.json."""
    try:
        with open(VOICES_CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
    except Exception as e:
        print(f"[ElevenLabs] Error saving {VOICES_CONFIG_FILE}: {e}")


def get_active_voices() -> list:
    """Returns a list of activated voices [{'voice_id', 'name', 'model_id', 'category'}] for the Action Editor dropdown."""
    data = load_saved_voices_config()
    voices_map = data.get("voices", {})
    active = []
    if isinstance(voices_map, dict):
        for vid, vinfo in voices_map.items():
            if isinstance(vinfo, dict) and vinfo.get("enabled", False):
                active.append({
                    "voice_id": vid,
                    "name": vinfo.get("name", vid),
                    "model_id": vinfo.get("model_id", "eleven_multilingual_v2"),
                    "category": vinfo.get("category", "custom")
                })
    active.sort(key=lambda x: x["name"].lower())
    return active


def resolve_voice_model(voice_id: str, explicit_model_id: str = None) -> str:
    """
    Always prioritizes the current model_id configured for voice_id in elevenlabs_voices.json
    so changing a voice's version in the ElevenLabs tab immediately applies to all Actions!
    Falls back to explicit_model_id or eleven_multilingual_v2 if the voice is not in elevenlabs_voices.json.
    """
    data = load_saved_voices_config()
    vinfo = data.get("voices", {}).get(voice_id, {})
    if isinstance(vinfo, dict) and vinfo.get("model_id"):
        return vinfo["model_id"].strip()
    if explicit_model_id and explicit_model_id.strip():
        return explicit_model_id.strip()
    return "eleven_multilingual_v2"


class ElevenLabsTTS:
    def __init__(self, api_key, max_chars=200):
        self.api_key = api_key
        self.max_chars = max_chars
        self.base_url = "https://api.elevenlabs.io/v1"
        self.headers = {
            "Accept": "audio/mpeg",
            "Content-Type": "application/json",
            "xi-api-key": self.api_key
        }

    async def generate_tts(self, text, voice_id="21m00Tcm4TlvDq8ikWAM", model_id=None):
        if not self.api_key:
            print("[ElevenLabs] Error: No API key provided.")
            return None

        if not voice_id:
            voice_id = "21m00Tcm4TlvDq8ikWAM"

        resolved_model = resolve_voice_model(voice_id, model_id)
        print(f"[ElevenLabs] Nutze Modell '{resolved_model}' für Voice '{voice_id}'")

        # Enforce max chars
        if len(text) > self.max_chars:
            print(f"[ElevenLabs] Warning: Text length ({len(text)}) exceeds max_chars ({self.max_chars}). Truncating.")
            text = text[:self.max_chars]

        url = f"{self.base_url}/text-to-speech/{voice_id}"

        data = {
            "text": text,
            "model_id": resolved_model,
        }
        # Only pass legacy v2 voice_settings on v2/v2.5 models so v3/v4 retain full natural emotional expressiveness & audio tag performance
        if not resolved_model.startswith(("eleven_v3", "eleven_v4")):
            data["voice_settings"] = {
                "stability": 0.5,
                "similarity_boost": 0.75
            }

        try:
            async with aiohttp.ClientSession() as session:
                async with session.post(url, json=data, headers=self.headers) as response:
                    if response.status == 200:
                        content = await response.read()

                        # Save to temp file
                        fd, path = tempfile.mkstemp(suffix=".mp3")
                        with os.fdopen(fd, 'wb') as f:
                            f.write(content)

                        return path
                    else:
                        err = await response.text()
                        try:
                            err_json = json.loads(err)
                            detail = err_json.get('detail', {})
                            if isinstance(detail, dict):
                                msg = detail.get('message', err)
                            else:
                                msg = str(detail)
                            print(f"[ElevenLabs] API Fehler ({response.status}, model={resolved_model}): {msg}")
                        except Exception:
                            print(f"[ElevenLabs] API Fehler ({response.status}, model={resolved_model}): {err}")
                        return None
        except Exception as e:
            print(f"[ElevenLabs] Request failed: {e}")
            return None

    async def fetch_voices(self, include_premade=False):
        """
        Fetches available voices from the user's ElevenLabs account.
        By default (include_premade=False), filters out default premade voices so only the user's
        own/cloned/generated/saved library voices are returned (falls back to all if account has no custom voices yet).
        """
        if not self.api_key:
            return []

        url = f"{self.base_url}/voices"
        headers = {"xi-api-key": self.api_key}

        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(url, headers=headers) as response:
                    if response.status == 200:
                        data = await response.json()
                        all_voices = []
                        my_voices = []
                        for v in data.get('voices', []):
                            cat = (v.get('category') or 'custom').lower()
                            item = {
                                'voice_id': v.get('voice_id'),
                                'name': v.get('name', 'Unbenannt'),
                                'category': cat
                            }
                            all_voices.append(item)
                            if cat != 'premade':
                                my_voices.append(item)

                        if include_premade:
                            return all_voices
                        # Return only user's own voices (or all if user has 0 non-premade voices)
                        return my_voices if my_voices else all_voices
                    else:
                        print(f"[ElevenLabs] Fetch Voices Error: {response.status}")
                        return []
        except Exception as e:
            print(f"[ElevenLabs] Fetching voices failed: {e}")
            return []

    async def fetch_models(self):
        """Fetches available TTS models from ElevenLabs API, merged with known v2/v2.5/v3/v4 models."""
        models_by_id = {m["model_id"]: m for m in ELEVENLABS_MODELS}
        if not self.api_key:
            return list(models_by_id.values())

        url = f"{self.base_url}/models"
        headers = {"xi-api-key": self.api_key}
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(url, headers=headers) as response:
                    if response.status == 200:
                        data = await response.json()
                        if isinstance(data, list):
                            for m in data:
                                if not isinstance(m, dict):
                                    continue
                                if not m.get("can_do_text_to_speech", True):
                                    continue
                                mid = m.get("model_id")
                                mname = m.get("name") or mid
                                if mid:
                                    models_by_id[mid] = {"model_id": mid, "name": f"{mname} ({mid})"}
        except Exception as e:
            print(f"[ElevenLabs] Fetch Models fallback notice: {e}")

        return list(models_by_id.values())
