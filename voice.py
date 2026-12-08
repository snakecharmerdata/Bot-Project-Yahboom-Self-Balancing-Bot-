"""Yahboom voice interaction module reader and control tab."""
import glob
import os
import threading
import time
import tkinter as tk
from tkinter import ttk

import serial

BAUD = 115200

BG, PANEL, FG, DIM = "#1e1e1e", "#2a2a2a", "#dddddd", "#888888"
OK, WARN, BAD = "#66cc66", "#e6b84d", "#e66666"

VOICE_COMMANDS = {
    "000": "Hi, Yahboom",
    "001": "Robot stop",
    "002": "Stop",
    "003": "Sleep",
    "004": "Forward",
    "005": "Backward",
    "006": "Turn left",
    "007": "Turn right",
    "008": "Left spin",
    "009": "Right spin",
}


def find_voice_port(preferred=None):
    if preferred:
        return preferred
    ports = glob.glob("/dev/serial/by-id/*")
    for port in ports:
        real = os.path.realpath(port)
        if os.path.basename(real).startswith("ttyUSB"):
            return real
    for port in ("/dev/ttyUSB0", "/dev/ttyACM0"):
        if os.path.exists(port):
            return port
    return None


class VoiceModule:
    """Background serial link to the Yahboom voice interaction module."""

    def __init__(self, port=None):
        self.port = find_voice_port(port)
        self.connected = False
        self.status = "Not connected"
        self.last_frame = None
        self.last_text = ""
        self.last_answer = ""
        self.last_raw = ""
        self.command_callback = None
        self.lock = threading.Lock()
        self.running = True
        threading.Thread(target=self._run, daemon=True).start()

    def stop(self):
        self.running = False

    def set_command_callback(self, callback):
        self.command_callback = callback

    def speak(self, command_id):
        """Send a Yahboom $Axxx# broadcast command to the module."""
        if command_id < 0 or command_id > 999:
            return False
        frame = f"$A{command_id:03d}#".encode("ascii")
        return self._write(frame)

    def _write(self, frame):
        try:
            with serial.Serial(self.port, BAUD, timeout=0.2) as ser:
                ser.write(frame)
                ser.flush()
            with self.lock:
                self.last_answer = frame.decode("ascii")
                self.status = "Connected"
                self.connected = True
            return True
        except Exception as e:
            with self.lock:
                self.status = f"Send failed: {type(e).__name__}"
                self.connected = False
            return False

    def _run(self):
        buffer = bytearray()
        while self.running:
            try:
                if not self.port:
                    self.port = find_voice_port()
                if not self.port:
                    with self.lock:
                        self.status = "Voice module not found"
                        self.connected = False
                    time.sleep(1)
                    continue

                with serial.Serial(self.port, BAUD, timeout=0.2) as ser:
                    with self.lock:
                        self.status = f"Connected: {self.port}"
                        self.connected = True
                    while self.running:
                        data = ser.read(256)
                        if not data:
                            continue
                        with self.lock:
                            self.last_raw = data.hex(" ")
                        binary_offset = 0
                        while True:
                            binary_start = data.find(b"\xaa\x55", binary_offset)
                            if binary_start < 0 or binary_start + 5 > len(data):
                                break
                            binary_frame = data[binary_start:binary_start + 5]
                            command_id = binary_frame[3] if binary_frame[2] == 0 else 999
                            with self.lock:
                                self.last_frame = "BINARY " + binary_frame.hex(" ")
                                self.last_text = f"{command_id:03d}" if 0 <= command_id <= 999 else "binary"
                            if 0 <= command_id <= 999:
                                if self.command_callback:
                                    self.command_callback(f"{command_id:03d}")
                            binary_offset = binary_start + 5
                        buffer.extend(data)
                        while True:
                            start = buffer.find(b"$")
                            if start < 0:
                                if len(buffer) > 512:
                                    buffer.clear()
                                break
                            if start:
                                del buffer[:start]
                            end = buffer.find(b"#", 1)
                            if end < 0:
                                break
                            frame = bytes(buffer[:end + 1])
                            del buffer[:end + 1]
                            text = frame.decode("ascii", errors="replace")
                            if not frame.startswith(b"$B"):
                                with self.lock:
                                    self.last_frame = text
                                    self.last_text = text
                                continue
                            command_id = text[2:5] if len(text) >= 5 else "???"
                            with self.lock:
                                self.last_frame = text
                                self.last_text = command_id
                            if self.command_callback:
                                self.command_callback(command_id)
            except Exception as e:
                with self.lock:
                    self.status = f"Disconnected: {type(e).__name__}"
                    self.connected = False
                time.sleep(1)


