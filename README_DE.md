# OpenStreamBot

**Version:** 0.7 (Stable)  
**Autor:** JanVanPommes  
**Ein Multi-Plattform Stream-Bot für Twitch & YouTube**

OpenStreamBot ist ein leistungsstarker Open-Source Bot für Streamer, der Twitch und YouTube verbindet, OBS Studio steuert, Konfigurationen & Medien per Cloud/NAS zwischen Geräten synchronisiert und ein flexibles Multi-Queue Aktionssystem mit globalen Variablen, virtuellem Audio-Routing, Overlays und Stream Deck Hardware bietet.

---

## 🎯 Hauptfeatures (v0.7)

- **☁️ Multi-Instanz Cloud- & NAS-Auto-Sync**:
  - Automatische 100%-Synchronisation von Einstellungen, Aktionen, Variablen, Tokens, Sounds, Scripten und ganzen Musik-Playlists zwischen Linux und Windows über **Google Drive API v3**, **Lokalen/NAS Sync-Ordner** (SMB/NFS, Synology Drive, Nextcloud, OneDrive) oder **Direkt-WebDAV**.
  - 2-Phasen Streaming-Sync mit automatischem Cross-OS Pfad-Umschreiben, Audio-Geräte-Mapping und optionaler Tresor-Verschlüsselung.
- **⚡ Multi-Queue Aktions-Architektur & Automatisierung**:
  - Aktionen können spezifischen Ausführungswarteschlangen zugewiesen werden (`Default`, `TTS`, `Overlays`, `SoundFX` oder `Parallel`).
  - Queues direkt per **`queue_control`** Sub-Action steuern (`start`, `pause`, `stop`, `clear`, `toggle`, `set_delay`, optional mit Timer) – inklusive Live-Pausenstatus & Countdown im Launcher und Web-Dashboard.
- **🌐 Globale & User-Variablen + Bedingungen (Streamer.bot-Stil)**:
  - Persistente (`variables.json`) und Session-Variablen (RAM) mit Global- und User-Scope, Kompatibilität zu älteren `counter_*.txt`-Dateien, Live-Variablen-Manager im Editor und `%var%` / `%global.var%` / `%userglobal.var%`-Platzhaltern.
  - Neue Sub-Actions: **`global_set`**, **`global_get`** und **`logic_if`** (`==`, `!=`, `>`, `<`, `>=`, `<=`, `contains`, `starts_with`, `ends_with`).
- **🔊 Virtuelles Bot-Audiogerät & Konfigurierbares Auto-Ducking**:
  - Natives virtuelles PipeWire/PulseAudio-Audiogerät unter Linux (`OpenStreamBot Audio`) mit persistentem Autostart vor OBS, sowie **Globaler Audio-Ausgabe-Override** (auch mit VB-Cable unter Windows) und Live-Reload ohne Neustart.
  - Einstellbares **Parallel-Queue Auto-Ducking** (-10 % bis -95 %) für Playlists und parallele Sounds/TTS sowie zuverlässiges YouTube-Shorts Auto-Ducking.
- **💜 Erweiterte Twitch-Integration (EventSub)**:
  - Moderner **Twitch EventSub WebSocket** für Kanalpunkt-Einlösungen, Stream Start/Ende, Neue Follower, Bits/Cheers (mit `min_bits`-Schwellenwert), Subscriptions, Raids, Watch Streaks, First Words und Chatbefehle.
  - **Shared-Chat Kanallogos** im Web-Dashboard & Roh-Chat, **Kanalpunkte-Icons** mit integriertem **3-Größen-PNG-Konverter** (`28×28`, `56×56`, `112×112`), dynamische Belohnungs-Steuerung (`twitch_enable_reward` / `twitch_disable_reward`) sowie animierte & gigantifizierte Emotes.
- **🔴 YouTube Live Chat & Events**:
  - Reagiere auf YouTube Chat-Nachrichten, YouTube First Words, Neue Mitgliedschaften, Meilensteine und Super Chats.
  - Spiele zufällige YouTube Shorts als OBS Browser-Quelle mit nahtlosem Reconnect und automatischer Lautstärkeabsenkung ab.
- **🗣️ ElevenLabs Text-to-Speech (V2 / V2.5 / V3 / V4)**:
  - Integrierter **"Meine Stimmen"**-Manager zum Laden eigener/geklonter/gespeicherter Stimmen, Modell-Zuweisung (**Multilingual v2**, **Flash v2.5**, **Turbo v2.5**, **Eleven v3**, **Eleven v4** mit `[audio tag]`-Support) und bequemer Stimmenauswahl per Dropdown in Aktionen.
- **🎥 OBS Studio Integration**:
  - Steuerung über OBS WebSocket 5.x mit automatischem Reconnect: Szenen wechseln, **Quellen-Sichtbarkeit** umschalten (mit `(Aktuelle Szene)`, verschachtelten Gruppen & Auto-Revert-Timer), Audiofilter steuern und Screenshots erstellen.
