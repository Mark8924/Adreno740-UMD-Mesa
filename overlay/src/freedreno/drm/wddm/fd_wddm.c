/*
 * libdrm subset for freedreno/turnip on Windows: every DRM ioctl becomes one TopazGpu escape
 * (topazgpu_escape.h) to the WDDM KMD, which implements the Linux msm driver's ioctls + DRM
 * syncobjs with the exact same structs.
 *
 * "fds" are small integers (0x7000..0x70FF) handed out by:
 *   - fd_wddm_open(): bound to D3D10/11 UMD's gdikmt escape callback
 *   - fd_wddm_open_kmt(): standalone GDI32 D3DKMT channel (Vulkan Turnip ICD & OpenGL WGL ICD)
 */
#include <unistd.h>
#include <sys/syscall.h>
#include <sys/ioctl.h>
#include <errno.h>
#include <stdio.h>
#include <io.h>
#include <stdbool.h>
#include <stdlib.h>
#include <string.h>
#include <stdarg.h>
#include <time.h>

#ifndef WIN32_LEAN_AND_MEAN
#define WIN32_LEAN_AND_MEAN
#endif
#ifndef NOMINMAX
#define NOMINMAX
#endif
#include <windows.h>
#include <winternl.h>
#include <d3dkmthk.h>

#include "xf86drm.h"
#include "sys/mman.h"
#include "drm-uapi/msm_drm.h"
#include "topazgpu_escape.h"
#include "pthread.h"
#include "poll.h"
#include "sys/sysinfo.h"

#define FD_WDDM_BASE           0x7000
#define FD_WDDM_MAX            256
#define FD_WDDM_HANDLE_MAX     65536u
#define FD_WDDM_MADVISE_MIN_KB 64u

typedef void (*fd_wddm_cleanup_fn)(void *ctx);

struct fd_wddm_slot {
   fd_wddm_escape_fn escape;
   fd_wddm_cleanup_fn cleanup;
   void *ctx;
   int refs;
   /* Per-fd BO madvise metadata + per-slot lock so concurrent devices in one process
    * (e.g. DWM, Edge, Steam) NEVER collide on handle indices or contend on a global lock! */
   SRWLOCK   bo_meta_lock;
   uint32_t *bo_size_kb;
   uint8_t  *bo_madv_sent;
};

static struct fd_wddm_slot fds[FD_WDDM_MAX];
static SRWLOCK fds_lock = SRWLOCK_INIT;

static int
fd_wddm_open_internal(fd_wddm_escape_fn escape, void *ctx, fd_wddm_cleanup_fn cleanup)
{
   int ret = -1;
   uint32_t *sz = (uint32_t *)calloc(FD_WDDM_HANDLE_MAX, sizeof(uint32_t));
   uint8_t  *mv = (uint8_t *)calloc(FD_WDDM_HANDLE_MAX, sizeof(uint8_t));
   if (!sz || !mv) {
      free(sz);
      free(mv);
      return -1;
   }

   AcquireSRWLockExclusive(&fds_lock);
   for (int i = 0; i < FD_WDDM_MAX; i++) {
      if (fds[i].refs == 0) {
         fds[i].escape = escape;
         fds[i].cleanup = cleanup;
         fds[i].ctx = ctx;
         fds[i].refs = 1;
         fds[i].bo_size_kb = sz;
         fds[i].bo_madv_sent = mv;
         ret = FD_WDDM_BASE + i;
         break;
      }
   }
   ReleaseSRWLockExclusive(&fds_lock);

   if (ret < 0) {
      free(sz);
      free(mv);
   }
   return ret;
}

int
fd_wddm_open(fd_wddm_escape_fn escape, void *ctx)
{
   return fd_wddm_open_internal(escape, ctx, NULL);
}

/* ---- Standalone GDI32 D3DKMT escape channel for Vulkan Turnip & OpenGL WGL ICDs ---- */
struct fd_wddm_kmt_ctx {
   HMODULE gdi32;
   D3DKMT_HANDLE hAdapter;
   D3DKMT_HANDLE hDevice;
   PFND3DKMT_ESCAPE pfnEscape;
   PFND3DKMT_DESTROYDEVICE pfnDestroyDevice;
   PFND3DKMT_CLOSEADAPTER pfnCloseAdapter;
   PFND3DKMT_QUERYRESOURCEINFO pfnQueryResourceInfo;
   PFND3DKMT_OPENRESOURCE pfnOpenResource;
   PFND3DKMT_DESTROYALLOCATION pfnDestroyAllocation;
   PFND3DKMT_CREATECONTEXT pfnCreateContext;
   PFND3DKMT_DESTROYCONTEXT pfnDestroyContext;
   PFND3DKMT_RENDER pfnRender;
   D3DKMT_HANDLE hTelemContext;
   void *telemCmdBuf;
   UINT telemCmdBufSize;
   UINT telemAllocListSize;
   UINT telemPatchListSize;
   LONG telemTried;
   LONG telemFailCount;
   LONG telemLock;
   LONGLONG lastTelemQpc;
   LONGLONG qpcFreq;
};

/* Fire-and-forget Node 0 (3D) telemetry ping carrying A740_TELEM_MAGIC ('TELM') so
 * Windows Task Manager reports real per-process GMU GPU utilization for EVERY Vulkan,
 * OpenGL (Zink), and D3D11 (DXVK) process without blocking rendering. */
