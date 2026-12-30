# Sensor readings and capture format

A read-only Linux telemetry companion for AMDGPU gpu_metrics v3.0 on one Ryzen AI Max+ 395. Uses existing AMDGPU, k10temp and NVMe sysfs files. No module, register access, network, privileged helpers or service. It never writes to the driver. This is a measurement tool, with no control over hardware protection, boost, power caps, fan speeds or the workload.

## Offline checks

Run `python3 -B check.py` with a C11 compiler. This builds in a temporary directory, injects valid and invalid samples and checks the refusal paths. Replay is available on little-endian Linux or macOS. Live acquisition is Linux-only.

For an independent source check run `python3 -B abi.py /path/to/three/files`. It validates source hashes and compiles the corresponding structure definitions and copy statements for the [v7.0 public layout](https://github.com/torvalds/linux/blob/v7.0/drivers/gpu/drm/amd/include/kgd_pp_interface.h), [firmware layout](https://github.com/torvalds/linux/blob/v7.0/drivers/gpu/drm/amd/pm/swsmu/inc/pmfw_if/smu14_driver_if_v14_0_0.h) and [AMDGPU implementation](https://github.com/torvalds/linux/blob/v7.0/drivers/gpu/drm/amd/pm/swsmu/smu14/smu_v14_0_0_ppt.c). Distributions can differ.

## Bounded observation

On Linux build locally with `cc -std=c11 -O2 -Wall -Wextra -Werror -pedantic stx.c -o stx`. Run `python3 -B observe.py --seconds 10` as an ordinary user. It requires a unique matching GPU, Tctl, edge and SSD sensor. Add `--fast` for constant 40 Hz or `--raw capture.bin` to create a private recording. The Python launcher defaults to discarding raw frames and limits observations to 60 seconds. A separate 90 second deadline inside the reader is a failsafe. The program writes a JSON report. Reject incomplete sessions, including any report whose status differs from ok.

The direct C interface accepts either `--standby` or `--watch` followed by four sysfs paths in order of gpu_metrics, Tctl, edge and Composite. It writes binary frames to stdout and the summary to stderr. SIGTERM requests a clean stop. When in standby, SIGUSR1 requests fast sampling for two seconds. A rise in selected signals also keeps it at 40 Hz. Idle sampling is 8 Hz. In the trial, an independent observer checked safety in parallel. Do not rely on a polling observer to catch every excursion.

Replay one raw recording with `./stx --replay < capture.bin`. The 284-byte little-endian record has an unsigned monotonic nanosecond time, three unsigned 32-bit temperatures in millidegrees C, then a 264-byte metrics snapshot. Use a single device, boot and recording per stream. Version, length, order, freshness and counter validity are checked. The stream has no independent boot identity. Keep device and boot information separately and never concatenate files. Declines, including possible wraps, invalidate the measurement. Intervals with unchanged driver timestamp and identical data up to 20 ms count as duplicates. A frozen timestamp cannot be extended by repeated reads.

## Interpretation

- `delta` measures accumulated differences of firmware residency counters in raw PM_TIMER units. `intervals` counts consecutive refresh intervals in which that channel increased. Neither measures the number of incidents. There is no conversion to seconds. Overlap between channels is possible.
- `samples` counts frames, `fresh` counts distinct driver updates, `copies` counts byte-identical cached reads. `skipped` counts whole scheduling slots lost. `gap_ns` also captures delays within slots. A new export timestamp cannot establish that the underlying sensors refreshed at the same instant.
- `idle_confirmed` counts fresh samples with zero power on all 16 core channels. We saw 19 in 240 samples at idle on an EVO-X2. The package was still drawing about 6 W. The reader keeps those zeros. It checks package power (1,000–16,000 mW), total core power (1–1,500 mW and below package power) and the sum of the 16 raw C0 activity readings (1–250). Up to three fresh samples may qualify in a span under 100 ms. Standby switches to fast sampling to check the next reading.
- During an idle check the total was 1,601 mW. For an isolated zero with a total of 1,501–2,000 mW, the reader withholds the sample from the job controller. It only waits for confirmation when C0 sums to 1–100, CPU is below 48 °C and both GPU and SSD are below 45 °C. The package limits still apply. The next fresh sample must arrive within 60 ms with a nonzero core channel, a valid package reading and total core power back in the lower range. See `power_recovered` for the count. If the recording ends first, the check fails. These bounds are experimental.
- During one pause, all 16 core channels read zero while the APU still reported 28.705 W. Graphics accounted for 17.488 W of that reading. The package and graphics fields use time filters. The reader now checks both values against the previous fresh sample before waiting for a single confirmation. Above 16 W, both must fall. The previous package reading must be at most 120 W. Above 45 W we also check that graphics accounts for more than half of both readings and that the previous total core power was 1–1,500 mW. The difference between package and graphics must be at most 16 W and greater than total core power. That difference includes other components. Do not treat it as CPU power. The same temperature and C0 limits as for the isolated sample apply, with total core power at most 1,500 mW and each interval at most 60 ms. If package power stays above 16 W at confirmation, the same decay checks apply. No unconfirmed sample can trigger a resume.
- A `power` stop reports `power_reason` and the rejected record in `power_frame_hex`. For an unresolved transition, `pending_frame_hex` holds the earlier reading. In `rejected`, code 1 precedes a missing channel index (zero-based), code 2 precedes package power, total core power, C0 sum and run length, and code 3 marks an unresolved transition. Check the raw measurements before sharing a report.
- `peak_mW` contains 16 calculated channel peaks. The maxima may occur at different times. Never add them to estimate total power. `empty_temp` counts zero or missing individual temperatures in fresh samples. No individual core temperature is inferred.
- `peak_mC` follows sensor path order. Limits are experiment-specific and intentionally conservative. Tctl 65 °C, three consecutive samples at 60 °C, edge 55 °C, SSD 50 °C or a thermal counter increase end this observer with a failure status. Stopping the observer does not stop any other process.
- CPU time covers this process alone. Measurements may perturb the system and samples taken by another reader at a different phase can differ. The exact channel-to-CPU map must be verified for each machine.

## Recording after a thermal trip

Use a fresh private path for each run. For a fixed window add `--tail-seconds N` with `--tail` to select 1–60 whole seconds. The default is 2. This window starts at the thermal trip and is independent of the workload budget.

```sh
python3 -B observe.py --fast --seconds 10 --raw before.bin --tail after.bin --tail-seconds 5
python3 -B guardian.py --guard --seconds 4 --tail child-after.bin --tail-seconds 10 -- /bin/sleep 1
```

A thermal trip still returns a failure. The original reader stops immediately. The supervisor kills and reaps any remaining direct child before starting a separate read-only process. An observer has no control over external workloads. Ordinary pauses, timeouts, missing sensors and normal exits do not start a tail.

The separate file starts with the triggering 284-byte frame. This frame also ends the observer's raw file. Count it once when joining recordings. The diagnostic reader aims for 40 further samples per second at 25 ms intervals, ending at the first sample at or after the requested duration from the trigger. In fixed mode later thermal events never restart the clock. ABI, sensor validity, gap, stale data and counter checks still apply. The diagnostic reader has no worker channel.

Check `tail.requested_seconds`, the elapsed time between the first and last frame, skipped samples and the nested tail status before interpreting the file. A late start, invalid frame, existing path or I/O error can leave a partial or missing trace. The original trip remains a failure even when the tail succeeds. Keep the original JSON report with the trace. Use `./stx --replay-tail < after.bin` to check the captured frames and compute deltas relative to the trigger. Replay alone cannot establish that the full window was recorded.

### Adaptive recording

On the EVO-X2 we saw THM_CORE rise again after 3.225 seconds without a change. To keep recording through gaps like that, use a five-second quiet interval. Both commands below use the same timing rule.

```sh
python3 -B observe.py --fast --seconds 20 --tail trace.bin --adaptive-tail
python3 -B guardian.py --guard --seconds 4 --tail child.bin --adaptive-tail --tail-seconds 12 -- /bin/sleep 1
```

With `--adaptive-tail`, the maximum defaults to fifteen seconds. Set it to any whole number from 5 through 60 with `--tail-seconds`. The trigger starts both clocks. Each increase in PROCHOT, THM_CORE, THM_GFX or THM_SOC restarts the quiet clock. Power counters SPL, FPPT and SPPT leave it alone. The maximum stays anchored to the trigger. Guardian checks the current sample before deciding whether to end the capture. The final sample lands on or just after the deadline, subject to scheduling and the 25 ms sampling interval.

Read the nested `tail.status` first. For successful recordings `tail.stop_reason` reports `quiet` after five seconds with no further thermal counter advance, or `cap` if the limit arrives sooner. If both conditions hold on the same frame, quiet takes precedence. The fields `quiet_ns` and `cap_seconds` give the observed quiet interval and the configured maximum. A quiet counter alone cannot establish that the hardware cooled down. Recording has no authority to restart a child or clear a thermal failure.

Use `./stx --replay-adaptive 10 < trace.bin` to evaluate an existing trace with a ten-second limit. Replay stops at the first qualifying sample. An early end of file yields an incomplete result. Use `--replay-tail` to inspect the entire file independently.
