# SPDX-License-Identifier: GPL-2.0-or-later
"""Summarize a local fast capture or a synthetic replay. Never sends signals."""
import argparse
import json
from pathlib import Path
import sys

from guardian import Policy, demo, replay


def audit(rows, early=False):
    policy = Policy(early)
    gaps = []
    holds = []
    peaks = {}
    last = release = None
    rapid = 0
    worst = 0
    for t, cpu, gpu, ssd in rows:
        action = policy.step(t, cpu, gpu, ssd)
        if last is None:
            start = t
        else:
            gap = t - last
            worst = max(worst, gap)
            if gap > 55:
                gaps.append({"after_ms": round(last-start, 3), "interval_ms": round(gap, 3)})
        last = t
        for label, value in zip(("Tctl", "edge", "Composite"), (cpu, gpu, ssd)):
            if label not in peaks or value > peaks[label]["mC"]:
                peaks[label] = {"mC": value, "ms": round(t-start, 3)}
        if action == "pause":
            if release is not None and t-release <= 55:
                rapid += 1
            signals = []
            for i, (name, v) in enumerate((("cpu", cpu), ("gpu", gpu))):
                if v >= policy.immediate[i]:
                    signals.append(name + "_immediate")
                elif v >= policy.dwell[i]:
                    signals.append(name + "_in_dwell_band")
            holds.append({"at_ms": round(t-start, 3), "channels": signals,
                          "minimum_ms": policy.holds[policy.level], "resume_ms": None})
        elif action == "resume":
            release = t
            holds[-1]["resume_ms"] = round(t-start, 3)
    if last is None:
        raise ValueError("empty capture")
    return dict(duration_ms=round(last-start, 3), peaks=peaks, longest_gap_ms=round(worst, 3),
                gaps_above_55_ms=gaps, pauses=len(holds), returns_within_55_ms=rapid,
                still_paused=policy.paused, events=holds)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--demo", action="store_true")
    source.add_argument("--raw", type=Path)
    parser.add_argument("--early", action="store_true")
    args = parser.parse_args()
    if args.demo:
        blob = demo()
    else:
        with args.raw.open("rb") as f:
            blob = f.read(4_000_001)
    stats, rows = replay(blob)
    report = audit(rows, args.early)
    print(json.dumps(dict(synthetic=args.demo, simulated=True, early=args.early,
                          reader_status=stats["status"], **report), indent=2))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, RuntimeError, OSError) as exc:
        sys.exit(str(exc))
