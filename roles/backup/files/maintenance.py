#!/usr/bin/env python3

import fcntl
import json
import os
import subprocess
from pathlib import Path
from datetime import datetime

os.umask(0o077)

CONFIG_PATH = Path(
    os.environ.get(
        "BIRCHES_BACKUP_CONFIG",
        "/etc/birches-backup/config.json"
    )
)


def run(*args):
    subprocess.run(args, check=True)


def output(*args):
    return subprocess.check_output(
        args, text=True
    ).strip()


def main():

    if os.geteuid() != 0:
        raise RuntimeError("Run this script using sudo.")

    config = json.loads(CONFIG_PATH.read_text())

    # Validate retention settings
    for key in ("keep_daily", "keep_weekly", "keep_monthly"):
        value = config[key]

        if type(value) is not int or value < 1:
            raise RuntimeError(
                f"Invalid retention setting: {key}"
            )

    # Prevent overlap with the main backup
    with open(config["lock_file"], "a") as lock:

        fcntl.flock(
            lock,
            fcntl.LOCK_EX | fcntl.LOCK_NB
        )

        # Verify the repository exists
        repository = Path(config["repository"])

        if not (repository / "config").is_file():
            raise RuntimeError(
                "Restic repository is unavailable."
            )

        # Verify the correct NAS is mounted
        source = output(
            "findmnt", "-rn",
            "-M", config["mount"],
            "-t", "nfs,nfs4",
            "-o", "SOURCE"
        )

        if source != config["nas_source"]:
            raise RuntimeError("Incorrect NAS mount.")

        # Configure Restic
        os.environ["RESTIC_REPOSITORY"] = str(repository)
        os.environ["RESTIC_PASSWORD_FILE"] = config["password_file"]

        print(
            f"Maintenance started: {datetime.now().astimezone()}",
            flush=True
        )

        # Verify repository structure
        run("restic", "check")

        # Apply retention policy
        run(
            "restic", "forget",
            "--host", config["identity"],
            "--tag", config["tag"],
            "--keep-daily", str(config["keep_daily"]),
            "--keep-weekly", str(config["keep_weekly"]),
            "--keep-monthly", str(config["keep_monthly"]),
            "--prune"
        )

        # Verify all remaining backup data
        run("restic", "check", "--read-data")

        print(
            f"Maintenance completed: {datetime.now().astimezone()}",
            flush=True
        )


if __name__ == "__main__":
    main()
