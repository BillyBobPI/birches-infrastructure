#!/bin/bash

set -Eeuo pipefail
umask 077

STAGE="$1"
SERVICE="$2"
CONFIG="$3"
LOCK="$4"
BACKUP_STAGE="$5"

TIMERS=(
    "$SERVICE.timer"
    "$SERVICE-maintenance.timer"
)

SERVICES=(
    "$SERVICE.service"
    "$SERVICE-maintenance.service"
)

# Prevent concurrent backup operations
exec 9>"$LOCK"
flock -n 9 || {
    echo "ERROR: Backup lock is already held."
    exit 1
}

# Verify services are inactive
for unit in "${SERVICES[@]}"; do
    if [[ "$(systemctl show "$unit" \
        -p ActiveState --value)" != "inactive" ]]; then
        echo "ERROR: $unit is not inactive."
        exit 1
    fi
done

# Check for abandoned staging data
if [[ -e "$BACKUP_STAGE" ]]; then
    echo "ERROR: Backup staging directory already exists."
    exit 1
fi

# Ensure failed deployments leave timers disabled
cleanup() {
    local rc=$?

    if [[ "$rc" != 0 ]]; then
        systemctl disable --now "${TIMERS[@]}" || true
        echo "DEPLOYMENT FAILED - inspect and roll back."
    fi

    exit "$rc"
}

trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

# Suspend scheduled backups
systemctl disable --now "${TIMERS[@]}"

# Create the protected configuration directory
install -d -o root -g root -m 0700 \
    "$(dirname "$CONFIG")"

# Install JSON configuration
install -o root -g root -m 0600 \
    "$STAGE/config.json" "$CONFIG"

# Install the production scripts
install -o root -g root -m 0750 \
    "$STAGE/backup.py" \
    "/usr/local/sbin/$SERVICE.py"

install -o root -g root -m 0750 \
    "$STAGE/maintenance.py" \
    "/usr/local/sbin/$SERVICE-maintenance.py"

install -o root -g root -m 0750 \
    "$STAGE/status.py" \
    "/usr/local/sbin/$SERVICE-status.py"

# Install systemd services and timers
for unit in "${SERVICES[@]}" "${TIMERS[@]}"; do
    install -o root -g root -m 0644 \
        "$STAGE/$unit" \
        "/etc/systemd/system/$unit"
done

# Install monitoring drop-ins
for unit in "${SERVICES[@]}"; do
    install -d -o root -g root -m 0755 \
        "/etc/systemd/system/$unit.d"

    install -o root -g root -m 0644 \
        "$STAGE/$unit.d/backup-status.conf" \
        "/etc/systemd/system/$unit.d/backup-status.conf"
done

# Validate the systemd units
systemd-analyze verify \
    "/etc/systemd/system/$SERVICE.service" \
    "/etc/systemd/system/$SERVICE.timer" \
    "/etc/systemd/system/$SERVICE-maintenance.service" \
    "/etc/systemd/system/$SERVICE-maintenance.timer"

# Reload the configuration
systemctl daemon-reload

# Restore the scheduled backup operation
systemctl enable --now "${TIMERS[@]}"

echo "BACKUP DEPLOYMENT COMPLETE"
