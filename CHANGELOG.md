# Changelog

## [0.7] - 2026-12-20 (Stable)
*First Stable release under the 2-tier release policy — consolidates all features, architectural upgrades, and stability fixes developed across `v0.6.4` – `v0.6.8.1` since `v0.6.3`.*

### ⚠️ Upgrade Notes (from v0.6.3 or earlier)
- **Twitch OAuth Scopes**: New scopes (`moderator:read:followers`, `bits:read`, `channel:read:subscriptions`) were added for EventSub triggers. To use the new Follower, Bits/Cheer, and Subscription triggers, please re-authenticate Twitch once in the Launcher under **Accounts**.

### Added
- **Multi-Instance Cloud & Private NAS Auto-Sync (`core/sync_manager.py`)**:
  - Automatic 100% synchronization across multiple OpenStreamBot instances (e.g., Linux ↔ Windows) via **Google Drive API v3 (OAuth2)**, **Local Sync Folder** (Google Drive Desktop, SMB/NFS NAS mount, Synology Drive, Nextcloud, OneDrive), or **Direct WebDAV NAS**.
  - **2-Phase Resumable Streaming Sync**: Phase 1 instantly syncs lightweight bot data (`actions.yaml`, `config.yaml`, `variables.json`, `elevenlabs_voices.json`, OAuth tokens, Shorts cache, counters); Phase 2 streams Sound Alerts, C# scripts, and Music Playlist folders in 8 MB resumable chunks with size/mtime deduplication and live progress.
  - Automatic **Cross-OS Path Rewriting**, a **Cross-OS Audio Device Mapping** dialog, optional PBKDF2/SHA-256 vault encryption, and a 1-click Google Drive API activation assistant.
- **Global Variables & Conditional Logic Engine (`core/variable_manager.py`, `core/action_engine.py`, `interface/gui_actions.py`)**:
  - Streamer.bot-style Global & User-scoped variables supporting **Persistent** (`variables.json`) and **Session** (RAM) storage, with automatic two-way compatibility for legacy `counter_*.txt` files.
  - New Sub-Actions: **🌐 Globale Variable setzen (`global_set`)**, **📥 Globale Variable lesen (`global_get`)**, and **🔀 Bedingung (`logic_if`)** (`==`, `!=`, `>`, `<`, `>=`, `<=`, `contains`, `starts_with`, `ends_with` with `continue`, `trigger_action`, `chat`, or `break` branches).
  - Live **🌐 Variablen** manager dialog in the Action Editor and `%name%` / `%global.name%` / `%userglobal.name%` template substitution across all sub-actions.
- **Dedicated Virtual Bot Audio Device, Global Output Override & Parallel Auto-Ducking (`core/audio_router.py`, `core/action_engine.py`, `launcher.py`)**:
  - Native Linux PipeWire/PulseAudio virtual sink management (`OpenStreamBot Audio`) with persistent PipeWire autostart config (`~/.config/pipewire/pipewire.conf.d/99-openstreambot-audio.conf`) so the virtual device exists before OBS starts.
  - Redesigned **🔊 Audio, Virtuelles Bot-Gerät & OBS-Routing** Launcher settings card with 1-click sink creation/check, **Global Output Device Override** (supports virtual sink or VB-Cable on Windows), and live reload (`reload_audio_config`) without restarting the bot.
  - Configurable **Parallel-Queue Auto-Ducking** (-10 % to -95 % slider, `audio.parallel_ducking_reduction_percent`) for running Playlists and overlapping Sounds/TTS.
- **Action Queue Automation & Live Pause Status (`core/action_engine.py`, `interface/gui_actions.py`, `launcher.py`, `interface/dashboard.html`)**:
  - New **`queue_control`** sub-action (`start`, `pause`, `stop`, `clear`, `toggle`, `set_delay`) targeting individual queues or All Queues, with optional auto-revert duration timer and inferred countdown detection for multi-step pause actions.
  - Live paused queue indicators and countdown timers in both the Launcher Control Center (`⚡ Action Queue Status`) and the Web Dashboard header (`⏸ Queue Pausiert`).
- **Standalone Raw Chat Output & Live Font Size Control (`interface/raw_chat.html`, `interface/app.js`, `launcher.py`, `main.py`)**:
  - Header- and footer-free Raw Chat page (`http://localhost:8000/interface/raw_chat.html`) with optional `?bg=transparent` and `?fontSize=<px>` parameters for OBS Browser Sources.
  - Bot-controlled Font Size slider (10–60 px, `raw_chat.font_size`) synced live to all open Raw Chat windows via WebSocket (`RawChatSettings`), plus a quick-open button in the Control Center.
- **ElevenLabs "My Voices" Manager & V2 / V2.5 / V3 / V4 Models (`platforms/elevenlabs_tts.py`, `launcher.py`, `interface/gui_actions.py`)**:
  - Fetch personal/cloned/saved ElevenLabs voices, toggle active voices, and assign model versions (**Multilingual v2**, **Flash v2.5**, **Turbo v2.5**, **Eleven v3**, **Eleven v4** with inline `[audio tag]` support).
  - Replaced manual Voice ID entry in the `elevenlabs_tts` sub-action with an **Active Voices Dropdown** resolving each voice's configured model dynamically.
