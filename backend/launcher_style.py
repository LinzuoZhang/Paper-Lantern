"""DPI-aware Tk styles for the Paper Lantern desktop launcher."""

import ctypes
import math
import sys
import tkinter as tk
from tkinter import ttk


LIGHT = dict(
    window="#FAFAFA", field="#FFFFFF", text="#24272B", muted="#71767C",
    border="#DADDE1", focus="#637F97", locked="#F1F2F3", locked_text="#575D64",
    hover="#F0F1F2", pressed="#E5E7EA", running="#39805C",
    primary="#30363D", primary_hover="#444C56", primary_pressed="#24292F",
    primary_text="#FFFFFF",
)
DARK = dict(
    window="#202124", field="#292B2F", text="#ECEEF0", muted="#ADB2B9",
    border="#474B52", focus="#91AEC4", locked="#25272A", locked_text="#B9BEC5",
    hover="#35383D", pressed="#3F4349", running="#79C59C",
    primary="#DBDFE4", primary_hover="#F1F3F5", primary_pressed="#C2C8CE",
    primary_text="#24272B",
)


def enable_dpi_awareness():
    # Must run before Tk creates its first HWND.
    if sys.platform == "win32":
        try:
            ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        except AttributeError:
            ctypes.windll.user32.SetProcessDPIAware()


def window_dpi(root):
    if sys.platform == "win32":
        try:
            dpi = ctypes.windll.user32.GetDpiForWindow(ctypes.c_void_p(root.winfo_id()))
            if dpi:
                return dpi
        except AttributeError:
            pass
    return round(root.winfo_fpixels("1i"))


def system_dark():
    if sys.platform == "win32":
        import winreg
        key = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as settings:
                return winreg.QueryValueEx(settings, "AppsUseLightTheme")[0] == 0
        except OSError:
            pass
    return False


def theme_title_bar(root, dark):
    if sys.platform == "win32":
        try:
            hwnd = ctypes.c_void_p(int(root.frame(), 0))
            value = ctypes.c_int(dark)
            # DWMWA_USE_IMMERSIVE_DARK_MODE, ignored on older Windows versions.
            ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(value), ctypes.sizeof(value))
        except (AttributeError, OSError, tk.TclError):
            pass


def rounded_tile(root, radius, stroke, background, border, fill):
    """A small nine-slice ttk border with antialiased corners."""
    outside, edge, inside = (bytes.fromhex(color[1:]) for color in (background, border, fill))
    # Tk tiles the middle instead of scaling it. A one-pixel center would
    # require thousands of GDI calls per repaint on Windows.
    width, height = 2 * radius + 48, 2 * radius + 16
    pixels = bytearray(f"P6\n{width} {height}\n255\n".encode("ascii"))
    for y in range(height):
        dy = max(0, radius - min(y, height - y - 1) - 0.5)
        for x in range(width):
            dx = max(0, radius - min(x, width - x - 1) - 0.5)
            depth = radius + 0.5 - math.hypot(dx, dy)
            outer = min(1, max(0, depth))
            inner = min(1, max(0, depth - stroke))
            pixels.extend(round(a * (1 - outer) + b * (outer - inner) + c * inner)
                          for a, b, c in zip(outside, edge, inside))
    return tk.PhotoImage(master=root, data=bytes(pixels), format="PPM")


class LauncherStyle:
    def __init__(self, root):
        self.root = root
        self.style = ttk.Style(root)
        self.images = {}
        self.dpi = self.dark = None

    def px(self, value):
        return round(value * self.dpi / 96)

    def update(self, dpi, dark):
        self.dpi, self.dark = dpi, dark
        self.colors = DARK if dark else LIGHT
        self.mono = ("Consolas", -self.px(14))
        self.root.configure(bg=self.colors["window"])
        name = f"lantern-{dpi}-{int(dark)}"
        if name in self.style.theme_names():
            self.style.theme_use(name)
            return
        self.style.theme_create(name, parent="default")
        self.style.theme_use(name)
        self._configure()

    def _configure(self):
        style, c, px = self.style, self.colors, self.px
        body = "Microsoft YaHei UI"
        style.configure(".", background=c["window"], foreground=c["text"], font=(body, -px(14)),
                        selectbackground=c["focus"], selectforeground=c["field"])
        style.map(".", background=[], foreground=[("disabled", c["muted"])])
        style.configure("Title.TLabel", font=("Segoe UI Semibold", -px(20)))
        style.configure("Divider.TFrame", background=c["border"])
        style.configure("Caption.TLabel", font=(body, -px(13)))
        style.configure("Muted.TLabel", foreground=c["muted"], font=(body, -px(12)))
        style.configure("Running.TLabel", foreground=c["running"], font=(body, -px(13)))
        style.configure("Idle.TLabel", foreground=c["muted"], font=(body, -px(13)))
        style.element_create("Checkbutton.indicator", "from", "clam")
        style.configure("TCheckbutton", indicatorsize=px(14), indicatormargin=(0, 0, px(7), 0),
                        upperbordercolor=c["muted"], lowerbordercolor=c["muted"], padding=0,
                        indicatorforeground=c["field"], font=(body, -px(13)))
        style.map("TCheckbutton", foreground=[("disabled", c["muted"]), ("active", c["focus"])],
                  indicatorbackground=[("disabled", c["border"]), ("selected", c["focus"]),
                                       ("active", c["hover"]), ("!selected", c["field"])])

        radius = px(4)

        def tile(fill, border=None):
            key = (self.dpi, self.dark, fill, border)
            if key not in self.images:
                self.images[key] = rounded_tile(self.root, radius, max(1, px(1)), c["window"],
                                                c[border or fill], c[fill])
            return self.images[key]

        style.element_create("Input", "image", tile("field", "border"),
                             ("disabled", tile("locked", "border")), ("focus", tile("field", "focus")),
                             ("hover", tile("field", "muted")), border=radius, padding=(px(10), px(4)))
        style.layout("TEntry", [("Input", {"sticky": "nsew", "children": [
            ("Entry.textarea", {"sticky": "nsew"})]})])
        style.configure("TEntry", insertcolor=c["text"], insertwidth=max(1, px(1)))
        style.map("TEntry", foreground=[("disabled", c["locked_text"])])
        style.layout("Address.TEntry", [("Entry.textarea", {"sticky": "ew"})])
        style.configure("Address.TEntry", foreground=c["locked_text"])

        def button(name, normal, hover, pressed, border, **options):
            element = name + ".surface"
            style.element_create(element, "image", tile(normal, border),
                                 ("disabled", tile("window", border)),
                                 ("pressed", tile(pressed, border)), ("active", tile(hover, border)),
                                 ("focus", tile(normal, "focus")), border=radius, padding=0)
            style.layout(name + ".TButton", [(element, {"sticky": "nsew", "children": [
                ("Button.label", {"sticky": "nsew"})]})])
            style.configure(name + ".TButton", width=1, anchor="center", **options)
            style.map(name + ".TButton", foreground=[("disabled", c["muted"])])

        button("Primary", "primary", "primary_hover", "primary_pressed", None, foreground=c["primary_text"])
        button("Outline", "window", "hover", "pressed", "border")
        button("Disclosure", "window", "hover", "pressed", None, font=(body, -px(13)))
