"""Supervise real GP102 tests outside each private, single-device namespace."""
import argparse
import datetime
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
DEV = Path('/sys/bus/pci/devices/0000:05:00.0')


def temperature():
    if ((DEV/'driver').resolve().name != 'nvidia_rs' or
            (DEV/'vendor').read_text().strip() != '0x10de' or
            (DEV/'device').read_text().strip() != '0x1b06'):
        raise RuntimeError('Expected GTX 1080 Ti on nvidia_rs')
    sensors = [d for d in DEV.glob('hwmon/hwmon*') if (d/'name').read_text().strip() == 'nvdriver']
    if len(sensors) != 1:
        raise RuntimeError('Expected one nvdriver temperature sensor')
    reading = subprocess.check_output(['/usr/bin/cat', sensors[0]/'temp1_input'], timeout=3)
    temp = int(reading) / 1000
    if not 0 < temp < 83:
        raise RuntimeError(f'GP102 temperature {temp:g} C outside test range')
    return temp


def stop_child(proc):
    # The launcher starts its own session. Signal only that worker group.
    for sig in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(proc.pid, sig)
        except ProcessLookupError:
            proc.wait(timeout=5)
            return
        until = time.monotonic() + 5
        while time.monotonic() < until:
            proc.poll()
            try:
                os.killpg(proc.pid, 0)
            except ProcessLookupError:
                proc.wait(timeout=5)
                return
            time.sleep(.1)
    raise RuntimeError('Worker group did not stop. Do not start another run.')


def run(label, command, limit):
    start = time.monotonic()
    peak = temperature()
    print(f'\n{datetime.datetime.now():%T} START {label}  {peak:g} C', flush=True)
    proc = subprocess.Popen(command, start_new_session=True)
    try:
        while proc.poll() is None:
            if time.monotonic() - start > limit:
                raise RuntimeError(f'Timeout after {limit}s')
            try:
                proc.wait(timeout=1)
            except subprocess.TimeoutExpired:
                peak = max(peak, temperature())
        if proc.returncode:
            raise RuntimeError(f'{label} exited {proc.returncode}')
        peak = max(peak, temperature())
        print(f'{datetime.datetime.now():%T} PASS {label}  elapsed={time.monotonic()-start:.1f}s '
              f'peak_sample={peak:g} C', flush=True)
    finally:
        if proc.poll() is None:
            stop_child(proc)


def main():
    parser = argparse.ArgumentParser(prog='gp102 stress', description=__doc__)
    parser.add_argument('--seconds', type=int, default=30, help='per sustained phase, 5 to 600')
    parser.add_argument('--parallel', type=int, choices=range(1, 5), default=2,
                        help='native streams and batch multiplier')
    parser.add_argument('--stack', choices=['both','128','126'], default='both')
    args = parser.parse_args()
    if not 5 <= args.seconds <= 600 or not os.getuid():
        parser.error('Use 5..600 seconds as your normal user')
    isolate = ROOT/'isolate'
    duration = [str(args.seconds), str(args.parallel)]
    print('GTX 1080 Ti 0000:05:00.0 only. Monitor in another terminal with gp102 smi -l 1')
    print('Native CUDA 12.8 and/or 12.6. PyTorch + Transformers use cu126 only.')
    for stack in ('128', '126'):
        if args.stack not in ('both', stack):
            continue
        if not os.access(ROOT/'bin'/('load'+stack), os.X_OK):
            raise RuntimeError('Missing load binary. Run tools/build-load.sh in gp102-stack')
        baseline = (ROOT.parent/'outputs/gp102-legacy') if stack == '128' else isolate
        run(stack+' native correctness', [baseline, 'native'], 120)
        run(stack+' cuBLAS and cuDNN load', [isolate, 'load'+stack, *duration], 180+4*args.seconds)
    if args.stack != '128':
        for mode in ('practical','attention','adapters','lfm'):
            run('cu126 '+mode, [isolate, 'load-'+mode, *duration], 300+3*args.seconds)
    print('PASS all requested GP102 workloads. This does not certify utilization or wattage.')


if __name__ == '__main__':
    def interrupt(*_):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, interrupt)
    signal.signal(signal.SIGHUP, interrupt)
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(130)
    except (RuntimeError, ValueError, OSError, subprocess.SubprocessError) as error:
        sys.exit(f'STOP {error}')
