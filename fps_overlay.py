"""
FPS Overlay - small always-on-top FPS counter with a settings window.

Run:   python fps_overlay.py
Needs: Python 3.8+ with tkinter (included in the standard Windows/macOS installers).

- The overlay sits on top of other windows, has no border, and (on Windows)
  lets mouse clicks pass through to whatever is under it.
- Right-click the overlay (or use the system "Settings" window that opens at
  start) to change settings. Press Esc in the settings window to close it.
- Modes:
    Real  - reads real frame times of another program through PresentMon
            (https://github.com/GameTechDev/PresentMon, download separately).
            Set the PresentMon path and the target process name (e.g. game.exe).
            If PresentMon is not set up, it falls back to measuring this
            overlay's own refresh rate (not useful for games).
    Fake  - shows the number you choose, optionally with random jitter.
"""
import csv
import json
import os
import random
import subprocess
import sys
import threading
import time
import tkinter as tk
from collections import deque
from tkinter import filedialog, ttk

CONFIG_PATH = os.path.join(os.path.expanduser("~"), ".fps_overlay.json")
DEFAULTS = {
    "mode": "real",          # "real" or "fake"
    "fake_fps": 144,
    "jitter": 2,             # +/- random wobble applied to fake fps
    "x": 20,
    "y": 20,
    "font_size": 22,
    "color": "#00ff66",
    "opacity": 0.85,
    "click_through": True,
    "presentmon_path": "",
    "process_name": "",
}


def load_config():
    cfg = dict(DEFAULTS)
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            cfg.update(json.load(f))
    except Exception:
        pass
    return cfg


def save_config(cfg):
    try:
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2)
    except Exception:
        pass


class RealFpsSource:
    """Reads frame times from PresentMon's CSV output on stdout."""

    def __init__(self):
        self.proc = None
        self.frames = deque(maxlen=600)  # (timestamp, ms_between_presents)
        self.lock = threading.Lock()
        self.running = False
        self.error = ""

    def start(self, path, process_name):
        self.stop()
        self.error = ""
        if not path or not os.path.isfile(path) or not process_name:
            self.error = "PresentMon not configured"
            return
        cmd = [path, "-process_name", process_name, "-output_stdout",
               "-stop_existing_session"]
        try:
            flags = 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW
            self.proc = subprocess.Popen(
                cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                text=True, creationflags=flags)
        except Exception as e:
            self.error = str(e)
            return
        self.running = True
        threading.Thread(target=self._read, daemon=True).start()

    def _read(self):
        try:
            reader = csv.reader(self.proc.stdout)
            col = None
            for row in reader:
                if not self.running:
                    break
                if col is None:
                    low = [c.strip().lower() for c in row]
                    if "msbetweenpresents" in low:
                        col = low.index("msbetweenpresents")
                    continue
                try:
                    ms = float(row[col])
                except (ValueError, IndexError):
                    continue
                if ms > 0:
                    with self.lock:
                        self.frames.append((time.time(), ms))
        except Exception as e:
            self.error = str(e)

    def stop(self):
        self.running = False
        if self.proc:
            try:
                self.proc.terminate()
            except Exception:
                pass
            self.proc = None
        with self.lock:
            self.frames.clear()

    def fps(self):
        """Average FPS over the last second, or None if no data."""
        now = time.time()
        with self.lock:
            recent = [ms for t, ms in self.frames if now - t <= 1.0]
        if not recent:
            return None
        return 1000.0 / (sum(recent) / len(recent))


