#!/usr/bin/env python3
"""Exercise the applied private fence and present payload paths with fake DRM."""
import argparse
import os
from pathlib import Path
import subprocess
import tempfile


def function(path, name):
    src = path.read_text()
    pos = src.index("\n" + name + "(")
    start = src.rindex("\n", 0, pos) + 1
    return src[start:src.index("\n}", pos) + 2] + "\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mesa", type=Path)
    args = parser.parse_args()
    vk = args.mesa / "src/vulkan"
    wddm = args.mesa / "src/freedreno/drm/wddm"
    source = PRELUDE + next(line for line in (wddm / "fd_wddm_compat.h").read_text().splitlines()
                            if line.startswith("#define FD_WDDM_SCANOUT_SLOTS ")) + "\n"
    for name in ("vk_common_ResetFences", "wddm_wait_fence", "vk_common_GetFenceStatus",
                 "vk_common_WaitForFences"):
        source += function(vk / "runtime/vk_fence.c", name)
    source += function(vk / "wsi/wsi_common.c", "wsi_wddm_take_binary")
    source += function(wddm / "fd_wddm.c", "fd_wddm_wsi_buffer_count")
    source += function(wddm / "fd_wddm.c", "fd_wddm_scanout_count")
    kopper = (args.mesa / "src/gallium/drivers/zink/zink_kopper.c").read_text()
    start = kopper.index("   const bool infinite = timeout == UINT64_MAX;")
    end = kopper.index("#endif", start) + len("#endif")
    assert end < kopper.index("simple_mtx_lock(&cdt->swapchain->lock)", kopper.index("\nkopper_acquire("))
    source += KOPPER + kopper[start:end] + "\n   return waits;\n}\n"
    win32 = (vk / "wsi/wsi_common_win32.cpp").read_text()
    start = win32.index("   unsigned num_images = create_info->minImageCount;")
    source += next(line for line in win32.splitlines()
                   if line.startswith("#define A740_WSI_SHELL_MAX_BUFFERS ")) + "\n"
    source += """
static unsigned images(int mode, unsigned count, bool sw) {
   struct { unsigned minImageCount; } info = {count}, *create_info = &info;
   struct { bool sw; } device = {sw}, *wsi_device = &device;
"""
    source += win32[start:win32.index("#else", start)] + "   return num_images;\n}\n"
    with tempfile.TemporaryDirectory() as tmp:
        exe = Path(tmp) / "present"
        subprocess.run([os.environ.get("CC", "cc"), "-std=c11", "-O2", "-Wall",
                        "-Werror", "-x", "c", "-", "-o", exe],
                       input=source + TESTS, text=True, check=True)
        subprocess.run([exe], check=True)


KOPPER = r"""
#define DETECT_OS_WINDOWS 1
enum { KOPPER_WIN32 = 1, VK_DRIVER_ID_MESA_TURNIP = 2 };
#define zink_driverid(screen) driver
#define util_queue_fence_is_signalled(f) (*(f))
#define util_queue_fence_wait(f) (++waits, *(f) = true)
static unsigned handoff(uint64_t timeout, bool async, int type, int driver,
                        VkPresentModeKHR mode, bool done) {
   unsigned waits = 0;
   struct chain { struct { VkPresentModeKHR presentMode; } scci; bool present_fence; }
      chain = {{mode}, done};
   struct { bool async; int type; struct chain *swapchain; }
      dt = {async, type, &chain}, *cdt = &dt;
"""

PRELUDE = r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#define _WIN32 1
#define FD_WDDM 1
#define VKAPI_ATTR
#define VKAPI_CALL
#define VK_FROM_HANDLE(type, name, h) struct type *name = (h)
#define SWAP(a,b) do { unsigned t = (a); (a) = (b); (b) = t; } while (0)
#define MESA_TRACE_FUNC()
#define STACK_ARRAY(type, name, n) type name[8]
#define STACK_ARRAY_FINISH(name)
#define os_time_get_absolute_timeout(x) (x)
#define vk_device_check_status(d) ((d)->status)
#define vk_device_is_lost(d) ((d)->lost)
#define vk_sync_as_drm_syncobj(s) (s)
#define vk_sync_type_is_drm_syncobj(type) ((type) == 1)
#define vk_fence_get_active_sync(f) ((f)->temporary ? (f)->temporary : &(f)->permanent)
#define vk_fence_reset_temporary(d,f) ((f)->temporary = NULL)
#define vk_drm_syncobj_copy_payloads 1
#define vk_sync_reset(d,s) ((d)->reset_error)
#define vk_sync_wait_many(d,n,w,f,t) (++many, (void)(f), (void)(w), VK_SUCCESS)
#define getenv(k) (assert(!strcmp((k), "TOPAZ_WSI_BUFFERS")), option)
#define wsi_swapchain_get_present_mode(d,c) mode
typedef enum { VK_PRESENT_MODE_FIFO_KHR, VK_PRESENT_MODE_IMMEDIATE_KHR,
               VK_PRESENT_MODE_MAILBOX_KHR } VkPresentModeKHR;