static void
fd_wddm_kmt_notify_telemetry(struct fd_wddm_kmt_ctx *k)
{
   if (!k || !k->pfnCreateContext || !k->pfnRender || k->qpcFreq <= 0)
      return;
   if (k->telemTried && !k->hTelemContext)
      return;

   LARGE_INTEGER now;
   QueryPerformanceCounter(&now);
   LONGLONG minTicks = (k->qpcFreq * 32LL) / 1000LL; /* <= 1 ping per 32 ms (~31 Hz, plenty for 1 Hz Task Manager) */
   if (k->lastTelemQpc > 0 && (now.QuadPart - k->lastTelemQpc) < minTicks)
      return;

   if (InterlockedCompareExchange(&k->telemLock, 1, 0) != 0)
      return;

   if (k->lastTelemQpc > 0 && (now.QuadPart - k->lastTelemQpc) < minTicks) {
      InterlockedExchange(&k->telemLock, 0);
      return;
   }

   if (!k->hTelemContext && !k->telemTried) {
      k->telemTried = 1;
      D3DKMT_CREATECONTEXT cc;
      memset(&cc, 0, sizeof(cc));
      cc.hDevice = k->hDevice;
      cc.NodeOrdinal = 0;    /* A740_NODE_3D (Task Manager primary 3D engine) */
      cc.EngineAffinity = 1;
      if (NT_SUCCESS(k->pfnCreateContext(&cc)) && cc.hContext &&
          cc.pCommandBuffer && cc.CommandBufferSize >= 8u) {
         k->hTelemContext = cc.hContext;
         k->telemCmdBuf = cc.pCommandBuffer;
         k->telemCmdBufSize = cc.CommandBufferSize;
         k->telemAllocListSize = cc.AllocationListSize;
         k->telemPatchListSize = cc.PatchLocationListSize;
      } else if (cc.hContext && k->pfnDestroyContext) {
         D3DKMT_DESTROYCONTEXT dc;
         memset(&dc, 0, sizeof(dc));
         dc.hContext = cc.hContext;
         k->pfnDestroyContext(&dc);
      }
   }

   if (k->hTelemContext && k->telemCmdBuf && k->telemCmdBufSize >= 8u) {
      ((UINT *)k->telemCmdBuf)[0] = 0x54454C4Du; /* A740_TELEM_MAGIC ('TELM') */
      ((UINT *)k->telemCmdBuf)[1] = GetCurrentProcessId();

      D3DKMT_RENDER rc;
      memset(&rc, 0, sizeof(rc));
      rc.hContext = k->hTelemContext;
      rc.CommandOffset = 0;
      rc.CommandLength = 8;
      rc.NewCommandBufferSize = k->telemCmdBufSize;
      rc.NewAllocationListSize = k->telemAllocListSize;
      rc.NewPatchLocationListSize = k->telemPatchListSize;

      k->lastTelemQpc = now.QuadPart;
      if (NT_SUCCESS(k->pfnRender(&rc))) {
         k->telemFailCount = 0;
         if (rc.pNewCommandBuffer) {
            k->telemCmdBuf = rc.pNewCommandBuffer;
            if (rc.NewCommandBufferSize >= 8u)
               k->telemCmdBufSize = rc.NewCommandBufferSize;
         }
         if (rc.QueuedBufferCount >= 3u) {
            /* Back off slightly if EngThread already has telemetry buffers queued */
            k->lastTelemQpc = now.QuadPart + minTicks;
         }
      } else {
         if (++k->telemFailCount >= 4 && k->pfnDestroyContext) {
            D3DKMT_DESTROYCONTEXT dc;
            memset(&dc, 0, sizeof(dc));
            dc.hContext = k->hTelemContext;
            k->pfnDestroyContext(&dc);
            k->hTelemContext = 0;
            k->telemCmdBuf = NULL;
         }
      }
   }

   InterlockedExchange(&k->telemLock, 0);
}

static int
fd_wddm_kmt_escape(void *ctx, void *data, unsigned size)
{
   struct fd_wddm_kmt_ctx *k = (struct fd_wddm_kmt_ctx *)ctx;
   D3DKMT_ESCAPE esc;
   if (!k || !k->pfnEscape)
      return -1;
   memset(&esc, 0, sizeof(esc));
   esc.hAdapter = k->hAdapter;
   esc.hDevice = k->hDevice;
   esc.Type = D3DKMT_ESCAPE_DRIVERPRIVATE;
   esc.pPrivateDriverData = data;
   esc.PrivateDriverDataSize = size;
   return NT_SUCCESS(k->pfnEscape(&esc)) ? 0 : -1;
}

static void
fd_wddm_kmt_cleanup(void *ctx)
{
   struct fd_wddm_kmt_ctx *k = (struct fd_wddm_kmt_ctx *)ctx;
   if (!k)
      return;
   if (k->hTelemContext && k->pfnDestroyContext) {
      D3DKMT_DESTROYCONTEXT dc;
      memset(&dc, 0, sizeof(dc));
      dc.hContext = k->hTelemContext;
      k->pfnDestroyContext(&dc);
      k->hTelemContext = 0;
      k->telemCmdBuf = NULL;
   }
   if (k->hDevice && k->pfnDestroyDevice) {
      D3DKMT_DESTROYDEVICE dd;
      memset(&dd, 0, sizeof(dd));
      dd.hDevice = k->hDevice;
      k->pfnDestroyDevice(&dd);
   }
   if (k->hAdapter && k->pfnCloseAdapter) {
      D3DKMT_CLOSEADAPTER ca;
      memset(&ca, 0, sizeof(ca));
      ca.hAdapter = k->hAdapter;
      k->pfnCloseAdapter(&ca);
   }
   if (k->gdi32)
      FreeLibrary(k->gdi32);
   free(k);
}

static bool
fd_wddm_probe_adapter(PFND3DKMT_ESCAPE pfnEscape, D3DKMT_HANDLE hAdapter, D3DKMT_HANDLE hDevice)
{
   struct topazgpu_escape e;
   memset(&e, 0, sizeof(e));
   e.magic = TOPAZGPU_ESC_MAGIC;
   e.nr = TOPAZGPU_NR_VERSION;
   e.size = sizeof(struct topazgpu_version);

   D3DKMT_ESCAPE esc;
   memset(&esc, 0, sizeof(esc));
   esc.hAdapter = hAdapter;
   esc.hDevice = hDevice;
   esc.Type = D3DKMT_ESCAPE_DRIVERPRIVATE;
   esc.pPrivateDriverData = &e;
   esc.PrivateDriverDataSize = sizeof(e);

   bool ok = false;
   if (NT_SUCCESS(pfnEscape(&esc)) && e.ret == 0) {
      const struct topazgpu_version *v = (const struct topazgpu_version *)e.data;
      if (strncmp(v->name, "msm", 3) == 0)
         ok = true;
   }
   return ok;
}

