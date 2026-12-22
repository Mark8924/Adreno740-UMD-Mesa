#!/usr/bin/env python3
"""Exercise the actual WDDM residency helpers with fake VidMm calls and time."""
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
    parser.add_argument("mesa", type=Path, nargs="?",
                        default=Path(__file__).resolve().parents[1] / "overlay")
    wddm = parser.parse_args().mesa / "src/freedreno/drm/wddm"
    shim = (wddm / "fd_wddm.c").read_text()
    header = (wddm / "topazgpu_escape.h").read_text()
    compat = (wddm / "fd_wddm_compat.h").read_text()
    source = STUBS.replace("/* stages */", section(compat, "enum fd_wddm_stage {", "int64_t fd_wddm_trace_begin"))
    source = source.replace("/* BO */", section(
        shim, "struct fd_wddm_vidmm_bo {", "struct fd_wddm_lock_entry {"))
    source += section(shim, "static struct fd_wddm_vidmm_bo *\nfd_wddm_vidmm_get(",
                      "static bool\nfd_wddm_vidmm_wait_fence(")
    source += section(shim, "static uint64_t\nfd_wddm_vidmm_hot_budget(",
                      "static DWORD WINAPI\nfd_wddm_vidmm_idle_thread_proc(")
    source += section(shim, "static bool\nfd_wddm_vidmm_make_resident_one_locked(",
                      "static int\nfd_wddm_vidmm_gem_new(")
    source += section(header, "#define TOPAZGPU_NR_DPU_UBWC_INFO ", "\n") + "\n"
    source += section(shim, "struct wddm_stats {", "static uint64_t submit_bos")
    source += TESTS.replace("/* close */", section(
        shim, "            uint8_t wasRes = vb->resident;", "            if (lockPtr)"))
    source = source.replace("/* opcode */", section(
        shim, "   unsigned op = nr >=", "   AcquireSRWLockExclusive(&esc_stats_lock);"))
    assert shim.count("->resident = 0u;") == 1
    assert "if (!vb->resident || vb->dontneed)" in shim
    with tempfile.TemporaryDirectory() as tmp:
        exe = Path(tmp) / "vidmm"
        subprocess.run([os.environ.get("CC", "cc"), "-std=c11", "-O1", "-Wall", "-Wextra",
                        "-Werror", "-fsanitize=address,undefined", "-x", "c", "-", "-o", exe],
                       input=source, text=True, check=True)
        subprocess.run([exe], check=True)


