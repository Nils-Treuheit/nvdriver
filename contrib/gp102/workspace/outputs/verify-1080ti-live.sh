#!/bin/bash
set -Eeuo pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
here=$(dirname "$(realpath "$0")")
suite=/home/nils/Documents/Codex/2026-12-08/the-2080ti-in-our-system-x20/outputs
dev=/sys/bus/pci/devices/0000:05:00.0
[[ $EUID == 0 && ${SUDO_UID:-} =~ ^[1-9][0-9]*$ ]] || exit 1
expected=$(modinfo -F srcversion "$suite/../work/nvdriver-candidate/kernel-open/nvidia_rs_modeset.ko")
[[ -n $expected && $(< /sys/module/nvidia_rs_modeset/srcversion) == "$expected" ]] || { echo 'STOP: expected supervisor build is not loaded.'; exit 1; }
log=$(mktemp /var/log/1080ti-live.XXXXXXXX)
exec > >(tee -a "$log") 2>&1
echo "Report $log"
boot=$(cat /proc/sys/kernel/random/boot_id)
echo "Boot $boot modeset=$expected"
if [[ ${1:-} == --after-reboot ]]; then
    unit=nvdriver-1080ti.service
    installed=/opt/nvdriver-1080ti/boot
    [[ -s $installed/install-boot-id && $(<"$installed/install-boot-id") != "$boot" ]] ||
        { echo 'STOP: a later boot is required.'; exit 1; }
    systemctl is-enabled --quiet "$unit"
    systemctl is-active --quiet "$unit"
    [[ $(systemctl show -p Result --value "$unit") == success ]]
    journalctl -b -u "$unit" --no-pager -o cat | grep -F "GP102 registered three ports on 0000:05:00.0. Boot $boot"
    (cd "$installed" && sha256sum -c modules.sha256)
    cmp "$installed/modules.sha256" "$suite/gp102-native-training-validated.sha256"
elif (( $# )); then
    exit 2
fi
# A supervisor timeout can latch the driver in EIO even with zero trap bits.
# Reject a prior stalled handshake on this boot as well as fresh flip failures.
check_display_log() {
    local records faults
    records=$(journalctl -k -b --no-pager -o cat --grep='nvidia_rs_(modeset|drm):' || {
        echo 'Unable to read kernel display history' >&2
        return 1
    })
    faults=$(grep -E 'GP102 EVO (update fault|supervisor timeout|unexpected supervisor state|exception pending|channel=|base stalled|core stalled|disable stalled)|GP102 DP training failed|GP102 head [0-9]+ (Base notifier timeout|refresh failed)|GP102 Core (allocation|setup) failed|nvidia_rs_drm: head [0-9]+ flip commit failed' <<<"$records" || true)
    if [[ -n $faults ]]; then
        echo 'STOP: a GP102 fault was recorded this boot. Check the first failure before retrying.'
        head -12 <<<"$faults"
        return 1
    fi
    if [[ -n ${cursor:-} ]]; then
        records=$(journalctl -k -b --after-cursor="$cursor" --no-pager -o cat)
        if grep -E 'nvidia_rs_drm: .*flip commit failed|GP102 imported framebuffer copy failed' <<<"$records"; then
            echo 'STOP: display commit failed during the workload.'
            return 1
        fi
    fi
}
cursor=$(journalctl -k -b -n 1 --show-cursor --no-pager | sed -n 's/^-- cursor: //p')
[[ -n $cursor ]] || { echo 'Missing kernel journal cursor'; exit 1; }
snapshot() {
    local p state enabled bytes evo moving
    active=()
    for p in "$dev"/drm/card[0-9]*/card*-DP-*; do
        state=$(<"$p/status")
        enabled=$(<"$p/enabled")
        bytes=$(wc -c <"$p/edid")
        echo "${p##*/} $state $enabled EDID=$bytes"
        if [[ $state == connected && $enabled == enabled && $bytes -ge 128 ]]; then
            active+=("${p##*/}:$(sha256sum < "$p/edid" | cut -d" " -f1)")
        fi
    done
    evo=$("$here/read-1080ti-evo")
    echo "$evo"
    check_display_log
    moving=$(awk '/^head[0-9]+ raster=moving / {n++} END {print n+0}' <<<"$evo")
    if ((moving < ${#active[@]})); then
        echo 'STOP: fewer moving rasters than enabled connectors.'
        exit 1
    fi
    [[ $evo == "GP102 errors=00000000 supervisor=00000000"* ]] || {
        echo 'STOP: EVO reports a fault or pending supervisor request.'
        exit 1
    }
}
bash "$suite/start-1080ti-gp102-display-test.sh" --check-live
snapshot
before="${active[*]}"
[[ -n $before ]] || { echo 'No enabled 1080 Ti display with EDID.'; exit 1; }
bash "$here/check-1080ti-inference.sh" native
snapshot
[[ $before == "${active[*]}" ]] || { echo 'Display set changed during native CUDA.'; exit 1; }
bash "$here/check-1080ti-inference.sh" practical
snapshot
[[ $before == "${active[*]}" ]] || { echo 'Display set changed during inference.'; exit 1; }
echo "Enabled before and after inference: $before"
echo "Confirm visible moving images on each monitor separately. Report $log"
if (( ${#active[@]} != 3 )); then
    echo 'Three simultaneous outputs still unverified.'
    exit 3
fi
