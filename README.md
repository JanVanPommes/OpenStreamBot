# OpenStreamBot

**Version:** 0.7 (Stable)  
**Author:** JanVanPommes  
**A Multi-Platform Stream Bot for Twitch & YouTube**

OpenStreamBot is a powerful, open-source automation bot for streamers that integrates Twitch and YouTube, controls OBS Studio, syncs across multiple machines via Cloud/NAS, and provides a multi-queue action system with global variables, dedicated virtual audio routing, overlays, and hardware stream deck support.

---

## 🎯 Key Features (v0.7)

- **☁️ Multi-Instance Cloud & NAS Auto-Sync**:
  - Automatically synchronize settings, actions, variables, tokens, sounds, scripts, and full music playlists across Linux and Windows via **Google Drive API v3**, **Local/NAS Sync Folder** (SMB/NFS, Synology Drive, Nextcloud, OneDrive), or **Direct WebDAV**.
  - 2-phase resumable chunked sync with automatic Cross-OS path rewriting, Audio Device Mapping, and optional vault encryption.
- **⚡ Multi-Queue Action Architecture & Automation**:
  - Assign actions to dedicated execution queues (`Default`, `TTS`, `Overlays`, `SoundFX`, or `Parallel`).
  - Automate queues directly via the **`queue_control`** sub-action (`start`, `pause`, `stop`, `clear`, `toggle`, `set_delay`, optional duration timer) with live pause status & countdowns in both the Launcher and Web Dashboard.
- **🌐 Global & User Variables + Conditional Logic (Streamer.bot Style)**:
  - Persistent (`variables.json`) and Session (RAM) variables with global and per-user scopes, legacy `counter_*.txt` compatibility, live Variable Manager UI, and `%var%` / `%global.var%` / `%userglobal.var%` templating.
  - Sub-actions for **`global_set`**, **`global_get`**, and **`logic_if`** branching (`==`, `!=`, `>`, `<`, `>=`, `<=`, `contains`, `starts_with`, `ends_with`).
- **🔊 Dedicated Virtual Bot Audio Device & Auto-Ducking**:
  - Native Linux PipeWire/PulseAudio virtual sink (`OpenStreamBot Audio`) with persistent autostart configuration before OBS launches, plus **Global Output Device Override** (also compatible with VB-Cable on Windows) and live config reload.
  - Configurable **Parallel-Queue Auto-Ducking** (-10% to -95%) for playlists and overlapping SFX/TTS, plus YouTube Shorts auto-ducking.
- **💜 Advanced Twitch Integration (EventSub)**:
  - Modern **Twitch EventSub WebSocket** support for Channel Point Redemptions, Stream Start/End, New Followers, Bits/Cheers (with `min_bits` threshold), Subscriptions, Raids, Watch Streaks, First Words, and Chat Commands.
  - **Shared Chat Channel Logos** in the Web Dashboard & Raw Chat, **Channel Point Reward Icons** with built-in **3-Size PNG Converter** (`28×28`, `56×56`, `112×112`), dynamic reward enable/disable sub-actions, and animated/gigantified emotes.
- **🔴 YouTube Live Chat & Events**:
  - Trigger actions on YouTube Chat Messages, YouTube First Words, New Memberships, Member Milestones, and Super Chats.
  - Play random YouTube Shorts in an OBS Browser Source overlay with seamless reconnection and automatic playlist ducking.
- **🗣️ ElevenLabs Text-to-Speech (V2 / V2.5 / V3 / V4)**:
  - Built-in **"My Voices"** manager to fetch personal/cloned/saved voices, assign model versions (**Multilingual v2**, **Flash v2.5**, **Turbo v2.5**, **Eleven v3**, **Eleven v4** with inline `[audio tag]` support), and pick active voices via dropdown in actions.
- **🎥 OBS Studio Integration**:
  - Control OBS WebSocket 5.x with automatic non-blocking reconnect: Switch scenes, toggle **Source Visibility** (with `(Aktuelle Szene)`, nested groups, and auto-revert timer), change audio filters, and capture screenshots.
- **💻 Cross-Platform C# Script Execution**:
  - Run `.cs`, `.csx`, `.csproj`, `.exe`, or inline C# code on Windows and Linux via `.NET SDK` or Windows `csc.exe` with SHA-256 caching and `SetVar:` / `SetGlobalVar:` / `SetUserVar:` variable return.
