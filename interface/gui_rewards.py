import customtkinter as ctk
from tkinter import messagebox, simpledialog, colorchooser, filedialog
import requests
import json
import os
import io
import sys
import webbrowser
import threading
from PIL import Image

if getattr(sys, 'frozen', False):
    exe_dir = os.path.dirname(os.path.abspath(sys.executable))
    if os.path.basename(exe_dir).lower() == "bot_internal":
        BASE_DIR = os.path.dirname(exe_dir)
    else:
        BASE_DIR = exe_dir
else:
    BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

REWARD_ICONS_DIR = os.path.join(BASE_DIR, "assets", "reward_icons")


class RewardEditorFrame(ctk.CTkFrame):
    def __init__(self, master):
        super().__init__(master)

        self.rewards = []
        self.broadcaster_id = None
        self.client_id = None
        self.token = None
        self._reward_item_widgets = {}  # rid -> (frame, c_box, icon_lbl, title_lbl, cost_lbl, toggle_btn)
        self._icon_image_cache = {}     # rid -> CTkImage

        # --- UI LAYOUT ---
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        # Header
        self.header = ctk.CTkFrame(self, fg_color="transparent")
        self.header.grid(row=0, column=0, sticky="ew", padx=20, pady=20)

        ctk.CTkLabel(self.header, text="Channel Points Rewards", font=ctk.CTkFont(size=24, weight="bold")).pack(side="left")
        self.btn_refresh = ctk.CTkButton(self.header, text="🔄 Refresh", command=lambda: self.refresh_rewards(manual=True))
        self.btn_refresh.pack(side="right")

        ctk.CTkButton(
            self.header,
            text="🌐 Twitch Rewards Dashboard",
            fg_color="#9146FF",
            hover_color="#772CE8",
            command=lambda: webbrowser.open("https://dashboard.twitch.tv/viewer-rewards/channel-points/rewards")
        ).pack(side="right", padx=10)

        # List Area
        self.scroll_frame = ctk.CTkScrollableFrame(self)
        self.scroll_frame.grid(row=1, column=0, sticky="nsew", padx=20, pady=5)

        # Footer (Add Button)
        self.footer = ctk.CTkFrame(self, fg_color="transparent")
        self.footer.grid(row=2, column=0, sticky="ew", padx=20, pady=20)

        ctk.CTkButton(self.footer, text="+ Create New Reward", command=self.add_reward_dialog, fg_color="#10B981", hover_color="#059669").pack(fill="x")

        # 1. Load Credentials from disk
        self.load_creds()

        # 2. Fast Initial Render from local cache (Instant UI!)
        self.load_cached_rewards()

        # 3. Background Sync with Twitch API
        self.refresh_rewards(manual=False)

    def load_creds(self):
        # 1. Load Client ID from config
        if os.path.exists("config.yaml"):
            try:
                import yaml
                with open("config.yaml", "r") as f:
                    cfg = yaml.safe_load(f) or {}
                    self.client_id = cfg.get("twitch", {}).get("client_id")
            except Exception:
                pass

        # 2. Load Token & Broadcaster ID
        if os.path.exists("token_twitch.json"):
            try:
                with open("token_twitch.json", "r") as f:
                    data = json.load(f)
                    self.token = data.get("access_token")
                    self.broadcaster_id = data.get("user_id") or data.get("broadcaster_id")
            except Exception:
                pass

    def get_broadcaster_id(self):
        if self.broadcaster_id:
            return self.broadcaster_id

        if not self.token or not self.client_id:
            return None

        headers = {
            "Client-Id": self.client_id,
            "Authorization": f"Bearer {self.token}"
        }

        try:
            resp = requests.get("https://api.twitch.tv/helix/users", headers=headers, timeout=4)
            if resp.status_code == 200:
                data = resp.json()
                if data.get('data'):
                    self.broadcaster_id = data['data'][0]['id']
                    try:
                        if os.path.exists("token_twitch.json"):
                            with open("token_twitch.json", "r") as f:
                                tdata = json.load(f)
                            tdata["broadcaster_id"] = self.broadcaster_id
                            tdata["user_id"] = self.broadcaster_id
                            with open("token_twitch.json", "w") as f:
                                json.dump(tdata, f)
                    except Exception:
                        pass
                    return self.broadcaster_id
            elif resp.status_code == 401:
                print("[Rewards] Token invalid or expired.")
                return None
        except Exception as e:
            print(f"[Rewards] Error fetching user ID: {e}")
            return None
        return None

    def _extract_image_url(self, r: dict) -> str:
        if r.get("image_url"):
            return r["image_url"]
        img = r.get("image") or r.get("default_image") or {}
        if isinstance(img, dict):
            return img.get("url_2x") or img.get("url_1x") or img.get("url_4x") or ""
        return ""

    def load_cached_rewards(self):
        """Loads cached rewards from available_rewards.json for 0ms initial render."""
        if os.path.exists("available_rewards.json"):
            try:
                with open("available_rewards.json", "r", encoding="utf-8") as f:
                    cached_list = json.load(f)
                    if isinstance(cached_list, list) and cached_list:
                        self.rewards = [
                            {
                                "id": r.get("id"),
                                "title": r.get("title", ""),
                                "cost": r.get("cost", 0),
                                "is_enabled": r.get("is_enabled", True),
                                "background_color": r.get("background_color", "#9146FF"),
                                "prompt": r.get("prompt", ""),
                                "is_user_input_required": r.get("is_user_input_required", False),
                                "image": r.get("image"),
                                "default_image": r.get("default_image"),
                                "image_url": self._extract_image_url(r),
                                "local_icon_path": r.get("local_icon_path", "")
                            }
                            for r in cached_list if isinstance(r, dict) and r.get("id")
                        ]
                        self.update_ui_list()
            except Exception as e:
                print(f"[Rewards] Error loading cached rewards: {e}")

    def save_local_rewards_cache(self):
        """Saves current rewards state to available_rewards.json for local persistence."""
        try:
            cached_list = []
            for r in self.rewards:
                cached_list.append({
                    "id": r.get("id"),
                    "title": r.get("title", ""),
                    "cost": r.get("cost", 0),
                    "is_enabled": r.get("is_enabled", True),
                    "background_color": r.get("background_color", "#9146FF"),
                    "prompt": r.get("prompt", ""),
                    "is_user_input_required": r.get("is_user_input_required", False),
                    "image": r.get("image"),
                    "default_image": r.get("default_image"),
                    "image_url": self._extract_image_url(r),
                    "local_icon_path": r.get("local_icon_path", "")
                })
            with open("available_rewards.json", "w", encoding="utf-8") as f:
                json.dump(cached_list, f, ensure_ascii=False, indent=4)
        except Exception as e:
            print(f"[Rewards] Failed to write available_rewards.json: {e}")

    def refresh_rewards(self, manual=False):
        if manual:
            self.btn_refresh.configure(state="disabled", text="⏳ Syncing...")
            if not self.rewards:
                for w in self.scroll_frame.winfo_children():
                    w.destroy()
                ctk.CTkLabel(self.scroll_frame, text="Loading rewards from Twitch...").pack(pady=20)

        threading.Thread(target=self._fetch_rewards_thread, args=(manual,), daemon=True).start()

    def _fetch_rewards_thread(self, manual=False):
        self.load_creds()
        bid = self.get_broadcaster_id()

        if not bid:
            if manual or not self.rewards:
                self.after(0, self.show_error_in_ui, "Could not fetch Broadcaster ID.\nWait for Bot to start (auto-refresh) or check Login.")
            if manual:
                self.after(0, lambda: self.btn_refresh.configure(state="normal", text="🔄 Refresh"))
            return

        headers = {
            "Client-Id": self.client_id,
            "Authorization": f"Bearer {self.token}"
        }

        try:
            url = f"https://api.twitch.tv/helix/channel_points/custom_rewards?broadcaster_id={bid}"
            resp = requests.get(url, headers=headers, timeout=5)

            if resp.status_code == 200:
                old_local_icons = {r.get("id"): r.get("local_icon_path", "") for r in self.rewards if r.get("id")}
                raw_list = resp.json().get('data', [])
                for r in raw_list:
                    r["image_url"] = self._extract_image_url(r)
                    if r.get("id") in old_local_icons and old_local_icons[r["id"]]:
                        r["local_icon_path"] = old_local_icons[r["id"]]
                self.rewards = raw_list
                self.save_local_rewards_cache()
                self.after(0, self.update_ui_list)
            elif resp.status_code == 401:
                if manual or not self.rewards:
                    self.after(0, self.show_error_in_ui, "Token expired.\nPlease start the bot to auto-refresh the token,\nthen click 'Refresh' here.")
            else:
                if manual or not self.rewards:
                    self.after(0, self.show_error_in_ui, f"API Error: {resp.status_code}\n{resp.text}")

        except Exception as e:
            if manual or not self.rewards:
                self.after(0, self.show_error_in_ui, f"Error: {str(e)}")
        finally:
            if manual:
                self.after(0, lambda: self.btn_refresh.configure(state="normal", text="🔄 Refresh"))

    def show_error_in_ui(self, msg):
        for w in self.scroll_frame.winfo_children():
            w.destroy()
        self._reward_item_widgets.clear()
        lbl = ctk.CTkLabel(self.scroll_frame, text=msg, text_color="red")
        lbl.pack(pady=20)

    def update_ui_list(self):
        if not self.rewards:
            for w in self.scroll_frame.winfo_children():
                w.destroy()
            self._reward_item_widgets.clear()
            ctk.CTkLabel(self.scroll_frame, text="No custom rewards found.").pack(pady=20)
            return

        current_rids = [r['id'] for r in self.rewards if r.get('id')]
        existing_rids = set(self._reward_item_widgets.keys())

        if set(current_rids) != existing_rids:
            for w in self.scroll_frame.winfo_children():
                w.destroy()
            self._reward_item_widgets.clear()
            for r in self.rewards:
                self.create_reward_item(r)
        else:
            for r in self.rewards:
                rid = r['id']
                if rid in self._reward_item_widgets:
                    _, c_box, icon_lbl, title_lbl, cost_lbl, toggle_btn = self._reward_item_widgets[rid]

                    color = r.get('background_color', "#555")
                    try:
                        c_box.configure(fg_color=color)
                    except Exception:
                        pass

                    title_lbl.configure(text=r['title'])

                    cost_txt = f"{r['cost']} pts"
                    if not r['is_enabled']:
                        cost_txt += " (DISABLED)"
                    cost_lbl.configure(text=cost_txt, text_color="gray" if r['is_enabled'] else "red")

                    state_txt = "Disable" if r['is_enabled'] else "Enable"
                    toggle_color = "#6B7280" if r['is_enabled'] else "#10B981"
                    toggle_btn.configure(text=state_txt, fg_color=toggle_color)
                    self._load_reward_icon_async(r, icon_lbl)

        self._bind_scroll_events(self.scroll_frame)
        if hasattr(self.scroll_frame, '_parent_canvas'):
            self._bind_scroll_events(self.scroll_frame._parent_canvas)
        if hasattr(self.scroll_frame, '_parent_frame'):
            self._bind_scroll_events(self.scroll_frame._parent_frame)

    def _load_reward_icon_async(self, r: dict, icon_lbl: ctk.CTkLabel):
        rid = r.get("id", "")
        local_p = r.get("local_icon_path", "")
        if local_p and os.path.isfile(local_p):
            try:
                pil_img = Image.open(local_p).convert("RGBA").resize((36, 36), Image.Resampling.LANCZOS)
                ctk_img = ctk.CTkImage(light_image=pil_img, dark_image=pil_img, size=(36, 36))
                self._icon_image_cache[rid] = ctk_img
                icon_lbl.configure(image=ctk_img, text="")
                return
            except Exception:
                pass

        if rid in self._icon_image_cache:
            try:
                icon_lbl.configure(image=self._icon_image_cache[rid], text="")
                return
            except Exception:
                pass

        img_url = self._extract_image_url(r)
        if not img_url:
            return

        def _dl():
            try:
                resp = requests.get(img_url, timeout=4)
                if resp.status_code == 200:
                    pil_img = Image.open(io.BytesIO(resp.content)).convert("RGBA").resize((36, 36), Image.Resampling.LANCZOS)
                    def _apply():
                        try:
                            if icon_lbl.winfo_exists():
                                ctk_img = ctk.CTkImage(light_image=pil_img, dark_image=pil_img, size=(36, 36))
                                self._icon_image_cache[rid] = ctk_img
                                icon_lbl.configure(image=ctk_img, text="")
                        except Exception:
                            pass
                    self.after(0, _apply)
            except Exception:
                pass

        threading.Thread(target=_dl, daemon=True).start()

    # --- SCROLL FIX START ---
    def _on_mouse_wheel(self, event):
        try:
            canvas = getattr(self.scroll_frame, '_parent_canvas', None)
            if not canvas:
                return "break"
            if hasattr(event, 'num') and event.num == 4:
                canvas.yview_scroll(-1, "units")
            elif hasattr(event, 'num') and event.num == 5:
                canvas.yview_scroll(1, "units")
            elif hasattr(event, 'delta') and event.delta:
                units = -1 if event.delta > 0 else 1
                canvas.yview_scroll(units, "units")
        except Exception:
            pass
        return "break"

    def _bind_scroll_events(self, widget):
        if not widget:
            return
        try:
            widget.bind("<MouseWheel>", self._on_mouse_wheel, add="+")
            widget.bind("<Button-4>", self._on_mouse_wheel, add="+")
            widget.bind("<Button-5>", self._on_mouse_wheel, add="+")
        except Exception:
            pass

        try:
            for child in widget.winfo_children():
                self._bind_scroll_events(child)
        except Exception:
            pass
    # --- SCROLL FIX END ---

    def create_reward_item(self, r):
        rid = r['id']
        f = ctk.CTkFrame(self.scroll_frame, fg_color=("gray85", "#333333"), border_width=1, border_color=("gray75", "#444444"), corner_radius=10)
        f.pack(fill="x", pady=5, padx=5)

        # Color & Icon indicator box
        color = r.get('background_color', "#555")
        c_box = ctk.CTkFrame(f, fg_color=color, width=46, height=46, corner_radius=8)
        c_box.pack(side="left", padx=10, pady=10)
        c_box.pack_propagate(False)

        icon_lbl = ctk.CTkLabel(c_box, text="💎", font=ctk.CTkFont(size=18))
        icon_lbl.place(relx=0.5, rely=0.5, anchor="center")
        self._load_reward_icon_async(r, icon_lbl)

        # Details
        info_frame = ctk.CTkFrame(f, fg_color="transparent")
        info_frame.pack(side="left", fill="both", expand=True)

        title_lbl = ctk.CTkLabel(info_frame, text=r['title'], font=ctk.CTkFont(size=16, weight="bold"))
        title_lbl.pack(anchor="w")

        cost_txt = f"{r['cost']} pts"
        if not r['is_enabled']:
            cost_txt += " (DISABLED)"
        cost_lbl = ctk.CTkLabel(info_frame, text=cost_txt, text_color="gray" if r['is_enabled'] else "red")
        cost_lbl.pack(anchor="w")

        # Controls
        btn_frame = ctk.CTkFrame(f, fg_color="transparent")
        btn_frame.pack(side="right", padx=10)

        # Toggle
        state_txt = "Disable" if r['is_enabled'] else "Enable"
        toggle_color = "#6B7280" if r['is_enabled'] else "#10B981"
        toggle_btn = ctk.CTkButton(
            btn_frame, text=state_txt, width=60, fg_color=toggle_color,
            command=lambda id_val=rid: self.toggle_reward(id_val)
        )
        toggle_btn.pack(side="left", padx=2)

        # Edit
        ctk.CTkButton(
            btn_frame, text="Edit / Logo", width=85, fg_color="#3B82F6", hover_color="#2563EB",
            command=lambda id_val=rid: self.edit_reward_dialog(id_val)
        ).pack(side="left", padx=2)

        # Delete
        ctk.CTkButton(
            btn_frame, text="Del", width=40, fg_color="#EF4444", hover_color="#DC2626",
            command=lambda id_val=rid: self.delete_reward(id_val)
        ).pack(side="left", padx=2)

        self._reward_item_widgets[rid] = (f, c_box, icon_lbl, title_lbl, cost_lbl, toggle_btn)
        self._bind_scroll_events(f)

    def add_reward_dialog(self):
        RewardDialog(self, mode="create")

    def edit_reward_dialog(self, rid):
        r_data = next((item for item in self.rewards if item['id'] == rid), None)
        if r_data:
            RewardDialog(self, mode="edit", initial_data=r_data)

    # --- FAST ASYNCHRONOUS API ACTIONS ---
    def toggle_reward(self, rid):
        """Optimistically toggles reward state instantly in UI and sends PATCH request in background."""
        r_item = next((item for item in self.rewards if item['id'] == rid), None)
        if not r_item:
            return

        new_state = not r_item.get('is_enabled', True)
        r_item['is_enabled'] = new_state
        self.update_ui_list()
        self.save_local_rewards_cache()

        def _async_patch():
            headers = {
                "Client-Id": self.client_id,
                "Authorization": f"Bearer {self.token}",
                "Content-Type": "application/json"
            }
            url = f"https://api.twitch.tv/helix/channel_points/custom_rewards?broadcaster_id={self.broadcaster_id}&id={rid}"
            try:
                resp = requests.patch(url, headers=headers, json={"is_enabled": new_state}, timeout=5)
                if resp.status_code != 200:
                    r_item['is_enabled'] = not new_state
                    self.after(0, self.update_ui_list)
                    self.after(0, lambda: messagebox.showerror("Error", f"Failed to update reward:\n{resp.text}"))
            except Exception as e:
                r_item['is_enabled'] = not new_state
                self.after(0, self.update_ui_list)
                self.after(0, lambda: messagebox.showerror("Error", str(e)))

        threading.Thread(target=_async_patch, daemon=True).start()

    def delete_reward(self, rid):
        if not messagebox.askyesno("Confirm", "Delete this reward permanently?"):
            return

        r_item = next((item for item in self.rewards if item['id'] == rid), None)
        if not r_item:
            return

        self.rewards = [r for r in self.rewards if r['id'] != rid]
        self.update_ui_list()
        self.save_local_rewards_cache()

        def _async_delete():
            headers = {
                "Client-Id": self.client_id,
                "Authorization": f"Bearer {self.token}"
            }
            url = f"https://api.twitch.tv/helix/channel_points/custom_rewards?broadcaster_id={self.broadcaster_id}&id={rid}"
            try:
                resp = requests.delete(url, headers=headers, timeout=5)
                if resp.status_code not in (200, 204):
                    self.rewards.append(r_item)
                    self.after(0, self.update_ui_list)
                    self.after(0, lambda: messagebox.showerror("Error", f"Failed to delete reward:\n{resp.text}"))
            except Exception as e:
                self.rewards.append(r_item)
                self.after(0, self.update_ui_list)
                self.after(0, lambda: messagebox.showerror("Error", str(e)))

        threading.Thread(target=_async_delete, daemon=True).start()

    def update_reward(self, rid, data, local_icon_path=""):
        r_item = next((item for item in self.rewards if item['id'] == rid), None)
        if not r_item:
            return

        old_copy = dict(r_item)
        r_item.update(data)
        if local_icon_path:
            r_item["local_icon_path"] = local_icon_path
            self._icon_image_cache.pop(rid, None)
        self.update_ui_list()
        self.save_local_rewards_cache()

        def _async_update():
            headers = {
                "Client-Id": self.client_id,
                "Authorization": f"Bearer {self.token}",
                "Content-Type": "application/json"
            }
            url = f"https://api.twitch.tv/helix/channel_points/custom_rewards?broadcaster_id={self.broadcaster_id}&id={rid}"
            try:
                resp = requests.patch(url, headers=headers, json=data, timeout=5)
                if resp.status_code != 200:
                    r_item.update(old_copy)
                    self.after(0, self.update_ui_list)
                    self.after(0, lambda: messagebox.showerror("Error", f"Failed to update reward:\n{resp.text}"))
            except Exception as e:
                r_item.update(old_copy)
                self.after(0, self.update_ui_list)
                self.after(0, lambda: messagebox.showerror("Error", str(e)))

        threading.Thread(target=_async_update, daemon=True).start()

    def create_reward(self, data, local_icon_path=""):
        def _async_create():
            headers = {
                "Client-Id": self.client_id,
                "Authorization": f"Bearer {self.token}",
                "Content-Type": "application/json"
            }
            url = f"https://api.twitch.tv/helix/channel_points/custom_rewards?broadcaster_id={self.broadcaster_id}"
            try:
                resp = requests.post(url, headers=headers, json=data, timeout=5)
                if resp.status_code == 200:
                    created_data = resp.json().get('data', [])
                    if created_data:
                        new_r = created_data[0]
                        new_r["image_url"] = self._extract_image_url(new_r)
                        if local_icon_path:
                            new_r["local_icon_path"] = local_icon_path
                        self.rewards.append(new_r)
                        self.after(0, self.update_ui_list)
                        self.after(0, self.save_local_rewards_cache)
                else:
                    self.after(0, lambda: messagebox.showerror("Error", f"Failed to create reward:\n{resp.text}"))
            except Exception as e:
                self.after(0, lambda: messagebox.showerror("Error", str(e)))

        threading.Thread(target=_async_create, daemon=True).start()


