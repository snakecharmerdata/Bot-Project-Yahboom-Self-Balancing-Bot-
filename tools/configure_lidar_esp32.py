"""Update and upload LiDAR ESP32 Wi-Fi credentials."""
import argparse
import ipaddress
import os
import subprocess
import sys

APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SECRETS_PATH = os.path.join(APP_DIR, "esp32_lidar_bridge", "wifi_secrets.h")
SKETCH_PATH = os.path.join(APP_DIR, "esp32_lidar_bridge")


def cpp_string(value):
    return value.replace("\\", "\\\\").replace('"', '\\"')


def main():
    parser = argparse.ArgumentParser(description="Configure and upload the LiDAR ESP32 Wi-Fi settings")
    parser.add_argument("--ssid", required=True)
    parser.add_argument("--password", required=True)
    parser.add_argument("--port", required=True)
    parser.add_argument("--fqbn", default="esp32:esp32:esp32")
    args = parser.parse_args()

    ssid = args.ssid.strip()
    password = args.password
    port = args.port.strip()
    if not ssid or not password or not port:
        print("SSID, password, and serial port are required.", file=sys.stderr)
        return 2

    content = (
        "#pragma once\n\n"
        f'constexpr char WIFI_SSID[] = "{cpp_string(ssid)}";\n'
        f'constexpr char WIFI_PASSWORD[] = "{cpp_string(password)}";\n'
    )
    with open(SECRETS_PATH, "w", encoding="utf-8") as f:
        f.write(content)

    compile_cmd = ["arduino-cli", "compile", "--fqbn", args.fqbn, SKETCH_PATH]
    compile_result = subprocess.run(compile_cmd, capture_output=True, text=True, timeout=120)
    sys.stdout.write(compile_result.stdout)
    sys.stderr.write(compile_result.stderr)
    if compile_result.returncode != 0:
        return compile_result.returncode

    upload_cmd = ["arduino-cli", "upload", "--fqbn", args.fqbn,
                  "--port", port, SKETCH_PATH]
    upload_result = subprocess.run(upload_cmd, capture_output=True, text=True, timeout=120)
    sys.stdout.write(upload_result.stdout)
    sys.stderr.write(upload_result.stderr)
    return upload_result.returncode


if __name__ == "__main__":
    raise SystemExit(main())
