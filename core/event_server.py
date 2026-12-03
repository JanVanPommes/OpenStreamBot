import asyncio
import websockets
import json

class EventServer:
    def __init__(self, host, port):
        self.host = host
        self.port = port
        self.clients = set()
        self.message_callbacks = []
        self.internal_listeners = [] # ActionEngine etc.

    def add_message_handler(self, callback):
        print(f"[DEBUG] Handler registriert: {callback}")
        self.message_callbacks.append(callback)

    def add_internal_listener(self, callback):
        self.internal_listeners.append(callback)

    async def register(self, websocket):
        self.clients.add(websocket)
        print(f"[WS] Neuer Client verbunden. Total: {len(self.clients)}")

    async def unregister(self, websocket):
        self.clients.discard(websocket)
        print("[WS] Client getrennt.")

    async def broadcast(self, event_type, data):
        """Sendet Daten an alle verbundenen Clients (OBS/Browser)"""
        payload = json.dumps({"event": event_type, "data": data})
        
        # 1. Internal Listeners (Action Engine) - fire immediately, never blocked by WS clients
        for listener in self.internal_listeners:
             if asyncio.iscoroutinefunction(listener):
                 asyncio.create_task(listener(event_type, data))
             else:
                 listener(event_type, data)

        # 2. WebSocket Clients (with timeout so a stalled OBS browser source never blocks chat/events)
        if self.clients:
            clients_snapshot = list(self.clients)
            async def _safe_send(client):
                try:
                    await asyncio.wait_for(client.send(payload), timeout=2.0)
                except Exception:
                    self.clients.discard(client)
            await asyncio.gather(*[_safe_send(c) for c in clients_snapshot], return_exceptions=True)

    async def handler(self, websocket): # 'path' Argument entfernt für neuere websockets versionen
        await self.register(websocket)
        try:
            async for message in websocket:
                # Hier können wir später Befehle VOM Overlay empfangen
                # print(f"[WS Empfangen]: {message}")
                for callback in self.message_callbacks:
                    await callback(message)
        except:
            pass
        finally:
            await self.unregister(websocket)

    async def start(self):
        print(f"[System] WebSocket Server startet auf ws://{self.host}:{self.port}")
        async with websockets.serve(self.handler, self.host, self.port, reuse_address=True):
            await asyncio.Future() # Hält den Server am Leben
