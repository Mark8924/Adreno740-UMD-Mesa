#!/usr/bin/env python3
"""Replay delayed vertex reads and check the applied WDDM copy arithmetic."""
import argparse
import os
from pathlib import Path
import subprocess
import tempfile


def section(text, first, after):
    start = text.index(first)
    return text[start:text.index(after, start)]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mesa", type=Path)
    gallium = parser.parse_args().mesa / "src/gallium"
    fd = gallium / "drivers/freedreno"
    resource = (fd / "freedreno_resource.c").read_text()
    draw = (fd / "freedreno_draw.c").read_text()
    header = (fd / "freedreno_resource.h").read_text()
    blit = (fd / "a6xx/fd6_blitter.cc").read_text()
    query = (fd / "freedreno_query_acc.c").read_text()
    tc = (gallium / "auxiliary/util/u_threaded_context.c").read_text()
    assert draw.index("snapshot_stream(ctx,") < draw.index("batch_draw_tracking(batch, info, indirect)")
    assert draw.index("ctx->draw_vbos(") < draw.index("restore_stream(ctx,") < draw.index("fd_batch_check_size(batch)")
    source = HARNESS.replace("// private", section(header, "static inline bool\nfd_cpu_buffer(", "#endif"))
    source = source.replace("// discard", section(resource, "         bool shadow = needs_flush;", "         if (shadow &&"))
    source = source.replace("// update", section(resource, "static void\nfd_buffer_subdata(", "#endif"))
    source = source.replace("// clear", section(blit, "   util_range_add(prsc, &rsc->valid_buffer_range,", "#endif"))
    source = source.replace("// epilogue", section(query, "   util_range_add(&dst->b.b, &dst->valid_buffer_range,", "#endif"))
    source = source.replace("// result", section(tc, "   /* TC infers unsynchronized maps", "#endif"))
    source = source.replace("// draw", section(draw, "static bool\nstream_last_vertex(", "#endif"))
    source = source.replace("// tc", section(tc, "   unsigned inline_limit =", "   /* Unsychronized and big"))
    source = source.replace("// copy", section(blit, "   unsigned cpp = 1;\n#ifdef FD_WDDM", "      with_ncrb (cs, 15)"))
    source = source.replace("// orphan", section(resource, "static void\ninvalidate_resource(", "static bool\nvalid_range("))
    with tempfile.TemporaryDirectory() as tmp:
        exe = Path(tmp) / "stream"
        subprocess.run([os.environ.get("CXX", "c++"), "-std=c++17", "-O1", "-Wall", "-Wextra",
                        "-Werror", "-fsanitize=address,undefined", "-fno-sanitize-recover=all",
                        "-x", "c++", "-", "-o", exe], input=source, text=True, check=True)
        subprocess.run([exe], check=True)


