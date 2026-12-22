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
#include <assert.h>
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
#include <limits.h>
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
#define FD_WDDM_VIDMM_CHUNKS   256u
#define FD_WDDM_VIDMM_CHUNK_SZ 256u
#define FD_WDDM_VIDMM_LOCK_BUCKETS 256u

#ifndef DRM_MSM_VM_BIND
#define DRM_MSM_VM_BIND 0x0D
#endif
#define FD_WDDM_VM_BIND_OP_MAP 1u

struct fd_wddm_vm_bind_op_wire {
   uint32_t op;
   uint32_t handle;
   uint64_t obj_offset;
   uint64_t iova;
   uint64_t range;
   uint32_t flags;
   uint32_t pad;
};

struct fd_wddm_vm_bind_wire {
   uint32_t flags;
   uint32_t nr_ops;
   uint64_t ops;
   uint32_t nr_in_syncobjs;
   uint32_t nr_out_syncobjs;
   uint64_t in_syncobjs;
   uint64_t out_syncobjs;
   uint32_t syncobj_stride;
   uint32_t pad;
};

/* Exact Microsoft WDK WDDM 2.0 KMT ABI definitions (64-bit ARM64 & 32-bit WOW64 x86) */
typedef struct _A740_D3DDDI_ALLOCATIONINFO2 {
   D3DKMT_HANDLE hAllocation;
   union {
      HANDLE      hSection;
      const VOID *pSystemMem;
   };
   VOID         *pPrivateDriverData;
   UINT          PrivateDriverDataSize;
   UINT          VidPnSourceId;
   UINT          Flags;
   UINT64        GpuVirtualAddress;
   ULONG_PTR     Priority;
   ULONG_PTR     Reserved[5];
} A740_D3DDDI_ALLOCATIONINFO2;

typedef struct _A740_D3DKMT_CREATEALLOCATION {
   D3DKMT_HANDLE hDevice;
   D3DKMT_HANDLE hResource;
   D3DKMT_HANDLE hGlobalShare;
   const VOID   *pPrivateRuntimeData;
   UINT          PrivateRuntimeDataSize;
   const VOID   *pPrivateDriverData;
   UINT          PrivateDriverDataSize;
   UINT          NumAllocations;
   A740_D3DDDI_ALLOCATIONINFO2 *pAllocationInfo2;
   UINT          Flags;
   HANDLE        hPrivateRuntimeResourceHandle;
} A740_D3DKMT_CREATEALLOCATION;

typedef struct _A740_D3DKMT_DESTROYALLOCATION2 {
   D3DKMT_HANDLE        hDevice;
   D3DKMT_HANDLE        hResource;
   const D3DKMT_HANDLE *phAllocationList;
   UINT                 AllocationCount;
   UINT                 Flags;
} A740_D3DKMT_DESTROYALLOCATION2;

typedef struct _A740_D3DKMT_CREATEPAGINGQUEUE {
   D3DKMT_HANDLE hDevice;
   UINT          Priority;
   D3DKMT_HANDLE hPagingQueue;
   D3DKMT_HANDLE hSyncObject;
   VOID         *FenceValueCPUVirtualAddress;
   UINT          PhysicalAdapterIndex;
} A740_D3DKMT_CREATEPAGINGQUEUE;

typedef struct _A740_D3DDDI_DESTROYPAGINGQUEUE {
   D3DKMT_HANDLE hPagingQueue;
} A740_D3DDDI_DESTROYPAGINGQUEUE;

typedef struct _A740_D3DDDI_MAKERESIDENT {
   D3DKMT_HANDLE        hPagingQueue;
   UINT                 NumAllocations;
   const D3DKMT_HANDLE *AllocationList;
   const UINT          *PriorityList;
   UINT                 Flags;
   UINT64               PagingFenceValue;
   UINT64               NumBytesToTrim;
} A740_D3DDDI_MAKERESIDENT;

typedef struct _A740_D3DKMT_EVICT {
   D3DKMT_HANDLE        hDevice;
   UINT                 NumAllocations;
   const D3DKMT_HANDLE *AllocationList;
   UINT                 Flags;
   UINT64               NumBytesToTrim;
} A740_D3DKMT_EVICT;

typedef struct _A740_D3DKMT_LOCK2 {
   D3DKMT_HANDLE hDevice;
   D3DKMT_HANDLE hAllocation;
   UINT          Flags;
   PVOID         pData;
} A740_D3DKMT_LOCK2;

typedef struct _A740_D3DKMT_UNLOCK2 {
   D3DKMT_HANDLE hDevice;
   D3DKMT_HANDLE hAllocation;
} A740_D3DKMT_UNLOCK2;

typedef struct _A740_D3DDDI_MAPGPUVIRTUALADDRESS {
   D3DKMT_HANDLE hPagingQueue;
   UINT64        BaseAddress;
   UINT64        MinimumAddress;
   UINT64        MaximumAddress;
   D3DKMT_HANDLE hAllocation;
   UINT64        OffsetInPages;
   UINT64        SizeInPages;
   UINT64        Protection;
   UINT64        DriverProtection;
   UINT          Reserved0;
   UINT64        Reserved1;
   UINT64        VirtualAddress;
   UINT64        PagingFenceValue;
} A740_D3DDDI_MAPGPUVIRTUALADDRESS;

typedef struct _A740_D3DKMT_FREEGPUVIRTUALADDRESS {
   D3DKMT_HANDLE hAdapter;
   UINT64        BaseAddress;
   UINT64        Size;
} A740_D3DKMT_FREEGPUVIRTUALADDRESS;

typedef struct _A740_D3DKMT_WAITFORSYNCHRONIZATIONOBJECTFROMCPU {
   D3DKMT_HANDLE        hDevice;
   UINT                 ObjectCount;
   const D3DKMT_HANDLE *ObjectHandleArray;
   const UINT64        *FenceValueArray;
   HANDLE               hAsyncEvent;
   UINT                 Flags;
} A740_D3DKMT_WAITFORSYNCHRONIZATIONOBJECTFROMCPU;

typedef struct _A740_D3DKMT_TRIMNOTIFICATION {
   VOID  *Context;
   UINT   Flags;
   UINT64 NumBytesToTrim;
} A740_D3DKMT_TRIMNOTIFICATION;

typedef VOID (APIENTRY *PFNA740_TRIMNOTIFICATIONCALLBACK)(A740_D3DKMT_TRIMNOTIFICATION *);

typedef struct _A740_D3DKMT_REGISTERTRIMNOTIFICATION {
   LUID                             AdapterLuid;
   D3DKMT_HANDLE                    hDevice;
   PFNA740_TRIMNOTIFICATIONCALLBACK Callback;
   VOID                            *Context;
   VOID                            *Handle;
} A740_D3DKMT_REGISTERTRIMNOTIFICATION;

typedef struct _A740_D3DKMT_UNREGISTERTRIMNOTIFICATION {
   VOID                            *Handle;
   PFNA740_TRIMNOTIFICATIONCALLBACK Callback;
} A740_D3DKMT_UNREGISTERTRIMNOTIFICATION;

typedef NTSTATUS (APIENTRY *PFNA740_CREATEALLOCATION2)(A740_D3DKMT_CREATEALLOCATION *);
typedef NTSTATUS (APIENTRY *PFNA740_DESTROYALLOCATION2)(const A740_D3DKMT_DESTROYALLOCATION2 *);
typedef NTSTATUS (APIENTRY *PFNA740_CREATEPAGINGQUEUE)(A740_D3DKMT_CREATEPAGINGQUEUE *);
typedef NTSTATUS (APIENTRY *PFNA740_DESTROYPAGINGQUEUE)(A740_D3DDDI_DESTROYPAGINGQUEUE *);
typedef NTSTATUS (APIENTRY *PFNA740_MAKERESIDENT)(A740_D3DDDI_MAKERESIDENT *);
typedef NTSTATUS (APIENTRY *PFNA740_EVICT)(A740_D3DKMT_EVICT *);
typedef NTSTATUS (APIENTRY *PFNA740_LOCK2)(A740_D3DKMT_LOCK2 *);
typedef NTSTATUS (APIENTRY *PFNA740_UNLOCK2)(const A740_D3DKMT_UNLOCK2 *);
typedef NTSTATUS (APIENTRY *PFNA740_MAPGPUVIRTUALADDRESS)(A740_D3DDDI_MAPGPUVIRTUALADDRESS *);
typedef NTSTATUS (APIENTRY *PFNA740_FREEGPUVIRTUALADDRESS)(const A740_D3DKMT_FREEGPUVIRTUALADDRESS *);
typedef NTSTATUS (APIENTRY *PFNA740_WAITFORSYNCOBJFROMCPU)(const A740_D3DKMT_WAITFORSYNCHRONIZATIONOBJECTFROMCPU *);
typedef NTSTATUS (APIENTRY *PFNA740_REGISTERTRIMNOTIFICATION)(A740_D3DKMT_REGISTERTRIMNOTIFICATION *);
typedef NTSTATUS (APIENTRY *PFNA740_UNREGISTERTRIMNOTIFICATION)(A740_D3DKMT_UNREGISTERTRIMNOTIFICATION *);

#if defined(_WIN64)
_Static_assert(sizeof(A740_D3DDDI_ALLOCATIONINFO2) == 96, "ALLOCATIONINFO2 64-bit size");
_Static_assert(sizeof(A740_D3DKMT_CREATEALLOCATION) == 72, "CREATEALLOCATION 64-bit size");
_Static_assert(sizeof(A740_D3DDDI_MAKERESIDENT) == 48, "MAKERESIDENT 64-bit size");
_Static_assert(sizeof(A740_D3DDDI_MAPGPUVIRTUALADDRESS) == 104, "MAPGPUVA 64-bit size");
#else
_Static_assert(sizeof(A740_D3DDDI_ALLOCATIONINFO2) == 56, "ALLOCATIONINFO2 32-bit size");
_Static_assert(sizeof(A740_D3DKMT_CREATEALLOCATION) == 44, "CREATEALLOCATION 32-bit size");
_Static_assert(sizeof(A740_D3DDDI_MAKERESIDENT) == 40, "MAKERESIDENT 32-bit size");
_Static_assert(sizeof(A740_D3DDDI_MAPGPUVIRTUALADDRESS) == 104, "MAPGPUVA 32-bit size");
#endif

struct fd_wddm_vidmm_bo {
   D3DKMT_HANDLE hAlloc;
   uint64_t      gpuVa;
   uint64_t      mapFence;
   uint64_t      size;
   void         *lockPtr;
   uint64_t      lastUsedMs;
   uint32_t      lockCount;
   uint8_t       resident;
   uint8_t       pinned;
   uint8_t       dontneed;
};

struct fd_wddm_lock_entry {
   void                      *ptr;
   int                        fd;
   uint32_t                   handle;
   D3DKMT_HANDLE              hAlloc;
   struct fd_wddm_lock_entry *next;
};

static SRWLOCK g_vidmm_locks_lock = SRWLOCK_INIT;
static struct fd_wddm_lock_entry *g_vidmm_locks[FD_WDDM_VIDMM_LOCK_BUCKETS];

#ifdef _MSC_VER
static __declspec(thread) int tls_scanout_hint = 0;
static __declspec(thread) int tls_no_vidmm_hint = 0;
#else
static __thread int tls_scanout_hint = 0;
static __thread int tls_no_vidmm_hint = 0;
#endif

typedef void (*fd_wddm_cleanup_fn)(void *ctx);

struct fd_wddm_slot {
   fd_wddm_escape_fn escape;
   fd_wddm_cleanup_fn cleanup;
   void *ctx;
   int open_refs;
   volatile LONG refs;
   bool closing;
   volatile LONG scanout_v2; /* 0 unknown, 1 supported, -1 V1 only */
   /* Per-fd BO madvise metadata + per-slot lock so concurrent devices in one process
    * (e.g. DWM, Edge, Steam) NEVER collide on handle indices or contend on a global lock! */
   SRWLOCK   bo_meta_lock;
   uint32_t *bo_size_kb;
   uint8_t  *bo_madv_sent;
};

