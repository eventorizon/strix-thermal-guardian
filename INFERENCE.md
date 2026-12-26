# The 44 pauses in the drawing register

We asked NemoChonk to continue a fictional register of technical drawings. The first version of Guardian paused the job 44 times in 4.68 seconds. On 34 occasions it paused again within 55 milliseconds of resuming. Three GPU readings from the [original recording](baseline/trace.csv) show how it happened.

| Time from first frame | GPU edge | RC1 decision |
| ---: | ---: | --- |
| 1.375 s | 47 °C | Pause after half a second at or above 47 °C |
| 1.400 s | 42 °C | Resume on the first cool reading |
| 1.425 s | 49 °C | Pause immediately |

RC2 waits for a second cool reading. If the temperature rebounds just after a restart, it adds time to the next hold. A new pause can still happen on the very next sample. The [temperature thresholds](POLICY.md) stayed the same.

## New runs on the same computer

We ran each model on three [Italian records](workload.txt), first with Qwen going first, then with NemoChonk going first. Each revision produced 2,886 output tokens across 12 requests. On the drawing register, NemoChonk reached the 256-token limit in every run.

| Drawing register, NemoChonk | Pauses | Time on hold | Elapsed | Peak GPU |
| --- | ---: | ---: | ---: | ---: |
| RC1, Qwen first | 44 | 1.55 s | 4.68 s | 54 °C |
| RC2, Qwen first | 5 | 0.83 s | 4.87 s | 50 °C |
| RC1, NemoChonk first | 21 | 0.72 s | 4.10 s | 52 °C |
| RC2, NemoChonk first | 4 | 0.38 s | 4.43 s | 49 °C |

The full set shows the cost of the new rule. Both models took longer in aggregate. Qwen in particular spent more time on hold. We selected RC2 for the reduction in repeated stops.

| All requests | Pauses | Back on hold within 55 ms | Time on hold | Elapsed | Peak Tctl / GPU edge / SSD (°C) |
| --- | ---: | ---: | ---: | ---: | --- |
| Qwen RC1 | 39 | 7 | 1.01 s | 40.19 s | 47.50 / 50 / 36.85 |
| Qwen RC2 | 35 | 0 | 3.19 s | 43.05 s | 47.63 / 50 / 41.85 |
| NemoChonk RC1 | 155 | 122 | 5.78 s | 23.01 s | 48.13 / 54 / 34.85 |
| NemoChonk RC2 | 29 | 1 | 3.60 s | 25.41 s | 46.88 / 50 / 36.85 |

We count signals over the reader window, including shutdown. In the first Qwen request of the second RC2 pass one pause went out 2 ms after the engine reported completion. It accounts for 0.25 s of the 3.19 s. The RC2 CSV includes separate columns for pauses and hold time within the request. The 55 ms reporting window covers two nominal sample periods plus 5 ms of jitter. The controller itself uses 130 ms to detect a rebound.

A shorter variant with 45, 95 and 170 ms holds produced 199 pauses, 26 quick returns to pause and 78.95 seconds elapsed across another 12 requests. We dropped that variant. The runs were sequential, room temperature was uncontrolled and the file cache differed. These measurements do not establish how much the controller cooled the hardware or how fast either model would have run without it.

## Sampling gaps

The 40 Hz reader supplied 2,561 frames for RC1 and 2,721 for RC2. It missed 59 scheduled slots in RC2, all in the first Qwen request of each pass. The longest interval was 200 ms. We have no temperature readings inside those gaps. The two Qwen peaks could be underestimates. All six RC2 NemoChonk traces had zero skipped slots. None of the four thermal residency counters increased during the two complete passes of either revision.

## Setup and timing

We ran one private engine at a time on a Linux GMKtec EVO-X2 with a Ryzen AI Max+ 395 and a Radeon 8060S. The lab harness set a temporary CPU ceiling of 2 GHz. Guardian has no frequency controls. Each request started after four seconds below 38 °C on both CPU and GPU, below 45 °C on the SSD and below 16 W package power.

* Qwen3.8 Flash Next IQ3_S ran on a custom Strata HIP 0.1.94 build with deterministic execution, int8 KV, `--spec 4` and no LoRA.
* NemoChonk Nano 95B A7B Preview IQ3_S ran on Strata HIP 0.1.96 with DMTP5.
* Both engines had a 32,768-token context. Each received the same raw text completions in file order using its own tokenizer. We requested up to 256 tokens using the engine defaults. We checked the streamed IDs against the output count and rejected reported prefix reuse. Qwen stopped at 163 tokens on the drawing register.

A private adapter started the engine and waited for READY. It ran the public C reader, Python policy with `--early` and signal handler for each request with a 60-second allowance. The adapter owned the engine as its direct child and exchanged tokens over pipes. The command-line supervisor closes standard input, so it was tested separately with a sleep process. The adapter and model weights are outside this repository.

Elapsed time runs from submission to the engine’s completion message, including prompt processing and pauses. A hold is the interval between sending SIGSTOP and SIGCONT. Queued GPU work can continue. Loading and cooling time are excluded. The lab released clean file pages of the previous model before each RC2 load and in the second RC1 pass. Six early attempts ended before a complete request due to disk activity, parser errors or admission and memory checks.

## Replaying the evidence

Run `python3 -B verify_trace.py` from the repository root. The script rechecks the decisions against each revision’s recorded temperatures. It reports repeat pauses and sampling gaps. A replay cannot predict the temperatures a different controller would have produced.

* [RC1 measurements](baseline/measurements.csv) and [sensor decisions](baseline/trace.csv)
* [RC2 measurements](measurements.csv) and [sensor decisions](trace.csv)

Time starts at the first frame of each recording. Temperatures in the traces are in millidegrees Celsius. The summaries use degrees Celsius. The data omit machine identifiers, raw device records and generated text.

## A stop during prompt processing

We saw a different problem in a separate test with a 1,612-token NemoChonk prompt. At about 1.475 s Guardian asked Linux to pause the host at 49 °C GPU edge. The next readings reached 52, 53 and 54 °C while the process was on hold. The reader ended the test at 55 °C before the first output token. All four thermal counter deltas were zero. The application cutoff and firmware counters measure different things.

The controller can stop the host from submitting more work. It cannot recall work already queued on the GPU. An operator testing another workload should start with short prompts and read-only observation. A successful short run says little about a long prefill. The measurements above cover short completions only. The later stop is excluded from that table and is a reason to keep the project experimental.

## Limits of the short test

In a separate private lab test we sent the same long fictional file to each model. We used a 300 s lab budget and an independent 330 s reader deadline. The public supervisor retains its 60 s maximum. We used smaller input chunks and earlier intervention on NemoChonk after the stop described above. Qwen completed its run with the early profile after a separate run with the tighter settings timed out.

| Engine | Input tokens | Elapsed | Pauses | On hold | Returns within 55 ms | Skipped slots |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Qwen | 25,811 | 165.99 s | 584 | 92.23 s | 32 | 46 |
| NemoChonk | 21,737 | 122.38 s | 168 | 109.94 s | 49 | 163 |

These are single observations under different settings. The public CSV files cover the short test only. On long requests both processes spent more than half of the elapsed time on hold. We would keep the supervisor confined to short disposable jobs. Read-only observation is the better starting point for investigating sustained workloads.
