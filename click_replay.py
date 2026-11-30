"""A small Windows macro recorder with an HTML/CSS interface and pynput.

Run with:  py -m pip install -r requirements.txt
           py click_replay.py
"""

from __future__ import annotations

import json
import os
import queue
import sys
import threading
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path

import webview

from pynput import keyboard, mouse

from activity_overlay import ActivityOverlay


APP_NAME = "ClickReplay"
APP_VERSION = "1.0.0"
CONTROL_KEYS = {keyboard.Key.f8, keyboard.Key.f9, keyboard.Key.esc}


def data_path() -> Path:
    app_dir = Path(sys.executable).resolve().parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parent
    root = app_dir / "user_data"
    root.mkdir(parents=True, exist_ok=True)
    return root / "recordings.json"


def screen_size() -> tuple[int, int]:
    try:
        import ctypes
        user32 = ctypes.windll.user32
        return user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)
    except Exception:
        return 0, 0


def monitor_rectangles() -> list[tuple[int, int, int, int]]:
    """Return Windows monitor rectangles in virtual-desktop pixel coordinates."""
    try:
        import ctypes
        from ctypes import wintypes

        monitors: list[tuple[int, int, int, int]] = []
        callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HMONITOR, wintypes.HDC, ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)

        def collect(_monitor, _dc, rect, _data):
            area = rect.contents
            monitors.append((area.left, area.top, area.right, area.bottom))
            return True

        ctypes.windll.user32.EnumDisplayMonitors(None, None, callback_type(collect), 0)
        return monitors
    except Exception:
        width, height = screen_size()
        return [(0, 0, width, height)] if width and height else []


def normalize_reference_lines(value: object) -> list[dict[str, int | str]]:
    """Keep only valid, unique persisted guide records."""
    if not isinstance(value, list):
        return []
    lines: list[dict[str, int | str]] = []
    seen: set[tuple[str, int]] = set()
    for item in value:
        if not isinstance(item, dict) or item.get("orientation") not in {"horizontal", "vertical"}:
            continue
        position = item.get("position")
        if isinstance(position, bool):
            continue
        try:
            position = int(position)
        except (TypeError, ValueError):
            continue
        key = (item["orientation"], position)
        if key not in seen:
            lines.append({"orientation": key[0], "position": key[1]})
            seen.add(key)
    return lines


def reference_lines_for_monitor(lines: list[dict[str, int | str]], rect: tuple[int, int, int, int]) -> list[tuple[str, int]]:
    """Return guide positions relative to one monitor, clipped to its bounds."""
    left, top, right, bottom = rect
    clipped: list[tuple[str, int]] = []
    for guide in lines:
        position = int(guide["position"])
        if guide["orientation"] == "vertical" and left <= position < right:
            clipped.append(("vertical", position - left))
        elif guide["orientation"] == "horizontal" and top <= position < bottom:
            clipped.append(("horizontal", position - top))
    return clipped


def encode_key(key: keyboard.Key | keyboard.KeyCode) -> dict:
    if isinstance(key, keyboard.KeyCode) and key.char is not None:
        return {"kind": "char", "value": key.char}
    return {"kind": "key", "value": getattr(key, "name", str(key).replace("Key.", ""))}


def decode_key(value: dict):
    if value["kind"] == "char":
        return keyboard.KeyCode.from_char(value["value"])
    return getattr(keyboard.Key, value["value"])


def encode_button(button: mouse.Button) -> str:
    return button.name


def decode_button(name: str) -> mouse.Button:
    return getattr(mouse.Button, name)


def normalize_shortcut(value: str) -> str:
    """Turn friendly text such as Ctrl+Alt+M into pynput's hotkey format."""
    aliases = {"ctrl": "<ctrl>", "control": "<ctrl>", "alt": "<alt>", "shift": "<shift>", "win": "<cmd>", "windows": "<cmd>", "cmd": "<cmd>"}
    raw_tokens = [token.strip().lower() for token in value.replace(" ", "").split("+") if token.strip()]
    if not raw_tokens:
        return ""
    tokens = [aliases.get(token, f"<{token}>" if token.startswith("f") and token[1:].isdigit() else token) for token in raw_tokens]
    reserved = {"<f8>", "<f9>", "<esc>"}
    modifiers = {"<ctrl>", "<alt>", "<shift>", "<cmd>"}
    if any(token in reserved for token in tokens):
        raise ValueError("F8, F9, and Escape are reserved.")
    if len(tokens) == 1 and not (tokens[0].startswith("<f") and tokens[0].endswith(">")):
        raise ValueError("Use a modifier combination, such as Ctrl+Alt+M, or a single function key.")
    if len(tokens) > 1 and not any(token in modifiers for token in tokens):
        raise ValueError("Shortcut combinations need Ctrl, Alt, Shift, or Windows.")
    try:
        keyboard.HotKey.parse("+".join(tokens))
    except (KeyError, ValueError) as error:
        raise ValueError("That shortcut is not supported.") from error
    return "+".join(tokens)


def display_shortcut(value: str) -> str:
    return value.replace("<ctrl>", "Ctrl").replace("<alt>", "Alt").replace("<shift>", "Shift").replace("<cmd>", "Win").replace("<", "").replace(">", "").upper()


