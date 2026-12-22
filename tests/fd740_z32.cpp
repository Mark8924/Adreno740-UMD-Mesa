// test_fd740_z32.py inserts the driver functions into this fixture.
#include <assert.h>
#include <stdint.h>
#define FD_WDDM 1
#define PIPE_RESOURCE_FLAG_DRV_PRIV (1 << 13)
#define FD_DBG(x) debug_##x
#define DEBUG_GET_ONCE_BOOL_OPTION(id, name, def) \
   static bool id = def; static bool debug_get_option_##id() { return id; }
enum chip { A6XX = 6, A7XX, A8XX };
enum pipe_format { PIPE_FORMAT_Z32_FLOAT, PIPE_FORMAT_Z32_FLOAT_S8X24_UINT,
   PIPE_FORMAT_Z32_UNORM, PIPE_FORMAT_R32_UINT, PIPE_FORMAT_R32_FLOAT,
   PIPE_FORMAT_Z16_UNORM, PIPE_FORMAT_R8_UNORM, PIPE_FORMAT_Z24X8_UNORM,
   PIPE_FORMAT_X24S8_UINT, PIPE_FORMAT_Z24_UNORM_S8_UINT, PIPE_FORMAT_NV12,
   PIPE_FORMAT_R8_G8B8_420_UNORM };
enum fd_layout_type { FD_LAYOUT_LINEAR, FD_LAYOUT_TILED, FD_LAYOUT_UBWC };
enum fd6_format_status { FORMAT_OK, DEMOTE_TO_TILED, DEMOTE_TO_LINEAR };
enum fd_buffer_mask { FD_BUFFER_DEPTH = 1 };
enum { TILE6_LINEAR, PIPE_TEXTURE_2D, PIPE_USAGE_STAGING, PIPE_MASK_Z, PIPE_MASK_R };
enum { PIPE_BIND_SHARED = 1, PIPE_BIND_SCANOUT = 2, PIPE_BIND_DISPLAY_TARGET = 4,
       PIPE_BIND_LINEAR = 8, PIPE_BIND_USE_FRONT_RENDERING = 16,
       PIPE_RESOURCE_FLAG_MAP_PERSISTENT = 1 };
