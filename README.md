# Strix Thermal Guardian

**A Linux experiment for short, single-process workloads on AMD Strix Halo.** Watch CPU, integrated GPU and SSD temperatures, inspect 16 power channels and pause a disposable job when a temperature stays high. The offline demo works without AMD hardware.

A single high reading used to end one of our inference tests. We wanted to distinguish a brief spike from a sustained rise and keep a record of what triggered each decision.

## Offline replay

Use Python 3.10+, Make and a C11 compiler on a little-endian Linux or macOS machine. No Python packages or account required.

```sh
make test
make demo
```

The demo feeds 121 synthetic frames through the C reader. An isolated GPU spike at 250 ms passes. The simulated job pauses at 1,350 ms and resumes at 2,400 ms. Change the trace in `demo()` to try another pattern. Replay never starts a workload.

## Local monitor

After `make test`, try the monitor with the synthetic demo on Linux or macOS.

```sh
python3 -B guardian.py --demo --monitor demo
```

Open `demo/index.html` in your browser. Drag the slider back to 1.350 s to see the pause and then forward to 2.400 s to see the job resume. Click the chart or use the arrow keys on the slider to inspect individual samples.

![Synthetic demo showing CPU, GPU and SSD readings, a pause and a restart](monitor.png)

For live readings on a compatible Linux machine, run this as an ordinary user in a private folder with the build. Use a new directory and a fresh filename each time.

```sh
python3 -B observe.py --fast --seconds 30 --monitor session --tail after.bin --adaptive-tail
```

Open `session/index.html` while the reader runs. The page refreshes about once a second. When the run's finished you can keep the file and look at individual readings offline. The bars underneath the chart show calculated power for each CPU core in watts. The monitor runs locally without a web server or external scripts. Keep the page and the recordings private.

A thermal trip ends observation with a nonzero exit code. Only a trip creates the optional `after.bin` recording. Guardian waits for five seconds of quiet on the thermal counters, up to **15 seconds from the trip** by default. To inspect that recording later, run `python3 -B monitor.py after.bin --monitor review` and open `review/index.html`.

The supervisor also accepts `--monitor DIR` before the command separator. Its display marks pauses and restarts. A slow display can miss copies of samples. Check **Display drops** for missed copies and **Skipped** for sampling intervals missed by the reader. Use the original reader report to evaluate the run.

## Checking a trace

Run `python3 -B audit.py --demo` for a JSON report. It lists the time of each temperature peak, gaps above 55 ms, proposed pauses, minimum holds and returns to pause within 55 ms of release. An open pause at the end stays open in the report.

For a short read-only recording on a compatible Linux machine, run the two commands below from a private folder containing the build. Use a fresh filename. Only run the audit if the first command succeeds.

```sh
python3 -B observe.py --fast --seconds 5 --raw sample.bin &&
python3 -B audit.py --early --raw sample.bin
```

The audit simulates decisions on recorded samples. It never signals a process. Use fast recordings here because standby sampling deliberately spaces readings further apart. Keep the binary file private.

For two seconds of passive recording after a thermal trip, add `--tail after.bin` to the observer or supervisor before the command separator. For a fixed ten seconds, use `--tail after.bin --tail-seconds 10`. Add `--adaptive-tail` to stop earlier once the thermal counters have stayed flat for five seconds. In adaptive mode the duration sets the upper limit. See [timing and replay](TELEMETRY.md#recording-after-a-thermal-trip).

## On a compatible Linux machine

Start with read-only observation as an ordinary user.

```sh
python3 -B observe.py --seconds 10
```

Check for an `ok` report. The live reader expects one AMD 1002:1586 device, a 264-byte gpu_metrics v3.0 record, one k10temp Tctl, the matching amdgpu edge sensor and a unique NVMe Composite sensor. Multiple matching drives cause a refusal. Keep firmware protections enabled. Do not change system permissions to force a match.

To exercise the supervisor with a harmless child process, run

```sh
python3 -B guardian.py --guard --seconds 4 -- /bin/sleep 1
```

**Use only disposable, noninteractive, single-process jobs.** The supervisor can kill its child immediately on error, overheating, interruption or timeout. Files under modification could be lost. Child processes spawned by your command are outside its control. Avoid shells, servers, privileged commands and work that writes data. A pause can leave locks held and GPU work already queued can continue. Hardware protection remains essential.

The guard takes a wall-clock budget of 1–60 seconds (default 10), including pauses. It sends SIGSTOP and SIGCONT only to the direct child. It never attaches to an existing PID. It writes decisions and reader statistics to stderr and leaves stdout to the child. Zero indicates successful completion with a valid reader report. Treat other outcomes as incomplete.

## GMKtec EVO-X2 measurements

The original reader was checked against 18 recordings from one Ryzen AI Max+ 395 with Radeon 8060S. Across 23,885 frames we counted 23,617 distinct driver exports and 268 repeated reads. All 377,872 per-core temperature positions were empty. The 16 channels we can report per core are **calculated power in mW**. CPU Tctl and GPU edge are separate temperature measurements.

On a 256-token NemoChonk request we recorded 44 pauses, including 34 within 55 ms of a restart. With stable recovery we recorded five pauses on the same text. Elapsed time rose from 4.68 to 4.87 seconds. The [inference report](INFERENCE.md) covers both run orders, results on Qwen and gaps in two recordings. We used the public reader and `--early` policy with a private pipe adapter for inference. The command-line supervisor itself was tested with a sleep process.

To check the decisions against the recorded temperatures, run `python3 -B verify_trace.py`. No GPU or model files are required.

[Policy and failure modes](POLICY.md) · [Reader and replay format](TELEMETRY.md) · [Contributing](CONTRIBUTING.md) · [Security](SECURITY.md)

Experimental preview 0.1.0-rc4. GPL-2.0-or-later. See [COPYING](COPYING). Developed by Luca De Marini with Nilo (OpenAI Codex). AI assistance included implementation, documentation and tests.

[![Buy me a coffee?](coffee.svg)](https://buymeacoffee.com/lucadarkmah)
