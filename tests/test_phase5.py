#!/usr/bin/env python3
"""Run applied Phase 5 policies with simulated framebuffer, DRM and DXGI state."""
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
    parser.add_argument("mesa", type=Path, help="Mesa tree after both overlays")
    src = parser.parse_args().mesa / "src"
    fd = (src / "gallium/drivers/freedreno/freedreno_autotune.c").read_text()
    emit = (src / "gallium/drivers/freedreno/a6xx/fd6_emit.cc").read_text()
    tu = (src / "freedreno/vulkan/tu_knl_drm_msm.cc").read_text()
    header = (src / "freedreno/vulkan/tu_device.h").read_text()
    wsi = (src / "vulkan/wsi/wsi_common_win32.cpp").read_text()
    # A fallthrough to Mesa's history lookup means no small-pass override.
    source = HARNESS.replace("/* option */", section(fd, "DEBUG_GET_ONCE_BOOL_OPTION(", "\n#endif"))
    compat = (src / "freedreno/drm/wddm/fd_wddm_compat.h").read_text()
    source = source.replace("/* events */", section(compat, "enum fd_wddm_event {", "void fd_wddm_count("))
    source = source.replace("/* blend */", section(
        emit, "         if (pfb->nr_cbufs == 1)", "#endif"))
    source = source.replace("/* autotune */", section(
        fd, "bool\nfd_autotune_use_bypass(", "   struct fd_batch_history *history = get_history"))
    source = source.replace("/* fields */", section(
        header, "   uint64_t fault_count;", "\n#endif") + "\n#endif")
    source = source.replace("/* init */", section(
        tu, "   dev->wddm_initial_fault_count =", "\n#endif"))
    source = source.replace("/* status */", section(
        tu, "static VkResult\nmsm_device_check_status(", "\n}") + "\n}")
    # Include the closing brace of the creation-only block. This exercises
    # the actual scope of the setting when the swapchain is reused.
    source = source.replace("/* latency */", section(
        wsi, "      chain->d3d11.shell = shell;", "   chain->d3d11.active = true;"))
    with tempfile.TemporaryDirectory() as tmp:
        exe = Path(tmp) / "phase5"
        subprocess.run([os.environ.get("CXX", "c++"), "-std=c++17", "-Wall", "-Werror",
                        "-O1", "-fsanitize=address,undefined", "-x", "c++", "-", "-o", exe], input=source, text=True, check=True)
        subprocess.run([exe], check=True)


