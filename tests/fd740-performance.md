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
| `A740_FD_MERGE_WGL` | 0 | Set to 1 to let private DXGI slots share a submit until the explicit producer flush |
| `A740_FD_CLEAR_SYSMEM` | 0 | Set to 1 to try A7xx zero-draw full depth clears in SYSMEM, optionally with color zero |
| `A740_FD_BANDWIDTH` | 1 | Additional SYSMEM decisions using completed sample counts |
| `A740_FD_Z32_UBWC` | 1 | UBWC for private A740 Z32F textures |
| `A740_FD_Z32_LRZ` | 1 | LRZ for the same textures, independent of UBWC |
| `A740_FD_THREADED_SUBMIT` | 1 | WGL flush time, client waits and presenter backpressure with one MSM worker and eight queue slots |
| `A740_FD_TC` | 0 | Experimental Gallium threaded context in place of GLThread. Requires `GALLIUM_THREAD` enabled |
| `A740_FD_SMALLPASS_SYSMEM` | 1 | Set to 0 to disable the cleared-pass shortcut |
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

## Rounds 4 and 5 on WIN-SHENG

Compare steady windows at each resolution. Divide event counts by the
number of producer waits. The new fields are counts only. Zero fields
are omitted. Check both the FD and KMD versions when comparing builds.

* **Submit boundaries.** Each `kick_*` counts one detached group. Compare
  their sum with `46`, allowing for the submit worker crossing a window
  boundary. `kick_frame` is the end-of-frame flush. `kick_fence` is another
  fence-returning flush, which can include a shared-context GL sync or a
  WGL unbind. `kick_flush` is a flush without a returned fence.
  `kick_poll`, `kick_wait` and `kick_bo` distinguish a zero-time poll,
  a timed or infinite wait, and an explicit DRM fence flush.
  `kick_shared`, `kick_fd`, `kick_pipe` and `kick_limit` cover implicit
  sharing, output fence FDs, pipe changes or pipe flushes, and merge limits.
  `merge_wgl` counts eligible BO encounters, including those in groups
  that end for another reason. Round 5 defaults to separate submissions.
* **Copy runs.** Compare `copy_start` and `copy_join` with `buf_blit`.
  One start and three joins indicate four copies recorded together.
  Immediate copies report the first rejection. `copy_source` means neither
  a persistent source nor a private write-staging candidate. `copy_draw`
  means a draw batch is current. `copy_barrier` means the nondraw slot
  has a fence or barrier. `copy_busy` covers resource dependencies,
  another nondraw operation or a discontinuous sequence. `copy_guard`
  covers alias, sharing, size, query, sync or option restrictions.
  Framebuffer switches, draws, compute and fresh 2D texture blits end a run.
* **Render mode.** `gm_*` fields overlap and only count actual GMEM passes.
  `clear`, `restore`, `blend`, `depth` and `zstore` indicate clears,
  loads, single-target blending, depth testing and a depth resolve bit.
  `small` counts fewer than five draws, `many` more than eight, and
  `subhd` fewer than 1920 × 1080 pixels. `other` includes multiple or
  missing color slots, MSAA, framebuffer reads, stencil or logic ops.
  `ubwc0` spans both modes and indicates compression on color slot zero.
  `sys_bw` counts additional bandwidth selections before debug overrides.
  Two comparable completed results from the same FBO are required.
  `sys_bw_z` is the subset with a depth store. Set `A740_FD_BANDWIDTH=0`
  to isolate the tuner. The cleared-pass shortcut runs first and needs a
  color clear, a depth clear if testing depth, no restore, no blending,
  and at least 1920 × 1080 pixels. A depth store alone is allowed.
* **Depth and stencil.** The bandwidth path requires one color target
  and one draw subpass. With depth testing or a Z/S clear, it requires
  1–4 draws and normally caps peak passed samples at half the framebuffer area.
  See Round 6 below for the A7xx exception.
  A multi-draw counts once and failed depth tests are invisible to ZPASS.
  The model charges for packed partial clears and discounts GMEM traffic
  by half on uncleared Z/S passes where binning can skip empty tiles.
  `gm_zsmall` counts 1–4 draws with a depth store. `gm_zero` separates
  zero-draw batches within `gm_small`. `gm_zclear` and `gm_zrestore`
  count depth clears and loads independently of `gm_other`.
  The overlapping parts of `gm_other` are `gm_mrt` (more than one color
  slot), `gm_nocolor` (zero slots), `gm_msaa`, `gm_fbread`, `gm_stencil`
  (test enabled) and `gm_logicop`. A6xx tracks logic ops here only for
  a single color slot.
