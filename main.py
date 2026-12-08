"""Self Balancing Bot control app.

Dashboard for the Yahboom self-balancing bot:
  - Camera tab: live view from the ESP32-S3 WiFi camera, via the camera bridge
    (camera/bridge.py, started by camera/start_bridge.sh)
  - Autopilot tab: face recognition, object following and hand gestures
    (see autopilot.py and vision/)
  - Drive tab: manual Bluetooth control (see drive_tab.py and bot/drive.py)
  - LiDAR tab: live radar view from the T-mini Plus on the USB-TTL adapter
    (see lidar_tab.py and lidar/tmini.py)
  - Status panel: camera, bridge, micro-ROS agent and bot Bluetooth connection

Run:  .venv/bin/python main.py   (or use the desktop icon, see install_launcher.sh)
"""
import io
import json
import glob
import os
import socket
import subprocess
import threading
import time
import tkinter as tk
import urllib.request
from datetime import datetime
from tkinter import messagebox, ttk

from PIL import Image, ImageTk

import settings
from autopilot import AutopilotTab
from bot.drive import BleDrive
from drive_tab import DriveTab
from lidar.guard import ObstacleGuard
from lidar.tmini import TMiniLidar
from lidar_tab import LidarTab
from voice import VoiceModule, VoiceTab

APP_DIR = os.path.dirname(os.path.abspath(__file__))
BRIDGE_URL = "http://localhost:8080"
SNAPSHOT_DIR = os.path.join(APP_DIR, "camera_snapshots")

BG = "#1e1e1e"
PANEL = "#2a2a2a"
FG = "#dddddd"
DIM = "#888888"
OK = "#66cc66"
WARN = "#e6b84d"
BAD = "#e66666"


class CameraStream:
    """Reads the bridge's MJPEG stream in a background thread, reconnecting as needed."""

    def __init__(self, url):
        self.url = url
        self.lock = threading.Lock()
        self.jpeg = None
        self.frame_id = 0
        self.connected = False
        self.recent = []
        threading.Thread(target=self._run, daemon=True).start()

    def latest(self):
        with self.lock:
            return self.jpeg, self.frame_id

    def fps(self):
        with self.lock:
            now = time.time()
            recent = [t for t in self.recent if now - t < 3.0]
            if len(recent) < 2:
                return 0.0
            elapsed = recent[-1] - recent[0]
            if elapsed <= 0.0:
                return 0.0
            return (len(recent) - 1) / elapsed

    def _run(self):
        while True:
            try:
                with urllib.request.urlopen(self.url + "/stream", timeout=5) as resp:
                    self.connected = True
                    self._read_frames(resp)
            except Exception:
                pass
            self.connected = False
            time.sleep(1)

    def _read_frames(self, resp):
        while True:
            line = resp.readline()
            if not line:
                return
            if not line.lower().startswith(b"content-length:"):
                continue
            try:
                length = int(line.split(b":", 1)[1].strip())
            except ValueError:
                continue
            if length <= 0:
                continue
            resp.readline()  # blank line after headers
            data = resp.read(length)
            if len(data) < length:
                return
            now = time.time()
            with self.lock:
                self.jpeg = data
                self.frame_id += 1
                self.recent = [t for t in self.recent if now - t < 3.0] + [now]


class SystemStatus:
    """Polls the services the app depends on, in a background thread."""

    def __init__(self):
        self.state = {}
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        while True:
            self.state = self._check()
            time.sleep(3)

    @staticmethod
    def _container_running(name):
        try:
            out = subprocess.run(["docker", "inspect", "-f", "{{.State.Running}}", name],
                                 capture_output=True, text=True, timeout=5)
            return out.stdout.strip() == "true"
        except Exception:
            return False

    def _check(self):
        bridge, camera_age = False, None
        try:
            with urllib.request.urlopen(BRIDGE_URL + "/status", timeout=2) as r:
                camera_age = json.load(r).get("last_frame_age_s")
                bridge = True
        except Exception:
            pass
        return {
            "agent": self._container_running("microros_agent"),
            "bridge": bridge,
            "camera": camera_age is not None and camera_age < 3,
        }


