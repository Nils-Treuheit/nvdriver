#!/bin/bash
# Stage GP102 modules for the next boot. Never change live devices.
set -Eeuo pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
pkg=$(dirname "$(realpath "$0")")
dest=/opt/nvdriver-1080ti/boot
unit=nvdriver-1080ti.service
stop() { echo "STOP: $*" >&2; exit 1; }
[[ $(uname -r) == 6.8.0-149-generic ]] || stop "kernel changed"
[[ ! -e $dest/insertion-pending && ! -e /etc/nvdriver-1080ti.disabled ]] || stop "boot guard active"
cmp "$dest/$unit" "/etc/systemd/system/$unit"
verify() (
    cd "$1"
    sha256sum -c "$pkg/$2"
    sha256sum -c modules.sha256
    for m in nvidia_rs nvidia_rs_modeset nvidia_rs_drm; do
        [[ $(modinfo -F name "./$m.ko") == "$m" && $(modinfo -F vermagic "./$m.ko") == "$(uname -r) "* ]] || stop "invalid $m"
    done
    [[ $(modinfo -F parm ./nvidia_rs.ko) == *gp102_boot_handoff:* ]] || stop "missing handoff"
)
verify "$dest" previous.sha256
verify "$pkg" repair.sha256
if [[ ${1:-} == --check ]]; then echo "Package checks passed. No installation."; exit 0; fi
[[ $# == 0 && $EUID == 0 ]] || stop "install requires root"
systemctl is-enabled "$unit"
[[ $(systemctl show -p SubState --value "$unit") == exited ]] || stop "expected completed boot service"
backup=$(mktemp -d "$dest/pre-gp102-hwmon.XXXXXXXX")
files=(nvidia_rs.ko nvidia_rs_modeset.ko nvidia_rs_drm.ko modules.sha256)
for f in "${files[@]}"; do cp -p "$dest/$f" "$backup/"; done
(cd "$backup"; sha256sum -c modules.sha256)
echo "Backup: $backup"
stage=$(mktemp -d "$dest/staging.XXXXXXXX")
for f in "${files[@]}"; do install -m 0644 "$pkg/$f" "$stage/$f"; done
(cd "$stage"; cmp modules.sha256 "$pkg/modules.sha256"; sha256sum -c modules.sha256)
rollback() {
    trap - ERR
    echo "Installation failed. Restoring previous module files." >&2
    for f in "${files[@]}"; do cp -p "$backup/$f" "$dest/$f"; done
    verify "$dest" previous.sha256
    exit 1
}
trap rollback ERR
for f in "${files[@]}"; do mv -T "$stage/$f" "$dest/$f"; done
verify "$dest" repair.sha256
sync -f "$dest"
trap - ERR
rmdir "$stage"
echo "Installed for next boot only. No driver started or stopped."