- **Twitch EventSub Migration, 4 New Triggers, Shared Chat Logos & Reward Icons (`platforms/twitch_bot.py`, `interface/gui_rewards.py`, `interface/app.js`)**:
  - Migrated Twitch Channel Point redemptions from deprecated PubSub to **Twitch EventSub WebSocket** (with PubSub fallback).
  - Added 4 new Twitch EventSub triggers: **`twitch_stream_start`**, **`twitch_stream_end`**, **`twitch_follow`** (`!testfollow`), and **`twitch_bits`** (with configurable `min_bits` threshold, EventSub + IRC fallback, `!testbits`).
  - Automatic Twitch Helix broadcaster avatar resolution for **Shared Chat Channel Logos** in the Web Dashboard & Raw Chat (purple home ring / teal guest ring).
  - Live Channel Point **Reward Icons** in the Launcher Rewards tab plus a built-in **3-Size PNG Converter** (`28×28`, `56×56`, `112×112`) in the Create/Edit dialog.
- **OBS Source Visibility Sub-Action & Auto-Reconnect (`platforms/obs_controller.py`, `core/action_engine.py`, `interface/gui_actions.py`)**:
  - Added **👁️ OBS Quelle aktivieren/deaktivieren (`obs_set_source_visibility`)** with Show/Hide/Toggle, `(Aktuelle Szene)` auto-detection, nested OBS group support, live scene/source fetch, and optional auto-revert duration timer.
  - Automatic non-blocking OBS WebSocket reconnect (every 3s) for `ReqClient` and `EventClient` when OBS closes or restarts.
- **Cross-Platform C# Script Runner (`core/csharp_runner.py`)**:
  - Full Windows & Linux C# script execution (`.cs`, `.csx`, inline code) via `.NET SDK` (`dotnet build`) or built-in Windows Framework `csc.exe`, with automatic top-level statement wrapping, SHA-256 binary caching (`.csharp_cache/`), and `SetVar:` / `SetGlobalVar:` / `SetUserVar:` capture.

### Fixed
- **Audio Engine & Playback Reliability**: Fixed playlists being killed by actions using a different audio device (thread-safe mixer lock & reserved playlist `Channel(0)`), fixed YouTube Shorts auto-ducking & volume restoration, fixed `stop_sounds` immediately aborting waiting sounds/TTS so subsequent sub-actions don't fire late, and fixed audio mixer initialization & SFX garbage collection.
- **Queue Stability & Multi-Action Triggers**: Fixed `random_action_group` sequential execution, fixed queue worker crashes (`task_done() called too many times`), prevented pause race conditions & `queue_control` deadlocks, connected `QueueManagerDialog` via WebSocket, and allowed multiple actions to fire on the same trigger.
- **Twitch First Messages & EventServer Stability**: Moved `twitch_first_message` detection synchronously before awaits, added 6-hour persistent `user-id` tracking (`.twitch_seen_users.json`), echo filtering, automatic reset on stream start, optional `ignore_shared_chat` filtering, 2s HTTP/WebSocket timeouts, dead-client pruning, and `KeyError`-safe unregister.
- **Cloud Sync & Backups**: Prevented Cloud Sync self-pull from overwriting local playlist folders, dispatched Cloud Sync reloads thread-safely onto the asyncio loop, and preserved all auth tokens, caches, variables, and ElevenLabs voice configs in profiles & `.osbbackup` archives.
- **Web Server, Overlay & Build Packaging**: Upgraded `SimpleWebServer` to `ThreadingTCPServer`, replaced full-page reloads in `yt_overlay.html` with seamless WebSocket reconnection, updated `build.py` to bundle all v0.7 modules/hidden imports for Windows releases, and updated `parse_version_info` to compare 4-part hotfix versions cleanly.

---

## [0.6.8.1] - 2026-12-03 (Unstable)
### Fixed
- **Persistent PipeWire Virtual Audio Device (`core/audio_router.py`)**: Automatically writes `~/.config/pipewire/pipewire.conf.d/99-openstreambot-audio.conf` so the virtual bot audio sink exists at Linux login **before** OBS starts, ensuring OBS immediately detects incoming bot audio regardless of launch order.
- **Automatic OBS WebSocket Reconnect (`platforms/obs_controller.py`, `main.py`)**: Detects closed/restarted OBS WebSocket connections in `EventClient` and reconnects `ReqClient` + `EventClient` automatically every 3 seconds (non-blocking) so scene-change triggers keep working after restarting OBS.
- **Aborted Sound/TTS Actions (`core/action_engine.py`)**: Triggering `stop_sounds` now immediately wakes and aborts waiting `play_sound` / `elevenlabs_tts` actions so subsequent sub-actions (such as starting a playlist or timers) no longer fire minutes later.
- **WebSocket Client Unregister `KeyError` (`core/event_server.py`)**: Switched `self.clients.remove()` to `self.clients.discard()` in `EventServer.unregister` to prevent tracebacks when short-lived clients disconnect during a broadcast.

## [0.6.8] - 2026-12-02 (Unstable)
### Added
- **Dedicated Virtual Bot Audio Device & Global Audio Output Override (`core/audio_router.py`, `launcher.py`, `core/action_engine.py`)**:
  - Added native Linux PipeWire/PulseAudio virtual sink management (`pactl load-module module-null-sink`) so OpenStreamBot can create and reuse its own persistent virtual audio device (default: `OpenStreamBot Audio`) for reliable, isolated OBS Audio Output Capture without hardware/sink switching glitches.
  - Added a redesigned **🔊 Audio, Virtuelles Bot-Gerät & OBS-Routing** settings card in the Launcher with 1-click virtual device creation/check, customizable device name, device list refresh, and a **Global Output Device Override** dropdown (`(Pro Action / Kein Override)`, `Virtuelles Bot-Gerät nutzen`, or any local/virtual device such as VB-Cable on Windows).
  - Saving audio settings in the Launcher now live-reloads the running bot's audio configuration via WebSocket (`reload_audio_config`) without requiring a restart.