int
fd_wddm_open_kmt(void)
{
   HMODULE gdi32 = LoadLibraryA("gdi32.dll");
   if (!gdi32)
      return -1;

   PFND3DKMT_ENUMADAPTERS2 pfnEnum2 =
      (PFND3DKMT_ENUMADAPTERS2)GetProcAddress(gdi32, "D3DKMTEnumAdapters2");
   PFND3DKMT_OPENADAPTERFROMHDC pfnOpenHdc =
      (PFND3DKMT_OPENADAPTERFROMHDC)GetProcAddress(gdi32, "D3DKMTOpenAdapterFromHdc");
   PFND3DKMT_CREATEDEVICE pfnCreateDev =
      (PFND3DKMT_CREATEDEVICE)GetProcAddress(gdi32, "D3DKMTCreateDevice");
   PFND3DKMT_DESTROYDEVICE pfnDestroyDev =
      (PFND3DKMT_DESTROYDEVICE)GetProcAddress(gdi32, "D3DKMTDestroyDevice");
   PFND3DKMT_CLOSEADAPTER pfnCloseAdapter =
      (PFND3DKMT_CLOSEADAPTER)GetProcAddress(gdi32, "D3DKMTCloseAdapter");
   PFND3DKMT_ESCAPE pfnEscape =
      (PFND3DKMT_ESCAPE)GetProcAddress(gdi32, "D3DKMTEscape");

   if (!pfnCreateDev || !pfnDestroyDev || !pfnCloseAdapter || !pfnEscape) {
      FreeLibrary(gdi32);
      return -1;
   }

   D3DKMT_HANDLE matchedAdapter = 0;
   D3DKMT_HANDLE matchedDevice = 0;

   if (pfnEnum2) {
      D3DKMT_ENUMADAPTERS2 ea;
      memset(&ea, 0, sizeof(ea));
      if (NT_SUCCESS(pfnEnum2(&ea)) && ea.NumAdapters > 0) {
         D3DKMT_ADAPTERINFO *infos =
            (D3DKMT_ADAPTERINFO *)calloc(ea.NumAdapters, sizeof(D3DKMT_ADAPTERINFO));
         if (infos) {
            ea.pAdapters = infos;
            if (NT_SUCCESS(pfnEnum2(&ea))) {
               for (ULONG i = 0; i < ea.NumAdapters; i++) {
                  D3DKMT_HANDLE ha = infos[i].hAdapter;
                  if (!ha)
                     continue;
                  if (!matchedAdapter) {
                     D3DKMT_CREATEDEVICE cd;
                     memset(&cd, 0, sizeof(cd));
                     cd.hAdapter = ha;
                     if (NT_SUCCESS(pfnCreateDev(&cd))) {
                        if (fd_wddm_probe_adapter(pfnEscape, ha, cd.hDevice)) {
                           matchedAdapter = ha;
                           matchedDevice = cd.hDevice;
                           continue;
                        }
                        D3DKMT_DESTROYDEVICE dd = { cd.hDevice };
                        pfnDestroyDev(&dd);
                     }
                  }
                  D3DKMT_CLOSEADAPTER ca = { ha };
                  pfnCloseAdapter(&ca);
               }
            }
            free(infos);
         }
      }
   }

   if (!matchedAdapter && pfnOpenHdc) {
      HDC hdc = GetDC(NULL);
      if (hdc) {
         D3DKMT_OPENADAPTERFROMHDC oa;
         memset(&oa, 0, sizeof(oa));
         oa.hDc = hdc;
         if (NT_SUCCESS(pfnOpenHdc(&oa))) {
            D3DKMT_CREATEDEVICE cd;
            memset(&cd, 0, sizeof(cd));
            cd.hAdapter = oa.hAdapter;
            if (NT_SUCCESS(pfnCreateDev(&cd))) {
               if (fd_wddm_probe_adapter(pfnEscape, oa.hAdapter, cd.hDevice)) {
                  matchedAdapter = oa.hAdapter;
                  matchedDevice = cd.hDevice;
               } else {
                  D3DKMT_DESTROYDEVICE dd = { cd.hDevice };
                  pfnDestroyDev(&dd);
                  D3DKMT_CLOSEADAPTER ca = { oa.hAdapter };
                  pfnCloseAdapter(&ca);
               }
            } else {
               D3DKMT_CLOSEADAPTER ca = { oa.hAdapter };
               pfnCloseAdapter(&ca);
            }
         }
         ReleaseDC(NULL, hdc);
      }
   }

   if (!matchedAdapter || !matchedDevice) {
      FreeLibrary(gdi32);
      return -1;
   }

   struct fd_wddm_kmt_ctx *k = (struct fd_wddm_kmt_ctx *)calloc(1, sizeof(*k));
   if (!k) {
      D3DKMT_DESTROYDEVICE dd = { matchedDevice };
      pfnDestroyDev(&dd);
      D3DKMT_CLOSEADAPTER ca = { matchedAdapter };
      pfnCloseAdapter(&ca);
      FreeLibrary(gdi32);
      return -1;
   }
   k->gdi32 = gdi32;
   k->hAdapter = matchedAdapter;
   k->hDevice = matchedDevice;
   k->pfnEscape = pfnEscape;
   k->pfnDestroyDevice = pfnDestroyDev;
   k->pfnCloseAdapter = pfnCloseAdapter;
   k->pfnQueryResourceInfo =
      (PFND3DKMT_QUERYRESOURCEINFO)GetProcAddress(gdi32, "D3DKMTQueryResourceInfo");
   k->pfnOpenResource =
      (PFND3DKMT_OPENRESOURCE)GetProcAddress(gdi32, "D3DKMTOpenResource");
   k->pfnDestroyAllocation =
      (PFND3DKMT_DESTROYALLOCATION)GetProcAddress(gdi32, "D3DKMTDestroyAllocation");
   k->pfnCreateContext =
      (PFND3DKMT_CREATECONTEXT)GetProcAddress(gdi32, "D3DKMTCreateContext");
   k->pfnDestroyContext =
      (PFND3DKMT_DESTROYCONTEXT)GetProcAddress(gdi32, "D3DKMTDestroyContext");
   k->pfnRender =
      (PFND3DKMT_RENDER)GetProcAddress(gdi32, "D3DKMTRender");
   {
      LARGE_INTEGER freq;
      if (QueryPerformanceFrequency(&freq))
         k->qpcFreq = freq.QuadPart;
   }

   int fd = fd_wddm_open_internal(fd_wddm_kmt_escape, k, fd_wddm_kmt_cleanup);
   if (fd < 0)
      fd_wddm_kmt_cleanup(k);
   return fd;
}

int
fd_wddm_open_shared_handle(int fd, void *hGlobalShare,
                           unsigned *out_bo, unsigned *out_offset,
                           unsigned *out_pitch, unsigned *out_size)
{
   if (!hGlobalShare || !out_bo)
      return -1;
   *out_bo = 0;
   if (out_offset) *out_offset = 0;
   if (out_pitch) *out_pitch = 0;
   if (out_size) *out_size = 0;

   int tmp_fd = -1;
   struct fd_wddm_kmt_ctx *k = NULL;

   if (fd >= FD_WDDM_BASE && fd < FD_WDDM_BASE + FD_WDDM_MAX) {
      AcquireSRWLockShared(&fds_lock);
      if (fds[fd - FD_WDDM_BASE].refs > 0 &&
          fds[fd - FD_WDDM_BASE].escape == fd_wddm_kmt_escape) {
         k = (struct fd_wddm_kmt_ctx *)fds[fd - FD_WDDM_BASE].ctx;
      }
      ReleaseSRWLockShared(&fds_lock);
   }
   if (!k) {
      tmp_fd = fd_wddm_open_kmt();
      if (tmp_fd < 0)
         return -1;
      AcquireSRWLockShared(&fds_lock);
      if (fds[tmp_fd - FD_WDDM_BASE].refs > 0)
         k = (struct fd_wddm_kmt_ctx *)fds[tmp_fd - FD_WDDM_BASE].ctx;
      ReleaseSRWLockShared(&fds_lock);
   }
   if (!k || !k->pfnQueryResourceInfo || !k->pfnOpenResource || !k->pfnDestroyAllocation) {
      if (tmp_fd >= 0) fd_wddm_close(tmp_fd);
      return -1;
   }

   D3DKMT_QUERYRESOURCEINFO qri;
   memset(&qri, 0, sizeof(qri));
   qri.hDevice = k->hDevice;
   qri.hGlobalShare = (D3DKMT_HANDLE)(uintptr_t)hGlobalShare;
   if (!NT_SUCCESS(k->pfnQueryResourceInfo(&qri)) || qri.NumAllocations == 0 ||
       qri.TotalPrivateDriverDataSize < sizeof(struct topazgpu_alloc)) {
      if (tmp_fd >= 0) fd_wddm_close(tmp_fd);
      return -1;
   }

   D3DDDI_OPENALLOCATIONINFO *openInfos =
      (D3DDDI_OPENALLOCATIONINFO *)calloc(qri.NumAllocations, sizeof(*openInfos));
   void *totalPriv = calloc(1, qri.TotalPrivateDriverDataSize);
   void *resPriv = qri.ResourcePrivateDriverDataSize ? calloc(1, qri.ResourcePrivateDriverDataSize) : NULL;
   void *rtPriv = qri.PrivateRuntimeDataSize ? calloc(1, qri.PrivateRuntimeDataSize) : NULL;

   int rc = -1;
   if (openInfos && totalPriv) {
      D3DKMT_OPENRESOURCE opr;
      memset(&opr, 0, sizeof(opr));
      opr.hDevice = k->hDevice;
      opr.hGlobalShare = (D3DKMT_HANDLE)(uintptr_t)hGlobalShare;
      opr.NumAllocations = qri.NumAllocations;
      opr.pOpenAllocationInfo = openInfos;
      opr.pTotalPrivateDriverDataBuffer = totalPriv;
      opr.TotalPrivateDriverDataBufferSize = qri.TotalPrivateDriverDataSize;
      opr.pResourcePrivateDriverData = resPriv;
      opr.ResourcePrivateDriverDataSize = qri.ResourcePrivateDriverDataSize;
      opr.pPrivateRuntimeData = rtPriv;
      opr.PrivateRuntimeDataSize = qri.PrivateRuntimeDataSize;

      if (NT_SUCCESS(k->pfnOpenResource(&opr))) {
         const struct topazgpu_alloc *a =
            (const struct topazgpu_alloc *)openInfos[0].pPrivateDriverData;
         if (a && openInfos[0].PrivateDriverDataSize >= sizeof(*a) &&
             a->magic == TOPAZGPU_ALLOC_MAGIC && a->bo != 0) {
            *out_bo = a->bo;
            if (out_offset) *out_offset = a->bo_offset;
            if (out_pitch) *out_pitch = a->pitch;
            if (out_size) *out_size = a->size;
            rc = 0;
         }
         D3DKMT_DESTROYALLOCATION da;
         memset(&da, 0, sizeof(da));
         da.hDevice = k->hDevice;
         da.hResource = opr.hResource;
         k->pfnDestroyAllocation(&da);
      }
   }

   free(rtPriv);
   free(resPriv);
   free(totalPriv);
   free(openInfos);
   if (tmp_fd >= 0) fd_wddm_close(tmp_fd);
   return rc;
}

