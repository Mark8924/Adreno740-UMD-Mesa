#!/usr/bin/env python3
"""Run the applied Turnip BO write tracking and KMD submit wait with a fake DPU."""
import argparse
import os
from pathlib import Path
import subprocess
import tempfile


def section(src, start, end):
    a = src.index(start)
    return src[a:src.index(end, a)]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mesa", type=Path)
    parser.add_argument("--kmd", type=Path, default=Path(__file__).resolve().parents[2] / "Adreno740-KMD")
    args = parser.parse_args()
    vk = args.mesa / "src/freedreno/vulkan"
    drm = (vk / "tu_knl_drm_msm.cc").read_text()
    disp = (args.kmd / "src/disp.c").read_text()
    msm = (args.kmd / "src/msm.c").read_text()
    src = STUBS
    src += section(drm, "void\ntu_wddm_set_image_writes(", "#endif")
    src += section((vk / "tu_cmd_buffer.h").read_text(), "static inline void\ntu_wddm_image_write(", "#endif")
    src += "void render(tu_cmd_buffer *cmd_buffer) {\n"
    src += section((vk / "tu_cmd_buffer.cc").read_text(), "   /* Includes dynamic rendering,", "#endif") + "}\n"
    src += "void allocate(tu_device *device, tu_device_memory *mem) {\n"
    src += section((vk / "tu_device.cc").read_text(), "   if (!mem->lazy && mem->bo &&", "#endif") + "}\n"
    # The legacy WDDM wait must never be reached by a GPU write.
    src += section(disp, "static BOOLEAN DispIsBoScanningWithFlipInFlight(", "    /* Target 0 (Internal Dual-DSI Panel) */")
    src += "   (void)AllowNoFlipSkip; abort();\n}\n"
    src += section(disp, "static BOOLEAN DispWaitScanoutRelease(", "BOOLEAN DispIsOwnerAsidScanning(")
    src += "int submit(A740_BO **pinnedBos, unsigned pinnedCount, drm_msm_gem_submit_bo *bos) {\n"
    src += "   int st = 0; unsigned i; TimingData *Timing = nullptr;\n"
    src += section(msm, "    /* Only actual producers", "    /* No fence or space")
    src += "unpin: return st;\n}\n" + TESTS
    with tempfile.TemporaryDirectory() as tmp:
        exe = Path(tmp) / "ubwc"
        subprocess.run([os.environ.get("CXX", "c++"), "-std=c++17", "-O1", "-g",
                        "-Wall", "-Wextra", "-Werror", "-fsanitize=address,undefined",
                        "-I", args.kmd / "src", "-x", "c++", "-", "-o", exe],
                       input=src, text=True, check=True)
        subprocess.run([exe], check=True)


STUBS = r"""
#include <cassert>
#include <cstdio>
#include <cstdlib>
#include <vector>
#include "disp_flip_sync.h"
#include "msm_drm_k.h"

enum { VK_IMAGE_USAGE_TRANSFER_SRC_BIT = 1, VK_IMAGE_USAGE_TRANSFER_DST_BIT = 2,
       VK_IMAGE_USAGE_SAMPLED_BIT = 4, VK_IMAGE_USAGE_COLOR_ATTACHMENT_BIT = 16,
       VK_IMAGE_USAGE_INPUT_ATTACHMENT_BIT = 128, VK_IMAGE_USAGE_ATTACHMENT_FEEDBACK_LOOP_BIT_EXT = 256,
       VK_IMAGE_CREATE_SPARSE_BINDING_BIT = 1, VK_SAMPLE_COUNT_1_BIT = 1 };
using VkImageUsageFlags2KHR = uint64_t;
bool vk_format_is_depth_or_stencil(int fmt) { return fmt != 21; }
struct tu_bo { unsigned submit_bo_list_idx; bool wddm_implicit_writes; };
struct tu_device { int bo_mutex; drm_msm_gem_submit_bo submit_bo_list[6]; };
void mtx_lock(int *m) { assert(!*m); *m = 1; }
void mtx_unlock(int *m) { assert(*m); *m = 0; }
struct tu_image;
struct tu_device_memory {
    bool lazy;
    struct { unsigned export_handle_types, import_handle_type; } vk;
    tu_image *image;
    tu_bo *bo;
    bool wddm_track_writes;
};
struct tu_image {
    struct { unsigned mip_levels, array_layers, samples, format, usage, create_flags; } vk;
    struct { bool ubwc; } layout[1];
    tu_device_memory *mem;
};
struct tu_image_view { tu_image *image; };
struct tu_pass { unsigned attachment_count; };
struct tu_cmd_buffer {
    std::vector<tu_bo *> wddm_writes;
    struct { tu_pass *pass; tu_image_view **attachments; } state;
};
struct tu_msm_queue_submit { tu_cmd_buffer **wddm_cmds; unsigned wddm_count; };
#define util_dynarray_foreach(a,t,p) for(auto p=(a)->begin();p!=(a)->end();++p)
#define util_dynarray_append(a,b) (a)->push_back(b)

using BOOLEAN = bool;
using VOID = void;
using ULONG = unsigned;
using ULONGLONG = uint64_t;
using LONGLONG = int64_t;
using KIRQL = int;
struct LARGE_INTEGER { int64_t QuadPart; };
struct EXT_SET_PARAMETERS { int NoWakeTolerance; };
struct A740_BO { unsigned ScanId; int DisplaySeen, IsUbwcScanout; };
struct TimingData { uint64_t Scanout; };
constexpr bool TRUE=true, FALSE=false, g_DispStarted=true, g_MpoScanReleaseEvtInit=true;
constexpr int PASSIVE_LEVEL=0, STATUS_IO_TIMEOUT=-62;
int g_MpoScanWaitHits, g_MpoScanWaiters, g_MpoScanWaitTimeouts, g_MpoScanWaitSkipped;
int *g_MpoScanWaitTimer = &g_MpoScanWaiters;
#define InterlockedCompareExchange(p,a,b) (*(p))
#define InterlockedIncrement(p) (++*(p))
#define InterlockedDecrement(p) (--*(p))
#define KeGetCurrentIrql() 0
#define KeClearEvent(e) ((void)0)
#define KeAcquireSpinLock(l,i) (*(i)=0)
#define KeReleaseSpinLock(l,i) ((void)(i))
#define ExInitializeSetTimerParameters(p) ((void)(p))
#define ExSetTimer(t,d,x,p) (wake=-(d))
#define KeWaitForSingleObject(e,a,b,c,d) tick((d)->QuadPart)
int64_t now, wake, release_at;
uint64_t A740Time100ns() { return now; }
LARGE_INTEGER KeQueryPerformanceCounter(LARGE_INTEGER *f) {
    if (f) f->QuadPart = 10000000;
    return {now};
}
A740_SCAN_SLOT panel;
unsigned ctl;
void tick(int64_t cap) {
    now += wake < -cap ? wake : -cap;
    if (release_at && now >= release_at) ctl = 0;
}
bool DispScanoutBusy(const A740_BO *bo, bool *vsync) {
    a740_scan_latch(&panel, ctl);
    *vsync = true;
    return a740_scan_owns(&panel, bo->ScanId);
}
"""

