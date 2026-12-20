#!/usr/bin/env python3
"""Compile the applied Mesa and sibling KMD wait routines with a fake QPC and GPU."""
import argparse
import os
from pathlib import Path
import subprocess
import tempfile


def function(path, signature):
    text = path.read_text()
    start = text.index("\n" + signature) + 1
    return text[start:text.index("\n}", start) + 2] + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mesa", type=Path, help="Mesa tree after apply_freedreno_ogl.py")
    parser.add_argument("--kmd", type=Path, default=Path(__file__).resolve().parents[2] / "Adreno740-KMD")
    args = parser.parse_args()
    drm = args.mesa / "src/freedreno/drm"
    fd = args.mesa / "src/gallium/drivers/freedreno"
    shim = drm / "wddm/fd_wddm.c"
    msm = args.kmd / "src/msm.c"
    context = (fd / "freedreno_context.c").read_text().split("\nout:\n", 1)[1]
    inline_bos = next(line for line in (drm / "freedreno_ringbuffer_sp.h").read_text().splitlines()
                      if "struct fd_bo *inline_bos[" in line)
    source = PRELUDE.replace("/* inline BO storage */", inline_bos)
    source += function(shim, "int fd_wddm_clock_gettime(int clk, struct timespec *ts)\n{")
    source += function(drm / "msm/msm_common.h", "static inline void\nget_abs_timeout(")
    source += function(msm, "static ULONG ComputeWaitMs(")
    source += function(msm, "static ULONG SyncobjTimeoutMs(")
    source += function(shim, "static int\nsyncobj_wait_ioctl(")
    source += function(drm / "freedreno_drmif.h", "static inline bool\nfd_fence_after(")
    source += function(drm / "freedreno_ringbuffer_sp.c", "void\nfd_fence_sp_kick(")
    source += function(drm / "freedreno_pipe.c", "void\nfd_fence_flush(")
    source += function(drm / "freedreno_pipe.c", "int\nfd_pipe_wait_timeout(")
    flush = function(fd / "freedreno_fence.c", "static bool\nfence_flush(")
    if "in_dt\n{\n#ifdef FD_WDDM" not in flush:
        raise AssertionError("WDDM batch recording must remain inside the annotated fence_flush")
    source += flush
    source += function(fd / "freedreno_fence.c", "bool\nfd_pipe_fence_finish(")
    source += function(drm / "freedreno_ringbuffer_sp.c", "static unsigned\nappend_submit_bo(")
    ring = (drm / "freedreno_ringbuffer_sp.c").read_text()
    source += ring[ring.index("static unsigned merge_bo_budget"):ring.index("static bool\nshould_defer(")]
    source += function(drm / "freedreno_ringbuffer_sp.c", "static bool\nshould_defer(")
    source += BO_STUBS + function(drm / "freedreno_bo.c", "static int\nbo_sync(")
    start = ring.index("   out_fence->ufence = submit->fence;")
    source += """
static bool prepare(struct fd_submit_sp *fd_submit, struct fd_fence *out_fence) {
   struct fd_submit *submit = &fd_submit->base;
   bool has_shared = false;
   simple_mtx_lock(&fence_lock);
""" + ring[start:ring.index("   for (unsigned i = 0; i < fd_submit->nr_suballoc_bos;", start)] + """
   simple_mtx_unlock(&fence_lock);
   return has_shared;
}
"""
    start = ring.index("   current->batch_bos =")
    source += """
static void accumulate(struct fd_submit_sp *current, const struct fd_submit_sp *tail) {
""" + ring[start:ring.index("   /* Having an in fence", start)] + "}\n"
    source += "static void publish(struct pipe_fence_handle *fence, unsigned flags, int fencep) {\n"
    source += context.split("   if (fencep)\n", 1)[0] + "}\n" + TESTS
    with tempfile.TemporaryDirectory() as tmp:
        exe = Path(tmp) / "waits"
        subprocess.run([os.environ.get("CC", "cc"), "-std=c11", "-Wall", "-Werror", "-pthread",
                        "-O2", "-x", "c", "-", "-o", exe], input=source, text=True, check=True)
        for value, expected in [(None, 160), ("1", 32), ("64", 64), ("240", 240),
                                ("999", 512), ("-1", 32), ("42x", 160)]:
            env = os.environ.copy()
            env.pop("A740_FD_MERGE_BOS", None)
            if value is not None:
                env["A740_FD_MERGE_BOS"] = value
            subprocess.run([exe, str(expected)], env=env, check=True)


