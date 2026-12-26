# SPDX-License-Identifier: GPL-2.0-or-later
"""Bounded read-only observer. No CPU, GPU or fan writes. Build stx first."""
from pathlib import Path
import argparse,subprocess,sys,signal,json,re
def discover(base=Path('/sys')):
    devices=[p for p in (base/'class/drm').glob('card*/device')
             if re.fullmatch(r'card[0-9]+',p.parent.name) and (p/'gpu_metrics').is_file()
             and (p/'vendor').read_text().strip()=='0x1002' and (p/'device').read_text().strip()=='0x1586']
    if len(devices)!=1:raise RuntimeError('Expected exactly one compatible APU')
    paths=[devices[0]/'gpu_metrics']
    for name,label in [('k10temp','Tctl'),('amdgpu','edge'),('nvme','Composite')]:
        found=[]
        for p in (base/'class/hwmon').glob('hwmon[0-9]*'):
            if (p/'name').read_text().strip()!=name:continue
            if name=='amdgpu' and (p/'device').resolve()!=devices[0].resolve():continue
            for f in p.glob('temp[0-9]*_label'):
                if f.read_text().strip()==label:found.append(f.with_name(f.name.replace('_label','_input')))
        if len(found)!=1 or not found[0].is_file():raise RuntimeError('Missing or ambiguous '+label)
        paths+=found
    return paths

def read(exe,seconds,fast,raw):
    if not 1<=seconds<=60:raise ValueError('Duration must be between 1 and 60 seconds')
    paths=discover()
    with (raw.open('xb') if raw else open('/dev/null','wb')) as stream:
        p=subprocess.Popen([exe,'--watch' if fast else '--standby',*paths],
                           stdin=subprocess.DEVNULL,stdout=stream,stderr=subprocess.PIPE)
        try:
            _,err=p.communicate(timeout=seconds)
        except (subprocess.TimeoutExpired,KeyboardInterrupt):
            p.terminate()
            try:_,err=p.communicate(timeout=2)
            except subprocess.TimeoutExpired:
                p.kill()
                p.wait()
                raise
    r=json.loads(err)
    print(json.dumps(r,indent=2))
    if r['status']!='ok' or p.returncode:return 1
    return 0
if __name__=='__main__':
    import os
    os.umask(0o077)
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--seconds',type=int,default=10)
    ap.add_argument('--fast',action='store_true')
    ap.add_argument('--raw',type=Path)
    args=ap.parse_args()
    sys.exit(read(Path(__file__).resolve().with_name('stx'),args.seconds,args.fast,args.raw))