class App:
    def __init__(self):
        self.cfg = load_config()
        self.root = tk.Tk()
        self.root.withdraw()
        self.real = RealFpsSource()
        self.self_frames = deque(maxlen=120)
        self.shown_fake = float(self.cfg["fake_fps"])

        # --- overlay window ---
        self.ov = tk.Toplevel(self.root)
        self.ov.overrideredirect(True)
        self.ov.attributes("-topmost", True)
        self.bg = "#010101"
        self.ov.configure(bg=self.bg)
        try:
            self.ov.attributes("-transparentcolor", self.bg)  # Windows
        except tk.TclError:
            pass
        self.label = tk.Label(self.ov, text="-- FPS", bg=self.bg,
                              fg=self.cfg["color"],
                              font=("Consolas", self.cfg["font_size"], "bold"))
        self.label.pack(padx=6, pady=2)
        self.label.bind("<Button-3>", lambda e: self.open_settings())
        self.label.bind("<ButtonPress-1>", self._drag_start)
        self.label.bind("<B1-Motion>", self._drag_move)
        self.apply_overlay_settings()

        self.settings_win = None
        self.restart_real()
        self.open_settings()
        self.tick()
        self.root.mainloop()

    # ----- overlay helpers -----
    def apply_overlay_settings(self):
        c = self.cfg
        self.label.configure(fg=c["color"],
                             font=("Consolas", int(c["font_size"]), "bold"))
        self.ov.attributes("-alpha", float(c["opacity"]))
        self.ov.geometry(f"+{int(c['x'])}+{int(c['y'])}")
        self.ov.update_idletasks()
        self.set_click_through(bool(c["click_through"]))

    def set_click_through(self, enabled):
        if os.name != "nt":
            return
        try:
            import ctypes
            hwnd = ctypes.windll.user32.GetParent(self.ov.winfo_id())
            GWL_EXSTYLE = -20
            style = ctypes.windll.user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            WS_EX_LAYERED, WS_EX_TRANSPARENT, WS_EX_TOOLWINDOW = 0x80000, 0x20, 0x80
            style |= WS_EX_LAYERED | WS_EX_TOOLWINDOW
            style = (style | WS_EX_TRANSPARENT) if enabled else (style & ~WS_EX_TRANSPARENT)
            ctypes.windll.user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style)
        except Exception:
            pass

    def _drag_start(self, e):
        self._dx, self._dy = e.x, e.y

    def _drag_move(self, e):
        x = self.ov.winfo_x() + e.x - self._dx
        y = self.ov.winfo_y() + e.y - self._dy
        self.ov.geometry(f"+{x}+{y}")
        self.cfg["x"], self.cfg["y"] = x, y

    def restart_real(self):
        if self.cfg["mode"] == "real":
            self.real.start(self.cfg["presentmon_path"], self.cfg["process_name"])
        else:
            self.real.stop()

    # ----- main loop -----
    def tick(self):
        now = time.time()
        self.self_frames.append(now)
        if self.cfg["mode"] == "fake":
            base = float(self.cfg["fake_fps"])
            j = float(self.cfg["jitter"])
            target = base + random.uniform(-j, j) if j > 0 else base
            # smooth so the number doesn't flicker unnaturally
            self.shown_fake += (target - self.shown_fake) * 0.5
            text = f"{max(0, round(self.shown_fake))} FPS"
        else:
            v = self.real.fps()
            if v is None:
                if len(self.self_frames) > 2:
                    span = self.self_frames[-1] - self.self_frames[0]
                    v = (len(self.self_frames) - 1) / span if span > 0 else 0
                text = f"{round(v)} FPS*" if v is not None else "-- FPS"
            else:
                text = f"{round(v)} FPS"
        self.label.configure(text=text)
        self.ov.lift()
        self.root.after(250, self.tick)

    # ----- settings window -----
    def open_settings(self):
        if self.settings_win and self.settings_win.winfo_exists():
            self.settings_win.lift()
            return
        w = tk.Toplevel(self.root)
        self.settings_win = w
        w.title("FPS Overlay - Settings")
        w.resizable(False, False)
        w.bind("<Escape>", lambda e: w.destroy())
        pad = {"padx": 8, "pady": 4}
        c = self.cfg

        mode = tk.StringVar(value=c["mode"])
        fake = tk.IntVar(value=int(c["fake_fps"]))
        jitter = tk.IntVar(value=int(c["jitter"]))
        size = tk.IntVar(value=int(c["font_size"]))
        opacity = tk.DoubleVar(value=float(c["opacity"]))
        color = tk.StringVar(value=c["color"])
        click = tk.BooleanVar(value=bool(c["click_through"]))
        pm_path = tk.StringVar(value=c["presentmon_path"])
        proc = tk.StringVar(value=c["process_name"])

        f = ttk.LabelFrame(w, text="Mode")
        f.grid(row=0, column=0, sticky="ew", **pad)
        ttk.Radiobutton(f, text="Real FPS", variable=mode, value="real").grid(row=0, column=0, **pad)
        ttk.Radiobutton(f, text="Fake FPS", variable=mode, value="fake").grid(row=0, column=1, **pad)

        ff = ttk.LabelFrame(w, text="Fake FPS")
        ff.grid(row=1, column=0, sticky="ew", **pad)
        ttk.Label(ff, text="Displayed FPS").grid(row=0, column=0, sticky="w", **pad)
        ttk.Spinbox(ff, from_=1, to=9999, textvariable=fake, width=8).grid(row=0, column=1, **pad)
        ttk.Label(ff, text="Random jitter (+/-)").grid(row=1, column=0, sticky="w", **pad)
        ttk.Spinbox(ff, from_=0, to=100, textvariable=jitter, width=8).grid(row=1, column=1, **pad)

        rf = ttk.LabelFrame(w, text="Real FPS (PresentMon)")
        rf.grid(row=2, column=0, sticky="ew", **pad)
        ttk.Label(rf, text="PresentMon .exe").grid(row=0, column=0, sticky="w", **pad)
        ttk.Entry(rf, textvariable=pm_path, width=32).grid(row=0, column=1, **pad)
        ttk.Button(rf, text="...", width=3, command=lambda: pm_path.set(
            filedialog.askopenfilename() or pm_path.get())).grid(row=0, column=2, **pad)
        ttk.Label(rf, text="Process name").grid(row=1, column=0, sticky="w", **pad)
        ttk.Entry(rf, textvariable=proc, width=32).grid(row=1, column=1, **pad)

        af = ttk.LabelFrame(w, text="Appearance")
        af.grid(row=3, column=0, sticky="ew", **pad)
        ttk.Label(af, text="Font size").grid(row=0, column=0, sticky="w", **pad)
        ttk.Spinbox(af, from_=8, to=96, textvariable=size, width=8).grid(row=0, column=1, **pad)
        ttk.Label(af, text="Opacity").grid(row=1, column=0, sticky="w", **pad)
        ttk.Scale(af, from_=0.2, to=1.0, variable=opacity, length=120).grid(row=1, column=1, **pad)
        ttk.Label(af, text="Color (hex)").grid(row=2, column=0, sticky="w", **pad)
        ttk.Entry(af, textvariable=color, width=10).grid(row=2, column=1, **pad)
        ttk.Checkbutton(af, text="Click-through (Windows)", variable=click).grid(
            row=3, column=0, columnspan=2, sticky="w", **pad)
        ttk.Label(af, text="Tip: with click-through off you can drag the overlay.").grid(
            row=4, column=0, columnspan=2, sticky="w", **pad)

        def apply():
            c["mode"] = mode.get()
            c["fake_fps"] = max(1, int(fake.get()))
            c["jitter"] = max(0, int(jitter.get()))
            c["font_size"] = int(size.get())
            c["opacity"] = round(float(opacity.get()), 2)
            c["color"] = color.get() or "#00ff66"
            c["click_through"] = bool(click.get())
            c["presentmon_path"] = pm_path.get().strip()
            c["process_name"] = proc.get().strip()
            try:
                self.apply_overlay_settings()
            except tk.TclError:
                c["color"] = DEFAULTS["color"]
                self.apply_overlay_settings()
            self.shown_fake = float(c["fake_fps"])
            self.restart_real()
            save_config(c)

        bf = ttk.Frame(w)
        bf.grid(row=4, column=0, sticky="e", **pad)
        ttk.Button(bf, text="Apply", command=apply).grid(row=0, column=0, **pad)
        ttk.Button(bf, text="Close", command=w.destroy).grid(row=0, column=1, **pad)
        ttk.Button(bf, text="Quit app", command=self.quit).grid(row=0, column=2, **pad)

    def quit(self):
        save_config(self.cfg)
        self.real.stop()
        self.root.destroy()


if __name__ == "__main__":
    try:
        App()
    except KeyboardInterrupt:
        sys.exit(0)
