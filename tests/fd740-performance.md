# Native Freedreno WGL performance checks

Use a fresh process for each run. Change one switch at a time. Keep the
resolution, present interval, GLThread setting and input geometry fixed.
Collect FPS with tracing off, then repeat with `TOPAZ_ESCLOG=1` for diagnosis.

| Variable | Default | What to compare |
| --- | --- | --- |
| `A740_FD_STREAM_SNAPSHOTS` | 1 | Vertex snapshots and TC inline stream writes |
| `A740_FD_GLTHREAD_SUBDATA` | 1 | Large CPU uploads retained by GLThread |
| `A740_FD_WIDE_BLIT` | 1 | Aligned A7xx 16-byte buffer copies in MC2 and MC4 |
| `A740_FD_STREAM_COMPARE` | 1 | W3 identical and changing vertex data, including a one-byte change at the end |
| `A740_FD_BATCH_UPLOADS` | 1 | MC2 buffer copies per nondraw batch and command buffers per submit |
| `A740_FD_THREADED_SUBMIT` | 1 | WGL flush time, client waits and presenter backpressure with one MSM worker and eight queue slots |
| `A740_FD_TC` | 0 | Experimental Gallium threaded context in place of GLThread. Requires `GALLIUM_THREAD` enabled |
| `A740_FD_SMALLPASS_SYSMEM` | 1 | Set to 0 to restore the usual autotuner for eligible small passes |
| `A740_FD_SYSMEM_MAX_DRAWS` | 8 | Existing small-pass limit, with a hard ceiling of 32 |

For a Round 2 performance baseline, turn off the first three switches
and leave TC off. The destination range tracking fix remains active.
Check image output, resize, teardown and sync status
alongside throughput. A zero-time poll can time out while MSM is submitting.
A failed submit must remain an error even if a later GPU fence completes.

## Reading the samples

Each ESC line aggregates the process for roughly one second. McSim runs 20 warmup and
180 measured frames per case. MutCheck uses 30 and 240. Run each case long enough to
capture full steady-state windows. Exclude startup and workload transitions.
Counts for `gmem`, `sysmem` and `nondraw` describe Gallium batches. Multiple
batches can share one MSM submit (`46`). Both the GL client and the presenter
can wait (`47`) on the same work. `producer` measures elapsed time inside
the DXGI worker's fence wait. `full` measures backpressure on its two job
slots. GPU timestamps are needed to compare GPU execution time.

* **W3.** The draw always reads the first 340 vertices. Each update
  writes 4,080 bytes at a 4,096-byte stride. The changing float depends
  on `(fr + d) & 3`, so each slot repeats within a frame. Also test
  changing the value at every wrap, as in `test_fd740_stream.py`.
  The 16-byte UBO changes independently.
* **Default FD.** Fresh ranges can map unsynchronized. Identical private
  stream updates still return at `unchanged`. Previously an already
  submitted busy VBO could get a staging blit. The GPU write disabled
  comparison and the next partial shadow needed the copied bytes back on
  the CPU. This is consistent with an extra submit and wait in addition to
  the presenter. Compare `buf_wait` (blocking buffer prep), `producer`,
  `buf_blit`, and `shadow` to distinguish the paths.
* **Snapshots.** The first changed partial discard colliding with a
  reader can still pay for one rename. Subsequent eligible draws take
  immutable slices of the stream uploader. Expect `snapshot` instead of
  repeated `shadow` events and no extra submits from the snapshots. The
  driver scans up to 4,096 CPU-written indices and copies up to 16 KiB
  from a single vertex binding. GPU writes, mixed bindings, unsupported
  draws, active queries, pending barriers and allocation failures fall
  back to regular FD tracking. Check image output in GMEM and SYSMEM.
* **TC.** A busy update larger than the normal 320-byte inline limit
  can become a staging copy. Each intervening FD blit depends on the
  preceding draw, flushes its own batch and breaks render-pass reuse.
  TC now queues eligible payloads up to half a TC batch inline and takes
  snapshots from the first eligible draw. The driver cannot rename
  storage behind TC. Compare `46` and `nondraw` per frame with TC on.
* **Zink.** Zink opts into GLThread uploading for positive offsets or
  oversized commands. Turnip can record multiple copies and render
  passes in a single submission. The reported 35,584 SYSMEM passes
  per second at 139 submits per second are about 256 passes per submit.
* **MC1–3.** Setup alone issues 512 buffer copies. MC1 and MC2 each add a
  framebuffer blit per frame. MC2 also issues eight staging copies before
  drawing. Expect eight `buf_blit` events for those copies even when they
  share one nondraw batch. `tex_blit` counts texture blits through the same
  A6xx RGBA path. Both timers cover recording up to the final flush decision.
  MC3 issues neither copy in its loop. Check isolated samples before
  attributing any nondraw batches to its direct draw.
* **MC4.** Same-size orphaning checks for pending or busy storage and
  either renames or empties the valid range. The BO cache probes idle
  entries without a blocking wait. With GLThread, a 128 KiB subdata
  call used to drain the worker. The new CPU allocation holds up to
  256 KiB per batch, at most 2 MiB per context. The GL call still
  executes on the worker in order. Each aligned 76,800-byte A7xx copy
  now fits one 2D blit instead of five. Keep the setup and cache flushes.
  Compare `buf_wait`, `invalidate`, `producer` and `full` separately.
  In the final TC sample 30 producer waits averaged 31.55 ms and 30
  kernel waits averaged 32.09 ms. These timers overlap. The sample
  alone cannot establish a leak or identify the GPU work responsible.

## MC4 control

The original loop copies uninitialized native memory into another mesh
chunk each frame. This can change rasterization cost throughout a run.
Keep the original result and report the fixed-mesh control separately.
Use a temporary copy of the supplied Java file and apply
[`fd740-mc4-control.patch`](fd740-mc4-control.patch) there. Compile and run
it with the same LWJGL classpath, dimensions and driver switches. The
control initializes all chunks from a deterministic mesh before timing,
then orphans and uploads 128 KiB and copies 76,800 bytes back to the same
chunk each frame. The 64 MiB CPU input allocation and initial GPU copy
are outside the timing window. Compare steady-state windows for FD with
and without TC and for Zink. If `producer` still grows with flat
`buf_wait`, capture GPU timestamps and residency events.
