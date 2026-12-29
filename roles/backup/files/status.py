#!/usr/bin/env python3

import json
import os
import socket
import subprocess
import sys

from datetime import datetime, timezone
from pathlib import Path

CONFIG_PATH = Path(
    os.environ.get(
        "BIRCHES_BACKUP_CONFIG",
        "/etc/birches-backup/config.json"
    )
)

task = sys.argv[1]

result = os.environ.get("SERVICE_RESULT", "unknown")

event = {
    "timestamp": datetime.now(timezone.utc).isoformat(),
    "host": socket.gethostname(),
    "task": task,
    "status": "success" if result == "success" else "failure",
    "result": result,
    "exit_code": os.environ.get("EXIT_CODE", "unknown"),
    "exit_status": os.environ.get("EXIT_STATUS", "unknown"),
}

# Always record the event in the systemd journal
print(json.dumps(event), flush=True)

config = json.loads(CONFIG_PATH.read_text())

# Additional file-based logging is optional
if not config["status_file_enabled"]:
    sys.exit(0)

mount = Path(config["status_mount"])
log_path = Path(config["status_log"])

# Prevent writing to an unmounted storage device
if subprocess.run(
    ["mountpoint", "-q", str(mount)]
).returncode != 0:
    sys.exit("Backup status storage is not mounted.")

# Ensure the log is within the configured storage location
if mount.resolve() not in log_path.resolve().parents:
    sys.exit("Backup status log is outside the configured mount.")

# Append the event to the monitoring log
with log_path.open("a") as log:
    log.write(json.dumps(event) + "\n")