- **💻 Cross-Platform C#-Script-Ausführung**:
  - Führe `.cs`, `.csx`, `.csproj`, `.exe` oder Inline-C#-Code unter Windows und Linux per `.NET SDK` oder Windows `csc.exe` mit SHA-256-Caching und `SetVar:` / `SetGlobalVar:` / `SetUserVar:`-Rückgabe aus.
- **📦 Vollständiges Backup & Profil-Export**:
  - Exportiere komplette Bot-Profile als `.osbbackup` ZIP-Archiv inklusive aller lokalen Audio-Dateien, Scripte, Variablen, Tokens und Bilder mit automatischem Cross-OS Pfad-Mapping beim Import.
- **🎮 Stream Deck & OpenDeck Support**:
  - Nativer `.sdPlugin` für Elgato Stream Deck und OpenDeck Hardware-Buttons, um Aktionen per Namen auszulösen.
- **🔄 Moderner GUI Launcher & 2-Stufen Release-Kanäle**:
  - Übersichtliche Einstellungen im Karten-Design, flüssiger Action-Editor und konfigurierbare Update-Benachrichtigungen für **Stable** (2-stellig, z. B. `v0.7`) und **Unstable** (3-stellig).

---

## 📋 Voraussetzungen

- **Python 3.10+** (empfohlen: 3.12)
- **OBS Studio** (optional, für OBS-Funktionen)
- **OBS WebSocket Plugin** (in OBS 28+ integriert)
- **Betriebssystem**: Linux, macOS oder Windows

---

## 🚀 Installation & Start

### 📦 Windows Installation (Installer)

1. Lade `OpenStreamBot_Setup.exe` von der [Releases](https://github.com/JanVanPommes/OpenStreamBot/releases) Seite herunter.
2. Führe das Setup aus und starte **OpenStreamBot** über das Startmenü oder die Desktop-Verknüpfung.

### 🛠️ Manuelle Installation (Linux / macOS / Windows)

```bash
# Repository klonen
git clone https://github.com/JanVanPommes/OpenStreamBot.git
cd OpenStreamBot

# Virtuelle Umgebung erstellen und aktivieren
python3 -m venv venv
source venv/bin/activate  # Auf Windows: venv\Scripts\activate

# Abhängigkeiten installieren
pip install -r requirements.txt

# GUI Launcher starten
python launcher.py
```

---

## 🔐 Konten Verbinden

### Twitch Einrichtung
1. Gehe im Launcher zu **Accounts** → Klicke auf **"Login with Twitch"**.
2. Bestätige die Autorisierung im Browser für Chat, Kanalpunkte, Follower, Bits, Subscriptions, Clips und Moderationsbefehle.
   *(Upgrade von v0.6.3 oder älter? Bitte einmalig neu bei Twitch anmelden, damit die neuen EventSub-Berechtigungen aktiv werden.)*

### YouTube Einrichtung (Optional)
1. Erstelle ein Projekt in der Google Cloud Console und aktiviere die **YouTube Data API v3** (siehe [YOUTUBE_SETUP.md](YOUTUBE_SETUP.md)).
2. Speichere `client_secret.json` im OpenStreamBot Ordner.
3. Klicke im Launcher unter **Accounts** auf **"Login with Google"**.

---

## 📝 Aktionen & Queues Erstellen

1. Öffne den Tab **Actions Editor** im Launcher.
2. Klicke auf **"+ New Action"** und wähle eine Ausführungs-Queue (z. B. `Default`, `TTS`, `SoundFX` oder `Parallel`).
3. Füge **Trigger** hinzu (z. B. `twitch_command`, `twitch_redemption`, `twitch_follow`, `twitch_bits`, `obs_scene`, `timer`).
4. Füge **Sub-Actions** hinzu (z. B. `play_sound`, `elevenlabs_tts`, `obs_set_source_visibility`, `global_set`, `logic_if`, `queue_control`, `execute_csharp`).
5. Öffne **`⚙ Queues`**, um Verzögerungen einzustellen oder Queues zu pausieren, oder **`🌐 Variablen`**, um globale/User-Variablen live zu verwalten.
6. Klicke auf **"Save Actions"**.

---

## 🌐 Web Dashboard, Roh-Chat & Overlays

Nach dem Start stellt der integrierte Webserver folgende Seiten bereit:

- **Web-Dashboard (OBS Browser-Dock / Steuerungs-Chat)**:
  ```
  http://localhost:8000/interface/dashboard.html
  ```
  Kombinierter Twitch- + YouTube-Livechat mit Shared-Chat Kanallogos, Badges, animierten/gigantifizierten Emotes, Queue-Pausen-Countdown und Chat-Eingabe.
- **Eigenständige Roh-Chat Ausgabe (ohne Kopf-/Fußzeile, für OBS Overlay)**:
  ```
  http://localhost:8000/interface/raw_chat.html
  http://localhost:8000/interface/raw_chat.html?bg=transparent
  ```
  Die Schriftgröße lässt sich direkt live in den Launcher-Einstellungen steuern (oder optional per `?fontSize=20` überschreiben).
- **YouTube Shorts Overlay (OBS Browser-Quelle)**:
  ```
  http://localhost:8000/interface/yt_overlay.html
  ```

---

## 📄 Lizenz

Lizenziert unter der [MIT License](LICENSE).
