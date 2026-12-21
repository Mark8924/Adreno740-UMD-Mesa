// SPDX-License-Identifier: MIT
// Gallium-owned linear scanout buffers for the A740 present-only UMD.
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#include <d3d11.h>
#include <dxgi1_5.h>
#include <new>

#include "pipe/p_context.h"
#include "pipe/p_screen.h"
#include "util/u_debug.h"
#include "util/u_inlines.h"
#include "stw_pixelformat.h"
#include "stw_winsys.h"
#include "a740_wsi_shell.h"
#include "topazgpu_escape.h"

extern "C" bool fd_wddm_export_scanout(pipe_resource *, uint32_t *, uint32_t *,
                                       uint32_t *, uint32_t *, uint32_t *);

namespace {
constexpr unsigned max_slots = FD_WDDM_SCANOUT_SLOTS;
static_assert(max_slots <= A740_WSI_SHELL_MAX_BUFFERS);
constexpr GUID factory1_id =
   {0x770aae78, 0xf26f, 0x4dba, {0xa8, 0x29, 0x25, 0x3c, 0x83, 0xd1, 0xb3, 0x87}};
constexpr GUID factory5_id =
   {0x7632e1f5, 0xee65, 0x4dca, {0x87, 0xfd, 0x84, 0xcd, 0x75, 0xf8, 0x83, 0x8d}};

struct ShellBinding {
   PFN_A740D11SetWsiShell set;
   ShellBinding(PFN_A740D11SetWsiShell fn, A740WsiShellHook *hook) : set(fn) { set(hook); }
   ~ShellBinding() { set(nullptr); }
};

struct Slot {
   pipe_resource *resource;
   uint64_t serial;
   bool presented;
};

struct Job {
   pipe_fence_handle *fence;
   uint64_t generation, serial;
   unsigned index;
};

struct Guard {
   SRWLOCK *lock;
   explicit Guard(SRWLOCK &l) : lock(&l) { AcquireSRWLockExclusive(lock); }
   ~Guard() { ReleaseSRWLockExclusive(lock); }
   void wait(CONDITION_VARIABLE &cv) { SleepConditionVariableSRW(&cv, lock, INFINITE, 0); }
};

struct Framebuffer : stw_winsys_framebuffer {
   pipe_screen *screen;
   HWND window;
   int fd;
   DXGI_FORMAT format;
   HMODULE dxgi, d3d11, umd;
   IDXGISwapChain *chain;
   ID3D11Device *device;
   ID3D11DeviceContext *context;
   UINT flags;
   A740WsiShellHook shell;
   Slot slots[max_slots];
   unsigned count;
   unsigned acquired; // count means no outstanding acquisition
   // The WGL drawable lock serializes producers. This separate lock
   // protects the ring and publication of completed jobs to the producer.
   SRWLOCK lock;
   CONDITION_VARIABLE changed;
   HANDLE thread;
   Job jobs[2];
   unsigned head, occupied, last_front;
   uint64_t generation, serial;
   bool stop, lost, occluded;

   bool wait_drained()
   {
      Guard guard(lock);
      while (occupied)
         guard.wait(changed);
      return !lost;
   }

   bool matches(const Job &job) const
   {
      return job.generation == generation && slots[job.index].serial == job.serial;
   }

