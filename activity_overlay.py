"""Windows desktop activity indicators with their own message pump."""

import ctypes as c
from ctypes import wintypes as w
import logging
import queue
import threading


class ActivityOverlay:
    def __init__(self, monitors, on_pause, on_stop):
        self.monitors = monitors
        self.on_pause = on_pause
        self.on_stop = on_stop
        self.commands = queue.Queue()
        self.buttons = ()
        self.bar = None
        self.bounds = None
        self.input_lock = threading.Lock()
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def show(self, label, color):
        self.commands.put(("show", label, color))

    def update(self, label, color):
        self.commands.put(("update", label, color))

    def hide(self):
        self.commands.put(("hide",))

    def show_lines(self, lines):
        self.commands.put(("lines", tuple(
            (line["orientation"], int(line["position"])) for line in lines
        )))

    def preview_line(self, orientation, position, on_moved):
        self.commands.put(("preview", orientation, position, on_moved))

    def close(self):
        self.commands.put(("close",))
        self.thread.join(timeout=1)

    def contains_button(self, x, y):
        return any(l <= x < r and t <= y < b for l, t, r, b in self.buttons)

    def inject_click(self, x, y, callback):
        # Keep the HUD visible while making it transparent to mouse input.
        with self.input_lock:
            bar = self.bar
            bounds = self.bounds
            if not bar or not bounds or not (bounds[0] <= x < bounds[2] and bounds[1] <= y < bounds[3]):
                return callback()
            user = c.windll.user32
            user.SetWindowLongW(bar, -20, self._style | 0x20)
            try:
                return callback()
            finally:
                user.SetWindowLongW(bar, -20, self._style)

    def _run(self):
        try:
            self._windows()
        except Exception:
            logging.exception("Desktop activity overlay unavailable")

    def _windows(self):
        # ctypes caches function objects on each DLL wrapper. Separate wrappers
        # prevent another overlay from changing this thread's Paint pointer type.
        user, gdi, kernel = (c.WinDLL(name) for name in ("user32", "gdi32", "kernel32"))
        set_dpi = getattr(user, "SetThreadDpiAwarenessContext", None)
        if set_dpi:
            set_dpi.argtypes = [c.c_void_p]
            set_dpi.restype = c.c_void_p
            set_dpi(c.c_void_p(-4))  # Per-monitor DPI aware v2
        pointer = c.c_ssize_t
        proc_type = c.WINFUNCTYPE(pointer, w.HWND, w.UINT, w.WPARAM, w.LPARAM)

        class WindowClass(c.Structure):
            _fields_ = [("style", w.UINT), ("proc", proc_type), ("class_extra", c.c_int),
                        ("window_extra", c.c_int), ("instance", w.HINSTANCE),
                        ("icon", w.HICON), ("cursor", w.HANDLE), ("brush", w.HBRUSH),
                        ("menu", w.LPCWSTR), ("name", w.LPCWSTR)]

        class Paint(c.Structure):
            _fields_ = [("dc", w.HDC), ("erase", w.BOOL), ("rect", w.RECT),
                        ("restore", w.BOOL), ("update", w.BOOL), ("reserved", c.c_byte * 32)]

        def bind(dll, name, result, *args):
            fn = getattr(dll, name)
            fn.restype, fn.argtypes = result, args
            return fn

        default = bind(user, "DefWindowProcW", pointer, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
        create = bind(user, "CreateWindowExW", w.HWND, w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD,
                      c.c_int, c.c_int, c.c_int, c.c_int, w.HWND, w.HMENU, w.HINSTANCE, w.LPVOID)
        begin = bind(user, "BeginPaint", w.HDC, w.HWND, c.POINTER(Paint))
        end = bind(user, "EndPaint", w.BOOL, w.HWND, c.POINTER(Paint))
        brush = bind(gdi, "CreateSolidBrush", w.HBRUSH, w.DWORD)
        delete = bind(gdi, "DeleteObject", w.BOOL, w.HANDLE)
        fill = bind(user, "FillRect", c.c_int, w.HDC, c.POINTER(w.RECT), w.HBRUSH)
        rounded_region = bind(gdi, "CreateRoundRectRgn", w.HANDLE, *([c.c_int] * 6))
        fill_region = bind(gdi, "FillRgn", w.BOOL, w.HDC, w.HANDLE, w.HBRUSH)
        select_object = bind(gdi, "SelectObject", w.HANDLE, w.HDC, w.HANDLE)
        font = bind(gdi, "CreateFontW", w.HANDLE, *([c.c_int] * 5), *([w.DWORD] * 8),
                    w.LPCWSTR)(-16, 0, 0, 0, 600, 0, 0, 0, 1, 0, 0, 5, 0, "Segoe UI")
        draw = bind(user, "DrawTextW", c.c_int, w.HDC, w.LPCWSTR, c.c_int, c.POINTER(w.RECT), w.UINT)
        bind(gdi, "SetTextColor", w.DWORD, w.HDC, w.DWORD)
        bind(gdi, "SetBkMode", c.c_int, w.HDC, c.c_int)
        bind(user, "SetWindowPos", w.BOOL, w.HWND, w.HWND, c.c_int, c.c_int, c.c_int, c.c_int, w.UINT)
        bind(user, "SetLayeredWindowAttributes", w.BOOL, w.HWND, w.DWORD, w.BYTE, w.DWORD)
        bind(user, "DestroyWindow", w.BOOL, w.HWND)
        bind(user, "InvalidateRect", w.BOOL, w.HWND, c.POINTER(w.RECT), w.BOOL)
        bind(user, "SetCapture", w.HWND, w.HWND)
        bind(user, "ReleaseCapture", w.BOOL)
        bind(user, "GetCursorPos", w.BOOL, c.POINTER(w.POINT))
        bind(user, "LoadCursorW", w.HANDLE, w.HINSTANCE, c.c_void_p)
        bind(user, "SetCursor", w.HANDLE, w.HANDLE)
        bind(user, "SetWindowLongW", w.LONG, w.HWND, c.c_int, w.LONG)
        instance = bind(kernel, "GetModuleHandleW", w.HMODULE, w.LPCWSTR)(None)
        windows = {}
        label, accent = "", 0
        preview = None
        dragging = False
        self._style = 0x08080088  # No activation, layered, tool window, topmost

        def paint_rect(dc, rect, color):
            handle = brush(color)
            fill(dc, c.byref(rect), handle)
            delete(handle)

        def paint_rounded(dc, left, top, right, bottom, radius, color):
            region = rounded_region(left, top, right, bottom, radius, radius)
            handle = brush(color)
            fill_region(dc, region, handle)
            delete(handle)
            delete(region)

        @proc_type
        def procedure(hwnd, message, wp, lp):
            nonlocal dragging
            if message == 0x21:  # WM_MOUSEACTIVATE
                return 3
            if preview and hwnd == preview["hwnd"]:
                if message == 0x20:  # WM_SETCURSOR
                    cursor = 32644 if preview["orientation"] == "vertical" else 32645
                    user.SetCursor(user.LoadCursorW(None, c.c_void_p(cursor)))
                    return 1
                if message == 0x201:  # WM_LBUTTONDOWN
                    dragging = True
                    user.SetCapture(hwnd)
                    return 0
                if message == 0x200 and dragging:  # WM_MOUSEMOVE
                    move_preview()
                    return 0
                if message == 0x202 and dragging:  # WM_LBUTTONUP
                    finish_preview_drag()
                    return 0
            if message == 0x84 and hwnd == self.bar:  # WM_NCHITTEST
                point = w.POINT(c.c_short(lp & 65535).value, c.c_short((lp >> 16) & 65535).value)
                return 1 if self.contains_button(point.x, point.y) else -1
            if message == 0x202 and hwnd == self.bar:  # WM_LBUTTONUP
                x = lp & 65535
                if 220 <= x < 312:
                    self.on_pause()
                elif 312 <= x < 382:
                    self.on_stop()
                return 0
            if message == 0x0F and hwnd in windows:
                width, height, bar = windows[hwnd]
                paint = Paint()
                dc = begin(hwnd, c.byref(paint))
                paint_rect(dc, w.RECT(0, 0, width, height), 0xF0F5E6 if bar else accent)
                if bar:
                    paint_rounded(dc, 12, 21, 24, 33, 12, accent)
                    paint_rounded(dc, 220, 8, 307, 46, 12, 0xD4E5B3)
                    paint_rounded(dc, 312, 8, 382, 46, 12, 0x3223B4)
                    old_font = select_object(dc, font) if font else None
                    gdi.SetBkMode(dc, 1)
                    for left, right, value, color, flags in [
                        (34, 218, label, 0x322610, 0x24),
                        (220, 307, "Resume" if "Paused" in label or "Pausing" in label else "Pause", 0x5E6808, 0x25),
                        (312, 382, "Stop", 0xFFFFFF, 0x25),
                    ]:
                        rect = w.RECT(left, 0, right, 54)
                        gdi.SetTextColor(dc, color)
                        draw(dc, value, -1, c.byref(rect), flags)
                    if label.startswith("Recording"):
                        gdi.SetTextColor(dc, 0x322610)
                        for top, message_text in (
                            (54, "Keystrokes can reveal passwords and private text."),
                            (78, "Review recorded inputs before sharing."),
                        ):
                            rect = w.RECT(12, top, width - 8, top + 24)
                            draw(dc, message_text, -1, c.byref(rect), 0x24)
                    if old_font:
                        select_object(dc, old_font)
                end(hwnd, c.byref(paint))
                return 0
            return default(hwnd, message, wp, lp)

        name = f"ClickReplayActivity{id(self):x}"
        wc = WindowClass(0, procedure, 0, 0, instance, None, None, None, None, name)
        if not user.RegisterClassW(c.byref(wc)):
            raise OSError("Could not register desktop activity window")

        def make(x, y, width, height, bar=False, interactive=False):
            hwnd = create(self._style | (0 if bar or interactive else 0x20), name, "", 0x80000000,
                          x, y, width, height, None, None, instance, None)
            if hwnd:
                windows[hwnd] = width, height, bar
                user.SetLayeredWindowAttributes(hwnd, 0, 255, 2)
                user.SetWindowPos(hwnd, w.HWND(-1), x, y, width, height, 0x50)
            return hwnd

        def clear():
            nonlocal preview, dragging
            preview, dragging = None, False
            with self.input_lock:
                self.bar, self.buttons, self.bounds = None, (), None
                for hwnd in windows:
                    user.DestroyWindow(hwnd)
                windows.clear()

        def preview_rect(orientation, position, rect):
            left, top, right, bottom = rect
            if orientation == "vertical":
                return max(left, min(position - 4, right - 9)), top, 9, bottom - top
            return left, max(top, min(position - 4, bottom - 9)), right - left, 9

        def move_preview():
            hwnd = preview["hwnd"]
            point = w.POINT()
            user.GetCursorPos(c.byref(point))
            vertical = preview["orientation"] == "vertical"
            for left, top, right, bottom in self.monitors():
                if left <= point.x < right and top <= point.y < bottom:
                    position = point.x if vertical else point.y
                    x, y, width, height = preview_rect(
                        preview["orientation"], position, (left, top, right, bottom)
                    )
                    if position == preview["position"] and (left, top, right, bottom) == preview.get("monitor"):
                        break
                    preview["monitor"] = (left, top, right, bottom)
                    windows[hwnd] = width, height, False
                    user.SetWindowPos(hwnd, w.HWND(-1), x, y, width, height, 0x50)
                    user.InvalidateRect(hwnd, None, False)
                    preview["position"] = position
                    break

        def finish_preview_drag():
            nonlocal dragging
            move_preview()
            dragging = False
            user.ReleaseCapture()
            preview["on_moved"](preview["orientation"], preview["position"])

        message = w.MSG()
        try:
            while True:
                while user.PeekMessageW(c.byref(message), None, 0, 0, 1):
                    user.TranslateMessage(c.byref(message))
                    user.DispatchMessageW(c.byref(message))
                if dragging and preview:
                    if user.GetAsyncKeyState(1) & 0x8000:
                        move_preview()
                    else:
                        finish_preview_drag()
                try:
                    command, *args = self.commands.get(timeout=0.015)
                except queue.Empty:
                    continue
                if command in ("hide", "close"):
                    clear()
                    if command == "close":
                        return
                    continue
                if command == "lines":
                    clear()
                    accent = 0xD58C00
                    for left, top, right, bottom in self.monitors():
                        for orientation, position in args[0]:
                            if orientation == "vertical" and left <= position < right:
                                make(position, top, min(2, right-position), bottom-top)
                            elif orientation == "horizontal" and top <= position < bottom:
                                make(left, position, right-left, min(2, bottom-position))
                    continue
                if command == "preview":
                    if dragging:
                        continue
                    orientation, position, on_moved = args
                    clear()
                    accent = 0xC58009
                    point = w.POINT()
                    user.GetCursorPos(c.byref(point))
                    axis = 0 if orientation == "vertical" else 1
                    matches = [rect for rect in self.monitors() if rect[axis] <= position < rect[axis + 2]]
                    if matches:
                        rect = next((r for r in matches if r[0] <= point.x < r[2]
                                     and r[1] <= point.y < r[3]), matches[0])
                        hwnd = make(*preview_rect(orientation, position, rect), interactive=True)
                        if hwnd:
                            preview = {"hwnd": hwnd, "orientation": orientation,
                                       "position": position, "on_moved": on_moved}
                            user.InvalidateRect(hwnd, None, False)
                    continue
                label, accent = args
                if command == "show":
                    clear()
                    monitors = self.monitors()
                    point = w.POINT()
                    user.GetCursorPos(c.byref(point))
                    for l, t, r, b in monitors:
                        for rect in [(l, t, r-l, 3), (l, b-3, r-l, 3),
                                     (l, t, 3, b-t), (r-3, t, 3, b-t)]:
                            make(*rect)
                        for x in (l, r-32):
                            for y in (t, b-6):
                                make(x, y, 32, 6)
                        for x in (l, r-6):
                            for y in (t, b-32):
                                make(x, y, 6, 32)
                    if monitors:
                        l, t, r, _ = next((m for m in monitors if m[0] <= point.x < m[2]
                                           and m[1] <= point.y < m[3]), monitors[0])
                        width, height = (420, 108) if label.startswith("Recording") else (388, 54)
                        x, y = (l+r-width)//2, t+12
                        with self.input_lock:
                            self.bar = make(x, y, width, height, True)
                            if self.bar:
                                self.bounds = x, y, x+width, y+height
                                self.buttons = ((x+220, y+8, x+307, y+46), (x+312, y+8, x+382, y+46))
                for hwnd in windows:
                    user.InvalidateRect(hwnd, None, False)
        finally:
            clear()
            if font:
                delete(font)