def parse_key_combination(value: str) -> list[keyboard.Key | keyboard.KeyCode]:
    """Parse an editor combination, preserving the left/right modifier chosen."""
    aliases = {
        "ctrl": keyboard.Key.ctrl, "control": keyboard.Key.ctrl,
        "leftctrl": keyboard.Key.ctrl_l, "lctrl": keyboard.Key.ctrl_l, "⌃l": keyboard.Key.ctrl_l,
        "rightctrl": keyboard.Key.ctrl_r, "rctrl": keyboard.Key.ctrl_r, "⌃r": keyboard.Key.ctrl_r,
        "alt": keyboard.Key.alt, "leftalt": keyboard.Key.alt_l, "lalt": keyboard.Key.alt_l,
        "rightalt": keyboard.Key.alt_r, "ralt": keyboard.Key.alt_r,
        "shift": keyboard.Key.shift, "leftshift": keyboard.Key.shift_l, "lshift": keyboard.Key.shift_l,
        "rightshift": keyboard.Key.shift_r, "rshift": keyboard.Key.shift_r,
        "win": keyboard.Key.cmd, "windows": keyboard.Key.cmd, "cmd": keyboard.Key.cmd,
    }
    tokens = [token.strip().lower().replace(" ", "") for token in value.split("+") if token.strip()]
    if len(tokens) < 2:
        raise ValueError("Enter at least two keys, for example Ctrl+W.")
    keys: list[keyboard.Key | keyboard.KeyCode] = []
    for token in tokens:
        if token in aliases:
            keys.append(aliases[token])
        elif len(token) == 1:
            keys.append(keyboard.KeyCode.from_char(token))
        elif token.startswith("f") and token[1:].isdigit() and hasattr(keyboard.Key, token):
            keys.append(getattr(keyboard.Key, token))
        elif hasattr(keyboard.Key, token):
            keys.append(getattr(keyboard.Key, token))
        else:
            raise ValueError(f"Unsupported key: {token}")
    return keys


def key_display(key: dict) -> str:
    """Show sided modifier keys distinctly in the action editor."""
    if key["kind"] == "key":
        labels = {"ctrl_l": "⌃L", "ctrl_r": "⌃R", "alt_l": "⌥L", "alt_r": "⌥R", "shift_l": "⇧L", "shift_r": "⇧R"}
        return labels.get(key["value"], key["value"].replace("_", " ").title())
    return key["value"].upper()


@dataclass
class Recording:
    id: str
    name: str
    created_at: float
    screen: list[int]
    events: list[dict] = field(default_factory=list)
    hotkey: str = ""
    group: str = ""
    favorite: bool = False

    @property
    def duration(self) -> float:
        return self.events[-1]["t"] if self.events else 0.0


class Library:
    def __init__(self):
        self.path = data_path()
        self.recordings: list[Recording] = []
        self.settings = {"macro_shortcuts_enabled": True, "countdown_seconds": 3, "repeat_count": 1, "repeat_interval_seconds": 0, "reference_lines_enabled": False, "reference_lines": []}
        self.load()

    def load(self):
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8")) if self.path.exists() else {"recordings": []}
            self.recordings = [Recording(**item) for item in raw.get("recordings", [])]
            self.settings.update(raw.get("settings", {}))
        except (OSError, json.JSONDecodeError, TypeError):
            self.recordings = []

    def save(self):
        payload = {"version": 1, "settings": self.settings, "recordings": [asdict(item) for item in self.recordings]}
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        temporary.replace(self.path)

    def find(self, recording_id: str | None) -> Recording | None:
        return next((item for item in self.recordings if item.id == recording_id), None)


class Value:
    """Tiny get/set holder so the Python controller stays independent of UI toolkits."""
    def __init__(self, value=None):
        self.value = value

    def get(self):
        return self.value

    def set(self, value):
        self.value = value


class WebBridge:
    def __init__(self, app):
        self._app = app

    def action(self, name, value=None):
        return self._app.web_action(name, value)

    def tick(self):
        return self._app.tick()