void
fd_wddm_detach(void *ctx)
{
   AcquireSRWLockExclusive(&fds_lock);
   for (int i = 0; i < FD_WDDM_MAX; i++) {
      if (fds[i].refs > 0 && fds[i].ctx == ctx) {
         fds[i].refs = 0;
         fds[i].escape = NULL;
         fds[i].cleanup = NULL;
         fds[i].ctx = NULL;
         AcquireSRWLockExclusive(&fds[i].bo_meta_lock);
         uint32_t *sz = fds[i].bo_size_kb;
         uint8_t *mv = fds[i].bo_madv_sent;
         fds[i].bo_size_kb = NULL;
         fds[i].bo_madv_sent = NULL;
         ReleaseSRWLockExclusive(&fds[i].bo_meta_lock);
         free(sz);
         free(mv);
      }
   }
   ReleaseSRWLockExclusive(&fds_lock);
}

int
fd_wddm_close(int fd)
{
   int i = fd - FD_WDDM_BASE;
   if (i < 0 || i >= FD_WDDM_MAX)
      return _close(fd);

   fd_wddm_cleanup_fn cleanup = NULL;
   void *ctx = NULL;
   uint32_t *sz = NULL;
   uint8_t *mv = NULL;

   AcquireSRWLockExclusive(&fds_lock);
   if (fds[i].refs <= 0) {
      ReleaseSRWLockExclusive(&fds_lock);
      return -1;
   }
   if (--fds[i].refs == 0) {
      cleanup = fds[i].cleanup;
      ctx = fds[i].ctx;
      fds[i].escape = NULL;
      fds[i].cleanup = NULL;
      fds[i].ctx = NULL;
      AcquireSRWLockExclusive(&fds[i].bo_meta_lock);
      sz = fds[i].bo_size_kb;
      mv = fds[i].bo_madv_sent;
      fds[i].bo_size_kb = NULL;
      fds[i].bo_madv_sent = NULL;
      ReleaseSRWLockExclusive(&fds[i].bo_meta_lock);
   }
   ReleaseSRWLockExclusive(&fds_lock);

   free(sz);
   free(mv);
   if (cleanup)
      cleanup(ctx);
   return 0;
}

/* Optional escape telemetry (TOPAZ_ESCLOG=1) */
static unsigned esc_count[256];
static ULONGLONG esc_t0;
static int esc_log = -1;
static unsigned esc_new_sz[8][4];

static void
esc_stats_new(const void *data)
{
   const struct drm_msm_gem_new *r = (const struct drm_msm_gem_new *)data;
   unsigned c = r->size <= 4096 ? 0 : r->size <= 16384 ? 1 : r->size <= 65536 ? 2 : r->size <= 262144 ? 3 :
                r->size <= 1048576 ? 4 : r->size <= 4194304 ? 5 : r->size <= 16777216 ? 6 : 7;
   unsigned f = (r->flags & MSM_BO_CACHED_COHERENT) ? 1 : (r->flags & MSM_BO_CACHED) ? 2 : (r->flags & MSM_BO_UNCACHED) ? 3 : 0;
   esc_new_sz[c][f]++;
}

static void
esc_stats(unsigned nr)
{
   if (esc_log < 0) {
      const char *e = getenv("TOPAZ_ESCLOG");
      esc_log = e && e[0] == '1';
   }
   if (!esc_log)
      return;
   esc_count[nr & 0xff]++;
   ULONGLONG now = GetTickCount64();
   if (!esc_t0)
      esc_t0 = now;
   if (now - esc_t0 >= 1000) {
      fprintf(stderr, "ESC/s:");
      for (unsigned i = 0; i < 256; i++)
         if (esc_count[i])
            fprintf(stderr, " %02x=%u", i, esc_count[i]);
      fprintf(stderr, "\n");
      memset(esc_new_sz, 0, sizeof(esc_new_sz));
      memset(esc_count, 0, sizeof(esc_count));
      esc_t0 = now;
   }
}

/* Standard WDDM process GPU scheduling priority -> Linux drm/msm 4-ring priority
 * (0=REALTIME highest .. 3=LOW lowest). Uses Microsoft's documented
 * gdi32!D3DKMTGetProcessSchedulingPriorityClass(GetCurrentProcess(), &cls) with
 * zero hardcoded process names. Only applies when the Vulkan/Turnip caller asked
 * for default/medium priority (prio == 2) so explicit VK_EXT_global_priority
 * overrides are always preserved. */
typedef NTSTATUS (APIENTRY *PFND3DKMT_GETPROCPRIO_LOCAL)(HANDLE hProcess, int *pPriority);

