#!/usr/bin/env python3
"""Live acceptance check for the isolated GP102 nvidia-smi wrapper.

Run from the repository root as the normal user:
    python3 outputs/tests/telemetry/check_live.py
This intentionally calls the real wrapper and requires the isolated GP102 host.
"""
import csv
import re
import subprocess
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WRAPPER = ROOT / "nvidia-smi-1080ti"
HEADER = "| NVDriver SMI (1080Ti/CUDA Stack: 12.6)  | Driver: 580.178.04     | Supported CUDA: 12.8 |"
BDF = "00000000:05:00.0"
COLUMNS = [
    "index", "name", "memory.used", "memory.free", "memory.total",
    "temperature.gpu", "power.draw", "fan.speed", "utilization.gpu",
]


def fail(message):
    raise SystemExit(f"FAIL: {message}")


def main():
    if WRAPPER.name != "nvidia-smi-1080ti" or not WRAPPER.is_file():
        fail(f"wrapper missing: {WRAPPER}")
    start = time.monotonic()
    result = subprocess.run(
        [str(WRAPPER)], text=True, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, timeout=30, check=False,
    )
    elapsed = time.monotonic() - start
    if result.returncode:
        fail(f"wrapper exited {result.returncode}: {result.stderr.strip()}")
    lines = result.stdout.splitlines()
    if not any(line.strip() == HEADER for line in lines):
        fail("exact requested SMI header not found")
    if not any(BDF in line for line in lines):
        fail(f"PCI bus address {BDF} not found")

    start = time.monotonic()
    result = subprocess.run([str(WRAPPER), "--query-gpu=" + ",".join(COLUMNS),
                             "--format=csv,noheader,nounits"],
                            text=True, capture_output=True, timeout=10)
    elapsed = time.monotonic() - start
    if result.returncode or len(result.stdout.splitlines()) != 1:
        fail(result.stderr or result.stdout or "expected one GPU")
    row_line = result.stdout.strip()
    print(row_line)
    try:
        row = next(csv.reader([row_line], skipinitialspace=True))
    except csv.Error as exc:
        fail(f"invalid GPU CSV: {exc}")
    if len(row) != len(COLUMNS):
        fail(f"expected {len(COLUMNS)} values, got {len(row)}")
    data = dict(zip(COLUMNS, (value.strip() for value in row)))
    if data["index"] != "0":
        fail(f"expected isolated GPU index 0, got {data['index']!r}")
    if "1080 Ti" not in data["name"]:
        fail(f"unexpected GPU name: {data['name']!r}")

    def number(key, low, high):
        value = data[key]
        if value in ("", "[N/A]", "N/A"):
            print(f"MISSING {key}: {value or '(empty)'}")
            return None
        match = re.fullmatch(r"\s*([0-9]+(?:\.[0-9]+)?)\s*(?:MiB|MB|W|%)?\s*", value)
        if not match:
            fail(f"{key} is not a numeric telemetry value: {value!r}")
        parsed = float(match.group(1))
        if not low <= parsed <= high:
            fail(f"{key}={parsed} outside sane range [{low}, {high}]")
        return parsed

    used = number("memory.used", 0, 20000)
    free = number("memory.free", 0, 20000)
    total = number("memory.total", 1000, 20000)
    number("temperature.gpu", 0, 120)
    number("power.draw", 0, 500)
    number("fan.speed", 0, 100)
    number("utilization.gpu", 0, 100)
    if used is not None and total is not None and used > total:
        fail("memory.used exceeds memory.total")
    if free is not None and total is not None and free > total:
        fail("memory.free exceeds memory.total")
    if used is not None and free is not None and total is not None and used + free > total + 128:
        fail("memory.used + memory.free exceeds memory.total beyond reservation tolerance")
    print(f"GP102 CSV bounds checked; sample completed in {elapsed:.3f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
