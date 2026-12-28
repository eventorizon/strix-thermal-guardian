# SPDX-License-Identifier: GPL-2.0-or-later
"""Bounded Linux workload controller and portable policy replay."""
import argparse
import ctypes
import json
import math
import os
from pathlib import Path
import select
import signal
import struct
import subprocess
import sys
import time



HERE = Path(__file__).resolve().parent
FRAME = 284


class Policy:
    """Milliseconds and millidegrees. Hot channels run independent clocks."""

    # At 40 Hz, allow a little scheduling jitter around 3, 6 and 10 ticks.
    holds = (70, 145, 245)

    def __init__(self, early=False):
        self.cool = (48000, 45000) if early else (54000, 48000)
        self.immediate = (52000, 49000) if early else (59000, 54000)
        self.dwell = (50000, 47000) if early else (57000, 51000)
        self.last = self.stopped = self.resumed = self.cold_since = None
        self.since = [None, None]
        self.paused = False
        self.level = self.hot_frames = 0

    def step(self, t, cpu, gpu, ssd):
        if not math.isfinite(t) or t < 0:
            raise ValueError("invalid timestamp")
        gap = 0 if self.last is None else t - self.last
        if self.last is not None and not 0 < gap < 500:
            raise ValueError("invalid sample interval")
        self.last = t
        self.hot_frames = self.hot_frames + 1 if cpu >= 60000 else 0
        if self.hot_frames >= 3 or not (0 < cpu < 65000 and 0 < gpu < 55000 and 0 < ssd < 50000):
            raise ValueError("sensor or hard limit")

        if self.paused:
            if cpu > self.cool[0] or gpu > self.cool[1]:
                self.cold_since = None
                return "hold"
            # One reading after a gap does not demonstrate stable recovery.
            if self.cold_since is None or gap > 60:
                self.cold_since = t
            if t - self.cold_since < 20 or t - self.stopped < self.holds[self.level]:
                return "hold"
            self.resumed = t
            self.paused = False
            return "resume"

        for i, value in enumerate((cpu, gpu)):
            if value < self.dwell[i]:
                self.since[i] = None
            elif self.since[i] is None:
                self.since[i] = t
        if cpu >= self.immediate[0] or gpu >= self.immediate[1] or any(
                start is not None and t - start >= 500 for start in self.since):
            # Never inhibit a new pause. Only delay the *next* release.
            if self.resumed is not None and t - self.resumed <= 130:
                self.level = min(self.level + 1, len(self.holds) - 1)
            else:
                self.level = 0
            self.stopped = t
            self.cold_since = None
            self.since = [None, None]
            self.paused = True
            return "pause"
        return "run"


def sample(data):
    ns, cpu, gpu, ssd = struct.unpack_from("<QIII", data)
    return ns / 1e6, cpu, gpu, ssd


def replay(blob):
    if len(blob) > 4_000_000:
        raise ValueError("capture too large")
    result = subprocess.run([HERE / "stx", "--replay"], input=blob,
                            capture_output=True, timeout=5)
    stats = json.loads(result.stderr)
    if result.returncode or stats["status"] != "ok":
        raise ValueError(stats["status"])
    return stats, [sample(blob[i:i+FRAME]) for i in range(0, len(blob), FRAME)]


def demo():
    from check import frame
    data = []
    for i in range(121):
        # A brief spike, a sustained rise and a gradual recovery.
        gpu = 47000 + (5500 if i == 10 else max(0, min(6000, (i-20)*300, (100-i)*200)))
        t = 100 + i*25
        data.append(frame(t, t, temp=(45000 + i*50, gpu, 33000)))
    return b"".join(data)


def child():
    # A stopped worker must not be stranded if the supervisor disappears.
    parent = int(sys.argv[2])
    if ctypes.CDLL(None).prctl(1, signal.SIGKILL, 0, 0, 0) or os.getppid() != parent:
        raise SystemExit(125)
    os.execvp(sys.argv[3], sys.argv[3:])


def frames(reader):
    while True:
        if not select.select([reader.stdout], [], [], .45)[0]:
            raise RuntimeError("reader timeout")
        raw = os.read(reader.stdout.fileno(), FRAME)
        if len(raw) != FRAME:
            raise RuntimeError("reader stopped or incomplete frame")
        row = sample(raw)
        if not 0 <= time.monotonic()*1000 - row[0] < 450:
            raise RuntimeError("stale frame")
        yield row


def apply_action(worker, action):
    if action in ("pause", "resume"):
        worker.send_signal(signal.SIGSTOP if action == "pause" else signal.SIGCONT)


