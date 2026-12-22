#!/usr/bin/env python3
"""Exercise applied WDDM stream writes and A6xx upload runs with fake batches."""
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
    parser.add_argument("mesa", type=Path)
    fd = parser.parse_args().mesa / "src/gallium/drivers/freedreno"
    resource = (fd / "freedreno_resource.c").read_text()
    blit = (fd / "a6xx/fd6_blitter.cc").read_text()
    context = (fd / "freedreno_context.c").read_text()
    write = (fd / "freedreno_batch.c").read_text().split("\nfd_batch_resource_write(", 1)[1]
    assert write.index("rsc->gpu_written = true;") < write.index("if (track->write_batch == batch)")
    for name in ("fd_context_switch_from", "fd_context_batch_draw", "fd_context_batch_nondraw"):
        assert "finish_uploads(ctx);" in section(context, "\n" + name + "(", "\n}")
    source = HARNESS.replace("// subdata", section(resource, "static void\nfd_buffer_subdata(", "#endif"))
    source = source.replace("// finish", section(context, "static inline void\nfinish_uploads(", "\n}") + "\n}")
    source = source.replace("// eligible", section(blit, "static bool\ncan_batch_upload(", "#endif"))
    source = source.replace("// select", "#ifdef FD_WDDM\n" + section(
        blit, "   bool upload = can_batch_upload(", "   fd_screen_lock(ctx->screen);"))
    source = source.replace("// flush", "#ifdef FD_WDDM\n" + section(
        blit, "   if (upload && batch->upload_copies", "   fd_batch_reference(&batch, NULL);"))
    with tempfile.TemporaryDirectory() as tmp:
        exe = Path(tmp) / "uploads"
        subprocess.run([os.environ.get("CXX", "c++"), "-std=c++17", "-Wall", "-Wextra",
                        "-Werror", "-O1", "-fsanitize=address,undefined", "-x", "c++", "-", "-o", exe],
                       input=source, text=True, check=True)
        subprocess.run([exe], check=True)


