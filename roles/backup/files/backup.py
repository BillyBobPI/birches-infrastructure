#!/usr/bin/env python3

import argparse
import fcntl
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
from pathlib import Path

CONFIG_PATH = Path(
    os.environ.get(
        "BIRCHES_BACKUP_CONFIG",
        "/etc/birches-backup/config.json"
    )
)

CONFIG = json.loads(CONFIG_PATH.read_text())

MOUNT = Path(CONFIG["mount"])
REPO = Path(CONFIG["repository"])
STAGE = Path(CONFIG["stage"])
HELPER = CONFIG["helper_image"]
PASSWORD = CONFIG["password_file"]
MAX_BYTES = int(CONFIG["max_bytes"])
ALLOW = CONFIG["allowed_bind_paths"]
EXCLUDE = CONFIG["excluded_bind_paths"]

os.umask(0o077)


def run(*args):
    subprocess.run(args, check=True)


def output(*args):
    return subprocess.check_output(args, text=True).strip()


def inspect(kind, items):
    if not items:
        return []
    return json.loads(output("docker", kind, "inspect", *items))


def below(path, parent):
    return path == parent or parent in path.parents


def load_paths(filename, defaults):
    paths = list(defaults)
    file = Path(filename)

    if file.exists():
        paths.extend(
            line.strip()
            for line in file.read_text().splitlines()
            if line.strip() and not line.strip().startswith("#")
        )

    return [Path(p).resolve() for p in paths]


def mountpoints():
    points = []

    for line in Path("/proc/self/mountinfo").read_text().splitlines():
        target = line.split()[4]
        target = re.sub(
            r"\\([0-7]{3})",
            lambda m: chr(int(m.group(1), 8)),
            target,
        )
        points.append(Path(target))

    return points


def archive(filename, paths):
    relative = [str(p).lstrip("/") for p in paths]

    run(
        "tar", "--acls", "--xattrs", "--numeric-owner",
        "--one-file-system", "-cpf", str(filename),
        "-C", "/", *relative
    )


def save_json(filename, data):
    filename.write_text(json.dumps(data, indent=2))