static const char *option;
typedef int VkResult, VkBool32;
typedef uint64_t VkPipelineStageFlags2;
enum { VK_SUCCESS, VK_TIMEOUT, VK_NOT_READY, VK_ERROR_DEVICE_LOST,
       VK_SEMAPHORE_TYPE_BINARY, VK_QUEUE_SUBMIT_MODE_IMMEDIATE };
enum vk_sync_wait_flags { VK_SYNC_WAIT_COMPLETE, VK_SYNC_WAIT_PENDING, VK_SYNC_WAIT_ANY };
struct vk_drm_syncobj { int type, flags; unsigned syncobj; };
struct vk_sync_wait { struct vk_drm_syncobj *sync; uint64_t wait_value, stage_mask; };
typedef struct vk_device { int copy_sync_payloads, submit_mode, status, lost, reset_error; } *VkDevice;
typedef struct vk_fence {
   struct vk_drm_syncobj *temporary;
   int wddm_complete;
   struct vk_drm_syncobj permanent;
} *VkFence;
typedef struct vk_semaphore {
   int type;
   struct vk_drm_syncobj *temporary;
   struct vk_drm_syncobj permanent;
} *VkSemaphore;
static int result, pending, waits, many;
static int vk_sync_wait(VkDevice d, struct vk_drm_syncobj *s, int value, int flags, uint64_t ns) {
   (void)d; (void)s; (void)value;
   if (flags == VK_SYNC_WAIT_PENDING) {
      assert(ns == UINT64_MAX);
      ++pending;
   } else {
      assert(flags == VK_SYNC_WAIT_COMPLETE);
      ++waits;
   }
   return result;
}
"""

TESTS = r"""
int main(void) {
   assert(handoff(UINT64_MAX, true, 1, 2, VK_PRESENT_MODE_IMMEDIATE_KHR, false) == 1);
   assert(handoff(UINT64_MAX, true, 1, 2, VK_PRESENT_MODE_MAILBOX_KHR, false) == 1);
   assert(!handoff(UINT64_MAX, true, 1, 2, VK_PRESENT_MODE_IMMEDIATE_KHR, true));
   assert(!handoff(UINT64_MAX, true, 1, 2, VK_PRESENT_MODE_FIFO_KHR, false));
   assert(!handoff(UINT64_MAX, false, 1, 2, VK_PRESENT_MODE_IMMEDIATE_KHR, false));
   assert(!handoff(UINT64_MAX, true, 0, 2, VK_PRESENT_MODE_IMMEDIATE_KHR, false));
   assert(!handoff(UINT64_MAX, true, 1, 0, VK_PRESENT_MODE_IMMEDIATE_KHR, false));
   assert(!handoff(0, true, 1, 2, VK_PRESENT_MODE_IMMEDIATE_KHR, false));
   assert(!handoff(5000, true, 1, 2, VK_PRESENT_MODE_IMMEDIATE_KHR, false));
   struct vk_device d = {.copy_sync_payloads = 1, .submit_mode = VK_QUEUE_SUBMIT_MODE_IMMEDIATE};
   struct vk_semaphore sem = {VK_SEMAPHORE_TYPE_BINARY, NULL, {1, 0, 17}};
   struct vk_fence fence = {NULL, 0, {1, 0, 23}};
   VkFence list[] = {&fence, &fence};
   int r = -1;
   const struct { const char *value; unsigned vulkan, native; } cases[] = {
      {NULL, 6, 6}, {"4", 4, 4}, {"5", 5, 5}, {"6", 6, 6}, {"7", 7, 6}, {"8", 8, 6},
      {"", 6, 6}, {"3", 6, 6}, {"9", 6, 6}, {"40", 6, 6}, {"5x", 6, 6},
   };
   for (unsigned i = 0; i < sizeof(cases) / sizeof(cases[0]); i++) {
      option = cases[i].value;
      assert(fd_wddm_scanout_count() == cases[i].native);
      assert(images(VK_PRESENT_MODE_IMMEDIATE_KHR, 2, false) == cases[i].vulkan);
      assert(images(VK_PRESENT_MODE_MAILBOX_KHR, 2, false) == cases[i].vulkan);
      assert(images(VK_PRESENT_MODE_MAILBOX_KHR, 10, false) == 10);
      assert(images(VK_PRESENT_MODE_MAILBOX_KHR, 20, false) == 16);
      assert(images(VK_PRESENT_MODE_FIFO_KHR, 2, false) == 3);
      assert(images(VK_PRESENT_MODE_IMMEDIATE_KHR, 2, true) == 2);
   }

   assert(wsi_wddm_take_binary(&d, &sem, &fence, &r) && r == VK_SUCCESS);
   assert(sem.permanent.syncobj == 23 && fence.permanent.syncobj == 17 && !pending);
   d.submit_mode = 0;
   result = VK_ERROR_DEVICE_LOST;
   assert(wsi_wddm_take_binary(&d, &sem, &fence, &r) && r == result && pending == 1);
   assert(sem.permanent.syncobj == 23 && fence.permanent.syncobj == 17);
   result = 0;
   assert(wsi_wddm_take_binary(&d, &sem, &fence, &r) && !r && pending == 2);
   assert(sem.permanent.syncobj == 17 && fence.permanent.syncobj == 23);
   sem.temporary = &sem.permanent;
   assert(!wsi_wddm_take_binary(&d, &sem, &fence, &r));
   sem.temporary = NULL;
   sem.permanent.flags = 1;
   assert(!wsi_wddm_take_binary(&d, &sem, &fence, &r));
   sem.permanent.flags = 0;
   sem.type = 0;
   assert(!wsi_wddm_take_binary(&d, &sem, &fence, &r));
   sem.type = VK_SEMAPHORE_TYPE_BINARY;
   d.copy_sync_payloads = 0;
   assert(!wsi_wddm_take_binary(&d, &sem, &fence, &r) && pending == 2);

   result = VK_TIMEOUT;
   assert(vk_common_GetFenceStatus(&d, &fence) == VK_NOT_READY);
   assert(vk_common_WaitForFences(&d, 1, list, true, 7) == VK_TIMEOUT && waits == 2);
   result = VK_SUCCESS;
   assert(!vk_common_GetFenceStatus(&d, &fence));
   assert(!vk_common_WaitForFences(&d, 1, list, false, 7) && waits == 3);
   assert(!vk_common_WaitForFences(&d, 2, list, false, 7) && many == 1);
   d.status = VK_ERROR_DEVICE_LOST;
   assert(vk_common_WaitForFences(&d, 1, list, true, 0) == d.status);
   d.lost = 1;
   assert(vk_common_GetFenceStatus(&d, &fence) == VK_ERROR_DEVICE_LOST);
   d.status = d.lost = 0;
   d.reset_error = VK_ERROR_DEVICE_LOST;
   assert(vk_common_ResetFences(&d, 1, list) == d.reset_error && !fence.wddm_complete);
   d.reset_error = 0;
   assert(!vk_common_ResetFences(&d, 1, list));
   fence.permanent.flags = 2;
   assert(!vk_common_GetFenceStatus(&d, &fence) && !fence.wddm_complete);
   fence.permanent.flags = 0;
   fence.temporary = &sem.permanent;
   assert(!vk_common_GetFenceStatus(&d, &fence) && !fence.wddm_complete);
   assert(!vk_common_ResetFences(&d, 1, list));
   assert(!vk_common_GetFenceStatus(&d, &fence) && waits == 6);
   assert(!vk_common_ResetFences(&d, 1, list));
   result = VK_TIMEOUT;
   assert(vk_common_GetFenceStatus(&d, &fence) == VK_NOT_READY && waits == 7);
}
"""

if __name__ == "__main__":
    main()