static uint32_t
fd_wddm_map_default_submitqueue_prio(uint32_t requested_prio)
{
   if (requested_prio != 2u)
      return requested_prio;

   static LONG s_init = 0;
   static PFND3DKMT_GETPROCPRIO_LOCAL s_pfnGetProcPrio = NULL;
   if (InterlockedCompareExchange(&s_init, 1, 0) == 0) {
      HMODULE gdi = GetModuleHandleA("gdi32.dll");
      if (!gdi)
         gdi = LoadLibraryA("gdi32.dll");
      if (gdi) {
         s_pfnGetProcPrio = (PFND3DKMT_GETPROCPRIO_LOCAL)
            GetProcAddress(gdi, "D3DKMTGetProcessSchedulingPriorityClass");
      }
      InterlockedExchange(&s_init, 2);
   } else {
      while (InterlockedCompareExchange(&s_init, 2, 2) != 2)
         SwitchToThread();
   }

   if (!s_pfnGetProcPrio)
      return requested_prio;

   int wddm_cls = 2; /* D3DKMT_SCHEDULINGPRIORITYCLASS_NORMAL */
   if (!NT_SUCCESS(s_pfnGetProcPrio(GetCurrentProcess(), &wddm_cls)))
      return requested_prio;

   switch (wddm_cls) {
   case 5: /* D3DKMT_SCHEDULINGPRIORITYCLASS_REALTIME (e.g. DWM compositor) */
      return 0u;
   case 4: /* D3DKMT_SCHEDULINGPRIORITYCLASS_HIGH */
   case 3: /* D3DKMT_SCHEDULINGPRIORITYCLASS_ABOVE_NORMAL (e.g. Game Mode / elevated) */
      return 1u;
   case 2: /* D3DKMT_SCHEDULINGPRIORITYCLASS_NORMAL */
      return 2u;
   case 1: /* D3DKMT_SCHEDULINGPRIORITYCLASS_BELOW_NORMAL */
   case 0: /* D3DKMT_SCHEDULINGPRIORITYCLASS_IDLE */
      return 3u;
   default:
      return requested_prio;
   }
}

static int
esc(int fd, unsigned nr, void *data, unsigned size)
{
   int i = fd - FD_WDDM_BASE;
   if (i < 0 || i >= FD_WDDM_MAX || size > TOPAZGPU_ESC_MAX_DATA)
      return -EINVAL;

   if (nr == DRM_COMMAND_BASE + DRM_MSM_GEM_MADVISE && size >= sizeof(struct drm_msm_gem_madvise)) {
      struct drm_msm_gem_madvise *ma = (struct drm_msm_gem_madvise *)data;
      if (ma->handle < FD_WDDM_HANDLE_MAX) {
         bool bypass = false;
         AcquireSRWLockExclusive(&fds[i].bo_meta_lock);
         uint32_t *sz = fds[i].bo_size_kb;
         uint8_t  *mv = fds[i].bo_madv_sent;
         if (sz && mv) {
            if (ma->madv == MSM_MADV_DONTNEED) {
               if (sz[ma->handle] < FD_WDDM_MADVISE_MIN_KB && !mv[ma->handle]) {
                  bypass = true;
               } else {
                  mv[ma->handle] = 1u;
               }
            } else if (ma->madv == MSM_MADV_WILLNEED) {
               if (!mv[ma->handle])
                  bypass = true;
            }
         }
         ReleaseSRWLockExclusive(&fds[i].bo_meta_lock);
         if (bypass) {
            ma->retained = 1;
            return 0;
         }
      }
   }

   esc_stats(nr);
   if (esc_log > 0 && nr == DRM_COMMAND_BASE + DRM_MSM_GEM_NEW)
      esc_stats_new(data);

   fd_wddm_escape_fn fn = NULL;
   void *ctx = NULL;
   AcquireSRWLockShared(&fds_lock);
   if (fds[i].refs > 0) {
      fn = fds[i].escape;
      ctx = fds[i].ctx;
   }
   ReleaseSRWLockShared(&fds_lock);
   if (!fn)
      return -EBADF;

   /* Stack-allocated 8-byte aligned escape packet (1040 B) eliminates UCRT heap lock
    * + calloc/free churn across concurrent DXVK/Turnip worker threads on every DRM ioctl.
    * Only initialize the 16-byte header + active payload instead of zeroing 1040 B per ioctl. */
   union {
      struct topazgpu_escape e;
      uint64_t align8;
   } pkt;
   pkt.e.magic = TOPAZGPU_ESC_MAGIC;
   pkt.e.nr = nr;
   pkt.e.size = size;
   pkt.e.ret = 0;
   if (size && data)
      memcpy(pkt.e.data, data, size);
   if (nr == DRM_COMMAND_BASE + DRM_MSM_SUBMITQUEUE_NEW &&
       size >= sizeof(struct drm_msm_submitqueue)) {
      struct drm_msm_submitqueue *sq_pkt = (struct drm_msm_submitqueue *)pkt.e.data;
      sq_pkt->prio = fd_wddm_map_default_submitqueue_prio(sq_pkt->prio);
   }

   int ret = fn(ctx, &pkt.e, sizeof(pkt.e));
   if (ret == 0) {
      ret = pkt.e.ret;
      if (size && data)
         memcpy(data, pkt.e.data, size);
      if (ret == 0) {
         if (nr == DRM_COMMAND_BASE + DRM_MSM_GEM_NEW && size >= sizeof(struct drm_msm_gem_new)) {
            const struct drm_msm_gem_new *gn = (const struct drm_msm_gem_new *)data;
            if (gn->handle < FD_WDDM_HANDLE_MAX) {
               AcquireSRWLockExclusive(&fds[i].bo_meta_lock);
               if (fds[i].bo_size_kb && fds[i].bo_madv_sent) {
                  fds[i].bo_size_kb[gn->handle] = (uint32_t)((gn->size + 1023ULL) / 1024ULL);
                  fds[i].bo_madv_sent[gn->handle] = 0u;
               }
               ReleaseSRWLockExclusive(&fds[i].bo_meta_lock);
            }
         } else if (nr == TOPAZGPU_NR_GEM_OPEN && size >= sizeof(struct drm_gem_open)) {
            const struct drm_gem_open *go = (const struct drm_gem_open *)data;
            if (go->handle < FD_WDDM_HANDLE_MAX) {
               AcquireSRWLockExclusive(&fds[i].bo_meta_lock);
               if (fds[i].bo_size_kb)
                  fds[i].bo_size_kb[go->handle] = (uint32_t)((go->size + 1023ULL) / 1024ULL);
               ReleaseSRWLockExclusive(&fds[i].bo_meta_lock);
            }
         } else if (nr == TOPAZGPU_NR_GEM_CLOSE && size >= sizeof(struct drm_gem_close)) {
            const struct drm_gem_close *gc = (const struct drm_gem_close *)data;
            if (gc->handle < FD_WDDM_HANDLE_MAX) {
               AcquireSRWLockExclusive(&fds[i].bo_meta_lock);
               if (fds[i].bo_size_kb && fds[i].bo_madv_sent) {
                  fds[i].bo_size_kb[gc->handle] = 0u;
                  fds[i].bo_madv_sent[gc->handle] = 0u;
               }
               ReleaseSRWLockExclusive(&fds[i].bo_meta_lock);
            }
         } else if (nr == DRM_COMMAND_BASE + DRM_MSM_GEM_MADVISE && size >= sizeof(struct drm_msm_gem_madvise)) {
            const struct drm_msm_gem_madvise *ma = (const struct drm_msm_gem_madvise *)data;
            if (ma->handle < FD_WDDM_HANDLE_MAX && ma->madv == MSM_MADV_WILLNEED && ma->retained) {
               AcquireSRWLockExclusive(&fds[i].bo_meta_lock);
               if (fds[i].bo_madv_sent)
                  fds[i].bo_madv_sent[ma->handle] = 0u;
               ReleaseSRWLockExclusive(&fds[i].bo_meta_lock);
            }
         } else if (nr == DRM_COMMAND_BASE + DRM_MSM_GEM_SUBMIT && fn == fd_wddm_kmt_escape) {
            fd_wddm_kmt_notify_telemetry((struct fd_wddm_kmt_ctx *)ctx);
         }
      }
   } else {
      ret = -EIO;
   }
   return ret;
}