class RewardDialog(ctk.CTkToplevel):
    def __init__(self, parent, mode="create", initial_data=None):
        super().__init__(parent)
        self.parent_frame = parent
        self.mode = mode
        self.initial_data = initial_data or {}
        self.local_icon_path = self.initial_data.get("local_icon_path", "")
        self._preview_ctk_img = None

        self.title("Create Reward" if mode == "create" else "Edit Reward & Logo")
        self.geometry("480x690")
        self.transient(parent)

        # PROPS
        ctk.CTkLabel(self, text="Title:", font=ctk.CTkFont(weight="bold")).pack(anchor="w", padx=15, pady=(12, 2))
        self.entry_title = ctk.CTkEntry(self)
        self.entry_title.pack(fill="x", padx=15)
        if initial_data:
            self.entry_title.insert(0, initial_data.get('title', ''))

        ctk.CTkLabel(self, text="Cost (Kanalpunkte):", font=ctk.CTkFont(weight="bold")).pack(anchor="w", padx=15, pady=(8, 2))
        self.entry_cost = ctk.CTkEntry(self)
        self.entry_cost.pack(fill="x", padx=15)
        if initial_data:
            self.entry_cost.insert(0, str(initial_data.get('cost', 100)))

        ctk.CTkLabel(self, text="Prompt (Beschreibung):", font=ctk.CTkFont(weight="bold")).pack(anchor="w", padx=15, pady=(8, 2))
        self.entry_prompt = ctk.CTkEntry(self)
        self.entry_prompt.pack(fill="x", padx=15)
        if initial_data:
            self.entry_prompt.insert(0, initial_data.get('prompt', ''))

        # User Input & Enabled Row
        opts_row = ctk.CTkFrame(self, fg_color="transparent")
        opts_row.pack(fill="x", padx=15, pady=8)

        self.var_input = ctk.BooleanVar(value=initial_data.get('is_user_input_required', False) if initial_data else False)
        ctk.CTkCheckBox(opts_row, text="Texteingabe erforderlich?", variable=self.var_input).pack(side="left")

        self.var_enabled = ctk.BooleanVar(value=initial_data.get('is_enabled', True) if initial_data else True)
        ctk.CTkSwitch(opts_row, text="Reward aktiv", variable=self.var_enabled).pack(side="right")

        # Color
        self.color = initial_data.get('background_color', '#9146FF') if initial_data else '#9146FF'
        self.btn_color = ctk.CTkButton(self, text=f"🎨 Hintergrundfarbe: {self.color}", fg_color=self.color, command=self.pick_color)
        self.btn_color.pack(fill="x", padx=15, pady=6)

        # --- REWARD LOGO / ICON GENERATOR SECTION ---
        logo_card = ctk.CTkFrame(self, fg_color=("gray88", "#262626"), border_width=1, border_color=("gray75", "#444444"), corner_radius=10)
        logo_card.pack(fill="x", padx=15, pady=10)

        ctk.CTkLabel(
            logo_card,
            text="🖼️ Reward-Logo & Twitch 3-Größen-Konverter (28×28 / 56×56 / 112×112 px)",
            font=ctk.CTkFont(size=13, weight="bold")
        ).pack(anchor="w", padx=12, pady=(10, 4))

        ctk.CTkLabel(
            logo_card,
            text="Wähle ein beliebiges Bild aus: Der Bot zeigt es hier als Vorschau an und erzeugt\n"
                 "automatisch die 3 von Twitch benötigten PNG-Auflösungen (28px, 56px, 112px) zum Upload.",
            font=ctk.CTkFont(size=11),
            text_color="gray70",
            justify="left"
        ).pack(anchor="w", padx=12, pady=(0, 8))

        prev_row = ctk.CTkFrame(logo_card, fg_color="transparent")
        prev_row.pack(fill="x", padx=12, pady=4)

        self.preview_box = ctk.CTkFrame(prev_row, fg_color=self.color, width=68, height=68, corner_radius=10)
        self.preview_box.pack(side="left", padx=(0, 12))
        self.preview_box.pack_propagate(False)

        self.lbl_preview_icon = ctk.CTkLabel(self.preview_box, text="💎", font=ctk.CTkFont(size=26))
        self.lbl_preview_icon.place(relx=0.5, rely=0.5, anchor="center")

        btn_col = ctk.CTkFrame(prev_row, fg_color="transparent")
        btn_col.pack(side="left", fill="x", expand=True)

        ctk.CTkButton(
            btn_col,
            text="📂 Bild auswählen & 3 Twitch-Icons (28/56/112px) erstellen",
            fg_color="#3B82F6",
            hover_color="#2563EB",
            height=30,
            command=self.pick_and_export_icon
        ).pack(fill="x", pady=2)

        ctk.CTkButton(
            btn_col,
            text="🌐 Twitch Creator Dashboard öffnen (Icons hochladen)",
            fg_color="#9146FF",
            hover_color="#772CE8",
            height=30,
            command=lambda: webbrowser.open("https://dashboard.twitch.tv/viewer-rewards/channel-points/rewards")
        ).pack(fill="x", pady=2)

        self.lbl_icon_status = ctk.CTkLabel(
            logo_card,
            text="Auflösung für Twitch: 28×28 px (1x), 56×56 px (2x), 112×112 px (4x) – Quadratisches PNG, max. 25 KB",
            font=ctk.CTkFont(size=10),
            text_color="gray60",
            wraplength=430,
            justify="left"
        )
        self.lbl_icon_status.pack(anchor="w", padx=12, pady=(4, 10))

        self._init_preview_image()

        ctk.CTkButton(
            self,
            text="💾 Reward speichern",
            fg_color="#10B981",
            hover_color="#059669",
            height=38,
            font=ctk.CTkFont(size=14, weight="bold"),
            command=self.save
        ).pack(fill="x", padx=15, pady=(10, 15))

    def _init_preview_image(self):
        if self.local_icon_path and os.path.isfile(self.local_icon_path):
            self._set_preview_from_file(self.local_icon_path)
            return
        rid = self.initial_data.get("id")
        if rid and rid in self.parent_frame._icon_image_cache:
            try:
                self.lbl_preview_icon.configure(image=self.parent_frame._icon_image_cache[rid], text="")
            except Exception:
                pass

    def _set_preview_from_file(self, filepath: str):
        try:
            pil_img = Image.open(filepath).convert("RGBA").resize((56, 56), Image.Resampling.LANCZOS)
            self._preview_ctk_img = ctk.CTkImage(light_image=pil_img, dark_image=pil_img, size=(56, 56))
            self.lbl_preview_icon.configure(image=self._preview_ctk_img, text="")
        except Exception as e:
            print(f"[Rewards] Error loading preview image: {e}")

    def pick_and_export_icon(self):
        filepath = filedialog.askopenfilename(
            title="Reward-Logo / Bild auswählen",
            filetypes=[("Bilder", "*.png *.jpg *.jpeg *.webp *.bmp *.gif"), ("Alle Dateien", "*.*")]
        )
        if not filepath:
            return

        try:
            raw_title = (self.entry_title.get().strip() or self.initial_data.get("title") or "reward").replace(" ", "_")
            safe_title = "".join(c for c in raw_title if c.isalnum() or c in ("_", "-")) or "reward"
            target_dir = os.path.join(REWARD_ICONS_DIR, safe_title)
            os.makedirs(target_dir, exist_ok=True)

            img = Image.open(filepath).convert("RGBA")
            # Center-crop to square if not already square
            w, h = img.size
            if w != h:
                side = min(w, h)
                left = (w - side) // 2
                top = (h - side) // 2
                img = img.crop((left, top, left + side, top + side))

            sizes = [(28, "1x_28x28.png"), (56, "2x_56x56.png"), (112, "4x_112x112.png")]
            saved_files = []
            for px, suffix in sizes:
                resized = img.resize((px, px), Image.Resampling.LANCZOS)
                out_p = os.path.join(target_dir, f"{safe_title}_{suffix}")
                resized.save(out_p, format="PNG", optimize=True)
                saved_files.append(out_p)

            self.local_icon_path = saved_files[1]  # Use 56x56 as local preview icon
            self._set_preview_from_file(self.local_icon_path)
            self.lbl_icon_status.configure(
                text=f"✅ 3 Twitch-PNGs (28×28, 56×56, 112×112) gespeichert in:\n{target_dir}",
                text_color="#10B981"
            )
            messagebox.showinfo(
                "Twitch Reward-Icons erstellt",
                f"Dein Bild wurde automatisch quadratisch zugeschnitten und in den 3 offiziellen Twitch-Auflösungen gespeichert:\n\n"
                f"• 28×28 px: {os.path.basename(saved_files[0])}\n"
                f"• 56×56 px: {os.path.basename(saved_files[1])}\n"
                f"• 112×112 px: {os.path.basename(saved_files[2])}\n\n"
                f"Ordner: {target_dir}"
            )
        except Exception as e:
            messagebox.showerror("Bild-Fehler", f"Konnte Bild nicht konvertieren:\n{e}")

    def pick_color(self):
        try:
            color = colorchooser.askcolor(initialcolor=self.color, title="Choose Reward Color")[1]
            if color:
                self.color = color
                self.btn_color.configure(text=f"🎨 Hintergrundfarbe: {self.color}", fg_color=self.color)
                self.preview_box.configure(fg_color=self.color)
        except Exception:
            pass

    def save(self):
        try:
            data = {
                "title": self.entry_title.get(),
                "cost": int(self.entry_cost.get()),
                "prompt": self.entry_prompt.get(),
                "is_user_input_required": self.var_input.get(),
                "background_color": self.color,
                "is_enabled": self.var_enabled.get()
            }

            if self.mode == "create":
                self.parent_frame.create_reward(data, local_icon_path=self.local_icon_path)
            else:
                self.parent_frame.update_reward(self.initial_data['id'], data, local_icon_path=self.local_icon_path)

            self.destroy()
        except ValueError:
            messagebox.showerror("Error", "Cost must be a number!")
