# SPDX-License-Identifier: GPL-2.0-or-later
"""Instrumented failure reports must preserve the frame exactly."""
import struct
from check import replay,frame
from pathlib import Path
def run(exe):
    from test_power import check_power
    check_power(exe)
    a=frame()
    for b in (frame(125,125,w=0),frame(125,125,w=65535)):
        r=replay(exe,a+b,'power')
        assert bytes.fromhex(r['power_frame_hex'])==b
        assert r['power_reason']==('missing_core' if b[156] else 'unconfirmed_idle')
    def idle(t):
        b=bytearray(frame(t,t,w=0))
        for offset,n in ((120,5902),(132,178),(62,17)):struct.pack_into('<I',b,20+offset,n)
        return b
    replay(exe,a+idle(125)+idle(225),'power')
    replay(exe,a+idle(125)+idle(224))
    replay(exe,a+idle(125)+frame(150,150)+idle(350))
