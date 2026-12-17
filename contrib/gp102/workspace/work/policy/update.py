p='work/policy/report.py'
s=open(p).read().replace("fields = {'fan.rpm': NA", "fields = {'clock.profile': NA, 'power.draw': NA, 'fan.rpm': NA")
s=s.replace("            duty = read(hw / 'fan_duty_percent')","""            profile = read(hw / 'clock_profile')
            if profile in ('0','2','5','8'):
                fields['clock.profile'] = 'P' + profile
            for which in ('min','default','max'):
                uw = read(hw / f'board_{which}_uw')
                if uw and uw.isdigit() and int(uw) > 0:
                    fields[f'power.{which}_limit'] = f'{int(uw)/1e6:.2f}'
            duty = read(hw / 'fan_duty_percent')""")
a=s.index("    if 'MiB' in line");b=s.index('    return line',a)
s=s[:a]+'''    if 'Pwr:Usage/Cap' in line:
        line = line.replace('Perf ', 'Prof ').replace('Pwr:Usage/Cap', 'Pwr:Usage/Def')
    if 'MiB' in line and '/' in line and line.count('|') == 4:
        def watts(k):
            return 'N/A' if fields.get(k, NA) == NA else f'{float(fields[k]):.0f}W'
        fan = fields.get('fan.speed')
        temp = re.search(r'\\b\\d+C\\b', line.split('|')[1])
        profile = fields.get('clock.profile', NA)
        first = (f"{fan+'%' if fan else 'N/A':>4} {temp[0] if temp else 'N/A':>5} "
                 f"{profile if profile != NA else 'N/A':>5}"
                 f"{watts('power.draw'):>15} / {watts('power.default_limit'):>5}")
        line = '|' + first.ljust(41) + '|' + line.split('|',2)[2]
''' +s[b:]
s=s.replace("if 'fan.rpm' in cols:", "if 'fan.rpm' in cols or 'clock.profile' in cols:").replace("'pci.device_id' if c == 'fan.rpm' else c", "{'fan.rpm':'pci.device_id','clock.profile':'pci.sub_device_id'}.get(c,c)")
s=s.replace("if 'nounits' not in fmt and key in ('power.draw','fan.speed'):", "if 'nounits' not in fmt and row[i] != NA and (key.startswith('power.') or key == 'fan.speed'):").replace("if key == 'power.draw' else ' %'", "if key.startswith('power.') else ' %'")
s=s.replace("if 'fan.rpm' in cols and len(row) == len(cols):\n                row[cols.index('fan.rpm')] = 'fan.rpm [RPM]'", """if len(row) == len(cols) and ('fan.rpm' in cols or 'clock.profile' in cols):
                if 'fan.rpm' in cols:
                    row[cols.index('fan.rpm')] = 'fan.rpm [RPM]'
                if 'clock.profile' in cols:
                    row[cols.index('clock.profile')] = 'clock.profile'""")
s=s.replace("'clock.profile':'pci.sub_device_id'", "'clock.profile':'clocks.max.graphics'")
open(p,'w').write(s)
p='dual/envitop/model.py';s=open(p).read().replace('    fan_rpm: Optional[float] = None','    fan_rpm: Optional[float] = None\n    power_default_w: Optional[float] = None\n    clock_profile: str = ""');open(p,'w').write(s)
p='dual/envitop/collectors/gpu.py';s=open(p).read().replace('",fan.rpm"', '",fan.rpm,clock.profile,power.default_limit"').replace('                pstate=row[11] or "",','''                pstate="" if self._gp102 and row[11] in ("[N/A]", "N/A") else row[11],
                clock_profile=row[14] if self._gp102 and len(row)>14 and row[14].startswith("P") else "",
                power_default_w=_num(row[15]) if self._gp102 and len(row)>15 else None,''');open(p,'w').write(s)
p='dual/envitop/widgets/gpu.py';s=open(p).read().replace('            title.append(f"  {gpu.pstate or \'P—\'}", style=palette.faint)','''            perf = f"{gpu.clock_profile} profile" if gpu.clock_profile else gpu.pstate or "P—"
            title.append(f"  {perf}", style=palette.faint)''')
s=s.replace('                add(f"  {pwr}", palette.dim)','''                add(f"  {pwr}", palette.dim)
            if gpu.power_default_w is not None:
                add(f"  {gpu.power_default_w:.0f}W default", palette.dim)''')
s=s.replace('                rows.append(Text(f"Fan {fan}  {gpu.pstate or \'—\'}  "\n                                 f"Power {metric(gpu.power_w, \'W\')}/{metric(gpu.power_limit_w, \'W\')}"))','''                perf = f"{gpu.clock_profile} profile" if gpu.clock_profile else gpu.pstate or "—"
                cap = (f"{gpu.power_default_w:.0f}W default" if gpu.power_default_w is not None
                       else metric(gpu.power_limit_w, "W"))
                rows.append(Text(f"Fan {fan}  {perf}  Power {metric(gpu.power_w, 'W')}/{cap}"))''')
s=s.replace('            if gpu.pstate:\n                details.', '''            if gpu.clock_profile:
                details.append(f"   {gpu.clock_profile} profile", style=palette.faint)
            if gpu.power_default_w is not None:
                details.append(f"   {gpu.power_default_w:.0f}W default", style=palette.dim)
            if gpu.pstate:
                details.''').replace('            if gpu.pstate:\n                clocks.', '''            if gpu.clock_profile:
                clocks.append((f"{gpu.clock_profile} profile", palette.faint))
            if gpu.power_default_w is not None:
                environment.append((f"{gpu.power_default_w:.0f}W default", palette.dim))
            if gpu.pstate:
                clocks.''')
open(p,'w').write(s)