/* Map Linux kernel negative errno from KMD escape to Windows UCRT errno */
static int
fd_wddm_linux_errno_to_ucrt(int linux_err)
{
   switch (linux_err) {
   case 62:  return ETIME;      /* Linux ETIME (62) -> UCRT ETIME (137) */
   case 110: return ETIMEDOUT;  /* Linux ETIMEDOUT (110) -> UCRT ETIMEDOUT (138) */
   case 38:  return ENOSYS;     /* Linux ENOSYS (38) -> UCRT ENOSYS (40) */
   case 95:  return EOPNOTSUPP; /* Linux EOPNOTSUPP (95) -> UCRT EOPNOTSUPP (130) */
   default:  return linux_err;
   }
}

/* libdrm convention: 0 or -1 with errno for drmIoctl, -errno for drmCommand* */
int
drmIoctl(int fd, unsigned long request, void *arg)
{
   int ret = esc(fd, request & 0xff, arg, IOCPARM_LEN(request));
   if (ret < 0) {
      errno = fd_wddm_linux_errno_to_ucrt(-ret);
      return -1;
   }
   return 0;
}

int drmCommandNone(int fd, unsigned long idx) { int r = esc(fd, DRM_COMMAND_BASE + idx, NULL, 0); return r < 0 ? -fd_wddm_linux_errno_to_ucrt(-r) : 0; }
int drmCommandRead(int fd, unsigned long idx, void *data, unsigned long size) { int r = esc(fd, DRM_COMMAND_BASE + idx, data, (unsigned)size); return r < 0 ? -fd_wddm_linux_errno_to_ucrt(-r) : 0; }
int drmCommandWrite(int fd, unsigned long idx, void *data, unsigned long size) { int r = esc(fd, DRM_COMMAND_BASE + idx, data, (unsigned)size); return r < 0 ? -fd_wddm_linux_errno_to_ucrt(-r) : 0; }
int drmCommandWriteRead(int fd, unsigned long idx, void *data, unsigned long size) { int r = esc(fd, DRM_COMMAND_BASE + idx, data, (unsigned)size); return r < 0 ? -fd_wddm_linux_errno_to_ucrt(-r) : 0; }

drmVersionPtr
drmGetVersion(int fd)
{
   struct topazgpu_version v = {0};
   drmVersionPtr r;

   if (esc(fd, TOPAZGPU_NR_VERSION, &v, sizeof(v)) != 0)
      return NULL;
   r = (drmVersionPtr)calloc(1, sizeof(*r) + sizeof(v.name));
   if (!r)
      return NULL;
   r->version_major = v.major;
   r->version_minor = v.minor;
   r->version_patchlevel = v.patch;
   r->name = (char *)(r + 1);
   memcpy(r->name, v.name, sizeof(v.name) - 1);
   r->name_len = (int)strlen(r->name);
   r->date = r->desc = r->name + r->name_len;
   return r;
}

void drmFreeVersion(drmVersionPtr v) { free(v); }

int
fd_wddm_get_mem_stats(int fd, unsigned long long *out_bo_bytes,
                      unsigned long long *out_dontneed_bytes,
                      unsigned long long *out_max_bo_bytes)
{
   struct topazgpu_mem_stats ms;
   memset(&ms, 0, sizeof(ms));
   int ret = esc(fd, TOPAZGPU_NR_GET_MEM_STATS, &ms, sizeof(ms));
   if (ret != 0)
      return ret;
   if (out_bo_bytes)
      *out_bo_bytes = ms.bo_bytes;
   if (out_dontneed_bytes)
      *out_dontneed_bytes = ms.dontneed_bytes;
   if (out_max_bo_bytes)
      *out_max_bo_bytes = ms.max_bo_bytes;
   return 0;
}

static int
fd_wddm_pick_escape_fd(int fd, int *out_tmp_fd)
{
   *out_tmp_fd = -1;
   if (fd >= FD_WDDM_BASE && fd < FD_WDDM_BASE + FD_WDDM_MAX)
      return fd;
   int chosen = -1;
   AcquireSRWLockShared(&fds_lock);
   for (int i = 0; i < FD_WDDM_MAX; i++) {
      if (fds[i].refs > 0 && fds[i].escape != NULL) {
         chosen = FD_WDDM_BASE + i;
         break;
      }
   }
   ReleaseSRWLockShared(&fds_lock);
   if (chosen >= 0)
      return chosen;
   int tmp = fd_wddm_open_kmt();
   if (tmp >= 0)
      *out_tmp_fd = tmp;
   return tmp;
}

void
fd_wddm_set_scanout_hint(int fd, int enable)
{
   int tmp_fd = -1;
   int use_fd = fd_wddm_pick_escape_fd(fd, &tmp_fd);
   if (use_fd < 0)
      return;
   unsigned en = enable ? 1u : 0u;
   (void)esc(use_fd, TOPAZGPU_NR_SCANOUT_HINT, &en, (unsigned)sizeof(en));
   if (tmp_fd >= 0)
      fd_wddm_close(tmp_fd);
}

void
fd_wddm_wait_scanout_idle(int fd, unsigned bo, unsigned timeout_ms)
{
   if (bo == 0u)
      return;
   int tmp_fd = -1;
   int use_fd = fd_wddm_pick_escape_fd(fd, &tmp_fd);
   if (use_fd < 0)
      return;
   struct {
      unsigned handle;
      unsigned timeout_ms;
   } req = { bo, timeout_ms };
   (void)esc(use_fd, TOPAZGPU_NR_WAIT_SCANOUT_IDLE, &req, (unsigned)sizeof(req));
   if (tmp_fd >= 0)
      fd_wddm_close(tmp_fd);
}

int
drmGetCap(int fd, uint64_t capability, uint64_t *value)
{
   if (!value)
      return -EINVAL;
   struct drm_get_cap req = { capability, 0 };
   int ret = esc(fd, TOPAZGPU_NR_GET_CAP, &req, sizeof(req));
   if (ret == 0) {
      *value = req.value;
      return 0;
   }
   /* Fallback for older KMD if GET_CAP not answered */
   if (capability == DRM_CAP_SYNCOBJ || capability == DRM_CAP_SYNCOBJ_TIMELINE) {
      *value = 1;
      return 0;
   }
   *value = 0;
   return ret;
}

int drmPrimeHandleToFD(int fd, uint32_t h, uint32_t f, int *p) { (void)fd; (void)h; (void)f; (void)p; return -ENOSYS; }
int drmPrimeFDToHandle(int fd, int p, uint32_t *h) { (void)fd; (void)p; (void)h; return -ENOSYS; }

/* ---- Full DRM Syncobj + Timeline Syncobj libdrm API over KMD escapes ---- */
int
drmSyncobjCreate(int fd, uint32_t flags, uint32_t *handle)
{
   struct drm_syncobj_create args = { 0, flags };
   int ret = drmIoctl(fd, DRM_IOCTL_SYNCOBJ_CREATE, &args);
   if (ret == 0 && handle)
      *handle = args.handle;
   return ret;
}