PRELUDE = r"""
#define _POSIX_C_SOURCE 200809L
#include <assert.h>
#include <errno.h>
#include <pthread.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#define FD_WDDM 1
#define in_dt
#define fd_wddm_trace_begin() 0
#define fd_wddm_trace_end(stage, start) ((void)(start))
#define ARRAY_SIZE(a) (sizeof(a)/sizeof((a)[0]))
#define CLAMP(x,lo,hi) ((x) < (lo) ? (lo) : (x) > (hi) ? (hi) : (x))
#define util_once_flag pthread_once_t
#define UTIL_ONCE_FLAG_INIT PTHREAD_ONCE_INIT
#define util_call_once pthread_once
#define PIPE_FLUSH_DEFERRED 1
#define OS_TIMEOUT_INFINITE UINT64_MAX
#define NSEC_PER_SEC 1000000000LL
#define clock_gettime fd_wddm_clock_gettime
#ifndef CLOCK_MONOTONIC
#define CLOCK_MONOTONIC 1
#endif
typedef int64_t LONGLONG, __s64;
typedef uint64_t ULONGLONG;
typedef uint32_t ULONG;
typedef struct { int64_t QuadPart; } LARGE_INTEGER;
struct drm_msm_timespec { int64_t tv_sec, tv_nsec; };
static int64_t ticks = 1239999999;
static LARGE_INTEGER KeQueryPerformanceCounter(LARGE_INTEGER *freq) {
   freq->QuadPart = 10000000;
   return (LARGE_INTEGER){ ticks };
}
#define QueryPerformanceFrequency(f) ((f)->QuadPart = 10000000)
#define QueryPerformanceCounter(t) ((t)->QuadPart = ticks)
static int calls, failure;
static int drmIoctl(int fd, unsigned long request, void *args) {
   (void)fd; (void)request; (void)args;
   calls++;
   if (failure) { errno = failure; return -1; }
   if (calls == 2) return 0;
   ticks += 50000000;
   errno = ETIME;
   return -1;
}
#define MESA_TRACE_FUNC()
#define MESA_TRACE_SCOPE(x)
#define mesa_loge(...) ((void)0)
#define debug_get_bool_option(x,y) (y)
#define p_atomic_read(x) __atomic_load_n(x, __ATOMIC_ACQUIRE)
#define simple_mtx_lock(p) assert(!(*(p))++)
#define simple_mtx_unlock(p) assert(--(*(p)) == 0)
struct util_queue_fence { int unused; };
struct fd_device { struct fd_fence *deferred_submits_fence; int submit_lock, deferred_cmds; };
struct fd_fence {
   struct fd_pipe *pipe;
   struct util_queue_fence ready;
   uint32_t ufence, kfence;
   int submit_done, submit_error;
};
struct pipe_context { int unused; };
struct pipe_screen;
struct fd_context { struct pipe_context base; };
struct fd_batch { struct fd_context *ctx; struct pipe_fence_handle *owner; };
struct pipe_fence_handle {
   struct fd_batch *batch;
   struct fd_fence *fence;
   struct fd_pipe *pipe;
   struct pipe_fence_handle *last_fence;
   bool use_fence_fd, syncobj;
};
struct control { uint32_t fence; };
struct funcs { int (*wait)(struct fd_pipe *, const struct fd_fence *, uint64_t); };
struct fd_pipe { struct fd_device *dev; struct control *control; struct funcs *funcs; };
static int submitted, waited, recorded;
static uint64_t budget;
static int64_t os_time_get_nano(void) { return ticks * 100; }
static void util_queue_fence_wait(struct util_queue_fence *f) { (void)f; assert(false); }
static bool util_queue_fence_wait_timeout(struct util_queue_fence *f, int64_t deadline) {
   (void)f; (void)deadline;
   return false;
}
static void flush_deferred_submits(struct fd_device *dev) {
   assert(dev->submit_lock);
   struct fd_fence *f = dev->deferred_submits_fence;
   dev->deferred_submits_fence = NULL;
   f->kfence = 41;
   f->submit_done = 1;
   submitted++;
}
static void fd_batch_flush(struct fd_batch *b) {
   b->owner->batch = NULL;
   recorded++;
}
static int wait_gpu(struct fd_pipe *pipe, const struct fd_fence *f, uint64_t ns) {
   assert(!pipe->dev->submit_lock && f->kfence == 41 && ns);
   waited++;
   budget = ns;
   return failure;
}
#define FD_WDDM_MAX_BOS 65536u
struct fd_bo { unsigned nr_fences; struct fd_fence **fences; unsigned alloc_flags; };
struct fd_submit { struct fd_pipe *pipe; unsigned fence; };
struct fd_submit_sp {
   struct fd_submit base;
   /* inline BO storage */
   struct fd_bo **bos;
   unsigned nr_bos, batch_bos, merge_bos;
   int build_error;
};
#define to_fd_submit_sp(s) ((struct fd_submit_sp *)(s))
static struct fd_bo *fd_bo_ref(struct fd_bo *bo) { return bo; }
"""