   // Only the consumer touches DXGI while jobs are in flight. It never
   // needs a pipe_context or the drawable lock to finish a submitted fence.
   bool execute(Job &job, UINT sync)
   {
      // A slow producer is not a lost swapchain. Let MSM handle hang
      // detection and propagate real submit/device errors.
      int64_t start = fd_wddm_trace_begin();
      bool done = screen->fence_finish(screen, nullptr, job.fence, UINT64_MAX);
      fd_wddm_trace_end(FD_WDDM_PRODUCER, start);
      screen->fence_reference(screen, &job.fence, nullptr);
      if (!done || lost || !matches(job) || !IsWindow(window))
         return false;

      if (occluded) {
         // No rotation is guaranteed on occlusion. Discard any predicted
         // successors until the producer can resync to the real slot.
         if (current() != LONG(job.index))
            return true;
         HRESULT test = chain->Present(0, DXGI_PRESENT_TEST);
         if (test == DXGI_STATUS_OCCLUDED)
            return true;
         if (test != S_OK)
            return false;
         occluded = false;
      }
      BOOL fullscreen = TRUE;
      UINT present_flags = 0;
      if (!sync && (flags & DXGI_SWAP_CHAIN_FLAG_ALLOW_TEARING) &&
          SUCCEEDED(chain->GetFullscreenState(&fullscreen, nullptr)) && !fullscreen)
         present_flags = DXGI_PRESENT_ALLOW_TEARING;
      if (current() != LONG(job.index))
         return false;
      start = fd_wddm_trace_begin();
      HRESULT hr = chain->Present(sync, present_flags);
      if (hr == DXGI_ERROR_INVALID_CALL && present_flags && current() == LONG(job.index)) {
         present_flags = 0;
         hr = chain->Present(0, 0);
      }
      fd_wddm_trace_end(present_flags ? FD_WDDM_TEARING : FD_WDDM_PRESENT, start);
      if (!matches(job))
         return false;
      LONG actual = current();
      occluded = hr == DXGI_STATUS_OCCLUDED;
      if (occluded && actual == LONG(job.index))
         return true;
      if (!occluded && hr != S_OK)
         return false;
      slots[job.index].presented = true;
      last_front = job.index;
      return actual == LONG((job.index + 1) % count);
   }

   static DWORD WINAPI run(void *arg)
   {
      auto *fb = static_cast<Framebuffer *>(arg);
      for (;;) {
         Job job;
         {
            Guard guard(fb->lock);
            while (!fb->occupied && !fb->stop)
               guard.wait(fb->changed);
            if (!fb->occupied)
               return 0;
            job = fb->jobs[fb->head];
         }
         bool ok = fb->execute(job, 0);
         Guard guard(fb->lock);
         fb->lost |= !ok;
         fb->jobs[fb->head] = {};
         fb->head = (fb->head + 1) % ARRAY_SIZE(fb->jobs);
         --fb->occupied;
         WakeAllConditionVariable(&fb->changed);
      }
   }

   bool retire(unsigned i, const A740WsiShellHook &hook)
   {
      if (!slots[i].presented)
         return true;
      uint32_t result;
      if (fd_wddm_wait_scanout_idle_v2(fd, hook.gem_bo[i], 25, 0, slots[i].serial, &result))
         return false;
      // Give a delayed compositor a second chance before failing acquire.
      // Never reuse on a timeout, transport failure or generation change.
      if ((result == TOPAZGPU_SCANOUT_TIMEOUT || result == TOPAZGPU_SCANOUT_BUSY) &&
          fd_wddm_wait_scanout_idle_v2(fd, hook.gem_bo[i], 100, 0, slots[i].serial, &result))
         return false;
      if (result != TOPAZGPU_SCANOUT_RETIRED)
         return false;
      slots[i].presented = false;
      return true;
   }

   LONG current()
   {
      return InterlockedCompareExchange(reinterpret_cast<volatile LONG *>(&shell.current_slot), 0, 0);
   }

   void release_device()
   {
      if (chain) chain->Release();
      if (context) context->Release();
      if (device) device->Release();
      chain = nullptr;
      context = nullptr;
      device = nullptr;
   }

   void release_slots(const A740WsiShellHook &hook)
   {
      for (unsigned i = 0; i < count; ++i) {
         // The runtime has detached these allocations. Never recycle a
         // timed-out slot into a new generation.
         retire(i, hook);
         pipe_resource_reference(&slots[i].resource, nullptr);
         slots[i] = {};
      }
   }