// events
static unsigned events[FD_EVT_COUNT];
static void fd_wddm_count(fd_wddm_event e) { ++events[e]; }
struct fd_dev_info {
   struct {
      bool broken_ds_ubwc_quirk, is_a702, has_z24uint_s8uint;
      bool ubwc_unorm_snorm_int_compatible, has_8bpp_ubwc;
   } props;
};
struct pipe_screen { unsigned gpu_id, gen; fd_dev_info *info; };
struct fd_screen : pipe_screen {};
static fd_screen *fd_screen(struct pipe_screen *s) { return static_cast<struct fd_screen *>(s); }
struct pipe_resource {
   struct pipe_screen *screen;
   pipe_format format;
   unsigned flags, bind, usage, target, array_size, last_level, nr_samples, nr_storage_samples;
   unsigned width0, height0;
};
struct fdl_image_params { bool ubwc; unsigned tile_mode, size = 4096, plane = 0; };
struct fd_resource {
   struct { pipe_resource b; bool is_shared; } b;
   fdl_image_params layout;
   bool lrz, lrz_valid;
   unsigned lrz_direction;
   struct { unsigned lrz_fc_size; bool covered; } lrz_layout;
};
static fd_resource image;
static bool debug_NOLRZ, debug_NOLRZFC;
#define fdl6_lrz_fc_fully_covered(l) ((l)->covered)
#define PIPE_MAP_WRITE 2
#define fd_resource(p) reinterpret_cast<struct fd_resource *>(p)
#define fd6_tile_mode(p) 3
#define fd_image_params(p,u,t,n) fdl_image_params{u,t}
#define fdl6_layout_image(l,info,p,e) (*(l) = *(p))
#define util_format_is_yuv(f) false
#define is_r8g8(f) false
#define has_depth(f) (is_z32(f) || (f) == PIPE_FORMAT_Z16_UNORM)
// formats
#define util_format_is_depth_or_stencil(f) ((f) != PIPE_FORMAT_R32_UINT && (f) != PIPE_FORMAT_R32_FLOAT)
#define util_format_is_snorm(f) false
static unsigned fd6_color_format(pipe_format f, unsigned) {
   if (f == PIPE_FORMAT_Z16_UNORM)
      return FMT6_16_UNORM;
   return f == PIPE_FORMAT_R32_UINT ? FMT6_32_UINT : FMT6_32_FLOAT;
}
// ubwc
#define valid_ubwc_format_cast(r,f) false
template <chip> void setup_lrz(fd_resource *r) { r->lrz = true; }
// invalidate
// z32
// validate
// fc
static void mapped(fd_resource *rsc, unsigned usage) {
// map
}
// layout
static pipe_resource *u_transfer_helper_resource_create(struct pipe_screen *, const pipe_resource *p) {
   image = {};
   image.b.b = *p;
   if (p->format == PIPE_FORMAT_Z32_FLOAT_S8X24_UINT)
      image.b.b.format = PIPE_FORMAT_Z32_FLOAT;
   fd6_layout_resource<A7XX>(&image, FD_LAYOUT_UBWC);
   image.b.b.format = p->format;
   return &image.b.b;
}
// create
struct pipe_framebuffer_state {
   struct { pipe_resource *texture; pipe_format format; } zsbuf;
   unsigned width, height, samples;
};
struct fd_batch { pipe_framebuffer_state framebuffer; };
struct fd_context { fd_batch *batch; };
// clear
struct pipe_blit_info {
   struct { pipe_resource *resource; pipe_format format; } src, dst;
   unsigned mask;
   bool sample0_only;
};
static bool a2d;
template <chip> bool handle_rgba_blit(fd_context *, const pipe_blit_info *b) {
   assert(b->mask == PIPE_MASK_R && b->sample0_only);
   assert(b->src.format == PIPE_FORMAT_Z32_FLOAT && b->dst.format == PIPE_FORMAT_Z32_FLOAT);
   assert(fd6_check_valid_format(fd_resource(b->src.resource), b->src.format) == FORMAT_OK);
   assert(fd6_check_valid_format(fd_resource(b->dst.resource), b->dst.format) == FORMAT_OK);
   return a2d;
}
static bool fd_blitter_blit(fd_context *, const pipe_blit_info *b) {
   assert(!a2d && b->mask == PIPE_MASK_Z && b->dst.format == PIPE_FORMAT_Z32_FLOAT);
   return true;
}
template <chip> bool do_rewritten_blit(fd_context *, const pipe_blit_info *b) {
   assert(b->src.format == PIPE_FORMAT_R32_UINT && b->dst.format == PIPE_FORMAT_R32_UINT);
   return true;
}
template <chip CHIP> bool copy(fd_context *ctx, const pipe_blit_info *info) {
   auto blit = *info;
   auto src = fd_resource(info->src.resource), dst = fd_resource(info->dst.resource);
   switch (info->dst.format) {
// depth_copy
   default: return false;
   }
}
static void invalidate(pipe_blit_info info, bool region) {
   if (region) {
      auto dst = info.dst.resource;
// region_hook
   } else {
// blit_hook
   }
}
#define perf_debug_ctx(...) ((void)0)
enum fd_lrz_direction { FD_LRZ_UNKNOWN, LESS, GREATER };
static void direction(fd_resource *rsc, unsigned dir, bool enabled) {
   struct { struct { bool depth_enabled, depth_writemask; } base; bool perf_warn_zdir; }
      state{{enabled, true}, false}, *zsa = &state;
   struct { unsigned direction; } lrz{dir};
// direction
// lock
}

