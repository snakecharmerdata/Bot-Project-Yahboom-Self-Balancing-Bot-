"""One-time setup of the Yahboom ESP32-S3 ROS WiFi camera over its USB-TTL adapter.

Sends the WiFi name, password and the ROS2 host (this Pi's) IP address.
The password is typed in at a hidden prompt and is never saved anywhere.

Usage: python3 tools/camera_wifi_setup.py [/dev/ttyUSB0]

Camera serial: 115200 baud, commands WITHOUT a trailing newline.
"""
import argparse
import getpass
import sys
import time

import serial


def send(s, cmd):
    s.reset_input_buffer()
    s.write(cmd.encode())
    s.flush()
    time.sleep(2)
    return s.read(s.in_waiting or 1).decode("utf-8", "replace").strip()


def main():
    parser = argparse.ArgumentParser(description="Configure the Yahboom ESP32-S3 camera Wi-Fi")
    parser.add_argument("port", nargs="?", default="/dev/ttyUSB0")
    parser.add_argument("--port", dest="port_option")
    parser.add_argument("--ssid")
    parser.add_argument("--password")
    parser.add_argument("--host-ip")
    args = parser.parse_args()

    port = args.port_option or args.port
    ssid = args.ssid if args.ssid is not None else input("WiFi network name (2.4 GHz): ").strip()
    password = args.password if args.password is not None else getpass.getpass("WiFi password: ")
    host_ip = args.host_ip if args.host_ip is not None else input(
        "IP address of the Pi running the micro-ROS agent: ").strip()

    ssid = ssid.strip()
    host_ip = host_ip.strip()
    if not ssid or not password or not host_ip:
        print("SSID, password, and host IP are required.", file=sys.stderr)
        return 2

    with serial.Serial(port, 115200, timeout=0.5) as s:
        s.dtr = s.rts = False
        print("sta_ssid ->", send(s, f"sta_ssid:{ssid}")[:60])
        print("sta_pd   ->", send(s, f"sta_pd:{password}")[:60])
        print("ros2_ip  ->", send(s, f"ros2_ip:{host_ip}")[:60], "(the camera restarts)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
