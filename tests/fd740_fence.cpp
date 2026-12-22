// Host packet recorder. test_fd740_bandwidth.py inserts the applied Mesa code.
#include <cassert>
#include <cstdint>
#include <vector>

struct list_head { list_head *next, *prev; };
struct fd_bo { uint64_t iova; };
// autotune layout
enum chip { A6XX, A7XX };
enum { FD_CACHE_CLEAN, FD_ZPASS_DONE, FD_CCU_CLEAN_DEPTH };
enum { CP_EVENT_WRITE7 = 0x46, CACHE_FLUSH_TS = 4, ZPASS_DONE = 0x15,
       EV_WRITE_USER_32B = 0, EV_DST_RAM = 0 };
struct fd_cs {
   fd_bo *bo;
   unsigned attachments = 0;
   std::vector<uint32_t> words;
   void attach_bo(fd_bo *b) { assert(bo == b); attachments++; }
};
struct event7 {
   unsigned event;
   bool write_sample_count = false, sample_count_end_offset = false;
   bool write_accum_sample_count_diff = false;
   unsigned write_src = 0, write_dst = 0;
   bool write_enabled = false;
};
#define CP_EVENT_WRITE7_0(...) event7{__VA_ARGS__}
static uint64_t EV_DST_RAM_CP_EVENT_WRITE7_1(fd_bo *bo, uint32_t offset) {
   return bo->iova + offset;
}
struct fd_pkt7 {
   fd_cs &cs;
   fd_pkt7(fd_cs &cs, unsigned opcode, unsigned length) : cs(cs) {
      assert(opcode == CP_EVENT_WRITE7 && (length == 3 || length == 4));
      cs.words.push_back(0x70460000 | (length == 3 ? 0x8003 : 4));
   }
   fd_pkt7 &add(uint32_t v) { cs.words.push_back(v); return *this; }
   fd_pkt7 &add(uint64_t v) { return add(uint32_t(v)).add(uint32_t(v >> 32)); }
   fd_pkt7 &add(event7 e) {
      return add(e.event | (e.write_sample_count << 12) | (e.sample_count_end_offset << 13) |
                 (e.write_accum_sample_count_diff << 14) | (e.write_src << 20) |
                 (e.write_dst << 24) | (e.write_enabled << 27));
   }
};

template <chip CHIP>
void __event_write(fd_cs &cs, unsigned event, unsigned src, unsigned dst,
                   uint32_t val, fd_bo *bo, uint32_t offset) {
   assert(CHIP == A6XX && event == FD_CACHE_CLEAN);
   assert(src == EV_WRITE_USER_32B && dst == EV_DST_RAM && bo == cs.bo);
   cs.words = {offset, val};
}
// fence helper

struct device_info { struct { bool has_event_write_sample_count; } props; };
struct fd_screen { device_info *info; };
struct fd_context { fd_screen *screen; fd_autotune autotune; };
struct fd_batch {
   fd_context *ctx;
   fd_batch_result *autotune_result;
   bool has_zpass_query;
   unsigned barrier;
};
struct fd_pkt4 {
   fd_cs &cs;
   fd_pkt4(fd_cs &cs, unsigned) : cs(cs) {}
   void add(bool copy) { assert(copy); }
   void add(uint64_t base) { cs.words.push_back(uint32_t(base - cs.bo->iova)); }
};
#define A6XX_RB_SAMPLE_COUNTER_CNTL(...) true
#define A6XX_RB_SAMPLE_COUNTER_BASE(...) EV_DST_RAM_CP_EVENT_WRITE7_1(__VA_ARGS__)
#define with_crb(cs,n) if (fd_pkt4 crb(cs,n); true)
template <chip> void fd6_event_write(fd_context *, fd_cs &cs, unsigned event) {
   cs.words.push_back(event);
}
template <chip> void fd6_emit_flushes(fd_context *, fd_cs &, unsigned) {}
// common emitters

int main() {
   fd_bo bo{0x1234fffff800ULL};
   fd_cs cs{&bo, 0, {}};
   constexpr uint32_t seq = 0xfedcba98;
   fd6_fence_write<A6XX>(cs, seq, &bo, 0x840);
   assert((cs.words == std::vector<uint32_t>{0x840, seq}));
   cs.words.clear();
   fd6_fence_write<A7XX>(cs, seq, &bo, 0x840);
   assert((cs.words == std::vector<uint32_t>{0x70460004, 0x08000004, 0x40, 0x1235, seq}));

   device_info info{{true}};
   fd_screen screen{&info};
   fd_context ctx{&screen, {}};
   fd_autotune_results gpu{};
   ctx.autotune.results_mem = &bo;
   ctx.autotune.results = &gpu;
   fd_batch_result result{};
   result.idx = 126;
   result.fence = seq;
   for (bool query : {false, true}) {
      fd_batch batch{&ctx, &result, query, 0};
      fd_cs stream{&bo, 0, {}};
      emit_common_init<A7XX>(stream, &batch);
      assert(stream.attachments == 1 && stream.words.size() == (query ? 8 : 4));
      emit_common_fini<A7XX>(stream, &batch);
      // Slot 126 starts at BO + 16 + 126 * 32. End offset is relative to start.
      std::vector<uint32_t> expected{0x70468003, 0x1015, 0x7d0, 0x1235};
      if (query)
         expected.insert(expected.end(), {0x70468003, 0x7015, 0x7d0, 0x1235,
                                          0x70468003, 0x1015, 0x7e0, 0x1235});
      expected.insert(expected.end(), {0x70468003, 0x7015, 0x7d0, 0x1235,
                                       0x70460004, 0x08000004, 0xfffff800, 0x1234, seq});
      assert(stream.attachments == 2 && stream.words == expected);
   }

   // Without event-based sample counts record register offsets and event IDs.
   info.props.has_event_write_sample_count = false;
   fd_batch batch{&ctx, &result, false, 0};
   fd_cs legacy{&bo, 0, {}};
   emit_common_init<A7XX>(legacy, &batch);
   emit_common_fini<A7XX>(legacy, &batch);
   assert(legacy.attachments == 2);
   assert((legacy.words == std::vector<uint32_t>{
      0xfd0, FD_ZPASS_DONE, FD_CCU_CLEAN_DEPTH, 0xfe0, FD_ZPASS_DONE,
      0x70460004, 0x08000004, 0xfffff800, 0x1234, seq}));
}
