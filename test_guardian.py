# SPDX-License-Identifier: GPL-2.0-or-later
import sys
import time
import unittest
from guardian import Policy, demo, replay, supervise


class Tests(unittest.TestCase):
    def test_trace(self):
        stats, rows = replay(demo())
        p = Policy()
        actions = [p.step(*r) for r in rows]
        self.assertEqual(stats["fresh"], 121)
        self.assertEqual(actions[10], "run")
        self.assertEqual(actions[54], "pause")
        self.assertEqual(actions[96], "resume")

    def test_separate_clocks(self):
        p = Policy()
        for i in range(10):
            self.assertEqual(p.step(i*100, 58000 if i%2 else 44000,
                                    45000 if i%2 else 52000, 30000), "run")

    def test_recovery(self):
        p = Policy()
        self.assertEqual(p.step(1, 59000, 42000, 30000), "pause")
        self.assertEqual(p.step(30, 53500, 49000, 30000), "hold")
        self.assertEqual(p.step(60, 54000, 48000, 30000), "hold")
        self.assertEqual(p.step(85, 54000, 48000, 30000), "resume")

    def test_early(self):
        p = Policy(early=True)
        for t, cpu, gpu, action in [
            (0, 41000, 46000, "run"), (25, 41000, 49000, "pause"),
            (50, 49000, 44000, "hold"), (75, 48000, 45000, "hold"),
            (100, 47000, 45000, "resume"), (150, 45000, 47000, "run"),
            (450, 45000, 47000, "run"), (650, 45000, 47000, "pause")]:
            self.assertEqual(p.step(t, cpu, gpu, 33000), action)
        with self.assertRaises(ValueError):
            p.step(675, 41000, 55000, 33000)

    def test_rebound(self):
        p = Policy(early=True)
        for n, (gpu, action) in enumerate([
            (49000, "pause"), (42000, "hold"), (49000, "hold"),
            (41000, "hold"), (41000, "resume"), (49000, "pause"),
            *[(42000, "hold")]*5, (42000, "resume"), (49000, "pause"),
            *[(42000, "hold")]*9, (42000, "resume"), (49000, "pause"),
            *[(42000, "hold")]*9, (42000, "resume"), *[(42000, "run")]*6,
            (49000, "pause"), (41000, "hold"), (41000, "hold"), (42000, "resume")
        ]):
            self.assertEqual(p.step(n*25, 46000, gpu, 32000), action)

    def test_missing_and_warm_frames(self):
        p = Policy(early=True)
        for t, gpu, expected in [(0, 49000, "pause"), (25, 41000, "hold"),
                                 (125, 41000, "hold"), (150, 46000, "hold"),
                                 (175, 43000, "hold"), (180, 43000, "hold"),
                                 (200, 43000, "resume"), (205, 53000, "pause")]:
            self.assertEqual(p.step(t, 48000, gpu, 30000), expected)
        with self.assertRaises(ValueError):
            p.step(210, 47000, 47000, 50000)

    def test_thermal_trip_during_hold(self):
        p = Policy()
        p.step(0, 60000, 36000, 30000)
        p.step(25, 60000, 36000, 30000)
        with self.assertRaises(ValueError):
            p.step(50, 60000, 36000, 30000)
        with self.assertRaises(ValueError):
            Policy().step(float("nan"), 41000, 41000, 30000)

    def test_refusal(self):
        for r in [(500, 30000, 31000, 32000), (1, 30000, 55000, 30000),
                  (1, 0, 40000, 30000), (1, 35000, 45000, 50000)]:
            p = Policy()
            p.step(0, 30000, 31000, 32000)
            with self.assertRaises(ValueError):
                p.step(*r)
        with self.assertRaises(ValueError):
            replay(demo()[:-1])

    @unittest.skipUnless(sys.platform == "linux", "Linux signals")
    def test_child(self):
        def rows():
            for i in range(100):
                yield (i*25, 59000 if 6 <= i < 12 else 40000, 42000, 30000)
                time.sleep(.025)
        self.assertEqual(supervise(rows(), ["/bin/sleep", "0.5"], 3), 0)

    @unittest.skipUnless(sys.platform == "linux", "Linux signals")
    def test_reader_loss(self):
        rows = [(0, 30000, 31000, 32000), (25, 31000, 31000, 32000)]
        with self.assertRaisesRegex(RuntimeError, "reader ended"):
            supervise(rows, ["/bin/sleep", "3"], 4)


