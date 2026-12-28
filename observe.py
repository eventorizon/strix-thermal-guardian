# SPDX-License-Identifier: GPL-2.0-or-later
"""Bounded read-only observer. No CPU, GPU or fan writes. Build stx first."""
from pathlib import Path
import os,argparse,subprocess,sys,signal,json,re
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

def split_report(err):
    lines=err.splitlines()
    report=json.loads(lines[-1])
    if len(lines)==1:
        return report,None
    if len(lines)!=2 or report['status'] not in ('thermal_counter','thermal'):
        raise ValueError('unexpected capture report')
    seed=bytes.fromhex(lines[0].decode('ascii'))
    if len(seed)!=284:
        raise ValueError('invalid trigger frame')
    return report,seed

def tail_options(parser):
    parser.add_argument('--adaptive-tail',action='store_true',
                        help='stop after 5 quiet seconds or at the cap (default 15 s)')
    parser.add_argument('--tail-seconds',type=int,choices=range(1,61),metavar='N',
                        help='fixed duration 1..60 (default 2) or adaptive cap 5..60')

def validate_tail(parser,args):
    if (args.adaptive_tail or args.tail_seconds is not None) and not args.tail:
        parser.error('--adaptive-tail and --tail-seconds require --tail')
    if args.adaptive_tail and args.tail_seconds is not None and args.tail_seconds<5:
        parser.error('--tail-seconds must be at least 5 in adaptive mode')

def reader_args(exe,mode,display):
    if display is None:
        return [exe,mode],()
    fd=display.fd
    return [exe,'--mirror-fd',str(fd),mode],(fd,)

def record_tail(exe,paths,seed,destination,seconds=None,adaptive=False,display=None):
    """Run only after the original reader and any supervised child have stopped."""
    if seconds is None:
        seconds=15 if adaptive else 2
    if adaptive and (type(seconds) is not int or seconds<5):
        raise ValueError('Adaptive cap must be 5..60 seconds')
    if type(seconds) is not int or not 1<=seconds<=60:
        raise ValueError('Tail duration must be 1..60 seconds')
    try:
        with os.fdopen(os.open(destination,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600),'wb') as stream:
            cmd,fds=reader_args(exe,'--adaptive-tail' if adaptive else '--tail',display)
            p=subprocess.run([*cmd,str(seconds),*paths],input=seed,stdout=stream,pass_fds=fds,
                             stderr=subprocess.PIPE,timeout=seconds+1)
        info=json.loads(p.stderr)
        info["requested_seconds"]=seconds
        if p.returncode and info['status']=='ok':
            return dict(status='reader_failed')
        return info
    except (OSError,ValueError,subprocess.TimeoutExpired) as exc:
        return dict(status='tail_failed',reason=type(exc).__name__)

def read(exe,seconds,fast,raw,tail=None,tail_seconds=None,adaptive=False,display=None):
    if not 1<=seconds<=60:raise ValueError('Duration must be between 1 and 60 seconds')
    paths=discover()
    with (raw.open('xb') if raw else open('/dev/null','wb')) as stream:
        mode='--watch' if fast else '--standby'
        cmd,fds=reader_args(exe,mode+'-capture' if tail else mode,display)
        p=subprocess.Popen([*cmd,*paths],pass_fds=fds,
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
    r,seed=split_report(err)
    if display:
        display.report(r)
    if tail and seed:
        r["tail"]=record_tail(exe,paths,seed,tail,tail_seconds,adaptive,display)
        if display:
            display.report(r["tail"],tail=True)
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
    ap.add_argument('--tail',type=Path,help='new file for passive data after a thermal trip')
    ap.add_argument('--monitor',type=Path,metavar='DIR',help='write a local dashboard in a new directory')
    tail_options(ap)
    args=ap.parse_args()
    validate_tail(ap,args)
    from contextlib import nullcontext
    if args.monitor:
        from monitor import Display
    with Display(args.monitor,'Observer') if args.monitor else nullcontext() as display:
        status=read(Path(__file__).resolve().with_name('stx'),args.seconds,args.fast,args.raw,
                    args.tail,args.tail_seconds,args.adaptive_tail,display)
    sys.exit(status)
