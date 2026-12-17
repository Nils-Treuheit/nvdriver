"""Run as the desktop user with Xorg on the isolated 1080 Ti."""
import csv
import errno
from pathlib import Path
import re
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
from check_policy import activity, check_activity

root = Path(__file__).resolve().parents[2]
smi = root / 'nvidia-smi-1080ti'
sys.path.insert(0, str(Path.home()/'envitop'))
from envitop.collectors.gpu import _SmiSource


def run(*args):
    return subprocess.check_output([smi, *args], timeout=6, text=True)


def native_objects(pid):
    objects = {}
    for fd in Path('/proc',pid,'fd').iterdir():
        try:
            if not re.fullmatch('/dev/dri/(?:card|renderD)[0-9]+', str(fd.readlink())):
                continue
            if not (Path('/sys/bus/pci/devices/0000:05:00.0/drm') / fd.readlink().name).exists():
                continue
            info = Path('/proc',pid,'fdinfo',fd.name).read_text()
        except FileNotFoundError:
            continue
        for key, n in re.findall(r'^nvrs-vram-object:\s+(\d+) (\d+)$',info,re.M):
            objects[key] = int(n)
    assert objects, "No native Xorg VRAM objects"
    return objects


def check_hwmon(hw):
    temp_mc = int((hw / "temp1_input").read_text())
    assert 1000 <= temp_mc <= 125000, f"Unexpected GP102 temperature {temp_mc} m°C"
    for channel in ("gpu_util_pct", "mem_util_pct", "gpc_clock_mhz", "mem_clock_mhz"):
        try:
            value = (hw / channel).read_text().strip()
        except OSError as exc:
            if exc.errno != errno.ENODATA:
                raise
        else:
            raise AssertionError(f"Expected ENODATA for {channel}, got {value!r}")


device = Path("/sys/bus/pci/devices/0000:05:00.0")
hwmon, = (hw for hw in device.glob("hwmon/hwmon*")
          if (hw / "name").read_text().strip() == "nvdriver")
check_hwmon(hwmon)
source = _SmiSource(str(smi))
assert source._gp102
missing = set()
na = ("[N/A]", "N/A")
for _ in range(3):
    before = activity(missing)
    start = time.monotonic()
    row, = csv.DictReader(run('--stats').splitlines(), skipinitialspace=True)
    elapsed = time.monotonic()-start
    after = activity(missing)
    print(row, round(elapsed, 3))
    assert row['pci.bus_id'] == '00000000:05:00.0' and elapsed < 1
    rpm = float(row['fan.rpm [RPM]'].split()[0])
    pct = float(row["fan.speed [%]"].split()[0])
    assert 0 <= pct <= 100
    fields = {k.split()[0]: v.split()[0] for k, v in row.items()}
    check_activity("utilization.gpu", fields.get("utilization.gpu"), before, after, missing)
    if "utilization.memory" in fields:
        check_activity("utilization.memory", fields["utilization.memory"], before, after, missing)
    for name in ("pstate", "power.limit"):
        value = fields[name]
        if value in na:
            missing.add(name)
        elif name == "pstate":
            assert value in ("P0", "P2", "P5", "P8")
        else:
            assert 125 <= float(value) <= 300
    raw = row['power.draw [W]'].split()[0]
    if raw in ('[N/A]', 'N/A'):
        missing.add("power.draw")
    else:
        assert 0 < float(raw) < 500
    assert 0 <= rpm < 10000
    time.sleep(1-elapsed)
before = activity(missing)
state = source.sample()
after_activity = activity(missing)
assert state.available, state.error
gpu, = state.gpus
assert '1080 Ti' in gpu.name and gpu.fan_rpm is not None
assert abs(gpu.fan_rpm-rpm) <= max(100, rpm * .2)
assert gpu.fan_pct is not None and abs(gpu.fan_pct-pct) <= 10
if rpm == 0 or pct == 0:
    after, = csv.DictReader(run("--stats").splitlines(), skipinitialspace=True)
    if rpm == 0 and float(after["fan.rpm [RPM]"].split()[0]) == 0:
        assert gpu.fan_rpm == 0
    if pct == 0 and float(after["fan.speed [%]"].split()[0]) == 0:
        assert gpu.fan_pct == 0
assert gpu.clock_sm is None and gpu.clock_mem is None
check_activity("utilization.gpu", gpu.util, before, after_activity, missing)
check_activity("utilization.memory", gpu.mem_util, before, after_activity, missing)
check_hwmon(hwmon)
missing.update(("clocks.sm", "clocks.mem"))
if not gpu.pstate:
    missing.add("pstate")
else:
    assert gpu.pstate in ("P0", "P2", "P5", "P8")
if gpu.power_limit_w is None:
    missing.add("power.limit")
else:
    assert 125 <= gpu.power_limit_w <= 300
if gpu.power_w is None:
    missing.add("power.draw")
else:
    assert 0 < gpu.power_w < 500

pattern = r'(\d+)\s+G\s+(?:\S+/)?Xorg\s+(\d+)MiB'
pid = re.search(pattern, run()).group(1)
assert Path('/proc', pid, 'comm').read_text().strip() == 'Xorg'
for _ in range(3):
    before = native_objects(pid)
    table = run()
    processes = source._processes({}, state.gpus)
    if before != native_objects(pid):
        continue
    size = sum(before.values()) // 2**20
    print(table)
    assert size > 0 and (pid, str(size)) in re.findall(pattern, table)
    assert processes and any(p.pid == int(pid) and p.vram == size * 2**20
                             for p in processes)
    print("PASS GP102 fan and Xorg VRAM agreement")
    break
else:
    missing.add("stable Xorg VRAM sample")
if missing:
    print("INCOMPLETE unavailable", ", ".join(sorted(missing)))
    raise SystemExit(2)
print("PASS GP102 power and state available")