int
drmSyncobjDestroy(int fd, uint32_t handle)
{
   struct drm_syncobj_destroy args = { handle, 0 };
   return drmIoctl(fd, DRM_IOCTL_SYNCOBJ_DESTROY, &args);
}

int
drmSyncobjHandleToFD(int fd, uint32_t handle, int *obj_fd)
{
   struct drm_syncobj_handle args = { handle, 0, -1, 0 };
   int ret = drmIoctl(fd, DRM_IOCTL_SYNCOBJ_HANDLE_TO_FD, &args);
   if (ret == 0 && obj_fd)
      *obj_fd = args.fd;
   return ret;
}

int
drmSyncobjFDToHandle(int fd, int obj_fd, uint32_t *handle)
{
   struct drm_syncobj_handle args = { 0, 0, obj_fd, 0 };
   int ret = drmIoctl(fd, DRM_IOCTL_SYNCOBJ_FD_TO_HANDLE, &args);
   if (ret == 0 && handle)
      *handle = args.handle;
   return ret;
}

int
drmSyncobjImportSyncFile(int fd, uint32_t handle, int sync_file_fd)
{
   struct drm_syncobj_handle args = { handle, DRM_SYNCOBJ_FD_TO_HANDLE_FLAGS_IMPORT_SYNC_FILE, sync_file_fd, 0 };
   return drmIoctl(fd, DRM_IOCTL_SYNCOBJ_FD_TO_HANDLE, &args);
}

int
drmSyncobjExportSyncFile(int fd, uint32_t handle, int *sync_file_fd)
{
   struct drm_syncobj_handle args = { handle, DRM_SYNCOBJ_HANDLE_TO_FD_FLAGS_EXPORT_SYNC_FILE, -1, 0 };
   int ret = drmIoctl(fd, DRM_IOCTL_SYNCOBJ_HANDLE_TO_FD, &args);
   if (ret == 0 && sync_file_fd)
      *sync_file_fd = args.fd;
   return ret;
}

int
drmSyncobjWait(int fd, uint32_t *handles, unsigned num_handles,
               int64_t timeout_nsec, unsigned flags, uint32_t *first_signaled)
{
   struct drm_syncobj_wait args;
   memset(&args, 0, sizeof(args));
   args.handles = (uint64_t)(uintptr_t)handles;
   args.timeout_nsec = timeout_nsec;
   args.count_handles = num_handles;
   args.flags = flags;
   int ret = drmIoctl(fd, DRM_IOCTL_SYNCOBJ_WAIT, &args);
   if (ret == 0 && first_signaled)
      *first_signaled = args.first_signaled;
   return ret;
}

int
drmSyncobjReset(int fd, const uint32_t *handles, uint32_t handle_count)
{
   struct drm_syncobj_array args = { (uint64_t)(uintptr_t)handles, handle_count, 0 };
   return drmIoctl(fd, DRM_IOCTL_SYNCOBJ_RESET, &args);
}

int
drmSyncobjSignal(int fd, const uint32_t *handles, uint32_t handle_count)
{
   struct drm_syncobj_array args = { (uint64_t)(uintptr_t)handles, handle_count, 0 };
   return drmIoctl(fd, DRM_IOCTL_SYNCOBJ_SIGNAL, &args);
}

int
drmSyncobjTimelineSignal(int fd, const uint32_t *handles,
                         uint64_t *points, uint32_t handle_count)
{
   struct drm_syncobj_timeline_array args = {
      (uint64_t)(uintptr_t)handles,
      (uint64_t)(uintptr_t)points,
      handle_count,
      0
   };
   return drmIoctl(fd, DRM_IOCTL_SYNCOBJ_TIMELINE_SIGNAL, &args);
}

int
drmSyncobjTimelineWait(int fd, uint32_t *handles, uint64_t *points,
                       unsigned num_handles, int64_t timeout_nsec,
                       unsigned flags, uint32_t *first_signaled)
{
   struct drm_syncobj_timeline_wait args;
   memset(&args, 0, sizeof(args));
   args.handles = (uint64_t)(uintptr_t)handles;
   args.points = (uint64_t)(uintptr_t)points;
   args.timeout_nsec = timeout_nsec;
   args.count_handles = num_handles;
   args.flags = flags;
   int ret = drmIoctl(fd, DRM_IOCTL_SYNCOBJ_TIMELINE_WAIT, &args);
   if (ret == 0 && first_signaled)
      *first_signaled = args.first_signaled;
   return ret;
}

int
drmSyncobjQuery(int fd, uint32_t *handles, uint64_t *points, uint32_t handle_count)
{
   return drmSyncobjQuery2(fd, handles, points, handle_count, 0);
}

int
drmSyncobjQuery2(int fd, uint32_t *handles, uint64_t *points,
                 uint32_t handle_count, uint32_t flags)
{
   struct drm_syncobj_timeline_array args = {
      (uint64_t)(uintptr_t)handles,
      (uint64_t)(uintptr_t)points,
      handle_count,
      flags
   };
   return drmIoctl(fd, DRM_IOCTL_SYNCOBJ_QUERY, &args);
}

int
drmSyncobjTransfer(int fd, uint32_t dst_handle, uint64_t dst_point,
                   uint32_t src_handle, uint64_t src_point, uint32_t flags)
{
   struct drm_syncobj_transfer args = {
      src_handle, dst_handle, src_point, dst_point, flags, 0
   };
   return drmIoctl(fd, DRM_IOCTL_SYNCOBJ_TRANSFER, &args);
}

int drmOpenWithType(const char *n, const char *b, int t) { (void)n; (void)b; (void)t; return fd_wddm_open_kmt(); }

static drmDevicePtr
fd_wddm_make_drm_device(void)
{
   drmDevicePtr dev = (drmDevicePtr)calloc(1, sizeof(*dev) + sizeof(char *) * DRM_NODE_MAX +
                                           sizeof(drmPlatformBusInfo) + 64);
   if (!dev)
      return NULL;
   char **nodes = (char **)(dev + 1);
   drmPlatformBusInfo *pbus = (drmPlatformBusInfo *)(nodes + DRM_NODE_MAX);
   char *rpath = (char *)(pbus + 1);
   strcpy(rpath, "wddm://adreno740");
   strcpy(pbus->fullname, "qcom,adreno-740.0");
   nodes[DRM_NODE_RENDER] = rpath;
   dev->nodes = nodes;
   dev->available_nodes = (1 << DRM_NODE_RENDER);
   dev->bustype = DRM_BUS_PLATFORM;
   dev->businfo.platform = pbus;
   return dev;
}

int
drmGetDevices2(uint32_t flags, drmDevicePtr devices[], int max_devices)
{
   (void)flags;
   if (!devices)
      return 1;
   if (max_devices < 1)
      return 0;
   devices[0] = fd_wddm_make_drm_device();
   return devices[0] ? 1 : -ENOMEM;
}

void
drmFreeDevices(drmDevicePtr devices[], int count)
{
   for (int i = 0; i < count; i++)
      free(devices[i]);
}

int
drmGetDevice2(int fd, uint32_t flags, drmDevicePtr *device)
{
   (void)fd; (void)flags;
   if (!device)
      return -EINVAL;
   *device = fd_wddm_make_drm_device();
   return *device ? 0 : -ENOMEM;
}