- **Configurable Parallel-Queue Auto-Ducking (`core/action_engine.py`, `launcher.py`)**:
  - Added automatic volume ducking for running **Playlists** and **Sounds/TTS** in the `Parallel` queue whenever another sound or TTS plays concurrently, with automatic volume restoration once overlapping sounds finish.
  - Added a configurable **Ducking-Absenkung** slider (**-10 % to -95 %** in 5% steps, persisted as `audio.parallel_ducking_reduction_percent` in `config.yaml`) and enable/disable toggle in the Launcher Audio settings.

### Fixed
- **Playlist Interrupted by Other Actions (`core/action_engine.py`)**:
  - Fixed a bug where triggering a `play_sound` or `elevenlabs_tts` action configured with a different audio device called `pygame.mixer.quit()`, immediately terminating the currently playing playlist track.
  - Added thread-safe mixer locking (`threading.Lock`), a dedicated reserved playlist channel (`Channel(0)`), isolated `stop_playlist` fadeout and `stop_sounds` SFX-only stopping, and consecutive-error protection in `run_playlist`.
- **YouTube Shorts Auto-Ducking Reliability (`core/action_engine.py`)**:
  - Switched playlist and parallel sound ducking to apply effective volume directly on active `Sound` objects (`set_volume`) alongside dedicated channel management, ensuring YouTube Shorts immediately duck the playlist to 5% and cleanly restore the original volume without mutating `vol_playlist`.
- **Delayed / Missed Twitch First Messages (`platforms/twitch_bot.py`, `core/event_server.py`, `core/action_engine.py`)**:
  - Moved `twitch_first_message` detection synchronously **before** any `await` in `TwitchBot.event_message` so First Messages fire immediately without waiting on Twitch Helix room-info lookups or WebSocket client sends.
  - Added a 2-second HTTP timeout + 60-second negative cache to `_resolve_room_info` and a 2-second per-client send timeout with automatic dead-client pruning in `EventServer.broadcast`.
  - Fixed bot echo messages (`message.echo`) triggering First Message events, switched user tracking to stable Twitch `user-id` with 6-hour session persistence (`.twitch_seen_users.json`) to prevent late duplicate triggers after mid-stream restarts, added automatic reset on `twitch_stream_start`, and exposed `is_shared` + `is_first_ever` (`first-msg=1`) with optional `ignore_shared_chat` trigger filtering.
- **Cloud Sync Self-Pull Overwriting Playlist Folders & Thread-Safe Reload (`core/sync_manager.py`, `core/action_engine.py`)**:
  - Fixed an issue where a failed or slow Phase-2 Cloud Sync media upload caused the same machine's Auto-Pull to pull its own incomplete revision back and overwrite local playlist folders with non-existent `assets/media/...` paths.
  - Persisted `last_synced_revision` immediately on Phase-1 manifest checkpoint, skipped Auto-Pull for revisions created by the same `instance_name`, preserved existing valid local paths during `pull_sync` if the target `assets/media/...` path does not exist locally, and dispatched `_on_cloud_sync_pulled` thread-safely onto the asyncio event loop.

## [0.6.7] - 2026-11-30 (Unstable)
### Added
- **Standalone Raw Chat Output (`interface/raw_chat.html`)**:
  - Added a dedicated, header- and footer-free raw chat page (`http://localhost:8000/interface/raw_chat.html`) alongside the existing Web Dashboard (`interface/dashboard.html`), displaying both Twitch and YouTube chats (including emotes, badges, user colors, Shared Chat channel logos, `FIRST` badges, and system events).
  - Supports optional `?bg=transparent` for transparent OBS Browser Source overlays and `?fontSize=<px>` for per-source font size overrides.
- **Bot-Controlled Raw Chat Font Size with Live Updates (`launcher.py`, `main.py`, `interface/app.js`)**:
  - Added a **💬 Roh-Chat Ausgabe (ohne Kopf-/Fußzeile)** card in the Launcher **Configuration** tab with a **Font Size slider (10–60 px)** persisted under `raw_chat.font_size` in `config.yaml`, plus copyable URL and 1-click open controls.
  - Added an **Open Roh-Chat** button directly next to **Open Web Dashboard** in the Launcher **Control Center**.
  - Added WebSocket `RawChatSettings` synchronization (`get_raw_chat_settings`) and a live `config.yaml` watcher in `main.py` so font size changes apply immediately in all open Raw Chat windows and OBS Browser Sources without reloading or restarting the bot.

## [0.6.6] - 2026-11-28 (Unstable)
### Added
- **Multi-Instance Cloud & Private NAS Auto-Sync (`core/sync_manager.py`)**:
  - Automatic 100% synchronization across multiple OpenStreamBot instances (e.g., Linux ↔ Windows) via **Google Drive API v3 (OAuth2)**, **Local Sync Folder** (Google Drive Desktop, SMB/NFS NAS mount, Synology Drive, Nextcloud, OneDrive), or **Direct WebDAV NAS**.
  - **2-Phase Resumable Streaming Sync**: Phase 1 instantly syncs and checkpoints lightweight bot data (`actions.yaml`, `config.yaml`, `variables.json`, `elevenlabs_voices.json`, OAuth tokens, Shorts cache, counters), while Phase 2 streams all Sound Alerts, C# scripts, and full Music Playlist folders in 8 MB resumable chunks with remote size/mtime deduplication and live per-file progress in the Launcher.
  - **Cross-OS Path Rewriting & Audio Device Mapping**: Automatically converts media & playlist folder paths between Linux and Windows and provides a dedicated **Cross-OS Audio Device Mapping** dialog in the Launcher.
  - Optional PBKDF2/SHA-256 authenticated vault encryption for sensitive credentials and 1-click Google Drive API activation assistant.