   ~Framebuffer()
   {
      if (thread) {
         {
            Guard guard(lock);
            stop = true;
            WakeAllConditionVariable(&changed);
         }
         WaitForSingleObject(thread, INFINITE);
         CloseHandle(thread);
      }
      release_device();
      release_slots(shell);
      if (umd) FreeLibrary(umd);
      if (d3d11) FreeLibrary(d3d11);
      if (dxgi) FreeLibrary(dxgi);
   }

   IDXGIAdapter1 *find_adapter()
   {
      LUID luid;
      if (fd_wddm_get_luid(fd, &luid.LowPart, &luid.HighPart) < 0)
         return nullptr;
      auto create = reinterpret_cast<decltype(&CreateDXGIFactory1)>(
         GetProcAddress(dxgi, "CreateDXGIFactory1"));
      IDXGIFactory1 *factory = nullptr;
      if (!create || FAILED(create(factory1_id, reinterpret_cast<void **>(&factory))))
         return nullptr;

      IDXGIFactory5 *features = nullptr;
      if (SUCCEEDED(factory->QueryInterface(factory5_id, reinterpret_cast<void **>(&features)))) {
         BOOL tearing = FALSE;
         if (SUCCEEDED(features->CheckFeatureSupport(DXGI_FEATURE_PRESENT_ALLOW_TEARING,
                                                      &tearing, sizeof(tearing))) && tearing)
            flags = DXGI_SWAP_CHAIN_FLAG_ALLOW_TEARING;
         features->Release();
      }
      IDXGIAdapter1 *adapter = nullptr;
      for (UINT i = 0; SUCCEEDED(factory->EnumAdapters1(i, &adapter)); ++i) {
         DXGI_ADAPTER_DESC1 desc = {};
         if (SUCCEEDED(adapter->GetDesc1(&desc)) &&
             desc.AdapterLuid.LowPart == luid.LowPart && desc.AdapterLuid.HighPart == luid.HighPart)
            break;
         adapter->Release();
         adapter = nullptr;
      }
      factory->Release();
      return adapter;
   }

   bool create_chain()
   {
      const wchar_t *name = sizeof(void *) == 4 ? L"adreno740_d3d11umd_x86.dll"
                                                : L"adreno740_d3d11umd.dll";
      umd = LoadLibraryExW(name, nullptr, LOAD_LIBRARY_SEARCH_SYSTEM32);
      d3d11 = LoadLibraryExW(L"d3d11.dll", nullptr, LOAD_LIBRARY_SEARCH_SYSTEM32);
      dxgi = LoadLibraryExW(L"dxgi.dll", nullptr, LOAD_LIBRARY_SEARCH_SYSTEM32);
      if (!umd || !d3d11 || !dxgi)
         return false;
      auto set_shell = reinterpret_cast<PFN_A740D11SetWsiShell>(
         GetProcAddress(umd, "A740D11SetWsiShell"));
      auto create = reinterpret_cast<decltype(&D3D11CreateDeviceAndSwapChain)>(
         GetProcAddress(d3d11, "D3D11CreateDeviceAndSwapChain"));
      if (!set_shell || !create)
         return false;
      IDXGIAdapter1 *adapter = find_adapter();
      if (!adapter)
         return false;

      DXGI_SWAP_CHAIN_DESC desc = {};
      desc.BufferCount = count;
      desc.BufferUsage = DXGI_USAGE_RENDER_TARGET_OUTPUT;
      desc.BufferDesc.Width = shell.width;
      desc.BufferDesc.Height = shell.height;
      desc.BufferDesc.Format = format;
      desc.SampleDesc.Count = 1;
      desc.SwapEffect = DXGI_SWAP_EFFECT_FLIP_DISCARD;
      desc.Windowed = TRUE;
      desc.OutputWindow = window;
      const D3D_FEATURE_LEVEL levels[] = {D3D_FEATURE_LEVEL_11_1, D3D_FEATURE_LEVEL_11_0};
      HRESULT hr;
      for (;;) {
         desc.Flags = flags;
         shell.alloc_cursor = 0;
         shell.current_slot = 0;
         {
            ShellBinding binding(set_shell, &shell);
            hr = create(adapter, D3D_DRIVER_TYPE_UNKNOWN, nullptr, 0, levels, 2,
                        D3D11_SDK_VERSION, &desc, &chain, &device, nullptr, &context);
         }
         if (SUCCEEDED(hr) || !flags)
            break;
         release_device();
         flags = 0;
      }
      adapter->Release();
      return SUCCEEDED(hr) && chain && device && shell.alloc_cursor == shell.bo_count;
   }

