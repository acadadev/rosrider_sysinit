#!/usr/bin/env python3
import csv
import os
import select
import signal
import socket
import subprocess
import time
from datetime import datetime, timezone

LOG_DIR = "/home/logs/rosrider"
TOPIC = "/rosrider/diagnostics"
FIELD = "bus_voltage"
DISCOVERY_TIMEOUT = 6.0  # Max wait for cold ROS 2 daemon / first packet
SAMPLE_DURATION = 0.5    # Sample window (seconds) after first packet arrives

os.makedirs(LOG_DIR, exist_ok=True)
hostname = socket.gethostname()
log_file = os.path.join(LOG_DIR, f"{hostname}_bus_voltage.csv")


def get_bus_voltage():
    proc = subprocess.Popen(
        ["ros2", "topic", "echo", "--field", FIELD, TOPIC],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
    )

    values = []
    first_seen_at = None
    start_time = time.monotonic()

    try:
        while True:
            now = time.monotonic()
            if first_seen_at is None:
                remaining = DISCOVERY_TIMEOUT - (now - start_time)
            else:
                remaining = SAMPLE_DURATION - (now - first_seen_at)

            if remaining <= 0:
                break

            ready, _, _ = select.select([proc.stdout], [], [], remaining)
            if not ready:
                break

            line = proc.stdout.readline()
            if not line:
                break

            val = line.strip()
            if val and val != "---":
                try:
                    values.append(round(float(val), 4))
                    if first_seen_at is None:
                        first_seen_at = time.monotonic()
                except ValueError:
                    pass
    finally:
        proc.send_signal(signal.SIGINT)
        try:
            proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            proc.kill()

    return values[-1] if values else None


voltage = get_bus_voltage()

row = {
    "timestamp_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    "host": hostname,
    "status": "ok" if voltage is not None else "offline",
    "bus_voltage": voltage if voltage is not None else "",
}

file_exists = os.path.isfile(log_file)
with open(log_file, "a", newline="") as f:
    writer = csv.DictWriter(f, fieldnames=["timestamp_utc", "host", "status", "bus_voltage"])
    if not file_exists:
        writer.writeheader()
    writer.writerow(row)
    f.flush()
    os.fsync(f.fileno())
