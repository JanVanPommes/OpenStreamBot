import os
import sys
import glob
import json
import time
import threading

if getattr(sys, 'frozen', False):
    exe_dir = os.path.dirname(os.path.abspath(sys.executable))
    if os.path.basename(exe_dir).lower() == "bot_internal":
        BASE_DIR = os.path.dirname(exe_dir)
    else:
        BASE_DIR = exe_dir
else:
    BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

VARIABLES_FILE = os.path.join(BASE_DIR, "variables.json")


def _infer_value(raw_val):
    """Converts string representation to int, float, bool, or str appropriately."""
    if isinstance(raw_val, (int, float, bool)):
        return raw_val
    if raw_val is None:
        return ""
    s = str(raw_val).strip()
    if s.lower() == "true":
        return True
    if s.lower() == "false":
        return False
    try:
        if "." in s:
            f = float(s)
            return int(f) if f.is_integer() and s.endswith(".0") else f
        return int(s)
    except (ValueError, TypeError):
        return str(raw_val)


def _type_name(val):
    if isinstance(val, bool):
        return "bool"
    if isinstance(val, int):
        return "int"
    if isinstance(val, float):
        return "float"
    return "str"


class VariableManager:
    """
    Streamer.bot-style Global & User Variable Manager.
    Supports:
    - Persistent variables (stored in variables.json across restarts)
    - Session / Non-persistent variables (stored in memory for current session)
    - Global scope and Per-User scope
    - Operations: set, increment/add, decrement/subtract, multiply, divide, append, reset, delete
    - Automatic migration & two-way sync with legacy counter_<name>.txt files
    """

    def __init__(self, file_path=VARIABLES_FILE, base_dir=BASE_DIR, on_change_callback=None):
        self.file_path = file_path
        self.base_dir = base_dir
        self.on_change_callback = on_change_callback
        self._lock = threading.RLock()

        # Persisted store: {"global": {name: {"value": v, "type": t, "updated_at": ts}}, "users": {user: {name: ...}}}
        self.persisted_global = {}
        self.persisted_users = {}

        # Session (non-persisted) store
        self.session_global = {}
        self.session_users = {}

        self._last_loaded_mtime = 0.0
        self.load()
        self.migrate_legacy_counters()

    def _check_disk_reload(self):
        """Hot-reloads variables.json if modified externally (e.g. by Launcher UI or Cloud Sync)."""
        try:
            if os.path.isfile(self.file_path):
                mtime = os.path.getmtime(self.file_path)
                if mtime > self._last_loaded_mtime:
                    self.load()
        except Exception:
            pass

    def load(self):
        with self._lock:
            if os.path.isfile(self.file_path):
                try:
                    with open(self.file_path, "r", encoding="utf-8") as f:
                        data = json.load(f)
                    if isinstance(data, dict):
                        self.persisted_global = data.get("global", {}) or {}
                        self.persisted_users = data.get("users", {}) or {}
                    self._last_loaded_mtime = os.path.getmtime(self.file_path)
                except Exception as e:
                    print(f"[VariableManager] Error loading {self.file_path}: {e}")

    def save(self):
        with self._lock:
            try:
                data = {
                    "global": self.persisted_global,
                    "users": self.persisted_users
                }
                tmp_path = self.file_path + ".tmp"
                with open(tmp_path, "w", encoding="utf-8") as f:
                    json.dump(data, f, indent=2, ensure_ascii=False)
                    f.flush()
                    try:
                        os.fsync(f.fileno())
                    except OSError:
                        pass
                os.replace(tmp_path, self.file_path)
                self._last_loaded_mtime = os.path.getmtime(self.file_path)
            except Exception as e:
                print(f"[VariableManager] Error saving {self.file_path}: {e}")

        if self.on_change_callback:
            try:
                self.on_change_callback()
            except Exception:
                pass

    def migrate_legacy_counters(self):
        """Imports existing counter_<varName>.txt files into persisted global variables."""
        with self._lock:
            changed = False
            for cfile in glob.glob(os.path.join(self.base_dir, "counter_*.txt")):
                bname = os.path.basename(cfile)
                if bname.startswith("counter_") and bname.endswith(".txt"):
                    var_name = bname[len("counter_"):-len(".txt")].strip()
                    if not var_name:
                        continue
                    try:
                        with open(cfile, "r", encoding="utf-8") as f:
                            raw = f.read().strip()
                        val = _infer_value(raw)
                        existing = self.persisted_global.get(var_name)
                        if existing is None:
                            self.persisted_global[var_name] = {
                                "value": val,
                                "type": _type_name(val),
                                "updated_at": time.time()
                            }
                            changed = True
                            print(f"[VariableManager] Migrated legacy counter '{var_name}' = {val}")
                        elif isinstance(val, (int, float)) and isinstance(existing.get("value"), (int, float)):
                            # If legacy file was updated by a C# script directly, sync newer value
                            c_mtime = os.path.getmtime(cfile)
                            if c_mtime > existing.get("updated_at", 0) and val != existing.get("value"):
                                self.persisted_global[var_name]["value"] = val
                                self.persisted_global[var_name]["updated_at"] = c_mtime
                                changed = True
                    except Exception as e:
                        print(f"[VariableManager] Failed reading counter file {cfile}: {e}")
            if changed:
                self.save()

    def _sync_legacy_counter_file(self, var_name, val):
        """If counter_<var_name>.txt exists, keep it updated for C# script compatibility."""
        cfile = os.path.join(self.base_dir, f"counter_{var_name}.txt")
        if os.path.isfile(cfile):
            try:
                with open(cfile, "w", encoding="utf-8") as f:
                    f.write(str(val))
            except Exception:
                pass

    def get_var(self, name, default="", scope="global", user=None, persisted=None):
        """
        Retrieves a variable value.
        If persisted is None, checks session first, then persisted.
        """
        if not name:
            return default
        self._check_disk_reload()
        self.migrate_legacy_counters()

        with self._lock:
            scope_norm = str(scope or "global").lower().strip()
            if scope_norm == "user":
                u_key = str(user or "").lower().strip()
                if not u_key:
                    return default
                if persisted is False or persisted is None:
                    u_sess = self.session_users.get(u_key, {})
                    if name in u_sess:
                        return u_sess[name].get("value", default)
                if persisted is True or persisted is None:
                    u_pers = self.persisted_users.get(u_key, {})
                    if name in u_pers:
                        return u_pers[name].get("value", default)
                return default
            else:
                if persisted is False or persisted is None:
                    if name in self.session_global:
                        return self.session_global[name].get("value", default)
                if persisted is True or persisted is None:
                    if name in self.persisted_global:
                        return self.persisted_global[name].get("value", default)
                return default

    def set_var(self, name, value, scope="global", user=None, persisted=True):
        """Directly sets a variable value."""
        return self.modify_var(name, operation="set", value=value, scope=scope, user=user, persisted=persisted)

    def modify_var(self, name, operation="set", value="", scope="global", user=None, persisted=True):
        """
        Performs an operation on a variable and returns the new value:
        - set: assigns value
        - increment / add: adds numeric value (default 1)
        - decrement / subtract: subtracts numeric value (default 1)
        - multiply: multiplies by numeric value
        - divide: divides by numeric value
        - append: appends string value
        - reset: sets to 0 (if numeric) or ""
        - delete: removes the variable
        """
        if not name:
            return ""
        self._check_disk_reload()
        op = str(operation or "set").lower().strip()
        scope_norm = str(scope or "global").lower().strip()
        is_persisted = bool(persisted)

        with self._lock:
            if scope_norm == "user":
                u_key = str(user or "default_user").lower().strip() or "default_user"
                store_root = self.persisted_users if is_persisted else self.session_users
                if u_key not in store_root:
                    store_root[u_key] = {}
                target_dict = store_root[u_key]
            else:
                target_dict = self.persisted_global if is_persisted else self.session_global

            if op == "delete":
                target_dict.pop(name, None)
                if is_persisted:
                    self.save()
                return ""

            current_entry = target_dict.get(name)
            current_val = current_entry.get("value") if isinstance(current_entry, dict) else None

            if op == "set":
                new_val = _infer_value(value)
            elif op in ("increment", "add", "+"):
                step = _infer_value(value) if str(value).strip() != "" else 1
                if not isinstance(step, (int, float)):
                    step = 1
                base = current_val if isinstance(current_val, (int, float)) else _infer_value(current_val or 0)
                if not isinstance(base, (int, float)):
                    base = 0
                new_val = base + step
            elif op in ("decrement", "subtract", "-"):
                step = _infer_value(value) if str(value).strip() != "" else 1
                if not isinstance(step, (int, float)):
                    step = 1
                base = current_val if isinstance(current_val, (int, float)) else _infer_value(current_val or 0)
                if not isinstance(base, (int, float)):
                    base = 0
                new_val = base - step
            elif op in ("multiply", "*"):
                factor = _infer_value(value) if str(value).strip() != "" else 1
                if not isinstance(factor, (int, float)):
                    factor = 1
                base = current_val if isinstance(current_val, (int, float)) else _infer_value(current_val or 0)
                if not isinstance(base, (int, float)):
                    base = 0
                new_val = base * factor
            elif op in ("divide", "/"):
                divisor = _infer_value(value) if str(value).strip() != "" else 1
                if not isinstance(divisor, (int, float)) or divisor == 0:
                    divisor = 1
                base = current_val if isinstance(current_val, (int, float)) else _infer_value(current_val or 0)
                if not isinstance(base, (int, float)):
                    base = 0
                res = base / divisor
                new_val = int(res) if isinstance(res, float) and res.is_integer() else res
            elif op == "append":
                base_str = "" if current_val is None else str(current_val)
                new_val = base_str + str(value)
            elif op == "reset":
                if isinstance(current_val, (int, float)):
                    new_val = 0
                else:
                    new_val = 0
            else:
                new_val = _infer_value(value)

            target_dict[name] = {
                "value": new_val,
                "type": _type_name(new_val),
                "updated_at": time.time()
            }

            if scope_norm != "user" and is_persisted:
                self._sync_legacy_counter_file(name, new_val)

            if is_persisted:
                self.save()

            return new_val

    def evaluate_condition(self, left_val, operator, right_val):
        """Evaluates a conditional comparison between left_val and right_val."""
        op = str(operator or "==").strip().lower()
        l_inferred = _infer_value(left_val)
        r_inferred = _infer_value(right_val)

        # Numeric comparison if both are numbers
        if isinstance(l_inferred, (int, float)) and not isinstance(l_inferred, bool) and \
           isinstance(r_inferred, (int, float)) and not isinstance(r_inferred, bool):
            l_num, r_num = float(l_inferred), float(r_inferred)
            if op in ("==", "=", "equals"):
                return l_num == r_num
            if op in ("!=", "<>", "not_equals"):
                return l_num != r_num
            if op == ">":
                return l_num > r_num
            if op == "<":
                return l_num < r_num
            if op == ">=":
                return l_num >= r_num
            if op == "<=":
                return l_num <= r_num

        l_str = str(left_val if left_val is not None else "").strip()
        r_str = str(right_val if right_val is not None else "").strip()

        if op in ("==", "=", "equals"):
            return l_str.lower() == r_str.lower()
        if op in ("!=", "<>", "not_equals"):
            return l_str.lower() != r_str.lower()
        if op == "contains":
            return r_str.lower() in l_str.lower()
        if op == "not_contains":
            return r_str.lower() not in l_str.lower()
        if op == "starts_with":
            return l_str.lower().startswith(r_str.lower())
        if op == "ends_with":
            return l_str.lower().endswith(r_str.lower())
        return False

    def get_all_variables_list(self):
        """Returns a unified list of all variables (persisted & session, global & user) for the UI."""
        self._check_disk_reload()
        self.migrate_legacy_counters()
        items = []
        with self._lock:
            for name, meta in sorted(self.persisted_global.items()):
                items.append({
                    "name": name,
                    "value": meta.get("value", ""),
                    "type": meta.get("type", "str"),
                    "scope": "Global",
                    "user": "",
                    "persisted": True,
                    "updated_at": meta.get("updated_at", 0)
                })
            for name, meta in sorted(self.session_global.items()):
                items.append({
                    "name": name,
                    "value": meta.get("value", ""),
                    "type": meta.get("type", "str"),
                    "scope": "Global",
                    "user": "",
                    "persisted": False,
                    "updated_at": meta.get("updated_at", 0)
                })
            for u_key, u_vars in sorted(self.persisted_users.items()):
                for name, meta in sorted(u_vars.items()):
                    items.append({
                        "name": name,
                        "value": meta.get("value", ""),
                        "type": meta.get("type", "str"),
                        "scope": "User",
                        "user": u_key,
                        "persisted": True,
                        "updated_at": meta.get("updated_at", 0)
                    })
            for u_key, u_vars in sorted(self.session_users.items()):
                for name, meta in sorted(u_vars.items()):
                    items.append({
                        "name": name,
                        "value": meta.get("value", ""),
                        "type": meta.get("type", "str"),
                        "scope": "User",
                        "user": u_key,
                        "persisted": False,
                        "updated_at": meta.get("updated_at", 0)
                    })
        return items

    def clear_session_variables(self):
        with self._lock:
            self.session_global.clear()
            self.session_users.clear()

    def replace_in_text(self, text, ctx=None):
        """
        Replaces local context variables (%var%) as well as:
        - %global.<name>%
        - %userglobal.<name>% / %user.<name>%
        - %<name>% fallback to global variables if not in ctx
        """
        if not isinstance(text, str) or "%" not in text:
            return text
        self._check_disk_reload()
        ctx = ctx or {}

        # 1. Replace explicit local ctx variables first
        for k, v in ctx.items():
            if not k.startswith("_"):
                text = text.replace(f"%{k}%", str(v))

        if "%" not in text:
            return text

        current_user = str(ctx.get("user", "") or "").lower().strip()

        with self._lock:
            # 2. Replace %global.<name>% and %<name>% from session_global then persisted_global
            all_globals = {}
            for k, meta in self.persisted_global.items():
                all_globals[k] = meta.get("value", "")
            for k, meta in self.session_global.items():
                all_globals[k] = meta.get("value", "")

            for k, val in all_globals.items():
                s_val = str(val)
                text = text.replace(f"%global.{k}%", s_val)
                text = text.replace(f"%{k}%", s_val)

            # 3. Replace %userglobal.<name>% and %user.<name>% for current user
            if current_user:
                user_vars = {}
                for k, meta in self.persisted_users.get(current_user, {}).items():
                    user_vars[k] = meta.get("value", "")
                for k, meta in self.session_users.get(current_user, {}).items():
                    user_vars[k] = meta.get("value", "")
                for k, val in user_vars.items():
                    s_val = str(val)
                    text = text.replace(f"%userglobal.{k}%", s_val)
                    text = text.replace(f"%user.{k}%", s_val)

        return text