TESTS = r"""
int main() {
    tu_device dev{};
    tu_bo bo[6]{};
    tu_device_memory mem[6]{};
    tu_image img[6]{};
    A740_BO objects[6]{}, *pins[6];
    auto *list = dev.submit_bo_list;
    const unsigned read = MSM_SUBMIT_BO_READ | MSM_SUBMIT_BO_NO_IMPLICIT;
    for (unsigned i=0; i<6; ++i) {
        objects[i] = {1966+i,1,1};
        pins[i] = &objects[i];
        bo[i].submit_bo_list_idx = i;
        mem[i] = {false,{1,0},&img[i],&bo[i],false};
        img[i] = {{1,1,1,21,23,0},{{true}},&mem[i]};
        list[i] = {read | MSM_SUBMIT_BO_WRITE,1966+i,0};
    }
    panel.active = 1971;
    // Original all-RW list stalls on the front buffer in every rotation.
    assert(submit(pins,6,list) == STATUS_IO_TIMEOUT && now == 250000);
    for (auto &m : mem) allocate(&dev,&m);
    tu_cmd_buffer cmd{}, *buffers[] = {&cmd};
    tu_msm_queue_submit batch{buffers,1};
    tu_pass pass{1};
    tu_image_view view{}, *attachments[] = {&view};
    cmd.state = {&pass, attachments};
    for (unsigned frame=0; frame<600; ++frame) {
        unsigned dst = frame % 6;
        cmd.wddm_writes.clear();
        view.image = &img[dst];
        render(&cmd);
        render(&cmd);
        assert(cmd.wddm_writes.size() == 1);
        tu_wddm_submit_writes(&dev,&batch,true);
        assert(list[dst].flags == (read | MSM_SUBMIT_BO_WRITE));
        assert(!submit(pins,6,list));
        tu_wddm_submit_writes(&dev,&batch,false);
        for (unsigned i=0; i<6; ++i) assert(list[i].flags == read);
        a740_scan_arm(&panel,1966+dst,0,3);
        ctl = 3;
    }
    assert(now == 250000 && g_MpoScanWaitHits == 1 && g_MpoScanWaitTimeouts == 1);
    // A real read-modify-write must wait through a missed fetch window.
    a740_scan_arm(&panel,1966,0,3);
    release_at = now + 160000;
    tu_wddm_submit_writes(&dev,&batch,true);
    assert(!submit(pins,6,list) && now == release_at);
    tu_wddm_image_write(&cmd,&img[0]);
    tu_wddm_submit_writes(&dev,&batch,true);
    assert(submit(pins,6,list) == STATUS_IO_TIMEOUT);
    assert(!g_MpoScanWaiters && !g_MpoScanWaitSkipped);
    tu_wddm_submit_writes(&dev,&batch,false);
    img[0].vk.usage |= 8; // storage alias must stay conservative
    allocate(&dev,&mem[0]);
    img[0].vk.usage &= ~8u;
    allocate(&dev,&mem[0]);
    tu_wddm_submit_writes(&dev,&batch,false);
    assert(list[0].flags & MSM_SUBMIT_BO_WRITE);
    puts("PASS: 600 six-BO flips, zero false waits, real writes blocked until release");
}
"""
if __name__ == "__main__":
    main()
