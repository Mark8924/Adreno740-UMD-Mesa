# Native Freedreno WGL performance checks

Use a fresh process for each run. Change one switch at a time. Keep the
resolution, present interval, GLThread setting and input geometry fixed.
Collect FPS with tracing off, then repeat with `TOPAZ_ESCLOG=1` for diagnosis.

| Variable | Default | What to compare |
| --- | --- | --- |
| `A740_FD_STREAM_COMPARE` | 1 | W3 identical and changing vertex data, including a one-byte change at the end |
| `A740_FD_BATCH_UPLOADS` | 1 | MC2 buffer copies per nondraw batch and command buffers per submit |
| `A740_FD_THREADED_SUBMIT` | 1 | WGL flush time, client waits and presenter backpressure with one MSM worker and eight queue slots |
| `A740_FD_TC` | 0 | Experimental Gallium threaded context in place of GLThread. Requires `GALLIUM_THREAD` enabled |
| `A740_FD_SMALLPASS_SYSMEM` | 1 | Set to 0 to restore the usual autotuner for eligible small passes |
| `A740_FD_SYSMEM_MAX_DRAWS` | 8 | Existing small-pass limit, with a hard ceiling of 32 |

To reproduce the previous execution paths, set the first three switches to
0 and leave TC off. Check image output, resize, teardown and sync status
alongside throughput. A zero-time poll can time out while MSM is submitting.
A failed submit must remain an error even if a later GPU fence completes.

## Reading the samples

Each ESC line aggregates the process for roughly one second. The Java loops
run 20 warmup and 180 measured frames per case. Run each case long enough to
capture full steady-state windows. Exclude startup and workload transitions.
Counts for `gmem`, `sysmem` and `nondraw` describe Gallium batches. Multiple
batches can share one MSM submit (`46`). Both the GL client and the presenter
can wait (`47`) on the same work. `producer` measures elapsed time inside
the DXGI worker's fence wait. `full` measures backpressure on its two job
slots. GPU timestamps are needed to compare GPU execution time.

* **W3.** The Java buffer holds 340 triples of floats after `flip()`, so
  each update writes 4,080 bytes at a 4,096-byte stride. All four passes
  over 64 slots use identical data. The separate 16-byte UBO changes.
  Mesa 3b45ed48 marshals the small payload inline. For an unmapped VBO,
  `bufferobj.c` passes usage 0 to `buffer_subdata`. The default transfer
  adds `WRITE | DISCARD_RANGE`. Fresh ranges allow unsynchronized writes.
  With a pending reader and reordering, `fd_try_shadow_resource` preserves
  the other spans on the CPU, potentially copying about 63 MiB per frame
  if all 256 writes shadow. Already submitted busy buffers can instead
  stage a copy or wait. `unchanged` counts exact matches skipped on private
  CPU-written stream VBOs. `shadow` times successful buffer shadows.
  Zink opts into GLThread uploads for positive offsets or oversized commands.
  On FD that would introduce GPU copies interleaved with dependent draws.
* **MC1–3.** Setup alone issues 512 buffer copies. MC1 and MC2 each add a
  framebuffer blit per frame. MC2 also issues eight staging copies before
  drawing. Expect eight `buf_blit` events for those copies even when they
  share one nondraw batch. `tex_blit` counts texture blits through the same
  A6xx RGBA path. Both timers cover recording up to the final flush decision.
  MC3 issues neither copy in its loop. Check isolated samples before
  attributing any nondraw batches to its direct draw.
* **MC4.** With GLThread active, the 128 KiB subdata command exceeds the
  8,184-byte inline limit and calls `_mesa_glthread_finish_before`. Same-size
  orphaning can invalidate or replace the backing BO before the full write.
  `invalidate` times explicit buffer invalidation, including that reuse path.
  The benchmark copies uninitialized `memAlloc` bytes into vertex storage.
  Initialize them with a valid, repeatable mesh before comparing GMEM and
  SYSMEM. A single multi-draw already fits the small-pass threshold. Raising
  it cannot distinguish MC4 from MC3 or cover an intact 256-draw W3 pass.