def supervise(rows, cmd, seconds, early=False, display=None):
    policy = Policy(early)
    worker = None
    start = time.monotonic()
    try:
        for i, row in enumerate(rows):
            if time.monotonic() - start >= seconds:
                raise RuntimeError("time budget exhausted")
            action = policy.step(*row)
            if worker is None:
                if max(row[1]-policy.cool[0], row[2]-policy.cool[1], row[3]-45000) > 0:
                    raise RuntimeError("warm start refused")
                if i < 1:
                    continue
                worker = subprocess.Popen([sys.executable, "-IB", str(Path(__file__).resolve()),
                                           "_child", str(os.getpid()), *cmd],
                                          start_new_session=True, stdin=subprocess.DEVNULL)
            if worker.poll() is not None:
                return worker.returncode
            if action in ("pause", "resume"):
                apply_action(worker, action)
                if display:
                    display.event(action, row[0])
                print(json.dumps(dict(action=action, sample=row)), file=sys.stderr)
        raise RuntimeError("reader ended")
    finally:
        if worker is not None and worker.poll() is None:
            worker.kill()
            worker.wait(timeout=2)


def live(cmd, seconds, early=False, tail=None, tail_seconds=None, adaptive=False, display=None):
    if sys.platform != "linux" or os.geteuid() == 0:
        raise RuntimeError("use an ordinary Linux account")
    from observe import discover, split_report, record_tail, reader_args
    paths = discover()
    cmdline, fds = reader_args(HERE / "stx", "--guard-capture" if tail else "--guard", display)
    reader = subprocess.Popen([*cmdline, *paths], pass_fds=fds,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        return supervise(frames(reader), cmd, seconds, early, display)
    finally:
        if reader.poll() is None:
            reader.terminate()
        try:
            _, report = reader.communicate(timeout=2)
        except subprocess.TimeoutExpired:
            reader.kill()
            reader.wait()
            raise
        if (tail or display) and report:
            stats, seed = split_report(report)
            if display:
                display.report(stats)
            if seed:
                stats["tail"] = record_tail(HERE / "stx", paths, seed, tail, tail_seconds, adaptive, display)
                if display:
                    display.report(stats["tail"], tail=True)
            print(json.dumps(stats), file=sys.stderr)
        else:
            print(report.decode(), file=sys.stderr)
        if reader.returncode:
            raise RuntimeError("reader failed")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--demo", action="store_true")
    modes.add_argument("--replay", type=Path)
    modes.add_argument("--guard", action="store_true")
    parser.add_argument("--early", action="store_true", help="use lower pause and resume thresholds")
    parser.add_argument("--seconds", type=int, choices=range(1, 61), default=10, metavar="1..60")
    parser.add_argument("command", nargs=argparse.REMAINDER)
    parser.add_argument("--tail", type=Path, help="new diagnostic file after a thermal reader trip")
    from observe import tail_options, validate_tail
    parser.add_argument("--monitor", type=Path, metavar="DIR", help="local dashboard in a new directory")
    tail_options(parser)
    args = parser.parse_args()
    validate_tail(parser, args)
    if args.tail and not args.guard:
        parser.error("--tail requires --guard")
    if args.monitor:
        from monitor import Display, export
    if args.guard:
        if len(args.command) < 2 or args.command[0] != "--":
            parser.error("use --guard -- COMMAND [ARG ...]")
        from contextlib import nullcontext
        with Display(args.monitor, "Supervisor") if args.monitor else nullcontext() as display:
            return live(args.command[1:], args.seconds, args.early, args.tail, args.tail_seconds,
                        args.adaptive_tail, display)
    if args.command:
        parser.error("commands require --guard")
    if args.demo:
        blob = demo()
    else:
        with args.replay.open("rb") as stream:
            blob = stream.read(4_000_001)
    stats, rows = replay(blob)
    policy = Policy(args.early)
    events = []
    for row in rows:
        action = policy.step(*row)
        if action in ("pause", "resume"):
            events.append(dict(action=action, elapsed_ms=row[0]-rows[0][0]))
    if args.monitor:
        export(args.monitor, blob, "Synthetic demo" if args.demo else "Policy replay", events, stats)
    print(json.dumps(dict(synthetic=args.demo, events=events, reader=stats), indent=2))


if __name__ == "__main__":
    if sys.argv[1:2] == ["_child"]:
        child()
    try:
        sys.exit(main())
    except (ValueError, RuntimeError, OSError, subprocess.SubprocessError) as err:
        sys.exit(str(err))