BO_STUBS = r"""
#define FD_BO_PREP_FLUSH 8
#define FD_BO_PREP_NOSYNC 4
static int fence_lock, refs;
#define FD_BO_SHARED 16
static unsigned added;
static void fd_bo_add_fence(struct fd_bo *bo, struct fd_fence *f) {
   assert(fence_lock && (bo->nr_fences != 1 || bo->fences[0] != f));
   added++;
}
static struct fd_fence *fd_fence_ref_locked(struct fd_fence *f) {
   assert(fence_lock);
   refs++;
   return f;
}
static void fd_fence_del(struct fd_fence *f) { assert(f && !fence_lock); refs--; }
static int fd_fence_wait(struct fd_fence *f) {
   assert(!fence_lock);
   return fd_pipe_wait_timeout(f->pipe, f, UINT64_MAX);
}
"""

TESTS = r"""
static void *present(void *arg) {
   for (unsigned i = 0; i < 10000; i++)
      assert(fd_pipe_fence_finish(NULL, NULL, arg, UINT64_MAX));
   return NULL;
}

int main(int argc, char **argv) {
   assert(argc == 2);
   struct drm_msm_timespec end;
   get_abs_timeout(&end, 0);
   assert(ComputeWaitMs(&end) == 0);
   get_abs_timeout(&end, 101);
   assert(end.tv_nsec == 1 && ComputeWaitMs(&end) == 1);
   get_abs_timeout(&end, 1500000000ULL);
   assert(ComputeWaitMs(&end) == 1500);
   get_abs_timeout(&end, UINT64_MAX);
   assert(ComputeWaitMs(&end) == 5000);
   assert(SyncobjTimeoutMs(0) == 0 && SyncobjTimeoutMs(INT64_MAX) == 5000);
   assert(syncobj_wait_ioctl(1, 0, NULL, 0) == -1 && calls == 1);
   calls = 0;
   assert(!syncobj_wait_ioctl(1, 0, NULL, ticks * 100 + 6000000000LL) && calls == 2);
   calls = 0;
   assert(syncobj_wait_ioctl(1, 0, NULL, ticks * 100 + 5000000000LL) == -1 && calls == 1);
   calls = 0;
   assert(!syncobj_wait_ioctl(1, 0, NULL, INT64_MAX) && calls == 2);
   calls = 0;
   failure = EIO;
   assert(syncobj_wait_ioctl(1, 0, NULL, INT64_MAX) == -1 && calls == 1 && errno == EIO);
   failure = 0;

   struct fd_device dev = {0};
   struct control gpu = {0};
   struct funcs ops = { wait_gpu };
   struct fd_pipe pipe = { &dev, &gpu, &ops };
   struct fd_fence f = { .pipe = &pipe, .ufence = 7 };
   struct fd_context ctx = {0};
   struct fd_batch batch = { .ctx = &ctx };
   struct pipe_fence_handle handle = { .batch = &batch, .fence = &f, .pipe = &pipe };
   batch.owner = &handle;
   dev.deferred_submits_fence = &f;
   publish(&handle, PIPE_FLUSH_DEFERRED, 1);
   assert(!submitted && !recorded);
   assert(!fd_pipe_fence_finish(NULL, NULL, &handle, UINT64_MAX) && !recorded);
   publish(&handle, 0, 1);
   assert(recorded == 1 && submitted == 1 && !waited);
   assert(!fd_pipe_fence_finish(NULL, &ctx.base, &handle, 0) && !waited);
   assert(fd_pipe_fence_finish(NULL, NULL, &handle, UINT64_MAX) && budget == UINT64_MAX);
   failure = -ETIMEDOUT;
   assert(!fd_pipe_fence_finish(NULL, &ctx.base, &handle, 1234) && budget == 1234);
   failure = 0;
   gpu.fence = 8;
   pthread_t thread;
   assert(!pthread_create(&thread, NULL, present, &handle));
   for (unsigned i = 0; i < 10000; i++)
      assert(fd_pipe_fence_finish(NULL, &ctx.base, &handle, 0));
   assert(!pthread_join(thread, NULL));
   assert(submitted == 1 && recorded == 1 && waited == 2);
   f.submit_error = -EIO;
   assert(!fd_pipe_fence_finish(NULL, NULL, &handle, UINT64_MAX));
   f.submit_error = 0;
   f.ufence = 9;
   f.kfence = 0;
   assert(fd_pipe_wait_timeout(&pipe, &f, 100) == -EIO);
   f.submit_done = 0;
   dev.deferred_submits_fence = &f;
   assert(fd_pipe_wait_timeout(&pipe, &f, 0) == -ETIMEDOUT);
   assert(submitted == 2 && waited == 2);
   gpu.fence = 0;
   f.ufence = UINT32_MAX;
   assert(fd_pipe_wait_timeout(&pipe, &f, 0) == 0);
   f.ufence = 1;
   struct fd_fence *group[5] = { &f, &f, &f, &f, &f };
   struct fd_bo bo = { 5, group, 0 };
   assert(bo_sync(&bo, FD_BO_PREP_NOSYNC) == -EBUSY && waited == 2 && !refs);
   assert(!bo_sync(&bo, FD_BO_PREP_FLUSH) && waited == 2 && !refs);
   failure = -EIO;
   assert(bo_sync(&bo, 1) == -EIO && waited == 7 && !refs);
   bo.nr_fences = 0;
   assert(!bo_sync(&bo, 1) && !refs);

   struct fd_submit_sp submit = {0};
   submit.base.pipe = &pipe;
   assert(ARRAY_SIZE(submit.inline_bos) == 128);
   struct fd_bo repeated = {1, group, FD_BO_SHARED};
   struct fd_bo ambiguous = {2, group, 0};
   struct fd_bo *inputs[] = {&repeated, &ambiguous, &bo};
   struct fd_submit_sp current = {.bos = inputs, .nr_bos = 3};
   assert(prepare(&current, &f)); /* even a duplicate must force shared sync */
   assert(current.merge_bos == 2 && added == 2 && current.nr_bos == 3);
   struct fd_fence other = {0};
   current.merge_bos = 0;
   repeated.alloc_flags = 0;
   assert(!prepare(&current, &other) && current.merge_bos == 3 && added == 5);
   /* Two 92-BO lists sharing 40 BOs fit the default 160-BO budget. */
   struct fd_submit_sp tail = {.nr_bos = 92, .merge_bos = 92};
   accumulate(&tail, NULL);
   submit.nr_bos = 92;
   submit.merge_bos = 52;
   accumulate(&submit, &tail);
   assert(submit.batch_bos == 184 && submit.merge_bos == 144);
   assert(should_defer(&submit.base) == (atoi(argv[1]) >= 144));
   submit.merge_bos = atoi(argv[1]);
   assert(should_defer(&submit.base));
   assert(!setenv("A740_FD_MERGE_BOS", "512", 1));
   submit.merge_bos++;
   assert(!should_defer(&submit.base));
   submit.nr_bos = 30;
   assert(should_defer(&submit.base));
   submit.nr_bos = 31;
   submit.merge_bos = 31;
   dev.deferred_cmds = 129;
   assert(!should_defer(&submit.base));
   struct fd_bo **bos = submit.inline_bos;
   unsigned n = 0, capacity = ARRAY_SIZE(submit.inline_bos);
   for (unsigned i = 0; i < FD_WDDM_MAX_BOS; i++)
      assert(append_submit_bo(&submit, &bos, &n, &capacity, &bo) == i);
   assert(append_submit_bo(&submit, &bos, &n, &capacity, &bo) == UINT32_MAX);
   assert(submit.build_error == -E2BIG && n == FD_WDDM_MAX_BOS);
   for (unsigned i = 0; i < n; i++) assert(bos[i] == &bo);
   free(bos);
   puts("FD740 deferred handoff, polling, errors, rollover, BOs and KMD deadlines passed");
}
"""
if __name__ == "__main__":
    main()
