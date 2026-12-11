#!/usr/bin/env python3
import csv
import os
import socket
import subprocess
from datetime import datetime, timezone

LOG_DIR = "/home/logs/pmic"
os.makedirs(LOG_DIR, exist_ok=True)

hostname = socket.gethostname()
log_file = os.path.join(LOG_DIR, f"{hostname}_pmic.csv")

def vcgencmd(args):
    return subprocess.check_output(["vcgencmd", *args], text=True).strip()

def read_volt(rail):
    # Output example: "volt=0.8563V"
    out = vcgencmd(["measure_volts", rail])
    return float(out.split("=")[1].rstrip("V"))

# Read SoC temperature
with open("/sys/class/thermal/thermal_zone0/temp") as f:
    cpu_temp_c = round(int(f.read().strip()) / 1000.0, 2)

# Read ARM CPU frequency in MHz
arm_hz = int(vcgencmd(["measure_clock", "arm"]).split("=")[1])
arm_mhz = round(arm_hz / 1_000_000, 1)

# Read undervoltage / throttling status
throttled_hex = vcgencmd(["get_throttled"]).split("=")[1]

row = {
    "timestamp_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    "host": hostname,
    "cpu_temp_c": cpu_temp_c,
    "arm_mhz": arm_mhz,
    "throttled": throttled_hex,
    "core_V": read_volt("core"),
    "sdram_c_V": read_volt("sdram_c"),
    "sdram_i_V": read_volt("sdram_i"),
    "sdram_p_V": read_volt("sdram_p"),
}

file_exists = os.path.isfile(log_file)
with open(log_file, "a", newline="") as f:
    writer = csv.DictWriter(f, fieldnames=row.keys())
    if not file_exists:
        writer.writeheader()
    writer.writerow(row)
