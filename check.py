# SPDX-License-Identifier: GPL-2.0-or-later
"""Self-contained synthetic tests. No access to sysfs."""
from pathlib import Path
import tempfile,subprocess,struct,json,os
def build(tmp):
    exe=Path(tmp)/'stx'
    subprocess.run([os.environ.get('CC','cc'),'-std=c11','-O2','-Wall','-Wextra','-Werror','-pedantic',
                    str(Path(__file__).with_name('stx.c')),'-o',str(exe)],check=True)
    return exe
def replay(exe,b,status='ok'):
    p=subprocess.run([exe,'--replay'],input=b,capture_output=True,timeout=10)
    r=json.loads(p.stderr)
    assert r['status']==status and p.returncode==int(status!='ok'),(status,r)
    return r
def frame(t=100,stamp=100,ver=3,w=1,temp=(30000,31000,29000),counts=(1,2,3,4,5,6,7)):
    b=bytearray(264)
    struct.pack_into('<HBB',b,0,264,ver,0)
    struct.pack_into('<Q',b,104,stamp*1000000)
    struct.pack_into('<16H',b,136,*([w]*16))
    struct.pack_into('<7I',b,228,*counts)
    return struct.pack('<QIII',t*1000000,*temp)+b
def check(exe):
    from test_frame import run
    run(exe)
    a=frame()
    copy=frame(105)
    b=frame(125,125,counts=(1,4,130,6,5,6,7))
    c=frame(150,150,counts=(1,4,133,6,5,6,7))
    r=replay(exe,a+copy+b+c)
    assert r['delta']==dict(PROCHOT=0,SPL=2,FPPT=130,SPPT=2,THM_CORE=0,THM_GFX=0,THM_SOC=0)
    assert r['intervals']['FPPT']==2 and r['copies']==1 and r['fresh']==3 and r['empty_temp']==48
    for i in range(7):
        counts=[1,2,3,4,5,6,7]
        counts[i]+=1
        replay(exe,a+frame(125,125,counts=counts),'thermal_counter' if i in (0,4,5,6) else 'ok')
        counts[i]=0
        replay(exe,a+frame(125,125,counts=counts),'reset')
        counts[i]=0xffffffff
        replay(exe,a+frame(125,125,counts=counts),'counter')
    for s,status in [(b'','insufficient'),(a+copy,'insufficient'),(a+b+c[:-1],'short'),(a+a,'gap'),
                     (a+frame(125,99),'gap'),(a+frame(600,600),'gap'),(a+frame(110,w=2),'inconsistent'),
                     (a+frame(110)+frame(121),'stale'),(frame(ver=4),'abi'),(frame(w=0),'power'),
                     (frame(w=65535),'power'),(frame(stamp=0),'timestamp'),(frame(temp=(0,30,30)),'sensor'),
                     (frame(temp=(65000,22000,22000)),'thermal'),(frame(temp=(22000,55000,22000)),'thermal'),
                     (frame(temp=(22000,22000,50000)),'thermal'),(b''.join(frame(t,t,temp=(60000,20000,20000)) for t in (50,75,100)),'thermal')]:
        replay(exe,s,status)
    print('Synthetic cases passed')
if __name__=='__main__':
    with tempfile.TemporaryDirectory() as tmp:check(build(tmp))
