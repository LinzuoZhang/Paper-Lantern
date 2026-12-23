"""Desktop entry point for Paper Lantern. Run from the project root with -m backend.launcher."""

from contextlib import ExitStack
import errno
from http.client import HTTPConnection, HTTPException
import json
import os
from pathlib import Path
import sys
import threading
import webbrowser

from backend.launcher_settings import LauncherSettings, service_proxy

if sys.platform == "win32":
    from backend.windows_tray import WindowsTray, load_logo, user32

try:
    import tkinter as tk
    from tkinter import messagebox, ttk
except ImportError:
    if __name__ == "__main__" and sys.platform == "win32":
        import ctypes
        ctypes.windll.user32.MessageBoxW(
            None, "未找到 Tkinter。请在 Python 安装程序中启用 Tcl/Tk 和 IDLE 组件。",
            "Paper Lantern 启动失败", 0x10,
        )
        sys.exit(1)
    raise


from backend.launcher_style import (
    LauncherStyle, enable_dpi_awareness, system_dark, theme_title_bar, window_dpi,
)


def same_library(host, port, library):
    """Only reuse a listener serving this Paper Lantern library."""
    connection = HTTPConnection(host, port, timeout=1)
    try:
        connection.request("GET", "/api/health")
        response = connection.getresponse()
        if response.status != 200:
            return False
        data = json.loads(response.read(8192))
        return (isinstance(data, dict) and data.get("ok") is True
                and data.get("app") == "Paper Lantern"
                and isinstance(data.get("root"), str) and Path(data["root"]) == library)
    except (OSError, HTTPException, ValueError):
        return False
    finally:
        connection.close()


def watch_library(host, port, library, cancelled):
    """Detect a closed peer without blocking Tk on the health request."""
    while not cancelled.wait(4):
        if not same_library(host, port, library):
            return