void
drmFreeDevice(drmDevicePtr *device)
{
   if (device && *device) {
      free(*device);
      *device = NULL;
   }
}

char *drmGetRenderDeviceNameFromFd(int fd) { (void)fd; return strdup("wddm://adreno740"); }
char *drmGetPrimaryDeviceNameFromFd(int fd) { (void)fd; return NULL; }
int drmGetNodeTypeFromFd(int fd) { (void)fd; return DRM_NODE_RENDER; }

/* mmap(fd, offset) of a BO: offset is the MSM_INFO_GET_OFFSET token from the KMD */
void *
mmap(void *addr, size_t length, int prot, int flags, int fd, int64_t offset)
{
   struct topazgpu_mmap m = { (unsigned long long)offset, length, 0 };
   (void)addr;
   (void)prot;
   (void)flags;
   if (esc(fd, TOPAZGPU_NR_MMAP, &m, sizeof(m)) != 0 || m.addr == 0)
      return MAP_FAILED;
   return (void *)(uintptr_t)m.addr;
}

int
munmap(void *addr, size_t length)
{
   struct topazgpu_mmap m = { 0, length, (unsigned long long)(uintptr_t)addr };
   int open_fds[FD_WDDM_MAX];
   int n = 0;

   AcquireSRWLockShared(&fds_lock);
   for (int i = 0; i < FD_WDDM_MAX; i++) {
      if (fds[i].refs > 0 && fds[i].escape != NULL)
         open_fds[n++] = FD_WDDM_BASE + i;
   }
   ReleaseSRWLockShared(&fds_lock);

   for (int k = 0; k < n; k++) {
      if (esc(open_fds[k], TOPAZGPU_NR_MUNMAP, &m, sizeof(m)) == 0)
         return 0;
   }
   /* If the KMD adapter stopped/restarted and replaced a live-process BO mapping
    * with a demand-zero MEM_PRIVATE dummy VA (preventing 0xC0000005 during teardown),
    * TOPAZGPU_NR_MUNMAP fails with -EIO; release the dummy VA cleanly here. */
   if (addr != NULL) {
      MEMORY_BASIC_INFORMATION mbi;
      if (VirtualQuery(addr, &mbi, sizeof(mbi)) == sizeof(mbi) &&
          mbi.State == MEM_COMMIT && mbi.Type == MEM_PRIVATE &&
          mbi.AllocationBase == addr) {
         if (VirtualFree(addr, 0, MEM_RELEASE))
            return 0;
      }
   }
   return -1;
}

/* ---- POSIX bits freedreno/turnip needs on Windows (see include/) ---- */
int fd_wddm_mutex_lock(pthread_mutex_t *m) { AcquireSRWLockExclusive((PSRWLOCK)m); return 0; }
int fd_wddm_mutex_unlock(pthread_mutex_t *m) { ReleaseSRWLockExclusive((PSRWLOCK)m); return 0; }
int fd_wddm_cond_wait(pthread_cond_t *c, pthread_mutex_t *m)
{
   return SleepConditionVariableSRW((PCONDITION_VARIABLE)c, (PSRWLOCK)m, INFINITE, 0) ? 0 : -1;
}

int fd_wddm_clock_gettime(int clk, struct timespec *ts);
int fd_wddm_cond_timedwait(pthread_cond_t *c, pthread_mutex_t *m, const struct timespec *ts)
{
   DWORD ms = INFINITE;
   if (ts) {
      struct timespec now;
      fd_wddm_clock_gettime(1, &now);
      int64_t diff_ns = ((int64_t)ts->tv_sec - (int64_t)now.tv_sec) * 1000000000LL +
                        ((int64_t)ts->tv_nsec - (int64_t)now.tv_nsec);
      if (diff_ns <= 0)
         return ETIMEDOUT;
      int64_t diff_ms = (diff_ns + 999999LL) / 1000000LL;
      ms = (diff_ms >= (int64_t)0x7FFFFFFF) ? 0x7FFFFFFFu : (DWORD)diff_ms;
   }
   if (SleepConditionVariableSRW((PCONDITION_VARIABLE)c, (PSRWLOCK)m, ms, 0))
      return 0;
   return (GetLastError() == ERROR_TIMEOUT) ? ETIMEDOUT : EINVAL;
}

int fd_wddm_cond_broadcast(pthread_cond_t *c) { WakeAllConditionVariable((PCONDITION_VARIABLE)c); return 0; }
int fd_wddm_poll(struct pollfd *pfds, unsigned long nfds, int timeout) { (void)pfds; (void)nfds; (void)timeout; return -1; }
long fd_wddm_syscall(long n) { (void)n; return (long)GetCurrentThreadId(); }
int fd_wddm_usleep(unsigned usec) { Sleep((usec + 999) / 1000); return 0; }

int fd_wddm_sysinfo(struct sysinfo *si)
{
   MEMORYSTATUSEX ms = { sizeof(ms) };
   GlobalMemoryStatusEx(&ms);
   si->totalram = ms.ullTotalPhys;
   si->freeram = ms.ullAvailPhys;
   si->mem_unit = 1;
   return 0;
}

int fd_wddm_clock_gettime(int clk, struct timespec *ts)
{
   static LARGE_INTEGER freq;
   LARGE_INTEGER now;
   (void)clk;
   if (!freq.QuadPart)
      QueryPerformanceFrequency(&freq);
   QueryPerformanceCounter(&now);
   ts->tv_sec = (time_t)(now.QuadPart / freq.QuadPart);
   ts->tv_nsec = (long)((now.QuadPart % freq.QuadPart) * 1000000000ll / freq.QuadPart);
   return 0;
}

#ifndef WINPTHREAD_TIME_DECL
#undef clock_gettime
int clock_gettime(int clk, struct timespec *ts);
int clock_gettime(int clk, struct timespec *ts) { return fd_wddm_clock_gettime(clk, ts); }
#endif

int fd_wddm_ioctl(int fd, unsigned long request, ...) { (void)fd; (void)request; errno = ENOTTY; return -1; }

int fd_wddm_vasprintf(char **out, const char *fmt, va_list ap)
{
   va_list ap2;
   int n;
   va_copy(ap2, ap);
   n = _vscprintf(fmt, ap2);
   va_end(ap2);
   if (n < 0 || !(*out = (char *)malloc((size_t)n + 1)))
      return -1;
   return vsnprintf(*out, (size_t)n + 1, fmt, ap);
}

int fd_wddm_asprintf(char **out, const char *fmt, ...)
{
   va_list ap;
   int n;
   va_start(ap, fmt);
   n = fd_wddm_vasprintf(out, fmt, ap);
   va_end(ap);
   return n;
}

char *fd_wddm_strndup(const char *s, size_t n)
{
   size_t l = strnlen(s, n);
   char *r = (char *)malloc(l + 1);
   if (r) {
      memcpy(r, s, l);
      r[l] = 0;
   }
   return r;
}

int fd_wddm_ftruncate(int fd, long long len) { return _chsize_s(fd, len) == 0 ? 0 : -1; }

FILE *fd_wddm_open_memstream(char **ptr, size_t *size) { *ptr = NULL; *size = 0; return NULL; }

long fd_wddm_sysconf(int name)
{
   SYSTEM_INFO si;
   (void)name;
   GetSystemInfo(&si);
   return (long)si.dwNumberOfProcessors;
}
