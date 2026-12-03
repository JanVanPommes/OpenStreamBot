import os
import sys
import shutil
import subprocess

VIRTUAL_SINK_NAME = "openstreambot_audio"
VIRTUAL_SINK_DESCRIPTION = "OpenStreamBot Audio"


def _run_pactl(args, timeout=5):
    """Runs pactl with LC_ALL=C so output parsing is locale-independent."""
    env = os.environ.copy()
    env["LC_ALL"] = "C"
    return subprocess.run(
        ["pactl"] + args,
        capture_output=True,
        text=True,
        timeout=timeout,
        env=env,
    )


def is_linux_virtual_audio_supported() -> bool:
    return sys.platform.startswith("linux") and shutil.which("pactl") is not None


def get_virtual_sink_description(sink_name: str = VIRTUAL_SINK_NAME):
    """Returns the exact PulseAudio/PipeWire Description for sink_name if it exists, else None."""
    if not is_linux_virtual_audio_supported():
        return None
    try:
        res = _run_pactl(["list", "sinks"])
        if res.returncode != 0:
            return None
        in_target = False
        for line in res.stdout.splitlines():
            stripped = line.strip()
            if stripped.startswith("Sink #"):
                in_target = False
            elif stripped.startswith("Name:"):
                name = stripped.split("Name:", 1)[1].strip()
                in_target = (name == sink_name)
            elif in_target and stripped.startswith("Description:"):
                return stripped.split("Description:", 1)[1].strip()
        return None
    except Exception:
        return None


def virtual_sink_exists(sink_name: str = VIRTUAL_SINK_NAME) -> bool:
    if not is_linux_virtual_audio_supported():
        return False
    try:
        res = _run_pactl(["list", "short", "sinks"])
        if res.returncode != 0:
            return False
        for line in res.stdout.splitlines():
            parts = line.split("\t")
            if len(parts) >= 2 and parts[1].strip() == sink_name:
                return True
        return False
    except Exception:
        return False


PIPEWIRE_CONF_DIR = os.path.join(os.path.expanduser("~"), ".config", "pipewire", "pipewire.conf.d")
PIPEWIRE_CONF_FILE = os.path.join(PIPEWIRE_CONF_DIR, "99-openstreambot-audio.conf")


def _install_pipewire_persistent_sink(sink_name: str, description: str) -> bool:
    """
    Writes a PipeWire user drop-in config (~/.config/pipewire/pipewire.conf.d/99-openstreambot-audio.conf)
    so the virtual audio sink already exists at Linux login BEFORE OBS Studio launches.
    """
    if not sys.platform.startswith("linux"):
        return False
    if not (shutil.which("pw-cli") or shutil.which("pipewire")):
        return False
    try:
        os.makedirs(PIPEWIRE_CONF_DIR, exist_ok=True)
        safe_desc = (description or VIRTUAL_SINK_DESCRIPTION).strip().replace('"', "").replace("'", "")
        conf_content = (
            "# Managed by OpenStreamBot - persistent virtual audio sink for OBS Studio\n"
            "context.objects = [\n"
            "    { factory = adapter\n"
            "        args = {\n"
            "            factory.name     = support.null-audio-sink\n"
            f'            node.name        = "{sink_name}"\n'
            f'            node.description = "{safe_desc}"\n'
            "            media.class      = Audio/Sink\n"
            "            object.linger    = true\n"
            "            audio.position   = [ FL FR ]\n"
            "        }\n"
            "    }\n"
            "]\n"
        )
        # Only rewrite if changed
        if os.path.isfile(PIPEWIRE_CONF_FILE):
            with open(PIPEWIRE_CONF_FILE, "r", encoding="utf-8") as f:
                if f.read() == conf_content:
                    return True
        with open(PIPEWIRE_CONF_FILE, "w", encoding="utf-8") as f:
            f.write(conf_content)
        print(f"[AudioRouter] Persistente PipeWire-Konfiguration gespeichert: {PIPEWIRE_CONF_FILE}")
        return True
    except Exception as e:
        print(f"[AudioRouter] Hinweis: Konnte persistente PipeWire-Konfiguration nicht schreiben: {e}")
        return False