- **Global Variables System – Streamer.bot Style (`core/variable_manager.py`)**:
  - Full Global & User-scoped variable engine supporting **Persistent** (`variables.json`) and **Session** (RAM) variables with automatic two-way compatibility for legacy `counter_*.txt` files.
  - New Sub-Actions: **🌐 Globale Variable setzen (`global_set`)** (`set`, `increment`, `decrement`, `multiply`, `divide`, `append`, `reset`, `delete`), **📥 Globale Variable lesen (`global_get`)**, and **🔀 Bedingung (`logic_if`)** (`==`, `!=`, `>`, `<`, `>=`, `<=`, `contains`, `starts_with`, `ends_with` with `continue`, `trigger_action`, `chat`, or `break` branches).
  - Dedicated **🌐 Variablen** live manager dialog in the Action Editor and automatic `%name%` / `%global.name%` / `%userglobal.name%` template replacement across all sub-actions.
- **ElevenLabs "My Voices" Manager, V2/V2.5/V3/V4 Models & Action Dropdown (`platforms/elevenlabs_tts.py`)**:
  - Redesigned the **ElevenLabs** tab in the Launcher to fetch your personal/cloned/saved account voices, toggle individual voices active/inactive, and assign model versions (**Eleven Multilingual v2**, **Flash v2.5**, **Turbo v2.5**, **Eleven v3**, **Eleven v4** with full inline `[audio tag]` & sound performance support).
  - Replaced manual Voice ID text entry in the **ElevenLabs TTS** sub-action with an intuitive **Active Voices Dropdown**, dynamically resolving each voice's live configured model version.
- **Twitch Shared Chat Channel Logos in Web Dashboard (`interface/app.js`, `platforms/twitch_bot.py`)**:
  - Automatically resolves and caches broadcaster profile avatars via Twitch Helix API (`source-room-id` / `room-id`) and renders the circular channel logo with tooltip before every Twitch chat message (purple ring for home channel, teal ring for guest/co-op Shared Chat messages).
- **Twitch Channel Point Reward Icons & 3-Size PNG Converter (`interface/gui_rewards.py`)**:
  - Displays live Twitch reward icons directly in the Launcher's Channel Points Rewards list.
  - Added a built-in **Reward Logo Preview & 3-Size Converter** in the Create/Edit Reward dialog that automatically center-crops and exports any image into Twitch's required `28×28`, `56×56`, and `112×112` PNG resolutions alongside a 1-click shortcut to the Twitch Creator Dashboard.
- **4 New Twitch EventSub Action Triggers**:
  - **🟢 Twitch: Stream gestartet (`twitch_stream_start`)** (`%broadcaster%`, `%stream_type%`)
  - **🔴 Twitch: Stream beendet (`twitch_stream_end`)** (`%broadcaster%`)
  - **❤️ Twitch: Neuer Follower (`twitch_follow`)** (`%user%`, `%message%`, testable via `!testfollow`)
  - **💎 Twitch: Bits empfangen / Cheer (`twitch_bits`)** with configurable `min_bits` threshold via EventSub + IRC tag fallback (`%user%`, `%bits%`, `%user_message%`, `%message%`, testable via `!testbits`).
- **OBS Source Visibility Sub-Action (`obs_set_source_visibility`)**:
  - Added **👁️ OBS Quelle aktivieren/deaktivieren** supporting **Show (`on`)**, **Hide (`off`)**, and **Toggle (`toggle`)**, automatic current scene detection (`(Aktuelle Szene)`), nested OBS group support, live scene/source fetching from OBS, and an optional auto-revert **Duration** timer.

### Fixed
- **Cross-Platform C# Script Execution on Windows & Linux (`core/csharp_runner.py`)**:
  - Fixed `execute_csharp` failing on Windows systems without `dotnet-script` by compiling `.cs`/`.csx`/inline scripts via `.NET SDK` (`dotnet build`) or built-in Windows Framework `csc.exe` with automatic top-level statement wrapping, SHA-256 binary caching in `.csharp_cache/`, `CREATE_NO_WINDOW`, and `SetVar:` / `SetGlobalVar:` / `SetUserVar:` variable capture.
- **Complete Profile & `.osbbackup` Export/Import (`core/profile_manager.py`, `core/backup_manager.py`)**:
  - Fixed missing YouTube/Twitch auth and cache files (`client_secret.json`, `token_youtube.json`, `token_twitch.json`, `shorts_available.json`, `shorts_history.json`, `variables.json`, `elevenlabs_voices.json`, `counter_*.txt`) during profile saves and full `.osbbackup` exports, ensuring auth files stay in the bot root directory instead of being relocated into `assets/`.

