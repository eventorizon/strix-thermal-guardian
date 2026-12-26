# Temperature thresholds and stop conditions

The Linux reader samples at 40 Hz in guard mode. It validates each frame before forwarding it through a pipe. Python checks freshness against the monotonic clock. Two cool frames are required before launch. The child starts in a separate session with standard input closed and asks Linux to kill it if its supervisor dies. Executing a privileged file can clear that setting.

| Signal | Refuse start above | Pause after 500 ms at or above | Pause immediately at or above | Resume at or below | Reader abort at or above |
|---|---:|---:|---:|---:|---:|
| CPU Tctl | 54 °C | 57 °C | 59 °C | 54 °C | 65 °C or three consecutive frames at 60 °C |
| GPU edge | 48 °C | 51 °C | 54 °C | 48 °C | 55 °C |
| NVMe Composite | 45 °C | — | — | — | 50 °C |

For short inference tests we added an optional `--early` setting. A GPU can keep working through queued commands after Linux stops the host process. The earlier pause leaves more room for that delay. CPU Tctl and GPU edge must start at or below 48 and 45 °C respectively. The same values apply on resume. The half-second thresholds are 50 and 47 °C, and immediate pauses start at 52 and 49 °C. All reader cutoffs and SSD checks stay in force. You can compare the two settings with `python3 -B guardian.py --demo --early`.

## Stable recovery

After a pause both channels must stay at or below their resume thresholds across at least two readings spanning 20 ms or more. A gap above 60 ms or a warm sample resets that check. The first hold lasts at least 70 ms. If another pause starts within 130 ms of a resume, its minimum duration rises to 145 ms, then 245 ms on the next rapid return. It stays there until the process runs longer than 130 ms before another pause. Minimum durations are checked on each frame. At 40 Hz they typically take 75, 150 and 250 ms.

The waiting rule applies only to release. Hard limits remain active during a pause, and a hot frame immediately after release can pause the job again. The entire hold counts against the time budget.

These conservative experimental settings keep the original reader cutoffs. They are specific to this preview and do not describe the manufacturer's limits. Each channel has an independent timer. Both CPU and GPU must cool before resuming. A cold sample resets that channel's timer. A long pause consumes the job budget.

An increase in PROCHOT, THM_CORE, THM_GFX or THM_SOC ends the observation. Power counters are reported separately. A pipe timeout or frame age of 450 ms, invalid data, a failed reader or an expired job budget ends the guarded job. Scheduling and signal delivery can delay intervention. Read-only mode merely ends observation. Replay validates the entire input before producing policy events and rejects invalid traces.

For a local capture use `python3 -B observe.py --fast --seconds 3 --raw sample.bin`. Replay it with `python3 -B guardian.py --replay sample.bin`. Use a new filename each time. Keep recordings private.

Reference material includes [Linux k10temp](https://docs.kernel.org/hwmon/k10temp.html) and [AMDGPU telemetry](https://docs.kernel.org/gpu/amdgpu/thermal.html).