def main():
    parser = argparse.ArgumentParser()
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--plan", action="store_true")
    modes.add_argument("--run", action="store_true")
    args = parser.parse_args()

    if os.geteuid() != 0:
        raise RuntimeError("Run this script using sudo.")

    lock = open(CONFIG["lock_file"], "w")
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)

    allowed = load_paths(CONFIG["allow_file"], ALLOW)
    excluded = load_paths(CONFIG["exclude_file"], EXCLUDE)

    ids = output("docker", "ps", "-aq").split()
    containers = inspect("container", ids)

    volumes = inspect(
        "volume", output("docker", "volume", "ls", "-q").split()
    )

    names = {
        c["Id"]: c["Name"].lstrip("/")
        for c in containers
    }

    running = {
        c["Id"] for c in containers
        if c["State"]["Running"]
    }

    resources = {}
    skipped = []
    mounts = mountpoints()

    # Discover every named and anonymous Docker volume
    for v in volumes:
        if v["Driver"] != "local" or v.get("Options"):
            raise RuntimeError(
                "Special volume requires review: " + v["Name"]
            )

        resources[("volume", v["Name"])] = {
            "owners": set(),
            "path": Path(v["Mountpoint"]),
        }

    # Discover container storage mappings
    for c in containers:
        cid = c["Id"]

        for m in c.get("Mounts", []):
            kind = m["Type"]

            if kind == "volume":
                resources[("volume", m["Name"])]["owners"].add(cid)

            elif kind == "bind":
                p = Path(m["Source"]).resolve()

                if any(below(p, e) for e in excluded):
                    skipped.append([names[cid], str(p)])
                    continue

                if not any(
                    p != root and below(p, root)
                    for root in allowed
                ):
                    raise RuntimeError(
                        f"Unapproved bind mount: {p}\n"
                        "Review the allow/exclude configuration."
                    )

                if any(below(e, p) for e in excluded):
                    raise RuntimeError(
                        f"Bind mount contains excluded data: {p}"
                    )

                if not (p.is_dir() or p.is_file()):
                    raise RuntimeError(
                        f"Missing or unsupported source: {p}"
                    )

                item = resources.setdefault(
                    ("bind", str(p)),
                    {"owners": set(), "path": p},
                )

                item["owners"].add(cid)

            elif kind == "tmpfs":
                skipped.append([names[cid], "Temporary filesystem"])

            else:
                raise RuntimeError(
                    f"Unsupported mount type: {kind}"
                )

    # Combine overlapping bind paths
    binds = sorted(
        [k for k in resources if k[0] == "bind"],
        key=lambda k: len(Path(k[1]).parts),
    )

    for parent in binds:
        if parent not in resources:
            continue

        for child in binds:
            if child == parent or child not in resources:
                continue

            if below(Path(child[1]), Path(parent[1])):
                resources[parent]["owners"].update(
                    resources[child]["owners"]
                )
                del resources[child]

    # Reject nested filesystems and estimate backup size
    total = 0
    plan = []

    print("\nDISCOVERED BACKUP DATA\n")

    for key, data in sorted(resources.items()):
        p = data["path"]

        if any(below(m, p) for m in mounts):
            raise RuntimeError(
                f"Additional mounted filesystem detected: {p}"
            )

        size = int(output("du", "-sbx", str(p)).split()[0])
        total += size

        owners = sorted(names[c] for c in data["owners"])

        filename = (
            key[0] + "-" +
            hashlib.sha256(key[1].encode()).hexdigest()[:20] +
            ".tar"
        )

        data["archive"] = filename

        plan.append({
            "type": key[0],
            "source": key[1],
            "archive": filename,
            "containers": owners,
            "estimated_bytes": size,
        })

        print(
            f"{key[0]:7} {key[1]} "
            f"({size / 1024**2:.1f} MB)"
        )

        print("        Containers:", ", ".join(owners) or "Unused")

    print("\nEXCLUDED DATA\n")

    for name, path in skipped:
        print(f"{name}: {path}")

    print(f"\nEstimated total: {total / 1024**2:.1f} MB")

    if total > MAX_BYTES:
        raise RuntimeError("Estimated backup exceeds safety limit.")

    # Planning mode makes no container or repository changes
    if args.plan:
        print("\nPLAN COMPLETE - no containers stopped.")
        return

    # Verify the destination before stopping services
    if not (REPO / "config").is_file():
        raise RuntimeError("Restic repository is unavailable.")

    source = output(
        "findmnt", "-rn", "-M", str(MOUNT),
        "-t", "nfs,nfs4", "-o", "SOURCE"
    )

    if source != CONFIG["nas_source"]:
        raise RuntimeError("Incorrect NAS mount.")

    os.environ["RESTIC_REPOSITORY"] = str(REPO)
    os.environ["RESTIC_PASSWORD_FILE"] = PASSWORD

    run("restic", "snapshots")
    run("docker", "image", "inspect", HELPER)

    if shutil.disk_usage("/var/backups").free < total * 2 + 1024**3:
        raise RuntimeError("Insufficient temporary storage.")

    # Group containers that share persistent resources.
    # This keeps related application data consistent.
    remaining = set(resources)
    groups = []

    while remaining:
        keys = {min(remaining)}

        while True:
            owners = set().union(
                *(resources[k]["owners"] for k in keys)
            )

            related = {
                k for k in remaining
                if resources[k]["owners"] & owners
            }

            if related <= keys:
                break

            keys.update(related)

        groups.append((keys, owners))
        remaining.difference_update(keys)

    STAGE.mkdir(mode=0o700)
    stopped = []

    def stop(cid):
        if cid in running and cid not in stopped:
            stopped.append(cid)
            print("Stopping:", names[cid], flush=True)

            run("docker", "stop", "-t", "60", cid)

            code = output(
                "docker", "inspect",
                "-f", "{{.State.ExitCode}}", cid
            )

            if code == "137":
                raise RuntimeError(
                    names[cid] + " did not stop cleanly."
                )

    def start(cid):
        if cid in stopped:
            print("Restarting:", names[cid], flush=True)
            run("docker", "start", cid)
            stopped.remove(cid)

    try:
        metadata = STAGE / "metadata"
        data_dir = STAGE / "data"

        metadata.mkdir()
        data_dir.mkdir()

        # Capture operating system and package inventory

        (metadata / "installed-packages.txt").write_text(
            output(
                "dpkg-query", "-W",
                "-f=${db:Status-Abbrev}\t${binary:Package}\t${Version}\t${Architecture}\n"
            ) + "\n"
        )

        (metadata / "manual-packages.txt").write_text(
            output("apt-mark", "showmanual") + "\n"
        )

        (metadata / "held-packages.txt").write_text(
            output("apt-mark", "showhold") + "\n"
        )

        (metadata / "os-release.txt").write_text(
            Path("/etc/os-release").read_text()
        )

        (metadata / "architecture.txt").write_text(
            "Native architecture: "
            + output("dpkg", "--print-architecture")
            + "\nForeign architectures:\n"
            + output("dpkg", "--print-foreign-architectures")
            + "\n"
        )

        # Suspend automatic container upgrades
        watchers = {
            c["Id"] for c in containers
            if "watchtower" in c["Config"]["Image"].lower()
        }

        for cid in watchers:
            stop(cid)

        if set(output("docker", "ps", "-aq").split()) != set(ids):
            raise RuntimeError("Container inventory changed. Retry.")

        save_json(metadata / "containers.json", containers)
        save_json(metadata / "volumes.json", volumes)
        save_json(metadata / "backup-plan.json", plan)
        save_json(metadata / "excluded.json", skipped)

        save_json(
            metadata / "networks.json",
            inspect(
                "network",
                output("docker", "network", "ls", "-q").split(),
            ),
        )

        save_json(
            metadata / "images.json",
            inspect(
                "image",
                sorted({c["Image"] for c in containers}),
            ),
        )

        (metadata / "ip-addresses.txt").write_text(
            output("ip", "addr", "show")
        )

        (metadata / "ip-routes.txt").write_text(
            output("ip", "route", "show", "table", "all")
        )

        (metadata / "ip-rules.txt").write_text(
            output("ip", "rule", "show")
        )

        # Back up each related group of applications
        for keys, owners in groups:
            for cid in sorted(owners):
                stop(cid)

            for key in sorted(keys):
                item = resources[key]
                destination = data_dir / item["archive"]

                if key[0] == "volume":
                    with destination.open("wb") as f:
                        subprocess.run(
                            [
                                "docker", "run", "--rm",
                                "--network", "none",
                                "--mount",
                                (
                                    "type=volume,source=" + key[1] +
                                    ",target=/data,readonly"
                                ),
                                HELPER,
                                "tar", "--acls", "--xattrs",
                                "--numeric-owner",
                                "-cpf", "-", "-C", "/data", ".",
                            ],
                            stdout=f,
                            check=True,
                        )
                else:
                    archive(destination, [item["path"]])

            for cid in reversed(sorted(owners)):
                if cid not in watchers:
                    start(cid)

        # Capture host infrastructure configuration
        host_paths = CONFIG["host_paths"]

        archive(
            STAGE / "host.tar",
            [Path(p) for p in host_paths if Path(p).exists()],
        )

        for cid in list(stopped):
            start(cid)

        if set(output("docker", "ps", "-aq").split()) != set(ids):
            raise RuntimeError("Container inventory changed. Retry.")

        print("\nUploading encrypted backup...", flush=True)

        run(
            "restic", "backup", str(STAGE),
            "--host", CONFIG["identity"], "--tag", CONFIG["tag"]
        )

        run("restic", "snapshots", "--tag", CONFIG["tag"])

        print("\nBACKUP COMPLETED SUCCESSFULLY")

    finally:
        failed = []

        for cid in list(reversed(stopped)):
            try:
                start(cid)
            except Exception:
                failed.append(names[cid])

        shutil.rmtree(STAGE)

        if failed:
            raise RuntimeError(
                "Manual restart required: " + ", ".join(failed)
            )


def interrupted(signum, frame):
    raise SystemExit(128 + signum)


signal.signal(signal.SIGTERM, interrupted)
signal.signal(signal.SIGINT, interrupted)

if __name__ == "__main__":
    main()