int main() {
   fd_dev_info dev{};
   struct fd_screen screen{{740, 7, &dev}};
   pipe_resource p{&screen, PIPE_FORMAT_Z32_FLOAT, 0, 0, 0, PIPE_TEXTURE_2D, 1, 0, 0, 0, 1920, 1080};
   auto check = [&](pipe_resource t, bool u = false, bool l = false) {
      auto res = fd_wddm_resource_create(&screen, &t);
      assert(res->flags == t.flags && image.layout.ubwc == u && image.lrz == l);
   };
   check(p, true, true);
   assert(!can_do_ubwc(&p)); // handle import and modifier queries remain closed
   image.b.b.flags |= FD_RESOURCE_PLAIN_Z32;
   image.b.is_shared = true;
   assert(!a740_plain_z32(&image));
   image.b.is_shared = false;
   image.lrz = false;
   fd6_layout_resource<A6XX>(&image, FD_LAYOUT_UBWC);
   assert(!image.layout.ubwc && !image.lrz);
   fd6_layout_resource<A7XX>(&image, FD_LAYOUT_TILED);
   assert(!image.layout.ubwc && image.lrz);
   for (int i = 0; i < 4; i++) {
      fd_z32_ubwc = i & 1;
      fd_z32_lrz = i & 2;
      check(p, fd_z32_ubwc, fd_z32_lrz);
   }
   auto t = p; t.nr_samples = t.nr_storage_samples = 1; check(t, true, true);
   t.nr_samples = 2; check(t);
   t = p; t.nr_storage_samples = 4; check(t);
   t = p; t.array_size++; check(t);
   t = p; t.last_level++; check(t);
   t = p; t.target++; check(t);
   t = p; t.usage = PIPE_USAGE_STAGING; check(t);
   t = p; t.flags = PIPE_RESOURCE_FLAG_MAP_PERSISTENT; check(t);
   for (unsigned b = 1; b <= PIPE_BIND_USE_FRONT_RENDERING; b <<= 1) {
      t = p; t.bind = b; check(t);
   }
   for (int f = PIPE_FORMAT_Z32_FLOAT_S8X24_UINT; f <= PIPE_FORMAT_R32_FLOAT; f++) {
      t = p; t.format = pipe_format(f); check(t);
   }
   t = p; t.format = PIPE_FORMAT_Z16_UNORM; check(t, false, true);
   screen.gpu_id = 750; check(p); screen.gpu_id = 740;
   screen.gen = 6; check(p); screen.gen = 7;
   debug_NOLRZ = true; check(p, true, false); debug_NOLRZ = false;
   dev.props.broken_ds_ubwc_quirk = true; check(p, false, true); dev = {};
   check(p, true, true);
   assert(!a740_plain_z32(&image)); // marker stripped before shadow creation
   assert(fd6_check_valid_format(&image, PIPE_FORMAT_R32_UINT) == DEMOTE_TO_TILED);
   fd_batch batch{{{&image.b.b, p.format}, p.width0, p.height0, 1}};
   fd_context ctx{&batch};
   assert(do_lrz_clear(&ctx, FD_BUFFER_DEPTH, 1.0) && do_lrz_clear(&ctx, FD_BUFFER_DEPTH, 0.0));
   assert(!do_lrz_clear(&ctx, FD_BUFFER_DEPTH, 0.25));
   batch.framebuffer.width--;
   assert(!do_lrz_clear(&ctx, FD_BUFFER_DEPTH, 1.0));
   image.lrz_layout = {0, true};
   assert(!lrzfc_enabled<A7XX>(&image));
   image.lrz_layout = {4096, false};
   assert(!lrzfc_enabled<A7XX>(&image));
   image.lrz_layout.covered = true;
   assert(lrzfc_enabled<A7XX>(&image));
   debug_NOLRZFC = true;
   assert(!lrzfc_enabled<A7XX>(&image));
   image.lrz_valid = true;
   mapped(&image, 1);
   assert(image.lrz_valid);
   mapped(&image, PIPE_MAP_WRITE);
   assert(!image.lrz_valid && !events[FD_EVT_LRZ_INVAL_COPY]);
   image.lrz_valid = true;
   direction(&image, LESS, true);
   direction(&image, FD_LRZ_UNKNOWN, false);
   assert(image.lrz_valid && image.lrz_direction == LESS);
   direction(&image, GREATER, true);
   assert(!image.lrz_valid);
   auto dst = image;
   pipe_blit_info b{{&image.b.b, p.format}, {&dst.b.b, p.format}, PIPE_MASK_Z, false};
   for (unsigned i = 0; i < 4; i++) {
      image.layout.ubwc = i & 1;
      dst.layout.ubwc = i & 2;
      image.lrz_valid = dst.lrz_valid = true;
      invalidate(b, i & 1);
      invalidate(b, i & 1);
      assert(image.lrz_valid && !dst.lrz_valid && events[FD_EVT_LRZ_INVAL_COPY] == i + 1);
      a2d = true; assert(copy<A7XX>(&ctx, &b));
      a2d = false; assert(copy<A7XX>(&ctx, &b));
      assert(events[FD_EVT_Z32_COPY_NATIVE] == i);
   }
   return 0;
}
