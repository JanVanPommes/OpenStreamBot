import yaml
import os
import json
import asyncio
import logging
import threading
import pygame
import pygame.mixer as sa # alias to keep code similar or just rename
import time
import random
import pygame._sdl2.audio as sdl_audio

# Absolute path to queue status JSON
import sys
if getattr(sys, 'frozen', False):
    exe_dir = os.path.dirname(os.path.abspath(sys.executable))
    if os.path.basename(exe_dir).lower() == "bot_internal":
        BASE_DIR = os.path.dirname(exe_dir)
    else:
        BASE_DIR = exe_dir
else:
    BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
QUEUE_STATUS_FILE = os.path.join(BASE_DIR, ".queue_status.json")

# Logging setup
logger = logging.getLogger("ActionEngine")

from core.variable_manager import VariableManager
from core.csharp_runner import CSharpRunner
from core.sync_manager import SyncManager
from core.audio_router import (
    VIRTUAL_SINK_NAME,
    VIRTUAL_SINK_DESCRIPTION,
    ensure_virtual_sink,
    match_sdl_audio_device,
)

class ActionEngine:
    def __init__(self, config_file="actions.yaml", event_server=None, obs_controller=None, twitch_bot=None, youtube_bot=None, elevenlabs_tts=None, audio_config=None):
        self.config_file = config_file
        self.event_server = event_server
        self.obs = obs_controller
        self.twitch = twitch_bot
        self.youtube = youtube_bot
        self.elevenlabs = elevenlabs_tts
        self.actions = []
        
        self.timer_tasks = []
        self.playlist_task = None
        self.current_audio_device = None # Tracks current mixer device
        self.current_playlist_sound = None # Tracks currently playing Sound object
        self.playlist_channel = None # Reserved Channel(0) for playlist playback
        self.playlist_is_parallel = False
        self.current_sfx_sound = None
        self._audio_lock = threading.Lock()
        self._active_sounds = [] # [{"id", "channel", "sound", "base_vol", "is_parallel"}]
        self._sound_seq = 0
        self._stop_sounds_epoch = 0
        
        self.cooldowns = {} # Map action_name -> last_run_ts

        # Volume Control (0.0 - 1.0)
        self.vol_sfx = 1.0
        self.vol_playlist = 1.0
        self.pre_duck_volume = None # Legacy compatibility
        self.shorts_ducked = False # True while a YouTube Short is ducking the playlist to 5%

        # Global / Virtual Audio Settings (loaded from config.yaml)
        self.virtual_device_enabled = False
        self.virtual_device_name = VIRTUAL_SINK_DESCRIPTION
        self.global_audio_device = "" # Empty = per-action device; "__VIRTUAL__" or device name = global override
        self.parallel_ducking_enabled = True
        self.parallel_ducking_reduction = 50 # Reduction in percent (e.g. 50 = -50%, 80 = -80%)
        self._load_audio_settings(audio_config)

        # Cloud/NAS Sync, Global Variables & Cross-Platform C# Runner
        self.sync_manager = SyncManager(base_dir=BASE_DIR, on_reload_needed=self._on_cloud_sync_pulled)
        self.variable_manager = VariableManager(base_dir=BASE_DIR, on_change_callback=self.sync_manager.schedule_auto_push)
        self.csharp_runner = CSharpRunner(base_dir=BASE_DIR)
        
        # Register Handlers
        if self.event_server:
            self.event_server.add_message_handler(self.on_ws_message)
            self.sync_manager.start_background_sync_loop()

        # Action Queues (Multi-Queue Architecture)
        self.queues = {}
        self.queue_tasks = {}
        self.queue_configs = {}
        self.queue_status = {}
        self._load_persisted_queue_status()
        self.get_or_create_queue("Default")

        self.load_actions()

    def _load_audio_settings(self, audio_config=None):
        """Loads global audio / virtual device settings from config.yaml (or passed dict)."""
        cfg = audio_config
        if cfg is None:
            cfg_path = os.path.join(BASE_DIR, "config.yaml")
            if not os.path.exists(cfg_path):
                cfg_path = "config.yaml"
            try:
                if os.path.exists(cfg_path):
                    with open(cfg_path, "r", encoding="utf-8") as f:
                        full = yaml.safe_load(f) or {}
                    if isinstance(full, dict) and isinstance(full.get("audio"), dict):
                        cfg = full["audio"]
            except Exception as e:
                print(f"[Audio] Fehler beim Lesen der Audio-Einstellungen: {e}")
        if not isinstance(cfg, dict):
            cfg = {}

        try:
            if "sfx" in cfg:
                self.vol_sfx = max(0.0, min(1.0, float(cfg["sfx"])))
        except (ValueError, TypeError):
            pass
        try:
            if "playlist" in cfg:
                self.vol_playlist = max(0.0, min(1.0, float(cfg["playlist"])))
        except (ValueError, TypeError):
            pass

        self.virtual_device_enabled = bool(cfg.get("virtual_device_enabled", False))
        self.virtual_device_name = str(cfg.get("virtual_device_name") or VIRTUAL_SINK_DESCRIPTION).strip() or VIRTUAL_SINK_DESCRIPTION
        self.global_audio_device = str(cfg.get("global_device_override") or "").strip()
        self.parallel_ducking_enabled = bool(cfg.get("parallel_ducking_enabled", True))
        try:
            red = int(round(float(cfg.get("parallel_ducking_reduction_percent", 50))))
            self.parallel_ducking_reduction = max(0, min(95, red))
        except (ValueError, TypeError):
            self.parallel_ducking_reduction = 50

        if self.virtual_device_enabled:
            ok, desc_or_err = ensure_virtual_sink(VIRTUAL_SINK_NAME, self.virtual_device_name)
            if ok:
                self.virtual_device_name = desc_or_err
            else:
                print(f"[Audio] Virtuelles Gerät nicht verfügbar: {desc_or_err}")

    def _on_cloud_sync_pulled(self):
        """Callback invoked from SyncManager's background thread when newer actions/variables are pulled."""
        def _do_reload():
            try:
                self.variable_manager.load()
                self.load_actions()
                print("[ActionEngine] Cloud Sync Pull applied & actions/variables reloaded.")
            except Exception as e:
                print(f"[ActionEngine] Error reloading after Cloud Sync Pull: {e}")

        loop = getattr(self, "_loop", None)
        if loop and loop.is_running():
            loop.call_soon_threadsafe(_do_reload)
        else:
            _do_reload()

    def _load_persisted_queue_status(self):
        """Loads historical queue status from disk so last_action persists across restarts."""
        if os.path.exists(QUEUE_STATUS_FILE):
            try:
                with open(QUEUE_STATUS_FILE, 'r', encoding='utf-8') as f:
                    data = json.load(f)
                    if isinstance(data, dict):
                        for q_name, stat in data.items():
                            if isinstance(stat, dict):
                                self.queue_status[q_name] = {
                                    "current_action": None,
                                    "last_action": stat.get("last_action"),
                                    "last_executed_at": stat.get("last_executed_at"),
                                    "pending": 0,
                                    "status": "Idle"
                                }
            except Exception as e:
                print(f"[ActionEngine] Error reading initial queue status: {e}")

    def load_actions(self):
        try:
            self._loop = asyncio.get_running_loop()
        except RuntimeError:
            pass
        self.stop_timers()
        
        # Initialize from example if missing
        if not os.path.exists(self.config_file):
            if os.path.exists("actions.example.yaml"):
                import shutil
                try:
                    shutil.copy("actions.example.yaml", self.config_file)
                    print("[ActionEngine] actions.yaml initialized from example.")
                except Exception as e:
                    print(f"[ActionEngine] Error initializing actions.yaml: {e}")
        
        if not os.path.exists(self.config_file):
            self.actions = []
            return

        with open(self.config_file, 'r') as f:
            data = yaml.safe_load(f) or {}
            self.actions = data.get('actions', [])
        
        print(f"[ActionEngine] Loaded {len(self.actions)} actions.")
        self.timer_tasks = {} # Use dict for management {name: task}
        self.start_timers()
        
        # Trigger Twitch Sync if bot is ready and an event loop is running
        if self.twitch and hasattr(self.twitch, 'is_ready') and self.twitch.is_ready:
            try:
                asyncio.get_running_loop().create_task(self.twitch.sync_cooldowns(self.actions))
            except RuntimeError:
                pass

    def stop_timers(self):
        if isinstance(self.timer_tasks, list): # Legacy support during migration (init is list)
            for t in self.timer_tasks: t.cancel()
            self.timer_tasks = {}
        else:
            for t in self.timer_tasks.values():
                t.cancel()
            self.timer_tasks.clear()

    def start_timers(self):
        for action in self.actions:
            if not action.get('enabled', True): continue
            self._start_action_timer(action)

    def _start_action_timer(self, action):
        for trigger in action.get('triggers', []):
             if trigger.get('type') == 'timer':
                 interval = trigger.get('interval', 60)
                 # Cancel existing if any (restart logic)
                 if action['name'] in self.timer_tasks:
                     self.timer_tasks[action['name']].cancel()
                     
                 task = asyncio.create_task(self.run_timer(action, interval))
                 self.timer_tasks[action['name']] = task
                 print(f"[Timer] Started for {action['name']} ({interval}s)")

    def _update_action_state(self, action_name, new_state):
        target = next((a for a in self.actions if a.get('name') == action_name), None)
        if not target: return False
        
        old_state = target.get('enabled', True)
        if old_state != new_state:
            target['enabled'] = new_state
            print(f"[ActionEngine] State Change: '{action_name}' -> {'ENABLED' if new_state else 'DISABLED'}")
            self.save_actions()
            
            # Timer Management
            if new_state:
                self._start_action_timer(target)
            else:
                if action_name in self.timer_tasks:
                    self.timer_tasks[action_name].cancel()
                    del self.timer_tasks[action_name]
                    print(f"[Timer] Stopped for {action_name}")
            
            return True
        return False

    async def run_timer(self, action, interval):
        try:
            while True:
                await asyncio.sleep(interval)
                # Execute (Timers ignore cooldown currently? Or should they respect it? 
                # Ideally timers ARE the schedule, so ignore cooldown usually.
                # But let's keep it simple.)
                print(f"[Timer] Executing {action['name']}")
                asyncio.create_task(self.execute_action(action, {}))
        except asyncio.CancelledError:
            pass

    def save_actions(self):
        data = {'actions': self.actions}
        with open(self.config_file, 'w') as f:
            yaml.dump(data, f)
        print("[ActionEngine] Actions saved.")
        if hasattr(self, 'sync_manager') and self.sync_manager:
            self.sync_manager.schedule_auto_push()

    async def handle_event(self, event_type, data):
        """
        Main entry point for triggers.
        Checks if any action matches the event type and data.
        """
        # --- SYSTEM EVENTS ---
        if event_type == "BotStatus" and self.twitch:
            if data.get("platform") == "Twitch" and data.get("status") == "Connected":
                 print("[ActionEngine] Twitch Connected. Triggering Cooldown Sync...")
                 asyncio.create_task(self.twitch.sync_cooldowns(self.actions))
            return # System events usually don't trigger actions directly (?) unless configured

        now = time.time()
        for action in self.actions:
            if not action.get('enabled', True):
                continue
            
            triggers = action.get('triggers', [])
            matched_trigger = None
            ctx_updates = None
            
            # 1. Check if ANY trigger matches this event
            for trigger in triggers:
                is_triggered, updates = self.check_trigger(trigger, event_type, data)
                if is_triggered:
                    matched_trigger = trigger
                    ctx_updates = updates
                    break
            
            if matched_trigger:
                # 2. Check Cooldown
                cd = action.get('cooldown', 0)
                is_on_cooldown = False
                if cd > 0:
                    last_run = self.cooldowns.get(action['name'], 0)
                    if now - last_run < cd:
                        is_on_cooldown = True

                if is_on_cooldown:
                    print(f"[ActionEngine] Action '{action['name']}' blocked by cooldown ({cd}s).")
                    
                    # --- REFUND LOGIC ---
                    # Check if this was a Twitch Redemption trigger
                    # We need to map the event type or check the trigger type
                    # The mapped type logic is inside check_trigger, but we know event_type
                    if event_type == "TwitchRedemption" and self.twitch:
                        redemption_id = data.get('redemption_id')
                        reward_id = data.get('reward_id')
                        if redemption_id and reward_id:
                            print(f"[ActionEngine] Refunding Twitch Points for '{action['name']}'...")
                            asyncio.create_task(self.twitch.refund_redemption(redemption_id, reward_id))
                    
                    continue # Skip execution
                
                # 3. Execute
                if cd > 0: self.cooldowns[action['name']] = now
                
                print(f"[ActionEngine] Trigger fired: {action['name']} (Event: {event_type})")
                
                # Merge context
                full_ctx = data.copy() if data else {}
                if ctx_updates:
                    full_ctx.update(ctx_updates)

                # Execute async
                asyncio.create_task(self.execute_action(action, full_ctx))

    async def on_ws_message(self, message):
        """Handle incoming WebSocket messages from Overlay / Launcher"""
        try:
            import json
            data = json.loads(message)
            event = data.get("event")
            
            if event == "YouTubeEnded":
                print("[ActionEngine] Shorts ended. Restoring volume.")
                await self.restore_ducking()
            elif event == "reload_actions":
                print("[ActionEngine] Reload requested via WS.")
                self.variable_manager.load()
                self.load_actions()
                if hasattr(self, 'sync_manager') and self.sync_manager:
                    self.sync_manager.schedule_auto_push()
            elif event == "set_action_state":
                payload = data.get("data", {})
                a_name = payload.get("action")
                state = payload.get("state") # boolean
                
                self._update_action_state(a_name, state)
            elif event == "trigger_action_by_name":
                payload = data.get("data", {})
                a_name = payload.get("action")
                if a_name:
                    print(f"[ActionEngine] External trigger requested for action: {a_name}")
                    for action in self.actions:
                        if action.get('name') == a_name and action.get('enabled', True):
                            # Execute without context, since it's a manual trigger
                            asyncio.create_task(self.execute_action(action, {}))
                            break
            elif event == "queue_control":
                payload = data.get("data", {})
                await self.execute_sub_action({
                    "type": "queue_control",
                    "queue_name": payload.get("queue_name", "Default"),
                    "queue_action": payload.get("queue_action", "pause"),
                    "queue_delay": payload.get("queue_delay", 0.0),
                    "duration": payload.get("duration", 0)
                }, {})
            elif event == "variable_control":
                payload = data.get("data", {})
                op = payload.get("operation", "set")
                if op == "clear_session":
                    self.variable_manager.clear_session_variables()
                else:
                    self.variable_manager.modify_var(
                        name=payload.get("name", ""),
                        operation=op,
                        value=payload.get("value", ""),
                        scope=payload.get("scope", "global"),
                        user=payload.get("user", ""),
                        persisted=payload.get("persisted", True)
                    )
            elif event == "get_queue_status" or data.get("action") == "get_queue_status":
                if self.event_server:
                    await self.event_server.broadcast("QueueStatus", self.get_all_queues_status())
            elif event == "reload_audio_config":
                print("[ActionEngine] Audio config reload requested via WS.")
                with self._audio_lock:
                    self._load_audio_settings()
                    self._recalculate_ducking_locked()
                
        except Exception as e:
            print(f"[ActionEngine] WS Message Error: {e}")

    async def restore_ducking(self):
        with self._audio_lock:
            if self.shorts_ducked or self.pre_duck_volume is not None:
                print(f"[AutoDuck] Restoring playlist volume to {self.vol_playlist*100:.0f}%")
                self.shorts_ducked = False
                self.pre_duck_volume = None
                self._recalculate_ducking_locked()

    def check_trigger(self, trigger_config, event_type, data):
        # MAPPING: EventServer events -> Action triggers
        mapped_type = event_type
        
        if event_type == "CommandTriggered":
            if data.get('platform') == 'youtube':
                mapped_type = "youtube_command"
            else:
                mapped_type = "twitch_command"
        elif event_type == "SystemEvent":
             if data.get("type") == "raid": mapped_type = "twitch_raid"
             elif data.get("type") in ("sub", "subscription"): mapped_type = "twitch_sub"
             elif data.get("type") == "twitch_stream_start": mapped_type = "twitch_stream_start"
             elif data.get("type") == "twitch_stream_end": mapped_type = "twitch_stream_end"
             elif data.get("type") == "twitch_follow": mapped_type = "twitch_follow"
             elif data.get("type") == "twitch_bits": mapped_type = "twitch_bits"
             elif data.get("type") == "twitch_first_message": mapped_type = "twitch_first_message"
             elif data.get("type") == "youtube_first_message": mapped_type = "youtube_first_message"
             elif data.get("type") == "twitch_watch_streak": mapped_type = "twitch_watch_streak"
             elif data.get("type") == "youtube_new_member": mapped_type = "youtube_new_member"
             elif data.get("type") == "youtube_member_milestone": mapped_type = "youtube_member_milestone"
             elif data.get("type") == "youtube_super_chat": mapped_type = "youtube_super_chat"
        elif event_type == "TwitchRedemption":
            mapped_type = "twitch_redemption"
        
        # Check Type
        if trigger_config.get('type') != mapped_type:
            return False, {}
            
        # --- BLACKLIST CHECK ---
        blacklist_raw = trigger_config.get('blacklist_users', '').strip()
        if blacklist_raw:
            bl_users = [u.strip().lower() for u in blacklist_raw.split(',') if u.strip()]
            user = data.get('user', '')
            if not user and 'author' in data: user = data['author']
            
            if user and user.lower() in bl_users:
                print(f"[ActionEngine] Trigger '{mapped_type}' blocked for blacklisted user: {user}")
                return False, {}
            
        # Condition Check
        
        # --- REDEMPTION ---
        if mapped_type == "twitch_redemption":
            req_title = trigger_config.get('reward_title', '').lower()
            evt_title = data.get('reward_title', '').lower()
            
            if req_title == evt_title:
                msg = data.get('input', '')
                return True, {
                    "user": data.get('user', ''),
                    "input": msg,
                    "message": msg
                }
            return False, {}

        # --- COMMANDS (Twitch & YouTube) ---
        if mapped_type in ["twitch_command", "youtube_command"]:
            trigger_cmd = trigger_config.get('command', '').lower()
            received_cmd = data.get('command', '').lower()
            
            # --- Permission Check (Only Twitch for now) ---
            if mapped_type == "twitch_command":
                req_perm = trigger_config.get('permission', 'Everyone')
                allowed = True
                is_bc = data.get('is_broadcaster', False)
                is_mod = data.get('is_mod', False)
                is_vip = data.get('is_vip', False)
                is_sub = data.get('is_subscriber', False)
                
                if req_perm == "Broadcaster":
                    if not is_bc: allowed = False
                elif req_perm == "Moderator":
                    if not (is_bc or is_mod): allowed = False
                elif req_perm == "VIP":
                    if not (is_bc or is_mod or is_vip): allowed = False
                elif req_perm == "Subscriber":
                    if not (is_bc or is_mod or is_vip or is_sub): allowed = False
                    
                if not allowed:
                    return False, {}

                # --- Shared Chat Check ---
                ignore_shared = trigger_config.get('ignore_shared_chat', False)
                if ignore_shared and data.get('is_shared', False):
                    return False, {}
            
            # 1. Simple Match
            if trigger_cmd == received_cmd:
                return True, {}
            
            # 2. Parameter Match (e.g. "!shout %user%")
            if "%" in trigger_cmd:
                t_parts = trigger_cmd.split(' ')
                base_cmd = t_parts[0]
                
                # Compare base command (e.g. "!shout")
                if base_cmd == received_cmd:
                    received_msg = data.get('message', '')
                    msg_parts = [p for p in received_msg.split(' ') if p] # Remove empty
                    
                    extracted = {}
                    match = True
                    
                    for i, t_part in enumerate(t_parts):
                        if i >= len(msg_parts):
                            match = False # Message too short
                            break
                        
                        if t_part.startswith('%') and t_part.endswith('%'):
                             var_name = t_part[1:-1] # e.g. "user"
                             val = msg_parts[i]
                             
                             # Cleanup @user -> user
                             if var_name == "user" and val.startswith('@'):
                                 val = val[1:]
                                 
                             extracted[var_name] = val
                        elif t_part != msg_parts[i].lower():
                             match = False
                             break
                    
                    if match:
                        return True, extracted

            return False, {}
                
        # 2. Twitch Raid (Min Viewers)
        elif mapped_type == "twitch_raid":
            try:
                min_v = int(trigger_config.get('min_viewers', 0) or 0)
            except (ValueError, TypeError):
                min_v = 0
            try:
                viewers = int(data.get('viewers', 0) or 0)
            except (ValueError, TypeError):
                viewers = 0

            if viewers < min_v:
                return False, {}
            return True, {
                "user": data.get('user', ''),
                "game": data.get('game', ''),
                "viewers": str(viewers),
                "message": data.get('message', '')
            }

        # 2b. Twitch Stream Start / Stream End
        elif mapped_type in ["twitch_stream_start", "twitch_stream_end"]:
            bc = data.get('broadcaster') or data.get('user', '')
            return True, {
                "user": bc,
                "broadcaster": bc,
                "stream_type": data.get('stream_type', 'live'),
                "message": data.get('message', '')
            }

        # 2c. Twitch New Follower
        elif mapped_type == "twitch_follow":
            return True, {
                "user": data.get('user', ''),
                "message": data.get('message', '')
            }

        # 2d. Twitch Bits / Cheer (Min Bits filter, 0 = all)
        elif mapped_type == "twitch_bits":
            try:
                min_bits = int(trigger_config.get('min_bits', 0) or 0)
            except (ValueError, TypeError):
                min_bits = 0
            try:
                bits_val = int(data.get('bits', 0) or 0)
            except (ValueError, TypeError):
                bits_val = 0
            if min_bits and bits_val < min_bits:
                return False, {}
            return True, {
                "user": data.get('user', ''),
                "bits": str(bits_val),
                "user_message": data.get('user_message', ''),
                "message": data.get('message', '')
            }
                
        # 3. OBS Scene Changed
        elif mapped_type == "obs_scene":
            scene = trigger_config.get('scene_name', '')
            if scene and scene != data.get('scene_name'):
                return False, {}
                
        # 4. First Words
        elif mapped_type in ["twitch_first_message", "youtube_first_message"]:
             if mapped_type == "twitch_first_message":
                 ignore_shared = trigger_config.get('ignore_shared_chat', False)
                 if ignore_shared and data.get('is_shared', False):
                     return False, {}

             # Optional: Filter by user?
             target_user = trigger_config.get('user', '').lower()
             if target_user and target_user != data.get('user', '').lower():
                 return False, {}
                 
             return True, {
                 "user": data.get('user', ''),
                 "message": data.get('message', ''),
                 "is_first_ever": str(bool(data.get('is_first_ever', False))),
                 "is_shared": str(bool(data.get('is_shared', False)))
             }

        # 5. Twitch Watch Streak (exact match, 0 = all)
        elif mapped_type == "twitch_watch_streak":
             target_streak = trigger_config.get('streak_value', 0)
             streak_count = data.get('streak_count', 0)
             if target_streak and target_streak != streak_count:
                 return False, {}
             return True, {
                 "user": data.get('user', ''),
                 "message": data.get('message', ''),
                 "streak_count": str(streak_count)
             }

        # 6. YouTube New Member
        elif mapped_type == "youtube_new_member":
             return True, {
                 "user": data.get('user', ''),
                 "message": data.get('message', '')
             }

        # 7. YouTube Member Milestone (min_months filter, 0 = all)
        elif mapped_type == "youtube_member_milestone":
             min_months = trigger_config.get('min_months', 0)
             months = data.get('months', 0)
             if min_months and months < min_months:
                 return False, {}
             return True, {
                 "user": data.get('user', ''),
                 "message": data.get('message', ''),
                 "months": str(months),
                 "user_message": data.get('user_message', '')
             }

        # 8. YouTube Super Chat (min_amount filter in micros, 0 = all)
        elif mapped_type == "youtube_super_chat":
             min_amount = trigger_config.get('min_amount', 0)
             amount_micros = data.get('amount_micros', 0)
             # min_amount is in whole units (e.g. 5 = 5 EUR), micros = 5000000
             if min_amount and amount_micros < (min_amount * 1000000):
                 return False, {}
             return True, {
                 "user": data.get('user', ''),
                 "message": data.get('message', ''),
                 "amount": data.get('amount_display', '?'),
                 "currency": data.get('currency', 'EUR'),
                 "user_message": data.get('user_message', '')
             }

        return True, {}

    def get_queue_config(self, queue_name="Default"):
        """Returns configuration dictionary for a given queue."""
        q_name = queue_name or "Default"
        if q_name not in self.queue_configs:
            self.queue_configs[q_name] = {"delay": 0.0, "paused": False, "mode": "sequential", "paused_until": None}
        return self.queue_configs[q_name]

    def set_queue_config(self, queue_name="Default", delay=None, paused=None, mode=None, paused_until=None):
        """Updates settings for a queue."""
        cfg = self.get_queue_config(queue_name)
        if delay is not None:
            cfg["delay"] = max(0.0, float(delay))
        if paused is not None:
            cfg["paused"] = bool(paused)
            if bool(paused):
                cfg["paused_until"] = paused_until
            else:
                cfg["paused_until"] = None
            if queue_name not in self.queue_status:
                self.queue_status[queue_name] = {"current_action": None, "last_action": None, "pending": 0, "status": "Paused" if paused else "Idle"}
            else:
                if paused:
                    self.queue_status[queue_name]["status"] = "Paused"
                elif self.queue_status[queue_name].get("status") == "Paused":
                    self.queue_status[queue_name]["status"] = "Running" if self.queue_status[queue_name].get("current_action") else "Idle"
        if mode is not None:
            cfg["mode"] = str(mode)
        print(f"[ActionEngine] Updated Queue '{queue_name}' config: {cfg}")
        self.save_queue_status_file()
        if self.event_server:
            try:
                asyncio.create_task(self.event_server.broadcast("QueueStatus", self.get_all_queues_status()))
            except Exception:
                pass
        return cfg

    def clear_queue(self, queue_name="Default"):
        """Clears all pending items in a queue."""
        if queue_name in self.queues:
            q = self.queues[queue_name]
            cleared = 0
            while not q.empty():
                try:
                    q.get_nowait()
                    try:
                        q.task_done()
                    except ValueError:
                        pass
                    cleared += 1
                except asyncio.QueueEmpty:
                    break
            print(f"[ActionEngine] Cleared {cleared} pending items from Queue '{queue_name}'.")
            self.save_queue_status_file()
            if self.event_server:
                try:
                    asyncio.create_task(self.event_server.broadcast("QueueStatus", self.get_all_queues_status()))
                except Exception:
                    pass

    def save_queue_status_file(self):
        """Persists current queue status snapshot to disk atomically for launcher UI sync across processes."""
        try:
            status_data = self.get_all_queues_status()
            tmp_file = QUEUE_STATUS_FILE + '.tmp'
            with open(tmp_file, 'w', encoding='utf-8') as f:
                json.dump(status_data, f, indent=2, ensure_ascii=False)
                f.flush()
                try:
                    os.fsync(f.fileno())
                except OSError:
                    pass

            replaced = False
            for attempt in range(5):
                try:
                    os.replace(tmp_file, QUEUE_STATUS_FILE)
                    replaced = True
                    break
                except (PermissionError, OSError):
                    time.sleep(0.02)

            if not replaced:
                with open(QUEUE_STATUS_FILE, 'w', encoding='utf-8') as f:
                    json.dump(status_data, f, indent=2, ensure_ascii=False)
                if os.path.exists(tmp_file):
                    try: os.remove(tmp_file)
                    except: pass
        except Exception as e:
            print(f"[ActionEngine] Error saving queue status file: {e}")

    def get_all_queues_status(self):
        """Returns snapshot of all queue states and configs."""
        res = {}
        # Ensure all configured, active, and persisted queues are represented
        all_q_names = set(self.queues.keys()).union(set(self.queue_status.keys())).union(set(self.queue_configs.keys()))
        for q_name in sorted(all_q_names):
            q = self.queues.get(q_name)
            pending_count = q.qsize() if q else 0
            cfg = self.get_queue_config(q_name)
            stat = self.queue_status.get(q_name, {})
            is_paused = bool(cfg.get("paused", False))
            res[q_name] = {
                "name": q_name,
                "pending": pending_count,
                "current_action": stat.get("current_action"),
                "last_action": stat.get("last_action"),
                "last_executed_at": stat.get("last_executed_at"),
                "status": "Paused" if is_paused else stat.get("status", "Idle"),
                "paused": is_paused,
                "paused_until": cfg.get("paused_until") if is_paused else None,
                "delay": cfg.get("delay", 0.0),
                "mode": cfg.get("mode", "sequential")
            }
        return res

    def get_or_create_queue(self, queue_name="Default"):
        """Gets existing asyncio.Queue for queue_name or initializes/restarts a worker task for it."""
        q_name = queue_name or "Default"
        is_new = q_name not in self.queues
        if is_new:
            q = asyncio.Queue()
            self.queues[q_name] = q
            if q_name not in self.queue_configs:
                self.queue_configs[q_name] = {"delay": 0.0, "paused": False, "mode": "sequential", "paused_until": None}
            is_paused = self.queue_configs[q_name].get("paused", False)
            if q_name not in self.queue_status:
                self.queue_status[q_name] = {"current_action": None, "last_action": None, "pending": 0, "status": "Paused" if is_paused else "Idle"}
            else:
                self.queue_status[q_name]["status"] = "Paused" if is_paused else "Idle"
                self.queue_status[q_name]["current_action"] = None
                self.queue_status[q_name]["pending"] = 0

        existing_task = self.queue_tasks.get(q_name)
        if existing_task is None or existing_task.done():
            try:
                loop = asyncio.get_running_loop()
                task = loop.create_task(self.action_queue_worker(q_name, self.queues[q_name]))
                self.queue_tasks[q_name] = task
            except RuntimeError:
                pass

        if is_new:
            print(f"[ActionEngine] Initialized Action Queue: '{q_name}'")
            self.save_queue_status_file()
        return self.queues[q_name]

    async def action_queue_worker(self, queue_name, queue_obj):
        """Worker task processing queued actions for a specific queue."""
        while True:
            try:
                # Check pause status
                cfg = self.get_queue_config(queue_name)
                while cfg.get("paused", False):
                    await asyncio.sleep(0.2)
                    cfg = self.get_queue_config(queue_name)

                action, context_data = await queue_obj.get()

                # Re-check pause status in case queue was paused while worker was idle at get()
                cfg = self.get_queue_config(queue_name)
                if cfg.get("paused", False):
                    # Re-insert at the front without modifying _unfinished_tasks
                    # (since get() does not decrement _unfinished_tasks and appendleft() does not increment it)
                    queue_obj._queue.appendleft((action, context_data))
                    self.save_queue_status_file()
                    if self.event_server:
                        try:
                            asyncio.create_task(self.event_server.broadcast("QueueStatus", self.get_all_queues_status()))
                        except Exception:
                            pass
                    continue

                act_name = action.get('name', 'Unknown')
                now_ts = time.time()
                
                # Update status
                self.queue_status[queue_name] = {
                    "current_action": act_name,
                    "last_action": act_name,
                    "last_executed_at": now_ts,
                    "pending": queue_obj.qsize(),
                    "status": "Running"
                }
                self.save_queue_status_file()
                if self.event_server:
                    try:
                        asyncio.create_task(self.event_server.broadcast("QueueStatus", self.get_all_queues_status()))
                    except Exception:
                        pass

                try:
                    print(f"[Action Queue:{queue_name}] Executing action: {act_name}")
                    await self._execute_action_blocking(action, context_data)
                except Exception as e:
                    print(f"[Action Queue:{queue_name}] Error: {e}")
                finally:
                    try:
                        queue_obj.task_done()
                    except ValueError:
                        pass

                # Apply queue delay if configured
                cfg = self.get_queue_config(queue_name)
                delay = cfg.get("delay", 0.0)
                if delay > 0:
                    await asyncio.sleep(delay)

                # Reset status if empty
                cfg = self.get_queue_config(queue_name)
                is_paused_now = bool(cfg.get("paused", False))
                if queue_obj.empty() or is_paused_now:
                    self.queue_status[queue_name] = {
                        "current_action": None,
                        "last_action": act_name,
                        "last_executed_at": now_ts,
                        "pending": queue_obj.qsize(),
                        "status": "Paused" if is_paused_now else "Idle"
                    }
                    self.save_queue_status_file()
                    if self.event_server:
                        try:
                            asyncio.create_task(self.event_server.broadcast("QueueStatus", self.get_all_queues_status()))
                        except Exception:
                            pass
            except asyncio.CancelledError:
                break
            except Exception as e:
                print(f"[Action Queue:{queue_name}] Unexpected worker error: {e}")
                await asyncio.sleep(0.2)

    async def execute_action(self, action, context_data):
        """Dispatches an action to its assigned queue or executes in parallel."""
        queue_name = action.get('queue', 'Default') or 'Default'
        sub_actions = action.get('sub_actions', [])
        has_queue_control = any(sa.get('type') == 'queue_control' for sa in sub_actions)
        is_target_queue_paused = self.get_queue_config(queue_name).get("paused", False)
        
        # Parallel / async queue bypasses sequential queueing.
        # Also bypass if the action contains queue_control and its own assigned queue is paused,
        # so queue control actions (like Start/Resume/Stop/Clear) never deadlock waiting on a paused queue.
        if queue_name.lower() in ["parallel", "async", "none"] or (has_queue_control and is_target_queue_paused):
            act_name = action.get('name', 'Unknown')
            now_ts = time.time()
            self.queue_status["Parallel"] = {
                "current_action": act_name,
                "last_action": act_name,
                "last_executed_at": now_ts,
                "pending": 0,
                "status": "Running"
            }
            self.save_queue_status_file()
            async def _run_par():
                try:
                    await self._execute_action_blocking(action, context_data)
                finally:
                    self.queue_status["Parallel"] = {
                        "current_action": None,
                        "last_action": act_name,
                        "last_executed_at": now_ts,
                        "pending": 0,
                        "status": "Idle"
                    }
                    self.save_queue_status_file()
            asyncio.create_task(_run_par())
            return

        queue_obj = self.get_or_create_queue(queue_name)
        await queue_obj.put((action, context_data))
        self.save_queue_status_file()
        if self.event_server:
            try:
                asyncio.create_task(self.event_server.broadcast("QueueStatus", self.get_all_queues_status()))
            except Exception:
                pass

    async def _execute_action_blocking(self, action, context_data):
        sub_actions = action.get('sub_actions', [])
        
        # Safe copy of context for variable replacement
        ctx = context_data.copy() if context_data else {}
        ctx.pop("_break_action", None)
        q_name = action.get('queue', 'Default') or 'Default'
        ctx["_queue_name"] = q_name
        ctx["_is_parallel"] = q_name.lower() in ["parallel", "async", "none"]
        
        for idx, sa_config in enumerate(sub_actions):
            if ctx.get("_break_action"):
                print(f"[ActionEngine] Action '{action.get('name', 'Unknown')}' terminated early by conditional break.")
                break
            try:
                # If a queue_control pause/toggle/stop has duration=0 but is followed by delay + start/resume
                # in the same action (e.g. Alert Pause), infer the countdown duration for the Dashboard UI.
                ctx.pop("_inferred_pause_duration", None)
                if sa_config.get('type') == 'queue_control':
                    q_act = str(sa_config.get('queue_action', 'pause')).lower().strip()
                    try:
                        explicit_dur = float(sa_config.get('duration', 0) or 0)
                    except (ValueError, TypeError):
                        explicit_dur = 0.0
                    if explicit_dur <= 0 and q_act in ['pause', 'toggle', 'stop']:
                        delay_sum_sec = 0.0
                        found_resume = False
                        for next_sa in sub_actions[idx + 1:]:
                            nt = next_sa.get('type')
                            if nt == 'delay':
                                try:
                                    delay_sum_sec += float(next_sa.get('ms', 0) or 0) / 1000.0
                                except (ValueError, TypeError):
                                    pass
                            elif nt == 'queue_control':
                                nq_act = str(next_sa.get('queue_action', '')).lower().strip()
                                if nq_act in ['start', 'resume', 'toggle'] and delay_sum_sec > 0:
                                    found_resume = True
                                break
                        if found_resume and delay_sum_sec > 0:
                            ctx["_inferred_pause_duration"] = delay_sum_sec
                await self.execute_sub_action(sa_config, ctx)
            except Exception as e:
                print(f"[ActionEngine] Error in sub-action {sa_config.get('type')}: {e}")

    async def execute_sub_action(self, config, ctx):
        sa_type = config.get('type')
        
        # --- PROBABILITY CHECK ---
        probability = float(config.get('probability', 1.0))
        if probability < 1.0:
            roll = random.random() # 0.0 to 1.0
            if roll > probability:
                print(f"[ActionEngine] Skipping sub-action {sa_type} (Prob: {probability}, Roll: {roll:.2f})")
                return

        # --- LOGIC ---
        if sa_type == "delay":
            ms = config.get('ms', 0)
            await asyncio.sleep(ms / 1000.0)
            
        elif sa_type == "log":
            msg = self.replace_vars(config.get('message', ''), ctx)
            print(f"[Action Log] {msg}")

        # --- CHAT (Generic) ---
        elif sa_type == "twitch_chat": # Name is legacy but means "Send Chat"
            msg_raw = config.get('message', '')
            
            # Resolve %game% if needed
            if "%game%" in msg_raw and "user" in ctx:
                 if self.twitch:
                     print(f"[ActionEngine] Fetching game for {ctx['user']}...")
                     game = await self.twitch.get_user_last_game(ctx['user'])
                     ctx['game'] = game
                     print(f"[ActionEngine] Game found: {game}")
                 else:
                     ctx['game'] = "Unbekannt (Bot offline)"

            msg = self.replace_vars(msg_raw, ctx)
            platform = ctx.get('platform', 'twitch') # Default to twitch if unknown
            
            if platform == 'youtube' and self.youtube:
                 await self.youtube.send_chat_message(msg)
            elif self.twitch:
                # Assuming bot handles channel sending internally
                if self.twitch.connected_channels:
                    await self.twitch.connected_channels[0].send(msg)

        elif sa_type == "youtube_chat":
            msg_raw = config.get('message', '')
            msg = self.replace_vars(msg_raw, ctx)
            if self.youtube:
                await self.youtube.send_chat_message(msg)

        elif sa_type == "twitch_command":
            if self.twitch and self.twitch.connected_channels:
                cmd = config.get('command', 'Announce')
                target = self.replace_vars(config.get('target', ''), ctx).strip('@')
                message = self.replace_vars(config.get('message', ''), ctx)
                channel = self.twitch.connected_channels[0]
                
                try:
                    if cmd == "Announce":
                        await self.twitch.execute_announcement(message)
                    elif cmd == "Shoutout":
                        await self.twitch.execute_shoutout(target)
                    elif cmd == "Ban":
                        await self.twitch.execute_ban(target, message)
                    elif cmd == "Timeout":
                        duration = 600
                        try: duration = int(message)
                        except: pass
                        await self.twitch.execute_timeout(target, duration, message)
                    elif cmd == "VIP":
                        await self.twitch.execute_vip(target)
                    elif cmd == "Un-VIP":
                        await self.twitch.execute_unvip(target)
                    elif cmd == "Commercial":
                        duration = 30
                        try: duration = int(message)
                        except: pass
                        await self.twitch.execute_commercial(duration)
                    else:
                        print(f"[ActionEngine] Unknown Twitch Command: {cmd}")
                except Exception as e:
                    print(f"[ActionEngine] Error executing Twitch Command {cmd}: {e}")

        # --- TWITCH CLIPS ---
        elif sa_type == "twitch_create_clip":
            if self.twitch:
                print("[ActionEngine] Creating Twitch Clip...")
                clip_url = await self.twitch.create_clip()
                if clip_url:
                    # Optional: Post link to chat if requested
                    if config.get('post_to_chat', True):
                         msg = f"Clip erstellt: {clip_url}"
                         if self.twitch.connected_channels:
                             await self.twitch.connected_channels[0].send(msg)
            else:
                print("[ActionEngine] Twitch Bot not available for clip creation.")

        # --- TWITCH REWARD STATE ---
        elif sa_type in ["twitch_enable_reward", "twitch_disable_reward"]:
            if self.twitch:
                reward_title = self.replace_vars(config.get('reward_title', ''), ctx)
                is_enabled = (sa_type == "twitch_enable_reward")
                if reward_title:
                    print(f"[ActionEngine] Setze Reward-Status für '{reward_title}' auf {is_enabled}")
                    await self.twitch.set_reward_state_by_title(reward_title, is_enabled)
            else:
                print("[ActionEngine] Twitch Bot nicht verfügbar für Reward-Statusänderung.")

        # --- OBS ---
        elif sa_type == "obs_set_scene":
            scene = self.replace_vars(config.get('scene', ''), ctx)
            if self.obs:
                await self.obs.set_scene(scene)

        elif sa_type == "obs_set_source_visibility":
            scene = self.replace_vars(str(config.get('scene', '')), ctx).strip()
            source_name = self.replace_vars(str(config.get('source_name', '')), ctx).strip()
            state = str(config.get('state', 'on')).lower().strip()
            try:
                duration = float(config.get('duration', 0) or 0)
            except (ValueError, TypeError):
                duration = 0.0

            if self.obs and source_name:
                res = await self.obs.set_source_visibility(scene, source_name, state)
                if res and duration > 0:
                    container, _item_id, old_enabled, new_enabled = res
                    # Revert back after duration
                    revert_state = "off" if new_enabled else "on"
                    async def _revert_obs_source(sc=container, src=source_name, rev=revert_state, dur=duration):
                        await asyncio.sleep(dur)
                        await self.obs.set_source_visibility(sc, src, rev)
                        print(f"[OBS] Timer ({dur}s) expired -> Reverted source '{src}' in '{sc}' to {rev.upper()}.")
                    asyncio.create_task(_revert_obs_source())

        elif sa_type.startswith("obs_"):
            # Generic OBS delegation if possible, or specific handlers
            pass
            
        # --- C# EXECUTION (CROSS-PLATFORM COMPILER & CACHED RUNNER) ---
        elif sa_type == "execute_csharp":
            await self.csharp_runner.execute(config, ctx, self.replace_vars, self.variable_manager)

        # --- MEDIA ---
        elif sa_type == "play_sound":
            file_path = self.replace_vars(config.get('file', ''), ctx)
            device = config.get('device', None)
            base_vol = float(config.get('volume', 100)) / 100.0 # 0-100 logic
            is_parallel = bool(ctx.get('_is_parallel', False))
            
            final_vol = self.vol_sfx * base_vol
            
            if os.path.exists(file_path):
                 stop_epoch = self._stop_sounds_epoch
                 duration = await asyncio.to_thread(self.play_sound_sync, file_path, device, final_vol, is_parallel)
                 if duration and duration > 0:
                     self._schedule_ducking_restore(duration)
                     deadline = time.monotonic() + duration + 0.1
                     while time.monotonic() < deadline:
                         if self._stop_sounds_epoch != stop_epoch:
                             ctx["_break_action"] = True
                             print(f"[ActionEngine] play_sound abgebrochen durch stop_sounds -> Rest der Action wird übersprungen.")
                             break
                         await asyncio.sleep(min(0.25, max(0.01, deadline - time.monotonic())))
                     with self._audio_lock:
                         self._recalculate_ducking_locked()
            else:
                print(f"[ActionError] Sound file not found: {file_path}")

        elif sa_type == "elevenlabs_tts":
            if self.elevenlabs:
                text = self.replace_vars(config.get('text', ''), ctx)
                voice_id = self.replace_vars(config.get('voice_id', ''), ctx)
                model_id = config.get('model_id') or None
                device = config.get('device', None)
                base_vol = float(config.get('volume', 100)) / 100.0
                is_parallel = bool(ctx.get('_is_parallel', False))
                
                final_vol = self.vol_sfx * base_vol
                
                print(f"[ActionEngine] Generating TTS for: {text} (Voice: {voice_id})")
                path = await self.elevenlabs.generate_tts(text, voice_id, model_id=model_id)
                
                if path and os.path.exists(path):
                     stop_epoch = self._stop_sounds_epoch
                     # Getting duration and playing
                     duration = await asyncio.to_thread(self.play_sound_sync, path, device, final_vol, is_parallel)
                     
                     # Async cleanup task
                     async def cleanup():
                          await asyncio.sleep(max(2.0, (duration or 0) + 1.0)) # Wait until playback finished
                          try:
                              if os.path.exists(path):
                                  os.remove(path)
                                  print(f"[ActionEngine] Deleted TTS temp file: {path}")
                          except Exception as e:
                              print(f"[ActionEngine] Failed to delete TTS file: {e}")
                     asyncio.create_task(cleanup())
                     
                     if duration and duration > 0:
                         self._schedule_ducking_restore(duration)
                         deadline = time.monotonic() + duration + 0.1
                         while time.monotonic() < deadline:
                             if self._stop_sounds_epoch != stop_epoch:
                                 ctx["_break_action"] = True
                                 print(f"[ActionEngine] elevenlabs_tts abgebrochen durch stop_sounds -> Rest der Action wird übersprungen.")
                                 break
                             await asyncio.sleep(min(0.25, max(0.01, deadline - time.monotonic())))
                         with self._audio_lock:
                             self._recalculate_ducking_locked()
                else:
                     print("[ActionError] Failed to generate TTS audio.")
            else:
                print("[ActionError] Elevenlabs TTS not configured/enabled.")

        elif sa_type == "stop_sounds":
            self._stop_sounds_epoch += 1
            with self._audio_lock:
                if sa.get_init():
                    # Stop SFX/TTS channels without killing an actively running playlist
                    for entry in list(self._active_sounds):
                        try:
                            if entry.get("channel"):
                                entry["channel"].stop()
                        except Exception:
                            pass
                    self._active_sounds.clear()
                    # Also stop any remaining non-reserved channels (1..N-1)
                    try:
                        num_ch = sa.get_num_channels()
                        start_idx = 1 if (self.playlist_task is not None and self.playlist_channel is not None) else 0
                        for idx in range(start_idx, num_ch):
                            sa.Channel(idx).stop()
                    except Exception:
                        if self.playlist_task is None:
                            sa.stop()
                    self._recalculate_ducking_locked()
                    print("[Action] Stopped all SFX/TTS sounds.")
            if self.event_server:
                asyncio.create_task(self.event_server.broadcast("YouTubeStop", {}))
                
        elif sa_type == "playlist":
            folder = self.replace_vars(config.get('folder', ''), ctx)
            device = config.get('device', None)
            is_parallel = bool(ctx.get('_is_parallel', False))
            self.playlist_is_parallel = is_parallel
            
            # Update volume if provided in config
            if 'volume' in config:
                try:
                    self.vol_playlist = max(0.0, min(1.0, float(config['volume']) / 100.0))
                    print(f"[Playlist] Initial volume set to {self.vol_playlist:.2f}")
                except: pass
            
            if self.playlist_task:
                self.playlist_task.cancel()
            
            self.playlist_task = asyncio.create_task(self.run_playlist(folder, device))
            
        elif sa_type == "stop_playlist":
            if self.playlist_task:
                self.playlist_task.cancel()
                self.playlist_task = None
                print("[Action] Playlist stopped.")
                
                # Fadeout ONLY the dedicated playlist channel (do not kill SFX/TTS)
                with self._audio_lock:
                    if sa.get_init():
                        if self.playlist_channel is not None:
                            try:
                                self.playlist_channel.fadeout(1500)
                            except Exception:
                                pass
                        elif self.current_playlist_sound is not None:
                            try:
                                self.current_playlist_sound.fadeout(1500)
                            except Exception:
                                pass
                    self.current_playlist_sound = None
                    self.shorts_ducked = False
                    self.pre_duck_volume = None

        # --- YOUTUBE SHORTS ---
        elif sa_type == "youtube_random_short":
             if self.youtube:
                 vid_id = self.youtube.get_random_short()
                 print(f"[Debug] YT Short ID retrieved: {vid_id} (Type: {type(vid_id)})")
                 if vid_id:
                     print(f"[Action] Playing Short: {vid_id}")
                     
                     # Auto-Duck Playlist to 5% without overwriting self.vol_playlist
                     with self._audio_lock:
                         self.shorts_ducked = True
                         self.pre_duck_volume = self.vol_playlist
                         eff_target = min(0.05, self.vol_playlist)
                         print(f"[AutoDuck] Ducking playlist to {eff_target*100:.0f}% (was {self.vol_playlist*100:.0f}%)")
                         self._recalculate_ducking_locked()

                     # Broadcast to Overlay
                     print(f"[Debug] Broadcasting YouTubePlay event for {vid_id}")
                     await self.event_server.broadcast("YouTubePlay", {"videoId": vid_id})
                 else:
                     print("[Action] No Short found or cache empty.")
             else:
                 print("[Action] YouTube Bot not loaded.")



        # --- RANDOM ACTION GROUP ---
        elif sa_type == "random_action_group":
            targets = config.get('targets', [])
            if not targets: return
            
            roll = random.uniform(0, 100)
            cumulative = 0.0
            
            for t in targets:
                weight = float(t.get('weight', 0))
                if weight <= 0: continue
                cumulative += weight
                if roll <= cumulative:
                    sub_action_data = t.get('action')
                    if sub_action_data:
                        nested_type = sub_action_data.get('type', 'Unknown')
                        print(f"[ActionEngine] Randomly selected '{nested_type}' from group (Weight: {weight}%)")
                        await self.execute_sub_action(sub_action_data, ctx)
                    else:
                        print(f"[ActionEngine] Random target action missing.")
                    break

        # --- TRIGGER ACTION ---
        elif sa_type == "trigger_action":
            # ... (unchanged) ...
            target_name = config.get('action_name', '')
            found = next((a for a in self.actions if a.get('name') == target_name), None)
            if found:
                 target_ctx = ctx.copy()
                 custom_vars = config.get('variables')
                 if isinstance(custom_vars, dict):
                     for k, v in custom_vars.items():
                         target_ctx[k] = self.replace_vars(v, ctx)
                 
                 v_name = config.get('var_name', '').strip()
                 v_value = config.get('var_value', '')
                 if v_name:
                     target_ctx[v_name] = self.replace_vars(v_value, ctx)
                     
                 asyncio.create_task(self.execute_action(found, target_ctx))
            else:
                 print(f"[Action] Trigger target '{target_name}' not found.")

        # --- SET ACTION STATE ---
        elif sa_type == "set_action_state":
            target_name = config.get('action_name', '')
            state = config.get('state', 'toggle') # on, off, toggle
            duration = int(config.get('duration', 0))
            
            target = next((a for a in self.actions if a.get('name') == target_name), None)
            
            if target:
                old_state = target.get('enabled', True)
                new_state = old_state
                
                if state == "on": new_state = True
                elif state == "off": new_state = False
                elif state == "toggle": new_state = not old_state
                
                if self._update_action_state(target_name, new_state):
                    # Duration Timer
                    if duration > 0:
                        async def revert():
                            await asyncio.sleep(duration)
                            self._update_action_state(target_name, old_state)
                            print(f"[Action] Timer expired. Action '{target_name}' reverted.")
                        
                        asyncio.create_task(revert())
            else:
                print(f"[Action] Action '{target_name}' not found.")

        # --- QUEUE CONTROL ---
        elif sa_type == "queue_control":
            raw_target = self.replace_vars(str(config.get('queue_name', 'Default')), ctx).strip() or 'Default'
            q_action = str(config.get('queue_action', 'pause')).lower().strip()
            try:
                duration = float(config.get('duration', 0) or 0)
            except (ValueError, TypeError):
                duration = 0.0
            inferred_dur = float(ctx.get("_inferred_pause_duration", 0.0) or 0.0) if isinstance(ctx, dict) else 0.0
            ui_duration = duration if duration > 0 else inferred_dur

            # Resolve target queue(s)
            if raw_target.lower() in ["all", "alle", "alle queues", "*"]:
                known_queues = {"Default", "TTS", "Overlays", "SoundFX"}
                known_queues.update(self.queues.keys())
                known_queues.update(self.queue_configs.keys())
                known_queues.update(self.queue_status.keys())
                for a in self.actions:
                    aq = a.get('queue', 'Default') or 'Default'
                    if aq:
                        known_queues.add(aq)
                target_queues = sorted(
                    q for q in known_queues
                    if q.lower() not in ["parallel", "async", "none"]
                )
            else:
                target_queues = [raw_target]

            for q_name in target_queues:
                if q_name.lower() in ["parallel", "async", "none"]:
                    continue
                self.get_or_create_queue(q_name)
                cfg = self.get_queue_config(q_name)
                old_paused = cfg.get("paused", False)

                if q_action in ["start", "resume"]:
                    self.set_queue_config(q_name, paused=False, paused_until=None)
                    print(f"[ActionEngine] Queue '{q_name}' started/resumed.")
                    if duration > 0:
                        async def _revert_start(qn=q_name):
                            await asyncio.sleep(duration)
                            self.set_queue_config(qn, paused=True, paused_until=None)
                            print(f"[ActionEngine] Queue '{qn}' timer expired ({duration}s) -> Paused.")
                        asyncio.create_task(_revert_start())

                elif q_action == "pause":
                    p_until = (time.time() + ui_duration) if ui_duration > 0 else None
                    self.set_queue_config(q_name, paused=True, paused_until=p_until)
                    print(f"[ActionEngine] Queue '{q_name}' paused.")
                    if duration > 0:
                        async def _revert_pause(qn=q_name, expected_until=p_until):
                            await asyncio.sleep(duration)
                            if self.get_queue_config(qn).get("paused_until") == expected_until:
                                self.set_queue_config(qn, paused=False, paused_until=None)
                                print(f"[ActionEngine] Queue '{qn}' timer expired ({duration}s) -> Resumed.")
                        asyncio.create_task(_revert_pause())

                elif q_action == "toggle":
                    new_paused = not old_paused
                    p_until = (time.time() + ui_duration) if (new_paused and ui_duration > 0) else None
                    self.set_queue_config(q_name, paused=new_paused, paused_until=p_until)
                    print(f"[ActionEngine] Queue '{q_name}' toggled -> {'Paused' if new_paused else 'Running/Idle'}.")
                    if duration > 0:
                        async def _revert_toggle(qn=q_name, rev_state=old_paused):
                            await asyncio.sleep(duration)
                            self.set_queue_config(qn, paused=rev_state, paused_until=None)
                            print(f"[ActionEngine] Queue '{qn}' timer expired ({duration}s) -> Reverted to {'Paused' if rev_state else 'Running/Idle'}.")
                        asyncio.create_task(_revert_toggle())

                elif q_action == "stop":
                    p_until = (time.time() + ui_duration) if ui_duration > 0 else None
                    self.clear_queue(q_name)
                    self.set_queue_config(q_name, paused=True, paused_until=p_until)
                    print(f"[ActionEngine] Queue '{q_name}' stopped (paused & cleared).")
                    if duration > 0:
                        async def _revert_stop(qn=q_name, expected_until=p_until):
                            await asyncio.sleep(duration)
                            if self.get_queue_config(qn).get("paused_until") == expected_until:
                                self.set_queue_config(qn, paused=False, paused_until=None)
                                print(f"[ActionEngine] Queue '{qn}' stop timer expired ({duration}s) -> Resumed.")
                        asyncio.create_task(_revert_stop())

                elif q_action == "clear":
                    self.clear_queue(q_name)
                    print(f"[ActionEngine] Queue '{q_name}' cleared.")

                elif q_action == "set_delay":
                    try:
                        delay_val = max(0.0, float(self.replace_vars(str(config.get('queue_delay', 0.0)), ctx)))
                    except (ValueError, TypeError):
                        delay_val = 0.0
                    self.set_queue_config(q_name, delay=delay_val)
                    print(f"[ActionEngine] Queue '{q_name}' delay set to {delay_val}s.")

        # --- GLOBAL VARIABLES (STREAMER.BOT STYLE) ---
        elif sa_type == "global_set":
            var_name = self.replace_vars(str(config.get('var_name', '')), ctx).strip()
            if not var_name:
                print("[ActionEngine] global_set skipped: no variable name configured.")
                return
            operation = str(config.get('operation', 'set')).lower().strip()
            raw_val = self.replace_vars(str(config.get('value', '')), ctx)
            scope = str(config.get('scope', 'global')).lower().strip()
            target_user = self.replace_vars(str(config.get('target_user', '') or ctx.get('user', '')), ctx).strip()
            persisted = bool(config.get('persisted', True))

            new_val = self.variable_manager.modify_var(
                name=var_name,
                operation=operation,
                value=raw_val,
                scope=scope,
                user=target_user,
                persisted=persisted
            )
            ctx[var_name] = new_val
            dest_var = self.replace_vars(str(config.get('dest_var', '')), ctx).strip()
            if dest_var:
                ctx[dest_var] = new_val
            print(f"[ActionEngine] GlobalVar ({scope}, persisted={persisted}): {var_name} [{operation}] -> {new_val}")

        elif sa_type == "global_get":
            var_name = self.replace_vars(str(config.get('var_name', '')), ctx).strip()
            if not var_name:
                return
            dest_var = self.replace_vars(str(config.get('dest_var', '')), ctx).strip() or var_name
            default_val = self.replace_vars(str(config.get('default_value', '')), ctx)
            scope = str(config.get('scope', 'global')).lower().strip()
            target_user = self.replace_vars(str(config.get('target_user', '') or ctx.get('user', '')), ctx).strip()
            persisted_cfg = config.get('persisted', None)
            if isinstance(persisted_cfg, str):
                if persisted_cfg.lower() == "true":
                    persisted_cfg = True
                elif persisted_cfg.lower() == "false":
                    persisted_cfg = False
                else:
                    persisted_cfg = None

            val = self.variable_manager.get_var(
                name=var_name,
                default=default_val,
                scope=scope,
                user=target_user,
                persisted=persisted_cfg
            )
            ctx[dest_var] = val
            print(f"[ActionEngine] Read GlobalVar '{var_name}' ({scope}) into %{dest_var}% = {val}")

        elif sa_type == "logic_if":
            var_name = self.replace_vars(str(config.get('var_name', '')), ctx).strip()
            scope = str(config.get('scope', 'global')).lower().strip()
            operator = str(config.get('operator', '==')).strip()
            compare_val = self.replace_vars(str(config.get('compare_value', '')), ctx)
            target_user = self.replace_vars(str(config.get('target_user', '') or ctx.get('user', '')), ctx).strip()

            if scope == "local":
                left_val = ctx.get(var_name, "")
            elif scope == "user":
                left_val = self.variable_manager.get_var(var_name, default=ctx.get(var_name, ""), scope="user", user=target_user)
            else:
                left_val = self.variable_manager.get_var(var_name, default=ctx.get(var_name, ""), scope="global")

            matched = self.variable_manager.evaluate_condition(left_val, operator, compare_val)
            print(f"[ActionEngine] Condition If ({var_name} [{left_val}] {operator} [{compare_val}]) -> {matched}")

            branch_action = str(config.get('then_do' if matched else 'else_do', 'continue')).lower().strip()
            branch_target = self.replace_vars(str(config.get('then_target' if matched else 'else_target', '')), ctx).strip()

            if branch_action == "break":
                ctx["_break_action"] = True
            elif branch_action == "trigger_action" and branch_target:
                found = next((a for a in self.actions if a.get('name') == branch_target), None)
                if found:
                    asyncio.create_task(self.execute_action(found, ctx.copy()))
                else:
                    print(f"[ActionEngine] logic_if target action '{branch_target}' not found.")
            elif branch_action == "chat" and branch_target:
                await self.execute_sub_action({"type": "twitch_chat", "message": branch_target}, ctx)

        # --- VOLUME CONTROL ---
        elif sa_type == "set_volume":
            target = config.get('target', 'sfx') # sfx or playlist
            mode = config.get('mode', 'set') # set or adjust
            val = float(config.get('value', 0.5))
            
            print(f"[Debug] set_volume triggered: target={target}, mode={mode}, val={val}")

            # Logic helper
            def calc_new_vol(current, m, v):
                if m == 'set': return max(0.0, min(1.0, v))
                else: return max(0.0, min(1.0, current + v))

            if target == 'sfx':
                old = self.vol_sfx
                self.vol_sfx = calc_new_vol(self.vol_sfx, mode, val)
                print(f"[Volume] SFX changed {old:.2f} -> {self.vol_sfx:.2f}")
            elif target == 'playlist':
                with self._audio_lock:
                    old = self.vol_playlist
                    self.vol_playlist = calc_new_vol(self.vol_playlist, mode, val)
                    print(f"[Volume] Playlist changed {old:.2f} -> {self.vol_playlist:.2f}")
                    self._recalculate_ducking_locked()

    def _schedule_ducking_restore(self, duration: float):
        """Schedules a ducking recalculation shortly after a sound finishes."""
        async def _restore():
            await asyncio.sleep(max(0.05, float(duration)) + 0.15)
            with self._audio_lock:
                self._recalculate_ducking_locked()
        try:
            asyncio.create_task(_restore())
        except RuntimeError:
            pass

    def _recalculate_ducking_locked(self):
        """
        Recalculates effective volumes for the playlist and active parallel SFX/TTS channels.
        Must be called while holding self._audio_lock.
        - Playlist (in Parallel queue): ducked by 50% while any SFX/TTS is playing (or 5% during YT Shorts).
        - Parallel SFX/TTS: already-playing parallel sounds are ducked by 50% when another sound overlaps.
        """
        if not sa.get_init():
            self._active_sounds.clear()
            return

        # 1. Prune finished channels
        alive = []
        for entry in self._active_sounds:
            ch = entry.get("channel")
            try:
                if ch is not None and ch.get_busy():
                    alive.append(entry)
            except Exception:
                pass
        self._active_sounds = alive

        duck_factor = max(0.0, min(1.0, (100.0 - float(self.parallel_ducking_reduction)) / 100.0))

        # 2. Playlist effective volume (apply directly on Sound object + keep channel at 1.0 for maximum SDL2 reliability)
        if self.shorts_ducked:
            eff_pl = min(0.05, self.vol_playlist)
        elif self.parallel_ducking_enabled and self.playlist_is_parallel and len(self._active_sounds) > 0:
            eff_pl = self.vol_playlist * duck_factor
        else:
            eff_pl = self.vol_playlist
        eff_pl = max(0.0, min(1.0, eff_pl))

        if self.current_playlist_sound is not None:
            try:
                self.current_playlist_sound.set_volume(eff_pl)
            except Exception:
                pass
        if self.playlist_channel is not None:
            try:
                # Keep channel at 1.0 when Sound controls volume, or set channel directly as fallback
                self.playlist_channel.set_volume(1.0 if self.current_playlist_sound is not None else eff_pl)
            except Exception:
                pass

        # 3. Parallel SFX/TTS ducking when another sound overlaps
        if len(self._active_sounds) >= 2 and self.parallel_ducking_enabled:
            max_id = max(e["id"] for e in self._active_sounds)
            for entry in self._active_sounds:
                try:
                    base = entry["base_vol"]
                    eff = max(0.0, min(1.0, base * duck_factor)) if (entry.get("is_parallel") and entry["id"] < max_id) else max(0.0, min(1.0, base))
                    if entry.get("sound") is not None:
                        entry["sound"].set_volume(eff)
                        entry["channel"].set_volume(1.0)
                    else:
                        entry["channel"].set_volume(eff)
                except Exception:
                    pass
        else:
            for entry in self._active_sounds:
                try:
                    eff = max(0.0, min(1.0, entry["base_vol"]))
                    if entry.get("sound") is not None:
                        entry["sound"].set_volume(eff)
                        entry["channel"].set_volume(1.0)
                    else:
                        entry["channel"].set_volume(eff)
                except Exception:
                    pass

    def _init_mixer_channels_locked(self):
        """Configures mixer channels with Channel(0) exclusively reserved for playlist playback."""
        try:
            sa.set_num_channels(16)
            sa.set_reserved(1)
            self.playlist_channel = sa.Channel(0)
        except Exception as e:
            print(f"[Audio] Warnung beim Reservieren des Playlist-Kanals: {e}")
            self.playlist_channel = None

    def _resolve_target_audio_device_locked(self, device_name):
        """Resolves global override, virtual device, Cloud Sync mapping, and SDL2 device name matching."""
        target = device_name

        # 1. Global override takes priority if configured
        if self.global_audio_device:
            if self.global_audio_device == "__VIRTUAL__":
                if self.virtual_device_enabled:
                    ok, desc_or_err = ensure_virtual_sink(VIRTUAL_SINK_NAME, self.virtual_device_name)
                    if ok:
                        self.virtual_device_name = desc_or_err
                        target = self.virtual_device_name
                    else:
                        print(f"[Audio] Virtuelles Gerät Fallback auf Default: {desc_or_err}")
                        target = "Default"
                else:
                    target = self.virtual_device_name
            else:
                target = self.global_audio_device
        else:
            # 2. Cross-OS Cloud Sync device mapping
            if hasattr(self, 'sync_manager') and self.sync_manager and target:
                target = self.sync_manager.map_audio_device(target)

        if not target or target == "Default":
            return "Default"

        # 3. Match against SDL2 device list so minor naming differences don't fail
        try:
            if not pygame.get_init():
                pygame.init()
            available = sdl_audio.get_audio_device_names(False)
            if available:
                target = match_sdl_audio_device(target, available)
        except Exception:
            pass

        return target

    async def run_playlist(self, folder, device=None):
        print(f"[Playlist] Starting playlist from {folder} on {device or 'Default'} (Parallel={self.playlist_is_parallel})")
        consecutive_errors = 0
        try:
            while True:
                if not os.path.exists(folder):
                    print(f"[Playlist] Folder not found: {folder}")
                    break
                
                # Scan
                files = [f for f in os.listdir(folder) if f.lower().endswith(('.mp3', '.wav', '.ogg'))]
                if not files:
                    print("[Playlist] No files found.")
                    break
                    
                # Pick Random
                choice = random.choice(files)
                full_path = os.path.join(folder, choice)
                
                # Play & Get Duration
                duration = await asyncio.to_thread(self.play_sound_get_duration, full_path, device, self.vol_playlist)
                
                if not duration or duration <= 0:
                    consecutive_errors += 1
                    print(f"[Playlist] Track '{choice}' konnte nicht abgespielt werden ({consecutive_errors}/5).")
                    if consecutive_errors >= 5:
                        print("[Playlist] Zu viele Fehler hintereinander – Playlist wird gestoppt.")
                        break
                    await asyncio.sleep(2.0)
                    continue

                consecutive_errors = 0
                await asyncio.sleep(duration)
                
        except asyncio.CancelledError:
            pass
        except Exception as e:
            print(f"[Playlist] Error: {e}")

    def play_sound_get_duration(self, path, device=None, volume=1.0):
        with self._audio_lock:
            try:
                self._ensure_audio_device_locked(device, is_playlist=True)
                snd = sa.Sound(path)
                snd.set_volume(1.0)
                if self.playlist_channel is None and sa.get_init():
                    self._init_mixer_channels_locked()
                if self.playlist_channel is not None:
                    self.playlist_channel.play(snd)
                else:
                    snd.play()
                
                # Store reference for volume control & apply current ducking state
                self.current_playlist_sound = snd
                self._recalculate_ducking_locked()
                
                return snd.get_length()
            except Exception as e:
                print(f"[Playlist] Fehler beim Abspielen von {os.path.basename(path)}: {e}")
                return 0

    def _ensure_audio_device(self, device_name, is_playlist=False):
        with self._audio_lock:
            self._ensure_audio_device_locked(device_name, is_playlist=is_playlist)

    def _ensure_audio_device_locked(self, device_name, is_playlist=False):
        """Initializes mixer with specific device if changed without killing an active playlist."""
        resolved = self._resolve_target_audio_device_locked(device_name)

        if resolved == "Default" and device_name is None and not self.global_audio_device:
            if not sa.get_init():
                try:
                    sa.init()
                    self.current_audio_device = 'Default'
                    self._init_mixer_channels_locked()
                except Exception as e:
                    print(f"[Audio] Failed to init default device: {e}")
            return # Keep current

        # Check if playlist is currently playing on the active mixer
        playlist_playing = False
        if sa.get_init() and self.playlist_channel is not None:
            try:
                playlist_playing = bool(self.playlist_channel.get_busy())
            except Exception:
                playlist_playing = False

        # If device changed or mixer not init
        if not sa.get_init() or self.current_audio_device != resolved:
            if sa.get_init():
                # Never tear down the mixer while a playlist is actively playing!
                if playlist_playing and not is_playlist:
                    print(
                        f"[Audio] Playlist läuft auf '{self.current_audio_device}' – "
                        f"spiele Sound ebenfalls dort ab statt auf '{resolved}', um die Playlist nicht zu beenden."
                    )
                    return
                sa.quit()
                self.playlist_channel = None
                self._active_sounds.clear()
                print(f"[Audio] Switching device to: {resolved}")
            
            try:
                dev = resolved if resolved != 'Default' else None
                sa.init(devicename=dev)
                self.current_audio_device = resolved
                self._init_mixer_channels_locked()
            except Exception as e:
                print(f"[Audio] Failed to init device {resolved}: {e}. Fallback to default.")
                sa.init()
                self.current_audio_device = 'Default'
                self._init_mixer_channels_locked()

    def replace_vars(self, text, ctx):
        if not isinstance(text, str): return text
        if hasattr(self, 'variable_manager') and self.variable_manager:
            return self.variable_manager.replace_in_text(text, ctx)
        for k, v in (ctx or {}).items():
            text = text.replace(f"%{k}%", str(v))
        return text

    def play_sound_sync(self, path, device=None, volume=1.0, is_parallel=False):
        with self._audio_lock:
            try:
                print(f"[Debug] play_sound_sync: {os.path.basename(path)} @ {volume:.2f} (Parallel={is_parallel})")
                self._ensure_audio_device_locked(device, is_playlist=False)
                
                # Use Sound object on a non-reserved channel (Channel 0 is reserved for playlist)
                sound = sa.Sound(path)
                sound.set_volume(1.0)
                ch = sa.find_channel(False)
                if ch is None:
                    ch = sa.find_channel(True)
                if ch is not None:
                    ch.set_volume(max(0.0, min(1.0, volume)))
                    ch.play(sound)
                    self._sound_seq += 1
                    self._active_sounds.append({
                        "id": self._sound_seq,
                        "channel": ch,
                        "sound": sound,
                        "base_vol": max(0.0, min(1.0, volume)),
                        "is_parallel": bool(is_parallel),
                    })
                    self._recalculate_ducking_locked()
                else:
                    sound.set_volume(max(0.0, min(1.0, volume)))
                    sound.play()
                self.current_sfx_sound = sound
                
                return sound.get_length()
                
            except Exception as e:
                print(f"[Sound Error] Failed to play {os.path.basename(path)}: {e}")
                if "mpg123" in str(e) or "unrecognized" in str(e):
                     print("[Hint] The file might be corrupted or renamed incorrectly (e.g. mp3 extension on a wav file). Try converting it.")
                return 0.0

