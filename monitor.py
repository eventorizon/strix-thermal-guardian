# SPDX-License-Identifier: GPL-2.0-or-later
"""Optional local display. The worker and the policy never wait for the renderer."""
import argparse
import json
import os
from pathlib import Path
import socket
import struct
import subprocess
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
FRAME = 284


def decode(frame, origin):
    if len(frame) != FRAME:
        raise ValueError("Frame must be exactly 284 bytes")
    timestamp_ns, cpu, gpu, ssd = struct.unpack_from('<QIII', frame)
    if struct.unpack_from('<HBB', frame, 20) != (264, 3, 0):
        raise ValueError("Invalid size/version")
    base_ns = timestamp_ns if origin is None else origin
    if not timestamp_ns or timestamp_ns < base_ns:
        raise ValueError("Invalid timestamp")
    if not all(0 < v < 140000 for v in (cpu, gpu, ssd)):
        raise ValueError("Temperature out of range")
    powers = struct.unpack_from('<16H', frame, 156)
    counters = struct.unpack_from('<7I', frame, 248)
    if 0xffff in powers or 0xffffffff in counters:
        raise ValueError("Invalid power or counter")
    elapsed_ms = round((timestamp_ns - base_ns) / 1_000_000, 3)
    return base_ns, [elapsed_ms, cpu/1000, gpu/1000, ssd/1000, *counters, *powers]


class Page:
    def __init__(self, directory, mode):
        self.directory = directory
        self.template = (HERE / 'monitor.html').read_text(encoding="utf-8")
        self.base = None
        self.rows = []
        self.data = dict(mode=mode, rows=self.rows, events=[], reports=[], state="Live")

    def frame(self, raw):
        self.base, row = decode(raw, self.base)
        if self.rows and row[0] <= self.rows[-1][0]:
            raise ValueError("Out of order sample")
        self.rows.append(row)

    def save(self):
        self.data["updated"] = int(time.time()*1000)
        data = json.dumps(self.data, separators=(',', ':'), allow_nan=False).replace('<',r'\u003c')
        html = self.template.replace('/*DATA*/null', data)
        with tempfile.NamedTemporaryFile('w', dir=self.directory, delete=False,
                                         encoding='utf-8') as out:
            out.write(html)
        os.replace(out.name, self.directory / 'index.html')


def export(directory, blob, mode, events, stats):
    page = Page(directory, mode)
    for i in range(0, len(blob), FRAME):
        page.frame(blob[i:i+FRAME])
    page.data.update(events=events, reports=[stats], state="Replay")
    directory.mkdir(mode=0o700)
    page.save()


class Display:
    """Linux only. A single local packet socket carries frames and small event records."""
    def __init__(self, directory, mode):
        self.directory = directory
        self.mode = mode

    def __enter__(self):
        self.directory.mkdir(mode=0o700)
        page = Page(self.directory, self.mode)
        page.save()
        rx, self.tx = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        self.tx.setblocking(False)
        self.fd = self.tx.fileno()
        self.lost = 0
        with rx:
            self.child = subprocess.Popen([sys.executable, "-IB", str(HERE / "monitor.py"),
                                           "--listen", str(self.directory.resolve()), self.mode],
                                          stdin=rx, start_new_session=True)
        print("Monitor:", self.directory.resolve() / "index.html", file=sys.stderr)
        return self

    def send(self, **data):
        try:
            self.tx.send(b'J' + json.dumps(data).encode() + b' '*FRAME)
        except OSError:
            self.lost += 1

    def event(self, action, ms):
        self.send(action=action, ms=ms)

    def report(self, stats, tail=False):
        self.send(report=stats, tail=tail)

    def __exit__(self, kind, value, tb):
        self.send(end=True, failed=kind is not None, lost=self.lost)
        self.tx.close()
        try:
            self.child.wait(timeout=3)
        except subprocess.TimeoutExpired:
            self.child.kill()
            self.child.wait()
        if self.child.returncode or self.lost:
            print("Monitor incomplete. Check the original reader report.", file=sys.stderr)


def render(directory, mode):
    page = Page(directory, mode)
    last = 0
    with socket.socket(fileno=0) as channel:
        while True:
            msg = channel.recv(8192)
            if not msg:
                page.data["state"] = "Interrupted"
                break
            if len(msg) == FRAME:
                page.frame(msg)
            else:
                item = json.loads(msg[1:])
                if "end" in item:
                    reports = page.data["reports"]
                    if (item["lost"] or not reports or any(r.get("monitor_dropped") for r in reports)
                            or (len(reports)>1 and reports[-1]["status"]!="ok")):
                        page.data["state"] = "Incomplete"
                    elif reports[0]["status"] in ("thermal","thermal_counter"):
                        page.data["state"] = "Trip recorded"
                    else:
                        page.data["state"] = "Stopped" if item["failed"] or reports[0]["status"]!="ok" else "Finished"
                    break
                if "report" in item:
                    report = item["report"]
                    page.data["reports"].append(report)
                    if not item["tail"] and page.rows and report["status"] in ("thermal","thermal_counter"):
                        page.data["events"].append(dict(action="trip", elapsed_ms=page.rows[-1][0]))
                elif page.base is not None:
                    page.data["events"].append(dict(action=item["action"],
                                                    elapsed_ms=item["ms"]-page.base/1e6))
            if time.monotonic()-last >= .45:
                page.save()
                last = time.monotonic()
    page.save()


if __name__ == '__main__':
    if len(sys.argv)==4 and sys.argv[1]=='--listen':
        render(Path(sys.argv[2]), sys.argv[3])
    else:
        ap = argparse.ArgumentParser(description="Review a saved passive tail offline")
        ap.add_argument("tail", type=Path)
        ap.add_argument("--monitor", type=Path, required=True, metavar="DIR")
        args = ap.parse_args()
        with args.tail.open('rb') as f:
            blob = f.read(4_000_001)
        if len(blob)>4_000_000:
            ap.error("file too large")
        proc = subprocess.run([HERE / 'stx','--replay-tail'], input=blob,
                              capture_output=True, timeout=5)
        stats = json.loads(proc.stderr)
        if proc.returncode:
            ap.error(stats['status'])
        export(args.monitor, blob, "Tail replay", [], stats)