## [0.6.5] - 2026-11-18 (Unstable)
### Fixed
- **Sequential Queue Execution for Random Action Groups (`random_action_group`)**:
  - Fixed an issue in `ActionEngine.execute_sub_action` where sub-actions inside a `random_action_group` (e.g., ElevenLabs TTS or sound playback in watch-streak alerts) were launched asynchronously via `asyncio.create_task` instead of being awaited (`await`). Queued actions that accumulated during a queue pause now execute strictly sequentially one after another instead of firing simultaneously upon resume.
- **Critical Queue Worker Crash After Queue Pause (`ValueError: task_done() called too many times`)**:
  - Fixed a critical bug in `ActionEngine.action_queue_worker` where re-queueing an incoming action during an active pause erroneously decremented `queue_obj._unfinished_tasks`, causing `queue_obj.task_done()` to raise a `ValueError` after processing the last queued item and permanently terminating the queue worker task (which stopped all Twitch Channel Points rewards and `Default` queue actions until a bot restart).
  - Added `ValueError` guards around `task_done()`, top-level exception recovery inside `action_queue_worker`, and automatic worker task health checks/restarts in `get_or_create_queue`.
- **Audio Mixer Initialization & Sound Reference Retention**:
  - Fixed `_ensure_audio_device` to initialize `pygame.mixer` even when `device` is `None` and retained a reference to active SFX `Sound` objects (`current_sfx_sound`) during playback to prevent premature garbage collection.
- **Inferred Pause Countdown for Multi-Step Pause Actions**:
  - `_execute_action_blocking` now automatically detects pause duration when a `queue_control` (`pause`/`toggle`/`stop` with `duration: 0`) is followed by `delay` sub-action(s) and a `queue_control` (`start`/`resume`) within the same action, displaying the live countdown in the Dashboard status bar.

## [0.6.4] - 2026-11-13 (Unstable)
### Added
- **Action Queue Automation (`queue_control` Sub-Action)**:
  - Added a new sub-action **📋 Queue steuern (Start/Pause/Stopp)** (`queue_control`) in the Action Editor to automate action queues via any trigger (chat commands, channel points, OBS scene changes, timers, Stream Deck).
  - Supported queue operations: **Start / Resume** (`start`), **Pause** (`pause`), **Stop (Pause & Clear)** (`stop`), **Clear** (`clear`), **Toggle Pause** (`toggle`), and **Set Delay** (`set_delay`).
  - Supports targeting individual queues (`Default`, `TTS`, `Overlays`, `SoundFX`, or custom queues) as well as **All Queues** (`Alle Queues` / `All`), and includes an optional auto-revert **Duration** timer (in seconds).
- **Dashboard Queue Pause Status & Countdown Display**:
  - **Launcher Control Center (`⚡ Action Queue Status`)**: Paused queues are now highlighted with an amber border, a prominent summary status (`⏸ Pausiert: ...`), and a live remaining time countdown on both the summary bar and individual queue chips.
  - **Web Dashboard**: Added a live `⏸ Queue Pausiert` status badge with countdown to the header bar via `QueueStatus` WebSocket broadcasts.
- **Twitch EventSub Channel Points**:
  - Migrated Twitch Channel Point redemption events from deprecated PubSub to modern **Twitch EventSub WebSocket** (`eventsub.EventSubWSClient`), keeping PubSub only as a fallback.

### Fixed
- **Multiple Actions per Trigger**: Fixed an issue in `ActionEngine.handle_event` where a `break` statement stopped checking remaining actions after the first matching action, allowing multiple actions to fire simultaneously on the same event (e.g., multiple actions triggered by the same OBS scene change).
- **Queue Pause Race Condition & Deadlock Prevention**:
  - Fixed a race condition in `action_queue_worker` where pausing an idle queue could still allow the next incoming action to execute immediately.
  - Actions containing `queue_control` sub-actions now automatically bypass paused queues so resume/control commands never deadlock waiting on a paused queue.
  - Connected `QueueManagerDialog` in the Launcher via WebSocket (`queue_control`) for live queue control when the bot runs in a subprocess.
- **YouTube Shorts Overlay & HTTP Server Stability**:
  - Replaced full-page reload on WebSocket disconnect in `yt_overlay.html` with seamless background reconnection and smooth opacity transitions.
  - Upgraded `SimpleWebServer` to `ThreadingTCPServer`, suppressed benign `BrokenPipeError`/`ConnectionResetError` tracebacks, and routed HTTP access logs to `stdout` instead of `stderr`.

## [0.6.3] - 2026-09-26
### Added
- **2-Tier Version & Release Channel System**:
  - Implemented semantic separation between **Unstable** (3-digit versions, e.g. `0.6.3`, test & development pre-releases) and **Stable** (2-digit versions, e.g. `0.7`, production-ready releases).
  - Added Update Channel preference to Configuration Settings ("Beide", "Stable", "Unstable"), persisted in `config.yaml` under `system.update_channel`.
  - Added an intuitive first-start modal dialog for existing installations without a configured update channel to guide users and persist their preference.
  - Sidebar version label dynamically indicates current stability status (e.g. `v0.6.3 (Unstable)`), and update notification badges highlight release type (green for Stable, amber for Unstable).

