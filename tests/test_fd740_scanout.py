#!/usr/bin/env python3
"""Check native WGL slot reuse and MSM write flags on the applied Mesa tree."""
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
    drm = src / "freedreno/drm"
    wgl = src / "gallium/targets/wgl"
    compat = (drm / "wddm/fd_wddm_compat.h").read_text()
    fb = (wgl / "freedreno_dxgi_framebuffer.cpp").read_text()
    ring = (drm / "freedreno_ringbuffer_sp.c").read_text()
    msm = (drm / "msm/msm_ringbuffer_sp.c").read_text()
    blit = (src / "gallium/drivers/freedreno/a6xx/fd6_blitter.cc").read_text()
    source = HARNESS.replace("// count", section(compat, "#define FD_WDDM_SCANOUT_SLOTS ", "\n"))
    source = source.replace("// limit", section(fb, "constexpr unsigned max_slots", "constexpr GUID"))
    source = source.replace("// types", section(fb, "struct Slot {", "struct Guard {"))
    source = source.replace("// arrays", section(fb, "   A740WsiShellHook shell;", "   bool wait_drained"))
    source = source.replace("// retire", section(fb, "   bool retire(", "   LONG current()"))
    source = source.replace("// acquire", section(fb, "bool acquire_back(", "bool present_resource("))
    source = source.replace("// mark", section(ring, "void\nfd_submit_scanout_blit_src(", "static void"))
    source = source.replace("// source", section(blit, "   /* Scanout always gets a fresh batch", "#endif"))
    source = source.replace("// storage", section(msm, "   struct drm_msm_gem_submit_cmd inline_cmds[",
                                                "   struct drm_msm_gem_submit_cmd *cmds"))
    source = source.replace("// merge", section(msm, "      /* A certified blit", "         fd_submit_append_bo") + "\n      }")
    source = source.replace("// emit", section(msm, "   for (unsigned i = 0; i < fd_submit->nr_bos;", "   req.bos"))
    with tempfile.TemporaryDirectory() as tmp:
        exe = Path(tmp) / "scanout"
        subprocess.run([os.environ.get("CXX", "c++"), "-std=c++17", "-O1", "-Wall",
                        "-Werror", "-fsanitize=address,undefined", "-I", wgl,
                        "-x", "c++", "-", "-o", exe], input=source, text=True, check=True)
        subprocess.run([exe], check=True)