HARNESS = r"""
#include <cassert>
#include <cstdint>
#include <cstring>
#define FD_WDDM 1
static const char *option;
static bool debug_get_bool_option(const char *name, bool fallback) {
   assert(!strcmp(name, fallback ? "A740_FD_SMALLPASS_SYSMEM" : "TOPAZ_DISABLE_STATUS_CACHE"));
   return option ? !strcmp(option, "1") : fallback;
}
#define DEBUG_GET_ONCE_BOOL_OPTION(id,name,fallback) \
   static bool debug_get_option_##id() { return debug_get_bool_option(name, fallback); }
static int64_t draw_limit = 8;
#define DEBUG_GET_ONCE_NUM_OPTION(id,name,fallback) \
   static int64_t debug_get_option_##id() { \
      assert(!strcmp(name, "A740_FD_SYSMEM_MAX_DRAWS") && fallback == 8); \
      return draw_limit; \
   }
/* option */
enum { FD_GMEM_CLEARS_DEPTH_STENCIL = 1, FD_GMEM_DEPTH_ENABLED = 2,
       FD_GMEM_STENCIL_ENABLED = 4, FD_GMEM_BLEND_ENABLED = 8,
       FD_GMEM_LOGICOP_ENABLED = 16, FD_GMEM_FB_READ = 32 };
enum { PIPE_CLEAR_DEPTH = 1, PIPE_CLEAR_COLOR0 = 4, PIPE_CLEAR_COLOR = 0x3fc };
struct pipe_framebuffer_state {
   unsigned width, height, samples, layers, nr_cbufs;
   struct { bool texture; unsigned nr_samples; } cbufs[2];
   unsigned actual_samples, actual_layers;
   struct { bool texture; unsigned nr_samples; } zsbuf;
};
#define util_framebuffer_get_num_samples(fb) ((fb)->actual_samples)
#define util_framebuffer_get_num_layers(fb) ((fb)->actual_layers)
struct fd_autotune { bool results; };
/* events */
// Zero-draw policy is exercised in test_fd740_bandwidth.py.
#define debug_get_option_fd_clear_sysmem() false
#define clear_decision(batch) FD_EVT_CLEAR_REJ_FAST
struct screen_state { unsigned gmem_reason_mask, gen; };
struct context { screen_state *screen; };
struct fd_batch {
   context *ctx;
   pipe_framebuffer_state framebuffer;
   unsigned num_draws, cost, gmem_reason, cleared, restore;
   fd_wddm_event bypass_event;
};
#define process_results(at) ((void)(at))
#define fallback_use_bypass(batch) false
/* autotune */
   return false;
}
static void test_passes() {
   screen_state screen = {63};
   context owner = {&screen};
   const unsigned depth = FD_GMEM_CLEARS_DEPTH_STENCIL | FD_GMEM_DEPTH_ENABLED;
   const unsigned clear = PIPE_CLEAR_COLOR0 | PIPE_CLEAR_DEPTH;
   fd_batch b = {&owner, {1920, 1080, 0, 0, 1, {{true, 0}}, 1, 1, {true, 0}}, 1, 3, depth, clear, 0};
   fd_autotune at{true};
   auto bypass = [&]() { return fd_autotune_use_bypass(&at, &b); };
   auto &fb = b.framebuffer;
   assert(bypass());
   fb.width--; assert(!bypass());
   fb.width = 3048; fb.height = 2032; assert(bypass());
   b.num_draws = 8; b.cost = 24; assert(bypass());
   b.cost++; assert(!bypass());
   b.num_draws = 9; assert(!bypass());
   draw_limit = 9; assert(bypass());
   draw_limit = 512;
   b.num_draws = 512; assert(!bypass());
   b.num_draws = 0; b.cost = 0; assert(!bypass());
   b.num_draws = 1; b.cost = 3;
   draw_limit = 0; assert(!bypass());
   draw_limit = 8;
   b.cleared = PIPE_CLEAR_DEPTH; assert(!bypass());
   b.cleared = PIPE_CLEAR_COLOR0; assert(!bypass());
   b.gmem_reason = 0; b.cost = 1; assert(bypass());
   b.cleared = 0; assert(!bypass());
   b.cleared = clear; b.cost = 3; b.gmem_reason = depth;
   b.restore = PIPE_CLEAR_COLOR0; assert(!bypass());
   b.restore = PIPE_CLEAR_DEPTH; assert(!bypass());
   b.restore = 0;
   struct Blend { struct { bool blend_enable; } rt[1]; bool logicop_enable; } blend = {};
   auto track = [&]() {
      struct { fd_batch *batch; Blend *blend; } state = {&b, &blend}, *ctx = &state;
      auto *pfb = &fb;
      /* blend */
   };
   blend.rt[0].blend_enable = true; track();
   blend.rt[0].blend_enable = false; track(); assert(!bypass());
   b.gmem_reason = depth;
   blend.logicop_enable = true; track(); assert(!bypass());
   b.gmem_reason = FD_GMEM_STENCIL_ENABLED; assert(!bypass());
   b.gmem_reason = FD_GMEM_FB_READ; assert(!bypass());
   b.gmem_reason = 64; assert(!bypass());
   b.gmem_reason = depth;
   fb.nr_cbufs = 0; assert(!bypass());
   fb.nr_cbufs = 2; assert(!bypass());
   fb.nr_cbufs = 1;
   fb.cbufs[0].texture = false; assert(!bypass());
   fb.cbufs[0].texture = true;
   unsigned *fields[] = {&fb.samples, &fb.layers, &fb.actual_samples,
                         &fb.actual_layers, &fb.cbufs[0].nr_samples, &fb.zsbuf.nr_samples};
   for (auto field : fields) {
      unsigned saved = *field;
      *field = 2; assert(!bypass());
      *field = saved;
   }
   assert(bypass());
   option = "0"; assert(!bypass());
   option = nullptr;
}

using VkResult = int;
enum { VK_SUCCESS, VK_ERROR_DEVICE_LOST, MSM_PARAM_FAULTS };
struct tu_device {
   int fd;
   bool vk;
   /* fields */
};
static void init(tu_device *dev) {
   dev->fault_count = 42;
   /* init */
}
static uint64_t now, count = 42;
static int calls, error;
static uint64_t GetTickCount64() { return now; }
static int tu_drm_get_param(int, int param, uint64_t *out) {
   assert(param == MSM_PARAM_FAULTS);
   ++calls;
   *out = count;
   return error;
}
static bool vk_device_is_lost(bool *lost) { return *lost; }
static int vk_device_set_lost(bool *lost, const char *, ...) {
   *lost = true;
   return VK_ERROR_DEVICE_LOST;
}
/* status */
static void test_status() {
   tu_device a = {}, b = {};
   init(&a); init(&b);
   assert(!msm_device_check_status(&a) && calls == 1);
   now = 15;
   assert(!msm_device_check_status(&a) && calls == 1);
   assert(!msm_device_check_status(&b) && calls == 2);
   now = 16;
   assert(!msm_device_check_status(&a) && calls == 3);
   b.fault_count = ++count;
   assert(msm_device_check_status(&b) == VK_ERROR_DEVICE_LOST && calls == 4 && b.vk);
   now = 32;
   assert(msm_device_check_status(&a) == VK_ERROR_DEVICE_LOST && calls == 5 && a.vk);
   assert(a.wddm_last_clean_ms == 16 && a.fault_count == count);
   a = {}; init(&a);
   count = 42; error = -1;
   assert(msm_device_check_status(&a) == VK_ERROR_DEVICE_LOST && calls == 6 && a.vk);
   assert(a.wddm_last_clean_ms == UINT64_MAX);
   error = 0;
   a = {}; init(&a);
   assert(!msm_device_check_status(&a) && calls == 7);
   a.vk = true;
   assert(msm_device_check_status(&a) == VK_ERROR_DEVICE_LOST);
   option = "1";
   a = {}; init(&a);
   assert(!msm_device_check_status(&a) && calls == 8);
   assert(!msm_device_check_status(&a) && calls == 9);
}

using UINT = unsigned;
#define getenv(key) (assert(!strcmp((key), "TOPAZ_DXGI_LATENCY")), option)
#define IID_PPV_ARGS(ptr) ptr
#define SUCCEEDED(hr) ((hr) >= 0)
struct IDXGIDevice1 {
   unsigned latency, releases, queries;
   bool fail;
   int QueryInterface(IDXGIDevice1 **out) {
      queries++;
      if (fail) return -1;
      *out = this;
      return 0;
   }
   void SetMaximumFrameLatency(UINT val) { latency = val; }
   void Release() { ++releases; }
};
static void configure(IDXGIDevice1 *dev, bool reused) {
   struct { struct { IDXGIDevice1 *dev; int shell; } d3d11; } obj = {{dev, 0}}, *chain = &obj;
   if (!reused) {
      int shell = 1;
      /* latency */
}
int main() {
   test_passes();
   test_status();
   const struct { const char *value; unsigned expected; } cases[] = {
      {nullptr, 0}, {"0", 0}, {"1", 1}, {"2", 2}, {"3", 3}, {"4", 0}, {"12", 0}, {"1x", 0}, {"", 0},
   };
   for (auto [value, expected] : cases) {
      option = value;
      for (int reused = 0; reused <= 1; ++reused) {
         IDXGIDevice1 dev = {};
         configure(&dev, reused);
         assert(dev.latency == expected && dev.queries == !!expected && dev.releases == dev.queries);
      }
   }
   IDXGIDevice1 missing = {};
   missing.fail = true;
   option = "2";
   configure(&missing, true);
   assert(missing.queries == 1 && !missing.latency && !missing.releases);
}
"""


if __name__ == "__main__":
    main()
