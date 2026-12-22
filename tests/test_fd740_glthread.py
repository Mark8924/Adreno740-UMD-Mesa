#!/usr/bin/env python3
"""Exercise the applied GLThread marshaller with delayed worker dispatch."""
import argparse
import os
from pathlib import Path
import subprocess
import tempfile


def section(s, first, end):
    start = s.index(first)
    return s[start:s.index(end, start)]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mesa", type=Path)
    path = parser.parse_args().mesa / "src/mesa/main"
    gl = (path / "glthread.c").read_text()
    buf = (path / "glthread_bufferobj.c").read_text()
    header = (path / "glthread.h").read_text()
    marshal = (path / "glthread_marshal.h").read_text()
    source = STUBS.replace("// batch", section(header, "struct glthread_batch\n", "struct glthread_client_attrib"))
    source = source.replace("// alloc", section(marshal, "static inline void *\n_mesa_glthread_allocate_command(",
                                               "static inline GLenum\n_mesa_decode_index_type("))
    source += section(buf, "struct marshal_cmd_BufferSubData\n", "uint32_t\n_mesa_unmarshal_NamedBufferSubData(")
    source += section(buf, "static void *\nreserve_subdata(", "#endif")
    source += section(buf, "static void\n_mesa_marshal_BufferSubData_merged(", "void GLAPIENTRY\n_mesa_marshal_BufferSubData(")
    source += TEST.replace("// finalize", section(gl, "   next->subdata_used = 0;", "   glthread->LastCallList").replace("#endif", ""))
    destroy = section(gl, "_mesa_glthread_destroy(struct", "void _mesa_glthread_enable")
    assert destroy.index("util_queue_destroy") < destroy.index("free(glthread->batches[i].subdata)")
    source = source.replace("// release", section(destroy, "         free(glthread->batches[i].subdata);", "#endif"))
    with tempfile.TemporaryDirectory() as tmp:
        exe = Path(tmp) / "marshal"
        subprocess.run([os.environ.get("CC", "cc"), "-std=c11", "-Wall", "-Wextra", "-Werror",
                        "-O1", "-fsanitize=address,undefined", "-fno-sanitize-recover=all",
                        "-x", "c", "-", "-o", exe], input=source, text=True, check=True)
        subprocess.run([exe], check=True)


STUBS = r"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <limits.h>
#include <stdlib.h>
#include <string.h>
#define FD_WDDM 1
#define MARSHAL_MAX_BATCHES 8
#define MARSHAL_MAX_CMD_BUFFER_SIZE 8192
#define MARSHAL_MAX_CMD_SIZE 8184
#define DISPATCH_CMD_BufferSubData 1
#define align(x,a) (((x)+(a)-1)&~((a)-1))
#define unlikely(x) (x)
typedef unsigned GLenum, GLuint;
typedef intptr_t GLintptr, GLsizeiptr;
typedef void GLvoid;
struct util_queue_fence { int signal; };
struct marshal_cmd_base { uint16_t cmd_id; };
// batch
struct glthread_state {
   bool enabled;
   struct glthread_batch batches[8], *next_batch;
   unsigned used, head, tail;
};
struct gl_context {
   struct glthread_state GLThread;
   struct { bool AllowGLThreadBufferSubDataOpt; } Const;
   struct { int Current, ContextLost; } Dispatch;
};
static struct gl_context current;
#define GET_CURRENT_CONTEXT(name) struct gl_context *name = &current
static unsigned queued, received, syncs, allocated;
static bool oom, enabled = true;
#define debug_get_option_fd_glthread_subdata() enabled
static void *reserve(unsigned n) {
   if (oom) return NULL;
   allocated++;
   return malloc(n);
}
#define malloc(n) reserve(n)
static void receive(unsigned id, GLintptr offset, GLsizeiptr n, const void *p) {
   assert(id == ++received && offset == id + 3 && n > 0);
   const uint8_t *bytes = p;
   for (intptr_t i=0; i<n; i++) assert(bytes[i] == (uint8_t)(id+i));
}
#define CALL_BufferSubData(dispatch,args) ((void)(dispatch),receive args)
#define CALL_NamedBufferSubData CALL_BufferSubData
#define CALL_NamedBufferSubDataEXT CALL_BufferSubData
#define _mesa_glthread_upload(...) ((void)upload_offset, abort())
#define _mesa_marshal_InternalBufferSubDataCopyMESA(...) abort()
static void _mesa_glthread_flush_batch(struct gl_context *);
static void _mesa_glthread_finish_before(struct gl_context *, const char *);
// alloc
"""

TEST = r"""
static void consume(struct glthread_state *g) {
   assert(g->head < g->tail);
   struct glthread_batch *b = &g->batches[g->head++ % 8];
   unsigned pos = 0;
   while (pos < b->used) {
      struct marshal_cmd_BufferSubData *cmd = (void *)&b->buffer[pos];
      assert(cmd->cmd_base.cmd_id == 1);
      pos += _mesa_unmarshal_BufferSubData(&current, cmd);
   }
   assert(pos == b->used);
   b->used = 0;
}
static void _mesa_glthread_flush_batch(struct gl_context *ctx) {
   struct glthread_state *glthread = &ctx->GLThread;
   struct glthread_batch *next = glthread->next_batch;
   if (!glthread->used) return;
   // finalize
   if (++glthread->tail - glthread->head == 8) consume(glthread);
   glthread->next_batch = &glthread->batches[glthread->tail % 8];
   assert(!glthread->next_batch->used && !glthread->next_batch->subdata_used);
}
static void _mesa_glthread_finish_before(struct gl_context *ctx, const char *func) {
   (void)func;
   syncs++;
   _mesa_glthread_flush_batch(ctx);
   while (ctx->GLThread.head < ctx->GLThread.tail) consume(&ctx->GLThread);
}
static void update(unsigned n) {
   static uint8_t bytes[262145];
   unsigned id = ++queued;
   for (unsigned i=0; i<n; ++i) bytes[i] = (uint8_t)(id+i);
   _mesa_marshal_BufferSubData_merged(id, id+3, n, bytes, id%3 != 0, id%3 == 1, "subdata");
   memset(bytes, 0, n);
}
int main(void) {
   struct glthread_state *glthread = &current.GLThread;
   glthread->next_batch = glthread->batches;
   glthread->enabled = true;
   current.Dispatch.Current = 1;
   oom = true; update(131072); oom = false;
   assert(syncs == 1 && !allocated);
   for (unsigned i=0; i<100; ++i) {
      update(131072); update(131072);
      update(4080); update(16); update(8193); update(262144);
      update(8184-sizeof(struct marshal_cmd_BufferSubData)); update(9001);
   }
   for (unsigned i=0; i<16; ++i) update(262144);
   assert(syncs == 1 && allocated == 8 && queued > received);
   update(262145);
   assert(syncs == 2 && queued == received);
   enabled = false; update(131072); enabled = true;
   assert(syncs == 3 && queued == received);
   current.Dispatch.Current = current.Dispatch.ContextLost;
   update(12000);
   assert(syncs == 4 && queued == received);
   for (unsigned i=0; i<MARSHAL_MAX_BATCHES; ++i) {
      // release
   }
}
"""

if __name__ == "__main__":
    main()