class TailTests(unittest.TestCase):
    def test_tail_replay(self):
        import json, subprocess
        from guardian import HERE
        from check import frame
        from observe import split_report
        a = frame()
        b = frame(125, 125, counts=(1,2,3,4,23,6,7))
        c = frame(150, 150, temp=(66000,31000,29000), counts=(1,2,3,4,75,6,7))
        def run(mode, raw, expected):
            proc = subprocess.run([HERE / "stx", mode], input=raw, capture_output=True, timeout=3)
            self.assertEqual(proc.returncode, int(expected != "ok"))
            report = json.loads(proc.stderr)
            self.assertEqual(report["status"], expected)
            return report
        run("--replay", a+b+c, "thermal_counter")
        run("--replay", b+c, "thermal")
        self.assertEqual(run("--replay-tail", b+c, "ok")["delta"]["THM_CORE"], 52)
        run("--replay-tail", b+c+frame(175,175), "reset")
        run("--replay-tail", b+frame(150,150,ver=4), "abi")
        run("--replay-tail", b+frame(625,625), "gap")
        run("--replay-tail", b+c[:-1], "short")
        err = b'{"status":"thermal_counter"}'
        self.assertEqual(split_report(b.hex().encode()+b'\n'+err)[1], b)
        self.assertIsNone(split_report(err)[1])
        with self.assertRaises(ValueError):
            split_report(b'00\n'+err)

    def test_tail_duration(self):
        import subprocess, tempfile
        from unittest.mock import patch
        from pathlib import Path
        from observe import record_tail
        with tempfile.TemporaryDirectory() as tmp, patch("observe.subprocess.run") as run:
            run.return_value = subprocess.CompletedProcess([], 0, stderr=b'{"status":"ok"}')
            for n in (1, 2, 5, 10, 60):
                args = () if n == 2 else (n,)
                result = record_tail('stx', [], b'seed', Path(tmp)/str(n), *args)
                self.assertEqual(result["requested_seconds"], n)
                self.assertEqual(run.call_args.args[0], ['stx', '--tail', str(n)])
                self.assertEqual(run.call_args.kwargs['timeout'], n+1)
            for n in (0, -1, 61, True, 1.5):
                with self.assertRaises(ValueError):
                    record_tail('stx', [], b'seed', Path(tmp)/'bad', n)
            self.assertFalse((Path(tmp)/'bad').exists())

    def test_tail_cli_errors(self):
        import subprocess, sys
        from guardian import HERE
        for program, mode in [('guardian.py', ['--guard']), ('observe.py', [])]:
            for args in [['--tail-seconds','5'], ['--tail','x','--tail-seconds','0'],
                         ['--tail','x','--tail-seconds','61']]:
                result = subprocess.run([sys.executable, '-B', HERE/program, *mode, *args],
                                        capture_output=True, timeout=5)
                self.assertEqual(result.returncode, 2)
                self.assertIn(b'--tail-seconds', result.stderr)
        if sys.platform == 'linux':
            for n in ('-1','0','61','5s','1.2',''):
                result = subprocess.run([HERE/'stx','--tail',n,*(['invalid']*4)],
                                        capture_output=True, timeout=1)
                self.assertEqual(result.returncode, 2)

    def test_adaptive_boundaries(self):
        import json, subprocess
        from guardian import HERE
        from check import frame

        def simulate(steps, cap=10, length=10000, status="ok"):
            data = bytearray()
            counters = [0]*7
            for elapsed in range(0, length+1, 25):
                if elapsed in steps:
                    counters[steps[elapsed]] += 1
                data.extend(frame(100+elapsed, 100+elapsed, counts=counters))
            proc = subprocess.run([HERE/"stx", "--replay-adaptive", str(cap)],
                                  input=data, capture_output=True, timeout=3)
            result = json.loads(proc.stderr)
            self.assertEqual(result["status"], status)
            self.assertEqual(proc.returncode, int(status != "ok"))
            return (result["stop_reason"], (result["last_ns"]-result["first_ns"])//1000000,
                    result["quiet_ns"]//1000000)

        self.assertEqual(simulate({}), ("quiet",5000,5000))
        for index in (1,2,3):
            self.assertEqual(simulate({4975:index}), ("quiet",5000,5000))
        for index in (0,4,5,6):
            self.assertEqual(simulate({5000:index}), ("quiet",10000,5000))
        self.assertEqual(simulate({1400:4,4625:4}), ("quiet",9625,5000))
        self.assertEqual(simulate({1400:4,4625:4},6), ("cap",6000,1375))
        self.assertEqual(simulate({5000:4},5), ("cap",5000,0))
        self.assertEqual(simulate({4900:4,9800:5,10000:6}), ("cap",10000,0))
        self.assertEqual(simulate({4625:4},length=5000,status="incomplete"),
                         ("incomplete",5000,375))

    def test_adaptive_options(self):
        import subprocess, sys
        from guardian import HERE
        from observe import record_tail
        for program in ("observe.py","guardian.py"):
            for args in ([],["--tail","unused","--tail-seconds","4"]):
                result = subprocess.run([sys.executable,"-B",HERE/program,"--adaptive-tail",*args],
                                        capture_output=True, timeout=4)
                self.assertEqual(result.returncode,2)
                self.assertIn(b"--tail",result.stderr)
        for n in (4,61):
            with self.assertRaises(ValueError):
                record_tail('unused', [], b'', 'unused', n, adaptive=True)
            result = subprocess.run([HERE/"stx","--replay-adaptive",str(n)],input=b'',timeout=2)
            self.assertEqual(result.returncode,2)

    def test_tail_never_overwrites(self):
        from observe import record_tail
        from pathlib import Path
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            dst = Path(tmp) / 'tail.bin'
            dst.write_bytes(b'original')
            self.assertEqual(record_tail('unused', [], b'', dst)['reason'], 'FileExistsError')
            self.assertEqual(dst.read_bytes(), b'original')


if __name__ == "__main__":
    unittest.main()