static struct fd_wddm_slot fds[FD_WDDM_MAX];
static SRWLOCK fds_lock = SRWLOCK_INIT;

static int
fd_wddm_slot_acquire(int fd, fd_wddm_escape_fn *out_fn, void **out_ctx)
{
   int i = fd - FD_WDDM_BASE;
   if (i < 0 || i >= FD_WDDM_MAX)
      return -1;
   AcquireSRWLockShared(&fds_lock);
   if (fds[i].closing || !fds[i].escape || InterlockedCompareExchange(&fds[i].refs, 0, 0) <= 0) {
      ReleaseSRWLockShared(&fds_lock);
      return -1;
   }
   InterlockedIncrement(&fds[i].refs);
   if (out_fn)
      *out_fn = fds[i].escape;
   if (out_ctx)
      *out_ctx = fds[i].ctx;
   ReleaseSRWLockShared(&fds_lock);
   return i;
}

static void
fd_wddm_slot_release(int i)
{
   if (i < 0 || i >= FD_WDDM_MAX)
      return;
   if (InterlockedDecrement(&fds[i].refs) != 0)
      return;

   fd_wddm_cleanup_fn cleanup = NULL;
   void *ctx = NULL;
   uint32_t *sz = NULL;
   uint8_t *mv = NULL;

   AcquireSRWLockExclusive(&fds_lock);
   if (InterlockedCompareExchange(&fds[i].refs, 0, 0) == 0 && fds[i].closing) {
      fds[i].closing = false;
      InterlockedExchange(&fds[i].scanout_v2, 0);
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
}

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
      if (!fds[i].escape && !fds[i].closing && InterlockedCompareExchange(&fds[i].refs, 0, 0) == 0) {
         fds[i].escape = escape;
         fds[i].cleanup = cleanup;
         fds[i].ctx = ctx;
         fds[i].open_refs = 1;
         fds[i].closing = false;
         InterlockedExchange(&fds[i].refs, 1);
         InterlockedExchange(&fds[i].scanout_v2, 0);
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
   LUID luid;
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
   /* WDDM 2.7 VidMm (dxgmms2) BO backing state */
   PFNA740_CREATEALLOCATION2 pfnCreateAllocation2;
   PFNA740_DESTROYALLOCATION2 pfnDestroyAllocation2;
   PFNA740_CREATEPAGINGQUEUE pfnCreatePagingQueue;
   PFNA740_DESTROYPAGINGQUEUE pfnDestroyPagingQueue;
   PFNA740_MAKERESIDENT pfnMakeResident;
   PFNA740_EVICT pfnEvict;
   PFNA740_LOCK2 pfnLock2;
   PFNA740_UNLOCK2 pfnUnlock2;
   PFNA740_MAPGPUVIRTUALADDRESS pfnMapGpuVa;
   PFNA740_FREEGPUVIRTUALADDRESS pfnFreeGpuVa;
   PFNA740_WAITFORSYNCOBJFROMCPU pfnWaitSyncFromCpu;
   PFNA740_REGISTERTRIMNOTIFICATION pfnRegisterTrim;
   PFNA740_UNREGISTERTRIMNOTIFICATION pfnUnregisterTrim;
   D3DKMT_HANDLE hPagingQueue;
   D3DKMT_HANDLE hPagingSync;
   volatile uint64_t *pagingFenceVa;
   void *trimRegHandle;
   uint64_t vidmmMinBytes;
   bool vidmmReady;
   SRWLOCK residencyLock;
   uint64_t vidmm_hot_budget_bytes;
   uint64_t vidmm_dontneed_bytes; /* protected by residencyLock */
   HANDLE stopEvent;
   HANDLE idleThread;
   volatile LONG idleStarted;
   volatile LONG stopping;
   int ownerFd;
   struct fd_wddm_vidmm_bo *vidmmChunks[FD_WDDM_VIDMM_CHUNKS];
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
   int page_offsets; /* 0 unknown, 1 handle-based, -1 opaque */
};

/* Fire-and-forget Node 0 (3D) telemetry ping carrying A740_TELEM_MAGIC ('TELM') so
 * Windows Task Manager reports real per-process GMU GPU utilization for EVERY Vulkan,
 * OpenGL (Zink), and D3D11 (DXVK) process without blocking rendering. */
static void
fd_wddm_kmt_notify_telemetry(struct fd_wddm_kmt_ctx *k)
{
   if (!k || !k->pfnCreateContext || !k->pfnRender || k->qpcFreq <= 0)
      return;
   LARGE_INTEGER now;
   QueryPerformanceCounter(&now);
   LONGLONG minTicks = (k->qpcFreq * 32LL) / 1000LL; /* <= 1 ping per 32 ms (~31 Hz, plenty for 1 Hz Task Manager) */
   LONGLONG last = __atomic_load_n(&k->lastTelemQpc, __ATOMIC_RELAXED);
   if (last > 0 && (now.QuadPart - last) < minTicks)
      return;

   if (InterlockedCompareExchange(&k->telemLock, 1, 0) != 0)
      return;

   last = __atomic_load_n(&k->lastTelemQpc, __ATOMIC_RELAXED);
   if ((last > 0 && (now.QuadPart - last) < minTicks) ||
       (k->telemTried && !k->hTelemContext)) {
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

      __atomic_store_n(&k->lastTelemQpc, now.QuadPart, __ATOMIC_RELAXED);
      int64_t start = fd_wddm_trace_begin();
      NTSTATUS status = k->pfnRender(&rc);
      fd_wddm_trace_end(FD_WDDM_TELEMETRY, start);
      if (NT_SUCCESS(status)) {
         k->telemFailCount = 0;
         if (rc.pNewCommandBuffer) {
            k->telemCmdBuf = rc.pNewCommandBuffer;
            if (rc.NewCommandBufferSize >= 8u)
               k->telemCmdBufSize = rc.NewCommandBufferSize;
         }
         if (rc.QueuedBufferCount >= 3u) {
            /* Back off slightly if EngThread already has telemetry buffers queued */
            __atomic_store_n(&k->lastTelemQpc, now.QuadPart + minTicks, __ATOMIC_RELAXED);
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
fd_wddm_escape_needs_device(const void *data, unsigned size)
{
   const struct topazgpu_escape *te = (const struct topazgpu_escape *)data;
   if (!te || size < sizeof(*te) || te->magic != TOPAZGPU_ESC_MAGIC)
      return 1;
   /* Blocking wait and read-only query escapes do not use E->hDevice in the KMD.
    * Passing hDevice = 0 avoids dxgkrnl's exclusive DXGDEVICE lock so async
    * presenter scanout waits and syncobj waits never serialize vkQueueSubmit /
    * DRM_MSM_GEM_SUBMIT on the render thread. */
   switch (te->nr) {
   case TOPAZGPU_NR_WAIT_SCANOUT_IDLE_V2:
   case TOPAZGPU_NR_SYNCOBJ_WAIT:
   case TOPAZGPU_NR_SYNCOBJ_TIMELINE_WAIT:
   case TOPAZGPU_NR_SYNCOBJ_QUERY:
   case DRM_COMMAND_BASE + DRM_MSM_WAIT_FENCE:
   case DRM_COMMAND_BASE + DRM_MSM_GEM_CPU_PREP:
   case DRM_COMMAND_BASE + DRM_MSM_GEM_CPU_FINI:
   case DRM_COMMAND_BASE + DRM_MSM_GET_PARAM:
   case TOPAZGPU_NR_VERSION:
   case TOPAZGPU_NR_GET_CAP:
   case TOPAZGPU_NR_GET_MEM_STATS:
   case TOPAZGPU_NR_DPU_UBWC_INFO:
      return 0;
   default:
      return 1;
   }
}

static int
fd_wddm_kmt_escape(void *ctx, void *data, unsigned size)
{
   struct fd_wddm_kmt_ctx *k = (struct fd_wddm_kmt_ctx *)ctx;
   D3DKMT_ESCAPE esc;
   int need_device;
   if (!k || !k->pfnEscape)
      return -1;
   need_device = fd_wddm_escape_needs_device(data, size);
   memset(&esc, 0, sizeof(esc));
   esc.hAdapter = k->hAdapter;
   esc.hDevice = need_device ? k->hDevice : 0;
   esc.Type = D3DKMT_ESCAPE_DRIVERPRIVATE;
   esc.pPrivateDriverData = data;
   esc.PrivateDriverDataSize = size;
   if (NT_SUCCESS(k->pfnEscape(&esc)))
      return 0;
   if (!need_device && k->hDevice) {
      esc.hDevice = k->hDevice;
      int64_t start = fd_wddm_trace_begin();
      NTSTATUS status = k->pfnEscape(&esc);
      fd_wddm_trace_end(FD_WDDM_RETRY, start);
      return NT_SUCCESS(status) ? 0 : -1;
   }
   return -1;
}

static inline unsigned
fd_wddm_lock_bucket(const void *ptr)
{
   uintptr_t v = (uintptr_t)ptr >> 12;
   return (unsigned)((v ^ (v >> 8) ^ (v >> 16)) & (FD_WDDM_VIDMM_LOCK_BUCKETS - 1u));
}

static void
fd_wddm_lock_table_add(void *ptr, int fd, uint32_t handle, D3DKMT_HANDLE hAlloc)
{
   struct fd_wddm_lock_entry *e = (struct fd_wddm_lock_entry *)malloc(sizeof(*e));
   if (!e)
      return;
   e->ptr = ptr;
   e->fd = fd;
   e->handle = handle;
   e->hAlloc = hAlloc;
   unsigned b = fd_wddm_lock_bucket(ptr);
   AcquireSRWLockExclusive(&g_vidmm_locks_lock);
   e->next = g_vidmm_locks[b];
   g_vidmm_locks[b] = e;
   ReleaseSRWLockExclusive(&g_vidmm_locks_lock);
}

static void
fd_wddm_lock_table_remove(void *ptr, int fd, uint32_t handle)
{
   unsigned b = fd_wddm_lock_bucket(ptr);
   AcquireSRWLockExclusive(&g_vidmm_locks_lock);
   struct fd_wddm_lock_entry **pp = &g_vidmm_locks[b];
   while (*pp) {
      struct fd_wddm_lock_entry *cur = *pp;
      if (cur->ptr == ptr && cur->fd == fd && cur->handle == handle) {
         *pp = cur->next;
         free(cur);
         break;
      }
      pp = &cur->next;
   }
   ReleaseSRWLockExclusive(&g_vidmm_locks_lock);
}

static struct fd_wddm_vidmm_bo *
fd_wddm_vidmm_get(struct fd_wddm_kmt_ctx *k, uint32_t handle, bool alloc_chunk)
{
   if (!k || handle == 0u || handle >= FD_WDDM_HANDLE_MAX)
      return NULL;
   uint32_t ci = handle / FD_WDDM_VIDMM_CHUNK_SZ;
   uint32_t ei = handle % FD_WDDM_VIDMM_CHUNK_SZ;
   struct fd_wddm_vidmm_bo *chunk = k->vidmmChunks[ci];
   if (!chunk) {
      if (!alloc_chunk)
         return NULL;
      chunk = (struct fd_wddm_vidmm_bo *)calloc(FD_WDDM_VIDMM_CHUNK_SZ, sizeof(*chunk));
      if (!chunk)
         return NULL;
      k->vidmmChunks[ci] = chunk;
   }
   return &chunk[ei];
}

static bool
fd_wddm_vidmm_wait_fence(struct fd_wddm_kmt_ctx *k, uint64_t target)
{
   if (!k || target == 0ULL)
      return true;
   if (k->pagingFenceVa && __atomic_load_n(k->pagingFenceVa, __ATOMIC_ACQUIRE) >= target)
      return true;
   if (!k->pfnWaitSyncFromCpu || !k->hPagingSync)
      return false;
   D3DKMT_HANDLE obj = k->hPagingSync;
   UINT64 val = target;
   A740_D3DKMT_WAITFORSYNCHRONIZATIONOBJECTFROMCPU w;
   memset(&w, 0, sizeof(w));
   w.hDevice = k->hDevice;
   w.ObjectCount = 1u;
   w.ObjectHandleArray = &obj;
   w.FenceValueArray = &val;
   NTSTATUS st = k->pfnWaitSyncFromCpu(&w);
   return NT_SUCCESS(st);
}

static uint64_t
fd_wddm_vidmm_hot_budget(void)
{
   const char *value = getenv("TOPAZ_VIDMM_HOT_MB");
   if (value && value[0] >= '0' && value[0] <= '9') {
      char *end;
      unsigned long long mb = strtoull(value, &end, 10);
      if (!*end && mb <= UINT64_MAX / (1024ULL * 1024ULL))
         return (uint64_t)mb * 1024ULL * 1024ULL;
   }
   return 128ULL * 1024ULL * 1024ULL;
}

/* All changes to cache membership require residencyLock exclusive. */
static void
fd_wddm_vidmm_unmark_locked(struct fd_wddm_kmt_ctx *k, struct fd_wddm_vidmm_bo *vb)
{
   if (vb->dontneed) {
      assert(vb->resident && k->vidmm_dontneed_bytes >= vb->size);
      k->vidmm_dontneed_bytes -= vb->size;
      vb->dontneed = 0u;
   }
}

static void
fd_wddm_vidmm_drop_residency_locked(struct fd_wddm_kmt_ctx *k, struct fd_wddm_vidmm_bo *vb)
{
   fd_wddm_vidmm_unmark_locked(k, vb);
   vb->resident = 0u;
}

static void
fd_wddm_vidmm_madvise_locked(struct fd_wddm_kmt_ctx *k, struct fd_wddm_vidmm_bo *vb,
                             uint32_t madv)
{
   __atomic_store_n(&vb->lastUsedMs, GetTickCount64(), __ATOMIC_RELAXED);
   if (madv == MSM_MADV_WILLNEED) {
      fd_wddm_vidmm_unmark_locked(k, vb);
      return;
   }
   if (madv != MSM_MADV_DONTNEED || !vb->resident || vb->pinned || vb->lockCount)
      return;

   if (!vb->dontneed) {
      vb->dontneed = 1u;
      k->vidmm_dontneed_bytes += vb->size;
   }
   /* Keep the excess charged on failure so trim or a later hint can retry. */
   if (k->vidmm_dontneed_bytes > k->vidmm_hot_budget_bytes) {
      A740_D3DKMT_EVICT ev;
      memset(&ev, 0, sizeof(ev));
      ev.hDevice = k->hDevice;
      ev.NumAllocations = 1u;
      ev.AllocationList = &vb->hAlloc;
      if (NT_SUCCESS(k->pfnEvict(&ev)))
         fd_wddm_vidmm_drop_residency_locked(k, vb);
   }
}

static uint64_t
fd_wddm_vidmm_evict_idle_locked(struct fd_wddm_kmt_ctx *k, uint64_t min_idle_ms, uint64_t target_bytes)
{
   if (!k || !k->vidmmReady || !k->pfnEvict || target_bytes == 0ULL)
      return 0ULL;
   uint64_t now_ms = GetTickCount64();
   uint64_t evicted_bytes = 0ULL;
   bool cached = k->vidmm_dontneed_bytes != 0;
   while (evicted_bytes < target_bytes) {
      D3DKMT_HANDLE batch[64];
      struct fd_wddm_vidmm_bo *batch_bos[64];
      uint32_t cnt = 0u;
      uint64_t batch_bytes = 0ULL;
      for (uint32_t ci = 0u;
           ci < FD_WDDM_VIDMM_CHUNKS && cnt < 64u && (evicted_bytes + batch_bytes < target_bytes);
           ci++) {
         struct fd_wddm_vidmm_bo *chunk = k->vidmmChunks[ci];
         if (!chunk)
            continue;
         for (uint32_t ei = 0u; ei < FD_WDDM_VIDMM_CHUNK_SZ && cnt < 64u; ei++) {
            struct fd_wddm_vidmm_bo *vb = &chunk[ei];
            if (!vb->hAlloc || !vb->resident || vb->pinned || vb->lockCount > 0u)
               continue;
            if (vb->dontneed != cached)
               continue;
            if (!cached && min_idle_ms && vb->size < (256ULL * 1024ULL))
               continue;
            uint64_t age = cached && min_idle_ms > 3000ULL ? 3000ULL : min_idle_ms;
            uint64_t last_used = __atomic_load_n(&vb->lastUsedMs, __ATOMIC_RELAXED);
            if (age && (now_ms < last_used || now_ms - last_used < age))
               continue;
            batch[cnt] = vb->hAlloc;
            batch_bos[cnt] = vb;
            cnt++;
            batch_bytes += vb->size;
            if (evicted_bytes + batch_bytes >= target_bytes)
               break;
         }
      }
      if (cnt == 0u) {
         if (!cached)
            break;
         cached = false;
         continue;
      }
      A740_D3DKMT_EVICT ev;
      memset(&ev, 0, sizeof(ev));
      ev.hDevice = k->hDevice;
      ev.NumAllocations = cnt;
      ev.AllocationList = batch;
      if (NT_SUCCESS(k->pfnEvict(&ev))) {
         for (uint32_t j = 0u; j < cnt; j++)
            fd_wddm_vidmm_drop_residency_locked(k, batch_bos[j]);
         evicted_bytes += batch_bytes;
      } else {
         break;
      }
   }
   return evicted_bytes;
}

static DWORD WINAPI
fd_wddm_vidmm_idle_thread_proc(LPVOID arg)
{
   struct fd_wddm_kmt_ctx *k = (struct fd_wddm_kmt_ctx *)arg;
   while (InterlockedCompareExchange(&k->stopping, 0, 0) == 0) {
      DWORD wr = WaitForSingleObject(k->stopEvent, 5000u);
      if (wr == WAIT_OBJECT_0 || InterlockedCompareExchange(&k->stopping, 0, 0) != 0)
         break;
      AcquireSRWLockExclusive(&k->residencyLock);
      if (InterlockedCompareExchange(&k->stopping, 0, 0) == 0)
         (void)fd_wddm_vidmm_evict_idle_locked(k, 15000ULL, 256ULL * 1024ULL * 1024ULL);
      ReleaseSRWLockExclusive(&k->residencyLock);
   }
   return 0;
}

static void
fd_wddm_vidmm_ensure_idle_thread(struct fd_wddm_kmt_ctx *k)
{
   if (!k || !k->vidmmReady || !k->stopEvent)
      return;
   if (InterlockedCompareExchange(&k->idleStarted, 1, 0) == 0) {
      k->idleThread = CreateThread(NULL, 0, fd_wddm_vidmm_idle_thread_proc, k, 0, NULL);
   }
}

static VOID APIENTRY
fd_wddm_vidmm_trim_cb(A740_D3DKMT_TRIMNOTIFICATION *tn)
{
   if (!tn || !tn->Context)
      return;
   struct fd_wddm_kmt_ctx *k = (struct fd_wddm_kmt_ctx *)tn->Context;
   if (InterlockedCompareExchange(&k->stopping, 0, 0) != 0)
      return;
   uint64_t target = tn->NumBytesToTrim ? tn->NumBytesToTrim : (64ULL * 1024ULL * 1024ULL);
   AcquireSRWLockExclusive(&k->residencyLock);
   if (InterlockedCompareExchange(&k->stopping, 0, 0) == 0)
      (void)fd_wddm_vidmm_evict_idle_locked(k, 0ULL, target);
   ReleaseSRWLockExclusive(&k->residencyLock);
}

static bool
fd_wddm_vidmm_make_resident_one_locked(struct fd_wddm_kmt_ctx *k, struct fd_wddm_vidmm_bo *vb, bool force)
{
   if (!k || !vb || !vb->hAlloc)
      return false;
   fd_wddm_vidmm_unmark_locked(k, vb);
   if (vb->resident && !force) {
      __atomic_store_n(&vb->lastUsedMs, GetTickCount64(), __ATOMIC_RELAXED);
      return true;
   }
   D3DKMT_HANDLE h = vb->hAlloc;
   A740_D3DDDI_MAKERESIDENT mr;
   memset(&mr, 0, sizeof(mr));
   mr.hPagingQueue = k->hPagingQueue;
   mr.NumAllocations = 1u;
   mr.AllocationList = &h;
   NTSTATUS st = k->pfnMakeResident(&mr);
   if (!NT_SUCCESS(st) && st != (NTSTATUS)0x00000103L /* STATUS_PENDING */)
      return false;
   uint64_t waitVal = mr.PagingFenceValue > vb->mapFence ? mr.PagingFenceValue : vb->mapFence;
   if (!fd_wddm_vidmm_wait_fence(k, waitVal)) {
      if (k->pfnEvict) {
         A740_D3DKMT_EVICT ev;
         memset(&ev, 0, sizeof(ev));
         ev.hDevice = k->hDevice;
         ev.NumAllocations = 1u;
         ev.AllocationList = &h;
         (void)k->pfnEvict(&ev);
      }
      return false;
   }
   vb->mapFence = 0ULL;
   vb->resident = 1u;
   __atomic_store_n(&vb->lastUsedMs, GetTickCount64(), __ATOMIC_RELAXED);
   fd_wddm_vidmm_ensure_idle_thread(k);
   return true;
}

static bool
fd_wddm_vidmm_make_resident_submit_locked(struct fd_wddm_kmt_ctx *k,
                                          const struct drm_msm_gem_submit_bo *bos,
                                          uint32_t nr_bos, bool is_retry)
{
   if (!k || !bos || nr_bos == 0u)
      return true;
   uint64_t now_ms = GetTickCount64();
   uint32_t idx = 0u;
   bool did_any = false;
   uint64_t pending_map_fence = 0ULL;
   while (idx < nr_bos) {
      D3DKMT_HANDLE batch[256];
      struct fd_wddm_vidmm_bo *batch_bos[256];
      uint32_t cnt = 0u;
      while (idx < nr_bos && cnt < 256u) {
         uint32_t h = bos[idx++].handle;
         struct fd_wddm_vidmm_bo *vb = fd_wddm_vidmm_get(k, h, false);
         if (!vb || !vb->hAlloc)
            continue;
         fd_wddm_vidmm_unmark_locked(k, vb);
         __atomic_store_n(&vb->lastUsedMs, now_ms, __ATOMIC_RELAXED);
         if (!vb->resident) {
            /* Deduplicate inside the same batch; never double-MakeResident already-resident BOs! */
            bool dup = false;
            for (uint32_t d = 0u; d < cnt; d++) {
               if (batch[d] == vb->hAlloc) { dup = true; break; }
            }
            if (!dup) {
               batch[cnt] = vb->hAlloc;
               batch_bos[cnt] = vb;
               cnt++;
            }
         } else if (vb->mapFence > pending_map_fence) {
            pending_map_fence = vb->mapFence;
         }
      }
      if (cnt == 0u)
         break;
      A740_D3DDDI_MAKERESIDENT mr;
      memset(&mr, 0, sizeof(mr));
      mr.hPagingQueue = k->hPagingQueue;
      mr.NumAllocations = cnt;
      mr.AllocationList = batch;
      NTSTATUS st = k->pfnMakeResident(&mr);
      if (!NT_SUCCESS(st) && st != (NTSTATUS)0x00000103L /* STATUS_PENDING */)
         return false;
      uint64_t batchFence = mr.PagingFenceValue;
      for (uint32_t j = 0u; j < cnt; j++) {
         if (batch_bos[j]->mapFence > batchFence)
            batchFence = batch_bos[j]->mapFence;
      }
      if (!fd_wddm_vidmm_wait_fence(k, batchFence)) {
         if (k->pfnEvict) {
            A740_D3DKMT_EVICT ev;
            memset(&ev, 0, sizeof(ev));
            ev.hDevice = k->hDevice;
            ev.NumAllocations = cnt;
            ev.AllocationList = batch;
            (void)k->pfnEvict(&ev);
         }
         return false;
      }
      for (uint32_t j = 0u; j < cnt; j++) {
         batch_bos[j]->mapFence = 0ULL;
         batch_bos[j]->resident = 1u;
      }
      did_any = true;
   }
   if (did_any) {
      fd_wddm_vidmm_ensure_idle_thread(k);
   } else if (is_retry) {
      /* All local VidMm BOs are already marked resident: wait any pending map fence
       * or brief transient KMD commit/eviction window without leaking residency refs. */
      if (pending_map_fence > 0ULL) {
         if (!fd_wddm_vidmm_wait_fence(k, pending_map_fence))
            return false;
      } else {
         Sleep(1);
      }
   }
   return true;
}

/* Returns 0 on VidMm (or direct WC) success, 1 to fall back to standard DRM_MSM_GEM_NEW escape, <0 on hard error */
static int
fd_wddm_vidmm_gem_new(int slot, struct fd_wddm_kmt_ctx *k, struct drm_msm_gem_new *gn)
{
   if (!k || !k->vidmmReady || !gn)
      return 1;
   if ((gn->flags & (MSM_BO_SCANOUT | TOPAZGPU_GEM_F_VIDMM_SHELL)) != 0u ||
       tls_scanout_hint != 0 || tls_no_vidmm_hint != 0)
      return 1;
   if (gn->size < k->vidmmMinBytes || gn->size > 0x20000000ULL)
      return 1;

   uint64_t aligned = (gn->size + 4095ULL) & ~4095ULL;

   /* Step 1: Request a VidMm shell BO handle from KMD (or let KMD fulfill WC scanout directly in 1 call!) */
   union {
      struct topazgpu_escape e;
      uint64_t align8;
   } pkt;
   struct drm_msm_gem_new req = *gn;
   req.flags |= TOPAZGPU_GEM_F_VIDMM_SHELL;
   pkt.e.magic = TOPAZGPU_ESC_MAGIC;
   pkt.e.nr = DRM_COMMAND_BASE + DRM_MSM_GEM_NEW;
   pkt.e.size = sizeof(req);
   pkt.e.ret = 0;
   memcpy(pkt.e.data, &req, sizeof(req));
   if (fd_wddm_kmt_escape(k, &pkt.e, sizeof(pkt.e)) != 0 || pkt.e.ret != 0)
      return 1;
   memcpy(&req, pkt.e.data, sizeof(req));
   if (req.handle == 0u || req.handle >= FD_WDDM_HANDLE_MAX)
      return 1;

   if ((req.flags & TOPAZGPU_GEM_F_VIDMM_SHELL) == 0u) {
      /* KMD fulfilled this as a ready WC scanout BO directly (no VidMm needed!) */
      gn->handle = req.handle;
      AcquireSRWLockExclusive(&fds[slot].bo_meta_lock);
      if (fds[slot].bo_size_kb && fds[slot].bo_madv_sent) {
         fds[slot].bo_size_kb[req.handle] = (uint32_t)((aligned + 1023ULL) / 1024ULL);
         fds[slot].bo_madv_sent[req.handle] = 0u;
      }
      ReleaseSRWLockExclusive(&fds[slot].bo_meta_lock);
      return 0;
   }

   /* Step 2: Back shell BO handle with a real WDDM 2.7 dxgmms2 allocation (IN-only PrivateDriverData!) */
   struct topazgpu_alloc priv;
   memset(&priv, 0, sizeof(priv));
   priv.magic = TOPAZGPU_ALLOC_MAGIC;
   priv.kind = TOPAZGPU_ALLOC_VIDMM_BO;
   priv.bo = req.handle;
   priv.size = (unsigned)aligned;
   priv.flags = TOPAZGPU_ALLOC_F_VIDMM_BO;
   priv.reserved[0] = gn->flags;

   A740_D3DDDI_ALLOCATIONINFO2 ai;
   memset(&ai, 0, sizeof(ai));
   ai.pPrivateDriverData = &priv;
   ai.PrivateDriverDataSize = sizeof(priv);

   A740_D3DKMT_CREATEALLOCATION ca;
   memset(&ca, 0, sizeof(ca));
   ca.hDevice = k->hDevice;
   ca.NumAllocations = 1u;
   ca.pAllocationInfo2 = &ai;

   NTSTATUS st = k->pfnCreateAllocation2(&ca);
   if (!NT_SUCCESS(st) || !ai.hAllocation) {
      /* Clean up unused shell handle and fall back */
      struct drm_gem_close gc = { req.handle, 0 };
      pkt.e.magic = TOPAZGPU_ESC_MAGIC;
      pkt.e.nr = TOPAZGPU_NR_GEM_CLOSE;
      pkt.e.size = sizeof(gc);
      pkt.e.ret = 0;
      memcpy(pkt.e.data, &gc, sizeof(gc));
      (void)fd_wddm_kmt_escape(k, &pkt.e, sizeof(pkt.e));
      return 1;
   }

   /* Step 3: Reserve WDDM GpuMmu VA without forcing residency yet (true lazy allocation!) */
   A740_D3DDDI_MAPGPUVIRTUALADDRESS mg;
   memset(&mg, 0, sizeof(mg));
   mg.hPagingQueue = k->hPagingQueue;
   mg.hAllocation = ai.hAllocation;
   mg.SizeInPages = aligned >> 12;
   mg.Protection = 1ULL; /* Write=1 */
   st = k->pfnMapGpuVa(&mg);
   if (!NT_SUCCESS(st) && st != (NTSTATUS)0x00000103L /* STATUS_PENDING */) {
      struct drm_gem_close gc = { req.handle, 0 };
      pkt.e.magic = TOPAZGPU_ESC_MAGIC;
      pkt.e.nr = TOPAZGPU_NR_GEM_CLOSE;
      pkt.e.size = sizeof(gc);
      pkt.e.ret = 0;
      memcpy(pkt.e.data, &gc, sizeof(gc));
      (void)fd_wddm_kmt_escape(k, &pkt.e, sizeof(pkt.e));
      D3DKMT_HANDLE ha = ai.hAllocation;
      A740_D3DKMT_DESTROYALLOCATION2 da;
      memset(&da, 0, sizeof(da));
      da.hDevice = k->hDevice;
      da.phAllocationList = &ha;
      da.AllocationCount = 1u;
      (void)k->pfnDestroyAllocation2(&da);
      return 1;
   }

   AcquireSRWLockExclusive(&k->residencyLock);
   struct fd_wddm_vidmm_bo *vb = fd_wddm_vidmm_get(k, req.handle, true);
   if (!vb) {
      ReleaseSRWLockExclusive(&k->residencyLock);
      if (mg.VirtualAddress && k->pfnFreeGpuVa) {
         A740_D3DKMT_FREEGPUVIRTUALADDRESS fg = { k->hAdapter, mg.VirtualAddress, aligned };
         (void)k->pfnFreeGpuVa(&fg);
      }
      struct drm_gem_close gc = { req.handle, 0 };
      pkt.e.magic = TOPAZGPU_ESC_MAGIC;
      pkt.e.nr = TOPAZGPU_NR_GEM_CLOSE;
      pkt.e.size = sizeof(gc);
      pkt.e.ret = 0;
      memcpy(pkt.e.data, &gc, sizeof(gc));
      (void)fd_wddm_kmt_escape(k, &pkt.e, sizeof(pkt.e));
      D3DKMT_HANDLE ha = ai.hAllocation;
      A740_D3DKMT_DESTROYALLOCATION2 da;
      memset(&da, 0, sizeof(da));
      da.hDevice = k->hDevice;
      da.phAllocationList = &ha;
      da.AllocationCount = 1u;
      (void)k->pfnDestroyAllocation2(&da);
      return 1;
   }
   /* Chunks are zero-initialized and GEM_CLOSE clears the whole slot. */
   assert(!vb->hAlloc && !vb->resident && !vb->dontneed && !vb->pinned);
   vb->hAlloc = ai.hAllocation;
   vb->gpuVa = mg.VirtualAddress;
   vb->mapFence = mg.PagingFenceValue;
   vb->size = aligned;
   vb->lockPtr = NULL;
   vb->lockCount = 0u;
   __atomic_store_n(&vb->lastUsedMs, GetTickCount64(), __ATOMIC_RELAXED);
   ReleaseSRWLockExclusive(&k->residencyLock);

   AcquireSRWLockExclusive(&fds[slot].bo_meta_lock);
   if (fds[slot].bo_size_kb && fds[slot].bo_madv_sent) {
      fds[slot].bo_size_kb[req.handle] = (uint32_t)((aligned + 1023ULL) / 1024ULL);
      fds[slot].bo_madv_sent[req.handle] = 0u;
   }
   ReleaseSRWLockExclusive(&fds[slot].bo_meta_lock);

   gn->handle = req.handle;
   return 0;
}

static void
fd_wddm_kmt_cleanup(void *ctx)
{
   struct fd_wddm_kmt_ctx *k = (struct fd_wddm_kmt_ctx *)ctx;
   if (!k)
      return;
   InterlockedExchange(&k->stopping, 1);
   if (k->trimRegHandle && k->pfnUnregisterTrim) {
      A740_D3DKMT_UNREGISTERTRIMNOTIFICATION ut;
      memset(&ut, 0, sizeof(ut));
      ut.Handle = k->trimRegHandle;
      ut.Callback = fd_wddm_vidmm_trim_cb;
      (void)k->pfnUnregisterTrim(&ut);
      k->trimRegHandle = NULL;
   }
   if (k->stopEvent)
      SetEvent(k->stopEvent);
   if (k->idleThread) {
      WaitForSingleObject(k->idleThread, INFINITE);
      CloseHandle(k->idleThread);
      k->idleThread = NULL;
   }
   if (k->stopEvent) {
      CloseHandle(k->stopEvent);
      k->stopEvent = NULL;
   }
   /* Cleanly release any still-tracked VidMm BOs before destroying paging queue / device */
   AcquireSRWLockExclusive(&k->residencyLock);
   for (uint32_t ci = 0u; ci < FD_WDDM_VIDMM_CHUNKS; ci++) {
      struct fd_wddm_vidmm_bo *chunk = k->vidmmChunks[ci];
      if (!chunk)
         continue;
      for (uint32_t ei = 0u; ei < FD_WDDM_VIDMM_CHUNK_SZ; ei++) {
         struct fd_wddm_vidmm_bo *vb = &chunk[ei];
         if (!vb->hAlloc)
            continue;
         uint32_t h = ci * FD_WDDM_VIDMM_CHUNK_SZ + ei;
         if (vb->lockPtr) {
            fd_wddm_lock_table_remove(vb->lockPtr, k->ownerFd, h);
            if (k->pfnUnlock2) {
               A740_D3DKMT_UNLOCK2 ul = { k->hDevice, vb->hAlloc };
               (void)k->pfnUnlock2(&ul);
            }
            vb->lockPtr = NULL;
            vb->lockCount = 0u;
         }
         if (vb->resident && k->pfnEvict) {
            D3DKMT_HANDLE ha = vb->hAlloc;
            A740_D3DKMT_EVICT ev;
            memset(&ev, 0, sizeof(ev));
            ev.hDevice = k->hDevice;
            ev.NumAllocations = 1u;
            ev.AllocationList = &ha;
            (void)k->pfnEvict(&ev);
         }
         fd_wddm_vidmm_drop_residency_locked(k, vb);
         if (vb->gpuVa && k->pfnFreeGpuVa) {
            A740_D3DKMT_FREEGPUVIRTUALADDRESS fg = { k->hAdapter, vb->gpuVa, vb->size };
            (void)k->pfnFreeGpuVa(&fg);
         }
         if (k->pfnDestroyAllocation2) {
            D3DKMT_HANDLE ha = vb->hAlloc;
            A740_D3DKMT_DESTROYALLOCATION2 da;
            memset(&da, 0, sizeof(da));
            da.hDevice = k->hDevice;
            da.phAllocationList = &ha;
            da.AllocationCount = 1u;
            (void)k->pfnDestroyAllocation2(&da);
         }
         vb->hAlloc = 0;
      }
      free(chunk);
      k->vidmmChunks[ci] = NULL;
   }
   ReleaseSRWLockExclusive(&k->residencyLock);
   if (k->hPagingQueue && k->pfnDestroyPagingQueue) {
      A740_D3DDDI_DESTROYPAGINGQUEUE dpq = { k->hPagingQueue };
      (void)k->pfnDestroyPagingQueue(&dpq);
      k->hPagingQueue = 0;
      k->hPagingSync = 0;
      k->pagingFenceVa = NULL;
   }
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

   LUID luid = {0};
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
                           luid = infos[i].AdapterLuid;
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
                  luid = oa.AdapterLuid;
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
   k->luid = luid;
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
   const char *telemetry = getenv("TOPAZ_KMT_TELEMETRY");
   if (!telemetry || strcmp(telemetry, "0"))
      k->pfnRender = (PFND3DKMT_RENDER)GetProcAddress(gdi32, "D3DKMTRender");
   InitializeSRWLock(&k->residencyLock);
   k->pfnCreateAllocation2 = (PFNA740_CREATEALLOCATION2)GetProcAddress(gdi32, "D3DKMTCreateAllocation2");
   k->pfnDestroyAllocation2 = (PFNA740_DESTROYALLOCATION2)GetProcAddress(gdi32, "D3DKMTDestroyAllocation2");
   k->pfnCreatePagingQueue = (PFNA740_CREATEPAGINGQUEUE)GetProcAddress(gdi32, "D3DKMTCreatePagingQueue");
   k->pfnDestroyPagingQueue = (PFNA740_DESTROYPAGINGQUEUE)GetProcAddress(gdi32, "D3DKMTDestroyPagingQueue");
   k->pfnMakeResident = (PFNA740_MAKERESIDENT)GetProcAddress(gdi32, "D3DKMTMakeResident");
   k->pfnEvict = (PFNA740_EVICT)GetProcAddress(gdi32, "D3DKMTEvict");
   k->pfnLock2 = (PFNA740_LOCK2)GetProcAddress(gdi32, "D3DKMTLock2");
   k->pfnUnlock2 = (PFNA740_UNLOCK2)GetProcAddress(gdi32, "D3DKMTUnlock2");
   k->pfnMapGpuVa = (PFNA740_MAPGPUVIRTUALADDRESS)GetProcAddress(gdi32, "D3DKMTMapGpuVirtualAddress");
   k->pfnFreeGpuVa = (PFNA740_FREEGPUVIRTUALADDRESS)GetProcAddress(gdi32, "D3DKMTFreeGpuVirtualAddress");
   k->pfnWaitSyncFromCpu = (PFNA740_WAITFORSYNCOBJFROMCPU)GetProcAddress(gdi32, "D3DKMTWaitForSynchronizationObjectFromCpu");
   k->pfnRegisterTrim = (PFNA740_REGISTERTRIMNOTIFICATION)GetProcAddress(gdi32, "D3DKMTRegisterTrimNotification");
   k->pfnUnregisterTrim = (PFNA740_UNREGISTERTRIMNOTIFICATION)GetProcAddress(gdi32, "D3DKMTUnregisterTrimNotification");
   const char *vidmm_env = getenv("TOPAZ_VIDMM_BO");
   bool want_vidmm = (!vidmm_env || strcmp(vidmm_env, "0") != 0);
   k->vidmm_hot_budget_bytes = fd_wddm_vidmm_hot_budget();
   k->vidmmMinBytes = 64ULL * 1024ULL;
   const char *min_kb_env = getenv("TOPAZ_VIDMM_MIN_KB");
   if (min_kb_env && min_kb_env[0] != '\0') {
      unsigned long v = strtoul(min_kb_env, NULL, 10);
      k->vidmmMinBytes = (v > 0ul) ? ((uint64_t)v * 1024ULL) : 4096ULL;
   }
   if (want_vidmm &&
       k->pfnCreateAllocation2 && k->pfnDestroyAllocation2 &&
       k->pfnCreatePagingQueue && k->pfnDestroyPagingQueue &&
       k->pfnMakeResident && k->pfnEvict &&
       k->pfnLock2 && k->pfnUnlock2 &&
       k->pfnMapGpuVa && k->pfnFreeGpuVa && k->pfnWaitSyncFromCpu) {
      A740_D3DKMT_CREATEPAGINGQUEUE pq;
      memset(&pq, 0, sizeof(pq));
      pq.hDevice = k->hDevice;
      if (NT_SUCCESS(k->pfnCreatePagingQueue(&pq)) && pq.hPagingQueue) {
         k->hPagingQueue = pq.hPagingQueue;
         k->hPagingSync = pq.hSyncObject;
         k->pagingFenceVa = (volatile uint64_t *)pq.FenceValueCPUVirtualAddress;
         k->stopEvent = CreateEventW(NULL, TRUE, FALSE, NULL);
         k->vidmmReady = true;
         if (k->pfnRegisterTrim && k->pfnUnregisterTrim) {
            A740_D3DKMT_REGISTERTRIMNOTIFICATION rt;
            memset(&rt, 0, sizeof(rt));
            rt.AdapterLuid = k->luid;
            rt.hDevice = k->hDevice;
            rt.Callback = fd_wddm_vidmm_trim_cb;
            rt.Context = k;
            if (NT_SUCCESS(k->pfnRegisterTrim(&rt)))
               k->trimRegHandle = rt.Handle;
         }
      }
   }
   {
      LARGE_INTEGER freq;
      if (QueryPerformanceFrequency(&freq))
         k->qpcFreq = freq.QuadPart;
   }

   int fd = fd_wddm_open_internal(fd_wddm_kmt_escape, k, fd_wddm_kmt_cleanup);
   if (fd < 0)
      fd_wddm_kmt_cleanup(k);
   else
      k->ownerFd = fd;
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
   int held_slot = -1;
   struct fd_wddm_kmt_ctx *k = NULL;

   if (fd >= FD_WDDM_BASE && fd < FD_WDDM_BASE + FD_WDDM_MAX) {
      fd_wddm_escape_fn fn = NULL;
      void *ctx = NULL;
      int slot = fd_wddm_slot_acquire(fd, &fn, &ctx);
      if (slot >= 0) {
         if (fn == fd_wddm_kmt_escape) {
            held_slot = slot;
            k = (struct fd_wddm_kmt_ctx *)ctx;
         } else {
            fd_wddm_slot_release(slot);
         }
      }
   }
   if (!k) {
      tmp_fd = fd_wddm_open_kmt();
      if (tmp_fd < 0)
         return -1;
      fd_wddm_escape_fn fn = NULL;
      void *ctx = NULL;
      int slot = fd_wddm_slot_acquire(tmp_fd, &fn, &ctx);
      if (slot >= 0) {
         held_slot = slot;
         k = (struct fd_wddm_kmt_ctx *)ctx;
      }
   }
   if (!k || !k->pfnQueryResourceInfo || !k->pfnOpenResource || !k->pfnDestroyAllocation) {
      if (held_slot >= 0) fd_wddm_slot_release(held_slot);
      if (tmp_fd >= 0) fd_wddm_close(tmp_fd);
      return -1;
   }

   D3DKMT_QUERYRESOURCEINFO qri;
   memset(&qri, 0, sizeof(qri));
   qri.hDevice = k->hDevice;
   qri.hGlobalShare = (D3DKMT_HANDLE)(uintptr_t)hGlobalShare;
   if (!NT_SUCCESS(k->pfnQueryResourceInfo(&qri)) || qri.NumAllocations == 0 ||
       qri.TotalPrivateDriverDataSize < sizeof(struct topazgpu_alloc)) {
      if (held_slot >= 0) fd_wddm_slot_release(held_slot);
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
   if (held_slot >= 0) fd_wddm_slot_release(held_slot);
   if (tmp_fd >= 0) fd_wddm_close(tmp_fd);
   return rc;
}

void
fd_wddm_detach(void *ctx)
{
   int detached[FD_WDDM_MAX];
   int count = 0;

   AcquireSRWLockExclusive(&fds_lock);
   for (int i = 0; i < FD_WDDM_MAX; i++) {
      if (!fds[i].closing && fds[i].escape && fds[i].ctx == ctx &&
          InterlockedCompareExchange(&fds[i].refs, 0, 0) > 0) {
         fds[i].open_refs = 0;
         fds[i].closing = true;
         fds[i].cleanup = NULL;
         detached[count++] = i;
      }
   }
   ReleaseSRWLockExclusive(&fds_lock);

   for (int k = 0; k < count; k++)
      fd_wddm_slot_release(detached[k]);
}

int
fd_wddm_ref(int fd)
{
   unsigned i = (unsigned)fd - FD_WDDM_BASE;
   int result = -1;
   AcquireSRWLockExclusive(&fds_lock);
   if (i < FD_WDDM_MAX && !fds[i].closing && fds[i].open_refs > 0 && fds[i].open_refs < INT_MAX) {
      fds[i].open_refs++;
      result = fd;
   }
   ReleaseSRWLockExclusive(&fds_lock);
   return result;
}

int
fd_wddm_get_luid(int fd, unsigned long *low, long *high)
{
   unsigned i = (unsigned)fd - FD_WDDM_BASE;
   int result = -1;
   AcquireSRWLockShared(&fds_lock);
   if (i < FD_WDDM_MAX && !fds[i].closing && fds[i].open_refs > 0 && fds[i].escape == fd_wddm_kmt_escape) {
      struct fd_wddm_kmt_ctx *k = fds[i].ctx;
      *low = k->luid.LowPart;
      *high = k->luid.HighPart;
      result = 0;
   }
   ReleaseSRWLockShared(&fds_lock);
   return result;
}

int
fd_wddm_close(int fd)
{
   int i = fd - FD_WDDM_BASE;
   if (i < 0 || i >= FD_WDDM_MAX)
      return _close(fd);

   bool last_open = false;
   AcquireSRWLockExclusive(&fds_lock);
   if (fds[i].closing || !fds[i].escape || fds[i].open_refs <= 0) {
      ReleaseSRWLockExclusive(&fds_lock);
      return -1;
   }
   if (--fds[i].open_refs == 0) {
      fds[i].closing = true;
      last_open = true;
   }
   ReleaseSRWLockExclusive(&fds_lock);

   if (last_open)
      fd_wddm_slot_release(i);
   return 0;
}

/* A Vulkan producer may acquire the next image at the start of a frame. */
unsigned
fd_wddm_wsi_buffer_count(void)
{
   const char *n = getenv("TOPAZ_WSI_BUFFERS");
   return n && n[0] >= '4' && n[0] <= '8' && !n[1] ? (unsigned)(n[0] - '0') : 6u;
}

/* Native WGL has fixed-size per-slot arrays. */
unsigned
fd_wddm_scanout_count(void)
{
   unsigned count = fd_wddm_wsi_buffer_count();
   return count < FD_WDDM_SCANOUT_SLOTS ? count : FD_WDDM_SCANOUT_SLOTS;
}

/* TOPAZ_ESCLOG=1. Record elapsed time outside the statistics lock. Keep
 * vendor opcodes distinct from DRM ioctls with the same low byte. */
struct wddm_stats {
   unsigned count;
   int64_t ticks, peak;
};

static struct wddm_stats ops[256 + 16], stages[FD_WDDM_STAGE_COUNT];
_Static_assert(256 + TOPAZGPU_NR_DPU_UBWC_INFO - 0x1000 < sizeof(ops) / sizeof(ops[0]),
               "ESC stats must include DPU UBWC info");
static uint64_t submit_bos, submit_cmds, submit_in, submit_out;
static ULONGLONG esc_t0;
static int esc_log = -1;
static SRWLOCK esc_stats_lock = SRWLOCK_INIT;

static unsigned events[FD_EVT_COUNT];

int
fd_wddm_trace_enabled(void)
{
   int enabled = __atomic_load_n(&esc_log, __ATOMIC_RELAXED);
   if (enabled < 0) {
      const char *e = getenv("TOPAZ_ESCLOG");
      enabled = e && e[0] == '1';
      __atomic_store_n(&esc_log, enabled, __ATOMIC_RELAXED);
   }
   return enabled;
}

void
fd_wddm_count(enum fd_wddm_event event)
{
   if (fd_wddm_trace_enabled())
      __atomic_fetch_add(&events[event], 1, __ATOMIC_RELAXED);
}

/* Called only while tracing. Snapshot the last context polled and
 * sum completed results across contexts for the reporting window.
 */
void
fd_wddm_autotune(uint32_t fence, unsigned processed, unsigned pending)
{
   __atomic_store_n(&events[FD_EVT_AT_FENCE_SEEN], fence, __ATOMIC_RELAXED);
   __atomic_fetch_add(&events[FD_EVT_AT_PROCESSED], processed, __ATOMIC_RELAXED);
   __atomic_store_n(&events[FD_EVT_AT_PENDING], pending, __ATOMIC_RELAXED);
}

int64_t
fd_wddm_trace_begin(void)
{
   LARGE_INTEGER t;
   return fd_wddm_trace_enabled() && QueryPerformanceCounter(&t) ? t.QuadPart : 0;
}

static void
record_time(struct wddm_stats *stats, int64_t elapsed)
{
   stats->count++;
   stats->ticks += elapsed;
   if (elapsed > stats->peak)
      stats->peak = elapsed;
}

void
fd_wddm_trace_end(enum fd_wddm_stage stage, int64_t start)
{
   LARGE_INTEGER end;
   if (!start || !QueryPerformanceCounter(&end))
      return;
   AcquireSRWLockExclusive(&esc_stats_lock);
   record_time(&stages[stage], end.QuadPart - start);
   ReleaseSRWLockExclusive(&esc_stats_lock);
}

static void
print_time(const struct wddm_stats *stats, double us)
{
   fprintf(stderr, "=%u/%.1f/%.1f", stats->count,
           stats->ticks * us / stats->count, stats->peak * us);
}

static void
esc_stats(unsigned nr, const void *data, unsigned size, int64_t start)
{
   LARGE_INTEGER end;
   unsigned op = nr >= 0x1000 ? 256 + nr - 0x1000 : nr;
   if (op >= sizeof(ops) / sizeof(ops[0]) || !QueryPerformanceCounter(&end))
      return;

   AcquireSRWLockExclusive(&esc_stats_lock);
   record_time(&ops[op], end.QuadPart - start);
   if (nr == DRM_COMMAND_BASE + DRM_MSM_GEM_SUBMIT && data &&
       size >= sizeof(struct drm_msm_gem_submit)) {
      const struct drm_msm_gem_submit *req = data;
      submit_bos += req->nr_bos;
      submit_cmds += req->nr_cmds;
      submit_in += req->nr_in_syncobjs;
      submit_out += req->nr_out_syncobjs;
   }

   ULONGLONG now = GetTickCount64();
   if (!esc_t0)
      esc_t0 = now;
   if (now - esc_t0 >= 1000) {
      static const char *const names[] = {
         "full", "producer", "present", "tearing", "telem", "flush",
         "gmem", "sysmem", "nondraw", "ubwc0", "scanout0",
         "glthread", "client", "acquire", "tu_submit", "retry",
         "unchanged", "shadow", "invalidate", "buf_blit", "tex_blit",
         "snapshot", "buf_wait",
      };
      _Static_assert(sizeof(names) / sizeof(names[0]) == FD_WDDM_STAGE_COUNT, "stage names");
      LARGE_INTEGER freq;
      QueryPerformanceFrequency(&freq);
      double us = 1e6 / freq.QuadPart;
      fprintf(stderr, "ESC %llums count/avg_us/max_us", (unsigned long long)(now - esc_t0));
      for (unsigned i = 0; i < sizeof(ops) / sizeof(ops[0]); i++) {
         if (ops[i].count) {
            fprintf(stderr, " %02x", i < 256 ? i : i - 256 + 0x1000);
            print_time(&ops[i], us);
         }
      }
      for (unsigned i = 0; i < FD_WDDM_STAGE_COUNT; i++) {
         if (stages[i].count) {
            fprintf(stderr, " %s", names[i]);
            print_time(&stages[i], us);
         }
      }
      static const char *const event_names[] = {
         "kick_frame", "kick_flush", "kick_wait", "kick_bo",
         "kick_shared", "kick_limit", "kick_pipe", "kick_fd",
         "merge_wgl", "copy_start", "copy_join", "copy_source",
         "copy_draw", "copy_busy", "copy_guard", "gm_clear",
         "gm_restore", "gm_blend", "gm_depth", "gm_many",
         "gm_small", "gm_other", "sys_bw",
         "kick_poll", "kick_fence", "copy_barrier", "gm_zstore", "gm_subhd",
         "gm_mrt", "gm_nocolor", "gm_fbread",
         "gm_stencil", "gm_logicop", "gm_msaa",
         "gm_zclear", "gm_zrestore", "gm_zero",
         "gm_zsmall", "sys_bw_z", "wait_ctx",
         "wait_noctx", "wait_drm",
         "sys_clear", "sys_clear_zonly",
         "at_fence_seen", "at_processed", "at_pending",
         "at_z_ubwc", "at_z_lrz", "at_z32", "at_z24s8",
         "bw_rej_screen",
         "bw_rej_msrt", "bw_rej_history", "bw_rej_off",
         "bw_rej_subpass", "bw_rej_cbufs", "bw_rej_color",
         "bw_rej_samples", "bw_rej_layers", "bw_rej_resolve",
         "bw_rej_mask", "bw_rej_reason", "bw_rej_zclear",
         "bw_rej_zstate", "bw_rej_low_cost", "bw_rej_high_cost",
         "bw_rej_yuv", "bw_rej_zbuf", "bw_rej_draws",
         "bw_rej_matches", "bw_rej_area", "bw_rej_peak",
         "bw_rej_cpp", "bw_rej_zcpp", "bw_rej_aspect",
         "bw_rej_half", "bw_rej_ops", "bw_rej_discount",
         "bw_rej_bytes", "clear_rej_fast", "clear_rej_mask",
         "clear_rej_fb", "clear_rej_format", "clear_rej_partial",
         "z32_ubwc_alloc", "z32_demote", "z32_copy_native",
         "z32_lrz_alloc", "lrz_draw_valid", "lrz_draw_write",
         "lrz_inval_copy",
      };
      _Static_assert(sizeof(event_names) / sizeof(event_names[0]) == FD_EVT_COUNT, "event names");
      for (unsigned i = 0; i < FD_EVT_COUNT; i++) {
         unsigned n = __atomic_exchange_n(&events[i], 0, __ATOMIC_RELAXED);
         if (n)
            fprintf(stderr, " %s=%u", event_names[i], n);
      }
      unsigned n = ops[DRM_COMMAND_BASE + DRM_MSM_GEM_SUBMIT].count;
      if (n)
         fprintf(stderr, " avg_bos/cmds/in/out=%.1f/%.1f/%.2f/%.2f",
                 (double)submit_bos / n, (double)submit_cmds / n,
                 (double)submit_in / n, (double)submit_out / n);
      fprintf(stderr, "\n");
      submit_bos = submit_cmds = submit_in = submit_out = 0;
      memset(ops, 0, sizeof(ops));
      memset(stages, 0, sizeof(stages));
      esc_t0 = now;
   }
   ReleaseSRWLockExclusive(&esc_stats_lock);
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
   if (size > TOPAZGPU_ESC_MAX_DATA)
      return -EINVAL;

   fd_wddm_escape_fn fn = NULL;
   void *ctx = NULL;
   int i = fd_wddm_slot_acquire(fd, &fn, &ctx);
   if (i < 0)
      return (fd < FD_WDDM_BASE || fd >= FD_WDDM_BASE + FD_WDDM_MAX) ? -EINVAL : -EBADF;

   /* WDDM 2.7 VidMm BO intercept for GEM_NEW (demand-zero pageable dxgmms2 allocation) */
   if (nr == DRM_COMMAND_BASE + DRM_MSM_GEM_NEW && fn == fd_wddm_kmt_escape &&
       size >= sizeof(struct drm_msm_gem_new) && data) {
      struct fd_wddm_kmt_ctx *k = (struct fd_wddm_kmt_ctx *)ctx;
      int vrc = fd_wddm_vidmm_gem_new(i, k, (struct drm_msm_gem_new *)data);
      if (vrc <= 0) {
         fd_wddm_slot_release(i);
         return vrc;
      }
   }

   /* WDDM 2.7 VidMm BO intercept for GEM_FLINK: pin & make resident before cross-process export */
   if (nr == TOPAZGPU_NR_GEM_FLINK && fn == fd_wddm_kmt_escape &&
       size >= sizeof(struct drm_gem_flink) && data) {
      struct fd_wddm_kmt_ctx *k = (struct fd_wddm_kmt_ctx *)ctx;
      const struct drm_gem_flink *fl = (const struct drm_gem_flink *)data;
      if (k->vidmmReady && fl->handle > 0u && fl->handle < FD_WDDM_HANDLE_MAX) {
         bool flink_ok = true;
         AcquireSRWLockExclusive(&k->residencyLock);
         struct fd_wddm_vidmm_bo *vb = fd_wddm_vidmm_get(k, fl->handle, false);
         if (vb && vb->hAlloc) {
            if (fd_wddm_vidmm_make_resident_one_locked(k, vb, false)) {
               vb->pinned = 1u;
            } else {
               flink_ok = false;
            }
         }
         ReleaseSRWLockExclusive(&k->residencyLock);
         if (!flink_ok) {
            fd_wddm_slot_release(i);
            return -ENOMEM;
         }
      }
   }

   /* WDDM 2.7 VidMm BO intercept for DRM_MSM_VM_BIND: pin & make resident any sparse-mapped BO */
   if (nr == DRM_COMMAND_BASE + DRM_MSM_VM_BIND && fn == fd_wddm_kmt_escape &&
       size >= sizeof(struct fd_wddm_vm_bind_wire) && data) {
      struct fd_wddm_kmt_ctx *k = (struct fd_wddm_kmt_ctx *)ctx;
      const struct fd_wddm_vm_bind_wire *vb_req = (const struct fd_wddm_vm_bind_wire *)data;
      if (k->vidmmReady && vb_req->nr_ops > 0u && vb_req->ops != 0ULL) {
         const struct fd_wddm_vm_bind_op_wire *ops_arr =
            (const struct fd_wddm_vm_bind_op_wire *)(uintptr_t)vb_req->ops;
         bool bind_ok = true;
         AcquireSRWLockExclusive(&k->residencyLock);
         for (uint32_t oi = 0u; oi < vb_req->nr_ops; oi++) {
            if (ops_arr[oi].op == FD_WDDM_VM_BIND_OP_MAP && ops_arr[oi].handle > 0u) {
               struct fd_wddm_vidmm_bo *vb = fd_wddm_vidmm_get(k, ops_arr[oi].handle, false);
               if (vb && vb->hAlloc) {
                  if (fd_wddm_vidmm_make_resident_one_locked(k, vb, false)) {
                     vb->pinned = 1u;
                  } else {
                     bind_ok = false;
                     break;
                  }
               }
            }
         }
         ReleaseSRWLockExclusive(&k->residencyLock);
         if (!bind_ok) {
            fd_wddm_slot_release(i);
            return -ENOMEM;
         }
      }
   }

   if (nr == DRM_COMMAND_BASE + DRM_MSM_GEM_MADVISE && size >= sizeof(struct drm_msm_gem_madvise)) {
      struct drm_msm_gem_madvise *ma = (struct drm_msm_gem_madvise *)data;
      if (fn == fd_wddm_kmt_escape && ((struct fd_wddm_kmt_ctx *)ctx)->vidmmReady &&
          ma->handle > 0u && ma->handle < FD_WDDM_HANDLE_MAX) {
         struct fd_wddm_kmt_ctx *k = (struct fd_wddm_kmt_ctx *)ctx;
         bool is_vidmm = false;
         AcquireSRWLockExclusive(&k->residencyLock);
         struct fd_wddm_vidmm_bo *vb = fd_wddm_vidmm_get(k, ma->handle, false);
         if (vb && vb->hAlloc) {
            is_vidmm = true;
            fd_wddm_vidmm_madvise_locked(k, vb, ma->madv);
         }
         ReleaseSRWLockExclusive(&k->residencyLock);
         if (is_vidmm) {
            ma->retained = 1;
            fd_wddm_slot_release(i);
            return 0;
         }
      }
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
            fd_wddm_slot_release(i);
            return 0;
         }
      }
   }

   /* TopazGpu GemInfo(GET_OFFSET) returns handle << PAGE_SHIFT and
    * Mmap validates the handle, backing and purge state again. For a known
    * live KMT BO skip the redundant ioctl after confirming the convention
    * once on this device. Other transports still use the driver's token. */
   int *offset_mode = NULL;
   uint64_t page_offset = 0;
   if (nr == DRM_COMMAND_BASE + DRM_MSM_GEM_INFO && fn == fd_wddm_kmt_escape &&
       size == sizeof(struct drm_msm_gem_info) && data) {
      struct drm_msm_gem_info *info = data;
      if (info->info == MSM_INFO_GET_OFFSET && info->handle &&
          info->handle < FD_WDDM_HANDLE_MAX && !info->len) {
         AcquireSRWLockShared(&fds[i].bo_meta_lock);
         bool live = fds[i].bo_size_kb && fds[i].bo_size_kb[info->handle];
         ReleaseSRWLockShared(&fds[i].bo_meta_lock);
         if (live) {
            int *mode = &((struct fd_wddm_kmt_ctx *)ctx)->page_offsets;
            int current = __atomic_load_n(mode, __ATOMIC_RELAXED);
            page_offset = (uint64_t)info->handle << 12;
            if (current > 0) {
               info->value = page_offset;
               fd_wddm_slot_release(i);
               return 0;
            }
            if (!current)
               offset_mode = mode;
         }
      }
   }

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

   /* WDDM 2.7 VidMm BO intercept for GEM_CLOSE: unlock, evict, free GPU VA, close GEM owner, destroy WDDM alloc */
   D3DKMT_HANDLE vidmm_close_alloc = 0;
   if (nr == TOPAZGPU_NR_GEM_CLOSE && fn == fd_wddm_kmt_escape &&
       size >= sizeof(struct drm_gem_close) && data) {
      struct fd_wddm_kmt_ctx *k = (struct fd_wddm_kmt_ctx *)ctx;
      const struct drm_gem_close *gc = (const struct drm_gem_close *)data;
      if (k->vidmmReady && gc->handle > 0u && gc->handle < FD_WDDM_HANDLE_MAX) {
         AcquireSRWLockExclusive(&k->residencyLock);
         struct fd_wddm_vidmm_bo *vb = fd_wddm_vidmm_get(k, gc->handle, false);
         if (vb && vb->hAlloc) {
            vidmm_close_alloc = vb->hAlloc;
            uint64_t gpuVa = vb->gpuVa;
            uint64_t boSz = vb->size;
            void *lockPtr = vb->lockPtr;
            uint8_t wasRes = vb->resident;
            fd_wddm_vidmm_drop_residency_locked(k, vb);
            memset(vb, 0, sizeof(*vb));
            if (lockPtr) {
               fd_wddm_lock_table_remove(lockPtr, fd, gc->handle);
               A740_D3DKMT_UNLOCK2 ul = { k->hDevice, vidmm_close_alloc };
               (void)k->pfnUnlock2(&ul);
            }
            if (wasRes) {
               A740_D3DKMT_EVICT ev;
               memset(&ev, 0, sizeof(ev));
               ev.hDevice = k->hDevice;
               ev.NumAllocations = 1u;
               ev.AllocationList = &vidmm_close_alloc;
               (void)k->pfnEvict(&ev);
            }
            if (gpuVa) {
               A740_D3DKMT_FREEGPUVIRTUALADDRESS fg = { k->hAdapter, gpuVa, boSz };
               (void)k->pfnFreeGpuVa(&fg);
            }
         }
         ReleaseSRWLockExclusive(&k->residencyLock);
      }
   }

   int64_t start = fd_wddm_trace_begin();
   int ret = 0;
   if (nr == DRM_COMMAND_BASE + DRM_MSM_GEM_SUBMIT && fn == fd_wddm_kmt_escape &&
       ((struct fd_wddm_kmt_ctx *)ctx)->vidmmReady &&
       size >= sizeof(struct drm_msm_gem_submit) && data) {
      struct fd_wddm_kmt_ctx *k = (struct fd_wddm_kmt_ctx *)ctx;
      const struct drm_msm_gem_submit *sub = (const struct drm_msm_gem_submit *)data;
      const struct drm_msm_gem_submit_bo *bos =
         (sub->nr_bos > 0u && sub->bos != 0ULL)
         ? (const struct drm_msm_gem_submit_bo *)(uintptr_t)sub->bos : NULL;
      for (int attempt = 0; attempt < 3; attempt++) {
         bool need_res = false;
         uint64_t now_ms = GetTickCount64();
         AcquireSRWLockShared(&k->residencyLock);
         if (bos) {
            for (uint32_t bi = 0u; bi < sub->nr_bos; bi++) {
               struct fd_wddm_vidmm_bo *vb = fd_wddm_vidmm_get(k, bos[bi].handle, false);
               if (vb && vb->hAlloc) {
                  __atomic_store_n(&vb->lastUsedMs, now_ms, __ATOMIC_RELAXED);
                  if (!vb->resident || vb->dontneed) {
                     need_res = true;
                     break;
                  }
               }
            }
         }
         if (need_res || attempt > 0) {
            ReleaseSRWLockShared(&k->residencyLock);
            AcquireSRWLockExclusive(&k->residencyLock);
            bool ok = fd_wddm_vidmm_make_resident_submit_locked(k, bos, sub->nr_bos, attempt > 0);
            ReleaseSRWLockExclusive(&k->residencyLock);
            if (!ok) {
               ret = 0;
               pkt.e.ret = -ENOMEM;
               break;
            }
            AcquireSRWLockShared(&k->residencyLock);
         }
         pkt.e.ret = 0;
         ret = fn(ctx, &pkt.e, sizeof(pkt.e));
         ReleaseSRWLockShared(&k->residencyLock);
         if (ret == 0 && pkt.e.ret == -11 /* -EAGAIN: OS-evicted VidMm BO */ && attempt < 2) {
            if (size && data)
               memcpy(pkt.e.data, data, size);
            continue;
         }
         break;
      }
   } else {
      ret = fn(ctx, &pkt.e, sizeof(pkt.e));
   }
   if (vidmm_close_alloc != 0) {
      struct fd_wddm_kmt_ctx *k = (struct fd_wddm_kmt_ctx *)ctx;
      A740_D3DKMT_DESTROYALLOCATION2 da;
      memset(&da, 0, sizeof(da));
      da.hDevice = k->hDevice;
      da.phAllocationList = &vidmm_close_alloc;
      da.AllocationCount = 1u;
      (void)k->pfnDestroyAllocation2(&da);
   }
   if (start)
      esc_stats(nr, data, size, start);
   if (ret == 0) {
      ret = pkt.e.ret;
      if (size && data)
         memcpy(data, pkt.e.data, size);
      if (ret == 0) {
         if (offset_mode) {
            struct drm_msm_gem_info *info = data;
            __atomic_store_n(offset_mode, info->value == page_offset ? 1 : -1, __ATOMIC_RELAXED);
         } else if (nr == DRM_COMMAND_BASE + DRM_MSM_GEM_NEW && size >= sizeof(struct drm_msm_gem_new)) {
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
   fd_wddm_slot_release(i);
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
   if (fd >= 0)
      return fd >= FD_WDDM_BASE && fd < FD_WDDM_BASE + FD_WDDM_MAX ? fd : -1;
   int chosen = -1;
   AcquireSRWLockShared(&fds_lock);
   for (int i = 0; i < FD_WDDM_MAX; i++) {
      if (!fds[i].closing && fds[i].escape != NULL &&
          InterlockedCompareExchange(&fds[i].refs, 0, 0) > 0) {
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
   tls_scanout_hint = enable ? 1 : 0;
   int tmp_fd = -1;
   int use_fd = fd_wddm_pick_escape_fd(fd, &tmp_fd);
   if (use_fd < 0)
      return;
   unsigned en = enable ? 1u : 0u;
   (void)esc(use_fd, TOPAZGPU_NR_SCANOUT_HINT, &en, (unsigned)sizeof(en));
   if (tmp_fd >= 0)
      fd_wddm_close(tmp_fd);
}

int
fd_wddm_dpu_ubwc_ready(int fd)
{
   const char *env = getenv("ADRENO_DPU_UBWC");
   if (env != NULL && env[0] == '0' && env[1] == '\0')
      return 0;
   int tmp_fd = -1;
   int use_fd = fd_wddm_pick_escape_fd(fd, &tmp_fd);
   if (use_fd < 0)
      return 0;
   struct topazgpu_dpu_ubwc_info info;
   memset(&info, 0, sizeof(info));
   int ret = esc(use_fd, TOPAZGPU_NR_DPU_UBWC_INFO, &info, (unsigned)sizeof(info));
   if (tmp_fd >= 0)
      fd_wddm_close(tmp_fd);
   return (ret == 0 && info.ready != 0u && info.scanout_eligible != 0u &&
           info.ubwc_locked_out == 0u) ? 1 : 0;
}

int
fd_wddm_get_bo_ubwc_meta(int fd, uint32_t handle,
                         uint32_t *out_pixel_offset,
                         uint32_t *out_pixel_pitch,
                         uint32_t *out_flag_pitch,
                         uint32_t *out_total_bytes)
{
   if (!handle)
      return 0;
   int tmp_fd = -1;
   int use_fd = fd_wddm_pick_escape_fd(fd, &tmp_fd);
   if (use_fd < 0)
      return 0;
   struct a740_ubwc_bo_meta_wire meta;
   memset(&meta, 0, sizeof(meta));
   struct drm_msm_gem_info req;
   memset(&req, 0, sizeof(req));
   req.handle = handle;
   req.info   = MSM_INFO_GET_METADATA;
   req.value  = (uint64_t)(uintptr_t)&meta;
   req.len    = (uint32_t)sizeof(meta);
   int ret = esc(use_fd, DRM_COMMAND_BASE + DRM_MSM_GEM_INFO, &req, (unsigned)sizeof(req));
   if (tmp_fd >= 0)
      fd_wddm_close(tmp_fd);
   if (ret != 0 || req.len < sizeof(meta))
      return 0;
   if (meta.modifier != 0x0500000000000001ULL ||
       meta.magic != A740_UBWC_META_MAGIC ||
       meta.version != A740_UBWC_META_VERSION ||
       (meta.flags & A740_UBWC_META_F_WZYX) == 0u ||
       meta.pixel_pitch == 0u || meta.flag_pitch == 0u || meta.total_bytes == 0u)
      return 0;
   if (out_pixel_offset) *out_pixel_offset = meta.pixel_offset;
   if (out_pixel_pitch)  *out_pixel_pitch  = meta.pixel_pitch;
   if (out_flag_pitch)   *out_flag_pitch   = meta.flag_pitch;
   if (out_total_bytes)  *out_total_bytes  = meta.total_bytes;
   return 1;
}

void
fd_wddm_set_no_vidmm_hint(int enable)
{
   if (enable) {
      tls_no_vidmm_hint++;
   } else if (tls_no_vidmm_hint > 0) {
      tls_no_vidmm_hint--;
   }
}

_Static_assert(sizeof(struct topazgpu_wait_scanout_idle_v2) == 32, "scanout v2 wire size");
_Static_assert(offsetof(struct topazgpu_wait_scanout_idle_v2, present_serial) == 24,
               "scanout v2 serial offset");

static int
scanout_v2_escape(int fd, struct topazgpu_wait_scanout_idle_v2 *req)
{
   volatile LONG *cap = &fds[fd - FD_WDDM_BASE].scanout_v2;
   if (InterlockedCompareExchange(cap, 0, 0) < 0)
      return -ENOSYS;

   int ret = esc(fd, TOPAZGPU_NR_WAIT_SCANOUT_IDLE_V2, req, sizeof(*req));
   /* esc returns Linux errno values (ENOSYS is 38, versus UCRT's 40).
    * A zero-handle probe may itself be rejected by a supporting KMD. */
   if (ret == -38 || ret == -ENOSYS || (ret == -EINVAL && req->handle)) {
      InterlockedExchange(cap, -1);
      return -ENOSYS;
   }
   if (!ret) {
      if (req->result > TOPAZGPU_SCANOUT_DEVICE_LOST)
         return -EIO;
      InterlockedExchange(cap, 1);
   }
   return ret;
}

int
fd_wddm_has_scanout_v2(int fd)
{
   int tmp, use_fd = fd_wddm_pick_escape_fd(fd, &tmp);
   if (use_fd < 0)
      return 0;
   LONG cap = InterlockedCompareExchange(&fds[use_fd - FD_WDDM_BASE].scanout_v2, 0, 0);
   if (!cap) {
      struct topazgpu_wait_scanout_idle_v2 probe = {
         .flags = TOPAZGPU_SCANOUT_F_POLL_ONLY, .result = UINT32_MAX,
      };
      cap = scanout_v2_escape(use_fd, &probe) == 0;
   }
   if (tmp >= 0)
      fd_wddm_close(tmp);
   return cap > 0;
}

int
fd_wddm_wait_scanout_idle_v2(int fd, uint32_t handle, uint32_t timeout_ms,
                             uint32_t flags, uint64_t present_serial,
                             uint32_t *out_result)
{
   if (!out_result)
      return -EINVAL;
   *out_result = TOPAZGPU_SCANOUT_DEVICE_LOST;
   if (!handle || (flags & ~TOPAZGPU_SCANOUT_F_POLL_ONLY))
      return -EINVAL;
   int tmp, use_fd = fd_wddm_pick_escape_fd(fd, &tmp);
   if (use_fd < 0)
      return -EBADF;
   struct topazgpu_wait_scanout_idle_v2 req = {
      .handle = handle, .timeout_ms = timeout_ms, .flags = flags,
      .result = UINT32_MAX, .present_serial = present_serial,
   };
   int ret = scanout_v2_escape(use_fd, &req);
   if (ret == -ENOSYS) {
      /* V1 treats timeout_ms == 0 as a blocking default wait. */
      if (flags & TOPAZGPU_SCANOUT_F_POLL_ONLY) {
         req.result = TOPAZGPU_SCANOUT_BUSY;
         ret = 0;
      } else {
         struct { uint32_t handle, timeout_ms; } v1 = { handle, timeout_ms };
         ret = esc(use_fd, TOPAZGPU_NR_WAIT_SCANOUT_IDLE, &v1, sizeof(v1));
         req.result = TOPAZGPU_SCANOUT_RETIRED;
      }
   }
   if (!ret)
      *out_result = req.result;
   if (tmp >= 0)
      fd_wddm_close(tmp);
   return ret;
}

void
fd_wddm_wait_scanout_idle(int fd, unsigned bo, unsigned timeout_ms)
{
   uint32_t result;
   (void)fd_wddm_wait_scanout_idle_v2(fd, bo, timeout_ms, 0, 0, &result);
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

int fd_wddm_clock_gettime(int clk, struct timespec *ts);

/* SyncobjWaitArray limits a single escape to 5 s, including INT64_MAX.
 * Keep the original absolute QPC deadline across slices. Only syncobj
 * -ETIME is a slice expiry. MSM WAIT_FENCE and CPU_PREP have separate
 * hang recovery and their errors must be returned to the caller. */
static int
syncobj_wait_ioctl(int fd, unsigned long request, void *args, int64_t deadline)
{
   for (;;) {
      int ret = drmIoctl(fd, request, args);
      if (!ret || errno != ETIME || deadline <= 0)
         return ret;

      struct timespec now;
      fd_wddm_clock_gettime(CLOCK_MONOTONIC, &now);
      if (now.tv_sec * INT64_C(1000000000) + now.tv_nsec >= deadline) {
         errno = ETIME;
         return -1;
      }
   }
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
   int ret = syncobj_wait_ioctl(fd, DRM_IOCTL_SYNCOBJ_WAIT, &args, timeout_nsec);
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
   int ret = syncobj_wait_ioctl(fd, DRM_IOCTL_SYNCOBJ_TIMELINE_WAIT, &args, timeout_nsec);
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
   (void)addr;
   (void)prot;
   (void)flags;

   /* WDDM 2.7 VidMm BO fast path: MakeResident + D3DKMTLock2 (pageable section CPU map!) */
   if (offset > 0 && ((uint64_t)offset & 4095ULL) == 0ULL) {
      uint64_t h64 = (uint64_t)offset >> 12;
      if (h64 > 0ULL && h64 < FD_WDDM_HANDLE_MAX) {
         fd_wddm_escape_fn fn = NULL;
         void *ctx = NULL;
         int slot = fd_wddm_slot_acquire(fd, &fn, &ctx);
         if (slot >= 0) {
            if (fn == fd_wddm_kmt_escape && ((struct fd_wddm_kmt_ctx *)ctx)->vidmmReady) {
               struct fd_wddm_kmt_ctx *k = (struct fd_wddm_kmt_ctx *)ctx;
               void *mapped = NULL;
               bool is_vidmm = false;
               AcquireSRWLockExclusive(&k->residencyLock);
               struct fd_wddm_vidmm_bo *vb = fd_wddm_vidmm_get(k, (uint32_t)h64, false);
               if (vb && vb->hAlloc) {
                  is_vidmm = true;
                  if (vb->lockPtr) {
                     vb->lockCount++;
                     vb->lastUsedMs = GetTickCount64();
                     mapped = vb->lockPtr;
                  } else if (fd_wddm_vidmm_make_resident_one_locked(k, vb, false)) {
                     A740_D3DKMT_LOCK2 lk;
                     memset(&lk, 0, sizeof(lk));
                     lk.hDevice = k->hDevice;
                     lk.hAllocation = vb->hAlloc;
                     if (NT_SUCCESS(k->pfnLock2(&lk)) && lk.pData != NULL) {
                        vb->lockPtr = lk.pData;
                        vb->lockCount = 1u;
                        vb->lastUsedMs = GetTickCount64();
                        fd_wddm_lock_table_add(lk.pData, fd, (uint32_t)h64, vb->hAlloc);
                        mapped = lk.pData;
                     }
                  }
               }
               ReleaseSRWLockExclusive(&k->residencyLock);
               if (is_vidmm) {
                  fd_wddm_slot_release(slot);
                  return mapped ? mapped : MAP_FAILED;
               }
            }
            fd_wddm_slot_release(slot);
         }
      }
   }

   struct topazgpu_mmap m = { (unsigned long long)offset, length, 0 };
   if (esc(fd, TOPAZGPU_NR_MMAP, &m, sizeof(m)) != 0 || m.addr == 0)
      return MAP_FAILED;
   return (void *)(uintptr_t)m.addr;
}

int
munmap(void *addr, size_t length)
{
   /* WDDM 2.7 VidMm BO fast path: O(1) lookup -> D3DKMTUnlock2 */
   if (addr != NULL) {
      int match_fd = -1;
      uint32_t match_handle = 0u;
      unsigned b = fd_wddm_lock_bucket(addr);
      AcquireSRWLockShared(&g_vidmm_locks_lock);
      for (struct fd_wddm_lock_entry *e = g_vidmm_locks[b]; e; e = e->next) {
         if (e->ptr == addr) {
            match_fd = e->fd;
            match_handle = e->handle;
            break;
         }
      }
      ReleaseSRWLockShared(&g_vidmm_locks_lock);
      if (match_fd >= FD_WDDM_BASE) {
         fd_wddm_escape_fn fn = NULL;
         void *ctx = NULL;
         int slot = fd_wddm_slot_acquire(match_fd, &fn, &ctx);
         if (slot >= 0) {
            bool handled = false;
            if (fn == fd_wddm_kmt_escape) {
               struct fd_wddm_kmt_ctx *k = (struct fd_wddm_kmt_ctx *)ctx;
               AcquireSRWLockExclusive(&k->residencyLock);
               struct fd_wddm_vidmm_bo *vb = fd_wddm_vidmm_get(k, match_handle, false);
               if (vb && vb->hAlloc && vb->lockPtr == addr) {
                  handled = true;
                  vb->lastUsedMs = GetTickCount64();
                  if (vb->lockCount > 1u) {
                     vb->lockCount--;
                  } else {
                     D3DKMT_HANDLE ha = vb->hAlloc;
                     vb->lockPtr = NULL;
                     vb->lockCount = 0u;
                     fd_wddm_lock_table_remove(addr, match_fd, match_handle);
                     A740_D3DKMT_UNLOCK2 ul = { k->hDevice, ha };
                     (void)k->pfnUnlock2(&ul);
                  }
               }
               ReleaseSRWLockExclusive(&k->residencyLock);
            }
            fd_wddm_slot_release(slot);
            if (handled)
               return 0;
         }
      }
   }

   struct topazgpu_mmap m = { 0, length, (unsigned long long)(uintptr_t)addr };
   int open_fds[FD_WDDM_MAX];
   int n = 0;

   AcquireSRWLockShared(&fds_lock);
   for (int i = 0; i < FD_WDDM_MAX; i++) {
      if (!fds[i].closing && fds[i].escape != NULL &&
          InterlockedCompareExchange(&fds[i].refs, 0, 0) > 0)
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

int fd_wddm_cond_timedwait(pthread_cond_t *c, pthread_mutex_t *m, const struct timespec *ts)
{
   DWORD ms = INFINITE;
   if (ts) {
      struct timespec now;
      fd_wddm_clock_gettime(1, &now);
      if (ts->tv_sec < now.tv_sec ||
          (ts->tv_sec == now.tv_sec && ts->tv_nsec <= now.tv_nsec))
         return ETIMEDOUT;
      uint64_t seconds = ts->tv_sec - now.tv_sec;
      if (seconds > UINT32_MAX / 1000) {
         ms = INFINITE - 1;
      } else {
         uint64_t ns = seconds * 1000000000ULL + ts->tv_nsec - now.tv_nsec;
         uint64_t rounded = (ns + 999999) / 1000000;
         ms = rounded >= INFINITE ? INFINITE - 1 : (DWORD)rounded;
      }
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
   static LONGLONG cached_freq;
   LARGE_INTEGER freq, now;
   (void)clk;
   freq.QuadPart = __atomic_load_n(&cached_freq, __ATOMIC_RELAXED);
   if (!freq.QuadPart) {
      QueryPerformanceFrequency(&freq);
      __atomic_store_n(&cached_freq, freq.QuadPart, __ATOMIC_RELAXED);
   }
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