STUBS = r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
typedef uint32_t D3DKMT_HANDLE;
typedef int NTSTATUS;
#define NT_SUCCESS(s) ((s) >= 0)
#define FD_WDDM_VIDMM_CHUNKS 2u
#define FD_WDDM_VIDMM_CHUNK_SZ 64u
#define FD_WDDM_HANDLE_MAX 128u
/* stages */
#define MSM_MADV_WILLNEED 0
#define MSM_MADV_DONTNEED 1
#define MiB (1024ULL * 1024ULL)
static const char *budget;
#define getenv(key) (assert(!strcmp(key, "TOPAZ_VIDMM_HOT_MB")), budget)
static uint64_t now = 100;
#define GetTickCount64() now
#define QueryPerformanceCounter(p) true
#define Sleep(ms) abort()
#define fd_wddm_vidmm_wait_fence(k, f) ((f) == 0)
#define fd_wddm_vidmm_ensure_idle_thread(k) ((void)(k))
/* BO */
struct drm_msm_gem_submit_bo { uint32_t handle; };
typedef struct {
   D3DKMT_HANDLE hDevice, hPagingQueue;
   uint32_t NumAllocations;
   const D3DKMT_HANDLE *AllocationList;
   uint64_t PagingFenceValue;
} A740_D3DKMT_EVICT, A740_D3DDDI_MAKERESIDENT;
struct fd_wddm_kmt_ctx {
   D3DKMT_HANDLE hDevice, hPagingQueue;
   uint64_t vidmm_hot_budget_bytes, vidmm_dontneed_bytes;
   bool vidmmReady;
   int (*pfnEvict)(A740_D3DKMT_EVICT *);
   int (*pfnMakeResident)(A740_D3DDDI_MAKERESIDENT *);
   struct fd_wddm_vidmm_bo *vidmmChunks[FD_WDDM_VIDMM_CHUNKS];
};
static unsigned evictions, makes, last;
static bool fail;
static int evict(A740_D3DKMT_EVICT *ev) {
   evictions += ev->NumAllocations;
   last = ev->AllocationList[0];
   return fail ? -1 : 0;
}
static int make(A740_D3DDDI_MAKERESIDENT *mr) {
   makes += mr->NumAllocations;
   return 0;
}
"""

TESTS = r"""
static void record(unsigned nr) {
   /* opcode */
   ops[op].count++;
}
static void close_bo(struct fd_wddm_kmt_ctx *k, struct fd_wddm_vidmm_bo *vb) {
   /* close */
   assert(wasRes);
}
int main(void) {
   (void)stages;
   assert(sizeof(ops) / sizeof(ops[0]) == 272);
   record(9); record(TOPAZGPU_NR_DPU_UBWC_INFO); record(0x100f); record(0x1010);
   assert(ops[9].count == 1 && ops[265].count == 1 && ops[271].count == 1);

   assert(fd_wddm_vidmm_hot_budget() == 128 * MiB);
   budget = "-1"; assert(fd_wddm_vidmm_hot_budget() == 128 * MiB);
   budget = "1x"; assert(fd_wddm_vidmm_hot_budget() == 128 * MiB);
   budget = "18446744073709551615"; assert(fd_wddm_vidmm_hot_budget() == 128 * MiB);
   budget = "1";
   struct fd_wddm_vidmm_bo chunk[64] = {0}, other[64] = {0};
   struct fd_wddm_kmt_ctx dev = {
      .vidmmReady = true, .pfnEvict = evict, .pfnMakeResident = make,
      .vidmm_hot_budget_bytes = fd_wddm_vidmm_hot_budget(), .vidmmChunks = {chunk, other}
   }, *k = &dev;
   struct fd_wddm_vidmm_bo *a = &chunk[1], *b = &other[0];
   *a = (struct fd_wddm_vidmm_bo){.hAlloc = 1, .resident = 1, .size = MiB};
   *b = (struct fd_wddm_vidmm_bo){.hAlloc = 64, .resident = 1, .size = MiB / 16};
#define mark(v) fd_wddm_vidmm_madvise_locked(k, v, MSM_MADV_DONTNEED)
#define bytes dev.vidmm_dontneed_bytes
   a->pinned = 1; mark(a); a->pinned = 0;
   a->lockCount = 1; mark(a); a->lockCount = 0;
   assert(!bytes && !a->dontneed);
   mark(a); mark(a);
   assert(a->lastUsedMs == now && a->dontneed && bytes == MiB && !evictions);
   fail = true; mark(b);
   assert(bytes == MiB + b->size && b->resident && b->dontneed);
   fail = false; mark(b); mark(b);
   assert(bytes == MiB && !b->resident && !b->dontneed && last == 64 && evictions == 2);
   fd_wddm_vidmm_madvise_locked(k, a, MSM_MADV_WILLNEED);
   fd_wddm_vidmm_madvise_locked(k, a, MSM_MADV_WILLNEED);
   assert(!bytes && !a->dontneed && a->resident);
   mark(a);
   assert(fd_wddm_vidmm_make_resident_one_locked(k, a, false));
   assert(!makes && !bytes && !a->dontneed);
   mark(a);
   struct drm_msm_gem_submit_bo bos[] = {{1}, {1}, {64}, {64}};
   assert(fd_wddm_vidmm_make_resident_submit_locked(k, bos, 4, false));
   assert(makes == 1 && !bytes && !a->dontneed && b->resident);

   mark(b);
   fail = true;
   assert(!fd_wddm_vidmm_evict_idle_locked(k, 0, 1) && bytes == b->size);
   fail = false;
   assert(fd_wddm_vidmm_evict_idle_locked(k, 0, 1) == b->size);
   assert(last == 64 && a->resident && !bytes && !b->dontneed);
   assert(fd_wddm_vidmm_make_resident_one_locked(k, b, false));
   mark(b);
   now += 2999;
   assert(!fd_wddm_vidmm_evict_idle_locked(k, 15000, MiB));
   now++;
   assert(fd_wddm_vidmm_evict_idle_locked(k, 15000, MiB) == b->size);
   assert(!bytes && !b->resident && a->resident);
   now += 12000;
   assert(fd_wddm_vidmm_evict_idle_locked(k, 15000, MiB) == MiB);
   assert(!a->resident && !bytes);
   budget = "0"; k->vidmm_hot_budget_bytes = fd_wddm_vidmm_hot_budget();
   assert(fd_wddm_vidmm_make_resident_one_locked(k, a, false));
   mark(a); assert(!a->resident && !bytes);
   k->vidmm_hot_budget_bytes = MiB;
   assert(fd_wddm_vidmm_make_resident_one_locked(k, a, false));
   mark(a); close_bo(k, a);
   fd_wddm_vidmm_drop_residency_locked(k, a);
   assert(!bytes && !a->hAlloc && !a->dontneed);
}
"""


if __name__ == "__main__":
    main()
