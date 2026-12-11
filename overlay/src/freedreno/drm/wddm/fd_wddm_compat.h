/* Force-included into every Mesa file when freedreno is built for Windows (TopazGpu). */
#ifndef FD_WDDM_COMPAT_H
#define FD_WDDM_COMPAT_H
#include <time.h>
#include <stdio.h>
#include <stdarg.h>
#include <stddef.h>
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
int fd_wddm_close(int fd);
int fd_wddm_open_shared_handle(int fd, void *hGlobalShare,
                               unsigned *out_bo, unsigned *out_offset,
                               unsigned *out_pitch, unsigned *out_size);
int fd_wddm_get_mem_stats(int fd, unsigned long long *out_bo_bytes,
                          unsigned long long *out_dontneed_bytes,
                          unsigned long long *out_max_bo_bytes);
void fd_wddm_set_scanout_hint(int fd, int enable);
void fd_wddm_wait_scanout_idle(int fd, unsigned bo, unsigned timeout_ms);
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
