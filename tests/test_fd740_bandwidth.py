#!/usr/bin/env python3
"""Run the applied FD tuner and ESC gating with synthetic completed results."""
import argparse
import os
from pathlib import Path
import subprocess
import tempfile


def section(text, start, end):
    pos = text.index(start)
    return text[pos:text.index(end, pos)]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mesa", type=Path)
    src = parser.parse_args().mesa / "src"
    fd = src / "gallium/drivers/freedreno"
    shim = src / "freedreno/drm/wddm"
    header = (shim / "fd_wddm_compat.h").read_text()
    trace = (shim / "fd_wddm.c").read_text()
    tuner = (fd / "freedreno_autotune.c").read_text()
    source = PRELUDE + section(header, "enum fd_wddm_event {", "void fd_wddm_count(")
    source += section(trace, "static unsigned events[", "static void\nrecord_time(")
    source += "static void dump(void) {\n"
    source += section(trace, "      static const char *const event_names[]", "      unsigned n = ops[")
    source += "}\n"
    source += section(tuner, "DEBUG_GET_ONCE_BOOL_OPTION(", "#endif")
    source += section(tuner, "static bool\nfallback_use_bypass(", "void\nfd_autotune_init(")
    gmem = (fd / "freedreno_gmem.c").read_text()
    source += """
static void classify(struct fd_batch *batch, bool sysmem) {
   struct pipe_framebuffer_state *pfb = &batch->framebuffer;
   if (fd_wddm_trace_begin()) {
"""
    source += section(gmem, "      if (!sysmem && !batch->nondraw)", "      /* Classify color")
    source += "   }\n}\n" + TESTS
    with tempfile.TemporaryDirectory() as tmp:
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
                        " kick_frame=1 sys_bw=1")
            assert result.stderr == (expected if mode == "1" else ""), result.stderr


PRELUDE = r"""
#include <assert.h>
#include <inttypes.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#define FD_WDDM 1
#define MAX2(x,y) ((x) > (y) ? (x) : (y))
#define DBG(...) do { if (0) printf(__VA_ARGS__); } while (0)
static bool enabled = true;
#define DEBUG_GET_ONCE_BOOL_OPTION(id, name, def) static bool debug_get_option_##id(void) { return enabled; }
#define DEBUG_GET_ONCE_NUM_OPTION(id, name, def) static unsigned debug_get_option_##id(void) { return def; }
static int esc_log = -1, clocks;
typedef struct { int64_t QuadPart; } LARGE_INTEGER;
static int QueryPerformanceCounter(LARGE_INTEGER *t) { t->QuadPart = ++clocks; return 1; }
enum { FD_GMEM_CLEARS_DEPTH_STENCIL = 1, FD_GMEM_DEPTH_ENABLED = 2,
       FD_GMEM_STENCIL_ENABLED = 4, FD_GMEM_BLEND_ENABLED = 8,
       FD_GMEM_LOGICOP_ENABLED = 16, FD_GMEM_FB_READ = 32 };
enum { PIPE_CLEAR_DEPTH = 1, PIPE_CLEAR_STENCIL = 2, PIPE_CLEAR_COLOR0 = 4 };
struct fd_resource { struct { unsigned cpp; } layout; struct fd_resource *stencil; };
struct util_format_description { bool depth, stencil; };
static const struct util_format_description formats[] = {{true, false}, {true, true}};
static struct fd_resource color, zbuf, stencil;
#define fd_resource(r) (r)
#define util_format_description(f) (&formats[f])
#define util_format_has_depth(d) ((d)->depth)
#define util_format_has_stencil(d) ((d)->stencil)
#define util_format_get_blocksize(f) (f)
#define util_format_is_yuv(f) ((f) == 99)
struct pipe_framebuffer_state {
   unsigned width, height, layers, samples, nr_cbufs, actual_samples, actual_layers;
   struct { struct fd_resource *texture; unsigned nr_samples, format; } cbufs[8], zsbuf;
};
#define util_framebuffer_get_num_samples(f) ((f)->actual_samples)
#define util_framebuffer_get_num_layers(f) ((f)->actual_layers)
struct fd_batch_result {
   unsigned draws, cost, cleared, restore, resolve, reasons;
   uint64_t samples_passed;
   struct fd_batch_result *next;
};
struct fd_batch_history { unsigned num_results; struct fd_batch_result *results; };
struct fd_autotune { struct fd_batch_history history; struct fd_batch_result cur; };
struct screen { unsigned gmem_reason_mask; };
struct context { struct screen *screen; };
struct subpass { unsigned num_draws; };
struct fd_batch {
   struct context *ctx;
   struct pipe_framebuffer_state framebuffer;
   struct fd_batch_result *autotune_result;
   struct subpass *subpass;
   bool nondraw;
   unsigned num_draws, cost, cleared, restore, resolve, gmem_reason, hash;
};
#define process_results(at) ((void)(at))
#define get_history(at,b) (&(at)->history)
#define get_result(at,h) (&(at)->cur)
#define list_for_each_entry(type,it,head,field) for (type *it = *(head); it; it = it->next)
"""

TESTS = r"""
static struct fd_autotune at;
static struct subpass sub;
static struct screen screen = {31};
static struct context ctx = {&screen};
static struct fd_batch b;
static struct fd_batch_result prev[2];
static bool bypass(void) {
   at.cur = (struct fd_batch_result){0};
   return fd_autotune_use_bypass(&at, &b);
}
static void measure(uint64_t samples) {
   at.history = (struct fd_batch_history){0};
   assert(!bypass());
   prev[0] = at.cur;
   prev[0].samples_passed = samples;
   at.history = (struct fd_batch_history){1, prev};
   assert(!bypass());
   prev[1] = prev[0];
   prev[0].next = &prev[1];
   at.history.num_results++;
}
static void setup(unsigned width, unsigned height, unsigned n, unsigned cost,
                  unsigned reasons, unsigned clear, unsigned restore, uint64_t samples) {
   b = (struct fd_batch){.ctx = &ctx, .framebuffer = {width, height, 1, 1, 1, 1, 1, {{&color, 0, 4}}, {&zbuf, 0, 0}},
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
   prev[1].samples_passed = 500001; assert(!bypass());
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
static void test_counters(void) {
   b = (struct fd_batch){.framebuffer = {.width = 1920, .height = 1080, .nr_cbufs = 2, .samples = 4},
      .num_draws = 2, .resolve = PIPE_CLEAR_DEPTH, .cleared = PIPE_CLEAR_DEPTH,
      .restore = PIPE_CLEAR_DEPTH, .gmem_reason = FD_GMEM_FB_READ |
         FD_GMEM_STENCIL_ENABLED | FD_GMEM_LOGICOP_ENABLED};
   classify(&b, true);
   b.nondraw = true;
   classify(&b, false);
   b.nondraw = false;
   classify(&b, false);
   b = (struct fd_batch){.framebuffer = {.width = 1920, .height = 1080}};
   classify(&b, false);
   dump();
   dump();
}
int main(void) {
   bool log = getenv("TOPAZ_ESCLOG")[0] == '1';
   assert(fd_wddm_trace_begin() == log && clocks == log);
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
}
"""

if __name__ == "__main__":
    main()
