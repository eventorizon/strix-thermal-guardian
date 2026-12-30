# SPDX-License-Identifier: GPL-2.0-or-later
import struct
from check import frame, replay

def check_power(exe):
    def z(t):
        b = bytearray(frame(t, t, w=0))
        struct.pack_into("<I", b, 140, 5900)
        struct.pack_into("<I", b, 152, 180)
        struct.pack_into("<16H", b, 82, *([2] * 16))
        return bytes(b)
    a = frame()
    b = z(125)
    clone = bytearray(b)
    clone[:8] = struct.pack("<Q", 130000000)
    assert replay(exe, a + b + bytes(clone) + z(150) + z(175))["idle_confirmed"] == 3
    replay(exe, a + b + z(150) + z(175) + z(200), "power")
    assert replay(exe, a + b + z(150) + z(175) + frame(200, 200) + z(225))["idle_confirmed"] == 4
    # Low activity at the boundary, on the EVO-X2. A fresh, clean read must follow.
    def make(t, total, w, temp=(31875,27000,28850)):
        data=bytearray(frame(t,t,w=w,temp=temp))
        struct.pack_into("<I",data,140,9144)
        struct.pack_into("<I",data,152,total)
        struct.pack_into("<16H",data,82,4,3,3,1,2,13,10,3,2,3,3,1,1,1,1,12)
        return bytes(data)
    suspect=make(125,1601,0)
    good=make(150,198,12)
    assert replay(exe,a+suspect+good)['power_recovered']==1
    for extra in [b'',z(150),make(150,1601,0),make(150,0,12),make(150,1601,12),make(186,198,12)]:
        r=replay(exe,a+suspect+extra,'power')
        assert bytes.fromhex(r['pending_frame_hex'])==suspect
    replay(exe,a+make(125,2001,0)+good,'power')
    replay(exe,a+make(125,1601,0,(48000,27000,28850))+good,'power')
    replay(exe,a+suspect+make(150,180,12,(85000,27000,28850)),'thermal')
    replay(exe,a+suspect+frame(150,150,counts=(1,2,3,4,6,6,7)),'thermal_counter')

    # APU and graphics power are separate, time-filtered channels.
    def cooling(t,apu,gfx,watts,activity=28):
        raw=bytearray(make(t,223,watts,(36625,33000,30850)))
        struct.pack_into('<II',raw,140,apu,gfx)
        struct.pack_into('<16H',raw,82,activity,*([0]*15))
        return bytes(raw)
    before=cooling(100,29385,18003,17)
    gap=cooling(125,28705,17488,0)
    after=cooling(150,27800,16800,14)
    assert replay(exe,before+gap+after)['power_recovered']==1
    for apu,gfx,busy in [(28705,0,28),(28705,0xffffffff,28),(28705,12000,28),
                         (28705,18100,28),(29600,17488,28),(28705,17488,101)]:
        replay(exe,before+cooling(125,apu,gfx,0,busy)+after,'power')
    replay(exe,gap+after,'power')
    replay(exe,before+gap,'power')
    replay(exe,before+gap+cooling(150,27800,16800,0),'power')
    replay(exe,before+gap+cooling(150,30000,19000,18),'power')
    loaded=cooling(100,49058,34129,7)
    zero=cooling(125,48009,33285,0)
    confirm=cooling(150,46988,32401,14)
    assert replay(exe,loaded+zero+confirm)['power_recovered']==1
    replay(exe,loaded+zero,'power')
    replay(exe,loaded+zero+cooling(150,46988,32401,0),'power')
    replay(exe,cooling(100,49058,23000,7)+zero+confirm,'power')
    replay(exe,cooling(100,120001,99999,7)+zero+confirm,'power')