   bool configure(pipe_context *pipe, const pipe_resource &source)
   {
      if (!wait_drained())
         return false;
      if (!source.width0 || !source.height0)
         return chain != nullptr;
      if (chain) {
         pipe_fence_handle *fence = nullptr;
         pipe->flush(pipe, &fence, 0);
         bool done = fence && screen->fence_finish(screen, pipe, fence, UINT64_MAX);
         if (fence)
            screen->fence_reference(screen, &fence, nullptr);
         if (!done)
            return false;
      }

      pipe_resource templ = {};
      templ.target = PIPE_TEXTURE_2D;
      templ.format = source.format;
      templ.width0 = source.width0;
      templ.height0 = source.height0;
      templ.array_size = templ.depth0 = 1;
      templ.nr_samples = templ.nr_storage_samples = 1;
      templ.usage = PIPE_USAGE_DEFAULT;
      unsigned base_bind = PIPE_BIND_RENDER_TARGET | PIPE_BIND_SAMPLER_VIEW |
                           PIPE_BIND_SHARED | PIPE_BIND_SCANOUT;

      A740WsiShellHook next = {};
      next.magic = A740_WSI_SHELL_MAGIC;
      next.version = A740_WSI_SHELL_VERSION;
      next.struct_size = sizeof(next);
      next.width = templ.width0;
      next.height = templ.height0;
      next.bo_count = count;
      pipe_resource *resources[max_slots] = {};

      bool try_ubwc = (templ.width0 >= 16u &&
                       screen->resource_create_with_modifiers != nullptr &&
                       fd_wddm_dpu_ubwc_ready(fd) != 0);
      bool allocated = false;
      if (try_ubwc) {
         pipe_resource ubwc_templ = templ;
         ubwc_templ.bind = base_bind;
         const uint64_t ubwc_mod = 0x0500000000000001ULL; /* DRM_FORMAT_MOD_QCOM_COMPRESSED */
         if (screen->is_format_supported(screen, ubwc_templ.format, ubwc_templ.target, 1, 1, ubwc_templ.bind)) {
            bool ubwc_ok = true;
            for (unsigned i = 0; i < count; ++i) {
               fd_wddm_set_scanout_hint(fd, 1);
               resources[i] = screen->resource_create_with_modifiers(screen, &ubwc_templ, &ubwc_mod, 1);
               fd_wddm_set_scanout_hint(fd, 0);
               uint32_t pitch = 0, size = 0, offset = 0, alloc_flags = 0;
               if (!resources[i] ||
                   !fd_wddm_export_scanout(resources[i], &next.gem_bo[i], &pitch, &size, &offset, &alloc_flags) ||
                   (alloc_flags & TOPAZGPU_ALLOC_F_UBWC) == 0u ||
                   (i && (pitch != next.pitch || size != next.size ||
                          offset != next.bo_offset || alloc_flags != next.alloc_flags))) {
                  ubwc_ok = false;
                  break;
               }
               next.pitch = pitch;
               next.size = size;
               next.bo_offset = offset;
               next.alloc_flags = alloc_flags;
            }
            if (ubwc_ok) {
               allocated = true;
            } else {
               for (auto &res : resources)
                  pipe_resource_reference(&res, nullptr);
               next.pitch = next.size = next.bo_offset = next.alloc_flags = 0;
               for (unsigned i = 0; i < count; ++i)
                  next.gem_bo[i] = 0;
            }
         }
      }

      if (!allocated) {
         templ.bind = base_bind | PIPE_BIND_LINEAR;
         if (!screen->is_format_supported(screen, templ.format, templ.target, 1, 1, templ.bind))
            return false;
         for (unsigned i = 0; i < count; ++i) {
            fd_wddm_set_scanout_hint(fd, 1);
            resources[i] = screen->resource_create(screen, &templ);
            fd_wddm_set_scanout_hint(fd, 0);
            uint32_t pitch = 0, size = 0, offset = 0, alloc_flags = 0;
            if (!resources[i] ||
                !fd_wddm_export_scanout(resources[i], &next.gem_bo[i], &pitch, &size, &offset, &alloc_flags) ||
                (i && (pitch != next.pitch || size != next.size ||
                       offset != next.bo_offset || alloc_flags != next.alloc_flags))) {
               for (auto &res : resources)
                  pipe_resource_reference(&res, nullptr);
               return false;
            }
            next.pitch = pitch;
            next.size = size;
            next.bo_offset = offset;
            next.alloc_flags = alloc_flags;
         }
      }

      // Keep both generations alive while the runtime changes allocations.
      // On failure retire the device before dropping either set of BOs.
      A740WsiShellHook old = shell;
      shell = next;
      bool ok = chain ? SUCCEEDED(chain->ResizeBuffers(count, next.width, next.height, format, flags))
                      : create_chain();
      if (!ok || shell.alloc_cursor != shell.bo_count) {
         release_device();
         shell = old;
         for (auto &res : resources)
            pipe_resource_reference(&res, nullptr);
         return false;
      }
      if (fd_wddm_trace_begin())
         fprintf(stderr, "FD740 DXGI %ux%u buffers=%u flags=%x layout=%s\n",
                 next.width, next.height, count, flags,
                 (next.alloc_flags & TOPAZGPU_ALLOC_F_UBWC) ? "ubwc" : "linear");
      release_slots(old);
      for (unsigned i = 0; i < count; ++i)
         slots[i].resource = resources[i];
      ++generation;
      acquired = last_front = count;
      occluded = false;
      return true;
   }
};

bool acquire_back(stw_winsys_framebuffer *base, pipe_resource **out)
{
   auto *fb = static_cast<Framebuffer *>(base);
   unsigned index;
   {
      Guard guard(fb->lock);
      if (fb->lost || !fb->chain)
         return false;
      // Reserve the successor of the queue tail even before DXGI has
      // rotated. A pending job cannot be dropped without skipping a DXGI slot.
      index = fb->acquired;
      if (index == fb->count) {
         if (fb->occupied) {
            unsigned tail = (fb->head + fb->occupied - 1) % ARRAY_SIZE(fb->jobs);
            index = (fb->jobs[tail].index + 1) % fb->count;
         } else {
            index = unsigned(fb->current());
         }
      }
   }
   if (index >= fb->count || !fb->retire(index, fb->shell))
      return false;
   fb->acquired = index;
   pipe_resource_reference(out, fb->slots[index].resource);
   return true;
}

bool present_resource(stw_winsys_framebuffer *base, pipe_resource *resource,
                      pipe_fence_handle *producer, int interval)
{
   auto *fb = static_cast<Framebuffer *>(base);
   unsigned index = fb->acquired;
   if (!producer || !fb->chain || index >= fb->count || resource != fb->slots[index].resource)
      return false;
   UINT sync = interval < 0 ? 1 : interval > 4 ? 4 : interval;
   if (!sync && !fb->thread) {
      fb->thread = CreateThread(nullptr, 0, Framebuffer::run, fb, 0, nullptr);
      if (fb->thread)
         SetThreadPriority(fb->thread, THREAD_PRIORITY_ABOVE_NORMAL);
   }
   bool async = !sync && fb->thread;
   Job job = {};
   {
      Guard guard(fb->lock);
      if (fb->occupied && (!async || fb->occupied == ARRAY_SIZE(fb->jobs))) {
         int64_t start = fd_wddm_trace_begin();
         do {
            guard.wait(fb->changed);
         } while (fb->occupied && (!async || fb->occupied == ARRAY_SIZE(fb->jobs)));
         fd_wddm_trace_end(FD_WDDM_QUEUE_FULL, start);
      }
      if (fb->lost || fb->stop)
         return false;
      job = {nullptr, fb->generation, ++fb->serial, index};
      fb->screen->fence_reference(fb->screen, &job.fence, producer);
      fb->slots[index].serial = job.serial;
      fb->acquired = fb->count;
      if (async) {
         fb->jobs[(fb->head + fb->occupied) % ARRAY_SIZE(fb->jobs)] = job;
         ++fb->occupied;
         WakeConditionVariable(&fb->changed);
         return true;
      }
   }
   fb->lost = !fb->execute(job, sync);
   return !fb->lost;
}
} // namespace