### Fixed
- **Windows Process & Status Monitoring**: Fixed dysfunctional Bot and OBS status tracking in the Windows Launcher by replacing invalid `os.kill` calls with native Windows process inspection (`ctypes.windll.kernel32`) and ensuring thread-safe UI updates.
- **Windows Queue Status Tracking**: Resolved dysfunctional queue status on Windows caused by path resolution in PyInstaller subdirectories and file locking conflicts by implementing robust directory discovery and retry loops.
- **Windows Update Check**: Fixed update check failures on Windows environments by introducing resilient SSL context negotiation and querying all GitHub releases (`/releases`) filtered by channel preference.
- **Twitch Raid Trigger Context**: Fixed missing `%user%` and `%game%` context variables during Twitch Raids by fetching the raider's last played game via Helix API and properly mapping raid events in `ActionEngine`.
- **YouTube Shorts & Clip Playback**: Fixed an endless looping playback bug in the YouTube overlay caused by YouTube Shorts omitting the `ENDED` event, resolved YouTube Embed Error 153 via proper referrer policy and origin parameters, added robust progress/loop detection, proper audio ducking restoration, a 1-second interval between queued clips, and support for the `YouTubeStop` event.

## [0.6.2] - 2026-08-08
### Fixed
- **Cross-Platform Full Backup & Asset Auto-Mapping**: Resolved an issue where full profile backups imported across different operating systems (e.g. Linux to Windows) retained absolute original OS file paths (e.g. `/mnt/...`), rendering media unreachable.
- **Automated Path Rewriting**: `BackupManager` now automatically normalizes archive asset locations under `assets/media/` upon export, extracts them safely to local storage on import, and dynamically rewrites all referenced file and folder paths in `actions.yaml` and `config.yaml` to valid local paths on the target OS.
- **Manifest Path Remapping & Fallbacks**: Added explicit `path_mappings` in `manifest.json` and heuristic asset matching to guarantee smooth migration for both new and legacy `.osbbackup` archives.

## [0.6.1] - 2026-08-08
### Fixed
- **Web Dashboard 404 Error (Windows)**: Resolved a 404 Not Found error when opening `http://localhost:8000/interface/dashboard.html` on Windows by implementing dynamic root directory discovery in `SimpleWebServer` (checking `os.getcwd()`, PyInstaller `_MEIPASS`, executable location, and package root) and adding the `interface/` directory to the release build script (`build.py`).
- **Dashboard Offline Warning**: Added an informative user dialog in the Launcher when attempting to open the Web Dashboard while the bot is offline.

## [0.6.0] - 2026-08-06
### Added
- **Multi-Queue Action Architecture**: Actions can now be assigned to specific queues (`Default`, `TTS`, `Overlays`, `SoundFX`, `Parallel`, etc.). Queues process actions sequentially with configurable delays, while `Parallel` actions run concurrently.
- **Queue Manager & Live Monitor**: Added a dedicated Queue Manager dialog (`⚙ Queues` button) in the Action Editor to configure per-queue delays, pause/resume queues, and clear pending actions.
- **Control Center Queue Overview**: Added a live Action Queue status card in the Launcher's Control Center directly above the Live Log with real-time state tracking.
- **Modern GUI Configuration Screen**: Transformed the raw YAML text area into a structured card-based settings interface for Server, Twitch, YouTube, OBS WebSocket, and Audio configurations, with an optional Raw YAML Editor popup for advanced users.
- **Full Backup System**: Export and import complete profiles with all referenced local assets (audio, scripts, images) into compressed `.osbbackup` archives for easy migration.
- **Twitch Reward Sub-Actions**: New sub-actions `twitch_enable_reward` and `twitch_disable_reward` to dynamically pause/resume Twitch Channel Point rewards without deleting them, including reward selection dropdowns.
- **Action Test Button**: Added a dedicated "▶ Testen" button in the Action Editor supporting remote WebSocket triggering with direct `ActionEngine` execution fallback.

### Fixed
- **Action Queue Overview Synchronization**: Implemented atomic file saving (`os.replace`) and absolute base path anchoring (`BASE_DIR` / `sys.frozen`) to ensure real-time queue states render accurately without flickering.
- **Global Mousewheel Scrolling**: Standardized mousewheel scroll routing across all pages, modal dialogs, and sub-action cards.
- **Twitch Rewards Smooth Scroll**: Calibrated mouse wheel scroll steps and suppressed event bubbling for smooth navigation through channel point rewards.
- **Action Selection Performance**: Eliminated UI flickering when clicking between actions in the Action Editor by updating button styles in-place.

## [0.5.0] - 2026-05-06
### Added
- **Stream Deck & OpenDeck Plugin**: Native support for Elgato Stream Deck and OpenDeck via a local `.sdPlugin`. Easily trigger OpenStreamBot actions by name using physical buttons.
- **YouTube Events**: Added triggers for YouTube specific events, including **New Memberships**, **Member Milestones** (with month filtering), and **Super Chats** (with amount filtering).
- **Twitch Watch Streaks**: Added a trigger for Twitch Watch Streaks, allowing you to react to specific viewer streak milestones.
- **Animated & Gigantified Emotes**: The OBS Chat Dock now fully supports Twitch animated emotes. "Emote Only" messages scale up correctly, and emotes gigantified via Bits display at maximum size.
- **Action Group Persistence**: The Action Editor now remembers which action groups you have collapsed or expanded across restarts.
- **Linux App Launcher**: The bot now automatically creates a `.desktop` shortcut on Linux systems for easy launching from application menus or OpenDeck.

### Fixed
- **Twitch Moderation Commands**: Fully migrated the "Twitch Befehl ausführen" sub-action (Announce, Ban, Timeout, VIP, etc.) from deprecated IRC chat commands to the modern Twitch Helix API. This restores full functionality.
- **Action Editor UI Bug**: Fixed a bug where the sub-action configuration form for "Twitch Befehl ausführen" and "YouTube Nachricht" would unexpectedly disappear or render completely empty.
## [0.4.0] - 2026-05-06
### Added
- **ElevenLabs TTS**: New sub-action to generate and play text-to-speech using the ElevenLabs API.