class StatusRow(tk.Frame):
    def __init__(self, parent, label):
        super().__init__(parent, bg=PANEL)
        self.dot = tk.Label(self, text="●", bg=PANEL, fg=DIM, font=("Sans", 12))
        self.dot.pack(side="left")
        tk.Label(self, text=label, bg=PANEL, fg=FG, font=("Sans", 11), anchor="w").pack(
            side="left", padx=(6, 0))
        self.detail = tk.Label(self, bg=PANEL, fg=DIM, font=("Sans", 9), anchor="e")
        self.detail.pack(side="right")

    def set(self, color, detail):
        self.dot.configure(fg=color)
        self.detail.configure(text=detail)


class CameraTab(tk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent, bg=BG)
        self.app = app
        self.stream = app.stream
        self.shown_id = -1
        self.photo = None
        self.flash_until = 0.0

        self.video = tk.Label(self, bg="black", fg="#aaa", text="Connecting to camera…",
                              font=("Sans", 14))
        self.video.pack(fill="both", expand=True, padx=8, pady=(8, 4))

        bar = tk.Frame(self, bg=BG)
        bar.pack(fill="x", padx=8, pady=(0, 8))
        self.info = tk.Label(bar, bg=BG, fg=FG, anchor="w", font=("Sans", 11))
        self.info.pack(side="left", fill="x", expand=True)
        ttk.Button(bar, text="📁 Open snapshots", command=self.open_folder).pack(side="right")
        ttk.Button(bar, text="📷 Snapshot", command=self.snapshot).pack(side="right", padx=6)

        self.after(25, self.update_frame)

    def update_frame(self):
        jpeg, frame_id = self.stream.latest()
        if jpeg and frame_id != self.shown_id:
            self.shown_id = frame_id
            try:
                img = Image.open(io.BytesIO(jpeg))
                w, h = max(self.video.winfo_width(), 1), max(self.video.winfo_height(), 1)
                scale = min(w / img.width, h / img.height)
                img = img.resize((max(int(img.width * scale), 1), max(int(img.height * scale), 1)))
                self.photo = ImageTk.PhotoImage(img)
                self.video.configure(image=self.photo, text="")
            except Exception:
                pass  # skip a corrupt frame

        if time.time() < self.flash_until:
            pass  # keep showing the snapshot message
        elif self.stream.connected:
            self.info.configure(text=f"● Live   {self.stream.fps():.1f} fps", fg=OK)
        else:
            self.info.configure(text="● No video — see Status panel", fg=BAD)
        self.after(25, self.update_frame)

    def snapshot(self):
        jpeg, _ = self.stream.latest()
        if not jpeg:
            return
        os.makedirs(SNAPSHOT_DIR, exist_ok=True)
        path = os.path.join(SNAPSHOT_DIR, datetime.now().strftime("snap_%Y%m%d_%H%M%S.jpg"))
        with open(path, "wb") as f:
            f.write(jpeg)
        self.info.configure(text=f"Saved {os.path.basename(path)}", fg="#66ccff")
        self.flash_until = time.time() + 2

    def open_folder(self):
        os.makedirs(SNAPSHOT_DIR, exist_ok=True)
        subprocess.Popen(["xdg-open", SNAPSHOT_DIR])


