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
    context = (fd / "freedreno_context.c").read_text()
    inline_bos = next(line for line in (drm / "freedreno_ringbuffer_sp.h").read_text().splitlines()
                      if "struct fd_bo *inline_bos[" in line)
    source = PRELUDE.replace("/* inline BO storage */", inline_bos)
    compat = (drm / "wddm/fd_wddm_compat.h").read_text()
    source += compat[compat.index("enum fd_wddm_event {"):compat.index("void fd_wddm_count(")]
    source += """
static unsigned events[FD_EVT_COUNT];
static void fd_wddm_count(enum fd_wddm_event reason) { events[reason]++; }
"""
    source += function(shim, "int fd_wddm_clock_gettime(int clk, struct timespec *ts)\n{")
    source += function(drm / "msm/msm_common.h", "static inline void\nget_abs_timeout(")
    source += function(msm, "static ULONG ComputeWaitMs(")
    source += function(msm, "static ULONG SyncobjTimeoutMs(")
    source += function(shim, "static int\nsyncobj_wait_ioctl(")
    source += function(drm / "freedreno_drmif.h", "static inline bool\nfd_fence_after(")
    source += function(drm / "freedreno_drmif.h", "static inline bool\nfd_fence_submitted(")
    source += function(drm / "freedreno_ringbuffer_sp.c", "void\nfd_fence_sp_kick(")
    source += function(drm / "freedreno_pipe.c", "void\nfd_fence_flush(")
    pipe = (drm / "freedreno_pipe.c").read_text()
    header = (drm / "freedreno_drmif.h").read_text()
    start = header.index("int fd_pipe_wait_timeout_tagged(")
    source += header[start:header.index("#endif", start)]
    start = pipe.index("#ifdef FD_WDDM\nint\nfd_pipe_wait_timeout(")
    source += pipe[start:pipe.index("uint32_t\nfd_pipe_emit_fence(", start)]
    resource = (fd / "freedreno_resource.c").read_text()
    assert resource.count('wgl_scanout = debug_get_bool_option("A740_FD_MERGE_WGL", false)') == 2
    flush = function(fd / "freedreno_fence.c", "static bool\nfence_flush(")
    if "in_dt\n{\n#ifdef FD_WDDM" not in flush:
        raise AssertionError("WDDM batch recording must remain inside the annotated fence_flush")
    source += flush
    source += function(fd / "freedreno_fence.c", "bool\nfd_pipe_fence_finish(")
    source += function(drm / "freedreno_ringbuffer_sp.c", "static unsigned\nappend_submit_bo(")
    ring = (drm / "freedreno_ringbuffer_sp.c").read_text()
    device = (drm / "freedreno_device.c").read_text()
    start = device.index('   if (debug_get_bool_option("A740_FD_THREADED_SUBMIT"')
    source += "static void init_queue(struct fd_device *dev) {\n"
    source += device[start:device.index("#endif", start)] + "}\n"
    source += function(drm / "freedreno_device.c", "void\nfd_device_purge(")
    destroy = device[device.index("\nfd_device_del(struct fd_device *dev)"):]
    assert destroy.index("util_queue_destroy") < destroy.index("fd_bo_heap_destroy") < destroy.index("fd_wddm_close")
    start = ring.index("   fd_submit->out_fence->submit_error = ret;")
    source += "static void complete(struct fd_submit_sp *fd_submit, int ret) {\n"
    source += ring[start:ring.index("   if (ret)", start)] + "}\n"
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
    source += TC_STUBS + function(fd / "freedreno_context.c", "struct pipe_context *\nfd_context_init_tc(")
    wgl = (args.mesa / "src/gallium/frontends/wgl/stw_context.c").read_text()
    assert "if (!use_tc && u_driconf_glthread_enabled(" in wgl
    source += "#define GALLIUM_FREEDRENO 1\nstatic unsigned wgl_flags(void) {\n"
    source += "   struct { unsigned context_flags; } attribs = {0};\n"
    source += wgl[wgl.index("   bool use_tc ="):wgl.index("   attribs.options =")]
    source += "   return attribs.context_flags;\n}\n"
    tc = (args.mesa / "src/gallium/auxiliary/util/u_threaded_context.c").read_text()
    start = tc.index("   void *ret = pipe->buffer_map(pipe, tres->latest")
    start = tc.index("\n   if (ret)", start)
    source += "static void finish_map(void *ret, struct transfer **transfer, struct resource *tres) {"
    source += tc[start:tc.index("   if (!(usage", start)] + "}\n"
    source += "static unsigned flush_flags(struct fd_context *ctx, unsigned flags) {\n"
    start = context.index("   if (ctx->tc)")
    source += context[start:context.index("#endif", start)] + "   return flags;\n}\n"
    source += "static void publish(struct pipe_fence_handle *fence, unsigned flags, int fencep) {\n"
    source += context.split("\nout:\n", 1)[1].split("   if (fencep)\n", 1)[0] + "}\n" + TESTS
    with tempfile.TemporaryDirectory() as tmp:
        exe = Path(tmp) / "waits"
        subprocess.run([os.environ.get("CC", "cc"), "-std=c11", "-Wall", "-Wextra", "-Werror",
                        "-pthread", "-O1", "-fsanitize=address,undefined", "-x", "c", "-", "-o", exe],
                       input=source, text=True, check=True)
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
#define PIPE_FLUSH_END_OF_FRAME 2
#define PIPE_FLUSH_INTERMEDIATE 128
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
static bool enable_queue = true, init_failure, enable_tc, gallium_thread = true;
static bool debug_get_bool_option(const char *option, bool def) {
   if (!strcmp(option, "GALLIUM_THREAD")) { assert(def); return gallium_thread; }
   if (!strcmp(option, "A740_FD_TC")) { assert(!def); return enable_tc; }
   if (!strcmp(option, "A740_FD_THREADED_SUBMIT")) { assert(def); return enable_queue; }
   return def;
}
#define ERROR_MSG(...) ((void)0)
#define p_atomic_read(x) __atomic_load_n(x, __ATOMIC_ACQUIRE)
#define simple_mtx_lock(p) assert(!(*(p))++)
#define simple_mtx_unlock(p) assert(--(*(p)) == 0)
struct util_queue_fence { int unused; };
struct fd_device {
   struct fd_fence *deferred_submits_fence;
   int submit_lock, deferred_cmds, submit_queue, bo_cache, ring_cache;
};
static bool util_queue_init(int *q, const char *name, int n, int workers, int flags, void *data) {
   assert(!strcmp(name, "sq") && n == 8 && workers == 1 && !flags && !data);
   *q = 1;
   return !init_failure;
}
static int drained;
#define fd_device_threaded_submit(dev) ((dev)->submit_queue)
static void util_queue_finish(int *q) { assert(*q); drained++; }
static void fd_bo_cache_cleanup(int *cache, int age) { assert(drained && !age); (*cache)++; }
struct fd_fence {
   struct fd_pipe *pipe;
   struct util_queue_fence ready;
   uint32_t ufence, kfence;
   int submit_done, submit_error;
};
struct pipe_context { int unused; };
struct pipe_screen;
struct fd_screen { int transfer_pool; };
struct fd_context {
   struct pipe_context base;
   struct fd_screen *screen;
   struct threaded_context *tc;
};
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
static bool delayed;
static pthread_t worker;
static pthread_mutex_t gate = PTHREAD_MUTEX_INITIALIZER;
static void util_queue_fence_wait(struct util_queue_fence *f) {
   assert(f && delayed);
   assert(!pthread_mutex_unlock(&gate));
   assert(!pthread_join(worker, NULL));
}
static bool util_queue_fence_wait_timeout(struct util_queue_fence *f, int64_t deadline) {
   assert(delayed && deadline > os_time_get_nano());
   if (deadline - os_time_get_nano() < 500) return false;
   ticks += 5;
   util_queue_fence_wait(f);
   return true;
}
static void flush_deferred_submits(struct fd_device *dev) {
   assert(dev->submit_lock);
   struct fd_fence *f = dev->deferred_submits_fence;
   dev->deferred_submits_fence = NULL;
   submitted++;
   if (delayed) return;
   f->kfence = 41;
   f->submit_done = 1;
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
struct fd_bo { unsigned nr_fences; struct fd_fence **fences; unsigned alloc_flags; bool wgl_scanout; };
struct fd_submit { struct fd_pipe *pipe; unsigned fence; };
struct fd_submit_sp {
   struct fd_submit base;
   struct fd_fence *out_fence;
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
#define FD_BO_SCANOUT 32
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

TC_STUBS = r"""
struct transfer { int *valid_buffer_range; bool cpu_storage_mapped; };
struct resource { int valid_buffer_range; };
#define threaded_transfer(t) (t)
enum { PIPE_CONTEXT_PREFER_THREADED = 1, PIPE_CONTEXT_COMPUTE_ONLY = 2, FD_CONTEXT_FLAG_AUX = 4 };
struct threaded_context { struct pipe_context base; int bytes_mapped_limit, bytes_replaced_limit; };
struct threaded_context_options {
   bool create_fence, is_resource_busy, unsynchronized_get_device_reset_status, unsynchronized_create_fence_fd;
};
#define fd_context(p) ((struct fd_context *)(p))
#define fd_resource_busy true
#define fd_replace_buffer_storage true
#define threaded_context_init_bytes_mapped_limit(t,n) ((t)->bytes_mapped_limit = (n))
static struct pipe_context *threaded_context_create(struct pipe_context *p, int *pool, bool replace,
      const struct threaded_context_options *options, struct threaded_context **out) {
   static struct threaded_context wrapper;
   assert(p && pool && replace && options->is_resource_busy && !options->create_fence);
   *out = &wrapper;
   return &wrapper.base;
}
"""

TESTS = r"""
static void *submit_job(void *arg) {
   struct fd_submit_sp *s = arg;
   assert(!pthread_mutex_lock(&gate));
   s->out_fence->kfence = 41;
   complete(s, s->build_error);
   assert(!pthread_mutex_unlock(&gate));
   return NULL;
}

static void test_queue(void) {
   struct fd_device dev = {0};
   enable_queue = false;
   init_queue(&dev);
   assert(!dev.submit_queue);
   enable_queue = init_failure = true;
   init_queue(&dev);
   assert(!dev.submit_queue);
   init_failure = false;
   init_queue(&dev);
   assert(dev.submit_queue);
   fd_device_purge(&dev);
   assert(drained == 1 && dev.bo_cache && dev.ring_cache);

   struct control gpu = {0};
   struct funcs ops = { wait_gpu };
   struct fd_pipe pipe = { &dev, &gpu, &ops };
   struct fd_fence f = { .pipe = &pipe, .ufence = 3 }, next = { .pipe = &pipe };
   struct pipe_fence_handle handle = { .fence = &f, .pipe = &pipe };
   struct fd_submit_sp job = { .out_fence = &f };
   delayed = true;
   dev.deferred_submits_fence = &f;
   publish(&handle, 0, 1);
   assert(!dev.deferred_submits_fence && !fd_fence_submitted(&f));
   dev.deferred_submits_fence = &next;
   assert(fd_pipe_wait_timeout(&pipe, &f, 0) == -ETIMEDOUT);
   assert(fd_pipe_wait_timeout(&pipe, &f, 200) == -ETIMEDOUT);
   assert(dev.deferred_submits_fence == &next && !waited);
   assert(!pthread_mutex_lock(&gate));
   assert(!pthread_create(&worker, NULL, submit_job, &job));
   assert(fd_pipe_fence_finish(NULL, NULL, &handle, 1500));
   assert(budget == 1000);
   assert(waited == 1 && dev.deferred_submits_fence == &next);
   gpu.fence = next.ufence = 4;
   job.out_fence = &next;
   job.build_error = -EIO;
   fd_fence_sp_kick(&next, FD_EVT_KICK_WAIT);
   assert(!pthread_mutex_lock(&gate));
   assert(!pthread_create(&worker, NULL, submit_job, &job));
   assert(fd_pipe_wait_timeout(&pipe, &next, UINT64_MAX) == -EIO);
}

static void test_tc(void) {
   struct resource r = {0};
   struct transfer map = {NULL, true}, *transfer = &map;
   finish_map(NULL, NULL, &r);
   finish_map(&map, &transfer, &r);
   assert(map.valid_buffer_range == &r.valid_buffer_range && !map.cpu_storage_mapped);
   struct fd_screen screen = {0};
   struct fd_context ctx = { .screen = &screen };
   unsigned flags = PIPE_CONTEXT_PREFER_THREADED;
   assert(!wgl_flags());
   assert(fd_context_init_tc(&ctx.base, flags) == &ctx.base);
   assert(flush_flags(&ctx, PIPE_FLUSH_DEFERRED) == PIPE_FLUSH_DEFERRED);
   enable_tc = true;
   gallium_thread = false;
   assert(!wgl_flags());
   gallium_thread = true;
   assert(wgl_flags() == flags);
   assert(fd_context_init_tc(&ctx.base, 0) == &ctx.base);
   assert(fd_context_init_tc(&ctx.base, flags | FD_CONTEXT_FLAG_AUX) == &ctx.base);
   assert(fd_context_init_tc(&ctx.base, flags | PIPE_CONTEXT_COMPUTE_ONLY) == &ctx.base);
   assert(fd_context_init_tc(&ctx.base, flags) != &ctx.base && ctx.tc);
   assert(flush_flags(&ctx, PIPE_FLUSH_DEFERRED | 8) == 8);
}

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
   struct pipe_fence_handle done = {.fence = &f, .pipe = &pipe};
   publish(&done, PIPE_FLUSH_INTERMEDIATE, 0);
   assert(!submitted && !recorded && dev.deferred_submits_fence == &f);
   assert(!fd_pipe_fence_finish(NULL, NULL, &handle, UINT64_MAX) && !recorded);
   publish(&handle, 0, 1);
   assert(recorded == 1 && submitted == 1 && !waited);
   assert(events[FD_EVT_KICK_FENCE] == 1);
   publish(&done, PIPE_FLUSH_END_OF_FRAME, 1);
   assert(!events[FD_EVT_KICK_FRAME] && submitted == 1);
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
   assert(events[FD_EVT_WAIT_CTX] == 1 && events[FD_EVT_WAIT_NOCTX] == 1);
   f.submit_error = -EIO;
   assert(!fd_pipe_fence_finish(NULL, NULL, &handle, UINT64_MAX));
   f.submit_error = 0;
   f.ufence = 9;
   f.kfence = 0;
   assert(fd_pipe_wait_timeout(&pipe, &f, 100) == -EIO);
   f.submit_done = 0;
   dev.deferred_submits_fence = &f;
   assert(fd_pipe_wait_timeout(&pipe, &f, 0) == -ETIMEDOUT);
   assert(submitted == 2 && waited == 2 && events[FD_EVT_KICK_POLL] == 1);
   f.submit_done = 0;
   dev.deferred_submits_fence = &f;
   publish(&done, 0, 0);
   assert(submitted == 3 && events[FD_EVT_KICK_FLUSH] == 1 && waited == 2);
   f.submit_done = 0;
   dev.deferred_submits_fence = &f;
   publish(&done, PIPE_FLUSH_END_OF_FRAME, 1);
   assert(submitted == 4 && events[FD_EVT_KICK_FRAME] == 1 && waited == 2);
   gpu.fence = 0;
   f.ufence = UINT32_MAX;
   assert(fd_pipe_wait_timeout(&pipe, &f, 0) == 0);
   f.ufence = 1;
   struct fd_fence *group[5] = { &f, &f, &f, &f, &f };
   struct fd_bo bo = { 5, group, 0, false };
   assert(bo_sync(&bo, FD_BO_PREP_NOSYNC) == -EBUSY && waited == 2 && !refs);
   assert(!bo_sync(&bo, FD_BO_PREP_FLUSH) && waited == 2 && !refs);
   failure = -EIO;
   assert(!events[FD_EVT_WAIT_DRM]);
   assert(bo_sync(&bo, 1) == -EIO && waited == 7 && !refs);
   assert(events[FD_EVT_WAIT_DRM] == 5);
   bo.nr_fences = 0;
   assert(!bo_sync(&bo, 1) && !refs);

   struct fd_submit_sp submit = {0};
   submit.base.pipe = &pipe;
   assert(ARRAY_SIZE(submit.inline_bos) == 128);
   struct fd_bo repeated = {1, group, FD_BO_SHARED, false};
   struct fd_bo ambiguous = {2, group, 0, false};
   struct fd_bo *inputs[] = {&repeated, &ambiguous, &bo};
   struct fd_submit_sp current = {.bos = inputs, .nr_bos = 3};
   assert(prepare(&current, &f)); /* even a duplicate must force shared sync */
   assert(current.merge_bos == 2 && added == 2 && current.nr_bos == 3);
   struct fd_fence other = {0};
   current.merge_bos = 0;
   repeated.alloc_flags = 0;
   assert(!prepare(&current, &other) && current.merge_bos == 3 && added == 5);
   repeated.alloc_flags = FD_BO_SHARED | FD_BO_SCANOUT;
   assert(prepare(&current, &f));
   repeated.wgl_scanout = true;
   assert(!prepare(&current, &f) && events[FD_EVT_MERGE_WGL] == 1);
   ambiguous.alloc_flags = FD_BO_SHARED;
   assert(prepare(&current, &f)); /* mixed group still requires a kick */
   ambiguous.alloc_flags = 0;
   repeated.wgl_scanout = false;
   assert(prepare(&current, &f)); /* generic re-export */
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
   waited = failure = 0;
   test_queue();
   assert(events[FD_EVT_WAIT_DRM] == 5 && events[FD_EVT_WAIT_NOCTX] == 2);
   test_tc();
   puts("FD740 deferred handoff, polling, errors, rollover, BOs and KMD deadlines passed");
}
"""
if __name__ == "__main__":
    main()