### Fixed
- **Twitch Authentication**: Resolved a recurring authentication bug that forced a Twitch re-login on system startup. Implemented network-aware token validation to gracefully handle offline boots and prevent "Could not fetch Broadcaster ID" errors.
- **OBS Browser Docks**: Fully resolved UI caching issues when loading the dashboard in OBS browser docks.

## [0.3.4 Beta] - 2026-03-19
### Fixed
- **Action Editor UI**: Increased the height of the Trigger Dialog to ensure the "Add/Save" button is fully visible.
- **Twitch Clip Scope**: Added the missing `clips:edit` scope to the Twitch authentication flow to fix permission errors.
- **Twitch Authentication Persistence**: Fixed a bug where a PC restart would cause Twitch authentication to fail by correcting the OAuth token payload format.

## [0.3.3 Beta] - 2026-02-22
### Added
- **Action Groups**: New sub-action (`random_action_group`) to randomly select and execute one of several nested sub-actions based on configurable probabilities. Perfect for diverse random responses.
- **YouTube First Words**: New trigger (`youtube_first_message`) corresponding to Twitch's First Words, firing when a user sends their first chat message of the stream.
- **User Blacklist for Triggers**: You can now define a comma-separated list of usernames to ignore for specific triggers (e.g. keeping bots out of "First Words").
- **UI Polish**: Complete visual overhaul of the Launcher and Action Editor. Introduced a modern "Card" design with rounded corners, better spacing, and distinct accent colors to improve readability and user experience.

### Fixed
- **Action Editor Layout**: Fixed an issue where the `CTkScrollableFrame` would overlap and block clicks on the "Add Trigger" / "Add Sub-Action" buttons. Add-buttons are now securely anchored at the bottom.
- **Action Group Persistence**: Fixed a bug where actions belonging to a group would "lose" their group assignment in the UI after a restart.
## [0.3.2 Beta] - 2026-02-18
### Added
- **First Words Trigger**: New trigger type (`twitch_first_message`) that fires only on the first message of a user in the current session. Can be restricted to a specific user.
- **Twitch Clips**: New sub-action (`twitch_create_clip`) to create a clip of the stream. Includes option to post the clip link to chat.
- **Probability**: Sub-actions can now have a probability (0-100%) of executing. Useful for random sound effects or events.
- **C# Code Execution**: New sub-action (`execute_csharp`) to run external scripts or programs.
    - **Modes**: Project (`.csproj`), Script (`.csx`), Executable (`.exe`), and **Direct Code Input** (with built-in editor).
    - **Variables**: Scripts can return data to the bot using `SetVar: key=value`.
    - **Example**: Added `scripts/counter.csx` showcasing persistent variables.
- **GUI Improvements**:
    - `SubActionDialog` is now larger and scrollable to accommodate complex configurations.
    - Added visible version number to the Launcher sidebar.
- **Twitch Auth Update**: Improved token handling to better preserve `refresh_token` across restarts.

### Fixed
- **First Words Logic**: Fixed a bug where the user filter for the First Words trigger was ignored.
- **UI Overflow**: Fixed an issue where the "Save" button in the SubActionDialog was hidden for actions with many options.
- **C# Execution**: Fixed `dotnet-script` not being found on Linux by automatically adding `~/.dotnet/tools` to PATH.

## [0.3.1 Beta] - 2026-02-09
### Fixed
- **Twitch Rewards List**: Fixed an issue where the list of available Channel Points rewards was not loading in the Action Editor.
- **WebSocket Port Mismatch**: Fixed a clearer bug where the GUI tried to connect on port 8000 even if the bot was configured for 8080 (or other ports).
- **Twitch Cooldown Handling**: 
    - Implemented **Native Cooldown Sync**: Actions with a cooldown now automatically update the corresponding Twitch Reward to have a Global Cooldown, preventing users from redeeming it while it's unavailable.
    - Added **Automatic Refund**: As a fallback, if a redemption still goes through during a cooldown (race condition), the points are automatically refunded to the user.
- **Bot Startup**: Fixed a race condition where the bot would signal "Ready" before it had fully loaded channel information.

## [0.3.0 Beta] - 2026-02-01
### WICHTIG / IMPORTANT
- **Twitch Login**: Bitte lösche die Datei `token_twitch.json` und melde dich neu an! Es wurden neue Berechtigungen (Scopes) für Kanalpunkte und Follower hinzugefügt.
- **Twitch Login**: Please delete `token_twitch.json` and login again! New scopes for Channel Points and Followers have been added.

### Neu / New
- **User Permissions**: Aktionen können nun auf bestimmte Nutzergruppen beschränkt werden (Broadcaster, Moderator, VIP, Subscriber).
  - Actions can now be restricted to specific user roles.
- **HotSwitch**: Aktionen können nun "on-the-fly" aktiviert/deaktiviert werden, ohne den Bot neu zu starten.
  - Actions can now be toggled on/off instantly without restart.
- **Timer Management**: Timer starten/stoppen nun automatisch, wenn die zugehörige Aktion aktiviert/deaktiviert wird.
  - Timers now start/stop automatically when their action is toggled.
- **Action State Sub-Action**: Neue Sub-Action zum automatischen Aktivieren/Deaktivieren anderer Aktionen (mit optionalem Timer).
  - New Sub-Action to enable/disable other actions automatically (with optional duration).