HARNESS = r"""
#include <cassert>
#include <initializer_list>
#define __cdecl
#include "a740_wsi_shell.h"
#define ARRAY_SIZE(a) (sizeof(a)/sizeof((a)[0]))
// count
// limit
struct pipe_resource {};
struct pipe_fence_handle {};
struct stw_winsys_framebuffer {};
// types
using SRWLOCK = int;
using CONDITION_VARIABLE = int;
using HANDLE = int;
struct Guard { explicit Guard(int &) {} };
enum { TOPAZGPU_SCANOUT_RETIRED, TOPAZGPU_SCANOUT_BUSY, TOPAZGPU_SCANOUT_TIMEOUT };
unsigned result, waits;
int fd_wddm_wait_scanout_idle_v2(int, unsigned handle, unsigned ms, unsigned flags,
                                uint64_t serial, uint32_t *out) {
   assert(!flags && handle == 105 && serial == 42 && ms == (waits ? 100u : 25u));
   ++waits;
   *out = result;
   return 0;
}
void pipe_resource_reference(pipe_resource **out, pipe_resource *r) { *out = r; }
struct Framebuffer : stw_winsys_framebuffer {
   bool chain;
   int fd;
   // arrays
   // retire
   int current() { return shell.current_slot; }
};
// acquire
void slots() {
   Framebuffer fb{};
   static_assert(ARRAY_SIZE(fb.slots) == 6);
   fb.count = fb.acquired = max_slots;
   fb.chain = true;
   fb.occupied = 2;
   fb.jobs[0].index = 3;
   fb.jobs[1].index = 4;
   pipe_resource last, first, *out = nullptr;
   fb.slots[5] = {&last, 42, true};
   fb.shell.gem_bo[5] = 105;
   result = TOPAZGPU_SCANOUT_TIMEOUT;
   assert(!acquire_back(&fb, &out) && !out && waits == 2);
   assert(fb.slots[5].presented && fb.acquired == fb.count);
   waits = 0;
   result = TOPAZGPU_SCANOUT_RETIRED;
   assert(acquire_back(&fb, &out) && out == &last && waits == 1);
   assert(acquire_back(&fb, &out) && out == &last && waits == 1);
   fb.acquired = fb.count;
   fb.head = 1;
   fb.jobs[0].index = 5;
   fb.slots[0].resource = &first;
   assert(acquire_back(&fb, &out) && out == &first && waits == 1);
}

enum { PIPE_BIND_SCANOUT = 1, MSM_SUBMIT_BO_WRITE = 2, FD_BO_SCANOUT = 32 };
struct fd_bo { unsigned handle, reloc_flags, alloc_flags; };
struct fd_submit { unsigned scanout_blit_src, nr_bos; fd_bo *bos[2]; };
#define to_fd_submit_sp(s) (s)
// mark
struct Resource {
   struct { struct { unsigned bind; bool next; } b; } b;
   struct { bool ubwc, is_mutable; } layout;
   bool needs_ubwc_clear, stencil, valid;
   fd_bo *bo;
};
unsigned merge(fd_submit *tail, fd_submit *part, unsigned read_only) {
   auto *fd_submit = tail;
   auto *fd_deferred_submit = part;
   // merge
   return read_only;
}
unsigned flags(Resource *src, Resource *dst, fd_bo *prior) {
   fd_submit current{0, 2, {src->bo, dst->bo}}, *fd_submit = &current;
   struct { struct fd_submit *submit; } job{fd_submit}, *batch = &job;
   // source
   struct drm_msm_gem_submit_cmd { uint64_t words[4]; };
   struct drm_msm_gem_submit_bo { unsigned flags, handle; uint64_t presumed; };
#define _Static_assert static_assert
// storage
   static_assert(ARRAY_SIZE(inline_bos) >= 92 && ARRAY_SIZE(inline_cmds) >= 13);
   if (prior) {
      struct fd_submit prev{0, 1, {prior}};
      read_only = merge(fd_submit, &prev, read_only);
   }
   auto *submit_bos = inline_bos;
   // emit
   assert(submit_bos[1].flags == dst->bo->reloc_flags);
   return submit_bos[0].flags;
}
int main() {
   slots();
   fd_bo a{9518, 7, FD_BO_SCANOUT}, b{9519, 7, 0}, alias = a;
   fd_submit part{a.handle, 2, {&a, &b}}, tail{0, 1, {&b}}, writer{0, 1, {&alias}};
   assert(merge(&tail, &part, 0) == a.handle);
   assert(merge(&writer, &part, 0) == 0);
   assert(merge(&tail, &writer, a.handle) == 0);
   Resource src{{{PIPE_BIND_SCANOUT, false}}, {true, false}, false, false, true, &a};
   Resource dst = src;
   dst.bo = &b;
   assert(flags(&src, &dst, nullptr) == 5 && a.reloc_flags == 7);
   assert(flags(&src, &dst, &b) == 5);
   assert(flags(&src, &dst, &alias) == 7);
   assert(flags(&src, &src, nullptr) == 7);
   for (bool *p : {&src.needs_ubwc_clear, &src.layout.is_mutable, &src.b.b.next,
                   &dst.b.b.next, &src.stencil, &dst.stencil}) {
      *p = true;
      assert(flags(&src, &dst, nullptr) == 7);
      *p = false;
   }
   src.valid = false;
   assert(flags(&src, &dst, nullptr) == 7);
   src.valid = true;
   a.alloc_flags = 0;
   assert(flags(&src, &dst, nullptr) == 7);
   a.alloc_flags = FD_BO_SCANOUT;
   src.b.b.bind = 0;
   assert(flags(&src, &dst, nullptr) == 7);
}
"""


if __name__ == "__main__":
    main()
