"""Check the real GP102 only. Exit 2 for missing live telemetry."""
import csv
import errno
from pathlib import Path
import subprocess

SMI = Path(__file__).resolve().parents[2] / "nvidia-smi-1080ti"
FIELDS = ("pci.bus_id,power.min_limit,power.default_limit,power.max_limit,"
          "clock.profile,pstate,power.limit,power.draw,"
          "clocks.gr,clocks.sm,clocks.mem,utilization.gpu,utilization.memory")


CHANNELS = {"utilization.gpu": "gpu_busy_pct", "utilization.memory": "mem_busy_pct"}


def activity(missing):
    device = Path("/sys/bus/pci/devices/0000:05:00.0")
    board = next((hw for hw in device.glob("hwmon/hwmon*")
                  if (hw / "name").read_text().strip() == "gp102board"), None)
    values = {}
    for field, attr in CHANNELS.items():
        try:
            raw = (board / attr).read_text().strip() if board else None
        except OSError as exc:
            if exc.errno not in (errno.ENOENT, errno.ENODATA, errno.EAGAIN):
                raise
            raw = None
        if raw is None:
            missing.add(attr)
        elif not raw.isdecimal() or int(raw) > 100:
            raise SystemExit(f"FAIL invalid {attr} {raw}")
        else:
            values[field] = int(raw)
    return values


def check_activity(field, value, before, after, missing):
    if value in (None, "", "[N/A]", "N/A"):
        missing.add(field)
        return
    if isinstance(value, str) and not value.isdecimal():
        raise SystemExit(f"FAIL invalid {field} {value}")
    if not 0 <= float(value) <= 100 or not float(value).is_integer():
        raise SystemExit(f"FAIL invalid {field} {value}")
    if field in before and before[field] == after.get(field) and int(value) != before[field]:
        raise SystemExit(f"FAIL {field} {value} disagrees with hwmon {before[field]}")


def main():
    missing = set()
    before = activity(missing)
    result = subprocess.check_output(
        [SMI, "--query-gpu=" + FIELDS, "--format=csv,noheader,nounits"],
        text=True, timeout=5)
    after = activity(missing)
    row, = csv.reader(result.splitlines(), skipinitialspace=True)
    print(result.strip())
    bus, low, default, high, profile, state, cap, draw, *unknown, gpu, memory = row
    for field, value in zip(CHANNELS, (gpu, memory)):
        check_activity(field, value, before, after, missing)
    if bus != "00000000:05:00.0" or tuple(map(float, (low, default, high))) != (125, 250, 300):
        raise SystemExit("FAIL unexpected board or firmware limits")
    states = {"P0", "P2", "P5", "P8"}
    before = activity(missing)
    table = subprocess.check_output([SMI], text=True, timeout=5)
    after = activity(missing)
    if "Usage/Def" not in table or "250W" not in table:
        raise SystemExit("FAIL table must label the firmware default")
    if profile in states:
        print("Matched clock requests", profile)
    na = {"[N/A]", "N/A"}
    if len(unknown) != 3 or any(v not in na for v in unknown):
        raise SystemExit("FAIL unsupported GP102 clocks must be N/A")
    usage, = (line for line in table.splitlines() if "MiB" in line and "/" in line.split("|")[2])
    token = usage.split("|")[3].split()[0]
    if token not in na and not token.endswith("%"):
        raise SystemExit(f"FAIL missing GPU-Util percent unit {token}")
    check_activity("utilization.gpu", token.removesuffix("%"), before, after, missing)
    missing.update(FIELDS.split(",")[8:11])
    for field, value, valid in (
        ("pstate", state, lambda v: v in states),
        ("power.limit", cap, lambda v: 125 <= float(v) <= 300),
        ("power.draw", draw, lambda v: 0 < float(v) < 500),
    ):
        if value in na:
            missing.add(field)
        elif not valid(value):
            raise SystemExit(f"FAIL invalid {field} {value}")
    if missing:
        print("INCOMPLETE unavailable", ", ".join(sorted(missing)))
        return 2
    print("PASS GP102 live fields present and within bounds")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
