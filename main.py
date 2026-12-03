import asyncio
import yaml
import sys
import os
from core.event_server import EventServer
# NEU: Importiere den Twitch Bot
from platforms.twitch_bot import TwitchBot

if getattr(sys, 'frozen', False):
    exe_dir = os.path.dirname(os.path.abspath(sys.executable))
    if os.path.basename(exe_dir).lower() == "bot_internal":
        BASE_DIR = os.path.dirname(exe_dir)
    else:
        BASE_DIR = exe_dir
else:
    BASE_DIR = os.path.dirname(os.path.abspath(__file__))

BOT_STATUS_FILE = os.path.join(BASE_DIR, ".bot_status")

def get_config_path():
    config_path = os.path.join(BASE_DIR, "config.yaml")
    if not os.path.exists(config_path):
        config_path = "config.yaml"
    return config_path

def load_config():
    config_path = get_config_path()
    try:
        with open(config_path, "r", encoding="utf-8") as f:
            return yaml.safe_load(f)
    except FileNotFoundError:
        print("FEHLER: config.yaml nicht gefunden! Bitte erstellen.")
        sys.exit(1)

def read_raw_chat_font_size(default=14):
    try:
        config_path = get_config_path()
        if os.path.exists(config_path):
            with open(config_path, "r", encoding="utf-8") as f:
                data = yaml.safe_load(f) or {}
            raw_cfg = data.get("raw_chat", {}) if isinstance(data, dict) else {}
            if isinstance(raw_cfg, dict) and "font_size" in raw_cfg:
                val = int(raw_cfg["font_size"])
                return max(8, min(100, val))
    except Exception:
        pass
    return default

def setup_logging():
    import shutil
    import datetime
    import re
    
    # Rotate logs
    log_file_0 = "session.0.log"
    log_file_1 = "session.1.log"
    log_file_2 = "session.2.log"
    
    if os.path.exists(log_file_1):
        shutil.move(log_file_1, log_file_2)
    if os.path.exists(log_file_0):
        shutil.move(log_file_0, log_file_1)
        
    class Logger(object):
        def __init__(self, stream, is_stderr=False):
            self.terminal = stream
            self.log = open(log_file_0, "a", encoding='utf-8')
            self.is_stderr = is_stderr
            self.newline = True
            
            # ANSI Colors
            self.C_RED = '\033[91m'
            self.C_GREEN = '\033[92m'
            self.C_YELLOW = '\033[93m'
            self.C_CYAN = '\033[96m'
            self.C_GREY = '\033[90m'
            self.C_RESET = '\033[0m'

        def write(self, message):
            if not message: return
            
            # Timestamp
            ts = datetime.datetime.now().strftime(f"{self.C_GREY}[%H:%M:%S]{self.C_RESET} ")
            ts_plain = datetime.datetime.now().strftime("[%H:%M:%S] ")
            
            # FILE WRITE (Plain)
            if self.newline:
                self.log.write(ts_plain)
            self.log.write(message)
            self.log.flush()
            
            # TERMINAL WRITE (Colored)
            output = message
            
            # Colorize based on content if not stderr
            if self.is_stderr:
                output = f"{self.C_RED}{output}{self.C_RESET}"
            else:
                # Simple keyword highlighting
                if "[Error]" in output or "Error:" in output or "Exception" in output:
                    output = output.replace("[Error]", f"{self.C_RED}[Error]{self.C_RESET}")
                    output = output.replace("Error:", f"{self.C_RED}Error:{self.C_RESET}")
                elif "[Debug]" in output:
                    output = output.replace("[Debug]", f"{self.C_CYAN}[Debug]{self.C_RESET}")
                elif "[Action]" in output:
                    output = output.replace("[Action]", f"{self.C_GREEN}[Action]{self.C_RESET}")
                elif "[System]" in output:
                    output = output.replace("[System]", f"{self.C_YELLOW}[System]{self.C_RESET}")

            if self.newline:
                self.terminal.write(ts)
                
            self.terminal.write(output)
            self.terminal.flush()
            
            # Update state
            self.newline = message.endswith('\n')

        def flush(self):
            self.terminal.flush()
            self.log.flush()

    # Apply Loggers
    # Clear file first
    with open(log_file_0, 'w') as f: f.write("")
    
    sys.stdout = Logger(sys.stdout, is_stderr=False)
    sys.stderr = Logger(sys.stderr, is_stderr=True)
    
    print(f"[System] OpenStreamBot Session Started: {datetime.datetime.now()}")

