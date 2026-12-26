# SPDX-License-Identifier: GPL-2.0-or-later
"""Recheck both published datasets and measure repeated pauses offline."""
import csv
from itertools import groupby
from pathlib import Path

from guardian import Policy


def key(row):
    return row["model"], int(row["series"]), int(row["case"])


class Baseline(Policy):
    """RC1 release rule for the recorded CSV only. Never controls a process."""

    def step(self, t, cpu, gpu, ssd):
        if self.last is not None and not 0 < t - self.last < 500:
            raise ValueError("invalid sample interval")
        self.last = t
        if not (0 < cpu < 65000 and 0 < gpu < 55000 and 0 < ssd < 50000):
            raise ValueError("sensor or hard limit")
        for i, hot in enumerate((cpu >= self.dwell[0], gpu >= self.dwell[1])):
            if not hot:
                self.since[i] = None
            elif self.since[i] is None:
                self.since[i] = t
        if self.paused:
            if cpu <= self.cool[0] and gpu <= self.cool[1]:
                self.paused = False
                return "resume"
        elif cpu >= self.immediate[0] or gpu >= self.immediate[1] or any(
                start is not None and t - start >= 500 for start in self.since):
            self.paused = True
            return "pause"
        return "hold" if self.paused else "run"


def check(summary, trace, version):
    items = list(summary)
    expected = {key(row): row for row in items}
    if len(items) != 12 or set(expected) != {
            (name, s, i) for name in ("Qwen", "NemoChonk")
            for s in (1, 2) for i in range(1, 4)}:
        raise ValueError("incomplete set of measurements")
    decisions = pauses = rebounds = gaps = 0
    worst = 0
    for run, rows in groupby(trace, key=key):
        item = expected.pop(run)
        policy = version(early=True)
        n = count = rapid = 0
        peak = [0, 0, 0]
        last = last_resume = None
        for row in rows:
            temps = [int(row[name + "_mC"]) for name in ("cpu", "gpu", "ssd")]
            ms = float(row["ms"])
            if last is None and ms != 0:
                raise ValueError("missing first frame")
            if last is not None:
                worst = max(worst, ms - last)
                gaps += ms - last > 55
            last = ms
            action = policy.step(ms, *temps)
            if action != row["decision"]:
                raise ValueError(f"{run} decision mismatch at {ms} ms")
            if action == "resume":
                last_resume = ms
            if action == "pause":
                n += 1
                rapid += last_resume is not None and ms - last_resume <= 55
            count += 1
            peak = list(map(max, peak, temps))
        if n != int(item["pauses"]) or policy.paused:
            raise ValueError(f"{run} pause count or final state")
        if not 0 <= int(item["frames"]) - count <= 2:
            raise ValueError(f"{run} frame count")
        for value, name in zip(peak, ("cpu", "gpu", "ssd")):
            if value > round(1000 * float(item[name + "_C"])):
                raise ValueError(f"{run} peak exceeds reader report")
        print(*run, count, "decisions,", n, "pauses,", rapid, "quick returns to pause")
        decisions += count
        pauses += n
        rebounds += rapid
    if expected:
        raise ValueError("missing trace")
    print(f"{decisions} decisions, {pauses} pauses, {rebounds} quick returns to pause")
    print(f"{gaps} frame gaps over 55 ms, longest interval {worst:.2f} ms")
    return decisions, pauses, rebounds


if __name__ == "__main__":
    root = Path(__file__).resolve().parent
    for label, src, version in (("RC1", root / "baseline", Baseline), ("RC2", root, Policy)):
        print(label)
        with (src / "measurements.csv").open() as summary, (src / "trace.csv").open() as trace:
            check(csv.DictReader(summary), csv.DictReader(trace), version)