class MacroApp:
    def __init__(self):
        self.library = Library()
        self.current: Recording | None = None
        self.recording = False
        self.playing = False
        self.cancel_playback = threading.Event()
        self.pause_playback = threading.Event()
        self.playback_phase = "Playing"
        self.paused_at = None
        self.capture_lock = threading.RLock()
        self.captured_down = {}
        self.overlay_clicks = set()
        self.activity = ActivityOverlay(
            monitor_rectangles, lambda: self.post(self.toggle_pause), lambda: self.post(self.stop_active)
        )
        self.ui_queue: queue.Queue = queue.Queue()
        self.macro_shortcuts_enabled = bool(self.library.settings.get("macro_shortcuts_enabled", True))
        self.countdown_seconds = max(0, min(15, int(self.library.settings.get("countdown_seconds", 3))))
        self.repeat_count = max(1, min(999, int(self.library.settings.get("repeat_count", 1))))
        self.repeat_interval_seconds = max(0, min(3600, float(self.library.settings.get("repeat_interval_seconds", 0))))
        self.reference_lines = normalize_reference_lines(self.library.settings.get("reference_lines", []))
        self.reference_lines_enabled = bool(self.library.settings.get("reference_lines_enabled", False))
        self.macro_hotkeys: dict[str, keyboard.HotKey] = {}
        self.started_at = 0.0
        self.size_presets = {
            "Compact": (1120, 800),
            "Standard": (1540, 970),
            "Wide": (1800, 1030),
        }
        self.size_var = Value(self.library.settings.get("window_size", "Standard"))
        if self.size_var.get() not in self.size_presets:
            self.size_var.set("Standard")
        self.status = Value("Ready · F8 record · F9 play · Esc stop")
        self.search_var = Value("")
        self.countdown_var = Value(self.countdown_seconds)
        self.repeat_count_var = Value(self.repeat_count)
        self.repeat_interval_var = Value(f"{self.repeat_interval_seconds:g}")
        self.shortcut_toggle = Value(self.macro_shortcuts_enabled)
        self.reference_toggle = Value(self.reference_lines_enabled)
        self.reference_x = Value("")
        self.reference_y = Value("")
        self.playback_fraction = 0.0
        self.web_ready = False
        self.closed = False
        self.window_bounds = None
        self.mouse_listener = mouse.Listener(on_click=self.on_click)
        self.key_listener = keyboard.Listener(on_press=self.on_key_press, on_release=self.on_key_release)
        self.rebuild_macro_hotkeys()
        self.hotkey_listener = keyboard.Listener(on_press=self.on_hotkey, on_release=self.on_hotkey_release)
        self.build_ui()
        self.reference_overlay = ActivityOverlay(monitor_rectangles, lambda: None, lambda: None)
        self.reference_preview = ActivityOverlay(monitor_rectangles, lambda: None, lambda: None)
        self.refresh_reference_lines(save=False)
        self.mouse_listener.start()
        self.key_listener.start()
        self.hotkey_listener.start()
        self.refresh_list()
        self.web_window.events.loaded += self.on_web_loaded
        self.web_window.events.closing += self.on_web_closing

    def build_ui(self):
        self.window_maximized = False
        assets = Path(__file__).resolve().parent / "ui"
        html = (assets / "index.html").read_text(encoding="utf-8-sig")
        css = (assets / "app.css").read_text(encoding="utf-8-sig")
        javascript = (assets / "app.js").read_text(encoding="utf-8-sig")
        html = html.replace('<link rel="stylesheet" href="app.css">', f"<style>{css}</style>")
        html = html.replace('<script src="app.js"></script>', f"<script>{javascript}</script>")
        self.web_window = webview.create_window(
            APP_NAME, html=html,
            js_api=WebBridge(self), width=self.size_presets[self.size_var.get()][0],
            height=self.size_presets[self.size_var.get()][1],
            min_size=self.size_presets["Compact"], resizable=False, frameless=True,
            easy_drag=False, background_color="#f1f6f7")
        self.web_window.events.maximized += lambda: self.update_window_state(True)
        self.web_window.events.restored += lambda: self.update_window_state(False)

    def update_window_state(self, maximized):
        self.window_maximized = maximized
        self.post(self.push_state)

    def begin_window_drag(self):
        import ctypes
        from ctypes import wintypes
        from System import Action

        form = self.web_window.native

        def move():
            user = ctypes.windll.user32
            if not user.GetAsyncKeyState(1) & 0x8000:
                return
            user.ReleaseCapture()
            send = user.SendMessageW
            send.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
            send.restype = ctypes.c_ssize_t
            send(form.Handle.ToInt64(), 0x0112, 0xF012, 0)  # SC_MOVE | HTCAPTION

        form.BeginInvoke(Action(move))

    def on_web_loaded(self):
        if self.web_ready:
            return
        self.web_ready = True
        threading.Thread(target=self.run_ui_queue, daemon=True).start()
        self.push_state()

    def run_ui_queue(self):
        # WebView timers can be throttled when its window is minimized.
        while not self.closed:
            self.drain_ui_queue()
            time.sleep(0.04)

    def on_web_closing(self):
        self.close()

    def tick(self):
        self.drain_ui_queue()
        return True

    def web_call(self, script):
        if self.web_ready and self.web_window:
            try:
                self.web_window.evaluate_js(script)
            except Exception:
                self.web_ready = False

    def push_state(self):
        if not self.web_ready:
            return
        item = self.current
        term = self.search_var.get().strip().casefold()
        library_items = sorted(self.library.recordings, key=lambda record: record.created_at, reverse=True)
        recordings = [{"id": item.id, "name": item.name, "count": len(item.events),
                       "duration": f"{item.duration:.2f}s", "hotkey": item.hotkey,
                       "favorite": item.favorite, "group": item.group} for item in library_items
                      if not term or any(term in text.casefold()
                                         for text in (item.name, item.hotkey, item.group))]
        groups = sorted({record.group for record in library_items if record.group}, key=str.casefold)
        data = {"recordings": recordings, "groups": groups, "selected": item.id if item else None,
                "privacyNoticeRequired": not self.library.settings.get("privacy_notice_acknowledged", False),
                "maximized": self.window_maximized,
                "duration": f"{item.duration:.2f}" if item else None,
                "title": item.name if item else "Select a recording",
                "appVersion": APP_VERSION,
                "hotkey": display_shortcut(item.hotkey) if item and item.hotkey else "",
                "size": self.size_var.get(),
                "info": f"{len(item.events)} events · {item.duration:.2f}s" if item else "Your saved actions will appear here.",
                "warning": self.warning_for(item), "status": self.status.get(),
                "recording": self.recording, "playing": self.playing,
                "paused": self.paused_at is not None or self.pause_playback.is_set(),
                "countdown": self.countdown_seconds, "repeat": self.repeat_count,
                "interval": self.repeat_interval_seconds, "shortcuts": self.macro_shortcuts_enabled,
                "referenceEnabled": self.reference_lines_enabled, "referenceLines": self.reference_lines,
                "actions": [self.timeline_input(event) for event in item.events] if item else []}
        self.web_call(f"window.renderState({json.dumps(data, ensure_ascii=False)});")

    def warning_for(self, item):
        if not item:
            return ""
        rectangles = monitor_rectangles()
        offscreen = sum(
            event["type"] == "click" and not any(
                left <= event["x"] < right and top <= event["y"] < bottom
                for left, top, right, bottom in rectangles
            ) for event in item.events
        ) if rectangles else 0
        if offscreen:
            return f"{offscreen} mouse events are outside the connected displays."
        width, height = screen_size()
        return "" if item.screen == [width, height] else f"Recorded on {item.screen[0]} × {item.screen[1]}. Playback uses desktop pixels."

    def web_action(self, name, value=None):
        if (self.recording or self.playing) and name in {
            "select", "refresh", "search", "sort", "rename", "delete", "duplicate",
            "shortcut", "import", "timelineDelete", "timelineDelay", "timelineMove",
            "timelineKeys", "timelineMouse", "timelineClickDuration", "timelineLabel", "group",
        }:
            return False
        if name == "refresh": self.refresh_list()
        elif name == "acknowledgePrivacy":
            self.library.settings["privacy_notice_acknowledged"] = True
            try:
                self.library.save()
            except OSError:
                self.library.settings.pop("privacy_notice_acknowledged", None)
                return False
        elif name == "select":
            item = self.library.find(value)
            if item:
                self.current = item
                self.refresh_list(item.id)
        elif name == "record": self.toggle_record(minimize=True)
        elif name == "stop": self.stop_active()
        elif name == "play": self.play_selected()
        elif name == "rename": self.rename_selected(value)
        elif name == "delete": self.delete_selected(value)
        elif name == "deleteBatch":
            if self.recording or self.playing or not isinstance(value, list):
                return False
            ids = {record_id for record_id in value if isinstance(record_id, str)}
            previous = self.library.recordings
            remaining = [item for item in previous if item.id not in ids]
            count = len(previous) - len(remaining)
            if not count:
                return False
            self.library.recordings = remaining
            try:
                self.library.save()
            except OSError:
                self.library.recordings = previous
                return "Could not save the deletion."
            if self.current and self.current.id in ids:
                self.current = None
            self.rebuild_macro_hotkeys()
            self.status.set(f"Deleted {count} recording(s)")
        elif name == "duplicate": self.duplicate_recording(value)
        elif name == "shortcut": self.assign_shortcut(value)
        elif name == "edit": self.edit_actions(value)
        elif name == "search": self.search_var.set(str(value or "")); self.refresh_list()
        elif name == "favorite":
            item = self.library.find(value)
            if not item:
                return False
            previous = item.favorite
            item.favorite = not previous
            try:
                self.library.save()
            except OSError:
                item.favorite = previous
                self.status.set("Could not save the favorite.")
        elif name == "size": self.set_window_size(value)
        elif name == "playback": self.apply_web_playback(value)
        elif name == "shortcuts": self.shortcut_toggle.set(bool(value)); self.toggle_macro_shortcuts()
        elif name == "reference": self.reference_toggle.set(bool(value)); self.toggle_reference_lines()
        elif name in ("addX", "addY"):
            result = self.add_reference_line("vertical" if name == "addX" else "horizontal", value)
            if isinstance(result, dict):
                self.reference_preview.hide()
            self.push_state()
            return result
        elif name == "previewGuide":
            return self.preview_reference_line(value)
        elif name == "cancelGuidePreview":
            self.reference_preview.hide()
            return True
        elif name == "editGuide":
            result = self.edit_reference_line(value)
            if isinstance(result, dict):
                self.reference_preview.hide()
            self.push_state()
            return result
        elif name == "removeGuide": self.remove_web_guide(int(value))
        elif name == "clearGuides": self.clear_reference_lines()
        elif name == "import": self.import_macro()
        elif name == "export": self.export_selected()
        elif name == "undoDelete": self.restore_deleted()
        elif name == "dragWindow":
            if not self.window_maximized:
                self.begin_window_drag()
            return True
        elif name == "minimize":
            self.web_window.minimize()
            return True
        elif name == "toggleMaximize":
            if self.window_maximized:
                self.web_window.restore()
            else:
                self.web_window.maximize()
            return True
        elif name == "close":
            self.web_window.destroy()
            return True
        elif name == "timelineDelete": self.delete_action(int(value))
        elif name == "timelineDelay": self.edit_action_delay(int(value["index"]), float(value["delay"]))
        elif name == "timelineClickDuration": self.edit_click_duration(value)
        elif name == "timelineLabel":
            item = self.library.find(value["id"])
            index = value["index"]
            if not item or item is not self.current or not isinstance(index, int) or not 0 <= index < len(item.events):
                return False
            event = item.events[index]
            previous = event.get("label")
            label = str(value["label"]).strip()[:120]
            if label:
                event["label"] = label
            else:
                event.pop("label", None)
            try:
                self.library.save()
            except OSError:
                if previous is None:
                    event.pop("label", None)
                else:
                    event["label"] = previous
                return "Could not save the action label."
        elif name == "group":
            item = self.library.find(value["id"])
            if not item:
                return False
            group = str(value["group"]).strip()[:60]
            previous = item.group
            item.group = next((record.group for record in self.library.recordings
                               if record.group.casefold() == group.casefold()), group)
            try:
                self.library.save()
            except OSError:
                item.group = previous
                return "Could not save the group."
        elif name == "timelineMove": self.move_action(int(value["index"]), int(value["direction"]))
        elif name == "timelineKeys": self.insert_key_combination(str(value or ""))
        elif name == "timelineMouse":
            result = self.insert_mouse_click(value)
            self.push_state()
            return result
        self.push_state()
        return True

    def apply_web_playback(self, values):
        try:
            self.countdown_seconds = max(0, min(15, int(values.get("countdown", 0))))
            self.repeat_count = max(1, min(999, int(values.get("repeat", 1))))
            self.repeat_interval_seconds = max(0, min(3600, float(values.get("interval", 0))))
        except (TypeError, ValueError, AttributeError):
            return
        self.countdown_var.set(self.countdown_seconds)
        self.repeat_count_var.set(self.repeat_count)
        self.repeat_interval_var.set(self.repeat_interval_seconds)
        self.save_playback_settings()

    def set_window_size(self, name):
        if name not in self.size_presets:
            return
        self.size_var.set(name)
        width, height = self.size_presets[name]
        self.web_window.resize(width, height)
        self.library.settings["window_size"] = name
        self.library.save()

    def remove_web_guide(self, index):
        if 0 <= index < len(self.reference_lines):
            self.reference_lines.pop(index)
            self.refresh_reference_lines()

    def delete_action(self, index):
        if self.current and 0 <= index < len(self.current.events):
            self.current.events.pop(index)
            self.library.save()
            self.push_state()
            self.status.set("Action removed")

    def duplicate_recording(self, recording_id=None):
        source = self.library.find(recording_id) or self.current
        if not source:
            return
        copy = Recording(str(uuid.uuid4()), f"{source.name} copy", time.time(), list(source.screen),
                         json.loads(json.dumps(source.events)), group=source.group)
        self.library.recordings.insert(0, copy)
        self.library.save()
        self.refresh_list(copy.id)
        self.status.set("Recording duplicated")

    def edit_click_duration(self, values):
        item = self.current
        if not item or not self.library.find(item.id):
            return
        try:
            index, duration = int(values["index"]), float(values["duration"])
            if not 0 <= index < len(item.events) or not 0 <= duration <= 3600:
                raise ValueError
        except (KeyError, TypeError, ValueError, OverflowError):
            self.status.set("Enter a click duration from 0 to 3600 seconds.")
            return
        press = item.events[index]
        if press["type"] != "click" or not press["pressed"]:
            return
        same_button = [event for event in item.events[index + 1:]
                       if event["type"] == "click" and event["button"] == press["button"]]
        if not same_button or same_button[0]["pressed"]:
            return
        end = round(press["t"] + duration, 4)
        if len(same_button) > 1 and end > same_button[1]["t"]:
            self.status.set("Click duration cannot extend past the next event for that button.")
            return
        release = same_button[0]
        updated = [{**event, "t": end} if event is release else event for event in item.events]
        previous = item.events
        item.events = sorted(updated, key=lambda event: event["t"])
        try:
            self.library.save()
        except OSError:
            item.events = previous
            self.status.set("Could not save the click duration.")
            return
        self.status.set(f"Click duration set to {duration:g} s")

    def edit_action_delay(self, index, delay):
        if not self.current or not 0 <= index < len(self.current.events) or delay < 0:
            return
        previous = self.current.events[index - 1]["t"] if index else 0
        shift = delay - max(0, self.current.events[index]["t"] - previous)
        for event in self.current.events[index:]:
            event["t"] = round(max(0, event["t"] + shift), 4)
        self.library.save()
        self.push_state()

    def move_action(self, index, direction):
        if not self.current:
            return
        target = index + direction
        if 0 <= index < len(self.current.events) and 0 <= target < len(self.current.events):
            self.current.events[index], self.current.events[target] = self.current.events[target], self.current.events[index]
            # Keep chronological slots stable while swapping their actions.
            self.current.events[index]["t"], self.current.events[target]["t"] = self.current.events[target]["t"], self.current.events[index]["t"]
            self.library.save()
            self.push_state()

    def insert_mouse_click(self, values):
        item = self.library.find(self.current.id) if self.current else None
        if not item or self.recording or self.playing:
            return False
        try:
            x, y = int(values["x"]), int(values["y"])
            duration = float(values["duration"])
            button = values["button"]
            if button not in ("left", "right", "middle") or not 0 <= duration <= 60:
                raise ValueError
        except (KeyError, TypeError, ValueError, OverflowError):
            return "Enter whole-number coordinates and a duration from 0 to 60 seconds."
        if not any(left <= x < right and top <= y < bottom
                   for left, top, right, bottom in monitor_rectangles()):
            return "That position is outside the connected displays."

        start = item.duration
        click = {"type": "click", "x": x, "y": y, "button": button}
        item.events.extend([
            {**click, "t": start, "pressed": True},
            {**click, "t": round(start + duration, 4), "pressed": False},
        ])
        try:
            self.library.save()
        except OSError:
            del item.events[-2:]
            return "Could not save the recording."
        self.status.set("Mouse click inserted")
        return True

    def insert_key_combination(self, text):
        if not self.current or not text:
            return
        try:
            keys = parse_key_combination(text)
        except ValueError as error:
            self.status.set(str(error))
            return
        events = self.current.events
        stamp = events[-1]["t"] if events else 0.0
        events.extend([{"t": stamp, "type": "key", "action": "down", "key": encode_key(key)} for key in keys])
        events.extend([{"t": stamp, "type": "key", "action": "up", "key": encode_key(key)} for key in reversed(keys)])
        self.library.save()
        self.push_state()
        self.status.set("Keyboard combination inserted")

    def show_native_dialog(self, kind, **options):
        if kind == "open":
            return self.web_window.create_file_dialog(webview.OPEN_DIALOG, **options)
        if kind == "save":
            return self.web_window.create_file_dialog(webview.SAVE_DIALOG, **options)
        return None

    def import_macro(self):
        paths = self.show_native_dialog("open", allow_multiple=False, file_types=("Macro JSON (*.json)",))
        if not paths: return
        try:
            payload = json.loads(Path(paths[0]).read_text(encoding="utf-8"))
            rows = payload if isinstance(payload, list) else payload.get("recordings", [payload])
            imported = [Recording(**row) for row in rows]
            self.library.recordings = imported + self.library.recordings
            self.library.save(); self.rebuild_macro_hotkeys()
            self.refresh_list(select_id=imported[0].id if imported else None)
            self.status.set(f"Imported {len(imported)} recording(s)")
        except (OSError, ValueError, TypeError, KeyError) as error:
            self.status.set(f"Import failed: {error}")

    def export_selected(self):
        if not self.current: return
        path = self.show_native_dialog("save", save_filename=f"{self.current.name}.json", file_types=("Macro JSON (*.json)",))
        if isinstance(path, (list, tuple)): path = path[0] if path else None
        if path:
            Path(path).write_text(json.dumps(asdict(self.current), indent=2), encoding="utf-8")
            self.status.set("Recording exported")

    def restore_deleted(self):
        return

    def on_hotkey(self, key):
        if key == keyboard.Key.f8:
            self.post(self.toggle_record)
        elif key == keyboard.Key.f9:
            self.post(self.play_selected)
        elif key == keyboard.Key.esc:
            self.post(self.stop_active)
        elif self.macro_shortcuts_enabled and not self.recording and not self.playing:
            key = self.hotkey_listener.canonical(key)
            for hotkey in self.macro_hotkeys.values():
                hotkey.press(key)

    def on_hotkey_release(self, key):
        if self.macro_shortcuts_enabled:
            key = self.hotkey_listener.canonical(key)
            for hotkey in self.macro_hotkeys.values():
                hotkey.release(key)

    def rebuild_macro_hotkeys(self):
        self.macro_hotkeys = {}
        for item in self.library.recordings:
            if not item.hotkey:
                continue
            try:
                shortcut = normalize_shortcut(item.hotkey)
                item.hotkey = shortcut
                self.macro_hotkeys[item.id] = keyboard.HotKey(keyboard.HotKey.parse(shortcut), lambda record=item: self.post(self.play_recording, record))
            except ValueError:
                item.hotkey = ""

    def post(self, callback, *args):
        self.ui_queue.put((callback, args))

    def drain_ui_queue(self):
        changed = False
        try:
            while True:
                callback, args = self.ui_queue.get_nowait()
                callback(*args)
                changed = True
        except queue.Empty:
            pass
        if changed:
            self.push_state()

    def timestamp(self) -> float:
        return round(time.monotonic() - self.started_at, 4)

    def add_event(self, kind, identity, down, **data):
        with self.capture_lock:
            if not self.recording or self.paused_at is not None or not self.current:
                return
            token = kind, identity
            if down:
                self.captured_down[token] = data
            elif self.captured_down.pop(token, None) is None:
                return
            self.current.events.append({"t": self.timestamp(), "type": kind, **data})
        self.post(self.push_state)

    def finish_captured_inputs(self):
        for (kind, _), data in self.captured_down.items():
            release = dict(data)
            if kind == "click":
                release["pressed"] = False
            else:
                release["action"] = "up"
            self.current.events.append({"t": self.timestamp(), "type": kind, **release})
        self.captured_down.clear()

    def on_click(self, x, y, button, pressed):
        with self.capture_lock:
            if pressed and self.activity.contains_button(x, y):
                self.overlay_clicks.add(button)
                return
            if button in self.overlay_clicks:
                if not pressed:
                    self.overlay_clicks.discard(button)
                return
            self.add_event("click", button, pressed, x=x, y=y, button=encode_button(button), pressed=pressed)

    def on_key_press(self, key):
        if key not in CONTROL_KEYS:
            self.add_event("key", key, True, action="down", key=encode_key(key))

    def on_key_release(self, key):
        if key not in CONTROL_KEYS:
            self.add_event("key", key, False, action="up", key=encode_key(key))

    def toggle_pause(self):
        if self.recording:
            with self.capture_lock:
                if self.paused_at is None:
                    self.finish_captured_inputs()
                    self.paused_at = time.monotonic()
                else:
                    self.started_at += time.monotonic() - self.paused_at
                    self.paused_at = None
                label = "Recording Paused" if self.paused_at is not None else "Recording"
            self.activity.update(label, 0x29BFFB if self.paused_at is not None else 0x625AFF)
            self.status.set(label)
        elif self.playing and not self.cancel_playback.is_set():
            if self.pause_playback.is_set():
                self.pause_playback.clear()
                self.activity.update(self.playback_phase, 0xECD527)
                self.status.set(self.playback_phase)
            else:
                self.pause_playback.set()
                self.activity.update("Pausing…", 0x29BFFB)
                self.status.set("Pausing playback…")
        self.push_state()

    def refresh_reference_lines(self, save: bool = True):
        self.reference_lines = normalize_reference_lines(self.reference_lines)
        if self.reference_lines_enabled:
            self.reference_overlay.show_lines(self.reference_lines)
        else:
            self.reference_overlay.hide()
        if save:
            self.library.settings["reference_lines_enabled"] = self.reference_lines_enabled
            self.library.settings["reference_lines"] = self.reference_lines
            self.library.save()

    def toggle_reference_lines(self):
        self.reference_lines_enabled = self.reference_toggle.get()
        self.refresh_reference_lines()
        self.status.set("Reference lines shown" if self.reference_lines_enabled else "Reference lines hidden")

    def reference_position(self, orientation, value):
        monitors = monitor_rectangles()
        if not monitors:
            raise ValueError("No connected display was detected.")
        coordinate = str(value if value is not None else "").strip()
        if not coordinate:
            x, y = mouse.Controller().position
            left, top, right, bottom = next(
                (rect for rect in monitors if rect[0] <= x < rect[2] and rect[1] <= y < rect[3]),
                monitors[0],
            )
            position = (left + right) // 2 if orientation == "vertical" else (top + bottom) // 2
        else:
            try:
                position = int(coordinate)
            except ValueError:
                axis = "X" if orientation == "vertical" else "Y"
                raise ValueError(f"Enter a whole-number {axis} coordinate.") from None
        guide = {"orientation": orientation, "position": position}
        if not any(reference_lines_for_monitor([guide], rect) for rect in monitors):
            raise ValueError("That coordinate is outside the connected screens.")
        return position

    def preview_reference_line(self, values):
        orientation = values.get("orientation")
        if orientation not in ("vertical", "horizontal"):
            return False
        try:
            position = self.reference_position(orientation, values.get("position"))
        except ValueError as error:
            self.reference_preview.hide()
            return str(error)
        target = values.get("target")
        self.reference_preview.preview_line(
            orientation, position,
            lambda axis, coordinate: self.post(self.preview_moved, target, axis, coordinate),
        )
        return {"position": position}

    def preview_moved(self, target, orientation, position):
        self.web_call(f"window.guidePreviewMoved({json.dumps(target)}, {json.dumps(orientation)}, {position});")

    def add_reference_line(self, orientation: str, value):
        try:
            position = self.reference_position(orientation, value)
        except ValueError as error:
            return str(error)
        guide = {"orientation": orientation, "position": position}
        if guide not in self.reference_lines:
            self.reference_lines.append(guide)
        self.reference_lines_enabled = True
        self.reference_toggle.set(True)
        self.refresh_reference_lines()
        axis = "X" if orientation == "vertical" else "Y"
        return {"message": f"{orientation.title()} line shown at {axis} = {position}."}

    def remove_reference_line(self):
        self.remove_web_guide(getattr(self, "selected_guide", -1))

    def edit_reference_line(self, values):
        try:
            index = int(values["index"])
            position = int(values["position"])
            if not 0 <= index < len(self.reference_lines):
                return "That reference line no longer exists."
        except (KeyError, TypeError, ValueError):
            return "Enter a whole-number coordinate."

        original = self.reference_lines[index]
        if original != values.get("original"):
            return "That reference line changed. Try again."
        updated = {**original, "position": position}
        if not any(reference_lines_for_monitor([updated], rect) for rect in monitor_rectangles()):
            return "That coordinate is outside the connected screens."
        if updated != original and updated in self.reference_lines:
            return "A reference line already exists at that coordinate."
        self.reference_lines[index] = updated
        self.refresh_reference_lines()
        axis = "X" if updated["orientation"] == "vertical" else "Y"
        return {"message": f"Reference line updated to {axis} = {position}."}

    def clear_reference_lines(self):
        if not self.reference_lines:
            return
        self.reference_lines = []
        self.refresh_reference_lines()
        self.status.set("Reference lines cleared")

    def toggle_macro_shortcuts(self):
        self.macro_shortcuts_enabled = self.shortcut_toggle.get()
        self.library.settings["macro_shortcuts_enabled"] = self.macro_shortcuts_enabled
        self.library.save()
        self.status.set("Macro shortcuts enabled" if self.macro_shortcuts_enabled else "Macro shortcuts disabled")

    def save_countdown(self, _event=None):
        self.save_playback_settings(_event)

    def save_playback_settings(self, _event=None):
        try:
            value = int(self.countdown_var.get())
        except (ValueError, TypeError):
            value = 3
        self.countdown_seconds = max(0, min(15, value))
        self.countdown_var.set(self.countdown_seconds)
        try:
            count = int(self.repeat_count_var.get())
        except (ValueError, TypeError):
            count = 1
        self.repeat_count = max(1, min(999, count))
        self.repeat_count_var.set(self.repeat_count)
        try:
            interval = float(self.repeat_interval_var.get())
        except (ValueError, TypeError):
            interval = 0
        self.repeat_interval_seconds = max(0, min(3600, interval))
        self.repeat_interval_var.set(self.repeat_interval_seconds)
        self.library.settings["countdown_seconds"] = self.countdown_seconds
        self.library.settings["repeat_count"] = self.repeat_count
        self.library.settings["repeat_interval_seconds"] = self.repeat_interval_seconds
        self.library.save()
        self.status.set(f"Playback: wait {self.countdown_seconds}s, run {self.repeat_count} time(s), interval {self.repeat_interval_seconds:g}s")
        self.push_state()

    def toggle_record(self, minimize=False):
        if self.recording:
            self.stop_recording()
        elif not self.playing:
            if not self.library.settings.get("privacy_notice_acknowledged", False):
                self.push_state()
                return
            if minimize:
                self.web_window.minimize()
            name = f"Macro {len(self.library.recordings) + 1}"
            width, height = screen_size()
            self.current = Recording(str(uuid.uuid4()), name, time.time(), [width, height])
            self.paused_at = None
            self.recording, self.started_at = True, time.monotonic()
            self.activity.show("Recording", 0x625AFF)
            self.status.set("Recording — press F8 or Escape to finish")
            self.push_state()

    def stop_recording(self):
        if not self.recording:
            return
        with self.capture_lock:
            if self.paused_at is None:
                self.finish_captured_inputs()
            self.recording = False
            self.paused_at = None
        self.activity.hide()
        if self.current and self.current.events:
            self.library.recordings.insert(0, self.current)
            self.library.save()
            self.status.set(f"Saved {self.current.name}")
            self.refresh_list(select_id=self.current.id)
        else:
            self.current = None
            self.status.set("No actions captured — recording discarded")
            self.push_state()

    def stop_active(self):
        if self.recording:
            self.stop_recording()
        if self.playing:
            self.cancel_playback.set()
            self.status.set("Stopping playback…")

    def refresh_list(self, select_id: str | None = None):
        target = select_id or (self.current.id if self.current else None)
        self.current = self.library.find(target)
        self.push_state()

    def delete_selected(self, recording_id=None):
        if recording_id:
            self.current = self.library.find(recording_id)
        if self.recording or self.playing or not self.current or self.current not in self.library.recordings:
            return
        item = self.current
        self.library.recordings.remove(item)
        self.rebuild_macro_hotkeys()
        self.library.save()
        self.current = None
        self.refresh_list()
        self.status.set(f"Deleted {item.name}")

    def rename_selected(self, name=None):
        if self.recording or self.playing or not self.current or self.current not in self.library.recordings:
            return
        if name is None:
            self.web_call("window.openDialog('rename', {value: " + json.dumps(self.current.name) + "})")
            return
        if name and name.strip():
            self.current.name = name.strip()
            self.library.save()
            self.refresh_list(select_id=self.current.id)
            self.status.set("Recording renamed")

    def timeline_input(self, event):
        label = self.event_label(event)
        payload = {"time": f"{event['t']:.4f}", "label": label, "note": event.get("label", ""),
                   "summary": label, "kind": event["type"]}
        if event["type"] == "click":
            payload.update(input=f"mouse:{event['button']}", kind="mouse",
                           down=event["pressed"],
                           summary=f"Mouse {event['button']} click at {event['x']}, {event['y']}")
        elif event["type"] == "key":
            key = event["key"]
            payload.update(input=f"key:{key['kind']}:{key['value']}", kind="keyboard",
                           down=event["action"] == "down", summary=f"Key press · {key_display(key)}")
        return payload

    def event_label(self, event: dict) -> str:
        if event["type"] == "click":
            state = "press" if event["pressed"] else "release"
            return f"Mouse {event['button']} {state} at {event['x']}, {event['y']}"
        return f"Key {event['action']}  {key_display(event['key'])}"

    def edit_actions(self):
        if self.recording or self.playing or not self.current or self.current not in self.library.recordings:
            return
        self.web_call("window.showTimeline && window.showTimeline()")
        self.push_state()

    def assign_shortcut(self, answer=None):
        if self.recording or self.playing or not self.current or self.current not in self.library.recordings:
            return
        if answer is None:
            shortcut = display_shortcut(self.current.hotkey)
            self.web_call(f"window.openDialog('shortcut', {{value: {json.dumps(shortcut)}}})")
            return
        try:
            hotkey = normalize_shortcut(answer)
        except ValueError as error:
            self.status.set(str(error))
            return
        other = next((item for item in self.library.recordings if item is not self.current and item.hotkey == hotkey), None)
        if other:
            self.status.set(f"{hotkey.upper()} is already assigned to '{other.name}'.")
            return
        self.current.hotkey = hotkey
        self.rebuild_macro_hotkeys()
        self.library.save()
        self.push_state()
        self.status.set(f"Shortcut {'removed' if not hotkey else 'set to ' + display_shortcut(hotkey)}")

    def play_selected(self):
        self.play_recording(self.current)

    def play_recording(self, item: Recording | None):
        if self.recording or self.playing or not item or not item.events:
            return
        self.current = item
        self.refresh_list(select_id=item.id)
        self.playing = True
        self.cancel_playback.clear()
        self.pause_playback.clear()
        self.save_playback_settings()
        self.playback_phase = "Playback countdown" if self.countdown_seconds else "Playing"
        self.activity.show(self.playback_phase, 0xECD527)
        threading.Thread(target=self.playback, args=(item, self.countdown_seconds, self.repeat_count, self.repeat_interval_seconds), daemon=True).start()

    def wait_for_playback(self, seconds, held):
        remaining = seconds
        announced = False
        while not self.cancel_playback.is_set():
            if not held and self.pause_playback.is_set():
                if not announced:
                    self.activity.update("Playback Paused", 0x29BFFB)
                    self.post(self.status.set, "Playback paused")
                    announced = True
                self.cancel_playback.wait(0.02)
                continue
            if announced:
                self.activity.update(self.playback_phase, 0xECD527)
                self.post(self.status.set, self.playback_phase)
                announced = False
            if remaining <= 0:
                return True
            started = time.monotonic()
            self.cancel_playback.wait(min(remaining, 0.02))
            remaining -= time.monotonic() - started
        return False

    def playback(self, item: Recording, countdown: int, repeat_count: int, interval: float):
        held = {}
        try:
            for remaining in range(countdown, 0, -1):
                self.playback_phase = f"Starting in {remaining}s"
                self.activity.update(self.playback_phase, 0xECD527)
                self.post(self.status.set, self.playback_phase)
                if not self.wait_for_playback(1, held):
                    return
            controller_mouse, controller_key = mouse.Controller(), keyboard.Controller()
            for run_number in range(1, repeat_count + 1):
                self.playback_phase = f"Playing {run_number}/{repeat_count}"
                self.activity.update(self.playback_phase, 0xECD527)
                self.post(self.status.set, self.playback_phase)
                previous = 0.0
                for event in item.events:
                    if not self.wait_for_playback(max(0, event["t"] - previous), held):
                        return
                    previous = event["t"]
                    kind = event["type"]
                    if kind == "click":
                        x, y = event["x"], event["y"]
                        key = decode_button(event["button"])
                        down = event["pressed"]
                        send = controller_mouse.press if down else controller_mouse.release
                        controller_mouse.position = (x, y)
                        release = lambda key=key: self.activity.inject_click(
                            *controller_mouse.position, lambda: controller_mouse.release(key)
                        )
                        self.activity.inject_click(x, y, lambda: send(key))
                    elif kind == "key":
                        key = decode_key(event["key"])
                        down = event["action"] == "down"
                        release = lambda key=key: controller_key.release(key)
                        (controller_key.press if down else controller_key.release)(key)
                    else:
                        continue
                    if down:
                        held[kind, key] = release
                    else:
                        held.pop((kind, key), None)
                self.release_playback_inputs(held)
                if run_number < repeat_count and not self.wait_for_playback(interval, held):
                    return
            self.post(self.status.set, f"Finished {item.name}")
        except Exception as error:
            self.post(self.status.set, f"Playback error: {error}")
        finally:
            self.release_playback_inputs(held)
            self.activity.hide()
            self.pause_playback.clear()
            self.playing = False
            if self.cancel_playback.is_set():
                self.post(self.status.set, "Playback cancelled")

    @staticmethod
    def release_playback_inputs(held):
        for release in reversed(tuple(held.values())):
            try:
                release()
            except Exception:
                pass
        held.clear()

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.cancel_playback.set()
        self.activity.close()
        self.reference_overlay.close()
        self.reference_preview.close()
        for listener in (self.mouse_listener, self.key_listener, self.hotkey_listener):
            try: listener.stop()
            except Exception: pass


if __name__ == "__main__":
    app = MacroApp()
    icon = Path(__file__).resolve().parent / "ui" / "macro-recorder.ico"
    webview.start(debug=False, icon=str(icon))
