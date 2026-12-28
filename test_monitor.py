# SPDX-License-Identifier: GPL-2.0-or-later
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from check import frame
from guardian import demo, HERE
from monitor import decode, export, Display
from observe import record_tail

class DecodeTests(unittest.TestCase):
    def test_valid_frame(self):
        base, row = decode(frame(), None)
        self.assertEqual(base, 100000000)
        expected = [0.0, 30.0, 31.0, 29.0, 1, 2, 3, 4, 5, 6, 7] + [1]*16
        self.assertEqual(row, expected)

    def test_elapsed_time(self):
        base, row = decode(frame(t=150), 100000000)
        self.assertAlmostEqual(row[0], 50.0)

    def test_invalid_version(self):
        with self.assertRaises(ValueError):
            decode(frame(ver=4), None)

    def test_invalid_temperature(self):
        with self.assertRaises(ValueError):
            decode(frame(temp=(30000, 31000, 0)), None)

    def test_power_sentinel(self):
        with self.assertRaises(ValueError):
            decode(frame(w=65535), None)

    def test_partial_and_sentinel(self):
        for raw in (frame()[:-1],frame(counts=(1,2,3,4,0xffffffff,6,7))):
            with self.assertRaises(ValueError):
                decode(raw,None)


def document(directory):
    html = (directory / 'index.html').read_text(encoding="utf-8")
    return json.JSONDecoder().raw_decode(html.split('const data=',1)[1])[0]


class MonitorTests(unittest.TestCase):
    def test_demo(self):
        with tempfile.TemporaryDirectory() as tmp:
            dst = Path(tmp)/'demo'
            subprocess.run([sys.executable,'-B',HERE/'guardian.py','--demo','--monitor',dst],
                           check=True,capture_output=True,timeout=5)
            data = document(dst)
            self.assertEqual(len(data['rows']),121)
            self.assertEqual([x['action'] for x in data['events']],['pause','resume'])
            self.assertEqual(data['state'],'Replay')
            with self.assertRaises(FileExistsError):
                export(dst,demo(),'dup',[],{})

    def test_default_cap(self):
        with tempfile.TemporaryDirectory() as tmp, patch('observe.subprocess.run') as run:
            run.return_value=subprocess.CompletedProcess([],0,stderr=b'{"status":"ok"}')
            record_tail('stx', [], b'', Path(tmp)/'test', adaptive=True)
            self.assertEqual(run.call_args.args[0],['stx','--adaptive-tail','15'])
            self.assertEqual(run.call_args.kwargs['timeout'],16)

    @unittest.skipUnless(sys.platform=='linux','Linux frame channel')
    def test_live_display(self):
        with tempfile.TemporaryDirectory() as tmp:
            dst = Path(tmp)/'display'
            with Display(dst,'Observer') as monitor:
                monitor.tx.send(frame())
                monitor.event('pause',100)
                monitor.tx.send(frame(125,125))
                monitor.report(dict(status='thermal_counter'))
                monitor.report(dict(status='ok',stop_reason='quiet'),tail=True)
            data = document(dst)
            self.assertEqual(data['state'],'Trip recorded')
            self.assertEqual(len(data['rows']),2)
            self.assertEqual(data['reports'][1]['stop_reason'],'quiet')
            self.assertEqual(data['events'][1]['elapsed_ms'],25)
