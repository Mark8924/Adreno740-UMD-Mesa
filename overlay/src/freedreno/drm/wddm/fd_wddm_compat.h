/* Force-included into every Mesa file when freedreno is built for Windows (TopazGpu). */
#ifndef FD_WDDM_COMPAT_H
#define FD_WDDM_COMPAT_H
#include <time.h>
#include <stdio.h>
#include <stdarg.h>
#include <stddef.h>
#include <stdint.h>
#include <pthread.h>
#ifdef __cplusplus
extern "C" {
#endif
int fd_wddm_asprintf(char **out, const char *fmt, ...);
int fd_wddm_vasprintf(char **out, const char *fmt, va_list ap);
char *fd_wddm_strndup(const char *s, size_t n);
int fd_wddm_ftruncate(int fd, long long len);
FILE *fd_wddm_open_memstream(char **ptr, size_t *size);
int fd_wddm_open_kmt(void);
int fd_wddm_ref(int fd);
int fd_wddm_get_luid(int fd, unsigned long *low, long *high);
int fd_wddm_close(int fd);
int fd_wddm_open_shared_handle(int fd, void *hGlobalShare,
                               unsigned *out_bo, unsigned *out_offset,
                               unsigned *out_pitch, unsigned *out_size);
int fd_wddm_get_mem_stats(int fd, unsigned long long *out_bo_bytes,
                          unsigned long long *out_dontneed_bytes,
                          unsigned long long *out_max_bo_bytes);
void fd_wddm_set_scanout_hint(int fd, int enable);
int fd_wddm_dpu_ubwc_ready(int fd);
int fd_wddm_get_bo_ubwc_meta(int fd, uint32_t handle,
                             uint32_t *out_pixel_offset,
                             uint32_t *out_pixel_pitch,
                             uint32_t *out_flag_pitch,
                             uint32_t *out_total_bytes);
void fd_wddm_set_no_vidmm_hint(int enable);
void fd_wddm_wait_scanout_idle(int fd, unsigned bo, unsigned timeout_ms);
/* A successful transport still requires checking out_result. On V1, a
 * poll returns BUSY and a blocking wait gives best-effort retirement. */
int fd_wddm_wait_scanout_idle_v2(int fd, uint32_t handle, uint32_t timeout_ms,
                                 uint32_t flags, uint64_t present_serial,
                                 uint32_t *out_result);
int fd_wddm_has_scanout_v2(int fd);
#define FD_WDDM_SCANOUT_SLOTS 6u
unsigned fd_wddm_wsi_buffer_count(void);
unsigned fd_wddm_scanout_count(void);

enum fd_wddm_event {
   FD_EVT_KICK_FRAME, FD_EVT_KICK_FLUSH, FD_EVT_KICK_WAIT,
   FD_EVT_KICK_BO, FD_EVT_KICK_SHARED, FD_EVT_KICK_LIMIT,
   FD_EVT_KICK_PIPE, FD_EVT_KICK_FD, FD_EVT_MERGE_WGL,
   FD_EVT_COPY_START, FD_EVT_COPY_JOIN, FD_EVT_COPY_SOURCE,
   FD_EVT_COPY_DRAW, FD_EVT_COPY_BUSY, FD_EVT_COPY_GUARD,
   FD_EVT_GM_CLEAR, FD_EVT_GM_RESTORE, FD_EVT_GM_BLEND,
   FD_EVT_GM_DEPTH, FD_EVT_GM_MANY, FD_EVT_GM_SMALL,
   FD_EVT_GM_OTHER, FD_EVT_SYS_BW,
   FD_EVT_KICK_POLL, FD_EVT_KICK_FENCE, FD_EVT_COPY_BARRIER,
   FD_EVT_GM_ZSTORE, FD_EVT_GM_SUBHD,
   FD_EVT_GM_MRT, FD_EVT_GM_NOCOLOR, FD_EVT_GM_FBREAD,
   FD_EVT_GM_STENCIL, FD_EVT_GM_LOGICOP, FD_EVT_GM_MSAA,
   FD_EVT_GM_ZCLEAR, FD_EVT_GM_ZRESTORE, FD_EVT_GM_ZERO,
   FD_EVT_GM_ZSMALL, FD_EVT_SYS_BW_Z, FD_EVT_WAIT_CTX,
   FD_EVT_WAIT_NOCTX, FD_EVT_WAIT_DRM,
   FD_EVT_SYS_CLEAR, FD_EVT_SYS_CLEAR_ZONLY,
   FD_EVT_AT_FENCE_SEEN, FD_EVT_AT_PROCESSED, FD_EVT_AT_PENDING,
   FD_EVT_AT_Z_UBWC, FD_EVT_AT_Z_LRZ, FD_EVT_AT_Z32, FD_EVT_AT_Z24S8,
   FD_EVT_BW_REJ_SCREEN,
   FD_EVT_BW_REJ_MSRT, FD_EVT_BW_REJ_HISTORY, FD_EVT_BW_REJ_OFF,
   FD_EVT_BW_REJ_SUBPASS, FD_EVT_BW_REJ_CBUFS, FD_EVT_BW_REJ_COLOR,
   FD_EVT_BW_REJ_SAMPLES, FD_EVT_BW_REJ_LAYERS, FD_EVT_BW_REJ_RESOLVE,
   FD_EVT_BW_REJ_MASK, FD_EVT_BW_REJ_REASON, FD_EVT_BW_REJ_ZCLEAR,
   FD_EVT_BW_REJ_ZSTATE, FD_EVT_BW_REJ_LOW_COST, FD_EVT_BW_REJ_HIGH_COST,
   FD_EVT_BW_REJ_YUV, FD_EVT_BW_REJ_ZBUF, FD_EVT_BW_REJ_DRAWS,
   FD_EVT_BW_REJ_MATCHES, FD_EVT_BW_REJ_AREA, FD_EVT_BW_REJ_PEAK,
   FD_EVT_BW_REJ_CPP, FD_EVT_BW_REJ_ZCPP, FD_EVT_BW_REJ_ASPECT,
   FD_EVT_BW_REJ_HALF, FD_EVT_BW_REJ_OPS, FD_EVT_BW_REJ_DISCOUNT,
   FD_EVT_BW_REJ_BYTES, FD_EVT_CLEAR_REJ_FAST, FD_EVT_CLEAR_REJ_MASK,
   FD_EVT_CLEAR_REJ_FB, FD_EVT_CLEAR_REJ_FORMAT, FD_EVT_CLEAR_REJ_PARTIAL,
   FD_EVT_Z32_UBWC_ALLOC, FD_EVT_Z32_DEMOTE, FD_EVT_Z32_COPY_NATIVE,
   FD_EVT_Z32_LRZ_ALLOC, FD_EVT_LRZ_DRAW_VALID, FD_EVT_LRZ_DRAW_WRITE,
   FD_EVT_LRZ_INVAL_COPY,
   FD_EVT_COUNT
};
void fd_wddm_count(enum fd_wddm_event event);
int fd_wddm_trace_enabled(void);
void fd_wddm_autotune(uint32_t fence, unsigned processed, unsigned pending);

/* Optional per-process timings, shared by the two presentation paths. */
enum fd_wddm_stage {
   FD_WDDM_QUEUE_FULL, FD_WDDM_PRODUCER, FD_WDDM_PRESENT, FD_WDDM_TEARING,
   FD_WDDM_TELEMETRY, FD_WDDM_FLUSH, FD_WDDM_GMEM, FD_WDDM_SYSMEM,
   FD_WDDM_NONDRAW, FD_WDDM_UBWC, FD_WDDM_SCANOUT,
   FD_WDDM_GLTHREAD, FD_WDDM_CLIENT, FD_WDDM_ACQUIRE, FD_WDDM_SUBMIT,
   FD_WDDM_RETRY, FD_WDDM_UNCHANGED, FD_WDDM_SHADOW, FD_WDDM_INVALIDATE,
   FD_WDDM_BUFFER_BLIT, FD_WDDM_TEXTURE_BLIT, FD_WDDM_SNAPSHOT,
   FD_WDDM_BUFFER_WAIT, FD_WDDM_STAGE_COUNT
};
int64_t fd_wddm_trace_begin(void);
void fd_wddm_trace_end(enum fd_wddm_stage stage, int64_t start);
#ifdef __cplusplus
}
#endif
#define asprintf fd_wddm_asprintf
#define vasprintf fd_wddm_vasprintf
#define strndup fd_wddm_strndup
#define ftruncate fd_wddm_ftruncate
#define open_memstream fd_wddm_open_memstream
#if !defined(__MINGW32__) && !defined(_PID_T_DEFINED)
#define _PID_T_DEFINED
typedef int pid_t;
#endif
#ifndef O_SYNC
#define O_SYNC 0
#endif
#define _SC_NPROCESSORS_ONLN 84
#ifdef __cplusplus
extern "C" {
#endif
long fd_wddm_sysconf(int name);
#ifdef __cplusplus
}
#endif
#define sysconf fd_wddm_sysconf
#define strtok_r strtok_s
#ifndef O_CLOEXEC
#define O_CLOEXEC 0
#endif
#ifndef PATH_MAX
#define PATH_MAX 260
#endif
#ifndef CLOCK_MONOTONIC
#define CLOCK_MONOTONIC 1
#define CLOCK_REALTIME 0
#endif
#ifdef __cplusplus
extern "C" {
#endif
int fd_wddm_clock_gettime(int clk, struct timespec *ts);
#ifdef __cplusplus
}
#endif
#undef clock_gettime
#define clock_gettime(c, t) fd_wddm_clock_gettime(c, t)
#include <stdlib.h>
static inline long long fd_wddm_getline(char **lineptr, size_t *n, FILE *stream) {
    if (!lineptr || !n || !stream) return -1;
    if (!*lineptr || *n == 0) { *n = 256; *lineptr = (char *)malloc(*n); if (!*lineptr) return -1; }
    size_t pos = 0;
    int c;
    while ((c = fgetc(stream)) != EOF) {
        if (pos + 2 > *n) {
            size_t nn = (*n) * 2;
            char *nb = (char *)realloc(*lineptr, nn);
            if (!nb) return -1;
            *lineptr = nb; *n = nn;
        }
        (*lineptr)[pos++] = (char)c;
        if (c == '\n') break;
    }
    if (pos == 0) return -1;
    (*lineptr)[pos] = '\0';
    return (long long)pos;
}
#define getline fd_wddm_getline
static inline int getpagesize(void) { return 4096; }
#ifndef _SC_PAGESIZE
#define _SC_PAGESIZE 30
#endif
#ifndef _SC_PAGE_SIZE
#define _SC_PAGE_SIZE _SC_PAGESIZE
#endif
#endif