HARNESS = r"""
#include <cassert>
#include <cstdlib>
#include <initializer_list>
#include <cstdint>
#include <cstring>
#define FD_WDDM 1
#define in_dt
#define assert_dt
#define fd_screen_lock(s) ((void)(s))
#define fd_screen_unlock(s) ((void)(s))
#define util_range_add(r, range, x, endpos) ((range)->start = (x), (range)->end = (endpos))
#define list_is_empty(x) (!*(x))
enum { PIPE_BUFFER, PIPE_USAGE_STREAM, PIPE_BIND_VERTEX_BUFFER, PIPE_USAGE_STAGING,
       PIPE_RESOURCE_FLAG_MAP_PERSISTENT = 4 };
enum { FD_EVT_COPY_SOURCE, FD_EVT_COPY_DRAW, FD_EVT_COPY_GUARD, FD_EVT_COPY_BUSY,
       FD_EVT_COPY_START, FD_EVT_COPY_JOIN, FD_EVT_COPY_BARRIER };
static unsigned events[7];
static void fd_wddm_count(unsigned event) { events[event]++; }
enum { FD_BO_SHARED = 1, FD_BO_NOMAP = 2 };
struct pipe_context {};
struct pipe_resource { unsigned target, usage, bind, flags, width0; };
struct pipe_blit_info { struct { struct { int width; } box; } src; struct { struct { int x, width; } box; } dst; };
struct fd_batch { unsigned idx, update_seqno, upload_copies, barrier; bool fence; };
struct tracking { unsigned batch_mask; fd_batch *write_batch; };
struct bo { unsigned handle, alloc_flags; void *map; };
struct fd_resource {
   struct { pipe_resource b; bool is_shared; } b;
   struct bo *bo;
   tracking *track;
   bool valid, gpu_written;
   struct { unsigned start, end; } valid_buffer_range;
};
struct screen { bool reorder; };
struct fd_context {
   struct screen *screen;
   fd_batch *batch, *batch_nondraw;
   int in_fence_fd;
   unsigned update_count;
   bool cond_query, acc_active_queries, hw_active_queries;
};
static bool enabled = true;
#define debug_get_option_fd_stream_compare() enabled
#define debug_get_option_fd_batch_uploads() enabled
#define fd_resource(p) reinterpret_cast<struct fd_resource *>(p)
#define fd_wddm_trace_begin() 1
#define fd_wddm_trace_end(stage, start) ((void)(start))
static unsigned writes, flushes, checks;
static void u_default_buffer_subdata(pipe_context *, pipe_resource *r, unsigned,
                                     unsigned off, unsigned size, const void *data) {
   ++writes;
   if (off <= r->width0 && size <= r->width0 - off)
      memcpy(static_cast<uint8_t *>(fd_resource(r)->bo->map) + off, data, size);
}
// subdata
static fd_context owner;
static fd_batch run;
static void fd_batch_flush(fd_batch *b) {
   assert(b == owner.batch_nondraw);
   owner.batch_nondraw = nullptr;
   ++flushes;
}
static void fd_batch_check_size(fd_batch *b) { assert(b == &run); ++checks; }
static void fd_batch_reference(fd_batch **p, fd_batch *b) { *p = b; }
static fd_batch *fd_context_batch_nondraw(fd_context *ctx) {
   assert(!ctx->batch_nondraw);
   run = {};
   run.idx = 31;
   return ctx->batch_nondraw = &run;
}
static fd_batch *fd_bc_alloc_batch(fd_context *ctx, bool nondraw) {
   assert(nondraw);
   return fd_context_batch_nondraw(ctx);
}
// finish
// eligible
static void copy(fd_context *ctx, fd_resource *src, fd_resource *dst, pipe_blit_info *info) {
   fd_batch *batch;
   // select
   src->track->batch_mask = dst->track->batch_mask = 1u << batch->idx;
   dst->track->write_batch = batch;
   batch->update_seqno = ++ctx->update_count;
   // flush
}

int main() {
   static uint8_t backing[256 * 1024], bytes[4096];
   memset(bytes, 0x5a, sizeof(bytes));
   bo a = {1, 0, backing}, b = {2, 0, nullptr};
   tracking src_track = {}, dst_track = {};
   fd_resource src = {}, dst = {};
   src.bo = &a;
   src.track = &src_track;
   dst.bo = &b;
   dst.track = &dst_track;
   auto &v = src.b.b;
   v = {PIPE_BUFFER, PIPE_USAGE_STREAM, PIPE_BIND_VERTEX_BUFFER, 0, sizeof(backing)};
   src.valid = true;
   src.valid_buffer_range.end = sizeof(backing);
   for (unsigned size : {4080u, 4096u}) {
      writes = 0;
      for (unsigned i = 0; i < 256; ++i)
         fd_buffer_subdata(nullptr, &v, 0, (i % 64) * 4096, size, bytes);
      assert(writes == 64);
   }
   bytes[4095]++;
   fd_buffer_subdata(nullptr, &v, 0, 4096, 4096, bytes);
   assert(writes == 65 && backing[8191] == bytes[4095] && backing[8192] == 0x5a);
   auto fallback = [&](unsigned flags = 0, unsigned offset = 4096) {
      unsigned before = writes;
      fd_buffer_subdata(nullptr, &v, flags, offset, 4096, bytes);
      assert(writes == before + 1);
   };
   fallback(1);
   fallback(0, UINT32_MAX);
   src.gpu_written = true; fallback(); src.gpu_written = false;
   src.b.is_shared = true; fallback(); src.b.is_shared = false;
   a.alloc_flags = FD_BO_SHARED; fallback(); a.alloc_flags = 0;
   v.bind = 0; fallback(); v.bind = PIPE_BIND_VERTEX_BUFFER;
   v.flags = PIPE_RESOURCE_FLAG_MAP_PERSISTENT; fallback(); v.flags = 0;
   src.valid = false; fallback(); src.valid = true;
   src.valid_buffer_range.start = 5000; fallback();
   enabled = false; src.valid_buffer_range.start = 0; fallback(); enabled = true;

   screen s = {true};
   owner.screen = &s;
   owner.in_fence_fd = -1;
   pipe_blit_info info = {{{76800}}, {{4096, 76800}}};
   auto allowed = [&] { return can_batch_upload(&owner, &src, &dst, &info); };
   assert(!allowed());
   v.flags = PIPE_RESOURCE_FLAG_MAP_PERSISTENT;
   b.alloc_flags = FD_BO_SHARED; assert(!allowed()); b.alloc_flags = 0;
   info.src.box.width = 262145; assert(!allowed()); info.src.box.width = 76800;
   owner.batch = &run; assert(!allowed()); owner.batch = nullptr;
   owner.in_fence_fd = 0; assert(!allowed()); owner.in_fence_fd = -1;
   dst_track.batch_mask = 1; assert(!allowed()); dst_track.batch_mask = 0;
   for (unsigned i = 0; i < 8; ++i) copy(&owner, &src, &dst, &info);
   assert(dst.valid_buffer_range.start == 4096 && dst.valid_buffer_range.end == 80896);
   assert(!flushes && checks == 8 && run.upload_copies == 8);
   run.fence = true; assert(!allowed()); run.fence = false;
   owner.update_count++; assert(!allowed()); owner.update_count--;
   run.barrier = 1; assert(!allowed()); run.barrier = 0;
   owner.acc_active_queries = true; assert(!allowed()); owner.acc_active_queries = false;
   dst_track.batch_mask |= 1; assert(!allowed()); dst_track.batch_mask ^= 1;
   src_track.write_batch = &run; assert(!allowed()); src_track.write_batch = nullptr;
   enabled = false; assert(!allowed()); enabled = true;
   b.handle = a.handle; assert(!allowed()); b.handle = 2;
   finish_uploads(&owner);
   assert(flushes == 1 && !owner.batch_nondraw);
   src_track = dst_track = {};
   for (unsigned i = 0; i < 16; ++i) copy(&owner, &src, &dst, &info);
   assert(flushes == 2 && !owner.batch_nondraw);
   // A nonpersistent orphan takes the immediate blit path.
   v.flags = 0;
   src_track = dst_track = {};
   dst.valid_buffer_range = {};
   info.dst.box.x = 23;
   copy(&owner, &src, &dst, &info);
   assert(flushes == 3 && !owner.batch_nondraw && !run.upload_copies);
   assert(dst.valid_buffer_range.start == 23 && dst.valid_buffer_range.end == 76823);

   // fd_alloc_staging uses private, nonpersistent PIPE_USAGE_STAGING.
   // Distinct heap allocations both have dummy handle zero.
   src_track = dst_track = {};
   v.usage = PIPE_USAGE_STAGING;
   a.handle = b.handle = 0;
   assert(allowed());
   dst.bo = &a; assert(!allowed()); dst.bo = &b;
   unsigned joins = events[FD_EVT_COPY_JOIN];
   copy(&owner, &src, &dst, &info);
   tracking fresh_src = {}, fresh_dst = {};
   fd_resource src2 = src, dst2 = dst;
   bo c = {}, d = {};
   src2.bo = &c; dst2.bo = &d;
   src2.track = &fresh_src; dst2.track = &fresh_dst;
   copy(&owner, &src2, &dst2, &info);
   copy(&owner, &src2, &dst, &info);
   copy(&owner, &src, &dst2, &info);
   assert(run.upload_copies == 4 && events[FD_EVT_COPY_JOIN] == joins + 3);
   assert(!can_batch_upload(&owner, &src, &src2, &info)); // WAR
   dst2.b.b.usage = PIPE_USAGE_STAGING;
   assert(!can_batch_upload(&owner, &dst2, &dst, &info)); // RAW
   fresh_dst.batch_mask |= 1;
   assert(!can_batch_upload(&owner, &src, &dst2, &info));
   v.flags = 2; assert(!allowed()); v.flags = 0;
   finish_uploads(&owner);
   assert(flushes == 4 && !owner.batch_nondraw);
}
"""

if __name__ == "__main__":
    main()
