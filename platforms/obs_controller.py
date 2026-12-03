import obsws_python as obs
import asyncio
import threading


class OBSController:
    def __init__(self, config, event_server=None, action_engine=None):
        self.config = config
        self.host = config.get('host', 'localhost')
        self.port = config.get('port', 4455)
        self.password = config.get('password', '')
        self.event_server = event_server
        self.action_engine = action_engine

        self.client = None
        self.is_connected = False
        self.loop = asyncio.get_event_loop()

    def connect(self):
        if self.is_connected:
            return

        try:
            # Standard Request Client
            self.client = obs.ReqClient(host=self.host, port=self.port, password=self.password, timeout=3)
            self.is_connected = True
            print(f"[OBS] Connected to {self.host}:{self.port}")

            # Add Event Client for Triggers in separate thread
            if not hasattr(self, 'event_thread') or not self.event_thread.is_alive():
                self.event_thread = threading.Thread(target=self._run_event_client, daemon=True)
                self.event_thread.start()

        except Exception:
            self.is_connected = False
            self.client = None

    def disconnect(self):
        self.is_connected = False
        if self.client:
            try:
                self.client.disconnect()
            except Exception:
                pass
        self.client = None

    def _run_event_client(self):
        """Internal method to run EventClient in a thread with disconnect detection for auto-reconnect."""
        import time
        print(f"[OBS Event] Thread started, connecting to {self.host}:{self.port}...")

        class OBSEventHandler:
            def __init__(self, controller):
                self.controller = controller

            def trigger(self, event_type, data):
                """Generic trigger method called by obsws-python"""
                try:
                    if event_type == 'CurrentProgramSceneChanged':
                        scene_name = None
                        if isinstance(data, dict):
                            scene_name = data.get('sceneName')
                        else:
                            scene_name = getattr(data, 'scene_name', None)

                        if scene_name:
                            print(f"[OBS Event] Scene changed to: {scene_name}")
                            if self.controller.action_engine:
                                asyncio.run_coroutine_threadsafe(
                                    self.controller.action_engine.handle_event("obs_scene", {"scene_name": scene_name}),
                                    self.controller.loop
                                )
                except Exception as e:
                    print(f"[OBS Event Callback Error] {e}")

        try:
            with obs.EventClient(host=self.host, port=self.port, password=self.password, timeout=5) as event_client:
                print(f"[OBS Event] Connected to Event Stream.")
                event_client.callback = OBSEventHandler(self)

                while self.is_connected:
                    worker = getattr(event_client, "worker", None)
                    base_cli = getattr(event_client, "base_client", None)
                    ws_obj = getattr(base_cli, "ws", None) if base_cli is not None else None
                    ws_connected = getattr(ws_obj, "connected", True) if ws_obj is not None else False
                    if (worker is not None and not worker.is_alive()) or not ws_connected:
                        print("[OBS Event] Verbindung zu OBS verloren (OBS geschlossen/neugestartet). Warte auf Auto-Reconnect...")
                        break
                    time.sleep(1)

        except Exception as e:
            print(f"[OBS Event] Error in event client: {e}")
        finally:
            # Mark disconnected so obs_reconnector() automatically reconnects ReqClient + EventClient when OBS returns
            self.disconnect()

    async def set_scene(self, scene_name):
        if not self.is_connected:
            return
        try:
            await asyncio.to_thread(self.client.set_current_program_scene, scene_name)
            print(f"[OBS] Switched to scene: {scene_name}")
        except Exception as e:
            print(f"[OBS] Error setting scene: {e}")
            if any(tok in str(e).lower() for tok in ("closed", "broken pipe", "connection", "eof", "reset")):
                self.disconnect()

    def _resolve_current_scene_sync(self, scene_name=None) -> str:
        if scene_name and scene_name.strip() and scene_name.strip().lower() not in ("", "(aktuelle szene)", "aktuelle szene", "current"):
            return scene_name.strip()
        resp = self.client.get_current_program_scene()
        return getattr(resp, "current_program_scene_name", None) or getattr(resp, "scene_name", "")

    def _find_scene_item_sync(self, scene_name: str, source_name: str):
        """
        Finds (container_scene_or_group_name, scene_item_id, current_enabled) for source_name.
        Searches both top-level scene items and nested OBS groups inside the scene.
        """
        resp = self.client.get_scene_item_list(scene_name)
        items = getattr(resp, "scene_items", []) or []
        for item in items:
            if item.get("sourceName") == source_name:
                return scene_name, item.get("sceneItemId"), bool(item.get("sceneItemEnabled", True))
            # Check if item is a group
            if item.get("isGroup"):
                grp_name = item.get("sourceName")
                try:
                    g_resp = self.client.get_group_scene_item_list(grp_name)
                    g_items = getattr(g_resp, "scene_items", []) or []
                    for g_item in g_items:
                        if g_item.get("sourceName") == source_name:
                            return grp_name, g_item.get("sceneItemId"), bool(g_item.get("sceneItemEnabled", True))
                except Exception:
                    pass
        return None, None, None

    async def set_source_visibility(self, scene_name, source_name, state="on"):
        """
        Enables ('on'/True), disables ('off'/False), or toggles ('toggle') an OBS source's visibility.
        Returns (target_container, item_id, old_enabled, new_enabled) or None if not found.
        """
        if not self.is_connected or not self.client:
            print("[OBS] Not connected – cannot change source visibility.")
            return None

        def _sync_apply():
            resolved_scene = self._resolve_current_scene_sync(scene_name)
            if not resolved_scene:
                print("[OBS] Could not determine target scene.")
                return None
            container, item_id, cur_enabled = self._find_scene_item_sync(resolved_scene, source_name)
            if item_id is None:
                print(f"[OBS] Source '{source_name}' not found in scene '{resolved_scene}'.")
                return None

            if isinstance(state, bool):
                new_enabled = state
            else:
                st_str = str(state).lower().strip()
                if st_str in ("on", "true", "enable", "show", "1"):
                    new_enabled = True
                elif st_str in ("off", "false", "disable", "hide", "0"):
                    new_enabled = False
                elif st_str == "toggle":
                    new_enabled = not cur_enabled
                else:
                    new_enabled = True

            self.client.set_scene_item_enabled(container, item_id, new_enabled)
            print(f"[OBS] Source '{source_name}' in '{container}' -> {'VISIBLE (ON)' if new_enabled else 'HIDDEN (OFF)'}")
            return (container, item_id, cur_enabled, new_enabled)

        try:
            return await asyncio.to_thread(_sync_apply)
        except Exception as e:
            print(f"[OBS] Error setting source visibility for '{source_name}': {e}")
            return None

    async def get_scene_item_id(self, scene_name, source_name):
        try:
            resp = await asyncio.to_thread(self.client.get_scene_item_list, scene_name)
            for item in resp.scene_items:
                if item['sourceName'] == source_name:
                    return item['sceneItemId']
        except Exception:
            pass
        return None

    def get_scene_list(self):
        if not self.is_connected:
            return []
        try:
            resp = self.client.get_scene_list()
            return [s['sceneName'] for s in resp.scenes]
        except Exception as e:
            print(f"[OBS] GetSceneList Error: {e}")
            return []

    def get_sources_for_scene(self, scene_name=None) -> list:
        """Returns a sorted list of source names in scene_name (including sources inside groups)."""
        if not self.is_connected or not self.client:
            return []
        try:
            resolved_scene = self._resolve_current_scene_sync(scene_name)
            if not resolved_scene:
                return []
            resp = self.client.get_scene_item_list(resolved_scene)
            sources = []
            for item in (getattr(resp, "scene_items", []) or []):
                sname = item.get("sourceName")
                if sname and sname not in sources:
                    sources.append(sname)
                if item.get("isGroup") and sname:
                    try:
                        g_resp = self.client.get_group_scene_item_list(sname)
                        for g_item in (getattr(g_resp, "scene_items", []) or []):
                            gsname = g_item.get("sourceName")
                            if gsname and gsname not in sources:
                                sources.append(gsname)
                    except Exception:
                        pass
            return sources
        except Exception as e:
            print(f"[OBS] get_sources_for_scene Error: {e}")
            return []
