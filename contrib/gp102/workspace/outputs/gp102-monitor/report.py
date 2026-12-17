"""Combine the isolated R580 query with Linux GP102 connector and sensor state."""
import csv
from pathlib import Path
import re
import signal
import subprocess
import sys

DEV = Path('/sys/bus/pci/devices/0000:05:00.0')
HELPER = Path(__file__).with_name('isolate')
NA = '[N/A]'


def read(path):
    try:
        return path.read_text().strip()
    except OSError:
        return None


def sample():
    ports = list((DEV / 'drm').glob('card*/card*-DP-*'))
    state = [read(port / 'enabled') for port in ports]
    active = 'Enabled' if 'enabled' in state else (
        'Disabled' if state and all(x == 'disabled' for x in state) else NA)
    # R580 receives fallback clocks and a binary busy estimate from the
    # GP102 park loop. Never expose them as measured clocks or duty cycles.
    fields = dict.fromkeys((
        'utilization.gpu', 'utilization.memory', 'fan.speed', 'fan.rpm',
        'temperature.gpu', 'clock.profile', 'pstate', 'power.draw',
        'power.draw.average', 'power.draw.instant', 'power.limit',
        'power.default_limit', 'power.min_limit', 'power.max_limit',
        'enforced.power.limit', 'power.enforced_limit',
    ), NA)
    for name in ('gr', 'graphics', 'sm', 'memory', 'mem', 'video'):
        fields['clocks.' + name] = fields['clocks.current.' + name] = NA
    fields['display_active'] = active
    for hw in (DEV / 'hwmon').glob('hwmon*'):
        name = read(hw / 'name')
        if name == 'nvdriver':
            temp = read(hw / 'temp1_input')
            if temp and temp.isdigit() and 1000 <= int(temp) <= 125000:
                fields['temperature.gpu'] = str(int(temp) // 1000)
        if name == 'gp102board':
            for domain, attr in (('gpu', 'gpu_busy_pct'), ('memory', 'mem_busy_pct')):
                busy = read(hw / attr)
                if busy and busy.isdigit() and int(busy) <= 100:
                    fields['utilization.' + domain] = busy
            profile = read(hw / 'clock_profile')
            if profile in ('0','2','5','8'):
                fields['clock.profile'] = 'P' + profile
            for which in ('min','default','max'):
                uw = read(hw / f'board_{which}_uw')
                if uw and uw.isdigit() and int(uw) > 0:
                    fields[f'power.{which}_limit'] = f'{int(uw)/1e6:.2f}'
            duty = read(hw / 'fan_duty_percent')
            if duty and duty.isdigit() and int(duty) <= 100:
                fields['fan.speed'] = duty
            speed = read(hw / 'fan1_input')
            if speed and speed.isdigit():
                fields['fan.rpm'] = speed
        if name not in ('nvdriver', 'gp102board'):
            continue
        for key in ('power1_input', 'power1_average'):
            value = read(hw / key)
            if value and value.isdigit() and int(value) > 0:
                fields['power.draw'] = f'{int(value)/1e6:.2f}'
                break
    return fields


def table(line, fields):
    if 'NVIDIA-SMI 580.178.04' in line and 'Driver Version: 580.178.04' in line:
        # Native CUDA 12.8 passed separately from the pinned PyTorch stack.
        # --raw retains the R580 API version.
        return "| NVDriver SMI (1080Ti/CUDA Stack: 12.6)  | Driver: 580.178.04     | Supported CUDA: 12.8 |\n"
    if '00000000:05:00.0' in line:
        disp = {'Enabled':'On', 'Disabled':'Off'}.get(fields['display_active'], 'N/A')
        return re.sub(r'(?<=05:00\.0 )(Off| On|N/A)(?= )',disp.rjust(3),line)
    if 'Pwr:Usage/Cap' in line:
        line = line.replace('Perf ', 'Prof ').replace('Pwr:Usage/Cap', 'Pwr:Usage/Def')
    if line.count('|') == 4 and 'MiB' in line.split('|')[2] and '/' in line.split('|')[2]:
        def watts(k):
            return 'N/A' if fields.get(k, NA) == NA else f'{float(fields[k]):.0f}W'
        fan = fields['fan.speed']
        temp = fields['temperature.gpu']
        profile = fields.get('clock.profile', NA)
        first = (f"{fan+'%' if fan != NA else 'N/A':>4} {temp+'C' if temp != NA else 'N/A':>5} "
                 f"{profile if profile != NA else 'N/A':>5}"
                 f"{watts('power.draw'):>15} / {watts('power.default_limit'):>5}")
        parts = line.split('|')
        parts[1] = first.ljust(41)
        busy = fields['utilization.gpu']
        label = 'N/A' if busy == NA else busy + '%'
        parts[3] = re.sub(r'^ *(?:[0-9]+%|N/A)', lambda m: label.rjust(len(m[0])), parts[3])
        line = '|'.join(parts)
    return line


def native_vram(path, nodes):
    # Unique native GEM allocations across duplicate descriptors and handles.
    # No BAR addresses, PRIME imports or process virtual sizes are counted.
    objects = {}
    seen = False
    try:
        for fd in (path / 'fd').iterdir():
            try:
                if str(fd.readlink()) not in nodes:
                    continue
                info = (path / 'fdinfo' / fd.name).read_text()
            except FileNotFoundError:
                continue
            if not re.search(r'^drm-pdev:\s+0000:05:00\.0$', info, re.M):
                continue
            seen = True
            for key, size in re.findall(r'^nvrs-vram-object:\s+(\d+) (\d+)$', info, re.M):
                objects[key] = int(size)
    except OSError:
        return None
    return sum(objects.values()) if seen else None


def graphics_clients():
    """Only user-visible clients mapping a DRM node on this PCI function."""
    nodes = ['/dev/dri/' + p.name for p in (DEV / 'drm').glob('*')
             if re.fullmatch(r'(?:card|renderD)\d+', p.name)]
    if not nodes:
        return {}
    try:
        result = subprocess.run(['/usr/bin/fuser', *nodes], capture_output=True,
                                text=True, timeout=1)
    except (OSError, subprocess.TimeoutExpired):
        return {}
    clients = {}
    for value in set(result.stdout.split()):
        if not value.isdecimal():
            continue
        path = Path('/proc') / value
        try:
            with (path / 'maps').open(errors='replace') as maps:
                size = native_vram(path, nodes)
                if not size and not any(line.rstrip().endswith(tuple(' ' + n for n in nodes))
                                        for line in maps):
                    continue
            name = (path / 'comm').read_text(errors='replace').strip()
        except OSError:
            continue
        clients[int(value)] = (re.sub('[^ -~]', '?', name)[:32], size)
    return clients


def client_rows(lines, pmon):
    """Merge a single snapshot. Preserve NVML's memory records for compute."""
    lines = list(lines)
    clients = graphics_clients()
    if pmon:
        if not any('pid' in s and 'command' in s for s in lines):
            yield from lines
            return
        for line in lines:
            m = re.match(r'^\s*0\s+(\d+)\s+', line)
            if m:
                clients.pop(int(m[1]), None)
        for line in lines:
            if clients and re.match(r'^\s*0\s+-\s+', line):
                continue
            yield line
        for pid, (name, size) in sorted(clients.items()):
            fb = '-' if size is None else str(size // 2**20)
            yield f'    0 {pid:10}     G      -      -      -      -      -      - {fb:>6}      -    {name}\n'
        return
    for line in lines:
        m = re.match(r'^\|\s*0\s+\S+\s+\S+\s+(\d+)\s+', line)
        if m:
            clients.pop(int(m[1]), None)
    for i, line in enumerate(lines):
        if clients and 'No running processes found' in line:
            continue
        if i == len(lines)-1 and line.startswith('+') and any('Processes:' in s for s in lines):
            for pid, (name, size) in sorted(clients.items()):
                try:
                    exe = str((Path('/proc') / str(pid) / 'exe').readlink())
                    if Path(exe).name == name and exe.isprintable() and exe.isascii():
                        name = exe if len(exe) <= 37 else '...' + exe[-34:]
                except OSError:
                    pass
                label = 'N/A' if size is None else f'{size // 2**20}MiB'
                yield f'|    0   N/A  N/A  {pid:14}      G   {name:<37}{label:>9} |\n'
        yield line


def snapshots(lines):
    block = []
    for line in lines:
        if line.startswith('| NVIDIA-SMI') and block:
            yield from block
            block = []
        block.append(line)
        if line.startswith('+') and any('Processes:' in s for s in block):
            yield from client_rows(block, False)
            block = []
    yield from block


def main(args):
    if any(a in ('-q', '--query', '-x', '--xml-format', 'dmon') for a in args):
        print('Raw NVML diagnostic output. GP102 utilization, clocks, power and '
              'P-state may be fallback values. Use --stats for checked fields.',
              file=sys.stderr)
    query = next((x.split('=',1)[1] for x in args if x.startswith('--query-gpu=')),None)
    fmt = next((x.split('=',1)[1] for x in args if x.startswith('--format=')),'')
    cols = [s.strip() for s in query.split(',')] if query else []
    default = not query and not any(a in ('-q','--query','-x','--xml-format','-L','--list-gpus','pmon','dmon') or a.startswith('--query-') for a in args)
    # NVML accepts fan.speed in percent. Keep RPM a separate column.
    if 'fan.rpm' in cols or 'clock.profile' in cols:
        proxy = ','.join({'fan.rpm':'pci.device_id','clock.profile':'clocks.max.graphics'}.get(c,c) for c in cols)
        args = ['--query-gpu=' + proxy if x.startswith('--query-gpu=') else x for x in args]
    proc = subprocess.Popen([str(HELPER),'smi',*args],stdout=subprocess.PIPE,text=True)
    fields = {}
    lines = proc.stdout
    if args == ['pmon', '-s', 'um', '-c', '1']:
        lines = client_rows(lines, True)
    elif default and not any(a in ('--help','-h','--version','--help-query-gpu','--help-query-compute-apps') for a in args):
        lines = snapshots(lines)
    for line in lines:
        if default:
            if 'NVIDIA-SMI' in line:
                fields = sample()
            line = table(line,fields)
        elif cols and fmt.startswith('csv'):
            row = next(csv.reader([line],skipinitialspace=True),[])
            if len(row) == len(cols) and ('noheader' in fmt or fields):
                fields = sample()
                for i,key in enumerate(cols):
                    key = key.lower()
                    if key in fields:
                        row[i] = fields[key]
                        if key == 'fan.rpm' and row[i] != NA and 'nounits' not in fmt:
                            row[i] += ' RPM'
                        if 'nounits' not in fmt and row[i] != NA and (key.startswith(('power.', 'utilization.')) or key == 'fan.speed'):
                            row[i] += ' W' if key.startswith('power.') else ' %'
                csv.writer(sys.stdout,lineterminator='\n').writerow(row)
                sys.stdout.flush()
                continue
            if len(row) == len(cols) and ('fan.rpm' in cols or 'clock.profile' in cols):
                if 'fan.rpm' in cols:
                    row[cols.index('fan.rpm')] = 'fan.rpm [RPM]'
                if 'clock.profile' in cols:
                    row[cols.index('clock.profile')] = 'clock.profile'
                line = ', '.join(row) + '\n'
            fields = sample()
        print(line,end='',flush=True)
    return proc.wait()


if __name__ == '__main__':
    # Match native CLI behavior when head or another reader closes early.
    signal.signal(signal.SIGPIPE, signal.SIG_DFL)
    sys.exit(main(sys.argv[1:]))