HARNESS = r"""
#include <algorithm>
#include <cassert>
#include <cstdint>
#include <cstring>
#include <vector>
#define FD_WDDM 1
#define assert_dt
#define in_dt
#define MAX2 std::max
#define MIN2 std::min
#define list_is_empty(p) (!*(p))
#define util_format_get_blocksize(f) (f)
enum { PIPE_BUFFER, PIPE_USAGE_STREAM, PIPE_BIND_VERTEX_BUFFER, PIPE_BIND_INDEX_BUFFER,
       PIPE_BIND_SCANOUT = 8, FD_BO_SHARED = 1, FD_BO_NOMAP = 2, FD_DIRTY_VTXBUF = 4,
       PIPE_MAP_DONTBLOCK = 4, PIPE_MAP_DIRECTLY = 8, PIPE_MAP_PERSISTENT = 16,
       PIPE_MAP_WRITE = 1, PIPE_MAP_DISCARD_RANGE = 2, TC_MAX_SUBDATA_BYTES = 320 };
struct pipe_context { void *stream_uploader; };
struct pipe_resource { unsigned target, usage, bind, flags, width0; void *next; };
struct bo { unsigned handle, alloc_flags; uint8_t *map; };
struct tracking { bool write_batch, pending; };
struct range { unsigned start, end; };
struct fd_resource {
   struct { pipe_resource b; bool is_shared; } b;
   struct bo *bo;
   tracking *track;
   bool valid, gpu_written, snapshot_stream;
   unsigned dirty;
   range valid_buffer_range;
   struct { unsigned tile_mode; struct { unsigned offset; } slices[1]; } layout;
};
struct pipe_vertex_element { unsigned vertex_buffer_index, instance_divisor, src_stride, src_offset, src_format; };
struct fd_vertex_stateobj { unsigned num_elements; pipe_vertex_element pipe[2]; };
struct pipe_vertex_buffer { struct { pipe_resource *resource; } buffer; unsigned buffer_offset; bool is_user_buffer; };
struct pipe_draw_info { unsigned index_size; bool primitive_restart; struct { pipe_resource *resource; } index; };
struct pipe_draw_start_count_bias { unsigned start, count; int index_bias; };
struct fd_batch { int in_fence_fd; bool barrier, fence; };
struct fd_context {
   pipe_context base;
   struct { fd_vertex_stateobj *vtx; struct { unsigned enabled_mask; pipe_vertex_buffer vb[1]; } vertexbuf; } vtx;
   struct { unsigned num_targets; } streamout;
   int in_fence_fd;
   unsigned dirty_resource, dirty;
   bool tc, in_shadow, cond_query, batch_nondraw, acc_active_queries, hw_active_queries;
};
#define fd_resource(p) reinterpret_cast<struct fd_resource *>(p)
#define fd_context_dirty(ctx,bit) ((ctx)->dirty |= bit)
#define fd_wddm_trace_begin() 1
#define fd_wddm_trace_end(stage,start) ((void)(start))
static bool enabled = true, compare = true, oom;
#define fd_stream_snapshots_enabled() enabled
#define debug_get_option_tc_stream_snapshots() enabled
#define debug_get_option_fd_wide_blit() enabled
#define debug_get_option_fd_stream_compare() compare
// private
static unsigned shadows, writes, refs, renames, rebinds;
static bool submitted;
static bool pending(fd_resource *r, bool write) { assert(write); return r->track->pending; }
static unsigned translate_usage(unsigned u) { return u; }
static bool resource_busy(fd_resource *, unsigned) { return submitted; }
static unsigned fd_bo_size(bo *) { return 1u << 24; }
static void realloc_bo(fd_resource *, unsigned) { renames++; }
static void rebind_resource(fd_resource *) { rebinds++; }
static void util_range_set_empty(range *r) { *r = {~0u, 0}; }
// orphan
static void u_default_buffer_subdata(pipe_context *p, pipe_resource *prsc, unsigned,
                                     unsigned off, unsigned size, const void *data) {
   auto ctx = reinterpret_cast<fd_context *>(p);
   auto rsc = fd_resource(prsc);
   unsigned usage = PIPE_MAP_WRITE | PIPE_MAP_DISCARD_RANGE;
   bool needs_flush = rsc->track->pending;
   if (needs_flush || submitted) {
      struct { int width; } b = {int(size)}, *box = &b;
      // discard
      assert(shadow && !ctx->tc);
      shadows++;
      rsc->track->pending = submitted = false;
   }
   assert(off <= prsc->width0 && size <= prsc->width0 - off);
   memcpy(rsc->bo->map + off, data, size);
   writes++;
}
// update
struct slice { pipe_resource r; std::vector<uint8_t> bytes; unsigned refs; };
static void u_upload_alloc_ref(void *, unsigned, unsigned size, unsigned alignment,
                               unsigned *off, pipe_resource **out, void **map) {
   if (oom) return;
   auto s = new slice{};
   s->bytes.resize(size + alignment);
   s->refs = 1;
   ++refs;
   *map = s->bytes.data() + alignment;
   *off = alignment;
   *out = &s->r;
}
static void u_upload_unmap(void *) {}
static void pipe_resource_reference(pipe_resource **r, std::nullptr_t) {
   auto s = reinterpret_cast<slice *>(*r);
   assert(s->refs && refs);
   if (!--s->refs) delete s;
   --refs;
   *r = nullptr;
}
// draw
#define threaded_resource(p) fd_resource(p)
#define util_range_add(r, a, x, y) ((void)(r), *(a) = range{x, y})
static void test_ranges(fd_resource *rsc) {
   auto dst = rsc;
   auto prsc = &rsc->b.b;
   auto resource = prsc;
   unsigned offset = 12, size = 131;
   // clear
   assert(rsc->valid_buffer_range.start == 12 && rsc->valid_buffer_range.end == 143);
   enum { PIPE_QUERY_TYPE_I64 = 2 };
   for (unsigned result_type = 0; result_type < 4; ++result_type) {
      unsigned end = offset + (result_type >= 2 ? 8 : 4);
      // epilogue
      assert(dst->valid_buffer_range.start == offset && dst->valid_buffer_range.end == end);
      dst->valid_buffer_range = {};
      // result
      assert(dst->valid_buffer_range.start == offset && dst->valid_buffer_range.end == end);
   }
}
static unsigned limit(pipe_resource *resource, unsigned size, unsigned usage, bool shared) {
   struct { bool is_shared; } t = {shared}, *tres = &t;
   struct { struct { uint64_t slots[1536]; } batch_slots[1]; } *tc = nullptr;
   // tc
   return inline_limit;
}
enum pipe_format { PIPE_FORMAT_R32G32B32A32_UINT, PIPE_FORMAT_R8_UNORM };
enum a6xx_format { FMT6_32_32_32_32_UINT, FMT6_8_UNORM };
enum { A7XX, CHIP = A7XX };
#define with_ncrb(cs, n)
constexpr int ncrb = 0;
template<int> static void emit_blit_setup(int, pipe_format) {}
#define align(v,a) (((v) + (a) - 1) & ~((a) - 1))
static unsigned copies(fd_resource *src, fd_resource *dst, unsigned x, unsigned y, unsigned width) {
   struct Box { unsigned x, width; } a = {x,width}, b = {y,width}, *sbox = &a, *dbox = &b;
   unsigned sshift, dshift, n = 0, total = 0;
   // copy
      assert((fmt == FMT6_32_32_32_32_UINT) == (cpp == 16));
      assert(soff + sshift * cpp == x + total && doff + dshift * cpp == y + total);
      assert(w && w + sshift <= 0x4000 && w + dshift <= 0x4000 && !(p & 63));
      assert((cpp == 16 ? !p : p >= w) && w * cpp == bytes);
      total += w * cpp;
      ++n;
   }
   assert(total == width);
   return n;
}
int main() {
   std::vector<uint8_t> backing(256 * 1024), gold = backing, data(4080);
   uint32_t indices[600];
   for (unsigned i=0; i<600; ++i) indices[i] = i % 340;
   bo a = {1, 0, backing.data()}, b = {2, 0, reinterpret_cast<uint8_t *>(indices)};
   tracking ta = {}, tb = {};
   fd_resource v = {}, e = {};
   test_ranges(&v);
   v.valid_buffer_range = {};
   auto &pr = v.b.b;
   pr = {PIPE_BUFFER, PIPE_USAGE_STREAM, PIPE_BIND_VERTEX_BUFFER, 0, unsigned(backing.size()), nullptr};
   e.b.b = {PIPE_BUFFER, 0, PIPE_BIND_INDEX_BUFFER, 0, sizeof(indices), nullptr};
   v.bo = &a; e.bo = &b; v.track = &ta; e.track = &tb;
   v.valid_buffer_range.end = pr.width0; e.valid_buffer_range.end = sizeof(indices);
   v.valid = e.valid = true; v.dirty = FD_DIRTY_VTXBUF;
   fd_vertex_stateobj state = {1, {{0, 0, 12, 0, 12}}};
   fd_context c = {};
   c.in_fence_fd = -1;
   c.vtx.vtx = &state; c.vtx.vertexbuf.enabled_mask = 1;
   auto &vb = c.vtx.vertexbuf.vb[0];
   vb.buffer.resource = &pr;
   fd_batch batch = {-1, false, false};
   pipe_draw_info info = {4, false, {&e.b.b}};
   pipe_draw_start_count_bias draw = {0, 600, 0};
   pipe_vertex_buffer saved;
   auto snapshot = [&] { return snapshot_stream(&c, &batch, &info, &draw, &saved); };
   assert(!snapshot());
   ta.pending = true;
   fd_buffer_subdata(&c.base, &pr, 0, 0, data.size(), data.data());
   assert(!writes && !shadows && !v.snapshot_stream);
   for (unsigned mode = 0; mode < 3; ++mode) {
      c.tc = mode == 2;
      v.snapshot_stream = false;
      compare = mode != 1;
      submitted = mode == 1;
      std::vector<slice *> held;
      std::vector<std::vector<uint8_t>> expected;
      for (unsigned d = 0; d < 256; ++d) {
         unsigned off = (d % 64) * 4096;
         data.back() = (d & 3) + 1;
         data[0] = d / 64 + 1 + 4 * mode; // also change the range read at every wrap
         fd_buffer_subdata(&c.base, &pr, 0, off, data.size(), data.data());
         memcpy(gold.data()+off, data.data(), data.size());
         assert(backing == gold);
         assert(snapshot() && c.dirty_resource == FD_DIRTY_VTXBUF && c.dirty);
         auto s = reinterpret_cast<slice *>(vb.buffer.resource);
         assert(s->bytes.size() == vb.buffer_offset + 4080);
         ++s->refs; ++refs; held.push_back(s);
         expected.emplace_back(gold.begin(), gold.begin()+4080);
         c.dirty_resource = c.dirty = 0;
         restore_stream(&c, &saved);
         assert(vb.buffer.resource == &pr && !vb.buffer_offset && c.dirty_resource && c.dirty);
      }
      // Emulate delayed binning and repeated tile reads after all CPU updates.
      for (int tile=0; tile<3; ++tile)
         for (unsigned i=0; i<held.size(); ++i)
            assert(!memcmp(held[i]->bytes.data()+64, expected[i].data(), 4080));
      for (auto s : held) { auto p = &s->r; pipe_resource_reference(&p, nullptr); }
      assert(!refs && shadows == std::min(mode+1, 2u));
   }
   c.tc = false; v.snapshot_stream = true;
   auto reject = [&] { assert(!snapshot() && !refs && vb.buffer.resource == &pr); };
   for (auto flag : {&v.gpu_written, &e.gpu_written, &ta.write_batch, &tb.write_batch,
                     &v.b.is_shared, &e.b.is_shared, &batch.barrier, &batch.fence,
                     &c.acc_active_queries, &c.hw_active_queries, &c.cond_query,
                     &c.batch_nondraw, &info.primitive_restart, &oom}) {
      *flag = true; reject(); *flag = false;
   }
   enabled = false; reject(); enabled = true;
   c.streamout.num_targets = 1; reject(); c.streamout.num_targets = 0;
   c.in_fence_fd = 0; reject(); c.in_fence_fd = -1;
   batch.in_fence_fd = 0; reject(); batch.in_fence_fd = -1;
   for (unsigned bit : {8u,16u,32u}) { v.dirty |= bit; reject(); v.dirty ^= bit; }
   for (auto obj : {&a,&b}) {
      obj->alloc_flags = FD_BO_SHARED; reject();
      obj->alloc_flags = FD_BO_NOMAP; reject(); obj->alloc_flags = 0;
   }
   pr.flags = 1; reject(); pr.flags = 0;
   draw.index_bias = -1; reject(); draw.index_bias = 0;
   draw.start = UINT32_MAX; reject(); draw.start = 0;
   indices[599] = UINT32_MAX; reject(); indices[599] = 1;
   v.valid_buffer_range.end = 4079; reject(); v.valid_buffer_range.end = pr.width0;
   state.pipe[0].instance_divisor = 1; reject(); state.pipe[0].instance_divisor = 0;
   for (unsigned size : {1u, 2u, 4u}) {
      info.index_size = size;
      draw = {3, 1, 0};
      unsigned ind = 17;
      memcpy(b.map + 3 * size, &ind, size);
      uint32_t last;
      assert(stream_last_vertex(&info, &draw, &last) && last == 17);
   }
   info.index_size = 0; draw = {1, 2, 0};
   for (unsigned off=0; off<128; ++off) {
      vb.buffer_offset = off;
      unsigned n = off % 31 + 1;
      fd_buffer_subdata(&c.base, &pr, 0, off, n, data.data());
      assert(snapshot() && vb.buffer_offset % 64 == off % 64);
      auto s = reinterpret_cast<slice *>(vb.buffer.resource);
      assert(!memcmp(s->bytes.data()+vb.buffer_offset, a.map+off, 36));
      restore_stream(&c, &saved);
   }
   assert(!refs);
   assert(limit(&pr,4080,2,false) >= 4080 && limit(&pr,4080,2,true) == 320);
   assert(limit(&pr,4080,0,false) == 320 && limit(&pr,pr.width0,2,false) == 320);
   assert(copies(&v,&e,0,76800,76800) == 1);
   assert(copies(&v,&v,0,76800,76800) == 5);
   enabled = false;
   assert(copies(&v,&e,0,76800,76800) == 5 && limit(&pr,4080,2,false) == 320);
   enabled = true;
   for (unsigned i=0; i<64; ++i)
      for (unsigned j=0; j<64; ++j)
         for (unsigned n : {1, 63, 64, 65, 4080, 16319, 16320, 16321, 262080, 262144, 1048576})
            copies(&v,&e,i,j,n);
   for (unsigned i=0; i<1000; ++i) {
      ta.pending = i % 3 == 1; submitted = i % 3 == 2;
      v.valid_buffer_range.end = 99;
      invalidate_resource(&v, PIPE_MAP_WRITE);
      if (!(i % 3)) assert(!v.valid_buffer_range.end);
   }
   assert(renames == 666 && rebinds == renames);
}
"""

if __name__ == "__main__":
    main()