* **Wait interpretation.** Mesa polls a GL sync before a blocking wait.
  The FD `client` timer covers nonzero-timeout Gallium fence finishes with
  a context. It can overlap `producer` and includes worker time. A missing
  FD timer on Zink gives no measurement of Zink client waits. Neither the
  GL queue depth nor the identity of an individual pass is in these totals.
  Compare `47` with the sum of `wait_ctx` (Gallium with a context),
  `wait_noctx` (including the DXGI producer wait) and `wait_drm` (direct
  DRM callers such as blocking BO prep). These count entries to MSM waits
  after polls, completed fences and submit errors have returned. Window
  boundaries can shift counts because ESC records calls on completion.
  The two-job queue waits on a condition variable tracked by `full`.

## Round 7 on WIN-SHENG

Install the Round 7 native DLL and use the Round 6 procedure below with
an `mc_r7` output directory and run labels. At both resolutions run
`00, 01, 01, 00` first. The digits select clear and bandwidth respectively.
Keep `A740_FD_MERGE_WGL=0` and leave forced modes off. Round 6 measured
5.27 ms/frame with the clear shortcut and 5.15 without it at 3048 × 2032.
The default now keeps zero-draw depth clears without a color clear in
GMEM, even if the history average is below 500 samples. Check for about
two such passes per frame and no `sys_clear`. Use `11` only as a separate
clear comparison. Repeat the Zink control and visual checks below.

* With `TOPAZ_ESCLOG=1`, confirm `at_fence_seen` advances in one steady
  context, `at_processed` is positive and `at_pending` stays bounded.
  Fence and pending are the last context's values after draining completions
  and before queuing the new result. Processed counts completions across
  contexts for the window. ESC omits zero values. A growing queue with a
  stationary fence calls for checking writeback before changing policy.
* Compare `sys_bw`, `sys_bw_z`, `gm_zsmall`, `bw_rej_matches`, producer
  time and waits per frame with bandwidth off and on. Both modes collect
  results. If completions flow but matches still fail with bandwidth on,
  trace per-FBO pass signatures and check whether the five-result history
  evicts matching samples before two accumulate. Test a longer history
  only if the trace shows eviction.
* On tiled passes with a depth/stencil attachment, `at_z_ubwc` checks
  compression at the bound mip and `at_z_lrz` counts batches that enabled
  LRZ for at least one draw. `at_z32` counts Z32F views with or without
  stencil and `at_z24s8` counts packed Z24S8. These counts overlap.
  Check scenes with occlusion queries and resize for depth artifacts.

## Round 8 on WIN-SHENG

Run real Minecraft 26.3 with the Round 8 native DLL and a fresh process for
each pair. Use the same world, route, render distance and presentation settings.
Keep `A740_FD_MERGE_WGL=0`, `A740_FD_CLEAR_SYSMEM=0`, `A740_FD_BANDWIDTH=1`
and leave `FD_MESA_DEBUG` unset. Repeat at 3048×2032 fullscreen and
1920×1080 windowed. Use the same warmup and measurement windows for every run.

| Run | `A740_FD_Z32_UBWC` | `A740_FD_Z32_LRZ` | Expected allocation events for eligible Z32F |
| --- | --- | --- | --- |
| 00 | 0 | 0 | Neither |
| 10 | 1 | 0 | `z32_ubwc_alloc` |
| 01 | 0 | 1 | `z32_lrz_alloc` |
| 11 | 1 | 1 | Both |

With `TOPAZ_ESCLOG=1`, retain startup and resize logs for allocations.
Zero counters are omitted. Check steady-state FPS, frame times, 46/47 and
`at_fence_seen`. A matching compressed depth copy should increment
`z32_copy_native` without a `z32_demote`. Incompatible views and late exports
can demote. `lrz_draw_valid` counts Z32 draw calls with LRZ enabled,
`lrz_draw_write` counts the write-enabled subset, and `lrz_inval_copy` counts
valid-to-invalid transitions from copies or blits. Multi-draw counts once.
The older `at_z32` includes combined depth/stencil views.

