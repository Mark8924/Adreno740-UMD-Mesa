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
    source += TESTS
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
            assert result.stderr == (" kick_frame=1 sys_bw=1" if mode == "1" else "")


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
enum { PIPE_CLEAR_DEPTH = 1, PIPE_CLEAR_COLOR0 = 4 };
struct pipe_framebuffer_state {
   unsigned width, height, layers, samples, nr_cbufs, actual_samples, actual_layers;
   struct { bool texture; unsigned nr_samples; } cbufs[8], zsbuf;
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
static void setup(unsigned width, unsigned height, unsigned n, unsigned cost,
                  unsigned reasons, unsigned clear, unsigned restore, uint64_t samples) {
   b = (struct fd_batch){.ctx = &ctx, .framebuffer = {width, height, 1, 1, 1, 1, 1, {{true, 0}}, {true, 0}},
      .subpass = &sub, .num_draws = n, .cost = cost, .cleared = clear, .restore = restore,
      .resolve = PIPE_CLEAR_COLOR0, .gmem_reason = reasons};
   sub.num_draws = n;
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
int main(void) {
   bool log = getenv("TOPAZ_ESCLOG")[0] == '1';
   assert(fd_wddm_trace_begin() == log && clocks == log);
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
}
"""

if __name__ == "__main__":
    main()
