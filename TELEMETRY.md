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
- `peak_mW` contains 16 calculated channel peaks. The maxima may occur at different times. Never add them to estimate total power. `empty_temp` counts zero or missing individual temperatures in fresh samples. No individual core temperature is inferred.
- `peak_mC` follows sensor path order. Limits are experiment-specific and intentionally conservative. Tctl 65 °C, three consecutive samples at 60 °C, edge 55 °C, SSD 50 °C or a thermal counter increase end this observer with a failure status. Stopping the observer does not stop any other process.
- CPU time covers this process alone. Measurements may perturb the system and samples taken by another reader at a different phase can differ. The exact channel-to-CPU map must be verified for each machine.