async def main():
    setup_logging()
    cfg = load_config()
    
    # 1. Event Server initialisieren
    ws_server = EventServer(cfg['server']['host'], cfg['server']['port'])

    # 1.5 HTTP Server starten (für OBS/Dashboard)
    from core.http_server import SimpleWebServer
    web_server = SimpleWebServer(port=8000)
    web_server.start()
    
    # 2. Twitch Bot initialisieren (nur wenn in Config aktiviert)
    tasks = []
    
    # Server Task starten
    tasks.append(asyncio.create_task(ws_server.start()))

    # --- ACTIONS & OBS (NEU) ---
    from platforms.obs_controller import OBSController
    from core.action_engine import ActionEngine
    
    # OBS Config (Safe get)
    if 'obs' not in cfg: cfg['obs'] = {'host': 'localhost', 'port': 4455, 'password': ''}
    
    obs_ctrl = OBSController(cfg['obs'], ws_server)
    bot = None
    yt_bot = None
    yt_task = None

    
    # Elevenlabs TTS
    elevenlabs_tts = None
    if cfg.get('elevenlabs', {}).get('enabled', False):
        from platforms.elevenlabs_tts import ElevenLabsTTS
        api_key = cfg['elevenlabs'].get('api_key', '')
        max_chars = cfg['elevenlabs'].get('max_chars', 200)
        elevenlabs_tts = ElevenLabsTTS(api_key, max_chars)

    # Action Engine initialization
    action_engine = ActionEngine("actions.yaml", ws_server, obs_ctrl, elevenlabs_tts=elevenlabs_tts, audio_config=cfg.get('audio'))
    
    # Connect Engine to OBS
    obs_ctrl.action_engine = action_engine
    
    # Bind ActionEngine to EventServer (Internal Listener)
    ws_server.add_internal_listener(action_engine.handle_event)
    # ---------------------------

    if cfg['twitch']['enabled']:
        # Token besorgen (OAuth flow wenn nötig)
        from platforms.twitch_bot import setup_twitch_token, TwitchBot
        
        twitch_token = await setup_twitch_token(cfg['twitch'])
        
        if twitch_token:
            # Wir übergeben jetzt den Token explizit
            bot = TwitchBot(twitch_token, cfg['twitch'], ws_server)
            action_engine.twitch = bot # Linked to ActionEngine
            
            twitch_task = asyncio.create_task(bot.start())
            tasks.append(twitch_task)
        else:
            print("[System] Twitch Login fehlgeschlagen/abgebrochen.")
    else:
        print("[System] Twitch Modul ist deaktiviert.")

    # YouTube Bot - Initialize but DON'T auto-start (manual control via .yt_control file)
    yt_bot = None
    if cfg.get('youtube', {}).get('enabled', False):
        from platforms.youtube_bot import YouTubeBot
        yt_bot = YouTubeBot(cfg['youtube'], ws_server)
        action_engine.youtube = yt_bot # Link to ActionEngine
        
        # Start control file monitor instead of auto-starting YouTube
        async def youtube_control_monitor():
            """Monitor .yt_control file for start/stop commands"""
            nonlocal yt_task
            while True:
                try:
                    if os.path.exists(".yt_control"):
                        with open(".yt_control", "r") as f:
                            cmd = f.read().strip()
                        
                        if cmd == "start" and yt_task is None:
                            print("[YouTube] Manual start requested via control file.")
                            yt_task = asyncio.create_task(yt_bot.start())
                        elif cmd == "stop" and yt_task is not None:
                            print("[YouTube] Manual stop requested.")
                            await yt_bot.stop()
                            yt_task.cancel()
                            try:
                                await yt_task
                            except asyncio.CancelledError:
                                pass
                            yt_task = None
                    
                    # Check for Sync Trigger
                    if os.path.exists(".yt_sync_trigger"):
                        try:
                            print("[YouTube] Found sync trigger. Starting cache sync...")
                            os.remove(".yt_sync_trigger")
                            asyncio.create_task(yt_bot.sync_shorts_cache())
                        except Exception as e:
                           print(f"[YouTube] Sync trigger error: {e}")

                    await asyncio.sleep(1) # Check every second
                except Exception as e:
                    print(f"[YouTube Control] Error: {e}")
                    await asyncio.sleep(5)
        
        tasks.append(asyncio.create_task(youtube_control_monitor()))
        print("[System] YouTube ready (manual start required).")
    else:
        print("[System] YouTube Modul ist deaktiviert.")

    # Status Reporting Task
    async def status_reporter():
        import json
        import os
        while True:
            try:
                twitch_online = bool(cfg.get('twitch', {}).get('enabled', False) and bot and getattr(bot, 'is_ready', False))
                youtube_polling = bool((yt_task and not yt_task.done()) or (yt_bot and getattr(yt_bot, 'is_running', False)))
                obs_connected = bool(obs_ctrl and getattr(obs_ctrl, 'is_connected', False))
                status = {
                    "twitch": "Online" if twitch_online else "Offline",
                    "youtube": "Polling" if youtube_polling else "Offline",
                    "obs": "Connected" if obs_connected else "Offline",
                    "pid": os.getpid()
                }
                tmp_status_file = BOT_STATUS_FILE + ".tmp"
                with open(tmp_status_file, "w", encoding="utf-8") as f:
                    json.dump(status, f)
                    f.flush()
                try:
                    os.replace(tmp_status_file, BOT_STATUS_FILE)
                except OSError:
                    with open(BOT_STATUS_FILE, "w", encoding="utf-8") as f:
                        json.dump(status, f)
            except Exception as e:
                # Silently ignore errors in reporter to prevent main loop crash
                pass
            await asyncio.sleep(2)

    # OBS Auto-Reconnect Task
    async def obs_reconnector():
        while True:
            if 'obs_ctrl' in locals() and obs_ctrl:
                if not obs_ctrl.is_connected:
                    await asyncio.to_thread(obs_ctrl.connect)
            await asyncio.sleep(3)

    # Raw Chat Settings (WS Handler + Live Config Watcher)
    async def on_raw_chat_ws_message(raw_data):
        import json
        try:
            data = json.loads(raw_data)
            if data.get("action") == "get_raw_chat_settings":
                await ws_server.broadcast("RawChatSettings", {"font_size": read_raw_chat_font_size()})
        except Exception:
            pass

    ws_server.add_message_handler(on_raw_chat_ws_message)

    async def raw_chat_settings_watcher():
        last_mtime = None
        last_font_size = read_raw_chat_font_size()
        while True:
            try:
                config_path = get_config_path()
                if os.path.exists(config_path):
                    mtime = os.path.getmtime(config_path)
                    if last_mtime is None:
                        last_mtime = mtime
                    elif mtime != last_mtime:
                        last_mtime = mtime
                        new_font_size = read_raw_chat_font_size()
                        if new_font_size != last_font_size:
                            last_font_size = new_font_size
                            await ws_server.broadcast("RawChatSettings", {"font_size": new_font_size})
            except Exception:
                pass
            await asyncio.sleep(1)

    tasks.append(asyncio.create_task(status_reporter()))
    tasks.append(asyncio.create_task(obs_reconnector()))
    tasks.append(asyncio.create_task(raw_chat_settings_watcher()))
    print("--- OpenStreamBot läuft (STRG+C zum Beenden) ---")
    
    try:
        # Alles parallel laufen lassen
        await asyncio.gather(*tasks)
    except asyncio.CancelledError:
        print("[System] Async Tasks cancelled.")
    finally:
        print("[System] Cleaning up resources...")
        if 'web_server' in locals() and web_server:
            web_server.stop() 
        
        # Stop Bots
        if cfg['twitch']['enabled'] and 'bot' in locals() and bot:
             try:
                 await bot.close()
             except:
                 # TwitchIO crashes on close if connection wasn't established
                 pass
        
        if cfg.get('youtube', {}).get('enabled', False) and 'yt_bot' in locals() and yt_bot:
             try:
                 await yt_bot.stop()
             except:
                 pass

def report_status(twitch="Offline", youtube="Offline", obs="Offline"):
    import json
    import os
    status = {"twitch": twitch, "youtube": youtube, "obs": obs, "pid": os.getpid()}
    try:
        with open(BOT_STATUS_FILE, "w", encoding="utf-8") as f:
            json.dump(status, f)
    except:
        pass

if __name__ == "__main__":
    try:
        # Initial status
        report_status()
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
    except Exception as e:
        err_str = str(e)
        if "AuthenticationError" in str(type(e)) or "Invalid or unauthorized Access Token" in err_str:
            print("\n[CRITICAL] Twitch-Login fehlgeschlagen!")
            print("Dein Access-Token ist ungültig oder abgelaufen.")
            print("Bitte logge dich im Launcher unter 'Accounts' neu bei Twitch ein.")
        elif "Address already in use" in err_str:
            print("\n[CRITICAL] Ports blockiert! Ein alter Prozess läuft noch.")
            print("Führe 'pkill -f main.py' aus oder warte einen Moment.")
        else:
            print(f"[System] Unerwarteter Fehler: {e}")
            import traceback
            traceback.print_exc()
    finally:
        report_status() # Reset to offline
        print("[System] Shutdown complete. Bye!")
