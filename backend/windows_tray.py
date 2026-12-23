"""Windows notification area integration on Tk's existing message loop."""

import ctypes as ct
from collections import deque
from ctypes import wintypes as wt


user32 = ct.WinDLL("user32", use_last_error=True)
shell32 = ct.WinDLL("shell32", use_last_error=True)
WM_TRAY = 0x8001  # WM_APP + 1
WM_LBUTTONUP = 0x0202
WM_RBUTTONUP = 0x0205
TASKBAR_CREATED = user32.RegisterWindowMessageW("TaskbarCreated")
NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
WNDPROC = ct.WINFUNCTYPE(ct.c_ssize_t, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM)


class NotifyIconData(ct.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD), ("hWnd", wt.HWND), ("uID", wt.UINT),
        ("uFlags", wt.UINT), ("uCallbackMessage", wt.UINT), ("hIcon", wt.HICON),
        ("szTip", wt.WCHAR * 128), ("dwState", wt.DWORD), ("dwStateMask", wt.DWORD),
        ("szInfo", wt.WCHAR * 256), ("uVersion", wt.UINT), ("szInfoTitle", wt.WCHAR * 64),
        ("dwInfoFlags", wt.DWORD), ("guidItem", ct.c_byte * 16), ("hBalloonIcon", wt.HICON),
    ]


def load_logo(path, size=32):
    """Decode the site's JPEG once for both Tk (RGB) and Explorer (HICON)."""
    gdip = ct.WinDLL("gdiplus")
    token = ct.c_size_t()
    source, thumb, icon = ct.c_void_p(), ct.c_void_p(), wt.HICON()

    def check(status):
        if status:
            raise OSError(f"GDI+ 图标加载失败（{status}）")

    # GdiplusStartupInput version 1, with all optional fields zeroed.
    startup = (ct.c_size_t * 4)(1)
    check(gdip.GdiplusStartup(ct.byref(token), startup, None))
    try:
        check(gdip.GdipCreateBitmapFromFile(str(path), ct.byref(source)))
        check(gdip.GdipGetImageThumbnail(source, size, size, ct.byref(thumb), None, None))
        rgb = bytearray(f"P6\n{size} {size}\n255\n".encode("ascii"))
        color = wt.DWORD()
        for y in range(size):
            for x in range(size):
                check(gdip.GdipBitmapGetPixel(thumb, x, y, ct.byref(color)))
                rgb.extend(color.value.to_bytes(4, "big")[1:])
        check(gdip.GdipCreateHICONFromBitmap(thumb, ct.byref(icon)))
        return bytes(rgb), icon
    finally:
        if thumb:
            gdip.GdipDisposeImage(thumb)
        if source:
            gdip.GdipDisposeImage(source)
        gdip.GdiplusShutdown(token)


# Windows defaults to 32-bit return values in ctypes, even for handles.
user32.CreateWindowExW.restype = wt.HWND
user32.DefWindowProcW.argtypes = WNDPROC._argtypes_
user32.DefWindowProcW.restype = ct.c_ssize_t
user32.CreatePopupMenu.restype = wt.HMENU
user32.AppendMenuW.argtypes = [wt.HMENU, wt.UINT, wt.WPARAM, wt.LPCWSTR]
user32.TrackPopupMenu.argtypes = [wt.HMENU, wt.UINT, ct.c_int, ct.c_int, ct.c_int, wt.HWND, ct.c_void_p]
user32.DestroyMenu.argtypes = [wt.HMENU]
user32.DestroyWindow.argtypes = [wt.HWND]
user32.SetForegroundWindow.argtypes = [wt.HWND]
set_window_proc = user32.SetWindowLongPtrW if ct.sizeof(ct.c_void_p) == 8 else user32.SetWindowLongW
set_window_proc.argtypes = [wt.HWND, ct.c_int, WNDPROC]
set_window_proc.restype = ct.c_ssize_t


class WindowsTray:
    def __init__(self, root, icon, restore, open_browser, quit_app):
        self.root = root
        self.actions = {1: restore, 2: open_browser, 3: quit_app}
        self.pending = deque()
        # A hidden top-level window receives Explorer restarts even when Tk is withdrawn.
        self.proc = WNDPROC(self._dispatch)
        hwnd = user32.CreateWindowExW(0, "STATIC", "Paper Lantern", 0, 0, 0, 0, 0,
                                      None, None, None, None)
        if not hwnd:
            raise ct.WinError(ct.get_last_error())
        self.data = NotifyIconData(cbSize=ct.sizeof(NotifyIconData), hWnd=hwnd, uID=1,
                                   uFlags=7, uCallbackMessage=WM_TRAY, hIcon=icon,
                                   szTip="Paper Lantern · 点击显示启动器，右键打开菜单")
        if not set_window_proc(hwnd, -4, self.proc):  # GWLP_WNDPROC
            error = ct.WinError(ct.get_last_error())
            user32.DestroyWindow(hwnd)
            raise error
        if not self._notify(NIM_ADD):
            user32.DestroyWindow(hwnd)
            raise OSError("无法添加系统托盘图标")
        self.timer = root.after(100, self._drain)

    def _notify(self, command):
        return shell32.Shell_NotifyIconW(command, ct.byref(self.data))

    def _dispatch(self, hwnd, message, wparam, lparam):
        # Tk dispatches Windows messages with its interpreter lock released.
        # Calling Tk (even after_idle) from this callback can crash Python.
        if message == TASKBAR_CREATED:
            self.pending.append(self._reconnect)
            return 0
        if message == WM_TRAY:
            if lparam == WM_LBUTTONUP:
                self.pending.append(self.actions[1])
            elif lparam == WM_RBUTTONUP:
                self.pending.append(self._menu)
            return 0
        return user32.DefWindowProcW(hwnd, message, wparam, lparam)

    def _drain(self):
        self.timer = self.root.after(100, self._drain)
        while self.pending:
            self.pending.popleft()()

    def _reconnect(self):
        if not self.available():
            self.actions[1]()

    def _menu(self):
        hwnd = self.data.hWnd
        if not hwnd:
            return
        point = wt.POINT()
        user32.GetCursorPos(ct.byref(point))
        menu = user32.CreatePopupMenu()
        try:
            user32.AppendMenuW(menu, 0, 1, "显示启动器")
            user32.AppendMenuW(menu, 0, 2, "打开文献库")
            user32.AppendMenuW(menu, 0x800, 0, None)  # MF_SEPARATOR
            user32.AppendMenuW(menu, 0, 3, "停止服务并退出")
            user32.SetForegroundWindow(hwnd)
            # Return the selected command directly instead of posting WM_COMMAND.
            choice = user32.TrackPopupMenu(menu, 0x102, point.x, point.y, 0, hwnd, None)
        finally:
            user32.DestroyMenu(menu)
        if choice in self.actions:
            self.actions[choice]()

    def available(self):
        return self._notify(NIM_MODIFY) or self._notify(NIM_ADD)

    def close(self):
        self.root.after_cancel(self.timer)
        self.pending.clear()
        self._notify(NIM_DELETE)
        user32.DestroyWindow(self.data.hWnd)
        self.data.hWnd = None
        self.proc = None
