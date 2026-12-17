#!/bin/bash
set -Eeuo pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
cd /opt/nvdriver-1080ti/boot
boot=$(cat /proc/sys/kernel/random/boot_id)
log=$(mktemp "/var/log/nvdriver-1080ti-boot.$boot.XXXXXX.log")
echo "GP102 startup log $log"
exec > >(tee -a "$log") 2>&1
echo "$(date -Is) kernel $(uname -r) boot $boot"
marker=$PWD/insertion-pending
[[ ! -e $marker ]] || { echo "Previous startup incomplete. Automatic load skipped."; exit 1; }
bdf=0000:05:00.0
dev=/sys/bus/pci/devices/$bdf
stop() { echo "GP102 startup skipped: $*" >&2; exit 1; }
[[ $(uname -r) == 6.8.0-149-generic ]] || stop "kernel mismatch"
sha256sum -c modules.sha256 || stop "module hash mismatch"
for module in nvidia_rs nvidia_rs_modeset nvidia_rs_drm; do
    [[ ! -d /sys/module/$module ]] || stop "$module already loaded"
    [[ $(modinfo -F name "./$module.ko") == "$module" ]] || stop "unexpected module"
    [[ $(modinfo -F vermagic "./$module.ko") == "$(uname -r) "* ]] || stop "module kernel mismatch"
done
for attempt in {1..50}; do
    if [[ -d $dev && $(readlink /sys/bus/pci/devices/0000:0c:00.0/driver || true) == */amdgpu ]]; then break; fi
    sleep 0.2
done
[[ -d $dev ]] || stop "1080 Ti absent from PCI bus"
[[ $(readlink /sys/bus/pci/devices/0000:0c:00.0/driver) == */amdgpu ]] || stop "AMD fallback absent"
[[ $(<"$dev/vendor") == 0x10de && $(<"$dev/device") == 0x1b06 &&
   $(<"$dev/subsystem_vendor") == 0x1458 && $(<"$dev/subsystem_device") == 0x374c ]] || stop "unexpected board"
[[ ! -L $dev/driver && ( $(<"$dev/driver_override") == '(null)' || -z $(<"$dev/driver_override") ) ]] || stop "device already claimed"
health() { (( ($(</proc/sys/kernel/tainted) & 128) == 0 )) || stop "kernel oops reported"; }
health
read -r uid gid < probe-user
[[ $uid =~ ^[1-9][0-9]*$ && $gid =~ ^[1-9][0-9]*$ ]] || stop "invalid probe identity"
echo 'ee37e9094bf3942b182d8ac4dafb4f646e8752779356b9879706204e11d63c27  check-1080ti-cuda.sh' | sha256sum -c -
probe() {
    echo "GP102 isolated CUDA initialization $1"
    SUDO_UID="$uid" SUDO_GID="$gid" /bin/bash ./check-1080ti-cuda.sh || stop "CUDA failed at $1"
    health
}
[[ $(modinfo -F parm ./nvidia_rs.ko) == *gp102_boot_handoff:* ]] || stop "core lacks console handoff"
case $(cat "$dev/boot_vga") in
    1) handoff=Y ;;
    0) handoff=N ;;
    *) stop "boot VGA status unavailable" ;;
esac
echo "GP102 boot VGA handoff $handoff"
echo "$boot" > "$marker"
sync -f "$marker"
echo "Loading GP102 core on $bdf"
timeout -k 2 30 insmod ./nvidia_rs.ko pci_target="$bdf" driver_version=580.178.04 runtime_engines=1 enable_resizable_bar=0 gp102_boot_handoff="$handoff"
health
[[ $(readlink "$dev/driver") == */nvidia_rs && $(</sys/module/nvidia_rs/parameters/pci_target) == "$bdf" ]] || stop "target mismatch"
[[ $(</sys/module/nvidia_rs/parameters/gp102_boot_handoff) == "$handoff" ]] || stop "handoff option mismatch"
for attempt in {1..50}; do
    if [[ -c /dev/nvidia-rs-rmapi-ctl && -c /dev/nvidia-rs-rmapi-gpu0 && -c /dev/nvidia-rs-uvm ]]; then break; fi
    sleep 0.1
done
probe core-1
probe core-2
echo "Loading modeset"
timeout -k 2 20 insmod ./nvidia_rs_modeset.ko virtual_display=0
health
probe modeset
echo "Loading DRM"
timeout -k 2 20 insmod ./nvidia_rs_drm.ko target_gpu_id=1280 modeset=1 fbdev=0
health
[[ $(</sys/module/nvidia_rs_drm/parameters/target_gpu_id) == 1280 ]] || stop "DRM target mismatch"
probe drm
shopt -s nullglob
ports=("$dev"/drm/card[0-9]*/card*-DP-*)
echo "Registered ${#ports[@]} DisplayPort connectors"
(( ${#ports[@]} == 3 )) || stop "expected three DisplayPort connectors"
echo "GP102 registered three ports on $bdf. Boot $(cat /proc/sys/kernel/random/boot_id)"
for port in "${ports[@]}"; do
    echo "${port##*/} $(cat "$port/status")"
done
health
unlink "$marker"
echo "Driver startup completed. Check visible output after login."