class ComingSoonTab(tk.Frame):
    def __init__(self, parent, title, text):
        super().__init__(parent, bg=BG)
        box = tk.Frame(self, bg=BG)
        box.place(relx=0.5, rely=0.45, anchor="center")
        tk.Label(box, text=title, bg=BG, fg=FG, font=("Sans", 18, "bold")).pack()
        tk.Label(box, text=text, bg=BG, fg=DIM, font=("Sans", 11), justify="center").pack(pady=8)


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Self Balancing Bot")
        self.geometry("1050x680")
        self.minsize(700, 450)
        self.configure(bg=BG)
        icon = os.path.join(APP_DIR, "assets", "icon.png")
        if os.path.exists(icon):
            self.iconphoto(True, tk.PhotoImage(file=icon))

        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure("TNotebook", background=BG, borderwidth=0)
        style.configure("TNotebook.Tab", background=PANEL, foreground=FG, padding=(16, 6),
                        font=("Sans", 11))
        style.map("TNotebook.Tab", background=[("selected", "#3a3a3a")])
        style.configure("TButton", padding=(10, 4))

        self.status = SystemStatus()
        self.settings = settings.load()
        self.stream = CameraStream(BRIDGE_URL)
        self.lidar = TMiniLidar(self.settings["lidar_port"])
        try:
            self.lidar.start()
        except Exception:
            pass
        self.guard = ObstacleGuard(self.lidar, self.settings)
        self.voice = VoiceModule(self.settings["voice_port"])
        self.drive = BleDrive(self.settings["bot_ble_address"])
        self.drive.guard = self.guard
        self.voice_enabled = tk.BooleanVar(value=bool(self.settings["voice_driving"]))
        self.voice_action = "stop"
        self.voice.set_command_callback(self.voice_command_received)
        if self.voice_enabled.get():
            self.drive.connect()
        self._build_sidebar()

        self.tabs = tabs = ttk.Notebook(self)
        tabs.pack(side="left", fill="both", expand=True, padx=(0, 8), pady=8)
        tabs.add(CameraTab(tabs, self), text="📷  Camera")
        self.drive_tab = DriveTab(tabs, self)
        self.autopilot = AutopilotTab(tabs, self)
        tabs.add(self.autopilot, text="🤖  Autopilot")
        tabs.add(self.drive_tab, text="🕹  Drive")
        self.lidar_tab = LidarTab(tabs, self)
        tabs.add(self.lidar_tab, text="📡  LiDAR")
        self.voice_tab = VoiceTab(tabs, self)
        tabs.add(self.voice_tab, text="🎙  Voice")
        self.protocol("WM_DELETE_WINDOW", self.on_close)

        self.after(500, self.refresh_status)
        self.after(100, self.voice_tick)

    def _build_sidebar(self):
        side = tk.Frame(self, bg=PANEL, width=240)
        side.pack(side="left", fill="y", padx=8, pady=8)
        side.pack_propagate(False)
        tk.Label(side, text="Self Balancing Bot", bg=PANEL, fg=FG,
                 font=("Sans", 14, "bold")).pack(anchor="w", padx=12, pady=(14, 2))
        tk.Label(side, text="Yahboom · STM32F103", bg=PANEL, fg=DIM,
                 font=("Sans", 9)).pack(anchor="w", padx=12, pady=(0, 14))

        tk.Label(side, text="STATUS", bg=PANEL, fg=DIM, font=("Sans", 9, "bold")).pack(
            anchor="w", padx=12, pady=(0, 4))
        self.rows = {}
        for key, label in (("camera", "Camera"), ("bridge", "Camera bridge"),
                           ("agent", "micro-ROS agent"), ("bot", "Bot (Bluetooth)")):
            row = StatusRow(side, label)
            row.pack(fill="x", padx=12, pady=3)
            self.rows[key] = row

        ttk.Button(side, text="📶 Configure Pi Wi-Fi",
                   command=self.open_pi_wifi_setup).pack(fill="x", padx=12, pady=(16, 4))
        ttk.Button(side, text="📷 Configure camera Wi-Fi",
                   command=self.open_camera_wifi_setup).pack(fill="x", padx=12, pady=(4, 4))
        ttk.Button(side, text="📡 Configure LiDAR ESP32",
                   command=self.open_lidar_wifi_setup).pack(fill="x", padx=12, pady=(4, 4))
        ttk.Button(side, text="🎙 Open voice window",
                   command=self.open_voice_window).pack(fill="x", padx=12, pady=(4, 4))
        ttk.Button(side, text="🔄 Refresh Bluetooth",
                   command=self.refresh_bluetooth).pack(fill="x", padx=12, pady=(4, 4))
        ttk.Button(side, text="🔌 Disconnect Bluetooth",
                   command=self.disconnect_bluetooth).pack(fill="x", padx=12, pady=(4, 4))
        ttk.Button(side, text="↻ Restart camera services",
                   command=self.restart_services).pack(fill="x", padx=12, pady=(4, 4))
        self.msg = tk.Label(side, bg=PANEL, fg=DIM, font=("Sans", 9), wraplength=210,
                            justify="left")
        self.msg.pack(anchor="w", padx=12)

    def refresh_status(self):
        s = self.status.state
        if s:
            self.rows["camera"].set(OK if s["camera"] else BAD,
                                    "streaming" if s["camera"] else "no frames")
            self.rows["bridge"].set(OK if s["bridge"] else BAD,
                                    "running" if s["bridge"] else "stopped")
            self.rows["agent"].set(OK if s["agent"] else BAD,
                                   "running" if s["agent"] else "stopped")
        if self.drive.connected:
            self.rows["bot"].set(OK, "connected")
        elif self.drive.enabled:
            self.rows["bot"].set(WARN, "connecting…")
        else:
            self.rows["bot"].set(DIM, "not connected")
        self.after(1000, self.refresh_status)

    def set_voice_driving(self):
        enabled = self.voice_enabled.get()
        self.settings["voice_driving"] = enabled
        self.save_settings()
        if enabled:
            self.voice_action = "stop"
            self.drive.connect()
        else:
            self.stop_voice_driving()

    def stop_voice_driving(self):
        self.voice_action = "stop"
        self.disable_autopilot_driving()
        self.drive.stop()

    def voice_command_received(self, command_id):
        self.after(0, lambda: self._voice_command_received(command_id))

    def _voice_command_received(self, command_id):
        if command_id in ("001", "002", "003"):
            self.stop_voice_driving()
            return
        if not self.voice_enabled.get():
            return
        actions = {
            "004": "forward",
            "005": "backward",
            "006": "left",
            "007": "right",
            "008": "spin_left",
            "009": "spin_right",
        }
        action = actions.get(command_id)
        if action:
            self.voice_action = action

    def voice_tick(self):
        if self.voice_enabled.get() and self.voice_action != "stop":
            if self.drive.connected:
                self.drive.send(self.voice_action)
            else:
                self.voice_action = "stop"
                self.drive.stop()
        self.after(100, self.voice_tick)

    def save_settings(self):
        settings.save(self.settings)

    def disable_autopilot_driving(self):
        if hasattr(self.autopilot, "drive_var"):
            self.autopilot.drive_var.set(False)

    def on_close(self):
        if hasattr(self, "drive"):
            self.drive.stop()
            self.drive.disconnect()
        self.disable_autopilot_driving()
        if hasattr(self, "lidar"):
            self.lidar.stop()  # its worker sends the LiDAR's stop-scan command
        if hasattr(self, "voice"):
            self.stop_voice_driving()
            self.voice_enabled.set(False)
            self.voice.stop()
        self.after(400, self.destroy)  # give the workers time to send their final STOPs

    def _nearby_wifi_networks(self):
        try:
            res = subprocess.run(["nmcli", "-t", "-f", "SSID", "device", "wifi", "list", "--rescan", "yes"],
                                 capture_output=True, text=True, timeout=15)
            return sorted({line.strip() for line in res.stdout.splitlines()
                           if line.strip()}, key=str.casefold)
        except Exception:
            return []

    def open_pi_wifi_setup(self):
        window = tk.Toplevel(self)
        window.title("Configure Raspberry Pi Wi-Fi")
        window.geometry("460x270")
        window.minsize(430, 260)
        window.configure(bg=BG)

        tk.Label(window, text="Raspberry Pi Network", bg=BG, fg=FG,
                 font=("Sans", 14, "bold")).pack(anchor="w", padx=16, pady=(14, 10))
        form = tk.Frame(window, bg=BG)
        form.pack(fill="x", padx=16)

        tk.Label(form, text="Wi-Fi name", bg=BG, fg=FG).grid(row=0, column=0, sticky="w")
        networks = self._nearby_wifi_networks()
        ssid_var = tk.StringVar()
        ssid_combo = ttk.Combobox(form, textvariable=ssid_var, values=networks,
                                  state="normal", width=30)
        ssid_combo.grid(row=0, column=1, padx=(10, 0), pady=4)

        tk.Label(form, text="Wi-Fi password", bg=BG, fg=FG).grid(row=1, column=0, sticky="w")
        password_var = tk.StringVar()
        ttk.Entry(form, textvariable=password_var, width=32, show="*").grid(
            row=1, column=1, padx=(10, 0), pady=4)

        hidden_var = tk.BooleanVar(value=False)
        tk.Checkbutton(form, text="Hidden network", variable=hidden_var,
                       bg=BG, fg=FG, selectcolor="#3a3a3a", activebackground=BG,
                       activeforeground=FG).grid(row=2, column=1, sticky="w", pady=4)

        status = tk.Label(window, text="", bg=BG, fg=DIM, wraplength=420,
                          justify="left")
        status.pack(fill="x", padx=16, pady=(8, 4))

        def connect():
            ssid = ssid_var.get().strip()
            password = password_var.get()
            if not ssid:
                status.configure(text="Wi-Fi name is required.", fg=BAD)
                return
            connect_button.configure(state="disabled")
            status.configure(text="Connecting Raspberry Pi…", fg=WARN)

            def work():
                cmd = ["nmcli", "radio", "wifi", "on"]
                subprocess.run(cmd, capture_output=True, text=True, timeout=15)
                cmd = ["nmcli", "-w", "30", "device", "wifi", "connect", ssid,
                       "ifname", "wlan0"]
                if password:
                    cmd.extend(["password", password])
                if hidden_var.get():
                    cmd.extend(["hidden", "yes"])
                try:
                    res = subprocess.run(cmd, capture_output=True, text=True, timeout=40)
                    ok = res.returncode == 0
                    text = res.stdout.strip() if ok else (res.stderr.strip() or "Wi-Fi connection failed.")
                    self.after(0, lambda: (
                        status.configure(text=text[-420:], fg=OK if ok else BAD),
                        connect_button.configure(state="normal"),
                        messagebox.showinfo("Pi Wi-Fi", "Raspberry Pi Wi-Fi connected.")
                        if ok else messagebox.showerror("Pi Wi-Fi", text[-420:]),
                    ))
                except Exception as e:
                    self.after(0, lambda: (
                        status.configure(text=f"Wi-Fi connection failed: {e}", fg=BAD),
                        connect_button.configure(state="normal"),
                        messagebox.showerror("Pi Wi-Fi", str(e)),
                    ))

            threading.Thread(target=work, daemon=True).start()

        connect_button = ttk.Button(window, text="Connect Pi", command=connect)
        connect_button.pack(side="right", padx=16, pady=(8, 14))

    def open_lidar_wifi_setup(self):
        window = tk.Toplevel(self)
        window.title("Configure LiDAR ESP32")
        window.geometry("500x390")
        window.minsize(470, 360)
        window.configure(bg=BG)

        tk.Label(window, text="LiDAR ESP32 2.4 GHz Wi-Fi", bg=BG, fg=FG,
                 font=("Sans", 14, "bold")).pack(anchor="w", padx=16, pady=(14, 10))
        form = tk.Frame(window, bg=BG)
        form.pack(fill="x", padx=16)

        tk.Label(form, text="USB port", bg=BG, fg=FG).grid(row=0, column=0, sticky="w")
        ports = sorted(glob.glob("/dev/ttyUSB*") + glob.glob("/dev/ttyACM*"))
        port_var = tk.StringVar(value=self.settings.get("lidar_esp32_port") or
                                (ports[0] if ports else "/dev/ttyUSB0"))
        ttk.Combobox(form, textvariable=port_var, values=ports,
                     state="normal", width=32).grid(row=0, column=1, padx=(10, 0), pady=4)

        tk.Label(form, text="Board FQBN", bg=BG, fg=FG).grid(row=1, column=0, sticky="w")
        fqbn_var = tk.StringVar(value=self.settings.get("lidar_esp32_fqbn") or
                                "esp32:esp32:esp32")
        ttk.Entry(form, textvariable=fqbn_var, width=34).grid(row=1, column=1,
                                                               padx=(10, 0), pady=4)

        tk.Label(form, text="Wi-Fi name", bg=BG, fg=FG).grid(row=2, column=0, sticky="w")
        ssid_var = tk.StringVar()
        ttk.Combobox(form, textvariable=ssid_var,
                     values=self._nearby_wifi_networks(), state="normal",
                     width=32).grid(row=2, column=1, padx=(10, 0), pady=4)

        tk.Label(form, text="Wi-Fi password", bg=BG, fg=FG).grid(row=3, column=0, sticky="w")
        password_var = tk.StringVar()
        ttk.Entry(form, textvariable=password_var, width=34, show="*").grid(
            row=3, column=1, padx=(10, 0), pady=4)

        tk.Label(form, text="LiDAR ESP32 IP", bg=BG, fg=FG).grid(row=4, column=0, sticky="w")
        lidar_ip = ""
        current = str(self.settings.get("lidar_port") or "")
        if current.startswith("socket://"):
            lidar_ip = current[len("socket://"):].rsplit(":", 1)[0]
        ip_var = tk.StringVar(value=lidar_ip)
        ttk.Entry(form, textvariable=ip_var, width=34).grid(row=4, column=1,
                                                             padx=(10, 0), pady=4)

        status = tk.Label(window, text="This compile/upload will close the LiDAR ESP32 serial port.",
                          bg=BG, fg=DIM, wraplength=450, justify="left")
        status.pack(fill="x", padx=16, pady=(10, 4))

        def configure():
            ssid = ssid_var.get().strip()
            password = password_var.get()
            port = port_var.get().strip()
            fqbn = fqbn_var.get().strip()
            lidar_ip_value = ip_var.get().strip()
            if not ssid or not password or not port or not fqbn:
                status.configure(text="Wi-Fi name, password, port, and board FQBN are required.", fg=BAD)
                return

            configure_button.configure(state="disabled")
            status.configure(text="Compiling and uploading LiDAR ESP32 firmware…", fg=WARN)

            def work():
                try:
                    res = subprocess.run([
                        "python3", os.path.join(APP_DIR, "tools", "configure_lidar_esp32.py"),
                        "--ssid", ssid, "--password", password,
                        "--port", port, "--fqbn", fqbn,
                    ], capture_output=True, text=True, timeout=180)
                    ok = res.returncode == 0
                    text = (res.stdout.strip() or "LiDAR ESP32 configured.") if ok \
                        else (res.stderr.strip() or "LiDAR ESP32 upload failed.")
                    if ok:
                        self.settings["lidar_esp32_port"] = port
                        self.settings["lidar_esp32_fqbn"] = fqbn
                        if lidar_ip_value:
                            self.settings["lidar_port"] = f"socket://{lidar_ip_value}:8888"
                            self.lidar.port = self.settings["lidar_port"]
                        self.save_settings()
                    self.after(0, lambda: (
                        status.configure(text=text[-500:], fg=OK if ok else BAD),
                        configure_button.configure(state="normal"),
                        messagebox.showinfo("LiDAR ESP32", "LiDAR ESP32 firmware configured and uploaded.")
                        if ok else messagebox.showerror("LiDAR ESP32", text[-500:]),
                    ))
                except Exception as e:
                    self.after(0, lambda: (
                        status.configure(text=f"LiDAR ESP32 configuration failed: {e}", fg=BAD),
                        configure_button.configure(state="normal"),
                        messagebox.showerror("LiDAR ESP32", str(e)),
                    ))

            threading.Thread(target=work, daemon=True).start()

        configure_button = ttk.Button(window, text="Compile and upload",
                                      command=configure)
        configure_button.pack(side="right", padx=16, pady=(8, 14))

    def _local_ip(self):
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.connect(("10.0.0.1", 80))
            return sock.getsockname()[0]
        except OSError:
            try:
                return socket.gethostbyname(socket.gethostname())
            except OSError:
                return ""
        finally:
            try:
                sock.close()
            except Exception:
                pass

    def open_camera_wifi_setup(self):
        window = tk.Toplevel(self)
        window.title("Configure Camera Wi-Fi")
        window.geometry("460x310")
        window.minsize(430, 300)
        window.configure(bg=BG)

        tk.Label(window, text="Camera 2.4 GHz Wi-Fi", bg=BG, fg=FG,
                 font=("Sans", 14, "bold")).pack(anchor="w", padx=16, pady=(14, 10))

        form = tk.Frame(window, bg=BG)
        form.pack(fill="x", padx=16)

        tk.Label(form, text="USB-TTL port", bg=BG, fg=FG).grid(row=0, column=0, sticky="w")
        ports = sorted(glob.glob("/dev/ttyUSB*") + glob.glob("/dev/ttyACM*"))
        port_var = tk.StringVar(value=self.settings["camera_wifi_port"] or
                                (ports[0] if ports else "/dev/ttyUSB0"))
        ttk.Combobox(form, textvariable=port_var, values=ports,
                     state="normal", width=30).grid(row=0, column=1, padx=(10, 0), pady=4)

        tk.Label(form, text="Wi-Fi name", bg=BG, fg=FG).grid(row=1, column=0, sticky="w")
        ssid_var = tk.StringVar()
        ttk.Entry(form, textvariable=ssid_var, width=32).grid(row=1, column=1,
                                                               padx=(10, 0), pady=4)

        tk.Label(form, text="Wi-Fi password", bg=BG, fg=FG).grid(row=2, column=0, sticky="w")
        password_var = tk.StringVar()
        ttk.Entry(form, textvariable=password_var, width=32, show="*").grid(
            row=2, column=1, padx=(10, 0), pady=4)

        tk.Label(form, text="Pi IP address", bg=BG, fg=FG).grid(row=3, column=0, sticky="w")
        ip_var = tk.StringVar(value=self._local_ip())
        ttk.Entry(form, textvariable=ip_var, width=32).grid(row=3, column=1,
                                                             padx=(10, 0), pady=4)

        self.msg.configure(text="")
        status = tk.Label(window, text="", bg=BG, fg=DIM, wraplength=420,
                          justify="left")
        status.pack(fill="x", padx=16, pady=(8, 4))

        def configure():
            ssid = ssid_var.get().strip()
            password = password_var.get()
            host_ip = ip_var.get().strip()
            port = port_var.get().strip()
            if not ssid or not password or not host_ip or not port:
                status.configure(text="All fields are required.", fg=BAD)
                return

            configure_button.configure(state="disabled")
            status.configure(text="Programming the camera…", fg=WARN)

            def work():
                try:
                    res = subprocess.run([
                        "python3", os.path.join(APP_DIR, "tools", "camera_wifi_setup.py"),
                        "--port", port, "--ssid", ssid, "--password", password,
                        "--host-ip", host_ip,
                    ], capture_output=True, text=True, timeout=30)
                    ok = res.returncode == 0
                    text = (res.stdout.strip() or "Camera configured.") if ok \
                        else (res.stderr.strip() or "Camera configuration failed.")
                    self.settings["camera_wifi_port"] = port
                    self.save_settings()
                    self.after(0, lambda: (
                        status.configure(text=text[-420:], fg=OK if ok else BAD),
                        configure_button.configure(state="normal"),
                        messagebox.showinfo("Camera Wi-Fi", "Camera Wi-Fi configured. It will restart.")
                        if ok else messagebox.showerror("Camera Wi-Fi", text[-420:]),
                    ))
                except Exception as e:
                    self.after(0, lambda: (
                        status.configure(text=f"Configuration failed: {e}", fg=BAD),
                        configure_button.configure(state="normal"),
                        messagebox.showerror("Camera Wi-Fi", str(e)),
                    ))

            threading.Thread(target=work, daemon=True).start()

        configure_button = ttk.Button(window, text="Configure camera",
                                      command=configure)
        configure_button.pack(side="right", padx=16, pady=(8, 14))

    def open_voice_window(self):
        window = tk.Toplevel(self)
        window.title("Voice Control")
        window.geometry("760x420")
        window.minsize(600, 320)
        window.configure(bg=BG)
        VoiceTab(window, self).pack(fill="both", expand=True)

    def refresh_bluetooth(self):
        self.msg.configure(text="Refreshing Bluetooth…")
        self.stop_voice_driving()
        self.voice_enabled.set(False)
        self.drive.refresh()

        def finish():
            self.msg.configure(text="Bluetooth refresh started.")

        self.after(1200, finish)

    def disconnect_bluetooth(self):
        self.stop_voice_driving()
        self.voice_enabled.set(False)
        self.settings["voice_driving"] = False
        self.save_settings()
        self.drive.disconnect()
        self.msg.configure(text="Bluetooth disconnected.")

    def restart_services(self):
        self.msg.configure(text="Restarting…")

        def work():
            subprocess.run(["docker", "restart", "microros_agent"], capture_output=True)
            res = subprocess.run([os.path.join(APP_DIR, "camera", "start_bridge.sh")],
                                 capture_output=True, text=True)
            text = "Restarted. The camera may take ~10 s to reconnect." if res.returncode == 0 \
                else f"Restart failed: {res.stderr.strip()[:120]}"
            self.after(0, lambda: self.msg.configure(text=text))

        threading.Thread(target=work, daemon=True).start()


if __name__ == "__main__":
    App().mainloop()