class Launcher:
    def __init__(self, root, server):
        self.root = root
        self.server = server
        self.httpd = None
        self.service_thread = None
        self.tray = None
        self.hicon = None
        self.resources = ExitStack()
        self.config_path = server.BASE_DIR / ".env" / "launcher.json"
        self.saved = LauncherSettings.load(self.config_path)
        self.host = tk.StringVar(value=self.saved.host)
        self.port = tk.StringVar(value=os.environ.get("PORT", str(self.saved.port)))
        self.proxy_enabled = tk.BooleanVar(value=self.saved.proxy_enabled)
        self.proxy_host = tk.StringVar(value=self.saved.proxy_host)
        self.proxy_port = tk.StringVar(value=str(self.saved.proxy_port))
        self.inputs = (self.host, self.port, self.proxy_enabled, self.proxy_host, self.proxy_port)
        self.active = None
        self.expanded = False
        root.title("Paper Lantern 启动器")
        root.resizable(False, False)
        root.protocol("WM_DELETE_WINDOW", self.hide_or_close)
        self.address = tk.StringVar()
        self.copy_reset = None
        self.ui = LauncherStyle(root)
        self.icon = None

        self.header = ttk.Frame(root)
        self.title = ttk.Label(self.header, text="Paper Lantern", compound="left", style="Title.TLabel")
        self.status = ttk.Label(self.header, text="●  正在启动", style="Idle.TLabel")
        self.network = ttk.Frame(root)
        self.network_fields = self.make_fields(self.network, self.host, self.port, "监听 IP 地址", "服务端口")

        self.options = ttk.Frame(root)
        self.toggle = ttk.Button(self.options, command=self.toggle_advanced, style="Disclosure.TButton")
        self.proxy_status = ttk.Label(self.options, style="Muted.TLabel")
        self.advanced = ttk.Frame(root)
        self.proxy_check = ttk.Checkbutton(self.advanced, text="通过本机 HTTP 代理访问外网",
                                           variable=self.proxy_enabled)
        self.proxy_form = ttk.Frame(self.advanced)
        self.proxy_fields = self.make_fields(self.proxy_form, self.proxy_host, self.proxy_port,
                                             "代理 IP 地址", "代理端口")

        self.divider = ttk.Frame(root, style="Divider.TFrame")
        self.location = ttk.Frame(root)
        self.address_label = ttk.Label(self.location, text="服务地址", style="Caption.TLabel")
        self.url_field = ttk.Entry(self.location, textvariable=self.address, state="readonly",
                                   style="Address.TEntry", width=1)
        self.copy_button = ttk.Button(self.location, text="复制", command=self.copy_address,
                                      style="Outline.TButton")
        self.actions = ttk.Frame(root)
        self.primary = ttk.Button(self.actions, command=self.activate, style="Primary.TButton")
        self.secondary = ttk.Button(self.actions, text="退出", command=self.close, style="Outline.TButton")
        self.tip = ttk.Label(root, style="Muted.TLabel", anchor="center", justify="center")

        self.refresh_window()
        for variable in self.inputs:
            variable.trace_add("write", self.refresh_controls)
        self.refresh_controls()
        root.bind("<Return>", self.on_return)
        root.after_idle(self.start)

    @staticmethod
    def make_fields(parent, host, port, host_label, port_label):
        parent.columnconfigure(0, weight=1)
        fields = []
        for col, (label, variable) in enumerate(((host_label, host), (port_label, port))):
            ttk.Label(parent, text=label, style="Caption.TLabel").grid(row=0, column=col, sticky="w")
            field = ttk.Entry(parent, textvariable=variable, width=1)
            field.grid(row=2, column=col, sticky="nsew")
            fields.append(field)
        return fields

    def refresh_window(self):
        dpi, dark = window_dpi(self.root), system_dark()
        if (dpi, dark) != (self.ui.dpi, self.ui.dark):
            resize = dpi != self.ui.dpi
            self.ui.update(dpi, dark)
            if resize:
                self.layout()
            self.root.after_idle(theme_title_bar, self.root, dark)
        if self.service_thread and not self.service_thread.is_alive():
            self.stop()
            self.tip.config(text="服务已断开，请重新启动或更换端口。")
        self.window_timer = self.root.after(1000, self.refresh_window)

    def layout(self):
        px = self.ui.px
        root = self.root
        root.configure(padx=px(20), pady=px(16))
        root.columnconfigure(0, minsize=px(384))
        if sys.platform == "win32":
            try:
                pixels, handle = load_logo(self.server.RESOURCE_DIR / "assets" / "figure.jpg", px(32))
                if self.hicon:  # Explorer may still be using the original handle.
                    user32.DestroyIcon(handle)
                else:
                    self.hicon = handle
                self.icon = tk.PhotoImage(data=pixels, format="PPM")
                root.iconphoto(True, self.icon, self.icon.subsample(2))
                self.title.configure(image=self.icon, text="  Paper Lantern")
            except (OSError, tk.TclError):
                pass  # Keep the launcher usable even if the image is missing.

        self.header.grid(row=0, column=0, sticky="ew", pady=(0, px(16)))
        self.header.columnconfigure(0, weight=1)
        self.title.grid(row=0, column=0, sticky="w")
        self.status.grid(row=0, column=1, sticky="e")
        self.network.grid(row=1, column=0, sticky="ew")
        for form, fields in ((self.network, self.network_fields), (self.proxy_form, self.proxy_fields)):
            form.columnconfigure(1, minsize=px(112))
            form.rowconfigure(1, minsize=px(5))
            form.rowconfigure(2, minsize=px(34))
            fields[0].grid_configure(padx=(0, px(12)))
            for field in fields:
                field.configure(font=self.ui.mono)

        self.options.grid(row=2, column=0, sticky="ew", pady=(px(8), px(6)))
        self.options.columnconfigure(0, minsize=px(90))
        self.options.columnconfigure(1, weight=1)
        self.options.rowconfigure(0, minsize=px(30))
        self.toggle.grid(row=0, column=0, sticky="nsew")
        self.proxy_status.grid(row=0, column=1, sticky="e")
        self.advanced.grid(row=3, column=0, sticky="ew", pady=(0, px(14)))
        self.advanced.columnconfigure(0, weight=1)
        self.proxy_check.grid(row=0, column=0, sticky="w", pady=(0, px(8)))
        self.proxy_form.grid(row=1, column=0, sticky="ew")
        if not self.expanded:
            self.advanced.grid_remove()

        self.divider.configure(height=max(1, px(1)))
        self.divider.grid(row=4, column=0, sticky="ew")
        self.location.grid(row=5, column=0, sticky="ew", pady=(px(12), px(14)))
        self.location.columnconfigure(1, weight=1)
        self.location.columnconfigure(2, minsize=px(62))
        self.location.rowconfigure(0, minsize=px(28))
        self.address_label.grid(row=0, column=0, sticky="w")
        self.url_field.configure(font=self.ui.mono)
        self.url_field.grid(row=0, column=1, sticky="ew", padx=px(12))
        self.copy_button.grid(row=0, column=2, sticky="nsew")
        self.actions.grid(row=6, column=0, sticky="ew")
        self.actions.rowconfigure(0, minsize=px(36))
        self.actions.columnconfigure(0, weight=1)
        self.actions.columnconfigure(1, minsize=px(140))
        self.primary.grid(row=0, column=0, sticky="nsew", padx=(0, px(10)))
        self.secondary.grid(row=0, column=1, sticky="nsew")
        self.tip.configure(wraplength=px(384))
        self.tip.grid(row=7, column=0, sticky="ew", pady=(px(10), 0))

    def on_return(self, event):
        if isinstance(event.widget, (ttk.Button, ttk.Checkbutton)):
            event.widget.invoke()
        else:
            self.primary.invoke()

    def reset_copy(self):
        if self.copy_reset is not None:
            self.root.after_cancel(self.copy_reset)
            self.copy_reset = None
        self.copy_button.configure(text="复制")

    def copy_address(self):
        if not self.address.get():
            return
        self.reset_copy()
        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(self.address.get())
        except tk.TclError:
            messagebox.showwarning("无法复制", "剪贴板暂时不可用，请手动选择并复制服务地址。", parent=self.root)
            return
        self.copy_button.configure(text="已复制")
        self.copy_reset = self.root.after(1500, self.reset_copy)

    def toggle_advanced(self):
        self.expanded = not self.expanded
        if self.expanded:
            self.advanced.grid()
        else:
            self.advanced.grid_remove()
        self.refresh_controls()

    def values(self):
        return tuple(variable.get() for variable in self.inputs)

    def refresh_controls(self, *_):
        running = self.active is not None
        external = running and self.httpd is None
        enabled = self.proxy_enabled.get()
        self.toggle.config(text=("▾" if self.expanded else "▸") + "  高级配置")
        proxy_mode = "本机代理" if enabled else "系统代理"
        self.proxy_status.config(text="由原窗口管理" if external else proxy_mode)
        for field in self.network_fields:
            field.config(state="disabled" if running else "normal")
        self.proxy_check.config(state="disabled" if external else "normal")
        for field in self.proxy_fields:
            field.config(state="normal" if enabled and not external else "disabled")
        self.copy_button.config(state="normal" if running else "disabled")
        if not running:
            text = "启动并打开网页"
        elif self.values() == self.active:
            text = "在浏览器中打开"
        else:
            text = "应用并重启"
        self.primary.config(text=text)

    def activate(self):
        if self.active == self.values():
            self.open_browser()
        else:
            self.start()

    def start(self):
        try:
            if not self.proxy_enabled.get():
                self.proxy_host.set(self.saved.proxy_host)
                self.proxy_port.set(str(self.saved.proxy_port))
            settings = LauncherSettings.parse(*self.values())
        except ValueError as exc:
            if self.active is None:
                self.stopped(str(exc))
            else:
                self.tip.config(text=str(exc))
            if "代理" in str(exc) and not self.expanded:
                self.toggle_advanced()
            return

        if not settings.local_only and settings.host != self.saved.host:
            if not messagebox.askokcancel(
                "允许网络访问", "此地址可能允许其他设备读取和修改文献库及设置。服务没有登录验证，"
                "请仅在可信网络中使用。\n\n确定要监听 " + settings.host + " 吗？",
                icon="warning", parent=self.root,
            ):
                if self.active is None:
                    self.stopped("已取消启动。请检查监听 IP 地址。")
                return

        if self.active is not None:
            self.stop()
        port = settings.port
        try:
            self.httpd = self.server.create_server(port, settings.host)
        except OSError as exc:
            if exc.errno == errno.EADDRNOTAVAIL:
                self.stopped("该 IP 不属于本机，请检查网络连接或修改监听 IP。")
                return
            if exc.filename or exc.errno not in (errno.EADDRINUSE, errno.EACCES):
                self.stopped("启动失败，请检查项目目录的读写权限。")
                messagebox.showerror("无法启动服务", str(exc), parent=self.root)
                return
            if not same_library(settings.browser_host, port, self.server.LIBRARY_DIR):
                self.stopped("服务已断开或端口被占用，请重试或更换端口。")
                return
            cancelled = threading.Event()
            self.resources.callback(cancelled.set)
            self.service_thread = threading.Thread(
                target=watch_library, args=(settings.browser_host, port, self.server.LIBRARY_DIR, cancelled),
                daemon=True,
            )
            self.service_thread.start()
            self.secondary.config(text="断开连接", command=self.stop)
            self.tip.config(text="已连接其他窗口的服务，断开连接不会停止原服务。")
        else:
            port = self.httpd.server_port
            self.resources.enter_context(service_proxy(settings))
            self.service_thread = threading.Thread(target=self.httpd.serve_forever, args=(0.1,), daemon=True)
            self.service_thread.start()
            self.secondary.config(text="停止服务", command=self.stop)
            if self.hicon:
                try:
                    self.tray = WindowsTray(self.root, self.hicon, self.restore, self.open_browser, self.close)
                except OSError:
                    self.tray = None
            if self.tray:
                self.tip.config(text="关闭窗口后服务仍在托盘运行。右键托盘图标可退出。")
            else:
                self.tip.config(text="系统托盘不可用。请最小化窗口，关闭将停止服务。")
            if settings != self.saved:
                try:
                    settings.save(self.config_path)
                    self.saved = settings
                except OSError:
                    self.tip.config(text="服务已启动，但无法保存设置。请检查目录写入权限。")

        self.active = self.values()
        self.active_host = settings.browser_host
        self.active_port = port
        self.address.set(f"http://{self.active_host}:{port}/")
        self.status.config(text="●  运行中", style="Running.TLabel")
        self.refresh_controls()
        self.open_url()

    def open_browser(self):
        if self.httpd is None and not same_library(self.active_host, self.active_port, self.server.LIBRARY_DIR):
            self.stop()
            self.tip.config(text="服务已断开或端口被占用，请重试或更换端口。")
            return
        self.open_url()

    def open_url(self):
        try:
            if webbrowser.open(self.address.get(), new=2):
                return
        except (OSError, webbrowser.Error):
            pass
        self.restore()
        messagebox.showwarning("无法打开浏览器", "请复制窗口中的本地地址，在浏览器中打开。", parent=self.root)

    def hide_or_close(self):
        if not self.tray:
            self.close()
        elif self.tray.available():
            self.root.withdraw()
        else:
            self.tip.config(text="托盘不可用，已改为最小化。点击“停止服务”后可退出。")
            self.root.iconify()

    def restore(self):
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()

    def stopped(self, tip):
        self.active = None
        self.address.set("")
        self.reset_copy()
        self.status.config(text="●  未运行", style="Idle.TLabel")
        self.tip.config(text=tip)
        self.refresh_controls()
        self.secondary.config(text="退出", command=self.close)

    def stop(self):
        owned = self.httpd is not None
        if self.tray:
            self.tray.close()
            self.tray = None
        if self.httpd is not None:
            self.httpd.shutdown()
            self.httpd.server_close()
            self.httpd = None
        self.resources.close()
        self.service_thread = None
        self.stopped("服务已停止。可以修改配置后重新启动。" if owned else "已断开连接。可修改地址和端口，启动新服务。")

    def close(self):
        self.root.after_cancel(self.window_timer)
        self.stop()
        if self.hicon:
            user32.DestroyIcon(self.hicon)
            self.hicon = None
        self.root.destroy()


def main():
    # pythonw has no stderr, but SimpleHTTPRequestHandler writes request logs there.
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w")
    enable_dpi_awareness()
    root = tk.Tk()
    try:
        import server
        server.load_server_environment()
    except (ImportError, OSError, ValueError) as exc:
        root.withdraw()
        messagebox.showerror("Paper Lantern 启动失败", f"请检查项目文件并使用 Python 3.9–3.12。\n{exc}", parent=root)
        root.destroy()
        return
    Launcher(root, server)
    root.mainloop()


if __name__ == "__main__":
    main()