class VoiceTab(tk.Frame):
    def __init__(self, parent, app):
        super().__init__(parent, bg=BG)
        self.app = app
        self.voice = app.voice
        self.shown_frame = None

        top = tk.Frame(self, bg=BG)
        top.pack(fill="x", padx=12, pady=(12, 6))
        self.status_label = tk.Label(top, bg=BG, fg=FG, text="● Starting voice connection…",
                                     font=("Sans", 12, "bold"), anchor="w")
        self.status_label.pack(side="left", fill="x", expand=True)
        ttk.Button(top, text="Reconnect", command=self._reconnect).pack(side="right")

        body = tk.Frame(self, bg=BG)
        body.pack(fill="both", expand=True, padx=12, pady=(0, 12))

        left = tk.Frame(body, bg=BG)
        left.pack(side="left", fill="both", expand=True)
        tk.Label(left, text="RECOGNIZED VOICE FRAMES", bg=BG, fg=FG,
                 font=("Sans", 10, "bold")).pack(anchor="w")
        self.history = tk.Text(left, height=20, bg="#101010", fg="#ffffff",
                               insertbackground="#ffffff", font=("DejaVu Sans Mono", 12),
                               state="disabled", wrap="word")
        self.history.pack(fill="both", expand=True, pady=(4, 0))
        self.history.configure(state="normal")
        self.history.insert("end", "Waiting for recognized voice frames…\nSay: Hi, Yahboom\n")
        self.history.configure(state="disabled")

        right = tk.Frame(body, bg=PANEL, width=300)
        right.pack(side="right", fill="y", padx=(12, 0))
        right.pack_propagate(False)

        tk.Label(right, text="LAST RECOGNITION", bg=PANEL, fg=FG,
                 font=("Sans", 10, "bold")).pack(anchor="w", padx=12, pady=(12, 2))
        self.recognition = tk.Label(right, text="Waiting for speech", bg=PANEL, fg=OK,
                                    font=("Sans", 16, "bold"), anchor="w", wraplength=276)
        self.recognition.pack(fill="x", padx=12)
        self.answer_label = tk.Label(right, text="Last module request: —", bg=PANEL, fg=DIM,
                                     font=("Sans", 10), anchor="w", wraplength=276)
        self.answer_label.pack(fill="x", padx=12, pady=(8, 0))

        tk.Label(right, text="TEST MODULE BROADCAST", bg=PANEL, fg=FG,
                 font=("Sans", 10, "bold")).pack(anchor="w", padx=12, pady=(18, 4))
        self.broadcast_id = tk.StringVar(value="087")
        row = tk.Frame(right, bg=PANEL)
        row.pack(fill="x", padx=12)
        tk.Spinbox(row, from_=0, to=999, textvariable=self.broadcast_id,
                   width=6, font=("Sans", 12)).pack(side="left")
        ttk.Button(row, text="Speak", command=self._speak).pack(side="left", padx=(8, 0))

        self.drive_status = tk.Label(right, text="Voice: off · Bot: unknown · Action: stop",
                                     bg=PANEL, fg=DIM, font=("Sans", 9),
                                     anchor="w", wraplength=276)
        self.drive_status.pack(fill="x", padx=12, pady=(8, 0))
        tk.Checkbutton(right, text="Let voice control the bot", variable=self.app.voice_enabled,
                       command=self.app.set_voice_driving, bg=PANEL, fg=FG,
                       selectcolor="#3a3a3a", activebackground=PANEL,
                       activeforeground=FG, font=("Sans", 11, "bold"), anchor="w").pack(
            fill="x", padx=12, pady=(18, 4))
        ttk.Button(right, text="Stop bot", command=self._stop).pack(fill="x", padx=12, pady=(4, 4))
        tk.Label(right, text="The module reports command IDs, not spoken text.",
                 bg=PANEL, fg=FG, font=("Sans", 10), justify="left", wraplength=276).pack(
            fill="x", padx=12, pady=(8, 0))

        self.after(100, self._refresh)

    def _reconnect(self):
        with self.voice.lock:
            self.voice.status = "Searching for voice module…"

    def _speak(self):
        try:
            command_id = int(self.broadcast_id.get())
        except ValueError:
            return
        if self.voice.speak(command_id):
            self._add_history("Send", f"$A{command_id:03d}#")

    def _stop(self):
        self.app.stop_voice_driving()

    def _add_history(self, kind, text):
        stamp = time.strftime("%H:%M:%S")
        self.history.configure(state="normal")
        self.history.insert("end", f"[{stamp}] {kind}: {text}\n")
        self.history.see("end")
        self.history.configure(state="disabled")

    def _refresh(self):
        with self.voice.lock:
            frame = self.voice.last_frame
            command_id = self.voice.last_text
            answer = self.voice.last_answer
            raw = self.voice.last_raw
            status = self.voice.status
            connected = self.voice.connected

        self.status_label.configure(
            text=f"● {status}",
            fg=OK if connected else BAD,
        )
        if frame and frame != self.shown_frame:
            self.shown_frame = frame
            if command_id in VOICE_COMMANDS:
                recognition_text = f"{VOICE_COMMANDS[command_id]}  (ID {command_id})"
            elif command_id and len(command_id) == 3:
                recognition_text = f"ID {command_id}"
            else:
                recognition_text = frame
            self.recognition.configure(text=recognition_text)
            self._add_history("Received", f"{frame}  [HEX {raw}]")
        if answer:
            self.answer_label.configure(text=f"Last module request: {answer}")
        voice_on = bool(self.app.voice_enabled.get())
        bot_status = self.app.drive.status
        self.drive_status.configure(
            text=f"Voice: {'on' if voice_on else 'off'} · Bot: {bot_status} · Action: {self.app.voice_action}",
            fg=OK if voice_on and self.app.drive.connected else (WARN if voice_on else DIM),
        )
        self.after(100, self._refresh)