def _remove_pipewire_persistent_sink():
    try:
        if os.path.isfile(PIPEWIRE_CONF_FILE):
            os.remove(PIPEWIRE_CONF_FILE)
    except Exception:
        pass


def ensure_virtual_sink(
    sink_name: str = VIRTUAL_SINK_NAME,
    description: str = VIRTUAL_SINK_DESCRIPTION,
):
    """
    Ensures a dedicated PipeWire/PulseAudio virtual sink exists on Linux.
    Also installs a persistent PipeWire drop-in config so the sink exists at boot BEFORE OBS starts.
    Returns (success: bool, device_description_or_error: str).
    Idempotent: if the sink already exists, it is reused so OBS does not lose its source.
    """
    if not sys.platform.startswith("linux"):
        return (
            False,
            "Automatisches virtuelles Audiogerät wird nur unter Linux (PipeWire/PulseAudio) unterstützt. "
            "Unter Windows bitte z.B. VB-Cable installieren und als globales Ausgabegerät auswählen.",
        )
    if shutil.which("pactl") is None:
        return False, "pactl wurde nicht gefunden (PipeWire-Pulse oder PulseAudio erforderlich)."

    safe_desc = (description or VIRTUAL_SINK_DESCRIPTION).strip().replace('"', "").replace("'", "")
    if not safe_desc:
        safe_desc = VIRTUAL_SINK_DESCRIPTION

    # Persist for future boots so OBS sees the device immediately even if started before OpenStreamBot
    _install_pipewire_persistent_sink(sink_name, safe_desc)

    if virtual_sink_exists(sink_name):
        actual_desc = get_virtual_sink_description(sink_name) or safe_desc
        return True, actual_desc

    try:
        res = _run_pactl([
            "load-module",
            "module-null-sink",
            f"sink_name={sink_name}",
            f'sink_properties=device.description="{safe_desc}"',
        ])
        if res.returncode != 0:
            # Fallback without spaces in description for older PulseAudio versions
            fallback_desc = safe_desc.replace(" ", "_")
            res = _run_pactl([
                "load-module",
                "module-null-sink",
                f"sink_name={sink_name}",
                f"sink_properties=device.description={fallback_desc}",
            ])
        if res.returncode == 0:
            actual_desc = get_virtual_sink_description(sink_name) or safe_desc
            print(f"[AudioRouter] Virtuelles Audiogerät bereit: '{actual_desc}' (sink: {sink_name})")
            return True, actual_desc
        err = (res.stderr or res.stdout or "Unbekannter pactl-Fehler").strip()
        return False, f"Fehler beim Erstellen des virtuellen Audiogeräts: {err}"
    except Exception as e:
        return False, f"Fehler beim Erstellen des virtuellen Audiogeräts: {e}"


def remove_virtual_sink(sink_name: str = VIRTUAL_SINK_NAME) -> bool:
    """Unloads the module-null-sink matching sink_name and removes persistent PipeWire config."""
    _remove_pipewire_persistent_sink()
    if not is_linux_virtual_audio_supported():
        return False
    try:
        res = _run_pactl(["list", "short", "modules"])
        if res.returncode != 0:
            return False
        unloaded = False
        for line in res.stdout.splitlines():
            parts = line.split("\t")
            if len(parts) >= 3 and "module-null-sink" in parts[1] and f"sink_name={sink_name}" in parts[2]:
                mod_id = parts[0].strip()
                u_res = _run_pactl(["unload-module", mod_id])
                if u_res.returncode == 0:
                    unloaded = True
        return unloaded
    except Exception:
        return False


def match_sdl_audio_device(target_name: str, available_devices) -> str:
    """
    Matches a configured device name against SDL2's audio device list.
    Handles exact matches, case-insensitive matches, and PipeWire/PulseAudio description variations.
    """
    if not target_name or not available_devices:
        return target_name
    if target_name in available_devices:
        return target_name
    target_lower = target_name.strip().lower()
    target_norm = target_lower.replace("_", " ")
    for dev in available_devices:
        d_low = dev.strip().lower()
        if d_low == target_lower or d_low.replace("_", " ") == target_norm:
            return dev
    for dev in available_devices:
        d_norm = dev.strip().lower().replace("_", " ")
        if target_norm in d_norm or d_norm in target_norm:
            return dev
    return target_name
