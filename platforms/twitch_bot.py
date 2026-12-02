from twitchio.ext import commands, pubsub, eventsub
import datetime
import os
import json
import asyncio
import webbrowser
from core.auth import perform_twitch_oauth_flow, validate_twitch_token, refresh_twitch_token

async def setup_twitch_token(config):
    # ... (unchanged) ...
    """
    Handhabt den OAuth Flow für Twitch.
    Gibt einen gültigen Access Token zurück string.
    """
    # 1. Legacy Check
    if 'token' in config and config['token'].startswith('oauth:'):
        return config['token']

    # 2. OAuth Check
    client_id = config.get('client_id')
    client_secret = config.get('client_secret')
    token_file = config.get('token_file', 'token_twitch.json')
    
    if not client_id or not client_secret:
        # print("[Twitch] FEHLER: Weder 'token' noch 'client_id'/'client_secret' konfiguriert.")
        return None

    # Token laden/prüfen
    creds = None
    if os.path.exists(token_file):
        try:
            with open(token_file, 'r') as f:
                creds = json.load(f)
        except:
            pass

    if creds:
        # Check validity
        access_token = creds.get('access_token')
        refresh_token = creds.get('refresh_token')
        
        if access_token:
            while True:
                try:
                    print("[Twitch] Prüfe Token-Gültigkeit...")
                    validation = await validate_twitch_token(access_token)
                    
                    if validation:
                        print(f"[Twitch] Token ist gültig (Expires in: {validation.get('expires_in')}s)")
                        return access_token
                    else:
                        print("[Twitch] Token abgelaufen oder ungültig.")
                        
                        # Versuche Refresh
                        if refresh_token:
                            print("[Twitch] Versuche Token-Refresh...")
                            new_creds = await refresh_twitch_token(client_id, client_secret, refresh_token)
                            
                            # Neue Daten speichern (Merge old creds to keep refresh_token if not in new)
                            updated_creds = creds.copy()
                            updated_creds.update(new_creds)
                            
                            with open(token_file, 'w') as f:
                                json.dump(updated_creds, f)
                                
                            print("[Twitch] Token erfolgreich aktualisiert!")
                            return new_creds.get('access_token')
                        else:
                            print("[Twitch] Kein Refresh Token vorhanden.")
                            break
                except ConnectionError as e:
                    print(f"[Twitch] Netzwerkfehler beim Token-Check. Warte 5 Sekunden auf Internetverbindung...")
                    await asyncio.sleep(5)
                except Exception as e:
                    print(f"[Twitch] Token Refresh fehlgeschlagen: {e}")
                    import traceback
                    with open("twitch_auth_error.log", "w") as f:
                        f.write(traceback.format_exc())
                    break
    
    # Fallback: Neuer Browser Login, wenn alles fehlschlägt
    print("[Twitch] Kein gültiger Token. Starte Browser-Login...")
    try:
        redirect_uri = config.get('redirect_uri', 'http://localhost:3000')
        creds = await perform_twitch_oauth_flow(client_id, client_secret, redirect_uri=redirect_uri)
        if creds:
            with open(token_file, 'w') as f:
                json.dump(creds, f)
            return creds.get('access_token')
    except Exception as e:
        print(f"[Twitch] Auto-Login fehlgeschlagen: {e}")
        return None
    
    return None