- **Channel Points Manager**: Neuer Tab zum Verwalten von Kanalpunkt-Belohnungen (Erstellen, Bearbeiten, Löschen).
  - New tab to manage Channel Points Rewards.
- **Twitch Trigger**: Auslösen von Aktionen bei Kanalpunkt-Einlösungen.
  - Trigger actions on Channel Point Redemptions.
- **YouTube Chat Trigger**: Separater Trigger für YouTube Chat Befehle.
  - Distinct trigger for YouTube Chat commands.
- **Action Cooldown**: Aktionen können nun eine Abklingzeit (Cooldown) haben.
  - Actions can now have a cooldown.
- **Window Resizing**: Das Fenster kann nun kleiner gezogen werden (min. 900x600).
  - Window minimum size reduced to 900x600.
- **Update Safety**: `actions.yaml` wird nicht mehr überschrieben. Neue Scopes werden automatisch geprüft.
  - `actions.yaml` is safe from overwrites.

### Fixes
- **YouTube Shorts**: Sync-Fehler und Abspiel-Bug behoben.
- **Scrolling**: Mausrad-Scrollen in der Belohnungsliste behoben.
- **Twitch Scopes**: Fehlende Berechtigung für Kanalpunkte hinzugefügt.


## [0.2.2 Beta] - 2026-01-21
### Fixed
- **Update Loop**: Bumped version to `0.2.2` to resolve an issue where the launcher constantly requested an update.
- **Twitch OAuth**: Fixed "Resource not found" error on Windows by implementing explicit root routing for the callback.

## [0.2.1 Beta] - 2026-01-10
### Fixed
- **Twitch Authentication**: Fixed "redirect_mismatch" error by allowing custom `redirect_uri` in `config.yaml`.
- **Local Webserver**: Now listens on `0.0.0.0` (all interfaces) to resolve IPv4/IPv6 localhost binding issues on Windows.
- **Login Feedback**: Detailed error messages are now shown in the browser if the Twitch login fails.

## [0.2.0 Beta] - 2026-01-09
### Added
- **Windows Installer**: Easier installation via `OpenStreamBot_Setup.exe` (no Python installation required).
- **Executable Support**: Bot now runs as a standalone `OpenStreamBot.exe` on Windows.
- **Build System**: New `build.py` script to generate executables and installers using PyInstaller.
- **Auto-Update Check**: Launcher now notifies you when a new version is available on GitHub.
- **CI/CD**: Automatic build of Windows Installer via GitHub Actions on every push.

## [0.1.3 Alpha] - 2026-01-07

### Added
- **YouTube Quota Optimization**: Reduced API consumption by ~87%, allowing 7+ hour streams within the 10,000 unit limit.
- **Manual Stream Trigger**: New "▶ YouTube Start" button in the Dashboard for precise control and unit savings.
- **Quota Monitoring**: Real-time tracking of used API units in the console and persistent `youtube_quota.json` storage.
- **Chat ID Caching**: Active Chat IDs are now cached to resume sessions without redundant API calls.

### Changed
- **Aggressive Polling**: Increased minimum polling interval for YouTube Chat to 15 seconds.
- **Stream Discovery**: Automatic stream checking reduced to once every 10 minutes (favoring manual start).

### Fixed
- **Quota Exceeded Crashes**: Improved error handling for 403/404 errors during YouTube polling.

## [0.1.2 Alpha] - 2026-01-05

### Added
- **YouTube Shorts**: Play random Shorts from a channel with a dedicated browser overlay (`youtube_random_short`).
- **Volume Control**: Sliders (0-100%) for Global Volume (`set_volume`) and Per-Action Volume (`play_sound`, `playlist`).
- **Auto-Ducking**: Playlist volume automatically drops to 5% when a YouTube Short plays and restores afterwards.
- **Action Chaining**: New `trigger_action` sub-action allows actions to trigger other actions by name.
- **Action Reordering**: Triggers and Sub-Actions can now be reordered in the GUI using Up/Down arrows.
- **Session Logging**: Logs are now saved to files (`session.0.log`, etc.) with 3-session rotation.
- **Overlay Improvements**: YouTube Overlay now shows a black screen when inactive.

### Fixed
- **Overlay Connectivity**: Fixed WebSocket port mismatch preventing the overlay from connecting.
- **UI Duplicates**: Removed duplicate entries in the Action Type selectors.
- **Playback**: Fixed issues where YouTube Shorts would not report their "Ended" state correctly.

## [0.1.1 Alpha] - 2026-01-04

### Added
- **Profile System**: Create, save, load, and delete bot configuration profiles directly from the Launcher.
- **Playlist Action**: New sub-action to play random audio files from a folder continuously.
- **Timer Trigger**: Execute actions automatically at set intervals.
- **Audio Device Selection**: Select a specific audio output device for `play_sound` and `playlist` actions.
- **Fade Out**: `stop_playlist` now smoothly fades out music over 1.5 seconds.
- **Process Cleanup**: Launcher now automatically detects and kills orphaned bot processes to prevent port conflicts.

### Fixed
- **Port Usage**: Fixed "Address already in use" errors by enabling `SO_REUSEADDR` and improving process termination.
- **Command Recognition**: Commands are now recognized even if the Web Dashboard is closed.
- **Twitch Chat**: Usernames now display with correct capitalization (Display Name).

### Changed
- **Documentation**: `README.md` is now in English by default (German moved to `README_DE.md`).