extern "C" stw_winsys_framebuffer *
freedreno_wgl_create_framebuffer(pipe_screen *screen, HWND window, int pixel_format)
{
   if (!debug_get_bool_option("A740_FD_DIRECT_SCANOUT", true) || !IsWindow(window))
      return nullptr;
   auto *info = stw_pixelformat_get_info(pixel_format);
   if (!info || !(info->pfd.dwFlags & PFD_DOUBLEBUFFER) ||
       !(info->pfd.dwFlags & PFD_DRAW_TO_WINDOW) ||
       (info->pfd.dwFlags & (PFD_SUPPORT_GDI | PFD_SWAP_COPY | PFD_SWAP_EXCHANGE)))
      return nullptr;
   DXGI_FORMAT format;
   switch (info->stvis.color_format) {
   case PIPE_FORMAT_B8G8R8A8_UNORM:
   case PIPE_FORMAT_B8G8R8A8_SRGB:
   case PIPE_FORMAT_B8G8R8X8_UNORM:
      format = DXGI_FORMAT_B8G8R8A8_UNORM;
      break;
   case PIPE_FORMAT_R8G8B8A8_UNORM:
   case PIPE_FORMAT_R8G8B8A8_SRGB:
      format = DXGI_FORMAT_R8G8B8A8_UNORM;
      break;
   case PIPE_FORMAT_R10G10B10A2_UNORM:
      format = DXGI_FORMAT_R10G10B10A2_UNORM;
      break;
   default:
      return nullptr;
   }

   auto *fb = new (std::nothrow) Framebuffer{};
   if (!fb)
      return nullptr;
   fb->screen = screen;
   fb->window = window;
   fb->format = format;
   fb->fd = screen->get_screen_fd(screen);
   if (fb->fd < 0) {
      delete fb;
      return nullptr;
   }
   fb->count = fd_wddm_scanout_count();
   fb->acquired = fb->last_front = fb->count;
   fb->direct_scanout = true;
   fb->acquire_back = acquire_back;
   fb->present_resource = present_resource;
   fb->drain = [](stw_winsys_framebuffer *base, pipe_resource **front) {
      auto *fb = static_cast<Framebuffer *>(base);
      if (!fb->wait_drained())
         return false;
      if (front && fb->last_front < fb->count)
         pipe_resource_reference(front, fb->slots[fb->last_front].resource);
      return true;
   };
   fb->destroy = [](stw_winsys_framebuffer *base, pipe_context *) {
      delete static_cast<Framebuffer *>(base);
   };
   fb->resize = [](stw_winsys_framebuffer *base, pipe_context *pipe, pipe_resource *templ) {
      auto *fb = static_cast<Framebuffer *>(base);
      fb->direct_scanout = fb->configure(pipe, *templ);
   };
   return fb;
}