Compare terrain occlusion, water, translucent objects and the HUD before
and after resize. Stop on missing geometry, flicker, GPU faults or stalls
and restart at 00. For LRZ artifacts repeat the failing pair with
`FD_MESA_DEBUG=nolrzfc` to isolate fast clears. Check both normal and
reversed depth, direction changes, depth copies and readback. Only full
0.0 and 1.0 clears revalidate Z32 LRZ.

## Round 6 on WIN-SHENG

Use the Round 5 `RunMc` function with the Round 6 native DLL installed,
the output directory changed to `C:\Users\Public\fdpk\mc_r6` and the old
DLL swap omitted. Replace just the calls inside the benchmark's `try` block.
Run on an idle test machine since the existing harness stops Java processes.
Keep its options backup, disposable world, cleanup and 18 s warmup plus
18 s sampling. The harness derives FPS from ESC producer counts, so these
comparisons all use tracing. Leave forced GMEM and SYSMEM off.

```powershell
$base = @('TOPAZ_ESCLOG=1','A740_FD_MERGE_WGL=0')
foreach ($mode in 'nat','1080') {
    $fs = $mode -eq 'nat'
    if ($fs) { $w = 3048; $h = 2032 } else { $w = 1920; $h = 1080 }
    foreach ($pair in '00','10','11','01') {
        $flags = $base + @("A740_FD_CLEAR_SYSMEM=$($pair[0])","A740_FD_BANDWIDTH=$($pair[1])")
        RunMc "mc_r6_fd_${mode}_$pair" 'freedreno' $w $h $fs $flags
    }
    RunMc "mc_r6_zink_$mode" 'zink' $w $h $fs @('TOPAZ_ESCLOG=1')
}
```

Compare 00 with 10 and 01 with 11 for the clear shortcut. Compare 00 with
01 and 10 with 11 for bandwidth. Both switches off still leaves Mesa's
history tuner and the earlier small-pass shortcut enabled. Repeat in
reverse order to check drift. Compare average and median FPS, producer
time, 46/47, client waits, and per-frame counts. Inspect sky, terrain,
water, HUD and depth occlusion, including after resize.

* **Clears.** `sys_clear` counts actual SYSMEM shortcut passes.
  `sys_clear_zonly` counts the subset with no color slot. Compare against
  `gm_zero`, `gm_nocolor`, `gm_zclear` and `gm_zstore`. Only the subset
  counter directly measures the overlap. Zero draws already skips hardware
  binning. Direct A2D clears avoid per-tile execution and stores. They still
  write the surface. LRZ prologue and UBWC flag programming stay in fd6.
  For tiled zero-draw depth clears, `clear_rej_partial` indicates packed
  D24S8 with stencil to preserve. Other suffixes cover fast-clear state
  (`fast`), restore/resolve or reason masks (`mask`), samples, layers or
  attachments (`fb`), and unsupported views or separate stencil (`format`).
  Rejected clears keep the original tuner, including its low-sample rule.
* **Short depth stores.** Each `bw_rej_*` reports the first failed check
  for a pass that ended up in `gm_zsmall`. Compare their sum with
  `gm_zsmall` in steady state. `screen` includes unsupported reason bits
  such as FB read. `msrt` is a color surface sample override. `history`
  means no FBO history object, while `matches` means fewer than two matching
  completed results among the last five. `off` means bandwidth disabled.
  `low_cost` and `high_cost` check the initial cost bounds. `ops` checks
  against the tracked blend and depth operations. `peak` exceeds one
  framebuffer of passed samples. `half` exceeds the half-frame cap.
  On A7xx only, uncleared depth-tested passes restoring and storing **both**
  color zero and depth can exceed half. `bytes` fails the full traffic
  comparison. `discount` fails only after halving estimated tile traffic.
  With 4-byte color and depth the resulting limits are 81.48% opaque and
  61.11% blended. Check `sys_bw_z` and confirm `gm_many` stays stable.

For host tests, use a temporary copy of Mesa 3b45ed48 with the common
Turnip changes and the native patch. The four patch inputs changed by
the common script are `freedreno_bo_cache.c`, `stw_ext_swapinterval.c`,
`stw_framebuffer.c` and `stw_st.c`. The KMD source extraction tests
accept `--kmd`. KMD revision `c55374d` works for both
`test_ubwc_submit.py` and `test_fd740_waits.py`.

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