class TwitchBot(commands.Bot):
    def __init__(self, token, config, event_server):
        self.event_server = event_server
        self.channel_name = config['channel']
        
        # Initialisierung der TwitchIO Elternklasse
        super().__init__(
            token=token,
            client_id=config.get('client_id'), # Wichtig für API Calls
            client_secret=config.get('client_secret'),
            prefix='!',
            initial_channels=[self.channel_name]
        )
        self.is_ready = False
        # Callback registrieren für ausgehende Nachrichten vom Dashboard
        self.event_server.add_message_handler(self.on_dashboard_message)
        
        self.is_ready = False
        self.channel_id = None
        self._joined_channels = []
        # Cache für Badges
        self.badge_map = {}
        # Cache für Kanal-Logos & Namen (room_id -> {"name": str, "logo": str})
        self.room_info_cache = {}
        self._room_info_fail_ts = {}
        self._dedup_bits_ts = {}

        # First Words Cache (Session based, persisted with 6h TTL so mid-stream restarts don't re-trigger late)
        self._seen_users_file = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".twitch_seen_users.json")
        self.seen_users = set()
        self._load_seen_users()

        # EventSub (Twitch's modern replacement for deprecated PubSub)
        try:
            self.eventsub = eventsub.EventSubWSClient(self)
        except Exception as e:
            self.eventsub = None
            print(f"[Twitch] EventSubWSClient Init Fehler: {e}")

        # PubSub (Legacy Fallback)
        self.pubsub = pubsub.PubSubPool(self)

    def _load_seen_users(self, ttl_seconds: int = 6 * 3600):
        """Loads recently seen users if updated within ttl_seconds (prevents duplicate late First Messages on bot restart)."""
        try:
            if not os.path.exists(self._seen_users_file):
                return
            with open(self._seen_users_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                return
            if str(data.get("channel", "")).lower() != str(self.channel_name or "").lower():
                return
            updated_at = float(data.get("updated_at", 0) or 0)
            now = datetime.datetime.now().timestamp()
            if (now - updated_at) <= ttl_seconds:
                users = data.get("users", [])
                if isinstance(users, list):
                    self.seen_users = set(str(u) for u in users if u)
                    if self.seen_users:
                        print(f"[Twitch] {len(self.seen_users)} bekannte Chatter aus laufender Session geladen.")
        except Exception:
            pass

    def _save_seen_users(self):
        try:
            payload = {
                "channel": self.channel_name,
                "updated_at": datetime.datetime.now().timestamp(),
                "users": list(self.seen_users),
            }
            tmp = self._seen_users_file + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(payload, f)
            os.replace(tmp, self._seen_users_file)
        except Exception:
            pass

    def reset_seen_users(self):
        """Clears seen_users (e.g. when a new Twitch stream goes live)."""
        self.seen_users.clear()
        self._save_seen_users()
        print("[Twitch] First-Message Session-Cache zurückgesetzt.")

    async def _resolve_room_info(self, room_id: str) -> dict:
        """Resolves a Twitch broadcaster/room ID to its display name and profile_image_url (cached, non-blocking timeout)."""
        if not room_id:
            return {"name": self.channel_name, "logo": ""}
        rid = str(room_id)
        if rid in self.room_info_cache:
            return self.room_info_cache[rid]

        info = {"name": self.channel_name if rid == str(self.channel_id) else rid, "logo": ""}
        now = datetime.datetime.now().timestamp()
        # Avoid repeatedly stalling chat if Twitch API failed recently for this room_id
        if now - self._room_info_fail_ts.get(rid, 0) < 60.0:
            return info

        try:
            import aiohttp
            headers = {
                "Client-Id": self._http.client_id,
                "Authorization": f"Bearer {self._http.token.replace('oauth:', '')}"
            }
            url = f"https://api.twitch.tv/helix/users?id={rid}"
            timeout = aiohttp.ClientTimeout(total=2.0)
            async with self._http.session.get(url, headers=headers, timeout=timeout) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    users = data.get("data", [])
                    if users:
                        u = users[0]
                        info = {
                            "name": u.get("display_name") or u.get("login") or rid,
                            "logo": u.get("profile_image_url") or ""
                        }
                        self.room_info_cache[rid] = info
                        return info
            self._room_info_fail_ts[rid] = now
        except Exception as e:
            self._room_info_fail_ts[rid] = now
            print(f"[Twitch] Error resolving room info for {rid}: {e}")
        return info

    async def event_eventsub_notification_channel_reward_redeem(self, payload: eventsub.NotificationEvent):
        """Wird aufgerufen wenn Channel Points via EventSub eingelöst wurden"""
        try:
            event = payload.data
            user_name = event.user.name if hasattr(event.user, 'name') else str(event.user)
            print(f"[Twitch EventSub] Redemption: {event.reward.title} by {user_name}")

            data = {
                "reward_title": event.reward.title,
                "reward_cost": event.reward.cost,
                "user": user_name,
                "input": event.input or "",
                "status": event.status, # FULFILLED or UNFULFILLED
                "timestamp": str(datetime.datetime.now()),
                "redemption_id": event.id,
                "reward_id": event.reward.id
            }

            await self.event_server.broadcast("TwitchRedemption", data)

        except Exception as e:
            print(f"[Twitch EventSub Error] {e}")

    async def event_eventsub_notification_stream_start(self, payload: eventsub.NotificationEvent):
        """Wird aufgerufen wenn der Twitch Stream online geht (stream.online)."""
        try:
            self.reset_seen_users()
            event = payload.data
            bc_name = event.broadcaster.name if hasattr(event, 'broadcaster') and event.broadcaster else self.channel_name
            s_type = getattr(event, 'type', 'live') or 'live'
            print(f"[Twitch EventSub] Stream gestartet: {bc_name} ({s_type})")
            data = {
                "type": "twitch_stream_start",
                "user": bc_name,
                "broadcaster": bc_name,
                "stream_type": s_type,
                "message": f"🟢 Twitch Stream von {bc_name} ist jetzt LIVE!"
            }
            await self.event_server.broadcast("SystemEvent", data)
        except Exception as e:
            print(f"[Twitch EventSub StreamStart Error] {e}")

    async def event_eventsub_notification_stream_end(self, payload: eventsub.NotificationEvent):
        """Wird aufgerufen wenn der Twitch Stream beendet wird (stream.offline)."""
        try:
            event = payload.data
            bc_name = event.broadcaster.name if hasattr(event, 'broadcaster') and event.broadcaster else self.channel_name
            print(f"[Twitch EventSub] Stream beendet: {bc_name}")
            data = {
                "type": "twitch_stream_end",
                "user": bc_name,
                "broadcaster": bc_name,
                "message": f"🔴 Twitch Stream von {bc_name} wurde beendet."
            }
            await self.event_server.broadcast("SystemEvent", data)
        except Exception as e:
            print(f"[Twitch EventSub StreamEnd Error] {e}")

    async def event_eventsub_notification_followV2(self, payload: eventsub.NotificationEvent):
        """Wird aufgerufen bei einem neuen Follower auf Twitch (channel.follow v2)."""
        try:
            event = payload.data
            user_name = event.user.name if hasattr(event, 'user') and event.user else "Jemand"
            print(f"[Twitch EventSub] Neuer Follower: {user_name}")
            data = {
                "type": "twitch_follow",
                "user": user_name,
                "message": f"❤️ {user_name} folgt jetzt dem Kanal!"
            }
            await self.event_server.broadcast("SystemEvent", data)
        except Exception as e:
            print(f"[Twitch EventSub Follow Error] {e}")

    async def event_eventsub_notification_cheer(self, payload: eventsub.NotificationEvent):
        """Wird aufgerufen wenn Bits gecheert werden (channel.cheer)."""
        try:
            event = payload.data
            is_anon = getattr(event, 'is_anonymous', False)
            user_name = "Anonym" if is_anon else (event.user.name if hasattr(event, 'user') and event.user else "Jemand")
            bits_count = int(getattr(event, 'bits', 0) or 0)
            cheer_msg = getattr(event, 'message', '') or ''
            now = datetime.datetime.now().timestamp()
            dedup_key = f"{user_name.lower()}:{bits_count}"
            if now - self._dedup_bits_ts.get(dedup_key, 0) < 4.0:
                return
            self._dedup_bits_ts[dedup_key] = now

            print(f"[Twitch EventSub] Cheer: {user_name} ({bits_count} Bits): {cheer_msg}")
            data = {
                "type": "twitch_bits",
                "user": user_name,
                "bits": bits_count,
                "user_message": cheer_msg,
                "message": f"💎 {user_name} hat {bits_count} Bits gesendet! {cheer_msg}".strip()
            }
            await self.event_server.broadcast("SystemEvent", data)
        except Exception as e:
            print(f"[Twitch EventSub Cheer Error] {e}")


    async def event_pubsub_channel_points(self, event: pubsub.PubSubChannelPointsMessage):
        """Wird aufgerufen wenn Channel Points eingelöst wurden"""
        try:
            print(f"[Twitch PubSub] Redemption: {event.reward.title} by {event.user.name}")
            
            data = {
                "reward_title": event.reward.title,
                "reward_cost": event.reward.cost,
                "user": event.user.name,
                "input": event.input,
                "status": event.status, # FULFILLED or UNFULFILLED
                "timestamp": str(datetime.datetime.now()),
                "redemption_id": event.id,
                "reward_id": event.reward.id
            }
            
            await self.event_server.broadcast("TwitchRedemption", data)
            
        except Exception as e:
            print(f"[Twitch PubSub Error] {e}")

    async def refund_redemption(self, redemption_id, reward_id):
        """Erstattet eine Kanalpunkte-Einlösung (Status -> CANCELED)"""
        if not self.channel_id: 
            print("[Twitch Refund] Kein Channel ID vorhanden.")
            return

        try:
            print(f"[Twitch] Erstatte Reward (ID: {redemption_id})...")
            headers = {
                "Client-Id": self._http.client_id,
                "Authorization": f"Bearer {self._http.token.replace('oauth:', '')}",
                "Content-Type": "application/json"
            }
            url = f"https://api.twitch.tv/helix/channel_points/custom_rewards/redemptions?broadcaster_id={self.channel_id}&reward_id={reward_id}&id={redemption_id}"
            
            body = {"status": "CANCELED"}
            
            async with self._http.session.patch(url, headers=headers, json=body) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    # data['data'][0]['status'] should be 'CANCELED'
                    print(f"[Twitch Refund] Erfolgreich erstattet.")
                else:
                    text = await resp.text()
                    print(f"[Twitch Refund] Fehler: {resp.status} - {text}")
        except Exception as e:
            print(f"[Twitch Refund] Exception: {e}")

    async def update_reward_cooldown(self, reward_id, cooldown_seconds):
        """Setzt den Global Cooldown eines Rewards"""
        if not self.channel_id: return

        try:
            headers = {
                "Client-Id": self._http.client_id,
                "Authorization": f"Bearer {self._http.token.replace('oauth:', '')}",
                "Content-Type": "application/json"
            }
            url = f"https://api.twitch.tv/helix/channel_points/custom_rewards?broadcaster_id={self.channel_id}&id={reward_id}"
            
            is_enabled = cooldown_seconds > 0
            body = {
                "is_global_cooldown_enabled": is_enabled,
                "global_cooldown_seconds": cooldown_seconds
            }
            
            async with self._http.session.patch(url, headers=headers, json=body) as resp:
                if resp.status == 200:
                    print(f"[Twitch Sync] Cooldown für Reward {reward_id} auf {cooldown_seconds}s gesetzt.")
                else:
                    text = await resp.text()
                    print(f"[Twitch Sync] Fehler {resp.status} für Reward {reward_id}: {text}")
        except Exception as e:
            print(f"[Twitch Sync] Exception: {e}")

    async def update_reward_state(self, reward_id, is_enabled):
        """Aktiviert oder deaktiviert einen Twitch Reward"""
        if not self.channel_id: return

        try:
            headers = {
                "Client-Id": self._http.client_id,
                "Authorization": f"Bearer {self._http.token.replace('oauth:', '')}",
                "Content-Type": "application/json"
            }
            url = f"https://api.twitch.tv/helix/channel_points/custom_rewards?broadcaster_id={self.channel_id}&id={reward_id}"
            
            body = {
                "is_enabled": is_enabled
            }
            
            async with self._http.session.patch(url, headers=headers, json=body) as resp:
                if resp.status == 200:
                    state_str = "aktiviert" if is_enabled else "deaktiviert"
                    print(f"[Twitch Sync] Reward {reward_id} wurde {state_str}.")
                else:
                    text = await resp.text()
                    print(f"[Twitch Sync] Fehler {resp.status} beim Setzen des Status für Reward {reward_id}: {text}")
        except Exception as e:
            print(f"[Twitch Sync] Exception beim Setzen des Reward-Status: {e}")

    async def set_reward_state_by_title(self, reward_title, is_enabled):
        """Aktiviert oder deaktiviert einen Reward anhand seines Titels"""
        rewards = await self.fetch_custom_rewards()
        if not rewards:
            print("[Twitch Sync] Keine Rewards vom Server geladen.")
            return False
            
        title_to_id = {r['title'].lower(): r['id'] for r in rewards}
        t_lower = reward_title.lower()
        if t_lower in title_to_id:
            await self.update_reward_state(title_to_id[t_lower], is_enabled)
            return True
        else:
            print(f"[Twitch Sync] Reward '{reward_title}' nicht auf Twitch gefunden.")
            return False

    async def sync_cooldowns(self, actions):
        """Synchronisiert die Cooldowns der Actions mit den Twitch Rewards"""
        print("[Twitch Sync] Starte Cooldown-Synchronisation...")
        
        # 1. Lade aktuelle Reward Map (Title -> ID)
        rewards = await self.fetch_custom_rewards()
        if not rewards: 
            print("[Twitch Sync] Keine Rewards gefunden/geladen. Abbruch.")
            return
            
        title_to_id = {r['title'].lower(): r['id'] for r in rewards}
        
        # 2. Iteriere Actions
        for action in actions:
            if not action.get('enabled', True): continue
            
            cooldown = action.get('cooldown', 0)
            
            for trigger in action.get('triggers', []):
                if trigger.get('type') == 'twitch_redemption':
                    reward_title = trigger.get('reward_title', '').lower()
                    
                    if reward_title in title_to_id:
                        reward_id = title_to_id[reward_title]
                        # Set Cooldown
                        await self.update_reward_cooldown(reward_id, cooldown)
                    else:
                        print(f"[Twitch Sync] WARNUNG: Reward '{reward_title}' nicht in Twitch-Liste gefunden.")

    async def on_dashboard_message(self, raw_data):
        import json
        try:
            data = json.loads(raw_data)
            action = data.get("action")
            
            if action == "send_chat":
                msg = data.get("message")
                if msg and self.connected_channels:
                    channel = self.connected_channels[0]
                    await channel.send(msg)
                    print(f"[Dashboard -> Chat] {msg}")
            
            elif action == "get_badges":
                # Sende Badges an alle
                if self.badge_map:
                   await self.event_server.broadcast("BadgeMapping", self.badge_map)
                   print(f"[Dashboard] Badges angefordert und gesendet.")

            elif action == "refresh_rewards":
                await self.fetch_custom_rewards()

        except Exception as e:
            print(f"[Error] Failed to process dashboard message: {e}")

    async def event_ready(self):
        # Wird ausgeführt, wenn der Login erfolgreich war
        print(f"[Twitch] Eingeloggt als {self.nick}")
        print(f"[Twitch] Verbunden mit Kanal: {self.channel_name}")
        
        # --- BADGES LADEN ---
        try:
            # 1. User ID des Kanals herausfinden
            users = await self.fetch_users(names=[self.channel_name])
            if users:
                channel_id = users[0].id
                self.channel_id = channel_id
                try:
                    self.room_info_cache[str(channel_id)] = {
                        "name": getattr(users[0], "display_name", None) or self.channel_name,
                        "logo": str(getattr(users[0], "profile_image", "") or "")
                    }
                    # Also ensure full Helix URL is cached
                    await self._resolve_room_info(str(channel_id))
                except Exception:
                    pass

                # --- EVENTSUB SUBSCRIBE (Modern Twitch Realtime Events) ---
                eventsub_ok = False
                if getattr(self, 'eventsub', None):
                    raw_token = self._http.token.replace("oauth:", "")
                    try:
                        await self.eventsub.subscribe_channel_points_redeemed(
                            broadcaster=channel_id,
                            token=raw_token
                        )
                        eventsub_ok = True
                        print("[Twitch EventSub] Channel Points erfolgreich über EventSub abonniert.")
                    except Exception as e:
                        print(f"[Twitch EventSub] Fehler beim Abonnieren von Channel Points: {e}")

                    # Subscribe Stream Start / Stream End
                    try:
                        await self.eventsub.subscribe_channel_stream_start(broadcaster=channel_id, token=raw_token)
                        await self.eventsub.subscribe_channel_stream_end(broadcaster=channel_id, token=raw_token)
                        print("[Twitch EventSub] Stream Start & Stream End erfolgreich abonniert.")
                    except Exception as e:
                        print(f"[Twitch EventSub] Hinweis Stream Start/End Abo: {e}")

                    # Subscribe New Followers (channel.follow v2)
                    try:
                        await self.eventsub.subscribe_channel_follows_v2(
                            broadcaster=channel_id,
                            moderator=channel_id,
                            token=raw_token
                        )
                        print("[Twitch EventSub] Neue Follower (FollowV2) erfolgreich abonniert.")
                    except Exception as e:
                        print(f"[Twitch EventSub] Hinweis Follower-Abo (ggf. Twitch-Login erneuern für Scope 'moderator:read:followers'): {e}")

                    # Subscribe Bits / Cheers (channel.cheer)
                    try:
                        await self.eventsub.subscribe_channel_cheers(broadcaster=channel_id, token=raw_token)
                        print("[Twitch EventSub] Bits / Cheers erfolgreich abonniert.")
                    except Exception as e:
                        print(f"[Twitch EventSub] Hinweis Bits/Cheer-Abo (ggf. Twitch-Login erneuern für Scope 'bits:read'): {e}")

                # --- PUBSUB SUBSCRIBE (Legacy Fallback nur falls EventSub nicht aktiv) ---
                if not eventsub_ok:
                    try:
                        token = self._http.token.replace("oauth:", "")
                        topics = [pubsub.channel_points(token)[int(channel_id)]]
                        await self.pubsub.subscribe_topics(topics)
                        print("[Twitch] PubSub für Channel Points abonniert.")
                    except Exception as e:
                        print(f"[Twitch PubSub] Fehler beim Abonnieren: {e}")
                
                # Helper für API Calls
                async def fetch_badges_api(url):
                    headers = {
                        "Client-Id": self._http.client_id,
                        "Authorization": f"Bearer {self._http.token.replace('oauth:', '')}"
                    }
                    async with self._http.session.get(url, headers=headers) as resp:
                        if resp.status == 200:
                            data = await resp.json()
                            return data.get('data', [])
                        print(f"Badge API Error {url}: {resp.status}")
                        return []

                # 2. Badges von Twitch API laden (Manuell, da Methode fehlt)
                global_data = await fetch_badges_api("https://api.twitch.tv/helix/chat/badges/global")
                channel_data = await fetch_badges_api(f"https://api.twitch.tv/helix/chat/badges?broadcaster_id={channel_id}")
                
                # 3. Eine Map bauen: set_id -> version -> url
                badge_map = {}
                
                def parse_api_badges(badge_list):
                    for b in badge_list:
                        s_id = b['set_id']
                        if s_id not in badge_map: badge_map[s_id] = {}
                        for v in b['versions']:
                            badge_map[s_id][v['id']] = v['image_url_1x']

                parse_api_badges(global_data)
                parse_api_badges(channel_data)

                # Store in self
                self.badge_map = badge_map

                # 4. An Dashboard senden
                print(f"[Twitch] Badges geladen: {len(badge_map)} Sets")
                await self.event_server.broadcast("BadgeMapping", badge_map)
                
                # 5. Store Channel ID for other methods
                self.channel_id = channel_id
                
                # 6. Fetch Rewards
                await self.fetch_custom_rewards()
                
                # 7. DONE - Now declare ready
                self.is_ready = True
                
                # Sende Status an WebSocket (z.B. für ein Dashboard & ActionEngine Sync)
                await self.event_server.broadcast("BotStatus", {"status": "Connected", "platform": "Twitch"})

        except Exception as e:
            print(f"[Twitch] Fehler beim Laden der Badges/Init: {e}")
            import traceback
            traceback.print_exc()

    async def fetch_custom_rewards(self):
        """Holt alle Custom Rewards vom Kanal und speichert sie inkl. Image-URLs."""
        if not self.channel_id: return

        try:
            print("[Twitch] Abrufen der Kanalpunkte-Rewards...")
            headers = {
                "Client-Id": self._http.client_id,
                "Authorization": f"Bearer {self._http.token.replace('oauth:', '')}"
            }
            url = f"https://api.twitch.tv/helix/channel_points/custom_rewards?broadcaster_id={self.channel_id}"
            
            async with self._http.session.get(url, headers=headers) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    rewards = data.get('data', [])
                    
                    # Speichern
                    simplified = []
                    for r in rewards:
                        img_obj = r.get("image") or r.get("default_image") or {}
                        simplified.append({
                            "title": r['title'],
                            "id": r['id'],
                            "cost": r['cost'],
                            "is_enabled": r.get("is_enabled", True),
                            "background_color": r.get("background_color", "#9146FF"),
                            "prompt": r.get("prompt", ""),
                            "is_user_input_required": r.get("is_user_input_required", False),
                            "image": r.get("image"),
                            "default_image": r.get("default_image"),
                            "image_url": img_obj.get("url_2x") or img_obj.get("url_1x") or ""
                        })
                    
                    with open("available_rewards.json", "w", encoding="utf-8") as f:
                        json.dump(simplified, f, ensure_ascii=False, indent=4)
                        
                    print(f"[Twitch] {len(simplified)} Rewards gespeichert.")
                    # Broadcast update event to dashboard/GUI
                    await self.event_server.broadcast("RewardsUpdated", simplified)
                    return simplified
                else:
                    print(f"[Twitch API] Fehler beim Abrufen der Rewards: {resp.status}")
        except Exception as e:
            print(f"[Twitch API] Fehler fetch_custom_rewards: {e}")

    async def create_clip(self):
        """Erstellt einen Clip des aktuellen Streams."""
        if not self.channel_id: return None
        
        try:
            url = f"https://api.twitch.tv/helix/clips?broadcaster_id={self.channel_id}"
            headers = {
                "Client-Id": self._http.client_id,
                "Authorization": f"Bearer {self._http.token.replace('oauth:', '')}"
            }
            
            async with self._http.session.post(url, headers=headers) as resp:
                if resp.status == 200 or resp.status == 202:
                    data = await resp.json()
                    clip_data = data['data'][0]
                    clip_id = clip_data['id']
                    edit_url = clip_data['edit_url']
                    print(f"[Twitch] Clip erstellt: {edit_url}")
                    return edit_url
                else:
                    text = await resp.text()
                    print(f"[Twitch] Clip Fehler {resp.status}: {text}")
                    return None
        except Exception as e:
            print(f"[Twitch] Clip Exception: {e}")
            return None

    async def _get_user_id(self, username: str) -> str:
        try:
            users = await self.fetch_users(names=[username])
            if users:
                return str(users[0].id)
        except Exception as e:
            print(f"[Twitch] Failed to fetch user ID for {username}: {e}")
        return None

    async def _api_post(self, url, json_data=None):
        headers = {
            "Client-Id": self._http.client_id,
            "Authorization": f"Bearer {self._http.token.replace('oauth:', '')}",
            "Content-Type": "application/json"
        }
        try:
            async with self._http.session.post(url, headers=headers, json=json_data) as resp:
                if resp.status not in (200, 202, 204):
                    print(f"[Twitch] API Error {resp.status} on {url}: {await resp.text()}")
                return resp.status
        except Exception as e:
            print(f"[Twitch] API Exception: {e}")
            return None

    async def _api_delete(self, url, params=None):
        headers = {
            "Client-Id": self._http.client_id,
            "Authorization": f"Bearer {self._http.token.replace('oauth:', '')}"
        }
        try:
            async with self._http.session.delete(url, headers=headers, params=params) as resp:
                if resp.status not in (200, 202, 204):
                    print(f"[Twitch] API Error {resp.status} on {url}: {await resp.text()}")
                return resp.status
        except Exception as e:
            print(f"[Twitch] API Exception: {e}")
            return None

    async def execute_announcement(self, message: str, color: str = "primary"):
        if not self.channel_id: return
        url = f"https://api.twitch.tv/helix/chat/announcements?broadcaster_id={self.channel_id}&moderator_id={self.channel_id}"
        await self._api_post(url, {"message": message, "color": color})

    async def execute_shoutout(self, target_username: str):
        if not self.channel_id: return
        target_id = await self._get_user_id(target_username)
        if not target_id: return
        url = f"https://api.twitch.tv/helix/chat/shoutouts?from_broadcaster_id={self.channel_id}&to_broadcaster_id={target_id}&moderator_id={self.channel_id}"
        await self._api_post(url)

    async def execute_ban(self, target_username: str, reason: str = ""):
        if not self.channel_id: return
        target_id = await self._get_user_id(target_username)
        if not target_id: return
        url = f"https://api.twitch.tv/helix/moderation/bans?broadcaster_id={self.channel_id}&moderator_id={self.channel_id}"
        await self._api_post(url, {"data": {"user_id": target_id, "reason": reason}})

    async def execute_timeout(self, target_username: str, duration: int, reason: str = ""):
        if not self.channel_id: return
        target_id = await self._get_user_id(target_username)
        if not target_id: return
        url = f"https://api.twitch.tv/helix/moderation/bans?broadcaster_id={self.channel_id}&moderator_id={self.channel_id}"
        await self._api_post(url, {"data": {"user_id": target_id, "duration": duration, "reason": reason}})

    async def execute_vip(self, target_username: str):
        if not self.channel_id: return
        target_id = await self._get_user_id(target_username)
        if not target_id: return
        url = f"https://api.twitch.tv/helix/channels/vips?broadcaster_id={self.channel_id}&user_id={target_id}"
        await self._api_post(url)

    async def execute_unvip(self, target_username: str):
        if not self.channel_id: return
        target_id = await self._get_user_id(target_username)
        if not target_id: return
        url = f"https://api.twitch.tv/helix/channels/vips"
        await self._api_delete(url, params={"broadcaster_id": self.channel_id, "user_id": target_id})

    async def execute_commercial(self, length: int):
        if not self.channel_id: return
        url = "https://api.twitch.tv/helix/channels/commercial"
        await self._api_post(url, {"broadcaster_id": self.channel_id, "length": length})


    async def get_user_last_game(self, username):
        """
        Holt das zuletzt gespielte Spiel (oder aktuelle Kategorie) eines Users.
        """
        try:
            # 1. User ID herausfinden
            users = await self.fetch_users(names=[username])
            if not users:
                return "Unbekannt (User nicht gefunden)"
            
            user_id = users[0].id
            
            # 2. Channel Info via API laden
            # Wir nutzen direkt die Session von twitchio
            headers = {
                "Client-Id": self._http.client_id,
                "Authorization": f"Bearer {self._http.token.replace('oauth:', '')}"
            }
            url = f"https://api.twitch.tv/helix/channels?broadcaster_id={user_id}"
            
            async with self._http.session.get(url, headers=headers) as resp:
                if resp.status == 200:
                    data = await resp.json()
                    items = data.get('data', [])
                    if items:
                         game = items[0].get('game_name')
                         return game if game else "Nichts"
            
            return "Unbekannt (API Error)"
            
        except Exception as e:
            print(f"[Twitch API] Error fetching game for {username}: {e}")
            return "Unbekannt"

    async def event_message(self, message):
        # 1. Author Name sicherstellen (bei Echo manchmal None)
        author_name = message.author.display_name if message.author and message.author.display_name else (message.author.name if message.author else self.nick)
        
        # Debug-Ausgabe in der Konsole
        # print(f"[Twitch Chat] {author_name}: {message.content} | Tags: {message.tags}")

        # --- BADGES PARSEN ---
        msg_badges = []
        
        # Versuche Badges aus Tags zu lesen
        if message.tags and 'badges' in message.tags:
             badge_str = message.tags['badges']
             if isinstance(badge_str, str): 
                 for part in badge_str.split(','):
                     if '/' in part:
                         bid, version = part.split('/')
                         msg_badges.append({"id": bid, "version": version})
        
        # Fallback: Wenn Echo (eigene Nachricht) und Badges leer sind, aber wir der Broadcaster sind -> Broadcaster Badge
        if not msg_badges and author_name.lower() == self.channel_name.lower():
            msg_badges.append({"id": "broadcaster", "version": "1"})

        # 2. Datenpaket schnüren
        emotes = []
        if message.tags and 'emotes' in message.tags and message.tags['emotes']:
            # Format: id:start-end,start-end/id2:start-end
            emote_str = message.tags['emotes']
            for part in emote_str.split('/'):
                if not part: continue
                eid, positions = part.split(':')
                for pos in positions.split(','):
                    start, end = map(int, pos.split('-'))
                    emotes.append({"id": eid, "start": start, "end": end})

        # Safety-Check für Color/Mod
        color = "#a970ff" # Default Fallback
        
        if message.author and message.author.color:
            color = message.author.color
        elif message.tags and 'color' in message.tags:
             # Manchmal ist color in tags, aber leerer String
             c = message.tags['color']
             if c: color = c
        
        # Mod Status Check
        is_mod = False # Default fallback
        if message.author: 
            is_mod = message.author.is_mod
        elif message.tags and 'mod' in message.tags:
             is_mod = str(message.tags['mod']) == "1"

        # Helper for roles
        def has_badge(bid):
            return any(b['id'] == bid for b in msg_badges)

        is_broadcaster = has_badge('broadcaster')
        is_subscriber = has_badge('subscriber') or has_badge('founder')
        is_vip = has_badge('vip')
        
        # Mod is already checked but let's be consistent with badges too if needed, 
        # though keep existing boolean as primary source if available.
        # TwitchIO 'is_mod' is reliable.

        # Check if message is from a shared chat in another channel & resolve channel logo for EVERY message
        is_shared = False
        has_shared_chat_session = False
        source_room_id = str(self.channel_id) if self.channel_id else ""
        if message.tags:
            source_room = message.tags.get('source-room-id')
            room_id = message.tags.get('room-id')
            if source_room:
                has_shared_chat_session = True
                source_room_id = str(source_room)
                if room_id and str(source_room) != str(room_id):
                    is_shared = True
            elif room_id:
                source_room_id = str(room_id)

        # --- FIRST WORDS DETECTION (synchronous BEFORE any await to avoid race conditions & API/WS delays) ---
        user_id_tag = str(message.tags.get('user-id')).strip() if (message.tags and message.tags.get('user-id')) else ""
        author_login = (message.author.name.lower() if (message.author and message.author.name) else author_name.lower())
        user_key = f"id:{user_id_tag}" if user_id_tag else f"name:{author_login}"
        is_first_ever = bool(message.tags and str(message.tags.get('first-msg', '0')) == '1')

        is_first_message = False
        if not message.echo:
            # Backward-compatible check against both new key and plain lowercase name
            if user_key not in self.seen_users and author_name.lower() not in self.seen_users:
                is_first_message = True
                self.seen_users.add(user_key)
                self._save_seen_users()
                print(f"[Twitch] First word from: {author_name} (first_ever={is_first_ever}, shared={is_shared})")
                # Fire immediately without waiting on room_info HTTP lookup or WS client sends
                asyncio.create_task(self.event_server.broadcast("SystemEvent", {
                    "type": "twitch_first_message",
                    "user": author_name,
                    "message": message.content,
                    "is_mod": is_mod,
                    "is_vip": is_vip,
                    "is_subscriber": is_subscriber,
                    "is_broadcaster": is_broadcaster,
                    "is_shared": is_shared,
                    "is_first_ever": is_first_ever,
                }))

        room_info = await self._resolve_room_info(source_room_id)
        source_channel_name = room_info.get("name") or self.channel_name
        source_channel_logo = room_info.get("logo") or ""

        # Check if message is emote-only (all non-whitespace is covered by emotes)
        emote_only = False
        if emotes:
            text_without_emotes = message.content
            # Sort emotes by start descending to safely remove from string
            sorted_emotes = sorted(emotes, key=lambda e: e['start'], reverse=True)
            for e in sorted_emotes:
                text_without_emotes = text_without_emotes[:e['start']] + text_without_emotes[e['end']+1:]
            emote_only = len(text_without_emotes.strip()) == 0

        chat_data = {
            "platform": "twitch",
            "user": author_name,
            "message": message.content,
            "is_mod": is_mod,
            "is_vip": is_vip,
            "is_subscriber": is_subscriber,
            "is_broadcaster": is_broadcaster,
            "color": color,
            "timestamp": str(datetime.datetime.now()),
            "emotes": emotes,
            "badges": msg_badges,
            "is_first_message": is_first_message,
            "is_first_ever": is_first_ever,
            "emote_only": emote_only,
            "is_shared": is_shared,
            "has_shared_chat_session": has_shared_chat_session,
            "source_channel_name": source_channel_name,
            "source_channel_logo": source_channel_logo,
        }

        # 3. An alle WebSocket-Clients senden (Overlays empfangen das jetzt!)
        await self.event_server.broadcast("ChatMessage", chat_data)

        # --- BITS / CHEER IRC FALLBACK ---
        if message.tags and message.tags.get("bits"):
            try:
                bits_count = int(message.tags.get("bits") or 0)
                if bits_count > 0:
                    now = datetime.datetime.now().timestamp()
                    dedup_key = f"{author_name.lower()}:{bits_count}"
                    if now - self._dedup_bits_ts.get(dedup_key, 0) >= 4.0:
                        self._dedup_bits_ts[dedup_key] = now
                        print(f"[Twitch Chat Cheer] {author_name} ({bits_count} Bits): {message.content}")
                        await self.event_server.broadcast("SystemEvent", {
                            "type": "twitch_bits",
                            "user": author_name,
                            "bits": bits_count,
                            "user_message": message.content,
                            "message": f"💎 {author_name} hat {bits_count} Bits gesendet! {message.content}".strip()
                        })
            except Exception as e:
                print(f"[Twitch Bits Tag Error] {e}")

        # 4. Ignoriere Commands vom Bot selbst (Echo)
        if message.echo:
            return

        # 5. Generic Command Trigger (for Action Engine)
        if message.content.startswith('!'):
            cmd_name = message.content.split(' ')[0] # e.g. !test
            # Emit "CommandTriggered" event so ActionEngine can pick it up
            # even if it's not a hardcoded command in this class
            await self.event_server.broadcast("CommandTriggered", {
                "command": cmd_name, 
                "user": author_name,
                "message": message.content,
                "is_mod": is_mod,
                "is_vip": is_vip,
                "is_subscriber": is_subscriber,
                "is_broadcaster": is_broadcaster,
                "is_shared": is_shared
            })

        # 6. TwitchIO Command System (Hardcoded commands)
        await self.handle_commands(message)

    # --- BEISPIEL COMMAND ---
    @commands.command()
    async def ping(self, ctx: commands.Context):
        """Ein einfacher Test-Befehl"""
        await ctx.send(f"Pong! @{ctx.author.name}")
        await self.event_server.broadcast("CommandTriggered", {"command": "ping", "user": ctx.author.name})

    # --- EVENTS (Subs, Raids, etc.) ---
    async def event_subscription(self, payload):
        """Wird bei einem Sub / Resub ausgelöst"""
        user_name = payload.user.name if payload.user else "Unknown"
        msg = f"New Subscription: {user_name}!"
        
        data = {
            "type": "subscription",
            "message": msg,
            "user": user_name
        }
        print(f"[Twitch Event] {msg}")
        await self.event_server.broadcast("SystemEvent", data)

    async def event_raid(self, users):
        """Wird bei einem Raid ausgelöst"""
        print("[Twitch Event] Raid detected")
        pass
    
    # Using event_raw_usernotice is often more reliable for all alerts
    async def event_raw_usernotice(self, channel, tags):
        """Fängt Subs, Resubs, Raids etc. via Raw Tags"""
        msg_id = tags.get('msg-id')
        
        if msg_id in ['sub', 'resub', 'subgift', 'anonsubgift', 'giftpaidupgrade']:
           display_name = tags.get('display-name', 'Jemand')
           plan = tags.get('msg-param-sub-plan', 'Prime')
           
           event_text = f"★ {display_name} hat abonniert! ({plan})"
           if msg_id == 'resub':
               months = tags.get('msg-param-cumulative-months', '1')
               event_text = f"★ {display_name} ist seit {months} Monaten dabei!"
               
           data = {"type": "sub", "message": event_text, "user": display_name}
           await self.event_server.broadcast("SystemEvent", data)
           
        elif msg_id == 'raid':
            raider = tags.get('msg-param-displayName', 'Jemand')
            login = tags.get('msg-param-login', raider)
            viewers_raw = tags.get('msg-param-viewerCount', '0')
            try:
                viewers = int(viewers_raw)
            except (ValueError, TypeError):
                viewers = 0

            # Try to fetch last game / category for the raiding streamer
            game = "Unbekannt"
            try:
                game = await self.get_user_last_game(login)
            except Exception as e:
                print(f"[Twitch API] Error fetching raid game for {login}: {e}")
            if not game or game.startswith("Unbekannt"):
                game = "Unbekannt"

            event_text = f"RUN! {raider} raidet mit {viewers} Zuschauern!"
            data = {
                "type": "raid",
                "message": event_text,
                "user": raider,
                "game": game,
                "viewers": viewers
            }
            print(f"[Twitch Event] Raid from {raider} ({login}) with {viewers} viewers, game: '{game}'")
            await self.event_server.broadcast("SystemEvent", data)

        elif msg_id == 'viewermilestone':
            category = tags.get('msg-param-category', '')
            if category == 'watch-streak':
                user = tags.get('display-name', 'Jemand')
                streak = tags.get('msg-param-value', '0')
                event_text = f"🔥 {user} hat eine {streak}-Streams-Serie!"
                data = {
                    "type": "twitch_watch_streak",
                    "message": event_text,
                    "user": user,
                    "streak_count": int(streak)
                }
                await self.event_server.broadcast("SystemEvent", data)

    # --- TEST COMMANDS ---
    @commands.command()
    async def testsub(self, ctx: commands.Context):
        """Simuliert einen Sub"""
        if not ctx.author.is_mod and ctx.author.name.lower() != self.channel_name.lower(): 
            print(f"[Command] Permission denied for {ctx.author.name}")
            return
            
        print(f"[Command] !testsub triggered by {ctx.author.name}")
        data = {"type": "sub", "user": ctx.author.name, "message": f"★ {ctx.author.name} hat abonniert! (Test)"}
        await self.event_server.broadcast("SystemEvent", data)

    async def event_command_error(self, ctx, error):
        if isinstance(error, commands.CommandNotFound):
            return
        print(f"[Twitch Command Error] {error}")

    @commands.command()
    async def testraid(self, ctx: commands.Context):
        """Simuliert einen Raid"""
        if not ctx.author.is_mod and ctx.author.name.lower() != self.channel_name.lower():
            return

        print(f"[Command] !testraid triggered by {ctx.author.name}")
        game = "Just Chatting"
        try:
            fetched_game = await self.get_user_last_game(ctx.author.name)
            if fetched_game and not fetched_game.startswith("Unbekannt"):
                game = fetched_game
        except Exception:
            pass

        data = {
            "type": "raid",
            "message": f"RUN! {ctx.author.name} raidet mit 9000 Zuschauern! (Test)",
            "user": ctx.author.name,
            "game": game,
            "viewers": 9000
        }
        await self.event_server.broadcast("SystemEvent", data)

    @commands.command()
    async def teststreak(self, ctx: commands.Context):
        """Simuliert eine Watch Streak"""
        if not ctx.author.is_mod and ctx.author.name.lower() != self.channel_name.lower():
            return

        print(f"[Command] !teststreak triggered by {ctx.author.name}")
        data = {
            "type": "twitch_watch_streak",
            "message": f"🔥 {ctx.author.name} hat eine 5-Streams-Serie! (Test)",
            "user": ctx.author.name,
            "streak_count": 5
        }
        await self.event_server.broadcast("SystemEvent", data)

    @commands.command()
    async def testfollow(self, ctx: commands.Context):
        """Simuliert einen neuen Follower"""
        if not ctx.author.is_mod and ctx.author.name.lower() != self.channel_name.lower():
            return
        print(f"[Command] !testfollow triggered by {ctx.author.name}")
        data = {
            "type": "twitch_follow",
            "user": ctx.author.name,
            "message": f"❤️ {ctx.author.name} folgt jetzt dem Kanal! (Test)"
        }
        await self.event_server.broadcast("SystemEvent", data)

    @commands.command()
    async def testbits(self, ctx: commands.Context):
        """Simuliert einen Cheer / Bits"""
        if not ctx.author.is_mod and ctx.author.name.lower() != self.channel_name.lower():
            return
        print(f"[Command] !testbits triggered by {ctx.author.name}")
        data = {
            "type": "twitch_bits",
            "user": ctx.author.name,
            "bits": 100,
            "user_message": "Cheer100 Test-Bits!",
            "message": f"💎 {ctx.author.name} hat 100 Bits gesendet! Cheer100 Test-Bits!"
        }
        await self.event_server.broadcast("SystemEvent", data)