- **📦 Full Backup & Migration System**:
  - Export complete bot profiles into `.osbbackup` ZIP archives including all local audio, scripts, variables, tokens, and assets with automatic Cross-OS path rewriting on import.
- **🎮 Stream Deck & OpenDeck Support**:
  - Native `.sdPlugin` for Elgato Stream Deck and OpenDeck controllers to trigger actions by name with physical buttons.
- **🔄 Modern GUI Launcher & 2-Tier Release Channels**:
  - Structured card-based settings UI, flicker-free Action Editor, and configurable **Stable** (2-digit, e.g. `v0.7`) vs. **Unstable** (3-digit) update notifications.

---

## 📋 Requirements

- **Python 3.10+** (recommended: 3.12)
- **OBS Studio** (optional, for OBS features)
- **OBS WebSocket Plugin** (built into OBS 28+)
- **Operating System**: Linux, macOS, or Windows

---

## 🚀 Installation & Setup

### 📦 Windows Setup (Installer / Direct)

1. Download `OpenStreamBot_Setup.exe` from [Releases](https://github.com/JanVanPommes/OpenStreamBot/releases).
2. Run the setup wizard and start **OpenStreamBot** from your Start Menu or Desktop shortcut.

### 🛠️ Manual Installation (Linux / macOS / Windows)

```bash
# Clone the repository
git clone https://github.com/JanVanPommes/OpenStreamBot.git
cd OpenStreamBot

# Create and activate virtual environment
python3 -m venv venv
source venv/bin/activate  # On Windows: venv\Scripts\activate

# Install dependencies
pip install -r requirements.txt

# Start the Launcher GUI
python launcher.py
```

---

## 🔐 Account Connection

### Twitch Setup
1. Go to **Accounts** → Click **"Login with Twitch"**.
2. Follow the web authorization to grant bot permissions for chat, channel points, followers, bits, subscriptions, clips, and moderation commands.
   *(Upgrading from v0.6.3 or earlier? Re-authenticate once to grant the new EventSub scopes.)*

### YouTube Setup (Optional)
1. Create a Google Cloud project and enable **YouTube Data API v3** (see [YOUTUBE_SETUP_EN.md](YOUTUBE_SETUP_EN.md)).
2. Download `client_secret.json` into the OpenStreamBot folder.
3. In **Accounts** → Click **"Login with Google"**.

---

## 📝 Creating Actions & Queues

1. Open the **Actions Editor** tab in the Launcher.
2. Click **"+ New Action"** and select an Execution Queue (e.g. `Default`, `TTS`, `SoundFX`, or `Parallel`).
3. Add **Triggers** (e.g. `twitch_command`, `twitch_redemption`, `twitch_follow`, `twitch_bits`, `obs_scene`, `timer`).
4. Add **Sub-Actions** (e.g. `play_sound`, `elevenlabs_tts`, `obs_set_source_visibility`, `global_set`, `logic_if`, `queue_control`, `execute_csharp`).
5. Open **`⚙ Queues`** to configure delays or pause queues, or **`🌐 Variablen`** to inspect and edit global/user variables live.
6. Click **"Save Actions"**.

---

## 🌐 Web Dashboard, Raw Chat & Overlays

Once the bot is running, the built-in web server provides:

- **Web Dashboard (OBS Browser Dock / Control Chat)**:
  ```
  http://localhost:8000/interface/dashboard.html
  ```
  Unified Twitch + YouTube live chat with Shared Chat channel logos, badges, animated/gigantified emotes, queue pause countdown badge, and chat input.
- **Standalone Raw Chat (Header-/Footer-Free, OBS Overlay)**:
  ```
  http://localhost:8000/interface/raw_chat.html
  http://localhost:8000/interface/raw_chat.html?bg=transparent
  ```
  Font size is live-controlled directly from the Launcher settings (or overridden via `?fontSize=20`).
- **YouTube Shorts Overlay (OBS Browser Source)**:
  ```
  http://localhost:8000/interface/yt_overlay.html
  ```

---

## 📄 License

Distributed under the [MIT License](LICENSE).
