#!/usr/bin/env python3
"""Run the applied FD tuner and ESC gating with synthetic completed results."""
import argparse
import os
import re
from pathlib import Path
import subprocess
import tempfile


def section(text, start, end):
    pos = text.index(start)
    return text[pos:text.index(end, pos)]


def test_packets(fd, layout, exe):
    emit = (fd / "a6xx/fd6_emit.h").read_text()
    gmem = (fd / "a6xx/fd6_gmem.cc").read_text()
    query = (fd / "a6xx/fd6_query.cc").read_text()
    fence = section(emit, "template <chip CHIP>\nstatic inline void\nfd6_fence_write", "template <chip CHIP>\nstatic inline unsigned")
    # Both enums encode zero, so also require explicit selectors.
    assert ".write_src = EV_WRITE_USER_32B" in fence and ".write_dst = EV_DST_RAM" in fence
    for func in ("occlusion_resume", "occlusion_pause"):
        assert "batch->has_zpass_query = true;" in section(query, func + "(", "\n}")
    source = Path(__file__).with_name("fd740_fence.cpp").read_text()
    source = source.replace("// autotune layout", section(layout, "struct fd_autotune {", "void fd_autotune_init("))
    source = source.replace("// fence helper", fence)
    source = source.replace("// common emitters", section(gmem, "static void\nemit_sample_count(", "/*\n * Emit conditional"))
    subprocess.run([os.environ.get("CXX", "c++"), "-std=c++20", "-Wall", "-Wextra",
                    "-Werror", "-O1", "-fsanitize=address,undefined",
                    "-fno-sanitize-recover=all", "-x", "c++", "-", "-o", exe],
                   input=source, text=True, check=True)
    subprocess.run([exe], check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mesa", type=Path)
    src = parser.parse_args().mesa / "src"
    fd = src / "gallium/drivers/freedreno"
    shim = src / "freedreno/drm/wddm"
    header = (shim / "fd_wddm_compat.h").read_text()
    trace = (shim / "fd_wddm.c").read_text()
    tuner = (fd / "freedreno_autotune.c").read_text()
    events = section(header, "enum fd_wddm_event {", "void fd_wddm_count(")
    names = section(trace, "static const char *const event_names[]", "};")
    assert [e.lower() for e in re.findall(r"FD_EVT_(\w+)", events)[:-1]] == re.findall(r'"(\w+)"', names)
    layout = (fd / "freedreno_autotune.h").read_text()
    source = PRELUDE.replace("/* events */", events)
    source = source.replace("/* layout */", section(layout, "struct fd_autotune {", "void fd_autotune_init("))
    source = source.replace("/* history */", section(tuner, "struct fd_batch_history {", "static struct fd_batch_history *"))
    source += section(trace, "static unsigned events[", "static void\nrecord_time(")
    source += "static void dump(void) {\n"
    source += section(trace, "      static const char *const event_names[]", "      unsigned n = ops[")
    source += "}\n"
    source += section(tuner, "DEBUG_GET_ONCE_BOOL_OPTION(", "#endif")
    source += tuner[tuner.index("static void\nprocess_results("):]
    gmem = (fd / "freedreno_gmem.c").read_text()
    source += """
static void classify(struct fd_batch *batch, bool sysmem) {
   struct pipe_framebuffer_state *pfb = &batch->framebuffer;
   if (fd_wddm_trace_begin()) {
"""
    source += section(gmem, "      if (sysmem && !batch->nondraw && batch->bypass_event", "      /* Classify color")
    source += "   }\n}\n" + TESTS
    with tempfile.TemporaryDirectory() as tmp:
        test_packets(fd, layout, Path(tmp) / "packets")
        exe = Path(tmp) / "bandwidth"
        subprocess.run([os.environ.get("CC", "cc"), "-std=c11", "-Wall", "-Wextra",
                        "-Werror", "-O1", "-fsanitize=address,undefined",
                        "-fno-sanitize-recover=all", "-x", "c", "-", "-o", exe],
                       input=source, text=True, check=True)
        for mode in ("0", "1"):
            result = subprocess.run([exe], env=dict(os.environ, TOPAZ_ESCLOG=mode),
                                    capture_output=True, text=True)
            assert result.returncode == 0, result.stderr
            expected = (" gm_clear=1 gm_restore=1 gm_small=2 gm_other=2"
                        " gm_zstore=1 gm_mrt=1 gm_nocolor=1 gm_fbread=1 gm_stencil=1"
                        " gm_logicop=1 gm_msaa=1 gm_zclear=1 gm_zrestore=1 gm_zero=1 gm_zsmall=1"
                        " sys_clear=1 sys_clear_zonly=1"
                        " at_z_ubwc=1 at_z_lrz=1 at_z32=1 at_z24s8=1"
                        " bw_rej_screen=1 clear_rej_partial=1"
                        " z32_ubwc_alloc=1 z32_demote=1 z32_copy_native=1 z32_lrz_alloc=1"
                        " lrz_draw_valid=1 lrz_draw_write=1 lrz_inval_copy=1"
                        " kick_frame=1 sys_bw=1 at_fence_seen=2 at_processed=2")
            assert result.stderr == (expected if mode == "1" else ""), result.stderr


PRELUDE = r"""
#include <assert.h>
#include <stddef.h>
#include <inttypes.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
/* events */
#define FD_WDDM 1
#define MAX2(x,y) ((x) > (y) ? (x) : (y))
#define DBG(...) do { if (0) printf(__VA_ARGS__); } while (0)
static bool enabled = true, clear_enabled = false, have_history = true;
#define DEBUG_GET_ONCE_BOOL_OPTION(id, name, def) static bool debug_get_option_##id(void) { \
   bool clear = !strcmp(name, "A740_FD_CLEAR_SYSMEM"); assert((def) == !clear); \
   return clear ? clear_enabled : enabled; }
#define DEBUG_GET_ONCE_NUM_OPTION(id, name, def) static unsigned debug_get_option_##id(void) { return def; }
static int esc_log = -1, clocks;
typedef struct { int64_t QuadPart; } LARGE_INTEGER;
static int QueryPerformanceCounter(LARGE_INTEGER *t) { t->QuadPart = ++clocks; return 1; }
enum { FD_GMEM_CLEARS_DEPTH_STENCIL = 1, FD_GMEM_DEPTH_ENABLED = 2,
       FD_GMEM_STENCIL_ENABLED = 4, FD_GMEM_BLEND_ENABLED = 8,
       FD_GMEM_LOGICOP_ENABLED = 16, FD_GMEM_FB_READ = 32 };
enum { PIPE_CLEAR_DEPTH = 1, PIPE_CLEAR_STENCIL = 2, PIPE_CLEAR_COLOR0 = 4, PIPE_CLEAR_COLOR = 0x3fc };
enum { FD_BUFFER_LRZ = 1 << 15 };
enum { PIPE_FORMAT_Z32_FLOAT, PIPE_FORMAT_Z24_UNORM_S8_UINT, PIPE_FORMAT_Z16_UNORM,
       PIPE_FORMAT_Z24X8_UNORM, PIPE_FORMAT_R8G8B8A8_UNORM, PIPE_FORMAT_B8G8R8A8_UNORM,
       PIPE_FORMAT_R8G8B8A8_SRGB, PIPE_FORMAT_B8G8R8A8_SRGB, PIPE_FORMAT_Z32_FLOAT_S8X24_UINT };
struct fd_resource {
   struct { unsigned cpp; } layout;
   struct fd_resource *stencil;
   unsigned format, nr_samples, ubwc_levels;
};
#define fd_resource_nr_samples(r) MAX2(1u, (r)->nr_samples)
struct util_format_description { bool depth, stencil; };
static const struct util_format_description formats[] = {{true, false}, {true, true}};
static struct fd_resource color, zbuf, stencil;
#define fd_resource(r) (r)
#define fd_resource_ubwc_enabled(r,l) ((r)->ubwc_levels & (1u << (l)))
#define util_format_description(f) (&formats[f])
#define util_format_has_depth(d) ((d)->depth)
#define util_format_has_stencil(d) ((d)->stencil)
#define util_format_get_blocksize(f) (f)
#define util_format_is_yuv(f) ((f) == 99)
struct pipe_surface { struct fd_resource *texture; unsigned nr_samples, format, level; };
struct pipe_framebuffer_state {
   unsigned width, height, layers, samples, nr_cbufs, actual_samples, actual_layers;
   struct pipe_surface cbufs[8], zsbuf;
};
#define util_framebuffer_get_num_samples(f) ((f)->actual_samples)
#define util_framebuffer_get_num_layers(f) ((f)->actual_layers)
struct list_head { struct list_head *next, *prev; };
static void list_inithead(struct list_head *h) { h->prev = h->next = h; }
static void list_add(struct list_head *n, struct list_head *h) {
   n->prev = h; n->next = h->next; h->next->prev = n; h->next = n;
}
static void list_delinit(struct list_head *n) {
   n->prev->next = n->next; n->next->prev = n->prev; list_inithead(n);
}
#define entry(n,t,f) ((t *)((char *)(n) - offsetof(t,f)))
#define list_last_entry(h,t,f) entry((h)->prev,t,f)
#define item(n,h,t,f) ((n) == (h) ? NULL : entry(n,t,f))
#define list_for_each_entry_safe(t,it,h,f) \
   for (t *it = item((h)->next,h,t,f), *next_; \
        it && ((next_ = item(it->f.next,h,t,f)), 1); it = next_)
#define list_for_each_entry list_for_each_entry_safe
/* layout */
/* history */
static struct fd_batch_history history;
static struct fd_batch_result cur;
static struct fd_autotune_results gpu;
struct fd_device { bool alloc, map; };
struct fd_bo { bool map; };
static struct fd_bo bo;
static struct fd_bo *fd_bo_new(struct fd_device *d, size_t size, unsigned flags, const char *name) {
   assert(size == sizeof(gpu) && !flags && !strcmp(name, "autotune"));
   bo.map = d->map;
   return d->alloc ? &bo : NULL;
}
static void *fd_bo_map(struct fd_bo *b) { return b->map ? &gpu : NULL; }
static void fd_bo_del(struct fd_bo *b) { assert(b == &bo); }
#define _mesa_hash_table_create(...) NULL
#define _mesa_hash_table_destroy(...) ((void)0)
#define ralloc_free(r) assert((r)->node.next == &(r)->node)
struct screen { unsigned gmem_reason_mask, gen; };
struct context { struct screen *screen; };
struct subpass { unsigned num_draws, fast_cleared; };
struct fd_batch {
   struct context *ctx;
   struct pipe_framebuffer_state framebuffer;
   struct fd_batch_result *autotune_result;
   struct subpass *subpass;
   bool nondraw, lrz_enabled;
   enum fd_wddm_event bypass_event;
   unsigned num_draws, cost, cleared, restore, resolve, gmem_reason, hash;
};
static struct fd_batch_history *get_history(struct fd_autotune *at, struct fd_batch *batch) {
   assert(at && batch);
   return have_history ? &history : NULL;
}
#define get_result(at,h) (&cur)
"""

TESTS = r"""
static struct fd_autotune at;
static struct subpass sub;
static struct screen screen = {31, 7};
static struct context ctx = {&screen};
static struct fd_batch b;
static struct fd_batch_result prev[2];
static bool bypass(void) {
   b.bypass_event = 0;
   b.autotune_result = NULL;
   cur = (struct fd_batch_result){0};
   return fd_autotune_use_bypass(&at, &b);
}
static void reset_history(void) {
   history.num_results = 0;
   list_inithead(&history.results);
}
static void enqueue(struct fd_batch_result *r, unsigned fence, unsigned idx, uint64_t samples) {
   *r = cur;
   r->history = &history;
   r->fence = fence;
   r->idx = idx;
   r->samples_passed = UINT64_MAX;
   list_add(&r->node, at.pending_results.prev);
   gpu.result[idx].samples_start = (1ull << 35) + 7;
   gpu.result[idx].samples_end = gpu.result[idx].samples_start + samples;
   gpu.result[idx].samples_result = samples + 123456789; // reused accumulator
}
static void measure(uint64_t samples) {
   reset_history();
   gpu.fence = 0;
   assert(!bypass());
   enqueue(&prev[0], 1, 126, samples);
   enqueue(&prev[1], 2, 0, samples);
   process_results(&at);
   assert(!history.num_results && prev[0].samples_passed == UINT64_MAX);
   gpu.fence = 1;
   assert(!bypass());
   assert(history.num_results == 1 && prev[0].samples_passed == samples);
   assert(prev[1].samples_passed == UINT64_MAX);
   gpu.fence = 2;
   process_results(&at);
   assert(history.num_results == 2 && prev[1].samples_passed == samples);
}
static void test_results(bool log) {
   struct fd_device dev = {0};
   for (int i = 0; i < 2; ++i) {
      dev.alloc = i;
      fd_autotune_init(&at, &dev);
      assert(!at.results && bypass() && !b.autotune_result);
      fd_autotune_fini(&at);
   }
   dev.map = true;
   memset(&gpu, 0xa5, sizeof(gpu));
   fd_autotune_init(&at, &dev);
   static const struct fd_autotune_results zero;
   assert(at.results == &gpu && !memcmp(at.results, &zero, sizeof(gpu)));
   reset_history();
   struct fd_batch_result queue[MAX_RESULTS + 1];
   for (unsigned i = 0; i <= MAX_RESULTS; i++)
      enqueue(&queue[i], i + 1, i, (1ull << 33) + i);
   gpu.fence = 3;
   process_results(&at);
   assert(events[FD_EVT_AT_PENDING] == (log ? MAX_RESULTS - 2 : 0));
   gpu.fence = MAX_RESULTS + 1;
   process_results(&at);
   assert(events[FD_EVT_AT_PENDING] == 0);
   assert(events[FD_EVT_AT_FENCE_SEEN] == (log ? MAX_RESULTS + 1 : 0));
   assert(events[FD_EVT_AT_PROCESSED] == (log ? MAX_RESULTS + 1 : 0));
   assert(history.num_results == MAX_RESULTS && queue[0].node.next == &queue[0].node);
   assert(queue[1].samples_passed == (1ull << 33) + 1);
   reset_history();
   memset(events, 0, sizeof(events));
}
static void setup(unsigned width, unsigned height, unsigned n, unsigned cost,
                  unsigned reasons, unsigned clear, unsigned restore, uint64_t samples) {
   b = (struct fd_batch){.ctx = &ctx, .framebuffer = {width, height, 1, 1, 1, 1, 1, {{&color, 0, 4, 0}}, {&zbuf, 0, 0, 0}},
      .subpass = &sub, .num_draws = n, .cost = cost, .cleared = clear, .restore = restore,
      .resolve = PIPE_CLEAR_COLOR0, .gmem_reason = reasons};
   sub.num_draws = n;
   measure(samples);
}
static void test_zs(bool log) {
   const unsigned c = PIPE_CLEAR_COLOR0, z = PIPE_CLEAR_DEPTH, s = PIPE_CLEAR_STENCIL;
   const unsigned depth = FD_GMEM_DEPTH_ENABLED, clear = FD_GMEM_CLEARS_DEPTH_STENCIL;
   const unsigned blend = FD_GMEM_BLEND_ENABLED;
   zbuf.layout.cpp = 4;
   stencil.layout.cpp = 1;
   setup(1000, 1000, 4, 12, depth, 0, c | z, 300000);
   b.resolve = c | z;
   measure(300000);
   assert(bypass() && events[FD_EVT_SYS_BW_Z] == (unsigned)log);
   enabled = false; assert(!bypass()); enabled = true;
   prev[1].samples_passed = 500001; assert(bypass());
   prev[1].samples_passed = 814814; assert(bypass());
   prev[1].samples_passed++; assert(!bypass() && b.bypass_event == FD_EVT_BW_REJ_DISCOUNT);
   prev[1].samples_passed = 300000;
   prev[1].resolve = c; assert(!bypass());
   prev[1].resolve = c | z;
   b.framebuffer.zsbuf.texture = NULL; assert(!bypass());
   b.framebuffer.zsbuf.texture = &zbuf;
   zbuf.layout.cpp = 0; assert(!bypass()); zbuf.layout.cpp = 4;
   b.framebuffer.cbufs[0].format = 99; assert(!bypass());
   b.framebuffer.cbufs[0].format = 4;
   // No loads, no clears: empty bins can skip stores.
   b.restore = 0;
   measure(450000); assert(!bypass());
   measure(300000); assert(bypass());
   b.num_draws = sub.num_draws = 5; b.cost = 15;
   measure(100000); assert(!bypass());
   b.num_draws = sub.num_draws = 1;
   b.cost = 4;
   b.gmem_reason = depth | clear | blend;
   b.cleared = b.resolve = c | z | s;
   b.framebuffer.zsbuf.format = 1;
   // Packed: clear/store 8 B per pixel, draws 16 B per passed sample.
   measure(55555); assert(bypass());
   measure(55556); assert(!bypass());
   // Separate stencil adds exactly one byte per clear and store.
   zbuf.stencil = &stencil;
   measure(62500); assert(bypass());
   measure(62501); assert(!bypass());
   // Stencil clear with no stencil test or depth draw.
   b.gmem_reason = clear;
   b.cleared = s; b.resolve = c | s; b.cost = 1;
   measure(250000); assert(bypass());
   zbuf.stencil = NULL;
   measure(250000); assert(bypass());
   b.gmem_reason = depth | clear;
   b.cost = 3;
   b.cleared = b.resolve = c | z;
   // Packed partial clear adds one GMEM restore and one SYSMEM read.
   measure(100000); assert(bypass() && !b.restore);
   measure(120000); assert(!bypass() && !b.restore);
   b.framebuffer.zsbuf.format = 0;
   measure(80000); assert(!bypass());
   zbuf.layout.cpp = 2; measure(80000); assert(bypass());
   b.framebuffer.cbufs[0].format = 2; measure(80000); assert(!bypass());
   b.framebuffer.cbufs[0].format = 4;
   for (unsigned bit = FD_GMEM_STENCIL_ENABLED; bit <= FD_GMEM_FB_READ; bit *= 2) {
      if (bit == blend) continue;
      b.gmem_reason = depth | clear | bit;
      measure(20000); assert(!bypass());
   }
   b.gmem_reason = depth | clear;
   b.framebuffer.zsbuf.nr_samples = 2;
   measure(20000); assert(!bypass());
   b.framebuffer.zsbuf.nr_samples = 0;
   b.resolve |= s; measure(20000); assert(!bypass());
   b.resolve = c | z; b.cleared = c;
   measure(20000); assert(!bypass());
   b.gmem_reason = depth;
   b.restore = z;
   measure(20000); assert(bypass());
   prev[0].samples_passed = UINT64_MAX; assert(!bypass());
}
static void check_rejection(enum fd_wddm_event reason, bool log) {
   memset(events, 0, sizeof(events));
   bool selected = bypass();
   if (selected || b.bypass_event != reason)
      fprintf(stderr, "expected rejection %d, got %d, bypass=%d\n", reason, b.bypass_event, selected);
   assert(!selected && b.bypass_event == reason);
   classify(&b, true);  // SYSMEM override must suppress the GMEM diagnosis.
   for (unsigned i = FD_EVT_BW_REJ_SCREEN; i < FD_EVT_COUNT; ++i)
      assert(!events[i]);
   classify(&b, false);
   assert(events[b.num_draws ? FD_EVT_GM_ZSMALL : FD_EVT_GM_ZERO] == (unsigned)log);
   for (unsigned i = FD_EVT_BW_REJ_SCREEN; i < FD_EVT_COUNT; ++i)
      assert(events[i] == (unsigned)(log && i == reason));
}
static void test_clears(bool log) {
   const unsigned z = PIPE_CLEAR_DEPTH, s = PIPE_CLEAR_STENCIL, c = PIPE_CLEAR_COLOR0;
   reset_history();
   sub = (struct subpass){.fast_cleared = z | FD_BUFFER_LRZ};
   b = (struct fd_batch){.ctx = &ctx, .subpass = &sub,
      .framebuffer = {.width = 3048, .height = 2032, .actual_layers = 1, .actual_samples = 1,
                      .zsbuf = {&zbuf, 0, PIPE_FORMAT_Z32_FLOAT, 0}},
      .cleared = z, .resolve = z, .gmem_reason = FD_GMEM_CLEARS_DEPTH_STENCIL};
   struct pipe_framebuffer_state *fb = &b.framebuffer;
   assert(!clear_enabled && !bypass() && !b.autotune_result);
   enqueue(&prev[0], 3, 7, 0);
   gpu.fence = 3;
   assert(!bypass() && !b.autotune_result && history.num_results == 1);
   assert(!prev[0].samples_passed);
   fb->nr_cbufs = 1;
   fb->cbufs[0].texture = &color;
   assert(!bypass() && !b.autotune_result);
   fb->nr_cbufs = 0;
   fb->cbufs[0].texture = NULL;
   clear_enabled = true;
   enabled = false;
   assert(bypass() && !b.autotune_result && sub.fast_cleared == (z | FD_BUFFER_LRZ));
   assert(b.bypass_event == FD_EVT_SYS_CLEAR);
   classify(&b, true);
   assert(events[FD_EVT_SYS_CLEAR] == (unsigned)log && events[FD_EVT_SYS_CLEAR_ZONLY] == (unsigned)log);
   enabled = true;
   reset_history();
   screen.gen = 6; assert(!bypass()); screen.gen = 7;
   screen.gmem_reason_mask = 0; assert(!bypass()); screen.gmem_reason_mask = 31;
   fb->samples = fb->layers = 1;
   fb->zsbuf.format = zbuf.format = PIPE_FORMAT_Z16_UNORM;
   sub.fast_cleared = z; assert(bypass());
   fb->zsbuf.format = zbuf.format = PIPE_FORMAT_Z24X8_UNORM; assert(bypass());
   zbuf.format = PIPE_FORMAT_Z24_UNORM_S8_UINT;
   check_rejection(FD_EVT_CLEAR_REJ_FORMAT, log);
   fb->zsbuf.format = zbuf.format;
   check_rejection(FD_EVT_CLEAR_REJ_PARTIAL, log);
   assert(!b.restore && b.resolve == z);
   b.cleared = sub.fast_cleared = z | s;
   check_rejection(FD_EVT_CLEAR_REJ_MASK, log);
   b.resolve = z | s; assert(bypass());
   zbuf.stencil = &stencil; check_rejection(FD_EVT_CLEAR_REJ_FORMAT, log); zbuf.stencil = NULL;
   fb->zsbuf.texture = NULL; check_rejection(FD_EVT_CLEAR_REJ_FB, log); fb->zsbuf.texture = &zbuf;
   b.restore = s; check_rejection(FD_EVT_CLEAR_REJ_MASK, log); b.restore = 0;
   b.gmem_reason |= FD_GMEM_BLEND_ENABLED; check_rejection(FD_EVT_CLEAR_REJ_MASK, log);
   b.gmem_reason = FD_GMEM_CLEARS_DEPTH_STENCIL;
   sub.num_draws = 1; check_rejection(FD_EVT_CLEAR_REJ_FAST, log); sub.num_draws = 0;
   sub.fast_cleared = z; check_rejection(FD_EVT_CLEAR_REJ_FAST, log);
   sub.fast_cleared = b.cleared = b.resolve = z | s | c;
   check_rejection(FD_EVT_CLEAR_REJ_MASK, log);  // no color attachment
   fb->nr_cbufs = 1; check_rejection(FD_EVT_CLEAR_REJ_FB, log);
   fb->cbufs[0].texture = &color;
   for (unsigned i = PIPE_FORMAT_R8G8B8A8_UNORM; i <= PIPE_FORMAT_B8G8R8A8_SRGB; ++i) {
      fb->cbufs[0].format = i;
      assert(bypass() && !b.autotune_result);
   }
   classify(&b, true);
   assert(events[FD_EVT_SYS_CLEAR] == (unsigned)log && !events[FD_EVT_SYS_CLEAR_ZONLY]);
   fb->cbufs[0].format = 99; check_rejection(FD_EVT_CLEAR_REJ_FORMAT, log);
   fb->cbufs[0].format = PIPE_FORMAT_R8G8B8A8_UNORM;
   unsigned *fields[] = {&fb->samples, &fb->layers, &fb->actual_samples, &fb->actual_layers,
                         &fb->nr_cbufs, &fb->zsbuf.nr_samples, &zbuf.nr_samples, &color.nr_samples};
   for (unsigned i = 0; i < sizeof(fields)/sizeof(*fields); ++i) {
      unsigned old = *fields[i];
      *fields[i] = 2; check_rejection(FD_EVT_CLEAR_REJ_FB, log); *fields[i] = old;
   }
   fb->cbufs[0].nr_samples = 2; assert(!bypass()); fb->cbufs[0].nr_samples = 0;
   fb->zsbuf.format = zbuf.format = PIPE_FORMAT_Z32_FLOAT;
   check_rejection(FD_EVT_CLEAR_REJ_MASK, log);  // no stencil aspect
   sub.fast_cleared = b.cleared = b.resolve = z | c;
   assert(bypass());
   b.nondraw = true; assert(!bypass()); b.nondraw = false;
   sub.fast_cleared = b.cleared = b.resolve = z;
   check_rejection(FD_EVT_CLEAR_REJ_MASK, log);  // uncleared color
   sub.fast_cleared = b.cleared = b.resolve = c;
   b.gmem_reason = 0; assert(!bypass());
   sub.fast_cleared = 0;
}
static void test_rejections(bool log) {
   const unsigned z = PIPE_CLEAR_DEPTH, c = PIPE_CLEAR_COLOR0;
   const unsigned depth = FD_GMEM_DEPTH_ENABLED, blend = FD_GMEM_BLEND_ENABLED;
   zbuf.layout.cpp = 4;
   setup(1000, 1000, 1, 4, depth | blend, 0, c | z, 600000);
   b.resolve = c | z;
   struct pipe_framebuffer_state *fb = &b.framebuffer;
   check_rejection(FD_EVT_BW_REJ_MATCHES, log);
   measure(611111); assert(bypass());
   screen.gen = 6; check_rejection(FD_EVT_BW_REJ_HALF, log); screen.gen = 7;
   zbuf.nr_samples = 4; check_rejection(FD_EVT_BW_REJ_SAMPLES, log); zbuf.nr_samples = 0;
   prev[0].samples_passed++; check_rejection(FD_EVT_BW_REJ_DISCOUNT, log);
   prev[0].samples_passed = 1000001; check_rejection(FD_EVT_BW_REJ_PEAK, log);
   prev[0].samples_passed = 611111;
   fb->width = 0; check_rejection(FD_EVT_BW_REJ_AREA, log); fb->width = 1000;
   fb->cbufs[0].format = 0; check_rejection(FD_EVT_BW_REJ_CPP, log);
   fb->cbufs[0].format = 99; check_rejection(FD_EVT_BW_REJ_YUV, log); fb->cbufs[0].format = 4;
   zbuf.layout.cpp = 0; check_rejection(FD_EVT_BW_REJ_ZCPP, log); zbuf.layout.cpp = 4;
   enabled = false; check_rejection(FD_EVT_BW_REJ_OFF, log); enabled = true;
   have_history = false; check_rejection(FD_EVT_BW_REJ_HISTORY, log); have_history = true;
   sub.num_draws = 0; check_rejection(FD_EVT_BW_REJ_SUBPASS, log); sub.num_draws = 1;
   fb->nr_cbufs = 0; check_rejection(FD_EVT_BW_REJ_CBUFS, log); fb->nr_cbufs = 1;
   fb->cbufs[0].texture = NULL; check_rejection(FD_EVT_BW_REJ_COLOR, log); fb->cbufs[0].texture = &color;
   fb->cbufs[0].nr_samples = 2; check_rejection(FD_EVT_BW_REJ_MSRT, log); fb->cbufs[0].nr_samples = 0;
   fb->zsbuf.nr_samples = 2; check_rejection(FD_EVT_BW_REJ_SAMPLES, log); fb->zsbuf.nr_samples = 0;
   fb->layers = 2; check_rejection(FD_EVT_BW_REJ_LAYERS, log); fb->layers = 1;
   fb->zsbuf.texture = NULL; check_rejection(FD_EVT_BW_REJ_ZBUF, log); fb->zsbuf.texture = &zbuf;
   b.cost = 0;
   // Legacy total_draw_cost can still select SYSMEM after a bandwidth rejection.
   assert(bypass() && b.bypass_event == FD_EVT_BW_REJ_LOW_COST);
   classify(&b, true); assert(!events[FD_EVT_BW_REJ_LOW_COST]);
   reset_history();
   check_rejection(FD_EVT_BW_REJ_LOW_COST, log);
   b.cost = 5; check_rejection(FD_EVT_BW_REJ_HIGH_COST, log); b.cost = 4;
   b.resolve = z; check_rejection(FD_EVT_BW_REJ_RESOLVE, log);
   b.resolve = c | z | (c << 1); check_rejection(FD_EVT_BW_REJ_MASK, log); b.resolve = c | z;
   b.gmem_reason = depth | FD_GMEM_FB_READ; check_rejection(FD_EVT_BW_REJ_SCREEN, log);
   b.gmem_reason = depth | FD_GMEM_LOGICOP_ENABLED; check_rejection(FD_EVT_BW_REJ_REASON, log);
   b.gmem_reason = FD_GMEM_CLEARS_DEPTH_STENCIL; check_rejection(FD_EVT_BW_REJ_ZCLEAR, log);
   b.gmem_reason = 0; b.cleared = c; check_rejection(FD_EVT_BW_REJ_ZSTATE, log);
   b.cleared = 0; b.gmem_reason = depth;
   measure(300000); check_rejection(FD_EVT_BW_REJ_OPS, log);
   b.cost = 3;
   b.restore |= PIPE_CLEAR_STENCIL;
   measure(300000); check_rejection(FD_EVT_BW_REJ_ASPECT, log);
   b.restore = z;
   measure(500001); check_rejection(FD_EVT_BW_REJ_HALF, log);
   b.restore = c; measure(500001); check_rejection(FD_EVT_BW_REJ_HALF, log);
   b.restore = c | z; b.resolve = c;
   measure(500001); assert(!bypass() && b.bypass_event == FD_EVT_BW_REJ_HALF);
   b.resolve = c | z; b.cleared = c | z; b.restore = 0;
   b.gmem_reason |= FD_GMEM_CLEARS_DEPTH_STENCIL;
   measure(300000); check_rejection(FD_EVT_BW_REJ_BYTES, log);
   b.num_draws = sub.num_draws = 9; b.cost = 27;
   b.cleared = 0; b.restore = c | z; b.gmem_reason = depth;
   measure(500000); assert(!bypass() && b.bypass_event == FD_EVT_BW_REJ_DRAWS);
   memset(events, 0, sizeof(events));
   classify(&b, false);
   assert(!events[FD_EVT_GM_ZSMALL] && !events[FD_EVT_BW_REJ_DRAWS]);
}
static void test_counters(void) {
   b = (struct fd_batch){.framebuffer = {.width = 1920, .height = 1080, .nr_cbufs = 2, .samples = 4},
      .num_draws = 2, .resolve = PIPE_CLEAR_DEPTH, .cleared = PIPE_CLEAR_DEPTH,
      .restore = PIPE_CLEAR_DEPTH, .gmem_reason = FD_GMEM_FB_READ |
         FD_GMEM_STENCIL_ENABLED | FD_GMEM_LOGICOP_ENABLED};
   b.framebuffer.zsbuf = (struct pipe_surface){&zbuf, 0, PIPE_FORMAT_Z32_FLOAT, 2};
   zbuf.ubwc_levels = 1u << 2;
   b.lrz_enabled = true;
   classify(&b, true);
   b.nondraw = true;
   classify(&b, false);
   b.nondraw = false;
   b.bypass_event = FD_EVT_BW_REJ_SCREEN;
   classify(&b, false);
   b = (struct fd_batch){.framebuffer = {.width = 1920, .height = 1080}};
   b.framebuffer.zsbuf = (struct pipe_surface){&zbuf, 0, PIPE_FORMAT_Z24_UNORM_S8_UINT, 0};
   b.bypass_event = FD_EVT_CLEAR_REJ_PARTIAL;
   classify(&b, false);
   b.bypass_event = FD_EVT_SYS_CLEAR;
   classify(&b, true);
   for (unsigned i = FD_EVT_Z32_UBWC_ALLOC; i <= FD_EVT_LRZ_INVAL_COPY; ++i)
      fd_wddm_count(i);
   dump();
   dump();
}
int main(void) {
   bool log = getenv("TOPAZ_ESCLOG")[0] == '1';
   assert(fd_wddm_trace_begin() == log && clocks == log);
   test_results(log);
   test_counters();
   const unsigned c = PIPE_CLEAR_COLOR0, blend = FD_GMEM_BLEND_ENABLED;
   setup(3048, 2032, 24, 48, blend, 0, c, 2100000);
   assert(bypass() && events[FD_EVT_SYS_BW] == (unsigned)log);
   fd_wddm_count(FD_EVT_KICK_FRAME);
   dump();
   dump();
   assert(!events[FD_EVT_SYS_BW] && !events[FD_EVT_KICK_FRAME]);
   enabled = false; assert(!bypass()); enabled = true;
   prev[1].samples_passed = 7000000; assert(!bypass());
   prev[1].samples_passed = 2100000;
   unsigned *fields[] = {&prev[1].reasons, &prev[1].draws, &prev[1].cost,
                         &prev[1].restore, &prev[1].resolve, &prev[1].cleared,
                         &b.framebuffer.cbufs[0].nr_samples, &b.framebuffer.zsbuf.nr_samples,
                         &b.framebuffer.samples, &b.framebuffer.layers, &b.framebuffer.nr_cbufs,
                         &b.framebuffer.actual_samples, &b.framebuffer.actual_layers,
                         &sub.num_draws, &b.resolve};
   for (unsigned i = 0; i < sizeof(fields)/sizeof(*fields); ++i) {
      *fields[i] += 2; assert(!bypass()); *fields[i] -= 2;
   }
   assert(bypass());
   for (unsigned bit = 1; bit <= 32; bit *= 2) {
      if (bit == blend || bit == FD_GMEM_DEPTH_ENABLED) continue;
      prev[0].reasons = prev[1].reasons = b.gmem_reason = bit;
      assert(!bypass());
   }
   setup(1920, 1080, 12, 24, blend, c, 0, 50000);
   assert(bypass());
   prev[1].samples_passed = 1200000; assert(!bypass());
   setup(640, 480, 1, 1, 0, c, 0, 640*480);
   assert(bypass());
   prev[0].samples_passed++; assert(!bypass());
   setup(640, 480, 10, 20, blend, 0, c, 400000);
   assert(!bypass());
   setup(1920, 1080, 10, 20, blend, 0, c, 400000);
   assert(bypass());
   prev[0].samples_passed = UINT32_MAX; assert(!bypass());
   b.num_draws = sub.num_draws = b.cost = 0;
   b.cleared = c;
   assert(!bypass());
   test_zs(log);
   test_clears(log);
   test_rejections(log);
   fd_autotune_fini(&at);
}
"""

if __name__ == "__main__":
    main()
