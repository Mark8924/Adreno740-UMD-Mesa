// SPDX-License-Identifier: MIT
#pragma once

#include <stddef.h>
#include <stdint.h>

// ABI v1 from Adreno740-D3D11-DXVK/a740_d11_abi.h. The UMD retains this
// address until device destruction, independently of the TLS binding.
#define A740_WSI_SHELL_MAGIC       0xA7405753u
#define A740_WSI_SHELL_VERSION     1u
#define A740_WSI_SHELL_MAX_BUFFERS 16u

struct A740WsiShellHook {
   uint32_t magic;
   uint32_t version;
   uint32_t struct_size;
   uint32_t width;
   uint32_t height;
   uint32_t pitch;
   uint32_t size;
   uint32_t bo_offset;
   uint32_t bo_count;
   uint32_t alloc_cursor;
   volatile int32_t current_slot;
   uint32_t gem_bo[A740_WSI_SHELL_MAX_BUFFERS];
   uint32_t alloc_flags;
};

typedef void (__cdecl *PFN_A740D11SetWsiShell)(A740WsiShellHook *);

static_assert(sizeof(A740WsiShellHook) == 112);
static_assert(offsetof(A740WsiShellHook, current_slot) == 40);
static_assert(offsetof(A740WsiShellHook, gem_bo) == 44);
static_assert(offsetof(A740WsiShellHook, alloc_flags) == 108);
