#!/usr/bin/env python3
"""
Apply Adreno 740 Windows/WDDM/MSM Turnip Vulkan 1.4 ICD overlay patches to
upstream Mesa 27.0.0-devel (pinned to commit 3b45ed48e81f5237e66199add1d4aaa25150e270).

Usage:
  cp -a umd/mesa_overlay/overlay/src/freedreno/drm/wddm <mesa_dir>/src/freedreno/drm/
  python3 umd/mesa_overlay/apply_turnip_27.py <mesa_dir> [--zink-name NAME]

This script is strictly idempotent: running it multiple times on the same tree
succeeds cleanly without duplicating edits.
"""
import argparse
import pathlib


def replace_once(path: pathlib.Path, old: str, new: str, label: str) -> None:
    if not path.is_file():
        raise SystemExit(f"FAIL: missing file {path} ({label})")
    text = path.read_text(encoding="utf-8")
    if new in text:
        print(f"[already] {label}")
        return
    if old not in text:
        raise SystemExit(f"FAIL: anchor not found in {path} for: {label}")
    count = text.count(old)
    if count != 1:
        raise SystemExit(
            f"FAIL: anchor matched {count} times (expected 1) in {path} for: {label}"
        )
    path.write_text(text.replace(old, new, 1), encoding="utf-8")
    print(f"[OK] {label}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("mesa_root", type=pathlib.Path)
    parser.add_argument("--zink-name", default="adreno740_ogl",
                        choices=("adreno740_ogl", "adreno740_ogl_x86",
                                 "adreno740_ogl_zink", "adreno740_ogl_zink_x86"),
                        help="Zink VERSIONINFO basename, matching -Dgallium-wgl-dll-name")
    args = parser.parse_args()
    root = args.mesa_root.resolve()
    if not (root / "meson.build").is_file():
        raise SystemExit(f"FAIL: {root} does not look like a Mesa source tree")

    # =========================================================================
    # 1. Root meson.build: FD_WDDM pre_args + Windows Shader Cache enablement
    # =========================================================================
    root_meson = root / "meson.build"
    replace_once(
        root_meson,
        "with_shader_cache = get_option('shader-cache') \\\n"
        "  .require(host_machine.system() != 'windows', error_message : 'Shader Cache does not currently work on Windows') \\\n"
        "  .allowed()\n",
        "with_shader_cache = get_option('shader-cache').allowed()\n",
        "meson.build: allow Mesa shader-cache on Windows",
    )
    replace_once(
        root_meson,
        "elif with_shader_cache\n"
        "  error('Shader Cache requires compression')\n"
        "endif\n",
        "elif with_shader_cache and host_machine.system() != 'windows'\n"
        "  error('Shader Cache requires compression')\n"
        "endif\n",
        "meson.build: allow uncompressed CRC32-verified shader cache on Windows",
    )
    replace_once(
        root_meson,
        "add_project_arguments(pre_args, language : ['c', 'cpp'])\n",
        "if (with_gallium_freedreno or with_freedreno_vk) and host_machine.system() == 'windows'\n"
        "  _wddm_dir = join_paths(meson.current_source_dir(), 'src/freedreno/drm/wddm')\n"
        "  pre_args += [\n"
        "    '-I' + join_paths(_wddm_dir, 'include'),\n"
        "    '-I' + _wddm_dir,\n"
        "    '-include' + join_paths(_wddm_dir, 'fd_wddm_compat.h'),\n"
        "    '-DFD_WDDM',\n"
        "  ]\n"
        "endif\n"
        "add_project_arguments(pre_args, language : ['c', 'cpp'])\n",
        "meson.build: inject FD_WDDM include/compat pre_args on Windows",
    )

    # =========================================================================
    # 2. src/util/meson.build & src/vulkan/runtime/meson.build:
    #    - EL0 safety: NEVER compile cache_ops_aarch64.c (or x86 clflush) on Windows
    #    - Compile u_sync_provider.c & vk_drm_syncobj.c on Windows Turnip
    # =========================================================================
    util_meson = root / "src/util/meson.build"
    replace_once(
        util_meson,
        "if host_machine.cpu_family() == 'aarch64' and cc.get_id() != 'msvc'\n"
        "  files_mesa_util += files('cache_ops_aarch64.c')\n"
        "elif host_machine.cpu_family() in ['x86', 'x86_64'] and cc.get_id() != 'msvc'\n",
        "if host_machine.cpu_family() == 'aarch64' and cc.get_id() != 'msvc' and host_machine.system() != 'windows'\n"
        "  files_mesa_util += files('cache_ops_aarch64.c')\n"
        "elif host_machine.cpu_family() in ['x86', 'x86_64'] and cc.get_id() != 'msvc' and host_machine.system() != 'windows'\n",
        "src/util/meson.build: force cache_ops_null.c on Windows (prevents illegal ARM64 EL0 CTR_EL0/dc cvac traps)",
    )
    replace_once(
        util_meson,
        "if dep_libdrm.found()\n"
        "  files_mesa_util += files('u_sync_provider.c', 'u_sync_provider.h')\n"
        "  deps_for_libmesa_util += dep_libdrm\n"
        "endif\n",
        "if dep_libdrm.found() or (host_machine.system() == 'windows' and with_freedreno_vk)\n"
        "  files_mesa_util += files('u_sync_provider.c', 'u_sync_provider.h')\n"
        "  deps_for_libmesa_util += dep_libdrm\n"
        "endif\n",
        "src/util/meson.build: build u_sync_provider.c for Windows Turnip WDDM syncobjs",
    )

    vk_rt_meson = root / "src/vulkan/runtime/meson.build"
    replace_once(
        vk_rt_meson,
        "if dep_libdrm.found()\n"
        "  vulkan_lite_runtime_files += files('vk_drm_syncobj.c')\n"
        "  vulkan_lite_runtime_deps += dep_libdrm\n"
        "endif\n",
        "if dep_libdrm.found() or (host_machine.system() == 'windows' and with_freedreno_vk)\n"
        "  vulkan_lite_runtime_files += files('vk_drm_syncobj.c')\n"
        "  vulkan_lite_runtime_deps += dep_libdrm\n"
        "endif\n",
        "src/vulkan/runtime/meson.build: build vk_drm_syncobj.c for Windows Turnip WDDM syncobjs",
    )

    # =========================================================================
    # 3. src/freedreno/vulkan/meson.build:
    #    - Enable Win32 WSI + VK_USE_PLATFORM_WIN32_KHR
    #    - Compile fd_wddm.c directly into libvulkan_freedreno
    #    - Export Vulkan ICD entrypoints via vulkan_api_def + no lib prefix on Windows
    # =========================================================================
    tu_meson = root / "src/freedreno/vulkan/meson.build"
    replace_once(
        tu_meson,
        "if system_has_kms_drm and not with_platform_android\n"
        "  tu_wsi = true\n"
        "endif\n",
        "if system_has_kms_drm and not with_platform_android\n"
        "  tu_wsi = true\n"
        "endif\n\n"
        "if with_platform_windows\n"
        "  tu_wsi = true\n"
        "  tu_flags += '-DVK_USE_PLATFORM_WIN32_KHR'\n"
        "  libtu_files += files('../drm/wddm/fd_wddm.c')\n"
        "  _tu_windres = find_program('aarch64-w64-mingw32-windres', 'i686-w64-mingw32-windres', 'llvm-windres', 'windres', required : false)\n"
        "  if _tu_windres.found()\n"
        "    libtu_files += custom_target(\n"
        "      'vulkan_freedreno.res',\n"
        "      input : 'vulkan_freedreno.rc',\n"
        "      output : 'vulkan_freedreno.res',\n"
        "      command : [_tu_windres, '-O', 'res', '-i', '@INPUT@', '-o', '@OUTPUT@'],\n"
        "    )\n"
        "  endif\n"
        "  tu_deps += [\n"
        "    dep_ws2_32,\n"
        "    cc.find_library('gdi32'),\n"
        "    cc.find_library('ole32'),\n"
        "  ]\n"
        "endif\n",
        "src/freedreno/vulkan/meson.build: wire Win32 WSI, fd_wddm.c, and Windows libs",
    )
    replace_once(
        tu_meson,
        "  gnu_symbol_visibility : 'hidden',\n"
        "  link_args : [vulkan_icd_link_args, ld_args_bsymbolic, ld_args_gc_sections, ld_args_build_id],\n"
        "  link_depends : vulkan_icd_link_depends,\n"
        "  install : true,\n",
        "  gnu_symbol_visibility : 'hidden',\n"
        "  vs_module_defs : with_platform_windows ? vulkan_api_def : [],\n"
        "  name_prefix : with_platform_windows ? '' : [],\n"
        "  link_args : with_platform_windows ? [vulkan_icd_link_args, ld_args_bsymbolic] : [vulkan_icd_link_args, ld_args_bsymbolic, ld_args_gc_sections, ld_args_build_id],\n"
        "  link_depends : vulkan_icd_link_depends,\n"
        "  install : true,\n",
        "src/freedreno/vulkan/meson.build: export ICD via vulkan_api_def and emit vulkan_freedreno.dll",
    )

    # =========================================================================
    # 4. src/util/ Windows / ARM64X / EL0 / libdrm / sync / regex / barrier fixes
    # =========================================================================

    # 4a. src/util/libdrm.h: expose real <xf86drm.h> under FD_WDDM
    # Prevents Clang from seeing inline stub drmGetVersion()->NULL and DCEing tu_enumerate_devices()!
    replace_once(
        root / "src/util/libdrm.h",
        "#ifdef HAVE_LIBDRM\n",
        "#if defined(HAVE_LIBDRM) || defined(FD_WDDM)\n",
        "src/util/libdrm.h: expose real <xf86drm.h> under FD_WDDM",
    )

    # 4b. src/util/u_sync_provider.h: expose real util_sync_provider_drm() under FD_WDDM
    replace_once(
        root / "src/util/u_sync_provider.h",
        "#if HAVE_LIBDRM\n"
        "struct util_sync_provider * util_sync_provider_drm(int drm_fd);\n",
        "#if HAVE_LIBDRM || defined(FD_WDDM)\n"
        "struct util_sync_provider * util_sync_provider_drm(int drm_fd);\n",
        "src/util/u_sync_provider.h: declare real util_sync_provider_drm under FD_WDDM",
    )

    # 4c. src/util/os_mman.h: allow FD_WDDM shim <sys/mman.h> on Windows
    os_mman_h = root / "src/util/os_mman.h"
    replace_once(
        os_mman_h,
        "#if DETECT_OS_POSIX\n"
        "#  include <sys/mman.h>\n",
        "#if DETECT_OS_POSIX || defined(FD_WDDM)\n"
        "#  include <sys/mman.h>\n",
        "src/util/os_mman.h: allow <sys/mman.h> shim under FD_WDDM",
    )
    replace_once(
        os_mman_h,
        "   /* Copied from configure code generated by AC_SYS_LARGEFILE */\n"
        "#define LARGE_OFF_T ((((off_t) 1 << 31) << 31) - 1 + \\\n"
        "                     (((off_t) 1 << 31) << 31))\n"
        "   static_assert(LARGE_OFF_T % 2147483629 == 721 &&\n"
        "                 LARGE_OFF_T % 2147483647 == 1, \"\");\n"
        "#undef LARGE_OFF_T\n",
        "#ifndef FD_WDDM\n"
        "   /* Copied from configure code generated by AC_SYS_LARGEFILE */\n"
        "#define LARGE_OFF_T ((((off_t) 1 << 31) << 31) - 1 + \\\n"
        "                     (((off_t) 1 << 31) << 31))\n"
        "   static_assert(LARGE_OFF_T % 2147483629 == 721 &&\n"
        "                 LARGE_OFF_T % 2147483647 == 1, \"\");\n"
        "#undef LARGE_OFF_T\n"
        "#endif\n",
        "src/util/os_mman.h: skip 32-bit Windows off_t static_assert under FD_WDDM",
    )

    # 4d. src/util/strndup.{h,c}: guard against macro collision with fd_wddm_compat.h
    replace_once(
        root / "src/util/strndup.h",
        "#if defined(_WIN32)\n",
        "#if defined(_WIN32) && !defined(strndup)\n",
        "src/util/strndup.h: guard when strndup macro is defined by fd_wddm_compat.h",
    )
    replace_once(
        root / "src/util/strndup.c",
        "#if defined(_WIN32)\n",
        "#if defined(_WIN32) && !defined(strndup)\n",
        "src/util/strndup.c: guard when strndup macro is defined by fd_wddm_compat.h",
    )

    # 4e. src/util/cache_ops.h: disable cache ops on Windows (ARM64 EL0 trap protection)
    replace_once(
        root / "src/util/cache_ops.h",
        "#if defined(_MSC_VER)\n"
        "   return false;\n"
        "#endif\n",
        "#if defined(_MSC_VER) || DETECT_OS_WINDOWS\n"
        "   return false;\n"
        "#endif\n",
        "src/util/cache_ops.h: return false for util_has_cache_ops() on Windows",
    )

    # 4f. src/util/detect_arch.h:
    # On llvm-mingw -marm64x, ARM64EC defines BOTH __x86_64__ and _M_ARM64EC!
    det_arch = root / "src/util/detect_arch.h"
    replace_once(
        det_arch,
        "#if defined(__x86_64__) /* gcc */ || \\\n"
        "    ((defined(_M_X64) || defined(_M_AMD64)) && !defined(_M_ARM64EC)) /* msvc */ || \\\n"
        "    defined(__x86_64) /* Sun cc */\n"
        "#define DETECT_ARCH_X86_64 1\n"
        "#endif\n",
        "#if !defined(_M_ARM64EC) && !defined(__arm64ec__) && ( \\\n"
        "    defined(__x86_64__) /* gcc */ || \\\n"
        "    defined(_M_X64) || defined(_M_AMD64) /* msvc */ || \\\n"
        "    defined(__x86_64) /* Sun cc */)\n"
        "#define DETECT_ARCH_X86_64 1\n"
        "#endif\n",
        "src/util/detect_arch.h: exclude ARM64EC from DETECT_ARCH_X86_64 (llvm-mingw -marm64x)",
    )
    replace_once(
        det_arch,
        "#if defined(__aarch64__) || defined(_M_ARM64) || defined(_M_ARM64EC)\n"
        "#define DETECT_ARCH_AARCH64 1\n"
        "#endif\n\n"
        "#if defined(_M_ARM64EC)\n"
        "#define DETECT_ARCH_ARM64EC 1\n"
        "#endif\n",
        "#if defined(__aarch64__) || defined(_M_ARM64) || defined(_M_ARM64EC) || defined(__arm64ec__)\n"
        "#define DETECT_ARCH_AARCH64 1\n"
        "#endif\n\n"
        "#if defined(_M_ARM64EC) || defined(__arm64ec__)\n"
        "#define DETECT_ARCH_ARM64EC 1\n"
        "#endif\n",
        "src/util/detect_arch.h: recognize __arm64ec__ as AARCH64/ARM64EC",
    )

    # 4g. src/util/blake3/blake3_impl.h: guard __arm64ec__ on ARM64X
    blake3_h = root / "src/util/blake3/blake3_impl.h"
    replace_once(
        blake3_h,
        "#if (defined(__x86_64__) || defined(_M_X64)) && !defined(_M_ARM64EC)\n"
        "#define IS_X86\n"
        "#define IS_X86_64\n"
        "#endif\n",
        "#if (defined(__x86_64__) || defined(_M_X64)) && !defined(_M_ARM64EC) && !defined(__arm64ec__)\n"
        "#define IS_X86\n"
        "#define IS_X86_64\n"
        "#endif\n",
        "src/util/blake3/blake3_impl.h: exclude __arm64ec__ from IS_X86_64",
    )
    replace_once(
        blake3_h,
        "#if defined(__aarch64__) || defined(_M_ARM64) || defined(_M_ARM64EC)\n"
        "#define IS_AARCH64\n"
        "#endif\n",
        "#if defined(__aarch64__) || defined(_M_ARM64) || defined(_M_ARM64EC) || defined(__arm64ec__)\n"
        "#define IS_AARCH64\n"
        "#endif\n",
        "src/util/blake3/blake3_impl.h: include __arm64ec__ in IS_AARCH64",
    )

    # 4h. src/util/u_thread.c: fix Windows util_barrier_wait serial return
    replace_once(
        root / "src/util/u_thread.c",
        "bool util_barrier_wait(util_barrier *barrier)\n"
        "{\n"
        "   mtx_lock(&barrier->mutex);\n\n"
        "   assert(barrier->waiters < barrier->count);\n"
        "   barrier->waiters++;\n\n"
        "   if (barrier->waiters < barrier->count) {\n"
        "      uint64_t sequence = barrier->sequence;\n\n"
        "      do {\n"
        "         cnd_wait(&barrier->condvar, &barrier->mutex);\n"
        "      } while (sequence == barrier->sequence);\n"
        "   } else {\n"
        "      barrier->waiters = 0;\n"
        "      barrier->sequence++;\n"
        "      cnd_broadcast(&barrier->condvar);\n"
        "   }\n\n"
        "   mtx_unlock(&barrier->mutex);\n\n"
        "   return true;\n"
        "}\n",
        "bool util_barrier_wait(util_barrier *barrier)\n"
        "{\n"
        "   bool serial = false;\n"
        "   mtx_lock(&barrier->mutex);\n\n"
        "   assert(barrier->waiters < barrier->count);\n"
        "   barrier->waiters++;\n\n"
        "   if (barrier->waiters < barrier->count) {\n"
        "      uint64_t sequence = barrier->sequence;\n\n"
        "      do {\n"
        "         cnd_wait(&barrier->condvar, &barrier->mutex);\n"
        "      } while (sequence == barrier->sequence);\n"
        "   } else {\n"
        "      barrier->waiters = 0;\n"
        "      barrier->sequence++;\n"
        "      serial = true;\n"
        "      cnd_broadcast(&barrier->condvar);\n"
        "   }\n\n"
        "   mtx_unlock(&barrier->mutex);\n\n"
        "   return serial;\n"
        "}\n",
        "src/util/u_thread.c: return true only for serial thread in Windows util_barrier_wait",
    )

    # 4i. src/util/xmlconfig.c:
    # Implement literal '|'-separated substring matching under NO_REGEX so
    # built-in drirc rules like "DXVK|vkd3d" actually activate on Windows!
    replace_once(
        root / "src/util/xmlconfig.c",
        "#ifdef NO_REGEX\n"
        "typedef int regex_t;\n"
        "#define REG_EXTENDED 0\n"
        "#define REG_NOSUB 0\n"
        "#define REG_NOMATCH 1\n"
        "static inline int regcomp(regex_t *r, const char *s, int f) { return 0; }\n"
        "static inline int regexec(regex_t *r, const char *s, int n, void *p, int f) { return REG_NOMATCH; }\n"
        "static inline void regfree(regex_t* r) {}\n"
        "#else\n",
        "#ifdef NO_REGEX\n"
        "typedef struct {\n"
        "   char *pattern;\n"
        "} regex_t;\n"
        "#define REG_EXTENDED 0\n"
        "#define REG_NOSUB 0\n"
        "#define REG_NOMATCH 1\n"
        "static inline int\n"
        "regcomp(regex_t *r, const char *s, int f)\n"
        "{\n"
        "   (void)f;\n"
        "   if (!r || !s || !*s) {\n"
        "      if (r)\n"
        "         r->pattern = NULL;\n"
        "      return 0;\n"
        "   }\n"
        "   /* Only literal '|'-separated alternatives (e.g. \"DXVK|vkd3d\") are supported\n"
        "    * without a regex engine. Return 0 with r->pattern = NULL on ERE metacharacters\n"
        "    * so xmlconfig.c proceeds to regexec() -> REG_NOMATCH and skips the app;\n"
        "    * returning non-zero from regcomp() causes xmlconfig.c to log a warning and\n"
        "    * skip setting data->ignoringApp, leaking every regex/'.exe' rule globally.\n"
        "    */\n"
        "   if (strpbrk(s, \".^$[]()\\\\*+?{}\") != NULL) {\n"
        "      r->pattern = NULL;\n"
        "      return 0;\n"
        "   }\n"
        "   r->pattern = strdup(s);\n"
        "   return 0;\n"
        "}\n"
        "static inline int\n"
        "regexec(const regex_t *r, const char *s, size_t n, void *p, int f)\n"
        "{\n"
        "   (void)n;\n"
        "   (void)p;\n"
        "   (void)f;\n"
        "   if (!r || !r->pattern || !s)\n"
        "      return REG_NOMATCH;\n"
        "   const char *tok = r->pattern;\n"
        "   while (1) {\n"
        "      const char *sep = strchr(tok, '|');\n"
        "      size_t len = sep ? (size_t)(sep - tok) : strlen(tok);\n"
        "      if (len > 0) {\n"
        "         for (const char *cur = s; *cur; cur++) {\n"
        "            if (strncmp(cur, tok, len) == 0)\n"
        "               return 0;\n"
        "         }\n"
        "      }\n"
        "      if (!sep)\n"
        "         break;\n"
        "      tok = sep + 1;\n"
        "   }\n"
        "   return REG_NOMATCH;\n"
        "}\n"
        "static inline void\n"
        "regfree(regex_t *r)\n"
        "{\n"
        "   if (r) {\n"
        "      free(r->pattern);\n"
        "      r->pattern = NULL;\n"
        "   }\n"
        "}\n"
        "#else\n",
        "src/util/xmlconfig.c: implement literal '|'-separated substring matcher under NO_REGEX",
    )

    # =========================================================================
    # 5. Persistent Atomic CRC32-Verified Windows Disk Shader Cache (Mesa 27.0)
    #    (%LOCALAPPDATA%\Adreno740\shader_cache, BLAKE3 32-byte keys)
    # =========================================================================
    replace_once(
        root / "src/util/compress.h",
        "#ifdef HAVE_COMPRESSION\n\n"
        "#include <stdbool.h>\n"
        "#include <inttypes.h>\n",
        "#if defined(HAVE_COMPRESSION) || defined(_WIN32)\n\n"
        "#include <stdbool.h>\n"
        "#include <stddef.h>\n"
        "#include <inttypes.h>\n",
        "src/util/compress.h: declare passthrough compression helpers on Windows",
    )
    compress_c = root / "src/util/compress.c"
    replace_once(
        compress_c,
        "   /* clean up and return */\n"
        "   (void)inflateEnd(&strm);\n"
        "   return true;\n"
        "#else\n"
        "   STATIC_ASSERT(false);\n"
        "#endif\n"
        "}\n\n"
        "#endif\n",
        "   /* clean up and return */\n"
        "   (void)inflateEnd(&strm);\n"
        "   return true;\n"
        "#else\n"
        "   STATIC_ASSERT(false);\n"
        "#endif\n"
        "}\n\n"
        "#elif defined(_WIN32)\n"
        "#include <string.h>\n"
        "#include \"util/compress.h\"\n"
        "size_t\n"
        "util_compress_max_compressed_len(size_t in_data_size)\n"
        "{\n"
        "   return in_data_size;\n"
        "}\n"
        "size_t\n"
        "util_compress_deflate(const uint8_t *in_data, size_t in_data_size,\n"
        "                      uint8_t *out_data, size_t out_buff_size)\n"
        "{\n"
        "   if (out_buff_size < in_data_size)\n"
        "      return 0;\n"
        "   memcpy(out_data, in_data, in_data_size);\n"
        "   return in_data_size;\n"
        "}\n"
        "bool\n"
        "util_compress_inflate(const uint8_t *in_data, size_t in_data_size,\n"
        "                      uint8_t *out_data, size_t out_data_size)\n"
        "{\n"
        "   if (in_data_size != out_data_size)\n"
        "      return false;\n"
        "   memcpy(out_data, in_data, out_data_size);\n"
        "   return true;\n"
        "}\n"
        "#endif\n",
        "src/util/compress.c: add uncompressed passthrough for Windows shader cache",
    )

    dc_c = root / "src/util/disk_cache.c"
    replace_once(
        dc_c,
        "#include <ctype.h>\n"
        "#include <ftw.h>\n"
        "#include <string.h>\n"
        "#include <stdlib.h>\n"
        "#include <stdio.h>\n"
        "#include <sys/file.h>\n"
        "#include <sys/types.h>\n"
        "#include <sys/stat.h>\n"
        "#include <sys/mman.h>\n"
        "#include <fcntl.h>\n"
        "#include <errno.h>\n"
        "#include <dirent.h>\n"
        "#include <inttypes.h>\n",
        "#include <ctype.h>\n"
        "#include <string.h>\n"
        "#include <stdlib.h>\n"
        "#include <stdio.h>\n"
        "#include <sys/types.h>\n"
        "#include <sys/stat.h>\n"
        "#include <fcntl.h>\n"
        "#include <errno.h>\n"
        "#include <inttypes.h>\n"
        "#ifndef _WIN32\n"
        "#include <ftw.h>\n"
        "#include <sys/file.h>\n"
        "#include <sys/mman.h>\n"
        "#include <dirent.h>\n"
        "#endif\n",
        "src/util/disk_cache.c: guard POSIX-only headers on Windows",
    )
    replace_once(
        dc_c,
        "   if (debug_get_bool_option(\"MESA_DISK_CACHE_SINGLE_FILE\", false)) {\n"
        "      cache_type = DISK_CACHE_SINGLE_FILE;\n"
        "   } else if (debug_get_bool_option(\"MESA_DISK_CACHE_DATABASE\", false)) {\n"
        "      cache_type = DISK_CACHE_DATABASE;\n"
        "      /* Since switching the default cache to <mesa_shader_cache_db>, remove the\n"
        "       * old cache folder if it hasn't been modified for more than 7 days.\n"
        "       */\n"
        "      if (!os_get_option(\"MESA_SHADER_CACHE_DIR\") && !os_get_option(\"MESA_GLSL_CACHE_DIR\") &&\n"
        "          disk_cache_enabled())\n"
        "         disk_cache_delete_old_cache();\n"
        "   } else if (debug_get_bool_option(\"MESA_DISK_CACHE_MULTI_FILE\", true)) {\n"
        "      cache_type = DISK_CACHE_MULTI_FILE;\n"
        "   } else {\n"
        "      return NULL;\n"
        "   }\n",
        "#if DETECT_OS_WINDOWS\n"
        "   cache_type = DISK_CACHE_MULTI_FILE;\n"
        "#else\n"
        "   if (debug_get_bool_option(\"MESA_DISK_CACHE_SINGLE_FILE\", false)) {\n"
        "      cache_type = DISK_CACHE_SINGLE_FILE;\n"
        "   } else if (debug_get_bool_option(\"MESA_DISK_CACHE_DATABASE\", false)) {\n"
        "      cache_type = DISK_CACHE_DATABASE;\n"
        "      /* Since switching the default cache to <mesa_shader_cache_db>, remove the\n"
        "       * old cache folder if it hasn't been modified for more than 7 days.\n"
        "       */\n"
        "      if (!os_get_option(\"MESA_SHADER_CACHE_DIR\") && !os_get_option(\"MESA_GLSL_CACHE_DIR\") &&\n"
        "          disk_cache_enabled())\n"
        "         disk_cache_delete_old_cache();\n"
        "   } else if (debug_get_bool_option(\"MESA_DISK_CACHE_MULTI_FILE\", true)) {\n"
        "      cache_type = DISK_CACHE_MULTI_FILE;\n"
        "   } else {\n"
        "      return NULL;\n"
        "   }\n"
        "#endif\n",
        "src/util/disk_cache.c: default to DISK_CACHE_MULTI_FILE on Windows",
    )

    dc_os_h = root / "src/util/disk_cache_os.h"
    replace_once(
        dc_os_h,
        "#if DETECT_OS_WINDOWS\n\n"
        "/* TODO: implement disk cache support on windows */\n\n"
        "#else\n",
        "#if 0\n\n"
        "#else\n",
        "src/util/disk_cache_os.h: expose disk_cache_os declarations on Windows",
    )
    replace_once(
        dc_os_h,
        "   /* A pointer to the mmapped index file within the cache directory. */\n"
        "   uint8_t *index_mmap;\n"
        "   uint8_t *index_reserve;\n"
        "   size_t index_reserve_size;\n",
        "   /* A pointer to the mmapped index file within the cache directory. */\n"
        "   uint8_t *index_mmap;\n"
        "   uint8_t *index_reserve;\n"
        "   size_t index_reserve_size;\n"
        "#if DETECT_OS_WINDOWS\n"
        "   void *index_file_handle;\n"
        "   void *index_map_handle;\n"
        "#endif\n",
        "src/util/disk_cache_os.h: add Win32 index file-mapping handles to struct disk_cache",
    )

    dc_os_c = root / "src/util/disk_cache_os.c"
    replace_once(
        dc_os_c,
        "   HANDLE mod_as_file = CreateFileW(\n"
        "        filename,\n"
        "        GENERIC_READ,\n"
        "        FILE_SHARE_READ,\n",
        "   HANDLE mod_as_file = CreateFileW(\n"
        "        filename,\n"
        "        GENERIC_READ,\n"
        "        FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,\n",
        "src/util/disk_cache_os.c: allow shared read/write/delete when reading DLL timestamp",
    )
    replace_once(
        dc_os_c,
        "#if DETECT_OS_WINDOWS\n"
        "/* TODO: implement disk cache support on windows */\n",
        "#if DETECT_OS_WINDOWS\n"
        "#include <stdio.h>\n"
        "#include \"util/hex.h\"\n"
        "#include \"util/os_misc.h\"\n"
        "#include \"util/ralloc.h\"\n"
        "#include \"util/u_atomic.h\"\n"
        "#include \"util/rand_xor.h\"\n\n"
        "#define A740_DC_MAGIC 0x30343741u /* 'A740' */\n"
        "#define A740_DC_MAX_DATA (64u * 1024u * 1024u)\n"
        "struct win_dc_hdr {\n"
        "   uint32_t magic;\n"
        "   uint32_t crc32;\n"
        "   uint32_t data_size;\n"
        "   uint32_t driver_blob_size;\n"
        "};\n\n"
        "static bool\n"
        "win_mkdir_parents(const char *path)\n"
        "{\n"
        "   if (!path || !path[0]) return false;\n"
        "   char *tmp = strdup(path);\n"
        "   if (!tmp) return false;\n"
        "   for (char *p = tmp; *p; p++) {\n"
        "      if (*p == '/') *p = '\\\\';\n"
        "   }\n"
        "   for (char *p = tmp + 1; *p; p++) {\n"
        "      if (*p == '\\\\') {\n"
        "         if (p > tmp && *(p - 1) == ':') continue;\n"
        "         *p = '\\0';\n"
        "         CreateDirectoryA(tmp, NULL);\n"
        "         *p = '\\\\';\n"
        "      }\n"
        "   }\n"
        "   CreateDirectoryA(tmp, NULL);\n"
        "   DWORD attrs = GetFileAttributesA(tmp);\n"
        "   free(tmp);\n"
        "   return (attrs != INVALID_FILE_ATTRIBUTES) && ((attrs & FILE_ATTRIBUTE_DIRECTORY) != 0);\n"
        "}\n\n"
        "bool\n"
        "disk_cache_enabled(void)\n"
        "{\n"
        "   if (debug_get_bool_option(\"MESA_SHADER_CACHE_DISABLE\", false) ||\n"
        "       debug_get_bool_option(\"MESA_GLSL_CACHE_DISABLE\", false))\n"
        "      return false;\n"
        "   return true;\n"
        "}\n\n"
        "const char *\n"
        "disk_cache_generate_cache_dir(void *mem_ctx, const char *gpu_name,\n"
        "                              const char *driver_id,\n"
        "                              const char *cache_dir_name_custom,\n"
        "                              enum disk_cache_type cache_type,\n"
        "                              bool mkdir)\n"
        "{\n"
        "   (void)driver_id; (void)cache_dir_name_custom; (void)cache_type;\n"
        "   const char *leaf = \"vulkan\";\n"
        "   if (gpu_name && strcmp(gpu_name, \"zink\") == 0)\n"
        "      leaf = \"opengl\";\n"
        "   else if (gpu_name && (strcmp(gpu_name, \"FD740\") == 0 ||\n"
        "                         strcmp(gpu_name, \"freedreno\") == 0))\n"
        "      leaf = \"freedreno\";\n"
        "   char base[MAX_PATH];\n"
        "   const char *env = os_get_option(\"MESA_SHADER_CACHE_DIR\");\n"
        "   if (!env || !env[0]) env = os_get_option(\"MESA_GLSL_CACHE_DIR\");\n"
        "   if (env && env[0]) {\n"
        "      snprintf(base, sizeof(base), \"%s\", env);\n"
        "      if (mkdir && !win_mkdir_parents(base))\n"
        "         return NULL;\n"
        "      return ralloc_strdup(mem_ctx, base);\n"
        "   }\n"
        "   const char *roots[3];\n"
        "   char r0[MAX_PATH] = {0}, r1[MAX_PATH] = {0}, r2[MAX_PATH] = {0};\n"
        "   DWORD n0 = GetEnvironmentVariableA(\"LOCALAPPDATA\", r0, sizeof(r0) - 48);\n"
        "   DWORD n1 = GetTempPathA(sizeof(r1) - 48, r1);\n"
        "   DWORD n2 = GetEnvironmentVariableA(\"ProgramData\", r2, sizeof(r2) - 48);\n"
        "   if (n2 == 0 || n2 >= sizeof(r2) - 48) strcpy(r2, \"C:\\\\ProgramData\");\n"
        "   roots[0] = (n0 > 0 && n0 < sizeof(r0) - 48) ? r0 : NULL;\n"
        "   roots[1] = (n1 > 0 && n1 < sizeof(r1) - 48) ? r1 : NULL;\n"
        "   roots[2] = r2;\n"
        "   for (int i = 0; i < 3; i++) {\n"
        "      if (!roots[i] || !roots[i][0]) continue;\n"
        "      size_t n = strlen(roots[i]);\n"
        "      char tmp[MAX_PATH];\n"
        "      if (n >= sizeof(tmp) - 48) continue;\n"
        "      memcpy(tmp, roots[i], n + 1);\n"
        "      while (n > 0 && (tmp[n - 1] == '\\\\' || tmp[n - 1] == '/')) tmp[--n] = '\\0';\n"
        "      snprintf(base, sizeof(base), \"%s\\\\Adreno740\\\\shader_cache\\\\%s\", tmp, leaf);\n"
        "      if (!mkdir || win_mkdir_parents(base))\n"
        "         return ralloc_strdup(mem_ctx, base);\n"
        "   }\n"
        "   return NULL;\n"
        "}\n\n"
        "void\n"
        "disk_cache_touch_cache_user_marker(char *path) { (void)path; }\n\n"
        "void\n"
        "disk_cache_delete_old_cache(void) {}\n\n"
        "bool\n"
        "disk_cache_mmap_cache_index(void *mem_ctx, struct disk_cache *cache)\n"
        "{\n"
        "   (void)mem_ctx;\n"
        "   size_t size = sizeof(*cache->size) + CACHE_INDEX_MAX_KEYS * CACHE_KEY_SIZE;\n"
        "   char idx_path[MAX_PATH];\n"
        "   snprintf(idx_path, sizeof(idx_path), \"%s\\\\index\", cache->path);\n"
        "   HANDLE hf = CreateFileA(idx_path, GENERIC_READ | GENERIC_WRITE,\n"
        "                           FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,\n"
        "                           NULL, OPEN_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);\n"
        "   if (hf != INVALID_HANDLE_VALUE) {\n"
        "      LARGE_INTEGER cur_sz = {0};\n"
        "      BOOL sized_ok = GetFileSizeEx(hf, &cur_sz) && (cur_sz.QuadPart >= (LONGLONG)size);\n"
        "      if (!sized_ok) {\n"
        "         LARGE_INTEGER li;\n"
        "         li.QuadPart = (LONGLONG)size;\n"
        "         sized_ok = SetFilePointerEx(hf, li, NULL, FILE_BEGIN) && SetEndOfFile(hf);\n"
        "      }\n"
        "      if (sized_ok) {\n"
        "         HANDLE hm = CreateFileMappingA(hf, NULL, PAGE_READWRITE, 0, (DWORD)size, NULL);\n"
        "         if (hm) {\n"
        "            void *view = MapViewOfFile(hm, FILE_MAP_ALL_ACCESS, 0, 0, size);\n"
        "            if (view) {\n"
        "               cache->index_file_handle = hf;\n"
        "               cache->index_map_handle = hm;\n"
        "               cache->index_mmap = (uint8_t *)view;\n"
        "               cache->index_reserve_size = size;\n"
        "               cache->size = (p_atomic_uint64_t *)cache->index_mmap;\n"
        "               cache->stored_keys = cache->index_mmap + sizeof(*cache->size);\n"
        "               return true;\n"
        "            }\n"
        "            CloseHandle(hm);\n"
        "         }\n"
        "      }\n"
        "      CloseHandle(hf);\n"
        "   }\n"
        "   cache->index_mmap = (uint8_t *)calloc(1, size);\n"
        "   if (!cache->index_mmap) return false;\n"
        "   cache->index_reserve_size = size;\n"
        "   cache->size = (p_atomic_uint64_t *)cache->index_mmap;\n"
        "   cache->stored_keys = cache->index_mmap + sizeof(*cache->size);\n"
        "   return true;\n"
        "}\n\n"
        "void\n"
        "disk_cache_destroy_mmap(struct disk_cache *cache)\n"
        "{\n"
        "   if (cache->index_map_handle) {\n"
        "      if (cache->index_mmap) UnmapViewOfFile(cache->index_mmap);\n"
        "      CloseHandle((HANDLE)cache->index_map_handle);\n"
        "      if (cache->index_file_handle) CloseHandle((HANDLE)cache->index_file_handle);\n"
        "      cache->index_map_handle = NULL;\n"
        "      cache->index_file_handle = NULL;\n"
        "      cache->index_mmap = NULL;\n"
        "   } else if (cache->index_mmap) {\n"
        "      free(cache->index_mmap);\n"
        "      cache->index_mmap = NULL;\n"
        "   }\n"
        "}\n\n"
        "char *\n"
        "disk_cache_get_cache_filename(struct disk_cache *cache, const cache_key key)\n"
        "{\n"
        "   char buf[CACHE_KEY_SIZE * 2 + 1];\n"
        "   mesa_bytes_to_hex(buf, key, CACHE_KEY_SIZE);\n"
        "   size_t len = strlen(cache->path) + 1 + 2 + 1 + strlen(buf + 2) + 1;\n"
        "   char *filename = (char *)malloc(len);\n"
        "   if (!filename)\n"
        "      return NULL;\n"
        "   snprintf(filename, len, \"%s\\\\%c%c\\\\%s\", cache->path, buf[0], buf[1], buf + 2);\n"
        "   return filename;\n"
        "}\n\n"
        "void\n"
        "disk_cache_evict_item(struct disk_cache *cache, char *filename)\n"
        "{\n"
        "   if (!filename) return;\n"
        "   WIN32_FILE_ATTRIBUTE_DATA fad;\n"
        "   uint64_t sz = 0;\n"
        "   if (GetFileAttributesExA(filename, GetFileExInfoStandard, &fad))\n"
        "      sz = ((uint64_t)fad.nFileSizeHigh << 32) | (uint64_t)fad.nFileSizeLow;\n"
        "   if (DeleteFileA(filename) && cache && cache->size && sz > 0) {\n"
        "      uint64_t cur = p_atomic_read_relaxed(&cache->size->value);\n"
        "      p_atomic_add(&cache->size->value, cur >= sz ? -(int64_t)sz : -(int64_t)cur);\n"
        "   }\n"
        "   free(filename);\n"
        "}\n\n"
        "bool\n"
        "disk_cache_evict_lru_item(struct disk_cache *cache)\n"
        "{\n"
        "   if (!cache || !cache->path) return false;\n"
        "   static const char hex[] = \"0123456789abcdef\";\n"
        "   unsigned b = (unsigned)(rand_xorshift128plus(cache->seed_xorshift128plus) & 0xffu);\n"
        "   char pat[MAX_PATH];\n"
        "   snprintf(pat, sizeof(pat), \"%s\\\\%c%c\\\\*\", cache->path, hex[b >> 4], hex[b & 0xf]);\n"
        "   WIN32_FIND_DATAA fd;\n"
        "   HANDLE h = FindFirstFileA(pat, &fd);\n"
        "   if (h == INVALID_HANDLE_VALUE) return false;\n"
        "   char oldest[MAX_PATH] = {0};\n"
        "   uint64_t oldest_time = ~0ULL;\n"
        "   do {\n"
        "      if (fd.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY) continue;\n"
        "      uint64_t t = ((uint64_t)fd.ftLastAccessTime.dwHighDateTime << 32) | fd.ftLastAccessTime.dwLowDateTime;\n"
        "      if (t < oldest_time) {\n"
        "         oldest_time = t;\n"
        "         snprintf(oldest, sizeof(oldest), \"%s\\\\%c%c\\\\%s\", cache->path, hex[b >> 4], hex[b & 0xf], fd.cFileName);\n"
        "      }\n"
        "   } while (FindNextFileA(h, &fd));\n"
        "   FindClose(h);\n"
        "   if (oldest[0]) {\n"
        "      char *dup = strdup(oldest);\n"
        "      if (dup) {\n"
        "         disk_cache_evict_item(cache, dup);\n"
        "         return true;\n"
        "      }\n"
        "   }\n"
        "   return false;\n"
        "}\n\n"
        "bool\n"
        "disk_cache_size_is_valid(struct disk_cache *cache)\n"
        "{\n"
        "   if (!cache || !cache->size)\n"
        "      return true;\n"
        "   uint64_t size = p_atomic_read_relaxed(&cache->size->value);\n"
        "   return size <= cache->max_size * 4ULL;\n"
        "}\n\n"
        "void\n"
        "disk_cache_recompute_size(struct disk_cache *cache)\n"
        "{\n"
        "   if (!cache || !cache->path || !cache->size)\n"
        "      return;\n"
        "   static const char hex[] = \"0123456789abcdef\";\n"
        "   uint64_t total = 0;\n"
        "   for (unsigned b = 0; b < 256; b++) {\n"
        "      char pat[MAX_PATH];\n"
        "      snprintf(pat, sizeof(pat), \"%s\\\\%c%c\\\\*\", cache->path, hex[b >> 4], hex[b & 0xf]);\n"
        "      WIN32_FIND_DATAA fd;\n"
        "      HANDLE h = FindFirstFileA(pat, &fd);\n"
        "      if (h == INVALID_HANDLE_VALUE)\n"
        "         continue;\n"
        "      do {\n"
        "         if (fd.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY)\n"
        "            continue;\n"
        "         total += ((uint64_t)fd.nFileSizeHigh << 32) | (uint64_t)fd.nFileSizeLow;\n"
        "      } while (FindNextFileA(h, &fd));\n"
        "      FindClose(h);\n"
        "   }\n"
        "   p_atomic_set(&cache->size->value, total);\n"
        "}\n\n"
        "void\n"
        "disk_cache_write_item_to_disk(struct disk_cache_put_job *dc_job, char *filename)\n"
        "{\n"
        "   struct disk_cache *cache = dc_job->cache;\n"
        "   if (!cache || !filename || !dc_job->data || dc_job->size == 0 ||\n"
        "       dc_job->size > A740_DC_MAX_DATA || cache->driver_keys_blob_size > UINT32_MAX)\n"
        "      return;\n"
        "   char tmp[MAX_PATH];\n"
        "   int n = snprintf(tmp, sizeof(tmp), \"%s.%lu.%lu.tmp\", filename,\n"
        "                    (unsigned long)GetCurrentProcessId(), (unsigned long)GetCurrentThreadId());\n"
        "   if (n < 0 || (size_t)n >= sizeof(tmp))\n"
        "      return;\n"
        "   HANDLE hf = CreateFileA(tmp, GENERIC_WRITE, 0, NULL, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);\n"
        "   if (hf == INVALID_HANDLE_VALUE && GetLastError() == ERROR_PATH_NOT_FOUND) {\n"
        "      const char *sep = strrchr(filename, '\\\\');\n"
        "      if (sep && (size_t)(sep - filename) < MAX_PATH) {\n"
        "         char dir[MAX_PATH];\n"
        "         memcpy(dir, filename, (size_t)(sep - filename));\n"
        "         dir[sep - filename] = '\\0';\n"
        "         CreateDirectoryA(dir, NULL);\n"
        "         hf = CreateFileA(tmp, GENERIC_WRITE, 0, NULL, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, NULL);\n"
        "      }\n"
        "   }\n"
        "   if (hf == INVALID_HANDLE_VALUE) return;\n"
        "   struct win_dc_hdr hdr;\n"
        "   hdr.magic = A740_DC_MAGIC;\n"
        "   hdr.data_size = (uint32_t)dc_job->size;\n"
        "   hdr.driver_blob_size = (uint32_t)cache->driver_keys_blob_size;\n"
        "   uint32_t crc = util_hash_crc32(cache->driver_keys_blob, cache->driver_keys_blob_size);\n"
        "   crc ^= util_hash_crc32(dc_job->data, dc_job->size);\n"
        "   hdr.crc32 = crc;\n"
        "   DWORD wr = 0;\n"
        "   bool ok = WriteFile(hf, &hdr, sizeof(hdr), &wr, NULL) && wr == sizeof(hdr);\n"
        "   if (ok && cache->driver_keys_blob_size > 0)\n"
        "      ok = WriteFile(hf, cache->driver_keys_blob, (DWORD)cache->driver_keys_blob_size, &wr, NULL) &&\n"
        "           wr == (DWORD)cache->driver_keys_blob_size;\n"
        "   if (ok)\n"
        "      ok = WriteFile(hf, dc_job->data, (DWORD)dc_job->size, &wr, NULL) && wr == (DWORD)dc_job->size;\n"
        "   CloseHandle(hf);\n"
        "   WIN32_FILE_ATTRIBUTE_DATA old_attr;\n"
        "   int64_t old_size = 0;\n"
        "   if (GetFileAttributesExA(filename, GetFileExInfoStandard, &old_attr)) {\n"
        "      ULARGE_INTEGER uli;\n"
        "      uli.LowPart = old_attr.nFileSizeLow;\n"
        "      uli.HighPart = old_attr.nFileSizeHigh;\n"
        "      old_size = (int64_t)uli.QuadPart;\n"
        "   }\n"
        "   if (ok && MoveFileExA(tmp, filename, MOVEFILE_REPLACE_EXISTING)) {\n"
        "      if (cache->size) {\n"
        "         int64_t new_size = (int64_t)(sizeof(hdr) + cache->driver_keys_blob_size + dc_job->size);\n"
        "         int64_t delta = new_size - old_size;\n"
        "         if (delta != 0)\n"
        "            p_atomic_add(&cache->size->value, delta);\n"
        "      }\n"
        "   } else {\n"
        "      DeleteFileA(tmp);\n"
        "   }\n"
        "}\n\n"
        "void *\n"
        "disk_cache_load_item(struct disk_cache *cache, char *filename, size_t *size)\n"
        "{\n"
        "   if (!cache || !filename) { free(filename); return NULL; }\n"
        "   HANDLE hf = CreateFileA(filename, GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_DELETE,\n"
        "                           NULL, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, NULL);\n"
        "   free(filename);\n"
        "   if (hf == INVALID_HANDLE_VALUE) return NULL;\n"
        "   struct win_dc_hdr hdr;\n"
        "   DWORD rd = 0;\n"
        "   if (!ReadFile(hf, &hdr, sizeof(hdr), &rd, NULL) || rd != sizeof(hdr) ||\n"
        "       hdr.magic != A740_DC_MAGIC || hdr.driver_blob_size != cache->driver_keys_blob_size ||\n"
        "       hdr.data_size == 0 || hdr.data_size > A740_DC_MAX_DATA) {\n"
        "      CloseHandle(hf);\n"
        "      return NULL;\n"
        "   }\n"
        "   if (hdr.driver_blob_size > 0) {\n"
        "      uint8_t *drv = (uint8_t *)malloc(hdr.driver_blob_size);\n"
        "      if (!drv || !ReadFile(hf, drv, hdr.driver_blob_size, &rd, NULL) ||\n"
        "          rd != hdr.driver_blob_size || memcmp(drv, cache->driver_keys_blob, hdr.driver_blob_size) != 0) {\n"
        "         free(drv);\n"
        "         CloseHandle(hf);\n"
        "         return NULL;\n"
        "      }\n"
        "      free(drv);\n"
        "   }\n"
        "   uint8_t *data = (uint8_t *)malloc(hdr.data_size);\n"
        "   if (!data || !ReadFile(hf, data, hdr.data_size, &rd, NULL) || rd != hdr.data_size) {\n"
        "      free(data);\n"
        "      CloseHandle(hf);\n"
        "      return NULL;\n"
        "   }\n"
        "   CloseHandle(hf);\n"
        "   uint32_t crc = util_hash_crc32(cache->driver_keys_blob, cache->driver_keys_blob_size);\n"
        "   crc ^= util_hash_crc32(data, hdr.data_size);\n"
        "   if (crc != hdr.crc32) {\n"
        "      free(data);\n"
        "      return NULL;\n"
        "   }\n"
        "   if (size) *size = hdr.data_size;\n"
        "   return data;\n"
        "}\n\n"
        "bool disk_cache_load_cache_index_foz(void *m, struct disk_cache *c) { (void)m; (void)c; return false; }\n"
        "bool disk_cache_write_item_to_disk_foz(struct disk_cache_put_job *j) { (void)j; return false; }\n"
        "void *disk_cache_load_item_foz(struct disk_cache *c, const cache_key k, size_t *s) { (void)c; (void)k; (void)s; return NULL; }\n"
        "bool disk_cache_db_load_cache_index(void *m, struct disk_cache *c) { (void)m; (void)c; return false; }\n"
        "bool disk_cache_db_write_item_to_disk(struct disk_cache_put_job *j) { (void)j; return false; }\n"
        "void *disk_cache_db_load_item(struct disk_cache *c, const cache_key k, size_t *s) { (void)c; (void)k; (void)s; return NULL; }\n",
        "src/util/disk_cache_os.c: implement atomic CRC32-verified Windows Disk Shader Cache (Mesa 27.0 BLAKE3 keys)",
    )

    # =========================================================================
    # 6. Freedreno Common / IR3 / NIR / SPIR-V / Vulkan Runtime fixes
    # =========================================================================

    # 6a. src/freedreno/common/freedreno_common.h: LLVM 23 libc++ fix
    replace_once(
        root / "src/freedreno/common/freedreno_common.h",
        "   using underlying = typename std::underlying_type_t<E>;\n",
        "   using underlying = typename std::underlying_type<E>::type;\n",
        "src/freedreno/common/freedreno_common.h: fix typename std::underlying_type_t for LLVM 23 libc++",
    )

    # 6b. src/freedreno/common/freedreno_rd_output.{h,c}: build cleanly without zlib
    rd_out_h = root / "src/freedreno/common/freedreno_rd_output.h"
    replace_once(
        rd_out_h,
        "#include <zlib.h>\n",
        "#include <limits.h>\n"
        "#ifdef HAVE_ZLIB\n"
        "#include <zlib.h>\n"
        "#endif\n",
        "src/freedreno/common/freedreno_rd_output.h: guard <zlib.h> with HAVE_ZLIB",
    )
    replace_once(
        rd_out_h,
        "   gzFile file;\n",
        "#ifdef HAVE_ZLIB\n"
        "   gzFile file;\n"
        "#else\n"
        "   void *file;\n"
        "#endif\n",
        "src/freedreno/common/freedreno_rd_output.h: replace gzFile with void * when !HAVE_ZLIB",
    )
    rd_out_c = root / "src/freedreno/common/freedreno_rd_output.c"
    rd_out_txt = rd_out_c.read_text(encoding="utf-8")
    if "#ifndef HAVE_ZLIB" not in rd_out_txt:
        rd_out_c.write_text(
            "#ifndef HAVE_ZLIB\n"
            "#include \"freedreno_rd_output.h\"\n"
            "#include <string.h>\n"
            "struct fd_rd_dump_env fd_rd_dump_env;\n"
            "void fd_rd_dump_env_init(void) { memset(&fd_rd_dump_env, 0, sizeof(fd_rd_dump_env)); }\n"
            "void fd_rd_output_init(struct fd_rd_output *o, const char *n) { (void)n; memset(o, 0, sizeof(*o)); o->trigger_fd = -1; }\n"
            "void fd_rd_output_fini(struct fd_rd_output *o) { (void)o; }\n"
            "bool fd_rd_output_begin(struct fd_rd_output *o, uint32_t f, uint32_t s) { (void)o; (void)f; (void)s; return false; }\n"
            "void fd_rd_output_write_section(struct fd_rd_output *o, enum rd_sect_type t, const void *b, int s) { (void)o; (void)t; (void)b; (void)s; }\n"
            "void fd_rd_output_end(struct fd_rd_output *o) { (void)o; }\n"
            "#else\n"
            + rd_out_txt
            + "\n#endif\n",
            encoding="utf-8",
        )
        print("[OK] src/freedreno/common/freedreno_rd_output.c: stub RD dump when !HAVE_ZLIB")
    else:
        print("[already] src/freedreno/common/freedreno_rd_output.c: stub RD dump when !HAVE_ZLIB")

    # 6c. src/freedreno/ir3/instr-a3xx.h: avoid COFF weak symbol issue under FD_WDDM
    replace_once(
        root / "src/freedreno/ir3/instr-a3xx.h",
        "                        const char *func) __attribute__((weak)) __attribute__((__noreturn__));\n",
        "#ifdef FD_WDDM\n"
        "                        const char *func) __attribute__((__noreturn__));\n"
        "#else\n"
        "                        const char *func) __attribute__((weak)) __attribute__((__noreturn__));\n"
        "#endif\n",
        "src/freedreno/ir3/instr-a3xx.h: drop weak attribute on ir3_assert_handler under FD_WDDM",
    )

    # 6d. src/vulkan/runtime/vk_image.h: expose drm_format_mod under FD_WDDM
    replace_once(
        root / "src/vulkan/runtime/vk_image.h",
        "#if DETECT_OS_LINUX || DETECT_OS_BSD\n"
        "   /* VK_EXT_drm_format_modifier",
        "#if DETECT_OS_LINUX || DETECT_OS_BSD || defined(FD_WDDM)\n"
        "   /* VK_EXT_drm_format_modifier",
        "src/vulkan/runtime/vk_image.h: enable vk_image.drm_format_mod under FD_WDDM",
    )

    # 6e. src/compiler/nir/nir_opt_varyings.c: keep ARM64X stack frames under 16 KiB Windows limit
    nov_c = root / "src/compiler/nir/nir_opt_varyings.c"
    nov_txt = nov_c.read_text(encoding="utf-8")
    nov_changed = False
    for fn in (
        "static bool\ntry_move_postdominator(",
        "static bool\nbackward_inter_shader_code_motion(",
        "static void\ncompact_varyings(",
        "static void\ndeduplicate_outputs(",
        "static void\npropagate_uniform_expressions(",
    ):
        if fn in nov_txt and ("__attribute__((noinline)) " + fn) not in nov_txt:
            nov_txt = nov_txt.replace(fn, "__attribute__((noinline)) " + fn, 1)
            nov_changed = True
    if nov_changed:
        nov_c.write_text(nov_txt, encoding="utf-8")
        print("[OK] src/compiler/nir/nir_opt_varyings.c: mark 5 large pass helpers noinline")
    else:
        print("[already] src/compiler/nir/nir_opt_varyings.c: mark 5 large pass helpers noinline")

    replace_once(
        nov_c,
        "   /* Gather the input loads used by the post-dominator using DFS. */\n"
        "   nir_intrinsic_instr *loads[NUM_SCALAR_SLOTS * 8];\n",
        "   /* Gather the input loads used by the post-dominator using DFS. */\n"
        "   nir_intrinsic_instr **loads = malloc(sizeof(*loads) * NUM_SCALAR_SLOTS * 8);\n"
        "   if (!loads)\n"
        "      return false;\n",
        "src/compiler/nir/nir_opt_varyings.c: heap-allocate loads[] in try_move_postdominator",
    )
    replace_once(
        nov_c,
        "      if (block != store->instr.block)\n"
        "         return false;\n",
        "      if (block != store->instr.block) {\n"
        "         free(loads);\n"
        "         return false;\n"
        "      }\n",
        "src/compiler/nir/nir_opt_varyings.c: free loads on block mismatch in try_move_postdominator",
    )
    replace_once(
        nov_c,
        "        !(nir_op_infos[nir_instr_as_alu(postdom)->op].output_type & nir_type_float)))\n"
        "      return false;\n",
        "        !(nir_op_infos[nir_instr_as_alu(postdom)->op].output_type & nir_type_float))) {\n"
        "      free(loads);\n"
        "      return false;\n"
        "   }\n",
        "src/compiler/nir/nir_opt_varyings.c: free loads on non-float convergent exit in try_move_postdominator",
    )
    replace_once(
        nov_c,
        "   *progress |= nir_progress_producer | nir_progress_consumer;\n"
        "   return true;\n"
        "}\n",
        "   *progress |= nir_progress_producer | nir_progress_consumer;\n"
        "   free(loads);\n"
        "   return true;\n"
        "}\n",
        "src/compiler/nir/nir_opt_varyings.c: free loads on success return in try_move_postdominator",
    )
    replace_once(
        nov_c,
        "   struct {\n"
        "      nir_def *def;\n"
        "      nir_intrinsic_instr *first_load;\n"
        "   } movable_loads[NUM_SCALAR_SLOTS];\n",
        "   struct {\n"
        "      nir_def *def;\n"
        "      nir_intrinsic_instr *first_load;\n"
        "   } *movable_loads = calloc(NUM_SCALAR_SLOTS, sizeof(*movable_loads));\n"
        "   if (!movable_loads)\n"
        "      return false;\n",
        "src/compiler/nir/nir_opt_varyings.c: heap-allocate movable_loads[] in backward_inter_shader_code_motion",
    )
    replace_once(
        nov_c,
        "      assert(num_movable_loads < ARRAY_SIZE(movable_loads));\n",
        "      assert(num_movable_loads < NUM_SCALAR_SLOTS);\n",
        "src/compiler/nir/nir_opt_varyings.c: update ARRAY_SIZE(movable_loads) after heap alloc",
    )
    replace_once(
        nov_c,
        "   if (!num_movable_loads)\n"
        "      return false;\n",
        "   if (!num_movable_loads) {\n"
        "      free(movable_loads);\n"
        "      return false;\n"
        "   }\n",
        "src/compiler/nir/nir_opt_varyings.c: free movable_loads on empty return",
    )
    replace_once(
        nov_c,
        "            ralloc_free(postdom_state);\n"
        "            return true;\n"
        "         }\n\n"
        "         movable_postdom->pass_flags |= FLAG_POST_DOMINATOR_PROCESSED;\n"
        "      }\n"
        "   }\n\n"
        "   ralloc_free(postdom_state);\n"
        "   return false;\n",
        "            ralloc_free(postdom_state);\n"
        "            free(movable_loads);\n"
        "            return true;\n"
        "         }\n\n"
        "         movable_postdom->pass_flags |= FLAG_POST_DOMINATOR_PROCESSED;\n"
        "      }\n"
        "   }\n\n"
        "   ralloc_free(postdom_state);\n"
        "   free(movable_loads);\n"
        "   return false;\n",
        "src/compiler/nir/nir_opt_varyings.c: free movable_loads on all exits",
    )

    # 6f. src/compiler/spirv/vtn_cfg.c: NULL SSA call param guard
    vtn_cfg_c = root / "src/compiler/spirv/vtn_cfg.c"
    replace_once(
        vtn_cfg_c,
        "   } else if (glsl_type_is_vector_or_scalar(value->type)) {\n"
        "      call->params[(*param_idx)++] = nir_src_for_ssa(value->def);\n"
        "   } else {\n",
        "   } else if (glsl_type_is_vector_or_scalar(value->type)) {\n"
        "      nir_def *def = value->def;\n"
        "      if (!def) {\n"
        "         def = nir_imm_zero(&b->nb, glsl_get_vector_elements(value->type),\n"
        "                            glsl_get_bit_size(value->type));\n"
        "      }\n"
        "      call->params[(*param_idx)++] = nir_src_for_ssa(def);\n"
        "   } else {\n",
        "src/compiler/spirv/vtn_cfg.c: guard NULL value->def in vtn_ssa_value_add_to_call_params",
    )
    replace_once(
        vtn_cfg_c,
        "   for (unsigned i = 0; i < vtn_callee->type->length; i++) {\n"
        "      vtn_ssa_value_add_to_call_params(b, vtn_ssa_value(b, w[4 + i]),\n"
        "                                       call, &param_idx);\n"
        "   }\n"
        "   assert(param_idx == call->num_params);\n",
        "   for (unsigned i = 0; i < vtn_callee->type->length; i++) {\n"
        "      vtn_ssa_value_add_to_call_params(b, vtn_ssa_value(b, w[4 + i]),\n"
        "                                       call, &param_idx);\n"
        "   }\n"
        "   for (unsigned i = 0; i < call->num_params; i++) {\n"
        "      const struct glsl_type *type = call->callee->params[i].type;\n"
        "      if (!call->params[i].ssa && glsl_type_is_vector_or_scalar(type)) {\n"
        "         call->params[i] = nir_src_for_ssa(nir_imm_zero(\n"
        "            &b->nb, glsl_get_vector_elements(type), glsl_get_bit_size(type)));\n"
        "      }\n"
        "   }\n"
        "   assert(param_idx == call->num_params);\n",
        "src/compiler/spirv/vtn_cfg.c: fill missing vector/scalar SSA call params with zero",
    )

    # =========================================================================
    # 7. Windows WSI: Turnip tu_wsi.{h,cc} + wsi_common_win32.cpp
    #    (Zero-copy D3D11 DXGI Flip-Model swapchain + clean GDI DIB fallback)
    # =========================================================================
    replace_once(
        root / "src/freedreno/vulkan/tu_wsi.h",
        "#if defined(VK_USE_PLATFORM_WAYLAND_KHR) || \\\n"
        "    defined(VK_USE_PLATFORM_XCB_KHR) || \\\n"
        "    defined(VK_USE_PLATFORM_XLIB_KHR) || \\\n"
        "    defined(VK_USE_PLATFORM_DISPLAY_KHR)\n",
        "#if defined(VK_USE_PLATFORM_WAYLAND_KHR) || \\\n"
        "    defined(VK_USE_PLATFORM_XCB_KHR) || \\\n"
        "    defined(VK_USE_PLATFORM_XLIB_KHR) || \\\n"
        "    defined(VK_USE_PLATFORM_DISPLAY_KHR) || \\\n"
        "    defined(VK_USE_PLATFORM_WIN32_KHR)\n",
        "src/freedreno/vulkan/tu_wsi.h: include VK_USE_PLATFORM_WIN32_KHR in TU_USE_WSI_PLATFORM",
    )

    tu_wsi_cc = root / "src/freedreno/vulkan/tu_wsi.cc"
    replace_once(
        tu_wsi_cc,
        "#include \"wsi_common_drm.h\"\n",
        "#ifndef _WIN32\n"
        "#include \"wsi_common_drm.h\"\n"
        "#endif\n",
        "src/freedreno/vulkan/tu_wsi.cc: guard wsi_common_drm.h on _WIN32",
    )
    replace_once(
        tu_wsi_cc,
        "#ifdef HAVE_LIBDRM\n"
        "   VK_FROM_HANDLE(tu_physical_device, pdevice, physicalDevice);\n"
        "   return wsi_common_drm_devices_equal(fd, pdevice->local_fd);\n",
        "#if defined(HAVE_LIBDRM) && !defined(_WIN32)\n"
        "   VK_FROM_HANDLE(tu_physical_device, pdevice, physicalDevice);\n"
        "   return wsi_common_drm_devices_equal(fd, pdevice->local_fd);\n",
        "src/freedreno/vulkan/tu_wsi.cc: return true in tu_wsi_can_present_on_device on _WIN32",
    )
    replace_once(
        tu_wsi_cc,
        "   physical_device->wsi_device.supports_modifiers = true;\n",
        "#ifdef _WIN32\n"
        "   physical_device->wsi_device.supports_modifiers = false;\n"
        "#else\n"
        "   physical_device->wsi_device.supports_modifiers = true;\n"
        "#endif\n",
        "src/freedreno/vulkan/tu_wsi.cc: disable DRM modifiers in Win32 WSI",
    )

    # The physical device's local_fd belongs to enumeration. BOs live on
    # the logical device opened by msm_device_init.
    replace_once(
        tu_wsi_cc,
        '#include "tu_device.h"\n',
        """#include "tu_device.h"

#ifdef FD_WDDM
extern "C" int tu_wsi_wddm_fd(VkDevice device);
extern "C" int
tu_wsi_wddm_fd(VkDevice device)
{
   VK_FROM_HANDLE(tu_device, dev, device);
   return dev->fd;
}
#endif
""",
        "Turnip: expose the logical WDDM channel to Win32 WSI",
    )

    # A throttle fence is reused. Its handle alone cannot identify a submit.
    # Win32 hands off each image under async_lock, then returns it under
    # acquire_mutex. Only the owner may access its current generation.
    wsi_common = root / "src/vulkan/wsi/wsi_common.c"
    # Cache only positive observations on private Windows fences. Vulkan
    # requires host synchronization of reset with all users of the fence.
    # A DRM handle can be recycled or moved, so it is not a cache key.
    vk_fence = root / "src/vulkan/runtime/vk_fence.c"
    replace_once(
        root / "src/vulkan/runtime/vk_fence.h",
        "   struct vk_sync *temporary;\n",
        """   struct vk_sync *temporary;
#if defined(FD_WDDM) && defined(_WIN32)
   int wddm_complete;
#endif
""",
        "WDDM: keep completion state on each zero-initialized VkFence",
    )
    replace_once(
        vk_fence,
        "      vk_fence_reset_temporary(device, fence);\n\n      VkResult result = vk_sync_reset",
        """#if defined(FD_WDDM) && defined(_WIN32)
      __atomic_store_n(&fence->wddm_complete, 0, __ATOMIC_RELEASE);
#endif
      vk_fence_reset_temporary(device, fence);

      VkResult result = vk_sync_reset""",
        "WDDM: invalidate cached completion even when reset fails",
    )
    replace_once(
        vk_fence,
        "VKAPI_ATTR VkResult VKAPI_CALL\nvk_common_GetFenceStatus(",
        """#if defined(FD_WDDM) && defined(_WIN32)
static VkResult
wddm_wait_fence(struct vk_device *device, struct vk_fence *fence, uint64_t deadline)
{
   /* Concurrent status readers are allowed. Never remember a timeout,
    * pending payload, temporary acquire sync or externally mutable fence. */
   bool cache = !fence->temporary && !fence->permanent.flags;
   if (cache && __atomic_load_n(&fence->wddm_complete, __ATOMIC_ACQUIRE))
      return VK_SUCCESS;
   VkResult result = vk_sync_wait(device, vk_fence_get_active_sync(fence),
                                  0, VK_SYNC_WAIT_COMPLETE, deadline);
   if (cache && result == VK_SUCCESS)
      __atomic_store_n(&fence->wddm_complete, 1, __ATOMIC_RELEASE);
   return result;
}
#endif

VKAPI_ATTR VkResult VKAPI_CALL
vk_common_GetFenceStatus(""",
        "WDDM: share successful private fence waits across status readers",
    )
    replace_once(
        vk_fence,
        """   VkResult result = vk_sync_wait(device, vk_fence_get_active_sync(fence),
                                  0 /* wait_value */,
                                  VK_SYNC_WAIT_COMPLETE,
                                  0 /* abs_timeout_ns */);
""",
        """#if defined(FD_WDDM) && defined(_WIN32)
   VkResult result = wddm_wait_fence(device, fence, 0);
#else
   VkResult result = vk_sync_wait(device, vk_fence_get_active_sync(fence),
                                  0 /* wait_value */,
                                  VK_SYNC_WAIT_COMPLETE,
                                  0 /* abs_timeout_ns */);
#endif
""",
        "WDDM: reuse completed private fence polls",
    )
    replace_once(
        vk_fence,
        "   STACK_ARRAY(struct vk_sync_wait, waits, fenceCount);\n",
        """#if defined(FD_WDDM) && defined(_WIN32)
   if (fenceCount == 1) {
      VK_FROM_HANDLE(vk_fence, fence, pFences[0]);
      VkResult waited = wddm_wait_fence(device, fence, abs_timeout_ns);
      VkResult status = vk_device_check_status(device);
      return status == VK_SUCCESS ? waited : status;
   }
#endif
   STACK_ARRAY(struct vk_sync_wait, waits, fenceCount);
""",
        "WDDM: preserve device status checks and batched wait-any/all",
    )
    replace_once(
        wsi_common,
        '#include "vk_sync_dummy.h"\n',
        '#include "vk_sync_dummy.h"\n#ifdef FD_WDDM\n#include "vk_drm_syncobj.h"\n#endif\n',
        "WSI: identify Turnip DRM payloads",
    )
    replace_once(
        root / "src/vulkan/wsi/wsi_common_private.h",
        "   bool acquired;\n   uint64_t present_serial;\n",
        """   bool acquired;
   uint64_t present_serial;
#ifdef FD_WDDM
   VkFence wddm_materialized;
   uint64_t wddm_serial;
   bool wddm_complete;
#endif
""",
        "WSI: tag materialized throttle fences with their per-image present serial",
    )
    replace_once(
        wsi_common,
        "/* You can treat this like vkQueueSubmit2() except that it doesn't obey the\n",
        """static bool
wsi_can_copy_payloads(const struct wsi_device *wsi, const struct vk_queue *queue,
                      const VkSubmitInfo2 *info)
{
   return !wsi->disable_unordered_submits &&
          info->commandBufferInfoCount == 0 &&
          queue->base.device->copy_sync_payloads != NULL;
}

#ifdef FD_WDDM
/* The sole destination is a newly created or reset per-image throttle.
 * Exchange private DRM handles, as in vk_drm_syncobj_move, without another
 * reset. The producer can immediately reuse its now-unsignaled semaphore.
 * Never exchange shared, temporary or timeline payloads. */
static bool
wsi_wddm_take_binary(struct vk_device *dev, VkSemaphore semaphore,
                     VkFence fence, VkResult *result)
{
   VK_FROM_HANDLE(vk_semaphore, src, semaphore);
   VK_FROM_HANDLE(vk_fence, dst, fence);
   if (dev->copy_sync_payloads != vk_drm_syncobj_copy_payloads ||
       src->type != VK_SEMAPHORE_TYPE_BINARY || src->temporary || dst->temporary ||
       src->permanent.flags || dst->permanent.flags ||
       src->permanent.type != dst->permanent.type ||
       !vk_sync_type_is_drm_syncobj(src->permanent.type))
      return false;

   /* Immediate submits have already installed the binary payload. With
    * deferred or threaded submission retain Mesa's materialization wait.
    * An error must not consume the semaphore or retry via the copy path. */
   *result = vk_device_is_lost(dev) ? VK_ERROR_DEVICE_LOST : VK_SUCCESS;
   if (*result == VK_SUCCESS && dev->submit_mode != VK_QUEUE_SUBMIT_MODE_IMMEDIATE)
      *result = vk_sync_wait(dev, &src->permanent, 0, VK_SYNC_WAIT_PENDING, UINT64_MAX);
   if (*result == VK_SUCCESS) {
      struct vk_drm_syncobj *from = vk_sync_as_drm_syncobj(&src->permanent);
      struct vk_drm_syncobj *to = vk_sync_as_drm_syncobj(&dst->permanent);
      SWAP(from->syncobj, to->syncobj);
   }
   return true;
}
#endif

/* You can treat this like vkQueueSubmit2() except that it doesn't obey the
""",
        "WSI: share the exact unordered payload-copy predicate",
    )
    replace_once(
        wsi_common,
        """   if (!wsi->disable_unordered_submits &&
       info->commandBufferInfoCount == 0 &&
       queue->base.device->copy_sync_payloads != NULL) {
""",
        "   if (wsi_can_copy_payloads(wsi, queue, info)) {\n",
        "WSI: use the shared predicate in wsi_queue_submit2_unordered",
    )
    replace_once(
        wsi_common,
        "   /* First, do the throttle waits, creating the throttle fences if needed */\n",
        """#ifdef FD_WDDM
   bool wddm_payload_ready = false;
#endif
   /* First, do the throttle waits, creating the throttle fences if needed */
""",
        "WSI: start every present without a materialization guarantee",
    )
    replace_once(
        wsi_common,
        "      if (swapchain->fences[image_index] == VK_NULL_HANDLE) {\n",
        """#ifdef FD_WDDM
      struct wsi_image *image = swapchain->get_wsi_image(swapchain, image_index);
      VK_FROM_HANDLE(vk_fence, throttle, swapchain->fences[image_index]);
      const bool completed = throttle && image->wddm_complete &&
         image->wddm_materialized == swapchain->fences[image_index] &&
         image->wddm_serial == image->present_serial &&
         !throttle->temporary && !throttle->permanent.flags;
      /* Consume the proof even on wait/reset failure. */
      image->wddm_materialized = VK_NULL_HANDLE;
      image->wddm_complete = false;
#endif
      if (swapchain->fences[image_index] == VK_NULL_HANDLE) {
""",
        "WSI: invalidate the previous throttle generation before create/reset",
    )
    replace_once(
        wsi_common,
        """         results[i] = wsi->WaitForFences(vk_device_to_handle(dev),
                                         1, &swapchain->fences[image_index],
                                         true, ~0ull);
""",
        """#ifdef FD_WDDM
         /* Keep vk_common_WaitForFences' device-loss check and always reset. */
         if (completed)
            results[i] = vk_device_check_status(dev);
         else
#endif
            results[i] = wsi->WaitForFences(vk_device_to_handle(dev),
                                            1, &swapchain->fences[image_index],
                                            true, ~0ull);
""",
        "WSI: reuse only a successful async COMPLETE for this throttle generation",
    )
    replace_once(
        wsi_common,
        "      VkResult result = wsi_queue_submit2_unordered(wsi, queue, &submit_info,\n",
        """      VkResult result;
#ifdef FD_WDDM
      /* Inspect imports before vk_device_copy_semaphore_payloads consumes
       * temporary payloads. Only track a direct signal or one private binary
       * transfer to the sole internal fence. Queue submits need their own wait.
       */
      if (!wsi->sw && pPresentInfo->swapchainCount == 1 && results[0] == VK_SUCCESS &&
          fence_count == 1 && !signal_semaphore_count &&
          submit_info.waitSemaphoreInfoCount <= 1 &&
          wsi_can_copy_payloads(wsi, queue, &submit_info)) {
         wddm_payload_ready = true;
         if (submit_info.waitSemaphoreInfoCount) {
            VK_FROM_HANDLE(vk_semaphore, sem, semaphore_wait_infos[0].semaphore);
            wddm_payload_ready = sem->type == VK_SEMAPHORE_TYPE_BINARY &&
                                 !sem->temporary && !sem->permanent.flags;
         }
      }
      if (!(wddm_payload_ready && submit_info.waitSemaphoreInfoCount == 1 &&
            wsi_wddm_take_binary(dev, semaphore_wait_infos[0].semaphore, fences[0], &result)))
#endif
         result = wsi_queue_submit2_unordered(wsi, queue, &submit_info,
""",
        "WSI: exclude GPU work, imported waits, additional signals and present fences",
    )
    replace_once(
        wsi_common,
        "      image->present_serial = ++swapchain->present_serial;\n",
        """      image->present_serial = ++swapchain->present_serial;
#ifdef FD_WDDM
      /* Reached only after successful signal, transfer or move to this fence.
       */
      if (wddm_payload_ready && swapchain->blit.type == WSI_SWAPCHAIN_NO_BLIT &&
          swapchain->present_mode != VK_PRESENT_MODE_FIFO_KHR) {
         VK_FROM_HANDLE(vk_fence, throttle, swapchain->fences[image_index]);
         if (!throttle->temporary && !throttle->permanent.flags) {
            image->wddm_materialized = swapchain->fences[image_index];
            image->wddm_serial = image->present_serial;
         }
      }
#endif
""",
        "WSI: publish the direct payload only after successful submission",
    )

    wsi_win32 = root / "src/vulkan/wsi/wsi_common_win32.cpp"
    replace_once(
        wsi_win32,
        "#include <dxgi1_4.h>\n"
        "#include <directx/d3d12.h>\n",
        "#include <dxgi1_4.h>\n"
        "#include <d3d11.h>\n"
        "#include <directx/d3d12.h>\n"
        "#ifdef FD_WDDM\n"
        "#include \"util/os_time.h\"\n"
        "#include \"vk_device.h\"\n"
        "#include \"vk_fence.h\"\n"
        "#include \"vk_sync.h\"\n"
        """#include "topazgpu_escape.h"
#define A740_WSI_SHELL_MAX_BUFFERS 16u
extern "C" int tu_wsi_wddm_fd(VkDevice device);
struct a740_present {
   uint32_t image_index;
   uint64_t present_serial;
   VkFence fence;
   uint32_t gem_bo;
   VkPresentModeKHR mode;
};
"""
        "#endif\n",
        "src/vulkan/wsi/wsi_common_win32.cpp: include <d3d11.h> and vk_sync headers for zero-copy WSI shell",
    )
    replace_once(
        wsi_win32,
        "   struct {\n"
        "      ID3D12Resource *swapchain_res;\n"
        "   } dxgi;\n",
        "   struct {\n"
        "      ID3D12Resource *swapchain_res;\n"
        "   } dxgi;\n"
        "#ifdef FD_WDDM\n"
        "   struct {\n"
        "      uint32_t gem_bo;\n"
        "      bool presented;\n"
        "      HANDLE idle_event;\n"
        "      bool idle_pending;\n"
        "      uint32_t idle_result;\n"
        "   } wddm;\n"
        "#endif\n",
        "src/vulkan/wsi/wsi_common_win32.cpp: track direct Turnip scanout BO per swapchain image",
    )
    replace_once(
        wsi_win32,
        "   HWND wnd;\n"
        "   HDC chain_dc;\n",
        "   HWND wnd;\n"
        "   HDC chain_dc;\n"
        "#ifdef FD_WDDM\n"
        "   struct {\n"
        "      HMODULE d3d11_mod;\n"
        "      HMODULE umd_mod;\n"
        "      bool umd_mod_owned;\n"
        "      ID3D11Device *dev;\n"
        "      ID3D11DeviceContext *ctx;\n"
        "      IDXGISwapChain *sc;\n"
        "      UINT sc_flags;\n"
        "      struct a740_wsi_shell_hook *shell;\n"
        "      uint32_t scanout_pitch;\n"
        "      uint32_t scanout_size;\n"
        "      uint32_t scanout_off;\n"
        "      uint32_t scanout_alloc_flags;\n"
        "      uint32_t created_images;\n"
        "      uint32_t gem_bos[A740_WSI_SHELL_MAX_BUFFERS];\n"
        "      bool active;\n"
        "      CRITICAL_SECTION async_lock;\n"
        "      CONDITION_VARIABLE async_cv_work;\n"
        "      CONDITION_VARIABLE async_cv_done;\n"
        "      HANDLE async_thread;\n"
        "      bool async_init;\n"
        "      bool async_stop;\n"
        "      int fd;\n"
        "      bool occluded;\n"
        "      a740_present jobs[2];\n"
        "      unsigned head, occupied, depth;\n"
        "   } d3d11;\n"
        "   uint32_t next_image_index;\n"
        "#endif\n",
        "src/vulkan/wsi/wsi_common_win32.cpp: add zero-copy WSI Present-Only shell swapchain state",
    )
    replace_once(
        wsi_win32,
        "   } else {\n"
        "      caps->surfaceCapabilities.minImageCount = 1;\n"
        "      /* Software callbacke, there is no real maximum */\n"
        "      caps->surfaceCapabilities.maxImageCount = 0;\n"
        "   }\n",
        "   } else {\n"
        "#ifdef FD_WDDM\n"
        "      caps->surfaceCapabilities.minImageCount = wsi_device->sw ? 1 : 3;\n"
        "      caps->surfaceCapabilities.maxImageCount = wsi_device->sw ? 0 : A740_WSI_SHELL_MAX_BUFFERS;\n"
        "#else\n"
        "      caps->surfaceCapabilities.minImageCount = 1;\n"
        "      caps->surfaceCapabilities.maxImageCount = 0;\n"
        "#endif\n"
        "   }\n",
        "src/vulkan/wsi/wsi_common_win32.cpp: advertise the WDDM shell's 3 to 16 images",
    )
    replace_once(
        wsi_win32,
        "   if (wsi_device->sw || !wsi_device->win32.get_d3d12_command_queue) {\n"
        "      array = present_modes_gdi;\n"
        "      array_size = ARRAY_SIZE(present_modes_gdi);\n"
        "   } else {\n"
        "      array = present_modes_dxgi;\n"
        "      array_size = ARRAY_SIZE(present_modes_dxgi);\n"
        "   }\n",
        "#ifdef FD_WDDM\n"
        "   if (!wsi_device->sw) {\n"
        "      array = present_modes_dxgi;\n"
        "      array_size = ARRAY_SIZE(present_modes_dxgi);\n"
        "   } else\n"
        "#endif\n"
        "   if (wsi_device->sw || !wsi_device->win32.get_d3d12_command_queue) {\n"
        "      array = present_modes_gdi;\n"
        "      array_size = ARRAY_SIZE(present_modes_gdi);\n"
        "   } else {\n"
        "      array = present_modes_dxgi;\n"
        "      array_size = ARRAY_SIZE(present_modes_dxgi);\n"
        "   }\n",
        "src/vulkan/wsi/wsi_common_win32.cpp: expose IMMEDIATE/MAILBOX/FIFO present modes on FD_WDDM",
    )
    replace_once(
        wsi_win32,
        "static VkResult\n"
        "wsi_win32_image_init(VkDevice device_h,\n",
        "#ifdef FD_WDDM\n"
        "/* Must stay binary-identical to A740WsiShellHook in Adreno740-D3D11-DXVK/a740_d11_abi.h */\n"
        "#define A740_WSI_SHELL_MAGIC       0xA7405753u\n"
        "#define A740_WSI_SHELL_VERSION     1u\n\n"
        "struct a740_wsi_shell_hook {\n"
        "   uint32_t magic;\n"
        "   uint32_t version;\n"
        "   uint32_t struct_size;\n"
        "   uint32_t width;\n"
        "   uint32_t height;\n"
        "   uint32_t pitch;\n"
        "   uint32_t size;\n"
        "   uint32_t bo_offset;\n"
        "   uint32_t bo_count;\n"
        "   uint32_t alloc_cursor;\n"
        "   volatile int32_t current_slot;\n"
        "   uint32_t gem_bo[A740_WSI_SHELL_MAX_BUFFERS];\n"
        "   uint32_t alloc_flags;\n"
        "};\n\n"
        "typedef void (__cdecl *PFN_A740D11SetWsiShell)(struct a740_wsi_shell_hook *hook);\n\n"
        "static const GUID WSI_IID_IDXGIDevice = {\n"
        "   0x54ec77fa, 0x1377, 0x44e6, {0x8c, 0x32, 0x88, 0xfd, 0x5f, 0x44, 0xc8, 0x4c}\n"
        "};\n"
        "static const GUID WSI_IID_IDXGIFactory = {\n"
        "   0x7b7166ec, 0x21c7, 0x44ae, {0xb2, 0x1a, 0xc9, 0xae, 0x32, 0x1a, 0xe3, 0x69}\n"
        "};\n\n"
        "static DXGI_FORMAT\n"
        "wsi_win32_vk_to_dxgi_format(VkFormat fmt, uint32_t *out_bpp)\n"
        "{\n"
        "   switch (fmt) {\n"
        "   case VK_FORMAT_B8G8R8A8_UNORM:\n"
        "   case VK_FORMAT_B8G8R8A8_SRGB:\n"
        "      if (out_bpp) *out_bpp = 4u;\n"
        "      return DXGI_FORMAT_B8G8R8A8_UNORM;\n"
        "   case VK_FORMAT_R8G8B8A8_UNORM:\n"
        "   case VK_FORMAT_R8G8B8A8_SRGB:\n"
        "      if (out_bpp) *out_bpp = 4u;\n"
        "      return DXGI_FORMAT_R8G8B8A8_UNORM;\n"
        "   case VK_FORMAT_A2B10G10R10_UNORM_PACK32:\n"
        "      if (out_bpp) *out_bpp = 4u;\n"
        "      return DXGI_FORMAT_R10G10B10A2_UNORM;\n"
        "   case VK_FORMAT_R16G16B16A16_SFLOAT:\n"
        "      if (out_bpp) *out_bpp = 8u;\n"
        "      return DXGI_FORMAT_R16G16B16A16_FLOAT;\n"
        "   default:\n"
        "      if (out_bpp) *out_bpp = 4u;\n"
        "      return DXGI_FORMAT_B8G8R8A8_UNORM;\n"
        "   }\n"
        "}\n\n"
        "static void\n"
        "wsi_win32_populate_shell_hook(struct a740_wsi_shell_hook *sh,\n"
        "                              const struct wsi_win32_swapchain *chain,\n"
        "                              VkExtent2D extent, uint32_t num_images)\n"
        "{\n"
        "   memset(sh, 0, sizeof(*sh));\n"
        "   sh->magic        = A740_WSI_SHELL_MAGIC;\n"
        "   sh->version      = A740_WSI_SHELL_VERSION;\n"
        "   sh->struct_size  = (uint32_t)sizeof(*sh);\n"
        "   sh->width        = extent.width;\n"
        "   sh->height       = extent.height;\n"
        "   sh->pitch        = chain->d3d11.scanout_pitch;\n"
        "   sh->size         = chain->d3d11.scanout_size;\n"
        "   sh->bo_offset    = chain->d3d11.scanout_off;\n"
        "   sh->bo_count     = num_images;\n"
        "   sh->alloc_cursor = 0u;\n"
        "   sh->current_slot = 0;\n"
        "   for (uint32_t i = 0; i < num_images && i < A740_WSI_SHELL_MAX_BUFFERS; i++)\n"
        "      sh->gem_bo[i] = chain->d3d11.gem_bos[i];\n"
        "   sh->alloc_flags  = chain->d3d11.scanout_alloc_flags;\n"
        "}\n\n"
        "static void\n"
        "wsi_win32_set_image_idle(struct wsi_win32_swapchain *chain,\n"
        "                         struct wsi_win32_image *image);\n\n"
        "static inline void\n"
        "wsi_win32_set_status(struct wsi_win32_swapchain *chain, VkResult st)\n"
        "{\n"
        "   if (chain->d3d11.async_init)\n"
        "      EnterCriticalSection(&chain->d3d11.async_lock);\n"
        "   if (chain->status == VK_SUCCESS || st == VK_ERROR_DEVICE_LOST)\n"
        "      chain->status = st;\n"
        "   if (chain->d3d11.async_init)\n"
        "      LeaveCriticalSection(&chain->d3d11.async_lock);\n"
        "}\n\n"
        "static inline VkResult\n"
        "wsi_win32_get_status(struct wsi_win32_swapchain *chain)\n"
        "{\n"
        "   if (chain->d3d11.async_init) {\n"
        "      EnterCriticalSection(&chain->d3d11.async_lock);\n"
        "      VkResult st = chain->status;\n"
        "      LeaveCriticalSection(&chain->d3d11.async_lock);\n"
        "      return st;\n"
        "   }\n"
        "   return chain->status;\n"
        "}\n\n"
        """
/* V1 may block even with timeout_ms == 0. Only V1 needs a background
 * wait for finite acquires. Its event belongs to the image until teardown. */
static VOID CALLBACK
wsi_win32_wait_idle_cb(PTP_CALLBACK_INSTANCE instance, PVOID data)
{
   auto *image = static_cast<wsi_win32_image *>(data);
   auto &w = image->wddm;
   if (fd_wddm_wait_scanout_idle_v2(image->chain->d3d11.fd, w.gem_bo, 25, 0,
                                     image->base.present_serial, &w.idle_result))
      w.idle_result = TOPAZGPU_SCANOUT_DEVICE_LOST;
   SetEventWhenCallbackReturns(instance, w.idle_event);
}

static DWORD
wsi_win32_remaining_ms(uint64_t deadline)
{
   uint64_t now = os_time_get_nano();
   return now < deadline ? (DWORD)MIN2((deadline - now) / 1000000, 0xfffffffeULL) : 0;
}

static VkResult
wsi_win32_wait_scanout(wsi_win32_image *image, uint64_t timeout, uint64_t deadline)
{
   auto &w = image->wddm;
   if (!w.presented)
      return VK_SUCCESS;
   if (!w.gem_bo)
      return VK_ERROR_OUT_OF_DATE_KHR;

   const int fd = image->chain->d3d11.fd;
   const VkResult expired = timeout ? VK_TIMEOUT : VK_NOT_READY;
   for (;;) {
      uint32_t result;
      if (w.idle_pending) {
         DWORD ms = timeout == UINT64_MAX ? INFINITE : wsi_win32_remaining_ms(deadline);
         DWORD wait = WaitForSingleObject(w.idle_event, ms);
         if (wait == WAIT_TIMEOUT)
            return expired;
         if (wait != WAIT_OBJECT_0)
            return VK_ERROR_DEVICE_LOST;
         w.idle_pending = false;
         result = w.idle_result;
      } else {
         /* First poll with the real handle on unproven/legacy channels.
          * Only the old escape needs to be isolated from a finite deadline. */
         bool infinite = timeout == UINT64_MAX;
         DWORD ms = 0;
         if (infinite)
            ms = 25;
         else if (timeout && fd_wddm_has_scanout_v2(fd))
            ms = MIN2(wsi_win32_remaining_ms(deadline), 25u);
         if (fd_wddm_wait_scanout_idle_v2(fd, w.gem_bo, ms,
               ms ? 0 : TOPAZGPU_SCANOUT_F_POLL_ONLY, image->base.present_serial, &result))
            return VK_ERROR_DEVICE_LOST;
         if (!ms && result == TOPAZGPU_SCANOUT_BUSY && !fd_wddm_has_scanout_v2(fd)) {
            if (!w.idle_event)
               w.idle_event = CreateEventW(NULL, TRUE, FALSE, NULL);
            if (!w.idle_event || !ResetEvent(w.idle_event) ||
                !TrySubmitThreadpoolCallback(wsi_win32_wait_idle_cb, image, NULL))
               return VK_ERROR_OUT_OF_HOST_MEMORY;
            w.idle_pending = true;
            continue;
         }
      }
      switch (result) {
      case TOPAZGPU_SCANOUT_RETIRED:
         w.presented = false;
         return VK_SUCCESS;
      case TOPAZGPU_SCANOUT_BUSY:
      case TOPAZGPU_SCANOUT_TIMEOUT:
         if (!timeout || (timeout != UINT64_MAX && !wsi_win32_remaining_ms(deadline)))
            return expired;
         if (result == TOPAZGPU_SCANOUT_BUSY)
            SwitchToThread();
         break;
      case TOPAZGPU_SCANOUT_INVALID_ALLOC:
         return VK_ERROR_OUT_OF_DATE_KHR;
      default:
         return VK_ERROR_DEVICE_LOST;
      }
   }
}

static uint32_t
wsi_win32_current_slot(wsi_win32_swapchain *chain)
{
   return (uint32_t)InterlockedCompareExchange(
      (volatile LONG *)&chain->d3d11.shell->current_slot, 0, 0);
}

/* No ResizeBuffers or fence reset is possible while the job owns its
 * image. The serial distinguishes successive uses of the same VkFence. */
static bool
wsi_win32_matches(wsi_win32_swapchain *chain, const a740_present &job)
{
   const auto &image = chain->images[job.image_index];
   return chain->d3d11.active && chain->d3d11.shell &&
          image.base.present_serial == job.present_serial &&
          chain->base.fences[job.image_index] == job.fence &&
          job.gem_bo && image.wddm.gem_bo == job.gem_bo &&
          chain->d3d11.shell->gem_bo[job.image_index] == job.gem_bo;
}

static VkResult
wsi_win32_d3d11_present_exec(wsi_win32_swapchain *chain, const a740_present &job)
{
   auto &d = chain->d3d11;
   auto &image = chain->images[job.image_index];
   if (!job.fence || !wsi_win32_matches(chain, job))
      return VK_ERROR_OUT_OF_DATE_KHR;

   VK_FROM_HANDLE(vk_fence, fence, job.fence);
   auto *dev = vk_device_from_handle(chain->base.device);
   const bool fifo = job.mode == VK_PRESENT_MODE_FIFO_KHR;
   int64_t start = fd_wddm_trace_begin();
   VkResult wr = vk_sync_wait(dev, vk_fence_get_active_sync(fence), 0,
                               fifo ? VK_SYNC_WAIT_PENDING : VK_SYNC_WAIT_COMPLETE,
                               os_time_get_absolute_timeout(500000000ULL));
   fd_wddm_trace_end(FD_WDDM_PRODUCER, start);
   if (wr != VK_SUCCESS)
      return wr == VK_ERROR_DEVICE_LOST ? wr : VK_ERROR_OUT_OF_DATE_KHR;
   if (!wsi_win32_matches(chain, job))
      return VK_ERROR_OUT_OF_DATE_KHR;
   if (d.async_init && !fifo && image.base.wddm_materialized == job.fence &&
       image.base.wddm_serial == job.present_serial &&
       !fence->temporary && !fence->permanent.flags)
      image.base.wddm_complete = true;

   // Drain pending producer fences after errors without flipping stale images.
   VkResult status = wsi_win32_get_status(chain);
   if (status != VK_SUCCESS)
      return status;

   if (d.occluded) {
      // An occluded Present need not rotate. Discard predictions until
      // the actual back buffer reaches the head again, after producer wait.
      if (wsi_win32_current_slot(chain) != job.image_index)
         return VK_SUCCESS;
      HRESULT test = d.sc->Present(0, DXGI_PRESENT_TEST);
      if (test == DXGI_STATUS_OCCLUDED)
         return VK_SUCCESS;
      if (test != S_OK)
         return test == DXGI_ERROR_DEVICE_REMOVED || test == DXGI_ERROR_DEVICE_RESET
                ? VK_ERROR_DEVICE_LOST : VK_ERROR_OUT_OF_DATE_KHR;
      d.occluded = false;
   }
   if (wsi_win32_current_slot(chain) != job.image_index)
      return VK_ERROR_OUT_OF_DATE_KHR;

   // Ordered MAILBOX uses Present(0, 0). Never skip a DXGI slot.
   UINT flags = job.mode == VK_PRESENT_MODE_IMMEDIATE_KHR &&
                (d.sc_flags & DXGI_SWAP_CHAIN_FLAG_ALLOW_TEARING)
              ? DXGI_PRESENT_ALLOW_TEARING : 0;
   start = fd_wddm_trace_begin();
   HRESULT hr = d.sc->Present(fifo ? 1 : 0, flags);
   if (hr == DXGI_ERROR_INVALID_CALL && flags && wsi_win32_matches(chain, job) &&
       wsi_win32_current_slot(chain) == job.image_index) {
      flags = 0;
      hr = d.sc->Present(0, 0);
   }
   fd_wddm_trace_end(flags ? FD_WDDM_TEARING : FD_WDDM_PRESENT, start);
   if (hr == DXGI_ERROR_DEVICE_REMOVED || hr == DXGI_ERROR_DEVICE_RESET)
      return VK_ERROR_DEVICE_LOST;
   if (!wsi_win32_matches(chain, job))
      return VK_ERROR_OUT_OF_DATE_KHR;
   uint32_t next = (job.image_index + 1) % chain->base.image_count;
   uint32_t actual = wsi_win32_current_slot(chain);
   if (hr == DXGI_STATUS_OCCLUDED) {
      d.occluded = true;
      if (actual == job.image_index)
         return VK_SUCCESS;
   } else if (hr != S_OK) {
      return VK_ERROR_OUT_OF_DATE_KHR;
   }
   image.wddm.presented = true;
   return actual == next ? VK_SUCCESS : VK_ERROR_OUT_OF_DATE_KHR;
}

static VkResult
wsi_win32_finish_present(wsi_win32_swapchain *chain, const a740_present &job)
{
   VkResult result = wsi_win32_d3d11_present_exec(chain, job);
   if (result != VK_SUCCESS)
      wsi_win32_set_status(chain, result);
   wsi_win32_set_image_idle(chain, &chain->images[job.image_index]);
   return result;
}

static DWORD WINAPI
wsi_win32_d3d11_async_worker(LPVOID arg)
{
   auto *chain = static_cast<wsi_win32_swapchain *>(arg);
   auto &d = chain->d3d11;
   EnterCriticalSection(&d.async_lock);
   for (;;) {
      while (!d.occupied && !d.async_stop)
         SleepConditionVariableCS(&d.async_cv_work, &d.async_lock, INFINITE);
      if (!d.occupied)
         break;
      // Keep the executing entry charged until Present and ownership return.
      const a740_present job = d.jobs[d.head];
      LeaveCriticalSection(&d.async_lock);
      wsi_win32_finish_present(chain, job);
      EnterCriticalSection(&d.async_lock);
      d.head = (d.head + 1) % ARRAY_SIZE(d.jobs);
      --d.occupied;
      WakeAllConditionVariable(&d.async_cv_done);
   }
   LeaveCriticalSection(&d.async_lock);
   return 0;
}

"""
        "static void\n"
        "wsi_win32_d3d11_async_start(struct wsi_win32_swapchain *chain, uint32_t num_images)\n"
        "{\n"
        "   if (chain->d3d11.async_init || num_images < 3u ||\n"
        "       (chain->base.present_mode != VK_PRESENT_MODE_IMMEDIATE_KHR &&\n"
        "        chain->base.present_mode != VK_PRESENT_MODE_MAILBOX_KHR))\n"
        "      return;\n"
        "   const char *sync_env = getenv(\"TOPAZ_WSI_SYNC_PRESENT\");\n"
        "   if (sync_env && sync_env[0] == '1')\n"
        "      return;\n"
        "   InitializeCriticalSection(&chain->d3d11.async_lock);\n"
        "   InitializeConditionVariable(&chain->d3d11.async_cv_work);\n"
        "   InitializeConditionVariable(&chain->d3d11.async_cv_done);\n"
        "   chain->d3d11.async_stop = false;\n"
        '   const char *depth = getenv("TOPAZ_WSI_ASYNC_DEPTH");\n'
        '   chain->d3d11.depth = depth && !strcmp(depth, "1") ? 1 : 2;\n'
        "   chain->d3d11.async_thread = CreateThread(NULL, 0, wsi_win32_d3d11_async_worker, chain, 0, NULL);\n"
        "   if (chain->d3d11.async_thread) {\n"
        "      SetThreadPriority(chain->d3d11.async_thread, THREAD_PRIORITY_ABOVE_NORMAL);\n"
        "      chain->d3d11.async_init = true;\n"
        "   } else {\n"
        "      DeleteCriticalSection(&chain->d3d11.async_lock);\n"
        "   }\n"
        "}\n\n"
        "static void\n"
        "wsi_win32_d3d11_async_stop(struct wsi_win32_swapchain *chain)\n"
        "{\n"
        "   if (!chain || !chain->d3d11.async_init)\n"
        "      return;\n"
        "   EnterCriticalSection(&chain->d3d11.async_lock);\n"
        "   chain->d3d11.async_stop = true;\n"
        "   WakeAllConditionVariable(&chain->d3d11.async_cv_done);\n"
        "   WakeAllConditionVariable(&chain->d3d11.async_cv_work);\n"
        "   LeaveCriticalSection(&chain->d3d11.async_lock);\n"
        "   if (chain->d3d11.async_thread) {\n"
        "      WaitForSingleObject(chain->d3d11.async_thread, INFINITE);\n"
        "      CloseHandle(chain->d3d11.async_thread);\n"
        "      chain->d3d11.async_thread = NULL;\n"
        "   }\n"
        "   DeleteCriticalSection(&chain->d3d11.async_lock);\n"
        "   chain->d3d11.async_init = false;\n"
        "   assert(!chain->d3d11.occupied);\n"
        "}\n\n"
        "static bool\n"
        "wsi_win32_init_d3d11_dxgi(struct wsi_win32_swapchain *chain, wsi_win32_surface *surface,\n"
        "                          VkSwapchainKHR old_swapchain, HWND hwnd,\n"
        "                          VkExtent2D extent, uint32_t num_images, VkFormat vk_format)\n"
        "{\n"
        "   if (!hwnd || extent.width == 0 || extent.height == 0 ||\n"
        "       num_images < 2u || num_images > A740_WSI_SHELL_MAX_BUFFERS ||\n"
        "       chain->d3d11.created_images != num_images ||\n"
        "       chain->d3d11.scanout_pitch == 0u || chain->d3d11.scanout_size == 0u)\n"
        "      return false;\n"
        "   uint32_t bpp = 4u;\n"
        "   DXGI_FORMAT dxgi_fmt = wsi_win32_vk_to_dxgi_format(vk_format, &bpp);\n"
        "   UINT buf_count = num_images;\n\n"
        "   /* On Windows DXGI, only ONE FLIP_DISCARD swapchain can be attached to an HWND at a time.\n"
        "    * Reuse and ResizeBuffers the previous zero-copy WSI shell swapchain in place, transferring\n"
        "    * shell/device ownership so destroying oldSwapchain never frees live state. */\n"
        "   struct wsi_win32_swapchain *prev = surface ? surface->current_swapchain : NULL;\n"
        "   if (!prev && old_swapchain != VK_NULL_HANDLE)\n"
        "      prev = (struct wsi_win32_swapchain *)wsi_swapchain_from_handle(old_swapchain);\n"
        "   bool reused = false;\n"
        "   if (prev && prev != chain && prev->d3d11.active && prev->d3d11.sc &&\n"
        "       prev->d3d11.dev && prev->d3d11.ctx && prev->d3d11.shell) {\n"
        "      wsi_win32_d3d11_async_stop(prev);\n"
        "      HMODULE pmod = prev->d3d11.d3d11_mod;\n"
        "      HMODULE pumd = prev->d3d11.umd_mod;\n"
        "      bool pumd_owned = prev->d3d11.umd_mod_owned;\n"
        "      ID3D11Device *pdev = prev->d3d11.dev;\n"
        "      ID3D11DeviceContext *pctx = prev->d3d11.ctx;\n"
        "      IDXGISwapChain *psc = prev->d3d11.sc;\n"
        "      UINT pflags = prev->d3d11.sc_flags;\n"
        "      struct a740_wsi_shell_hook *pshell = prev->d3d11.shell;\n"
        "      prev->d3d11.active = false;\n"
        "      prev->status = VK_ERROR_OUT_OF_DATE_KHR;\n"
        "      prev->d3d11.sc = NULL;\n"
        "      prev->d3d11.ctx = NULL;\n"
        "      prev->d3d11.dev = NULL;\n"
        "      prev->d3d11.shell = NULL;\n"
        "      prev->d3d11.d3d11_mod = NULL;\n"
        "      prev->d3d11.umd_mod = NULL;\n"
        "      prev->d3d11.umd_mod_owned = false;\n"
        "      if (surface && surface->current_swapchain == prev)\n"
        "         surface->current_swapchain = NULL;\n"
        "      pctx->ClearState();\n"
        "      pctx->Flush();\n"
        "      wsi_win32_populate_shell_hook(pshell, chain, extent, num_images);\n"
        "      HRESULT rhr = psc->ResizeBuffers(buf_count, extent.width, extent.height,\n"
        "                                       dxgi_fmt, pflags);\n"
        "      if ((FAILED(rhr) || pshell->alloc_cursor != num_images) && pflags) {\n"
        "         pflags = 0;\n"
        "         wsi_win32_populate_shell_hook(pshell, chain, extent, num_images);\n"
        "         rhr = psc->ResizeBuffers(buf_count, extent.width, extent.height,\n"
        "                                  dxgi_fmt, 0);\n"
        "      }\n"
        "      if (SUCCEEDED(rhr) && pshell->alloc_cursor == num_images) {\n"
        "         chain->d3d11.d3d11_mod = pmod;\n"
        "         chain->d3d11.umd_mod = pumd;\n"
        "         chain->d3d11.umd_mod_owned = pumd_owned;\n"
        "         chain->d3d11.dev = pdev;\n"
        "         chain->d3d11.ctx = pctx;\n"
        "         chain->d3d11.sc = psc;\n"
        "         chain->d3d11.sc_flags = pflags;\n"
        "         chain->d3d11.shell = pshell;\n"
        "         reused = true;\n"
        "      } else {\n"
        "         psc->Release();\n"
        "         pctx->ClearState();\n"
        "         pctx->Flush();\n"
        "         pctx->Release();\n"
        "         pdev->Release();\n"
        "         free(pshell);\n"
        "         if (pmod) FreeLibrary(pmod);\n"
        "         if (pumd_owned && pumd) FreeLibrary(pumd);\n"
        "      }\n"
        "   }\n\n"
        "   if (!reused) {\n"
        "      const char *umd_name = (sizeof(void *) == 4)\n"
        "         ? \"adreno740_d3d11umd_x86.dll\" : \"adreno740_d3d11umd.dll\";\n"
        "      HMODULE umd_mod = GetModuleHandleA(umd_name);\n"
        "      bool umd_owned = false;\n"
        "      if (!umd_mod) {\n"
        "         umd_mod = LoadLibraryExA(umd_name, NULL, LOAD_LIBRARY_SEARCH_SYSTEM32);\n"
        "         if (!umd_mod)\n"
        "            umd_mod = LoadLibraryA(umd_name);\n"
        "         umd_owned = (umd_mod != NULL);\n"
        "      }\n"
        "      if (!umd_mod)\n"
        "         return false;\n"
        "      PFN_A740D11SetWsiShell pfnSetShell =\n"
        "         (PFN_A740D11SetWsiShell)GetProcAddress(umd_mod, \"A740D11SetWsiShell\");\n"
        "      if (!pfnSetShell) {\n"
        "         if (umd_owned) FreeLibrary(umd_mod);\n"
        "         return false;\n"
        "      }\n"
        "      HMODULE mod = LoadLibraryExA(\"d3d11.dll\", NULL, LOAD_LIBRARY_SEARCH_SYSTEM32);\n"
        "      if (!mod)\n"
        "         mod = LoadLibraryA(\"d3d11.dll\");\n"
        "      if (!mod) {\n"
        "         if (umd_owned) FreeLibrary(umd_mod);\n"
        "         return false;\n"
        "      }\n"
        "      PFN_D3D11_CREATE_DEVICE_AND_SWAP_CHAIN pfnCreate =\n"
        "         (PFN_D3D11_CREATE_DEVICE_AND_SWAP_CHAIN)GetProcAddress(mod, \"D3D11CreateDeviceAndSwapChain\");\n"
        "      if (!pfnCreate) {\n"
        "         FreeLibrary(mod);\n"
        "         if (umd_owned) FreeLibrary(umd_mod);\n"
        "         return false;\n"
        "      }\n"
        "      struct a740_wsi_shell_hook *shell =\n"
        "         (struct a740_wsi_shell_hook *)calloc(1, sizeof(*shell));\n"
        "      if (!shell) {\n"
        "         FreeLibrary(mod);\n"
        "         if (umd_owned) FreeLibrary(umd_mod);\n"
        "         return false;\n"
        "      }\n"
        "      wsi_win32_populate_shell_hook(shell, chain, extent, num_images);\n"
        "      DXGI_SWAP_CHAIN_DESC desc;\n"
        "      memset(&desc, 0, sizeof(desc));\n"
        "      desc.BufferCount = buf_count;\n"
        "      desc.BufferUsage = DXGI_USAGE_RENDER_TARGET_OUTPUT;\n"
        "      desc.Flags = DXGI_SWAP_CHAIN_FLAG_ALLOW_TEARING;\n"
        "      desc.BufferDesc.Format = dxgi_fmt;\n"
        "      desc.BufferDesc.Width = extent.width;\n"
        "      desc.BufferDesc.Height = extent.height;\n"
        "      desc.SampleDesc.Count = 1;\n"
        "      desc.SwapEffect = DXGI_SWAP_EFFECT_FLIP_DISCARD;\n"
        "      desc.Windowed = TRUE;\n"
        "      desc.OutputWindow = hwnd;\n"
        "      static const D3D_FEATURE_LEVEL levels[] = { D3D_FEATURE_LEVEL_11_0, D3D_FEATURE_LEVEL_10_0 };\n"
        "      pfnSetShell(shell);\n"
        "      HRESULT hr = pfnCreate(NULL, D3D_DRIVER_TYPE_HARDWARE, NULL, 0,\n"
        "                             levels, 2, D3D11_SDK_VERSION, &desc,\n"
        "                             &chain->d3d11.sc, &chain->d3d11.dev, NULL, &chain->d3d11.ctx);\n"
        "      if (FAILED(hr) || shell->alloc_cursor != num_images) {\n"
        "         if (chain->d3d11.sc) { chain->d3d11.sc->Release(); chain->d3d11.sc = NULL; }\n"
        "         if (chain->d3d11.ctx) { chain->d3d11.ctx->Release(); chain->d3d11.ctx = NULL; }\n"
        "         if (chain->d3d11.dev) { chain->d3d11.dev->Release(); chain->d3d11.dev = NULL; }\n"
        "         desc.Flags = 0;\n"
        "         wsi_win32_populate_shell_hook(shell, chain, extent, num_images);\n"
        "         hr = pfnCreate(NULL, D3D_DRIVER_TYPE_HARDWARE, NULL, 0,\n"
        "                        levels, 2, D3D11_SDK_VERSION, &desc,\n"
        "                        &chain->d3d11.sc, &chain->d3d11.dev, NULL, &chain->d3d11.ctx);\n"
        "      }\n"
        "      pfnSetShell(NULL);\n"
        "      if (FAILED(hr) || !chain->d3d11.sc || !chain->d3d11.dev || !chain->d3d11.ctx ||\n"
        "          shell->alloc_cursor != num_images) {\n"
        "         if (chain->d3d11.sc) chain->d3d11.sc->Release();\n"
        "         if (chain->d3d11.ctx) chain->d3d11.ctx->Release();\n"
        "         if (chain->d3d11.dev) chain->d3d11.dev->Release();\n"
        "         free(shell);\n"
        "         FreeLibrary(mod);\n"
        "         if (umd_owned) FreeLibrary(umd_mod);\n"
        "         chain->d3d11.sc = NULL;\n"
        "         chain->d3d11.ctx = NULL;\n"
        "         chain->d3d11.dev = NULL;\n"
        "         chain->d3d11.shell = NULL;\n"
        "         chain->d3d11.d3d11_mod = NULL;\n"
        "         chain->d3d11.umd_mod = NULL;\n"
        "         chain->d3d11.umd_mod_owned = false;\n"
        "         return false;\n"
        "      }\n"
        "      IDXGIDevice *dxgi_dev = NULL;\n"
        "      if (SUCCEEDED(chain->d3d11.dev->QueryInterface(WSI_IID_IDXGIDevice, (void **)&dxgi_dev)) && dxgi_dev) {\n"
        "         (void)dxgi_dev->SetGPUThreadPriority(7);\n"
        "         IDXGIAdapter *dxgi_adp = NULL;\n"
        "         if (SUCCEEDED(dxgi_dev->GetAdapter(&dxgi_adp)) && dxgi_adp) {\n"
        "            IDXGIFactory *dxgi_fac = NULL;\n"
        "            if (SUCCEEDED(dxgi_adp->GetParent(WSI_IID_IDXGIFactory, (void **)&dxgi_fac)) && dxgi_fac) {\n"
        "               dxgi_fac->MakeWindowAssociation(hwnd, DXGI_MWA_NO_ALT_ENTER | DXGI_MWA_NO_WINDOW_CHANGES);\n"
        "               dxgi_fac->Release();\n"
        "            }\n"
        "            dxgi_adp->Release();\n"
        "         }\n"
        "         dxgi_dev->Release();\n"
        "      }\n"
        "      chain->d3d11.d3d11_mod = mod;\n"
        "      chain->d3d11.umd_mod = umd_mod;\n"
        "      chain->d3d11.umd_mod_owned = umd_owned;\n"
        "      chain->d3d11.sc_flags = desc.Flags;\n"
        "      chain->d3d11.shell = shell;\n"
        "   }\n"
        """   /* Apply the opt-in device setting after either creation or ResizeBuffers. */
   const char *latency = getenv("TOPAZ_DXGI_LATENCY");
   if (latency && latency[0] >= '1' && latency[0] <= '3' && !latency[1]) {
      IDXGIDevice1 *dxgi = NULL;
      if (SUCCEEDED(chain->d3d11.dev->QueryInterface(IID_PPV_ARGS(&dxgi))) && dxgi) {
         (void)dxgi->SetMaximumFrameLatency((UINT)(latency[0] - '0'));
         dxgi->Release();
      }
   }
"""
        "   chain->d3d11.active = true;\n"
        "   wsi_win32_d3d11_async_start(chain, num_images);\n"
        '   if (fd_wddm_trace_begin())\n'
        '      fprintf(stderr, "Turnip DXGI %ux%u buffers=%u mode=%u depth=%u flags=%x layout=%s\\n",\n'
        '              extent.width, extent.height, num_images, (unsigned)chain->base.present_mode,\n'
        '              chain->d3d11.async_init ? chain->d3d11.depth : 0u, chain->d3d11.sc_flags,\n'
        '              chain->base.blit.type == WSI_SWAPCHAIN_NO_BLIT ?\n'
        '                 ((chain->d3d11.scanout_alloc_flags & 0x10u) ? "ubwc" : "linear") : "buffer-blit");\n'
        "   if (surface)\n"
        "      surface->current_swapchain = chain;\n"
        "   return true;\n"
        "}\n\n"
        "static VkResult\n"
        "wsi_create_wddm_direct_buffer_mem(const struct wsi_swapchain *drv_chain,\n"
        "                                  const struct wsi_image_info *info,\n"
        "                                  struct wsi_image *image)\n"
        "{\n"
        "   struct wsi_win32_swapchain *chain = (struct wsi_win32_swapchain *)drv_chain;\n"
        "   struct wsi_win32_image *wimg = container_of(image, struct wsi_win32_image, base);\n"
        "   const struct wsi_device *wsi = drv_chain->wsi;\n\n"
        "   const VkBufferCreateInfo buffer_info = {\n"
        "      VK_STRUCTURE_TYPE_BUFFER_CREATE_INFO, NULL, 0,\n"
        "      info->linear_size, VK_BUFFER_USAGE_TRANSFER_DST_BIT,\n"
        "      VK_SHARING_MODE_EXCLUSIVE, 0, NULL,\n"
        "   };\n"
        "   VkResult result = wsi->CreateBuffer(drv_chain->device, &buffer_info, &drv_chain->alloc, &image->blit.buffer);\n"
        "   if (result != VK_SUCCESS)\n"
        "      return result;\n\n"
        "   VkMemoryRequirements reqs;\n"
        "   wsi->GetBufferMemoryRequirements(drv_chain->device, image->blit.buffer, &reqs);\n"
        "   const VkExportMemoryAllocateInfo export_info = {\n"
        "      VK_STRUCTURE_TYPE_EXPORT_MEMORY_ALLOCATE_INFO, NULL,\n"
        "      VK_EXTERNAL_MEMORY_HANDLE_TYPE_OPAQUE_FD_BIT,\n"
        "   };\n"
        "   const VkMemoryAllocateInfo buf_mem_info = {\n"
        "      VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO, &export_info,\n"
        "      reqs.size, info->select_image_memory_type(wsi, reqs.memoryTypeBits),\n"
        "   };\n"
        "   /* Allocate WC scanout pages so DPU9 reads GPU writes coherently with zero white flashing. */\n"
        "   fd_wddm_set_scanout_hint(chain->d3d11.fd, 1);\n"
        "   result = wsi->AllocateMemory(drv_chain->device, &buf_mem_info, &drv_chain->alloc, &image->blit.memory);\n"
        "   fd_wddm_set_scanout_hint(chain->d3d11.fd, 0);\n"
        "   if (result != VK_SUCCESS)\n"
        "      return result;\n"
        "   result = wsi->BindBufferMemory(drv_chain->device, image->blit.buffer, image->blit.memory, 0);\n"
        "   if (result != VK_SUCCESS)\n"
        "      return result;\n\n"
        "   VkMemoryGetFdInfoKHR get_fd = {\n"
        "      VK_STRUCTURE_TYPE_MEMORY_GET_FD_INFO_KHR, NULL,\n"
        "      image->blit.memory, VK_EXTERNAL_MEMORY_HANDLE_TYPE_OPAQUE_FD_BIT,\n"
        "   };\n"
        "   int bo_fd = -1;\n"
        "   result = wsi->GetMemoryFdKHR(drv_chain->device, &get_fd, &bo_fd);\n"
        "   if (result != VK_SUCCESS || bo_fd <= 0)\n"
        "      return result != VK_SUCCESS ? result : VK_ERROR_OUT_OF_DEVICE_MEMORY;\n"
        "   uint32_t bo = (uint32_t)bo_fd;\n"
        "   wimg->wddm.gem_bo = bo;\n"
        "   wimg->wddm.presented = false;\n"
        "   if (chain->d3d11.created_images < A740_WSI_SHELL_MAX_BUFFERS)\n"
        "      chain->d3d11.gem_bos[chain->d3d11.created_images++] = bo;\n"
        "   chain->d3d11.scanout_pitch = info->linear_stride;\n"
        "   chain->d3d11.scanout_size = (uint32_t)reqs.size;\n"
        "   chain->d3d11.scanout_off = 0u;\n\n"
        "   wsi->GetImageMemoryRequirements(drv_chain->device, image->image, &reqs);\n"
        "   const VkMemoryDedicatedAllocateInfo mem_ded = {\n"
        "      VK_STRUCTURE_TYPE_MEMORY_DEDICATED_ALLOCATE_INFO, NULL, image->image, VK_NULL_HANDLE,\n"
        "   };\n"
        "   const VkMemoryAllocateInfo img_mem_info = {\n"
        "      VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO, &mem_ded,\n"
        "      reqs.size, info->select_image_memory_type(wsi, reqs.memoryTypeBits),\n"
        "   };\n"
        "   result = wsi->AllocateMemory(drv_chain->device, &img_mem_info, &drv_chain->alloc, &image->memory);\n"
        "   if (result != VK_SUCCESS)\n"
        "      return result;\n"
        "   image->num_planes = 1;\n"
        "   image->sizes[0] = info->linear_size;\n"
        "   image->row_pitches[0] = info->linear_stride;\n"
        "   image->offsets[0] = 0;\n"
        "   return VK_SUCCESS;\n"
        "}\n\n"
        "static VkResult\n"
        "wsi_create_wddm_direct_linear_mem(const struct wsi_swapchain *drv_chain,\n"
        "                                  const struct wsi_image_info *info,\n"
        "                                  struct wsi_image *image)\n"
        "{\n"
        "   struct wsi_win32_swapchain *chain = (struct wsi_win32_swapchain *)drv_chain;\n"
        "   struct wsi_win32_image *wimg = container_of(image, struct wsi_win32_image, base);\n"
        "   const struct wsi_device *wsi = drv_chain->wsi;\n\n"
        "   VkMemoryRequirements reqs;\n"
        "   wsi->GetImageMemoryRequirements(drv_chain->device, image->image, &reqs);\n"
        "   VkSubresourceLayout layout;\n"
        "   VkImageSubresource subres = { VK_IMAGE_ASPECT_COLOR_BIT, 0, 0 };\n"
        "   wsi->GetImageSubresourceLayout(drv_chain->device, image->image, &subres, &layout);\n"
        "   if (layout.offset != 0 || layout.rowPitch == 0 || reqs.size == 0)\n"
        "      return VK_ERROR_OUT_OF_DEVICE_MEMORY;\n\n"
        "   const VkExportMemoryAllocateInfo export_info = {\n"
        "      VK_STRUCTURE_TYPE_EXPORT_MEMORY_ALLOCATE_INFO, NULL,\n"
        "      VK_EXTERNAL_MEMORY_HANDLE_TYPE_OPAQUE_FD_BIT,\n"
        "   };\n"
        "   const VkMemoryDedicatedAllocateInfo mem_ded = {\n"
        "      VK_STRUCTURE_TYPE_MEMORY_DEDICATED_ALLOCATE_INFO, &export_info,\n"
        "      image->image, VK_NULL_HANDLE,\n"
        "   };\n"
        "   const VkMemoryAllocateInfo img_mem_info = {\n"
        "      VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO, &mem_ded,\n"
        "      reqs.size, info->select_image_memory_type(wsi, reqs.memoryTypeBits),\n"
        "   };\n"
        "   /* Allocate WC scanout pages so DPU9 reads GPU writes coherently with zero white flashing. */\n"
        "   fd_wddm_set_scanout_hint(chain->d3d11.fd, 1);\n"
        "   VkResult result = wsi->AllocateMemory(drv_chain->device, &img_mem_info, &drv_chain->alloc, &image->memory);\n"
        "   fd_wddm_set_scanout_hint(chain->d3d11.fd, 0);\n"
        "   if (result != VK_SUCCESS)\n"
        "      return result;\n\n"
        "   VkMemoryGetFdInfoKHR get_fd = {\n"
        "      VK_STRUCTURE_TYPE_MEMORY_GET_FD_INFO_KHR, NULL,\n"
        "      image->memory, VK_EXTERNAL_MEMORY_HANDLE_TYPE_OPAQUE_FD_BIT,\n"
        "   };\n"
        "   int bo_fd = -1;\n"
        "   result = wsi->GetMemoryFdKHR(drv_chain->device, &get_fd, &bo_fd);\n"
        "   if (result != VK_SUCCESS || bo_fd <= 0) {\n"
        "      wsi->FreeMemory(drv_chain->device, image->memory, &drv_chain->alloc);\n"
        "      image->memory = VK_NULL_HANDLE;\n"
        "      return result != VK_SUCCESS ? result : VK_ERROR_OUT_OF_DEVICE_MEMORY;\n"
        "   }\n"
        "   uint32_t bo = (uint32_t)bo_fd;\n"
        "   wimg->wddm.gem_bo = bo;\n"
        "   wimg->wddm.presented = false;\n"
        "   if (chain->d3d11.created_images < A740_WSI_SHELL_MAX_BUFFERS)\n"
        "      chain->d3d11.gem_bos[chain->d3d11.created_images++] = bo;\n"
        "   chain->d3d11.scanout_pitch = (uint32_t)layout.rowPitch;\n"
        "   chain->d3d11.scanout_size = (uint32_t)reqs.size;\n"
        "   chain->d3d11.scanout_off = 0u;\n"
        "   chain->d3d11.scanout_alloc_flags = 0u;\n"
        "   image->num_planes = 1;\n"
        "   image->sizes[0] = (uint32_t)reqs.size;\n"
        "   image->row_pitches[0] = (uint32_t)layout.rowPitch;\n"
        "   image->offsets[0] = 0;\n"
        "   return VK_SUCCESS;\n"
        "}\n\n"
        "static VkResult\n"
        "wsi_create_wddm_direct_ubwc_mem(const struct wsi_swapchain *drv_chain,\n"
        "                                const struct wsi_image_info *info,\n"
        "                                struct wsi_image *image)\n"
        "{\n"
        "   struct wsi_win32_swapchain *chain = (struct wsi_win32_swapchain *)drv_chain;\n"
        "   struct wsi_win32_image *wimg = container_of(image, struct wsi_win32_image, base);\n"
        "   const struct wsi_device *wsi = drv_chain->wsi;\n\n"
        "   VkMemoryRequirements reqs;\n"
        "   wsi->GetImageMemoryRequirements(drv_chain->device, image->image, &reqs);\n"
        "   if (reqs.size == 0)\n"
        "      return VK_ERROR_FORMAT_NOT_SUPPORTED;\n\n"
        "   const VkExportMemoryAllocateInfo export_info = {\n"
        "      VK_STRUCTURE_TYPE_EXPORT_MEMORY_ALLOCATE_INFO, NULL,\n"
        "      VK_EXTERNAL_MEMORY_HANDLE_TYPE_OPAQUE_FD_BIT,\n"
        "   };\n"
        "   const VkMemoryDedicatedAllocateInfo mem_ded = {\n"
        "      VK_STRUCTURE_TYPE_MEMORY_DEDICATED_ALLOCATE_INFO, &export_info,\n"
        "      image->image, VK_NULL_HANDLE,\n"
        "   };\n"
        "   const VkMemoryAllocateInfo img_mem_info = {\n"
        "      VK_STRUCTURE_TYPE_MEMORY_ALLOCATE_INFO, &mem_ded,\n"
        "      reqs.size, info->select_image_memory_type(wsi, reqs.memoryTypeBits),\n"
        "   };\n"
        "   /* Allocate WC scanout pages so DPU9 UBWC 4.0 reads GPU writes coherently. */\n"
        "   fd_wddm_set_scanout_hint(chain->d3d11.fd, 1);\n"
        "   VkResult result = wsi->AllocateMemory(drv_chain->device, &img_mem_info, &drv_chain->alloc, &image->memory);\n"
        "   fd_wddm_set_scanout_hint(chain->d3d11.fd, 0);\n"
        "   if (result != VK_SUCCESS)\n"
        "      return result;\n\n"
        "   VkMemoryGetFdInfoKHR get_fd = {\n"
        "      VK_STRUCTURE_TYPE_MEMORY_GET_FD_INFO_KHR, NULL,\n"
        "      image->memory, VK_EXTERNAL_MEMORY_HANDLE_TYPE_OPAQUE_FD_BIT,\n"
        "   };\n"
        "   int bo_fd = -1;\n"
        "   result = wsi->GetMemoryFdKHR(drv_chain->device, &get_fd, &bo_fd);\n"
        "   if (result != VK_SUCCESS || bo_fd <= 0) {\n"
        "      wsi->FreeMemory(drv_chain->device, image->memory, &drv_chain->alloc);\n"
        "      image->memory = VK_NULL_HANDLE;\n"
        "      return result != VK_SUCCESS ? result : VK_ERROR_OUT_OF_DEVICE_MEMORY;\n"
        "   }\n"
        "   uint32_t bo = (uint32_t)bo_fd;\n"
        "   uint32_t pix_off = 0u, pix_pitch = 0u, flag_pitch = 0u, total_bytes = 0u;\n"
        "   if (!fd_wddm_get_bo_ubwc_meta(chain->d3d11.fd, bo,\n"
        "                                 &pix_off, &pix_pitch, &flag_pitch, &total_bytes) ||\n"
        "       total_bytes > reqs.size) {\n"
        "      wsi->FreeMemory(drv_chain->device, image->memory, &drv_chain->alloc);\n"
        "      image->memory = VK_NULL_HANDLE;\n"
        "      return VK_ERROR_FORMAT_NOT_SUPPORTED;\n"
        "   }\n"
        "   wimg->wddm.gem_bo = bo;\n"
        "   wimg->wddm.presented = false;\n"
        "   if (chain->d3d11.created_images < A740_WSI_SHELL_MAX_BUFFERS)\n"
        "      chain->d3d11.gem_bos[chain->d3d11.created_images++] = bo;\n"
        "   chain->d3d11.scanout_pitch = pix_pitch;\n"
        "   chain->d3d11.scanout_size = total_bytes;\n"
        "   chain->d3d11.scanout_off = 0u;\n"
        "   chain->d3d11.scanout_alloc_flags = 0x10u; /* TOPAZGPU_ALLOC_F_UBWC */\n"
        "   image->num_planes = 1;\n"
        "   image->sizes[0] = total_bytes;\n"
        "   image->row_pitches[0] = pix_pitch;\n"
        "   image->offsets[0] = 0;\n"
        "   return VK_SUCCESS;\n"
        "}\n"
        "#endif\n\n"
        "static VkResult\n"
        "wsi_win32_image_init(VkDevice device_h,\n",
        "src/vulkan/wsi/wsi_common_win32.cpp: add direct zero-copy WSI Present-Only shell helpers (no CopyResource fallback)",
    )
    replace_once(
        wsi_win32,
        "   if (chain->dxgi)\n"
        "      return VK_SUCCESS;\n\n"
        "   chain->chain_dc = GetDC(chain->wnd);\n",
        "   if (chain->dxgi)\n"
        "      return VK_SUCCESS;\n"
        "#ifdef FD_WDDM\n"
        "   if (!chain->wsi->wsi->sw)\n"
        "      return VK_SUCCESS;\n"
        "#endif\n\n"
        "   if (!chain->chain_dc)\n"
        "      chain->chain_dc = GetDC(chain->wnd);\n",
        "src/vulkan/wsi/wsi_common_win32.cpp: skip GDI DIB on FD_WDDM hardware WSI and avoid GetDC leak",
    )
    replace_once(
        wsi_win32,
        "   if (chain->status == VK_ERROR_SURFACE_LOST_KHR)\n"
        "      return chain->status;\n",
        "#ifdef FD_WDDM\n"
        "   VkResult status = wsi_win32_get_status(chain);\n"
        "#else\n"
        "   VkResult status = chain->status;\n"
        "#endif\n"
        "   if (status == VK_ERROR_SURFACE_LOST_KHR)\n"
        "      return status;\n",
        "Win32 WSI: synchronize release with async presentation errors",
    )
    replace_once(
        wsi_win32,
        "   if (image->dxgi.swapchain_res)\n",
        "#ifdef FD_WDDM\n"
        "   if (image->wddm.idle_event) {\n"
        "      if (image->wddm.idle_pending)\n"
        "         WaitForSingleObject(image->wddm.idle_event, INFINITE);\n"
        "      CloseHandle(image->wddm.idle_event);\n"
        "      image->wddm.idle_event = NULL;\n"
        "   }\n"
        "#endif\n"
        "   if (image->dxgi.swapchain_res)\n",
        "Win32 WSI: drain pending scanout work before destroying the image",
    )
    replace_once(
        wsi_win32,
        "   for (uint32_t i = 0; i < chain->base.image_count; i++)\n"
        "      wsi_win32_image_finish(chain, allocator, &chain->images[i]);\n",
        "#ifdef FD_WDDM\n"
        "   wsi_win32_d3d11_async_stop(chain);\n"
        "   /* Detach DXGI before freeing the GEM allocations it names. */\n"
        "   if (chain->d3d11.ctx) {\n"
        "      chain->d3d11.ctx->ClearState();\n"
        "      chain->d3d11.ctx->Flush();\n"
        "   }\n"
        "   if (chain->d3d11.sc) chain->d3d11.sc->Release();\n"
        "   if (chain->d3d11.ctx) chain->d3d11.ctx->Release();\n"
        "   if (chain->d3d11.dev) chain->d3d11.dev->Release();\n"
        "   if (chain->d3d11.shell) {\n"
        "      free(chain->d3d11.shell);\n"
        "      chain->d3d11.shell = NULL;\n"
        "   }\n"
        "   if (chain->d3d11.d3d11_mod) FreeLibrary(chain->d3d11.d3d11_mod);\n"
        "   if (chain->d3d11.umd_mod_owned && chain->d3d11.umd_mod)\n"
        "      FreeLibrary(chain->d3d11.umd_mod);\n"
        "#endif\n\n"
        "   for (uint32_t i = 0; i < chain->base.image_count; i++)\n"
        "      wsi_win32_image_finish(chain, allocator, &chain->images[i]);\n",
        "Win32 WSI: drain presentation and detach the shell before freeing its BOs",
    )
    replace_once(
        wsi_win32,
        "   DeleteDC(chain->chain_dc);\n",
        "   if (chain->chain_dc)\n"
        "      ReleaseDC(chain->wnd, chain->chain_dc);\n",
        "Win32 WSI: release the window DC",
    )
    replace_once(
        wsi_win32,
        "static bool\n"
        "wsi_win32_find_idle_image(struct wsi_win32_swapchain *chain,\n"
        "                          uint32_t *out_image_index)\n"
        "{\n"
        "   for (uint32_t i = 0; i < chain->base.image_count; i++) {\n"
        "      if (chain->images[i].state == WSI_IMAGE_IDLE) {\n"
        "         *out_image_index = i;\n"
        "         chain->images[i].state = WSI_IMAGE_DRAWING;\n"
        "         return true;\n"
        "      }\n"
        "   }\n"
        "   return false;\n"
        "}\n",
        "static bool\n"
        "wsi_win32_find_idle_image(struct wsi_win32_swapchain *chain,\n"
        "                          uint32_t *out_image_index)\n"
        "{\n"
        "   uint32_t count = chain->base.image_count;\n"
        "   if (count == 0)\n"
        "      return false;\n"
        "#ifdef FD_WDDM\n"
        "   uint32_t start = chain->next_image_index % count;\n"
        "   if (chain->d3d11.active && chain->d3d11.shell) {\n"
        "      start = wsi_win32_current_slot(chain);\n"
        "      if (start >= count)\n"
        "         start = 0; /* present_exec will reject the stale shell */\n"
        "   }\n"
        "#else\n"
        "   uint32_t start = 0;\n"
        "#endif\n"
        "   for (uint32_t i = 0; i < count; i++) {\n"
        "      uint32_t idx = (start + i) % count;\n"
        "      if (chain->images[idx].state == WSI_IMAGE_IDLE) {\n"
        "         *out_image_index = idx;\n"
        "         chain->images[idx].state = WSI_IMAGE_DRAWING;\n"
        "#ifdef FD_WDDM\n"
        "         chain->next_image_index = (idx + 1) % count;\n"
        "#endif\n"
        "         return true;\n"
        "      }\n"
        "   }\n"
        "   return false;\n"
        "}\n",
        "src/vulkan/wsi/wsi_common_win32.cpp: lock swapchain image acquisition phase to DXGI RotateResourceIdentities",
    )
    replace_once(
        wsi_win32,
        """wsi_win32_acquire_idle_cpu_image_locked(struct wsi_win32_swapchain *chain,
                                        const VkAcquireNextImageInfoKHR *info,
                                        uint32_t *out_image_index)
""",
        """wsi_win32_acquire_idle_cpu_image_locked(struct wsi_win32_swapchain *chain,
                                        const VkAcquireNextImageInfoKHR *info,
                                        uint32_t *out_image_index,
                                        uint64_t deadline = 0)
""",
        "Win32 WSI: share the acquire deadline with the CPU image wait",
    )
    replace_once(
        wsi_win32,
        "   const uint64_t abs_timeout = os_time_get_absolute_timeout(info->timeout);\n",
        "   const uint64_t abs_timeout = deadline ? deadline : os_time_get_absolute_timeout(info->timeout);\n",
        "Win32 WSI: preserve the original deadline across wakeups",
    )
    replace_once(
        wsi_win32,
        "   /* Bail early if the swapchain is broken */\n"
        "   if (chain->status != VK_SUCCESS)\n"
        "      return chain->status;\n\n"
        "   /* acquire timeout has to be explicitly handled for sw wsi */\n"
        "   if (!chain->dxgi)\n"
        "      return wsi_win32_acquire_idle_cpu_image(chain, info, image_index);\n",
        "   /* Bail early if the swapchain is broken */\n"
        "#ifdef FD_WDDM\n"
        "   VkResult cur_st = wsi_win32_get_status(chain);\n"
        "   if (cur_st != VK_SUCCESS)\n"
        "      return cur_st;\n"
        "#else\n"
        "   if (chain->status != VK_SUCCESS)\n"
        "      return chain->status;\n"
        "#endif\n\n"
        "#ifdef FD_WDDM\n"
        "   if (chain->d3d11.active && chain->wnd) {\n"
        "      RECT cr = { 0, 0, 0, 0 };\n"
        "      if (GetClientRect(chain->wnd, &cr)) {\n"
        "         uint32_t cw = (uint32_t)(cr.right - cr.left);\n"
        "         uint32_t ch = (uint32_t)(cr.bottom - cr.top);\n"
        "         if (cw > 0 && ch > 0 && (cw != chain->extent.width || ch != chain->extent.height))\n"
        "            return VK_ERROR_OUT_OF_DATE_KHR;\n"
        "      }\n"
        "   }\n"
        "   if (chain->d3d11.active) {\n"
        """      // Charge both the image wait and scanout to the same monotonic deadline.
      const uint64_t deadline = os_time_get_absolute_timeout(info->timeout);
      uint32_t index;
      int64_t start = fd_wddm_trace_begin();
      mtx_lock(&chain->acquire_mutex);
      VkResult ar = wsi_win32_acquire_idle_cpu_image_locked(chain, info, &index, deadline);
      mtx_unlock(&chain->acquire_mutex);
      fd_wddm_trace_end(FD_WDDM_ACQUIRE, start);
      if (ar != VK_SUCCESS)
         return ar;
      auto *image = &chain->images[index];
      ar = wsi_win32_get_status(chain);
      if (ar == VK_SUCCESS)
         ar = wsi_win32_wait_scanout(image, info->timeout, deadline);
      if (ar == VK_ERROR_OUT_OF_DATE_KHR || ar == VK_ERROR_DEVICE_LOST)
         wsi_win32_set_status(chain, ar);
"""
        "      if (ar == VK_SUCCESS)\n"
        "         ar = wsi_win32_get_status(chain);\n"
        "      if (ar != VK_SUCCESS) {\n"
        "         wsi_win32_set_image_idle(chain, image);\n"
        "         return ar;\n"
        "      }\n"
        "      *image_index = index;\n"
        "      return VK_SUCCESS;\n"
        "   }\n"
        "#endif\n\n"
        "   /* acquire timeout has to be explicitly handled for sw wsi */\n"
        "   if (!chain->dxgi)\n"
        "      return wsi_win32_acquire_idle_cpu_image(chain, info, image_index);\n",
        "src/vulkan/wsi/wsi_common_win32.cpp: detect HWND resize and enforce DPU9 scanout-idle barrier on acquire",
    )
    replace_once(
        wsi_win32,
        "   if (chain->dxgi)\n"
        "      return wsi_win32_queue_present_dxgi(chain, image, damage);\n\n"
        "   char *ptr = (char *)image->base.cpu_map;\n",
        "   if (chain->dxgi)\n"
        "      return wsi_win32_queue_present_dxgi(chain, image, damage);\n\n"
        "#ifdef FD_WDDM\n"
        "   if (!chain->d3d11.active && !image->base.cpu_map) {\n"
        "      wsi_win32_set_image_idle(chain, image);\n"
        "      return VK_ERROR_OUT_OF_DATE_KHR;\n"
        "   }\n"
        "   if (chain->d3d11.active && chain->d3d11.sc) {\n"
        """      auto &d = chain->d3d11;
      // DRAWING -> QUEUED prevents reacquire/reset of this per-image
      // throttle fence until the consumer returns the image under acquire_mutex.
      const a740_present job = { image_index, image->base.present_serial,
         chain->base.fences ? chain->base.fences[image_index] : VK_NULL_HANDLE,
         image->wddm.gem_bo, chain->base.present_mode };
      mtx_lock(&chain->acquire_mutex);
      image->state = WSI_IMAGE_QUEUED;
      mtx_unlock(&chain->acquire_mutex);
      if (d.async_init) {
         VK_FROM_HANDLE(vk_fence, fence, job.fence);
         auto *dev = vk_device_from_handle(chain->base.device);
         VkResult pw = VK_SUCCESS;
         if (!fence || vk_device_is_lost(dev))
            pw = VK_ERROR_DEVICE_LOST;
         else if (fence->temporary || fence->permanent.flags ||
                  image->base.wddm_materialized != job.fence ||
                  image->base.wddm_serial != job.present_serial)
            pw = vk_sync_wait(dev, vk_fence_get_active_sync(fence), 0,
                              VK_SYNC_WAIT_PENDING, os_time_get_absolute_timeout(500000000ULL));
         if (pw != VK_SUCCESS)
            wsi_win32_set_status(chain, pw == VK_ERROR_DEVICE_LOST ? pw : VK_ERROR_OUT_OF_DATE_KHR);

         EnterCriticalSection(&d.async_lock);
         if (d.occupied >= d.depth) {
            int64_t start = fd_wddm_trace_begin();
            while (d.occupied >= d.depth && !d.async_stop && chain->status == VK_SUCCESS)
               SleepConditionVariableCS(&d.async_cv_done, &d.async_lock, INFINITE);
            fd_wddm_trace_end(FD_WDDM_QUEUE_FULL, start);
         }
         if (chain->status != VK_SUCCESS || d.async_stop) {
            VkResult err = d.async_stop ? VK_ERROR_OUT_OF_DATE_KHR : chain->status;
            LeaveCriticalSection(&d.async_lock);
            wsi_win32_set_image_idle(chain, image);
            return err;
         }
         d.jobs[(d.head + d.occupied) % ARRAY_SIZE(d.jobs)] = job;
         ++d.occupied;
         WakeConditionVariable(&d.async_cv_work);
         LeaveCriticalSection(&d.async_lock);
      } else {
         VkResult pr = wsi_win32_finish_present(chain, job);
         if (pr != VK_SUCCESS)
            return pr;
      }
"""
        "      if (chain->wnd) {\n"
        "         RECT cr = { 0, 0, 0, 0 };\n"
        "         if (GetClientRect(chain->wnd, &cr)) {\n"
        "            uint32_t cw = (uint32_t)(cr.right - cr.left);\n"
        "            uint32_t ch = (uint32_t)(cr.bottom - cr.top);\n"
        "            if (cw > 0 && ch > 0 && (cw != chain->extent.width || ch != chain->extent.height))\n"
        "               return VK_ERROR_OUT_OF_DATE_KHR;\n"
        "         }\n"
        "      }\n"
        "      return VK_SUCCESS;\n"
        "   }\n"
        "   if (chain->base.fences && chain->base.fences[image_index])\n"
        "      chain->wsi->wsi->WaitForFences(chain->base.device, 1, &chain->base.fences[image_index], VK_TRUE, 2000000000ULL);\n"
        "#endif\n\n"
        "   char *ptr = (char *)image->base.cpu_map;\n",
        "src/vulkan/wsi/wsi_common_win32.cpp: direct zero-copy DXGI Present without CopyResource or shared_tex",
    )
    replace_once(
        wsi_win32,
        "   const unsigned num_images = create_info->minImageCount;\n",
        "#ifdef FD_WDDM\n"
        "   unsigned num_images = create_info->minImageCount;\n"
        "   if (!wsi_device->sw) {\n"
        "      VkPresentModeKHR pm = wsi_swapchain_get_present_mode(wsi_device, create_info);\n"
        "      unsigned min_bufs = (pm == VK_PRESENT_MODE_IMMEDIATE_KHR ||\n"
        "                           pm == VK_PRESENT_MODE_MAILBOX_KHR) ? fd_wddm_wsi_buffer_count() : 3u;\n"
        "      if (num_images < min_bufs)\n"
        "         num_images = min_bufs;\n"
        "      if (num_images > A740_WSI_SHELL_MAX_BUFFERS)\n"
        "         num_images = A740_WSI_SHELL_MAX_BUFFERS;\n"
        "   }\n"
        "#else\n"
        "   const unsigned num_images = create_info->minImageCount;\n"
        "#endif\n",
        "src/vulkan/wsi/wsi_common_win32.cpp: align Vulkan swapchain image count 1:1 with DXGI FLIP_DISCARD backbuffers",
    )
    replace_once(
        wsi_win32,
        "   if (image_params->image_type == WSI_IMAGE_TYPE_DXGI) {\n"
        "      result = wsi_win32_surface_create_swapchain_dxgi(surface, device, wsi, create_info, chain);\n"
        "      if (result != VK_SUCCESS)\n"
        "         goto fail;\n"
        "   }\n\n"
        "   for (uint32_t image = 0; image < num_images; image++) {\n"
        "      result = wsi_win32_image_init(device, chain,\n"
        "                                    create_info, allocator,\n"
        "                                    &chain->images[image]);\n"
        "      if (result != VK_SUCCESS)\n"
        "         goto fail;\n\n"
        "      chain->base.image_count++;\n"
        "   }\n",
        "   if (image_params->image_type == WSI_IMAGE_TYPE_DXGI) {\n"
        "      result = wsi_win32_surface_create_swapchain_dxgi(surface, device, wsi, create_info, chain);\n"
        "      if (result != VK_SUCCESS)\n"
        "         goto fail;\n"
        "   }\n"
        "#ifdef FD_WDDM\n"
        "   else if (!wsi_device->sw && chain->base.blit.type == WSI_SWAPCHAIN_BUFFER_BLIT) {\n"
        "      chain->d3d11.fd = tu_wsi_wddm_fd(device);\n"
        "      if (chain->d3d11.fd < 0) {\n"
        "         result = VK_ERROR_INITIALIZATION_FAILED;\n"
        "         goto fail;\n"
        "      }\n"
        "      uint32_t bpp = 4u;\n"
        "      (void)wsi_win32_vk_to_dxgi_format(create_info->imageFormat, &bpp);\n"
        "      bool ubwc_fmt_ok = (create_info->imageFormat == VK_FORMAT_B8G8R8A8_UNORM ||\n"
        "                          create_info->imageFormat == VK_FORMAT_B8G8R8A8_SRGB ||\n"
        "                          create_info->imageFormat == VK_FORMAT_R8G8B8A8_UNORM ||\n"
        "                          create_info->imageFormat == VK_FORMAT_R8G8B8A8_SRGB ||\n"
        "                          create_info->imageFormat == VK_FORMAT_A2B10G10R10_UNORM_PACK32);\n"
        "      bool ubwc_try = ubwc_fmt_ok &&\n"
        "                      create_info->imageArrayLayers == 1u &&\n"
        "                      create_info->imageExtent.width >= 16u &&\n"
        "                      !(WSI_DEBUG & WSI_DEBUG_BUFFER) &&\n"
        "                      !(image_usage & VK_IMAGE_USAGE_STORAGE_BIT) &&\n"
        "                      fd_wddm_dpu_ubwc_ready(chain->d3d11.fd) != 0;\n"
        "      if (ubwc_try) {\n"
        "         chain->base.blit.type = WSI_SWAPCHAIN_NO_BLIT;\n"
        "         chain->base.image_info.create.tiling = VK_IMAGE_TILING_OPTIMAL;\n"
        "         chain->base.image_info.wsi.blit_src = false;\n"
        "         chain->base.image_info.finish_create = NULL;\n"
        "         chain->base.image_info.create_mem = wsi_create_wddm_direct_ubwc_mem;\n"
        "      }\n"
        "      /* Fallback to linear scanout (or buffer-blit when MESA_VK_WSI_DEBUG=buffer). */\n"
        "      if (!ubwc_try) {\n"
        "         bool linear_ok = create_info->imageArrayLayers == 1u && !(WSI_DEBUG & WSI_DEBUG_BUFFER);\n"
        "         if (linear_ok) {\n"
        "            VkFormatProperties fp;\n"
        "            memset(&fp, 0, sizeof(fp));\n"
        "            wsi_device->GetPhysicalDeviceFormatProperties(\n"
        "               wsi_device->pdevice, create_info->imageFormat, &fp);\n"
        "            VkFormatFeatureFlags req_ff = 0;\n"
        "            if (image_usage & VK_IMAGE_USAGE_COLOR_ATTACHMENT_BIT)\n"
        "               req_ff |= VK_FORMAT_FEATURE_COLOR_ATTACHMENT_BIT;\n"
        "            if (image_usage & VK_IMAGE_USAGE_SAMPLED_BIT)\n"
        "               req_ff |= VK_FORMAT_FEATURE_SAMPLED_IMAGE_BIT;\n"
        "            if (image_usage & VK_IMAGE_USAGE_STORAGE_BIT)\n"
        "               req_ff |= VK_FORMAT_FEATURE_STORAGE_IMAGE_BIT;\n"
        "            if (image_usage & VK_IMAGE_USAGE_TRANSFER_SRC_BIT)\n"
        "               req_ff |= VK_FORMAT_FEATURE_TRANSFER_SRC_BIT;\n"
        "            if (image_usage & VK_IMAGE_USAGE_TRANSFER_DST_BIT)\n"
        "               req_ff |= VK_FORMAT_FEATURE_TRANSFER_DST_BIT;\n"
        "            if ((fp.linearTilingFeatures & req_ff) != req_ff)\n"
        "               linear_ok = false;\n"
        "         }\n"
        "         if (linear_ok) {\n"
        "            VkImageCreateInfo probe_ci = chain->base.image_info.create;\n"
        "            probe_ci.tiling = VK_IMAGE_TILING_LINEAR;\n"
        "            VkImage probe_img = VK_NULL_HANDLE;\n"
        "            if (wsi_device->CreateImage(device, &probe_ci, allocator, &probe_img) == VK_SUCCESS) {\n"
        "               VkMemoryRequirements preqs;\n"
        "               VkSubresourceLayout playout;\n"
        "               VkImageSubresource psub = { VK_IMAGE_ASPECT_COLOR_BIT, 0, 0 };\n"
        "               wsi_device->GetImageMemoryRequirements(device, probe_img, &preqs);\n"
        "               wsi_device->GetImageSubresourceLayout(device, probe_img, &psub, &playout);\n"
        "               wsi_device->DestroyImage(device, probe_img, allocator);\n"
        "               if (playout.offset == 0 &&\n"
        "                   playout.rowPitch >= (VkDeviceSize)create_info->imageExtent.width * bpp &&\n"
        "                   preqs.size > 0) {\n"
        "                  chain->base.blit.type = WSI_SWAPCHAIN_NO_BLIT;\n"
        "                  chain->base.image_info.create.tiling = VK_IMAGE_TILING_LINEAR;\n"
        "                  chain->base.image_info.wsi.blit_src = false;\n"
        "                  chain->base.image_info.finish_create = NULL;\n"
        "                  chain->base.image_info.linear_stride = (uint32_t)playout.rowPitch;\n"
        "                  chain->base.image_info.linear_size = (uint32_t)preqs.size;\n"
        "                  chain->base.image_info.create_mem = wsi_create_wddm_direct_linear_mem;\n"
        "               } else {\n"
        "                  linear_ok = false;\n"
        "               }\n"
        "            } else {\n"
        "               linear_ok = false;\n"
        "            }\n"
        "         }\n"
        "         if (!linear_ok) {\n"
        "            uint32_t stride = (create_info->imageExtent.width * bpp + 255u) & ~255u;\n"
        "            uint32_t lsize = (uint32_t)(((uint64_t)stride * create_info->imageExtent.height + 4095ULL) & ~4095ULL);\n"
        "            chain->base.image_info.linear_stride = stride;\n"
        "            chain->base.image_info.linear_size = lsize;\n"
        "            chain->base.image_info.create_mem = wsi_create_wddm_direct_buffer_mem;\n"
        "         }\n"
        "      }\n"
        "   }\n"
        "#endif\n\n"
        "   for (uint32_t image = 0; image < num_images; image++) {\n"
        "      result = wsi_win32_image_init(device, chain,\n"
        "                                    create_info, allocator,\n"
        "                                    &chain->images[image]);\n"
        "#ifdef FD_WDDM\n"
        "      if (result == VK_ERROR_FORMAT_NOT_SUPPORTED && image == 0 &&\n"
        "          chain->base.image_info.create_mem == wsi_create_wddm_direct_ubwc_mem) {\n"
        "         /* Turnip declined UBWC (e.g. TU_DEBUG=noubwc or incompatible mutable format list):\n"
        "          * fall back seamlessly to linear scanout on image 0 without failing swapchain creation. */\n"
        "         chain->d3d11.created_images = 0u;\n"
        "         chain->d3d11.scanout_alloc_flags = 0u;\n"
        "         memset(&chain->images[0], 0, sizeof(chain->images[0]));\n"
        "         chain->base.image_info.create.tiling = VK_IMAGE_TILING_LINEAR;\n"
        "         chain->base.image_info.create_mem = wsi_create_wddm_direct_linear_mem;\n"
        "         result = wsi_win32_image_init(device, chain, create_info, allocator, &chain->images[0]);\n"
        "      }\n"
        "#endif\n"
        "      if (result != VK_SUCCESS)\n"
        "         goto fail;\n\n"
        "      chain->base.image_count++;\n"
        "   }\n\n"
        "#ifdef FD_WDDM\n"
        "   if (!wsi_device->sw && image_params->image_type != WSI_IMAGE_TYPE_DXGI) {\n"
        "      if (!wsi_win32_init_d3d11_dxgi(chain, surface, create_info->oldSwapchain,\n"
        "                                     surface->base.hwnd, create_info->imageExtent,\n"
        "                                     num_images, create_info->imageFormat)) {\n"
        "         result = VK_ERROR_INITIALIZATION_FAILED;\n"
        "         goto fail;\n"
        "      }\n"
        "   }\n"
        "#endif\n",
        "src/vulkan/wsi/wsi_common_win32.cpp: allocate Turnip scanout BOs first and bind directly to zero-copy WSI shell (no fallback)",
    )
    replace_once(
        wsi_win32,
        "   if (!wsi_device->sw) {\n"
        "      wsi->dxgi.factory = dxgi_get_factory(WSI_DEBUG & WSI_DEBUG_DXGI);\n",
        "   if (!wsi_device->sw && wsi_device->win32.get_d3d12_command_queue) {\n"
        "      wsi->dxgi.factory = dxgi_get_factory(WSI_DEBUG & WSI_DEBUG_DXGI);\n",
        "src/vulkan/wsi/wsi_common_win32.cpp: do not require DComp/D3D12 queue in wsi_win32_init_wsi for Turnip",
    )

    # =========================================================================
    # 8. Turnip WDDM/MSM KMD bridge, Hybrid Sparse Residency, External Memory Win32
    # =========================================================================

    # 8a. src/freedreno/vulkan/tu_cs_breadcrumbs.cc: _WIN32 no-op stubs
    tu_bc = root / "src/freedreno/vulkan/tu_cs_breadcrumbs.cc"
    tu_bc_txt = tu_bc.read_text(encoding="utf-8")
    if "#ifdef _WIN32" not in tu_bc_txt:
        tu_bc.write_text(
            "/* Copyright © 2022 Igalia S.L. - SPDX-License-Identifier: MIT */\n"
            "#ifdef _WIN32\n"
            "#include \"tu_cs.h\"\n"
            "#include \"tu_device.h\"\n"
            "void tu_breadcrumbs_init(struct tu_device *device) { device->breadcrumbs_ctx = NULL; }\n"
            "void tu_breadcrumbs_finish(struct tu_device *device) { (void)device; }\n"
            "void tu_cs_emit_sync_breadcrumb(struct tu_cs *cs, uint8_t opcode, uint16_t cnt) { (void)cs; (void)opcode; (void)cnt; }\n"
            "#else\n"
            + tu_bc_txt
            + "\n#endif\n",
            encoding="utf-8",
        )
        print("[OK] src/freedreno/vulkan/tu_cs_breadcrumbs.cc: _WIN32 no-op stubs")
    else:
        print("[already] src/freedreno/vulkan/tu_cs_breadcrumbs.cc: _WIN32 no-op stubs")

    # 8b. src/freedreno/vulkan/tu_knl.h: track WDDM sparse VMA reservation
    replace_once(
        root / "src/freedreno/vulkan/tu_knl.h",
        "      struct {\n"
        "         uint64_t iova;\n"
        "         uint64_t size;\n"
        "         bool backs_lazy_bo;\n"
        "      } msm;\n",
        "      struct {\n"
        "         uint64_t iova;\n"
        "         uint64_t size;\n"
        "         bool backs_lazy_bo;\n"
        "         bool wddm_reserved;\n"
        "      } msm;\n",
        "src/freedreno/vulkan/tu_knl.h: add wddm_reserved flag to tu_sparse_vma::msm",
    )

    # 8c. src/freedreno/vulkan/tu_knl.cc: unmap, sync_cache, enumerate, try_create
    tu_knl_cc = root / "src/freedreno/vulkan/tu_knl.cc"
    replace_once(
        tu_knl_cc,
        """   return queue->device->instance->knl->queue_submit(queue, submit,
                                                     waits, wait_count,
                                                     signals, signal_count,
                                                     u_trace_submission_data);
""",
        """#ifdef FD_WDDM
   int64_t start = fd_wddm_trace_begin();
#endif
   VkResult result = queue->device->instance->knl->queue_submit(
      queue, submit, waits, wait_count, signals, signal_count, u_trace_submission_data);
#ifdef FD_WDDM
   if (start)
      fd_wddm_trace_end(FD_WDDM_SUBMIT, start);
#endif
   return result;
""",
        "Turnip: time the kernel backend including BO list locking and marshaling",
    )
    replace_once(
        tu_knl_cc,
        "   if (reserve) {\n"
        "      void *map = mmap(bo->map, bo->size, PROT_NONE,\n"
        "                 MAP_PRIVATE | MAP_ANONYMOUS | MAP_FIXED, -1, 0);\n"
        "      if (map == MAP_FAILED)\n"
        "         return vk_errorf(dev, VK_ERROR_MEMORY_MAP_FAILED,\n"
        "                          \"Failed to replace mapping with reserved memory\");\n"
        "   } else {\n"
        "      munmap(bo->map, bo->size);\n"
        "   }\n",
        "#ifdef FD_WDDM\n"
        "   (void)reserve;\n"
        "   munmap(bo->map, bo->size);\n"
        "#else\n"
        "   if (reserve) {\n"
        "      void *map = mmap(bo->map, bo->size, PROT_NONE,\n"
        "                 MAP_PRIVATE | MAP_ANONYMOUS | MAP_FIXED, -1, 0);\n"
        "      if (map == MAP_FAILED)\n"
        "         return vk_errorf(dev, VK_ERROR_MEMORY_MAP_FAILED,\n"
        "                          \"Failed to replace mapping with reserved memory\");\n"
        "   } else {\n"
        "      munmap(bo->map, bo->size);\n"
        "   }\n"
        "#endif\n",
        "src/freedreno/vulkan/tu_knl.cc: avoid MAP_FIXED in tu_bo_unmap on FD_WDDM",
    )
    replace_once(
        tu_knl_cc,
        "   char *start = static_cast<char *>(bo->map) + offset;\n\n"
        "   size = size == VK_WHOLE_SIZE ? (bo->size - offset) : size;\n"
        "   if (op == TU_MEM_SYNC_CACHE_TO_GPU) {\n"
        "      util_flush_range(start, size);\n"
        "   } else {\n"
        "      util_flush_inval_range(start, size);\n"
        "   }\n",
        "#if DETECT_OS_WINDOWS\n"
        "   (void)dev; (void)bo; (void)offset; (void)size; (void)op;\n"
        "   __sync_synchronize();\n"
        "#else\n"
        "   char *start = static_cast<char *>(bo->map) + offset;\n\n"
        "   size = size == VK_WHOLE_SIZE ? (bo->size - offset) : size;\n"
        "   if (op == TU_MEM_SYNC_CACHE_TO_GPU) {\n"
        "      util_flush_range(start, size);\n"
        "   } else {\n"
        "      util_flush_inval_range(start, size);\n"
        "   }\n"
        "#endif\n",
        "src/freedreno/vulkan/tu_knl.cc: avoid EL0 cache flush ops in tu_bo_sync_cache on Windows",
    )
    replace_once(
        tu_knl_cc,
        "VkResult\n"
        "tu_enumerate_devices(struct vk_instance *vk_instance)\n"
        "{\n"
        "#ifdef TU_HAS_KGSL\n",
        "VkResult\n"
        "tu_enumerate_devices(struct vk_instance *vk_instance)\n"
        "{\n"
        "#if defined(FD_WDDM) && defined(TU_HAS_MSM)\n"
        "   struct tu_instance *instance =\n"
        "      container_of(vk_instance, struct tu_instance, vk);\n"
        "   int fd = fd_wddm_open_kmt();\n"
        "   if (fd < 0)\n"
        "      return VK_ERROR_INCOMPATIBLE_DRIVER;\n"
        "   drmVersionPtr version = drmGetVersion(fd);\n"
        "   if (!version) {\n"
        "      fd_wddm_close(fd);\n"
        "      return VK_ERROR_INCOMPATIBLE_DRIVER;\n"
        "   }\n"
        "   struct tu_physical_device *device = NULL;\n"
        "   VkResult result = VK_ERROR_INCOMPATIBLE_DRIVER;\n"
        "   if (strcmp(version->name, \"msm\") == 0)\n"
        "      result = tu_knl_drm_msm_load(instance, fd, version, &device);\n"
        "   drmFreeVersion(version);\n"
        "   if (result != VK_SUCCESS) {\n"
        "      fd_wddm_close(fd);\n"
        "      vk_free(&instance->vk.alloc, device);\n"
        "      return result;\n"
        "   }\n"
        "   device->master_fd = -1;\n"
        "   device->kgsl_dma_fd = -1;\n"
        "   device->has_master = false;\n"
        "   device->has_local = false;\n"
        "   snprintf(device->fd_path, ARRAY_SIZE(device->fd_path), \"wddm://adreno740\");\n"
        "   result = tu_physical_device_init(device, instance);\n"
        "   if (result != VK_SUCCESS) {\n"
        "      fd_wddm_close(fd);\n"
        "      vk_free(&instance->vk.alloc, device);\n"
        "      return result;\n"
        "   }\n"
        "   list_addtail(&device->vk.link, &instance->vk.physical_devices.list);\n"
        "   return VK_SUCCESS;\n"
        "#elif defined(TU_HAS_KGSL)\n",
        "src/freedreno/vulkan/tu_knl.cc: enumerate Adreno 740 via fd_wddm_open_kmt() on Windows",
    )
    replace_once(
        tu_knl_cc,
        "   struct stat st;\n\n"
        "   if (stat(primary_path, &st) == 0) {\n",
        "#ifdef FD_WDDM\n"
        "   device->has_master = false;\n"
        "   device->has_local = false;\n"
        "#else\n"
        "   struct stat st;\n\n"
        "   if (stat(primary_path, &st) == 0) {\n",
        "src/freedreno/vulkan/tu_knl.cc: guard stat/major/minor in tu_physical_device_try_create",
    )
    replace_once(
        tu_knl_cc,
        "      result = vk_errorf(instance, VK_ERROR_INITIALIZATION_FAILED,\n"
        "                         \"failed to stat DRM render node %s\", path);\n"
        "      goto out;\n"
        "   }\n",
        "      result = vk_errorf(instance, VK_ERROR_INITIALIZATION_FAILED,\n"
        "                         \"failed to stat DRM render node %s\", path);\n"
        "      goto out;\n"
        "   }\n"
        "#endif\n",
        "src/freedreno/vulkan/tu_knl.cc: close FD_WDDM guard around stat/major/minor",
    )

    # 8d. src/freedreno/vulkan/tu_knl_drm.cc:
    #     - 64 KiB Windows GPU VA alignment
    #     - DRM_IOCTL_GEM_FLINK export under FD_WDDM
    tu_drm_cc = root / "src/freedreno/vulkan/tu_knl_drm.cc"
    replace_once(
        tu_drm_cc,
        "   *iova = 0;\n\n"
        "   if (flags & TU_BO_ALLOC_NO_32B_ROLLOVER)\n"
        "      dev->vma.nospan_shift = 32;\n"
        "   else\n"
        "      dev->vma.nospan_shift = 0;\n\n"
        "   if (flags & TU_BO_ALLOC_REPLAYABLE) {\n"
        "      if (client_iova) {\n"
        "         if (util_vma_heap_alloc_addr(&dev->vma, client_iova, size)) {\n"
        "            *iova = client_iova;\n"
        "         } else {\n"
        "            return VK_ERROR_INVALID_OPAQUE_CAPTURE_ADDRESS;\n"
        "         }\n"
        "      } else {\n"
        "         /* We have to separate replayable IOVAs from ordinary one in order to\n"
        "          * for them not to clash. The easiest way to do this is to allocate\n"
        "          * them from the other end of the address space.\n"
        "          */\n"
        "         dev->vma.alloc_high = true;\n"
        "         *iova = util_vma_heap_alloc(&dev->vma, size, MAX2(os_page_size, align));\n"
        "      }\n"
        "   } else {\n"
        "      dev->vma.alloc_high = false;\n"
        "      *iova = util_vma_heap_alloc(&dev->vma, size, MAX2(os_page_size, align));\n"
        "   }\n",
        "   *iova = 0;\n"
        "   uint64_t alignment = MAX2(os_page_size, align);\n"
        "#ifdef _WIN32\n"
        "   /* D3D12 buffer addresses require 64 KiB alignment independently of CPU page size. */\n"
        "   alignment = MAX2(alignment, 65536ULL);\n"
        "#endif\n\n"
        "   if (flags & TU_BO_ALLOC_NO_32B_ROLLOVER)\n"
        "      dev->vma.nospan_shift = 32;\n"
        "   else\n"
        "      dev->vma.nospan_shift = 0;\n\n"
        "   if (flags & TU_BO_ALLOC_REPLAYABLE) {\n"
        "      if (client_iova) {\n"
        "         if (util_vma_heap_alloc_addr(&dev->vma, client_iova, size)) {\n"
        "            *iova = client_iova;\n"
        "         } else {\n"
        "            return VK_ERROR_INVALID_OPAQUE_CAPTURE_ADDRESS;\n"
        "         }\n"
        "      } else {\n"
        "         /* We have to separate replayable IOVAs from ordinary one in order to\n"
        "          * for them not to clash. The easiest way to do this is to allocate\n"
        "          * them from the other end of the address space.\n"
        "          */\n"
        "         dev->vma.alloc_high = true;\n"
        "         *iova = util_vma_heap_alloc(&dev->vma, size, alignment);\n"
        "      }\n"
        "   } else {\n"
        "      dev->vma.alloc_high = false;\n"
        "      *iova = util_vma_heap_alloc(&dev->vma, size, alignment);\n"
        "   }\n",
        "src/freedreno/vulkan/tu_knl_drm.cc: enforce 64 KiB Windows GPU VA alignment (2ca2cfd3)",
    )
    replace_once(
        tu_drm_cc,
        "int\n"
        "tu_drm_export_dmabuf(struct tu_device *dev, struct tu_bo *bo)\n"
        "{\n"
        "   int prime_fd;\n"
        "   int ret = drmPrimeHandleToFD(dev->fd, bo->gem_handle,\n"
        "                                DRM_CLOEXEC | DRM_RDWR, &prime_fd);\n\n"
        "   return ret == 0 ? prime_fd : -1;\n"
        "}\n",
        "int\n"
        "tu_drm_export_dmabuf(struct tu_device *dev, struct tu_bo *bo)\n"
        "{\n"
        "#ifdef FD_WDDM\n"
        "   struct drm_gem_flink flink = {};\n"
        "   flink.handle = bo->gem_handle;\n"
        "   if (drmIoctl(dev->fd, DRM_IOCTL_GEM_FLINK, &flink) != 0 || flink.name == 0)\n"
        "      return -1;\n"
        "   return (int)flink.name;\n"
        "#else\n"
        "   int prime_fd;\n"
        "   int ret = drmPrimeHandleToFD(dev->fd, bo->gem_handle,\n"
        "                                DRM_CLOEXEC | DRM_RDWR, &prime_fd);\n\n"
        "   return ret == 0 ? prime_fd : -1;\n"
        "#endif\n"
        "}\n",
        "src/freedreno/vulkan/tu_knl_drm.cc: export MSM GEM flink name under FD_WDDM",
    )

    # 8e. src/freedreno/vulkan/tu_knl_drm_msm.cc:
    #     - KMT channel open/close
    #     - WDDM hybrid DRM_MSM_VM_BIND sparse residency bridge (zero KMD changes needed!)
    #     - GEM flink import + scoped zombie_vmas purge (zero vma_mutex deadlock!)
    #     - Fix sync_types[1] when native DRM_CAP_SYNCOBJ_TIMELINE is supported
    tu_msm_cc = root / "src/freedreno/vulkan/tu_knl_drm_msm.cc"
    replace_once(
        tu_msm_cc,
        "   /* Allocate without wait timeline semaphores */\n",
        """   /* Include the extra graphics/sparse synchronization slots. */
   alignas(8) struct drm_msm_syncobj inline_in[8] = {}, inline_out[8] = {};
   static_assert(sizeof(inline_in) + sizeof(inline_out) < 2048, "syncobj stack budget");
   const uint64_t nr_in = (uint64_t)wait_count + extra_wait_count;
   const uint64_t nr_out = (uint64_t)signal_count + extra_signal_count;
   if (nr_in > UINT32_MAX || nr_out > UINT32_MAX ||
       nr_in > SIZE_MAX / sizeof(*in_syncobjs) ||
       nr_out > SIZE_MAX / sizeof(*out_syncobjs))
      return vk_error(queue, VK_ERROR_OUT_OF_HOST_MEMORY);

""",
        "Turnip msm_queue_submit: bounded inline syncobjs and checked allocation sizes",
    )
    for side, count in (("in", "wait"), ("out", "signal")):
        replace_once(
            tu_msm_cc,
            f"""   {side}_syncobjs = static_cast<struct drm_msm_syncobj *>(vk_zalloc(
      &queue->device->vk.alloc,
      ({count}_count + extra_{count}_count) * sizeof(*{side}_syncobjs), 8,
      VK_SYSTEM_ALLOCATION_SCOPE_DEVICE));
""",
            f"""   {side}_syncobjs = nr_{side} <= ARRAY_SIZE(inline_{side}) ? inline_{side} :
      static_cast<struct drm_msm_syncobj *>(vk_zalloc(
         &queue->device->vk.alloc, (size_t)nr_{side} * sizeof(*{side}_syncobjs), 8,
         VK_SYSTEM_ALLOCATION_SCOPE_DEVICE));
""",
            f"Turnip msm_queue_submit: inline {side} syncobjs with Vulkan allocator fallback",
        )
        replace_once(
            tu_msm_cc,
            f"   vk_free(&queue->device->vk.alloc, {side}_syncobjs);\n",
            f"   if ({side}_syncobjs != inline_{side})\n"
            f"      vk_free(&queue->device->vk.alloc, {side}_syncobjs);\n",
            f"Turnip msm_queue_submit: release only heap {side} syncobjs on all exits",
        )
    replace_once(
        tu_msm_cc,
        "#include \"tu_rmv.h\"\n",
        "#include \"tu_rmv.h\"\n\n"
        "#ifdef FD_WDDM\n"
        "#include <windows.h>\n"
        "/* Adreno 740 WDDM KMD DRM_MSM_VM_BIND ABI (kmd/src/msm_drm_k.h) */\n"
        "#define WDDM_MSM_VM_BIND_OP_MAP         1u\n"
        "#define WDDM_MSM_VM_BIND_OP_MAP_NULL    2u\n"
        "#define WDDM_MSM_VM_BIND_OP_UNMAP       3u\n"
        "#define WDDM_MSM_VM_BIND_OP_RESERVE     4u\n"
        "#define WDDM_MSM_VM_BIND_OP_RELEASE     5u\n"
        "#define WDDM_MSM_VM_BIND_FLAG_MAP_NULL  (1u << 0)\n"
        "#define WDDM_MSM_VM_BIND_MAX_OPS        16384u\n\n"
        "struct wddm_drm_msm_vm_bind_op {\n"
        "   uint32_t op;\n"
        "   uint32_t handle;\n"
        "   uint64_t obj_offset;\n"
        "   uint64_t iova;\n"
        "   uint64_t range;\n"
        "   uint32_t flags;\n"
        "   uint32_t pad;\n"
        "};\n\n"
        "struct wddm_drm_msm_vm_bind {\n"
        "   uint32_t flags;\n"
        "   uint32_t nr_ops;\n"
        "   uint64_t ops;\n"
        "   uint32_t nr_in_syncobjs;\n"
        "   uint32_t nr_out_syncobjs;\n"
        "   uint64_t in_syncobjs;\n"
        "   uint64_t out_syncobjs;\n"
        "   uint32_t syncobj_stride;\n"
        "   uint32_t pad;\n"
        "};\n"
        "#endif\n",
        "src/freedreno/vulkan/tu_knl_drm_msm.cc: add WDDM KMD DRM_MSM_VM_BIND ABI structs",
    )
    replace_once(
        tu_msm_cc,
        "   int fd = open(dev->physical_device->fd_path, O_RDWR | O_CLOEXEC);\n",
        "#ifdef FD_WDDM\n"
        "   int fd = fd_wddm_open_kmt();\n"
        "#else\n"
        "   int fd = open(dev->physical_device->fd_path, O_RDWR | O_CLOEXEC);\n"
        "#endif\n",
        "src/freedreno/vulkan/tu_knl_drm_msm.cc: open KMT channel in msm_device_init",
    )
    replace_once(
        tu_msm_cc,
        "   ret = tu_drm_get_param(fd, MSM_PARAM_FAULTS, &dev->fault_count);\n"
        "   if (ret != 0) {\n"
        "      close(fd);\n",
        "   ret = tu_drm_get_param(fd, MSM_PARAM_FAULTS, &dev->fault_count);\n"
        "   if (ret != 0) {\n"
        "#ifdef FD_WDDM\n"
        "      fd_wddm_close(fd);\n"
        "#else\n"
        "      close(fd);\n"
        "#endif\n",
        "src/freedreno/vulkan/tu_knl_drm_msm.cc: use fd_wddm_close on msm_device_init error path",
    )
    replace_once(
        root / "src/freedreno/vulkan/tu_device.h",
        "   uint64_t fault_count;\n",
        """   uint64_t fault_count;
#ifdef FD_WDDM
   uint64_t wddm_initial_fault_count;
   uint64_t wddm_last_clean_ms;
   bool wddm_cache_status;
#endif
""",
        "Turnip: keep the WDDM status cache local to each device",
    )
    replace_once(
        tu_msm_cc,
        "   dev->vk.copy_sync_payloads = vk_drm_syncobj_copy_payloads;\n",
        """#ifdef FD_WDDM
   dev->wddm_initial_fault_count = dev->fault_count;
   dev->wddm_last_clean_ms = UINT64_MAX;
   dev->wddm_cache_status = !debug_get_bool_option("TOPAZ_DISABLE_STATUS_CACHE", false);
#endif
   dev->vk.copy_sync_payloads = vk_drm_syncobj_copy_payloads;
""",
        "Turnip: require a first status query even immediately after initialization",
    )
    msm_check = """   uint64_t last_fault_count = device->fault_count;
   int ret = tu_drm_get_param(device->fd, MSM_PARAM_FAULTS, &device->fault_count);
   if (ret != 0)
      return vk_device_set_lost(&device->vk, "error getting GPU fault count: %d", ret);

   if (last_fault_count != device->fault_count)
      return vk_device_set_lost(&device->vk, "GPU faulted or hung");
"""
    replace_once(
        tu_msm_cc,
        msm_check,
        """#ifdef FD_WDDM
   /* A clean count must still match the device's initialization baseline.
    * Query into a local so concurrent waiters cannot overwrite each other's
    * results. Timestamp the start of the query to bound the reuse window.
    */
   const uint64_t now = GetTickCount64();
   const uint64_t last = __atomic_load_n(&device->wddm_last_clean_ms, __ATOMIC_RELAXED);
   const uint64_t faults = __atomic_load_n(&device->fault_count, __ATOMIC_RELAXED);
   if (device->wddm_cache_status && last != UINT64_MAX && now - last < 16 &&
       faults == device->wddm_initial_fault_count)
      return vk_device_is_lost(&device->vk) ? VK_ERROR_DEVICE_LOST : VK_SUCCESS;

   uint64_t current;
   int ret = tu_drm_get_param(device->fd, MSM_PARAM_FAULTS, &current);
   if (ret != 0)
      return vk_device_set_lost(&device->vk, "error getting GPU fault count: %d", ret);
   if (current != faults || current != device->wddm_initial_fault_count) {
      __atomic_store_n(&device->fault_count, current, __ATOMIC_RELAXED);
      return vk_device_set_lost(&device->vk, "GPU faulted or hung");
   }
   __atomic_store_n(&device->wddm_last_clean_ms, now, __ATOMIC_RELAXED);
#else
""" + msm_check + "#endif\n",
        "Turnip: reuse clean WDDM fault checks for less than 16 ms",
    )
    replace_once(
        tu_msm_cc,
        "static void\n"
        "msm_device_finish(struct tu_device *dev)\n"
        "{\n"
        "   close(dev->fd);\n"
        "}\n",
        "static void\n"
        "msm_device_finish(struct tu_device *dev)\n"
        "{\n"
        "#ifdef FD_WDDM\n"
        "   fd_wddm_close(dev->fd);\n"
        "#else\n"
        "   close(dev->fd);\n"
        "#endif\n"
        "}\n",
        "src/freedreno/vulkan/tu_knl_drm_msm.cc: close KMT channel in msm_device_finish",
    )
    replace_once(
        tu_msm_cc,
        "   if (queue->type == TU_QUEUE_SPARSE ||\n"
        "       dev->physical_device->has_vm_bind) {\n",
        "#ifdef FD_WDDM\n"
        "   if (dev->physical_device->has_vm_bind) {\n"
        "#else\n"
        "   if (queue->type == TU_QUEUE_SPARSE ||\n"
        "       dev->physical_device->has_vm_bind) {\n"
        "#endif\n",
        "src/freedreno/vulkan/tu_knl_drm_msm.cc: skip MSM_SUBMITQUEUE_VM_BIND on WDDM hybrid sparse queue",
    )
    replace_once(
        tu_msm_cc,
        "fail_gfx_syncobj:\n"
        "   if (queue->type == TU_QUEUE_SPARSE || dev->physical_device->has_vm_bind) {\n"
        "      drmCommandWrite(dev->fd, DRM_MSM_SUBMITQUEUE_CLOSE,\n"
        "                      &queue->sparse_queue_id, sizeof(uint32_t));\n"
        "   }\n",
        "fail_gfx_syncobj:\n"
        "   if (queue->sparse_queue_id) {\n"
        "      drmCommandWrite(dev->fd, DRM_MSM_SUBMITQUEUE_CLOSE,\n"
        "                      &queue->sparse_queue_id, sizeof(uint32_t));\n"
        "   }\n",
        "src/freedreno/vulkan/tu_knl_drm_msm.cc: guard sparse_queue_id close on error path",
    )
    replace_once(
        tu_msm_cc,
        "   /* lseek() to get the real size */\n"
        "   off_t real_size = lseek(prime_fd, 0, SEEK_END);\n"
        "   lseek(prime_fd, 0, SEEK_SET);\n"
        "   if (real_size < 0 || static_cast<uint64_t>(real_size) < size)\n"
        "      return vk_error(dev, VK_ERROR_INVALID_EXTERNAL_HANDLE);\n\n"
        "   /* iova allocation needs to consider the object's *real* size: */\n"
        "   size = real_size;\n\n"
        "   /* Importing the same dmabuf several times would yield the same\n"
        "    * gem_handle. Thus there could be a race when destroying\n"
        "    * BO and importing the same dmabuf from different threads.\n"
        "    * We must not permit the creation of dmabuf BO and its release\n"
        "    * to happen in parallel.\n"
        "    */\n"
        "   u_rwlock_wrlock(&dev->dma_bo_lock);\n\n"
        "   uint32_t gem_handle;\n"
        "   int ret = drmPrimeFDToHandle(dev->fd, prime_fd,\n"
        "                                &gem_handle);\n"
        "   if (ret) {\n"
        "      u_rwlock_wrunlock(&dev->dma_bo_lock);\n"
        "      return vk_error(dev, VK_ERROR_INVALID_EXTERNAL_HANDLE);\n"
        "   }\n",
        "   uint32_t gem_handle = 0;\n"
        "#ifdef FD_WDDM\n"
        "   uint32_t gem_name = (static_cast<uint32_t>(prime_fd) & 0x40000000u)\n"
        "                          ? (static_cast<uint32_t>(prime_fd) & 0x3fffffffu)\n"
        "                          : static_cast<uint32_t>(prime_fd);\n"
        "   if (gem_name == 0)\n"
        "      return vk_error(dev, VK_ERROR_INVALID_EXTERNAL_HANDLE);\n\n"
        "   u_rwlock_wrlock(&dev->dma_bo_lock);\n\n"
        "   struct drm_gem_open open_arg = {};\n"
        "   open_arg.name = gem_name;\n"
        "   if (drmIoctl(dev->fd, DRM_IOCTL_GEM_OPEN, &open_arg) != 0 ||\n"
        "       open_arg.handle == 0) {\n"
        "      u_rwlock_wrunlock(&dev->dma_bo_lock);\n"
        "      return vk_error(dev, VK_ERROR_INVALID_EXTERNAL_HANDLE);\n"
        "   }\n"
        "   gem_handle = open_arg.handle;\n"
        "   struct tu_bo *check_bo = tu_device_lookup_bo(dev, gem_handle);\n"
        "   if (!check_bo || open_arg.size == 0 || open_arg.size < size) {\n"
        "      bool in_zombie = false;\n"
        "      if (dev->physical_device->has_set_iova && !dev->physical_device->has_vm_bind) {\n"
        "         msm_vma_lock(dev);\n"
        "         struct tu_zombie_vma *zvma;\n"
        "         u_vector_foreach (zvma, &dev->zombie_vmas) {\n"
        "            if (zvma->gem_handle == gem_handle) {\n"
        "               in_zombie = true;\n"
        "               break;\n"
        "            }\n"
        "         }\n"
        "         msm_vma_unlock(dev);\n"
        "      }\n"
        "      if ((!check_bo || check_bo->refcnt == 0) && !in_zombie)\n"
        "         msm_common_gem_close(dev->fd, gem_handle);\n"
        "      u_rwlock_wrunlock(&dev->dma_bo_lock);\n"
        "      return vk_error(dev, VK_ERROR_INVALID_EXTERNAL_HANDLE);\n"
        "   }\n"
        "   if (check_bo->refcnt == 0 && dev->physical_device->has_set_iova &&\n"
        "       !dev->physical_device->has_vm_bind) {\n"
        "      msm_vma_lock(dev);\n"
        "      struct tu_zombie_vma *zvma;\n"
        "      u_vector_foreach (zvma, &dev->zombie_vmas) {\n"
        "         if (zvma->gem_handle == gem_handle) {\n"
        "            if (dev->queues[0] && dev->queue_count[0] > 0 && zvma->fence > 0)\n"
        "               tu_wait_fence(dev, dev->queues[0]->msm_queue_id, zvma->fence, 3000000000);\n"
        "            struct drm_msm_gem_info zreq = {};\n"
        "            zreq.handle = gem_handle;\n"
        "            zreq.info = MSM_INFO_SET_IOVA;\n"
        "            zreq.value = 0;\n"
        "            drmCommandWriteRead(dev->fd, DRM_MSM_GEM_INFO, &zreq, sizeof(zreq));\n"
        "            if (zvma->iova && zvma->size)\n"
        "               util_vma_heap_free(&dev->vma, zvma->iova, zvma->size);\n"
        "            zvma->gem_handle = 0;\n"
        "         }\n"
        "      }\n"
        "      msm_vma_unlock(dev);\n"
        "   }\n"
        "   size = open_arg.size;\n"
        "#else\n"
        "   /* lseek() to get the real size */\n"
        "   off_t real_size = lseek(prime_fd, 0, SEEK_END);\n"
        "   lseek(prime_fd, 0, SEEK_SET);\n"
        "   if (real_size < 0 || static_cast<uint64_t>(real_size) < size)\n"
        "      return vk_error(dev, VK_ERROR_INVALID_EXTERNAL_HANDLE);\n\n"
        "   /* iova allocation needs to consider the object's *real* size: */\n"
        "   size = real_size;\n\n"
        "   /* Importing the same dmabuf several times would yield the same\n"
        "    * gem_handle. Thus there could be a race when destroying\n"
        "    * BO and importing the same dmabuf from different threads.\n"
        "    * We must not permit the creation of dmabuf BO and its release\n"
        "    * to happen in parallel.\n"
        "    */\n"
        "   u_rwlock_wrlock(&dev->dma_bo_lock);\n\n"
        "   int ret = drmPrimeFDToHandle(dev->fd, prime_fd,\n"
        "                                &gem_handle);\n"
        "   if (ret) {\n"
        "      u_rwlock_wrunlock(&dev->dma_bo_lock);\n"
        "      return vk_error(dev, VK_ERROR_INVALID_EXTERNAL_HANDLE);\n"
        "   }\n"
        "#endif\n",
        "src/freedreno/vulkan/tu_knl_drm_msm.cc: WDDM GEM flink import + deadlock-safe zombie_vmas purge",
    )
    replace_once(
        tu_msm_cc,
        "   uint32_t gem_handle;\n"
        "   int ret = msm_common_gem_new(dev->fd, size, msm_flags, &gem_handle);\n",
        "   uint32_t gem_handle;\n"
        "#ifdef FD_WDDM\n"
        "   /* Keep shareable / cross-process BOs on stable KMD GEM backing (bypassing\n"
        "    * per-process pageable VidMm shells without forcing WC scanout memory) so\n"
        "    * producer GEM_CLOSE can never rip backing pages from DWM or consumers. */\n"
        "   bool wddm_no_vidmm = (flags & (TU_BO_ALLOC_SHAREABLE | TU_BO_ALLOC_IMPLICIT_SYNC)) != 0;\n"
        "   if (wddm_no_vidmm)\n"
        "      fd_wddm_set_no_vidmm_hint(1);\n"
        "#endif\n"
        "   int ret = msm_common_gem_new(dev->fd, size, msm_flags, &gem_handle);\n"
        "#ifdef FD_WDDM\n"
        "   if (wddm_no_vidmm)\n"
        "      fd_wddm_set_no_vidmm_hint(0);\n"
        "#endif\n",
        "src/freedreno/vulkan/tu_knl_drm_msm.cc: bypass VidMm shell for shareable/cross-process BOs",
    )
    replace_once(
        tu_msm_cc,
        "   out_vma->msm.size = size;\n\n"
        "   result = tu_allocate_iova(dev, 0, size, align, client_iova, bo_flags,\n"
        "                             &out_vma->msm.iova);\n\n"
        "   if (result != VK_SUCCESS)\n"
        "      return result;\n\n"
        "   if (flags & TU_SPARSE_VMA_MAP_ZERO) {\n"
        "      assert(dev->physical_device->has_vm_bind);\n"
        "      result = tu_map_vm_bind(dev, MSM_VM_BIND_OP_MAP_NULL, 0,\n"
        "                              out_vma->msm.iova, 0, 0, size);\n"
        "   }\n",
        "   out_vma->msm.wddm_reserved = false;\n"
        "#ifdef FD_WDDM\n"
        "   bool wddm_sparse = !dev->physical_device->has_vm_bind && base &&\n"
        "      (base->type == VK_OBJECT_TYPE_BUFFER || base->type == VK_OBJECT_TYPE_IMAGE);\n"
        "   if (wddm_sparse) {\n"
        "      size = align64(size, 65536ULL);\n"
        "      align = MAX2(align, 65536ULL);\n"
        "   }\n"
        "#endif\n"
        "   out_vma->msm.size = size;\n\n"
        "   result = tu_allocate_iova(dev, 0, size, align, client_iova, bo_flags,\n"
        "                             &out_vma->msm.iova);\n\n"
        "   if (result != VK_SUCCESS)\n"
        "      return result;\n\n"
        "#ifdef FD_WDDM\n"
        "   if (wddm_sparse) {\n"
        "      struct wddm_drm_msm_vm_bind_op op = {};\n"
        "      op.op = WDDM_MSM_VM_BIND_OP_RESERVE;\n"
        "      op.iova = out_vma->msm.iova;\n"
        "      op.range = size;\n"
        "      op.flags = (flags & TU_SPARSE_VMA_MAP_ZERO) ? WDDM_MSM_VM_BIND_FLAG_MAP_NULL : 0u;\n"
        "      struct wddm_drm_msm_vm_bind req = {};\n"
        "      req.nr_ops = 1;\n"
        "      req.ops = static_cast<uint64_t>(reinterpret_cast<uintptr_t>(&op));\n"
        "      if (drmCommandWriteRead(dev->fd, DRM_MSM_VM_BIND, &req, sizeof(req)) != 0) {\n"
        "         tu_free_iova(dev, out_vma->msm.iova, size);\n"
        "         return vk_error(dev, VK_ERROR_OUT_OF_DEVICE_MEMORY);\n"
        "      }\n"
        "      out_vma->msm.wddm_reserved = true;\n"
        "   } else\n"
        "#endif\n"
        "   if (flags & TU_SPARSE_VMA_MAP_ZERO) {\n"
        "      assert(dev->physical_device->has_vm_bind);\n"
        "      result = tu_map_vm_bind(dev, MSM_VM_BIND_OP_MAP_NULL, 0,\n"
        "                              out_vma->msm.iova, 0, 0, size);\n"
        "   }\n",
        "src/freedreno/vulkan/tu_knl_drm_msm.cc: WDDM sparse VMA OP_RESERVE in msm_sparse_vma_init",
    )
    replace_once(
        tu_msm_cc,
        "   if (dev->physical_device->has_vm_bind) {\n"
        "      tu_map_vm_bind(dev, MSM_VM_BIND_OP_UNMAP, 0, vma->msm.iova, 0, 0,\n"
        "                     vma->msm.size);\n"
        "   }\n",
        "   if (dev->physical_device->has_vm_bind) {\n"
        "      tu_map_vm_bind(dev, MSM_VM_BIND_OP_UNMAP, 0, vma->msm.iova, 0, 0,\n"
        "                     vma->msm.size);\n"
        "   }\n"
        "#ifdef FD_WDDM\n"
        "   else if (vma->msm.wddm_reserved) {\n"
        "      struct wddm_drm_msm_vm_bind_op op = {};\n"
        "      op.op = WDDM_MSM_VM_BIND_OP_RELEASE;\n"
        "      op.iova = vma->msm.iova;\n"
        "      op.range = vma->msm.size;\n"
        "      struct wddm_drm_msm_vm_bind req = {};\n"
        "      req.nr_ops = 1;\n"
        "      req.ops = static_cast<uint64_t>(reinterpret_cast<uintptr_t>(&op));\n"
        "      drmCommandWriteRead(dev->fd, DRM_MSM_VM_BIND, &req, sizeof(req));\n"
        "      vma->msm.wddm_reserved = false;\n"
        "   }\n"
        "#endif\n",
        "src/freedreno/vulkan/tu_knl_drm_msm.cc: WDDM sparse VMA OP_RELEASE in msm_sparse_vma_finish",
    )
    replace_once(
        tu_msm_cc,
        "      if (nr_ops > 1)\n"
        "         qsort(submit->binds.data, nr_ops, sizeof(struct drm_msm_vm_bind_op),\n"
        "               compare_binds);\n\n"
        "      u_rwlock_rdlock(&queue->device->vm_bind_fence_lock);\n",
        "      if (nr_ops > 1)\n"
        "         qsort(submit->binds.data, nr_ops, sizeof(struct drm_msm_vm_bind_op),\n"
        "               compare_binds);\n\n"
        "#ifdef FD_WDDM\n"
        "      if (!has_vm_bind) {\n"
        "         ret = 0;\n"
        "         if (nr_ops == 0) {\n"
        "            struct wddm_drm_msm_vm_bind wreq = {};\n"
        "            wreq.nr_in_syncobjs = wait_count + extra_wait_count;\n"
        "            wreq.nr_out_syncobjs = signal_count + extra_signal_count;\n"
        "            wreq.in_syncobjs = static_cast<uint64_t>(reinterpret_cast<uintptr_t>(in_syncobjs));\n"
        "            wreq.out_syncobjs = static_cast<uint64_t>(reinterpret_cast<uintptr_t>(out_syncobjs));\n"
        "            wreq.syncobj_stride = sizeof(struct drm_msm_syncobj);\n"
        "            ret = drmCommandWriteRead(queue->device->fd, DRM_MSM_VM_BIND, &wreq, sizeof(wreq));\n"
        "         } else {\n"
        "            struct drm_msm_vm_bind_op *raw_ops =\n"
        "               static_cast<struct drm_msm_vm_bind_op *>(submit->binds.data);\n"
        "            struct wddm_drm_msm_vm_bind_op *wops =\n"
        "               static_cast<struct wddm_drm_msm_vm_bind_op *>(vk_alloc(\n"
        "                  &queue->device->vk.alloc,\n"
        "                  MIN2(nr_ops, WDDM_MSM_VM_BIND_MAX_OPS) * sizeof(*wops), 8,\n"
        "                  VK_SYSTEM_ALLOCATION_SCOPE_COMMAND));\n"
        "            if (!wops) {\n"
        "               result = vk_error(queue, VK_ERROR_OUT_OF_HOST_MEMORY);\n"
        "               goto fail_submit;\n"
        "            }\n"
        "            for (unsigned off = 0; off < nr_ops; off += WDDM_MSM_VM_BIND_MAX_OPS) {\n"
        "               unsigned chunk = MIN2(nr_ops - off, WDDM_MSM_VM_BIND_MAX_OPS);\n"
        "               for (unsigned j = 0; j < chunk; j++) {\n"
        "                  const struct drm_msm_vm_bind_op *src = &raw_ops[off + j];\n"
        "                  wops[j].op = (src->op == MSM_VM_BIND_OP_UNMAP)\n"
        "                     ? WDDM_MSM_VM_BIND_OP_UNMAP : src->op;\n"
        "                  wops[j].handle = src->handle;\n"
        "                  wops[j].obj_offset = src->obj_offset;\n"
        "                  wops[j].iova = src->iova;\n"
        "                  wops[j].range = src->range;\n"
        "                  wops[j].flags = 0;\n"
        "                  wops[j].pad = 0;\n"
        "               }\n"
        "               struct wddm_drm_msm_vm_bind wreq = {};\n"
        "               wreq.nr_ops = chunk;\n"
        "               wreq.ops = static_cast<uint64_t>(reinterpret_cast<uintptr_t>(wops));\n"
        "               if (off == 0) {\n"
        "                  wreq.nr_in_syncobjs = wait_count + extra_wait_count;\n"
        "                  wreq.in_syncobjs = static_cast<uint64_t>(reinterpret_cast<uintptr_t>(in_syncobjs));\n"
        "               }\n"
        "               if (off + chunk >= nr_ops) {\n"
        "                  wreq.nr_out_syncobjs = signal_count + extra_signal_count;\n"
        "                  wreq.out_syncobjs = static_cast<uint64_t>(reinterpret_cast<uintptr_t>(out_syncobjs));\n"
        "               }\n"
        "               wreq.syncobj_stride = sizeof(struct drm_msm_syncobj);\n"
        "               ret = drmCommandWriteRead(queue->device->fd, DRM_MSM_VM_BIND, &wreq, sizeof(wreq));\n"
        "               if (ret)\n"
        "                  break;\n"
        "            }\n"
        "            vk_free(&queue->device->vk.alloc, wops);\n"
        "         }\n"
        "      } else {\n"
        "#endif\n"
        "      u_rwlock_rdlock(&queue->device->vm_bind_fence_lock);\n",
        "src/freedreno/vulkan/tu_knl_drm_msm.cc: WDDM chunked DRM_MSM_VM_BIND sparse submit path",
    )
    replace_once(
        tu_msm_cc,
        "            u_rwlock_rdunlock(&queue->device->vm_bind_fence_lock);\n"
        "         }\n"
        "      }\n"
        "   } else {\n",
        "            u_rwlock_rdunlock(&queue->device->vm_bind_fence_lock);\n"
        "         }\n"
        "      }\n"
        "#ifdef FD_WDDM\n"
        "      }\n"
        "#endif\n"
        "   } else {\n",
        "src/freedreno/vulkan/tu_knl_drm_msm.cc: close FD_WDDM else block in msm_queue_submit",
    )
    replace_once(
        tu_msm_cc,
        "   device->has_vm_bind = tu_try_enable_vm_bind(fd) == 0;\n"
        "   device->has_sparse = device->has_vm_bind;\n",
        "#ifdef FD_WDDM\n"
        "   /* Keep Linux sync_file-based VM_BIND mode disabled on Windows; WDDM KMD\n"
        "    * provides hybrid sparse VM_BIND alongside MSM_INFO_SET_IOVA + bo_list.\n"
        "    */\n"
        "   device->has_vm_bind = false;\n"
        "   device->has_sparse = false;\n"
        "#else\n"
        "   device->has_vm_bind = tu_try_enable_vm_bind(fd) == 0;\n"
        "   device->has_sparse = device->has_vm_bind;\n"
        "#endif\n",
        "src/freedreno/vulkan/tu_knl_drm_msm.cc: keep Linux sync_file VM_BIND off on WDDM",
    )
    replace_once(
        tu_msm_cc,
        "   device->has_sparse_prr = tu_drm_get_param_or(fd, MSM_PARAM_HAS_PRR, &val, false);\n",
        "   device->has_sparse_prr = tu_drm_get_param_or(fd, MSM_PARAM_HAS_PRR, &val, false);\n"
        "#ifdef FD_WDDM\n"
        "   device->has_sparse = device->has_set_iova && device->has_sparse_prr;\n"
        "   if (!device->has_sparse)\n"
        "      device->has_sparse_prr = false;\n"
        "#endif\n",
        "src/freedreno/vulkan/tu_knl_drm_msm.cc: enable WDDM hybrid sparse binding & PRR residency",
    )
    replace_once(
        tu_msm_cc,
        "   device->syncobj_type = vk_drm_syncobj_get_type(fd);\n\n"
        "   /* msm didn't expose DRM_CAP_SYNCOBJ_TIMELINE until kernel 6.15, so emulate timeline\n"
        "    * semaphores if necessary.\n"
        "    */\n"
        "   if (!(device->syncobj_type.features & VK_SYNC_FEATURE_TIMELINE))\n"
        "      device->timeline_type = vk_sync_timeline_get_type(&device->syncobj_type);\n\n"
        "   device->sync_types[0] = &device->syncobj_type;\n"
        "   device->sync_types[1] = &device->timeline_type.sync;\n"
        "   device->sync_types[2] = NULL;\n",
        "   device->syncobj_type = vk_drm_syncobj_get_type(fd);\n"
        "   device->sync_types[0] = &device->syncobj_type;\n\n"
        "   /* msm didn't expose DRM_CAP_SYNCOBJ_TIMELINE until kernel 6.15, so emulate timeline\n"
        "    * semaphores if necessary.\n"
        "    */\n"
        "   if (!(device->syncobj_type.features & VK_SYNC_FEATURE_TIMELINE)) {\n"
        "      device->timeline_type = vk_sync_timeline_get_type(&device->syncobj_type);\n"
        "      device->sync_types[1] = &device->timeline_type.sync;\n"
        "      device->sync_types[2] = NULL;\n"
        "   } else {\n"
        "      device->sync_types[1] = NULL;\n"
        "   }\n",
        "src/freedreno/vulkan/tu_knl_drm_msm.cc: fix sync_types[1] when native timeline syncobjs are supported",
    )

    # =========================================================================
    # 9. tu_device.h & tu_device.cc:
    #    - TU_BORDER_COLOR_COUNT 8192 (bb40e8a9)
    #    - VK_KHR_win32_surface + VK_KHR_external_memory_win32 (OPAQUE_WIN32_KMT_BIT)
    #    - VK_EXT_image_sliced_view_of_3d (4e18490c)
    #    - Adreno 740 sparseResidencyImage2D on FD_WDDM
    #    - makedev() guard, fd_wddm_close(), KMD softCap heap size
    # =========================================================================
    replace_once(
        root / "src/freedreno/vulkan/tu_device.h",
        "#define TU_BORDER_COLOR_COUNT 4096\n",
        "#define TU_BORDER_COLOR_COUNT 8192\n",
        "src/freedreno/vulkan/tu_device.h: increase TU_BORDER_COLOR_COUNT to 8192 (bb40e8a9)",
    )

    tu_dev_cc = root / "src/freedreno/vulkan/tu_device.cc"
    replace_once(
        tu_dev_cc,
        "         result = tu_add_to_heap(dev, mem->bo);\n"
        "\n"
        "         if (result != VK_SUCCESS) {\n"
        "            tu_bo_finish(dev, mem->bo);\n"
        "            mem->bo = NULL;\n"
        "         }\n",
        "         result = tu_add_to_heap(dev, mem->bo);\n"
        "         if (result != VK_SUCCESS)\n"
        "            mem->bo = NULL;\n",
        "Turnip: tu_add_to_heap already released the rejected lazy BO",
    )
    replace_once(
        tu_dev_cc,
        "   if (result == VK_SUCCESS && !mem->lazy) {\n"
        "      result = tu_add_to_heap(device, mem->bo);\n"
        "      mem->iova = mem->bo->iova;\n",
        "   if (result == VK_SUCCESS && !mem->lazy) {\n"
        "      result = tu_add_to_heap(device, mem->bo);\n"
        "      if (result == VK_SUCCESS)\n"
        "         mem->iova = mem->bo->iova;\n"
        "      else\n"
        "         mem->bo = NULL;\n",
        "Turnip: avoid reading a BO released on heap rejection (result == VK_SUCCESS && !mem->lazy)",
    )
    replace_once(
        tu_dev_cc,
        "   if (!mem->lazy) {\n"
        "      result = tu_add_to_heap(device, mem->bo);\n"
        "      mem->iova = mem->bo->iova;\n",
        "   if (!mem->lazy) {\n"
        "      result = tu_add_to_heap(device, mem->bo);\n"
        "      if (result == VK_SUCCESS)\n"
        "         mem->iova = mem->bo->iova;\n"
        "      else\n"
        "         mem->bo = NULL;\n",
        "Turnip: avoid reading a BO released on heap rejection (!mem->lazy)",
    )
    replace_once(
        tu_dev_cc,
        "   p->maxMemoryAllocationSize = 0xFFFFFFFFull;\n",
        "#ifdef FD_WDDM\n"
        "   p->maxMemoryAllocationSize = 0x20000000ULL;\n"
        "#else\n"
        "   p->maxMemoryAllocationSize = 0xFFFFFFFFull;\n"
        "#endif\n",
        "Turnip: advertise the WDDM per-BO allocation limit",
    )
    replace_once(
        tu_dev_cc,
        "#ifndef VK_USE_PLATFORM_WIN32_KHR\n"
        "   .EXT_headless_surface                = true,\n"
        "#endif\n",
        "#ifdef VK_USE_PLATFORM_WIN32_KHR\n"
        "   .KHR_win32_surface                   = true,\n"
        "#else\n"
        "   .EXT_headless_surface                = true,\n"
        "#endif\n",
        "src/freedreno/vulkan/tu_device.cc: advertise VK_KHR_win32_surface on Windows",
    )
    replace_once(
        tu_dev_cc,
        "      .KHR_external_memory_fd = true,\n",
        "      .KHR_external_memory_fd = true,\n"
        "#ifdef VK_USE_PLATFORM_WIN32_KHR\n"
        "      .KHR_external_memory_win32 = true,\n"
        "#endif\n",
        "src/freedreno/vulkan/tu_device.cc: advertise VK_KHR_external_memory_win32 on Windows",
    )
    replace_once(
        tu_dev_cc,
        "      .EXT_image_robustness = true,\n"
        "      .EXT_image_view_min_lod = true,\n",
        "      .EXT_image_robustness = true,\n"
        "      .EXT_image_sliced_view_of_3d = true,\n"
        "      .EXT_image_view_min_lod = true,\n",
        "src/freedreno/vulkan/tu_device.cc: advertise VK_EXT_image_sliced_view_of_3d (4e18490c)",
    )
    replace_once(
        tu_dev_cc,
        "#ifdef TU_USE_WSI_PLATFORM\n"
        "      .KHR_present_id = true,\n"
        "      .KHR_present_id2 = true,\n"
        "      .KHR_present_wait = true,\n"
        "      .KHR_present_wait2 = true,\n"
        "#endif\n",
        "#if defined(TU_USE_WSI_PLATFORM) && !defined(VK_USE_PLATFORM_WIN32_KHR)\n"
        "      .KHR_present_id = true,\n"
        "      .KHR_present_id2 = true,\n"
        "      .KHR_present_wait = true,\n"
        "      .KHR_present_wait2 = true,\n"
        "#endif\n",
        "src/freedreno/vulkan/tu_device.cc: do not advertise unimplemented VK_KHR_present_id/wait on Win32 WSI",
    )
    replace_once(
        tu_dev_cc,
        "#ifdef TU_USE_WSI_PLATFORM\n"
        "   /* VK_KHR_present_id */\n"
        "   features->presentId = true;\n"
        "\n"
        "   /* VK_KHR_present_wait */\n"
        "   features->presentWait = true;\n"
        "#endif\n",
        "#if defined(TU_USE_WSI_PLATFORM) && !defined(VK_USE_PLATFORM_WIN32_KHR)\n"
        "   /* VK_KHR_present_id */\n"
        "   features->presentId = true;\n"
        "\n"
        "   /* VK_KHR_present_wait */\n"
        "   features->presentWait = true;\n"
        "#endif\n",
        "src/freedreno/vulkan/tu_device.cc: gate presentId/presentWait features off on Win32 WSI",
    )
    replace_once(
        tu_dev_cc,
        "#ifdef TU_USE_WSI_PLATFORM\n"
        "   /* VK_KHR_swapchain_maintenance1 */\n"
        "   features->swapchainMaintenance1 = true;\n"
        "\n"
        "   /* VK_KHR_present_id2 */\n"
        "   features->presentId2 = true;\n"
        "\n"
        "   /* VK_KHR_present_wait2 */\n"
        "   features->presentWait2 = true;\n"
        "#endif\n",
        "#ifdef TU_USE_WSI_PLATFORM\n"
        "   /* VK_KHR_swapchain_maintenance1 */\n"
        "   features->swapchainMaintenance1 = true;\n"
        "\n"
        "#ifndef VK_USE_PLATFORM_WIN32_KHR\n"
        "   /* VK_KHR_present_id2 */\n"
        "   features->presentId2 = true;\n"
        "\n"
        "   /* VK_KHR_present_wait2 */\n"
        "   features->presentWait2 = true;\n"
        "#endif\n"
        "#endif\n",
        "src/freedreno/vulkan/tu_device.cc: gate presentId2/presentWait2 features off on Win32 WSI",
    )
    replace_once(
        tu_dev_cc,
        "   features->sparseResidencyImage2D = pdevice->has_sparse_prr &&\n"
        "      pdevice->info->props.ubwc_all_formats_compatible;\n",
        "#ifdef FD_WDDM\n"
        "   features->sparseResidencyImage2D = pdevice->has_sparse_prr;\n"
        "#else\n"
        "   features->sparseResidencyImage2D = pdevice->has_sparse_prr &&\n"
        "      pdevice->info->props.ubwc_all_formats_compatible;\n"
        "#endif\n",
        "src/freedreno/vulkan/tu_device.cc: enable sparseResidencyImage2D on Adreno 740 WDDM PRR",
    )
    replace_once(
        tu_dev_cc,
        "   /* VK_EXT_image_2d_view_of_3d  */\n"
        "   features->image2DViewOf3D = true;\n"
        "   features->sampler2DViewOf3D = true;\n",
        "   /* VK_EXT_image_2d_view_of_3d  */\n"
        "   features->image2DViewOf3D = true;\n"
        "   features->sampler2DViewOf3D = true;\n\n"
        "   /* VK_EXT_image_sliced_view_of_3d */\n"
        "   features->imageSlicedViewOf3D = true;\n",
        "src/freedreno/vulkan/tu_device.cc: enable features->imageSlicedViewOf3D (4e18490c)",
    )
    replace_once(
        tu_dev_cc,
        "   device->memory_budget = vk_memory_budget_acquire(\n"
        "      makedev(device->local_major, device->local_minor));\n",
        "#ifdef FD_WDDM\n"
        "   device->memory_budget = vk_memory_budget_acquire(0);\n"
        "#else\n"
        "   device->memory_budget = vk_memory_budget_acquire(\n"
        "      makedev(device->local_major, device->local_minor));\n"
        "#endif\n",
        "src/freedreno/vulkan/tu_device.cc: avoid POSIX makedev() in vk_memory_budget_acquire on FD_WDDM",
    )
    replace_once(
        tu_dev_cc,
        "   close(device->local_fd);\n",
        "#ifdef FD_WDDM\n"
        "   fd_wddm_close(device->local_fd);\n"
        "#else\n"
        "   close(device->local_fd);\n"
        "#endif\n",
        "src/freedreno/vulkan/tu_device.cc: use fd_wddm_close(device->local_fd) on FD_WDDM",
    )
    replace_once(
        tu_dev_cc,
        "uint64_t\n"
        "tu_get_system_heap_size(struct tu_physical_device *physical_device)\n"
        "{\n"
        "   float *percent = &physical_device->instance->drirc.misc.heap_memory_percent;\n\n"
        "   uint64_t available_ram = os_get_gpu_heap_size(*percent, percent);\n"
        "   assert(available_ram);\n\n"
        "   if (physical_device->va_size)\n"
        "      available_ram = MIN2(available_ram, physical_device->va_size);\n\n"
        "   return available_ram;\n"
        "}\n",
        "uint64_t\n"
        "tu_get_system_heap_size(struct tu_physical_device *physical_device)\n"
        "{\n"
        "#if DETECT_OS_WINDOWS\n"
        "   /* Match Adreno 740 KMD MsmMaxBoBytes() softCap (50% RAM, min 1536 MiB,\n"
        "    * minus 256 MiB headroom) so Vulkan/D3D12 apps never overshoot KMD budget.\n"
        "    */\n"
        "   uint64_t total_ram = 0;\n"
        "   uint64_t available_ram = 0;\n"
        "   if (os_get_total_physical_memory(&total_ram) && total_ram > 0) {\n"
        "      uint64_t soft_cap = total_ram / 2;\n"
        "      if (soft_cap < 1536ULL * 1024ULL * 1024ULL)\n"
        "         soft_cap = 1536ULL * 1024ULL * 1024ULL;\n"
        "      available_ram = (soft_cap > 256ULL * 1024ULL * 1024ULL)\n"
        "         ? (soft_cap - 256ULL * 1024ULL * 1024ULL) : soft_cap;\n"
        "   } else {\n"
        "      available_ram = 1280ULL * 1024ULL * 1024ULL;\n"
        "   }\n"
        "#else\n"
        "   float *percent = &physical_device->instance->drirc.misc.heap_memory_percent;\n\n"
        "   uint64_t available_ram = os_get_gpu_heap_size(*percent, percent);\n"
        "   assert(available_ram);\n"
        "#endif\n\n"
        "   if (physical_device->va_size)\n"
        "      available_ram = MIN2(available_ram, physical_device->va_size);\n\n"
        "   return available_ram;\n"
        "}\n",
        "src/freedreno/vulkan/tu_device.cc: align Windows Vulkan heap size with KMD softCap",
    )
    replace_once(
        tu_dev_cc,
        "   return vk_physical_device_heap_budget_from_system(&physical_device->vk,\n"
        "                                                     percent, heap_size,\n"
        "                                                     heap_used);\n"
        "}\n",
        "   uint64_t budget = vk_physical_device_heap_budget_from_system(\n"
        "      &physical_device->vk, percent, heap_size, heap_used);\n"
        "#ifdef FD_WDDM\n"
        "   /* Bound VK_EXT_memory_budget by live KMD global non-pageable GPU BO\n"
        "    * headroom (excluding reclaimable MSM_MADV_DONTNEED cache and reserving\n"
        "    * KMD's 128 MiB DWM headroom) so multi-process Windows UMA desktops see\n"
        "    * true system-wide GPU pressure before hitting KMD OOM.\n"
        "    */\n"
        "   unsigned long long kmd_bo_bytes = 0, kmd_dn_bytes = 0, kmd_max_bytes = 0;\n"
        "   if (fd_wddm_get_mem_stats(physical_device->local_fd,\n"
        "                             &kmd_bo_bytes, &kmd_dn_bytes, &kmd_max_bytes) == 0 &&\n"
        "       kmd_max_bytes > 0) {\n"
        "      uint64_t reserve = 128ULL * 1024ULL * 1024ULL;\n"
        "      if (reserve > kmd_max_bytes / 4ULL)\n"
        "         reserve = kmd_max_bytes / 4ULL;\n"
        "      uint64_t soft_cap = (kmd_max_bytes > reserve) ? (kmd_max_bytes - reserve) : 0ULL;\n"
        "      uint64_t active_bo = (kmd_bo_bytes > kmd_dn_bytes)\n"
        "         ? (kmd_bo_bytes - kmd_dn_bytes) : 0ULL;\n"
        "      uint64_t kmd_avail = (soft_cap > active_bo) ? (soft_cap - active_bo) : 0ULL;\n"
        "      uint64_t kmd_budget = heap_used + (uint64_t)((double)kmd_avail * (double)percent);\n"
        "      kmd_budget = MIN2(heap_size, ROUND_DOWN_TO(kmd_budget, 1ULL << 20));\n"
        "      budget = MAX2(1ULL, MIN2(budget, kmd_budget));\n"
        "   }\n"
        "#endif\n"
        "   return budget;\n"
        "}\n",
        "src/freedreno/vulkan/tu_device.cc: bound VK_EXT_memory_budget by live KMD global BO headroom on FD_WDDM",
    )
    bo_cache_c = root / "src/freedreno/drm/freedreno_bo_cache.c"
    replace_once(
        bo_cache_c,
        "#include \"freedreno_drmif.h\"\n"
        "#include \"freedreno_drm_perfetto.h\"\n"
        "#include \"freedreno_priv.h\"\n",
        "#include \"freedreno_drmif.h\"\n"
        "#include \"freedreno_drm_perfetto.h\"\n"
        "#include \"freedreno_priv.h\"\n"
        "#ifdef FD_WDDM\n"
        "#include \"util/os_mman.h\"\n"
        "#endif\n",
        "src/freedreno/drm/freedreno_bo_cache.c: include util/os_mman.h on FD_WDDM",
    )
    replace_once(
        bo_cache_c,
        "   if (bucket) {\n"
        "      struct timespec time;\n\n"
        "      bo->funcs->madvise(bo, false);\n",
        "   if (bucket) {\n"
        "      struct timespec time;\n\n"
        "#ifdef FD_WDDM\n"
        "      /* KMD MsmShrinkPurge skips BOs with active UserMode CPU mappings for\n"
        "       * Windows VAD safety. Unmap before marking MSM_MADV_DONTNEED so KMD\n"
        "       * can purge cached BOs under pressure like Linux drm_vma_node_unmap().\n"
        "       * On cache hit, __fd_bo_map() lazily re-maps bo->map on demand.\n"
        "       */\n"
        "      if (bo->map) {\n"
        "         os_munmap(bo->map, bo->size);\n"
        "         bo->map = NULL;\n"
        "      }\n"
        "#endif\n"
        "      bo->funcs->madvise(bo, false);\n",
        "src/freedreno/drm/freedreno_bo_cache.c: unmap bo->map before MSM_MADV_DONTNEED so KMD MsmShrinker can purge cached BOs",
    )
    replace_once(
        tu_dev_cc,
        "   const VkImportMemoryFdInfoKHR *fd_info =\n"
        "      vk_find_struct_const(pAllocateInfo->pNext, IMPORT_MEMORY_FD_INFO_KHR);\n\n"
        "   const uint64_t alignment = mem->vk.alignment;\n\n"
        "   if (fd_info && fd_info->handleType) {\n",
        "   const VkImportMemoryFdInfoKHR *fd_info =\n"
        "      vk_find_struct_const(pAllocateInfo->pNext, IMPORT_MEMORY_FD_INFO_KHR);\n"
        "#ifdef VK_USE_PLATFORM_WIN32_KHR\n"
        "   const VkImportMemoryWin32HandleInfoKHR *win32_info =\n"
        "      vk_find_struct_const(pAllocateInfo->pNext, IMPORT_MEMORY_WIN32_HANDLE_INFO_KHR);\n"
        "#endif\n\n"
        "   const uint64_t alignment = mem->vk.alignment;\n\n"
        "   if (fd_info && fd_info->handleType) {\n",
        "src/freedreno/vulkan/tu_device.cc: parse VkImportMemoryWin32HandleInfoKHR in tu_AllocateMemory",
    )
    replace_once(
        tu_dev_cc,
        "      if (result == VK_SUCCESS) {\n"
        "         /* take ownership and close the fd */\n"
        "         close(fd_info->fd);\n"
        "      }\n"
        "   } else if (mem->vk.ahardware_buffer) {\n",
        "      if (result == VK_SUCCESS) {\n"
        "#ifndef FD_WDDM\n"
        "         /* take ownership and close the fd */\n"
        "         close(fd_info->fd);\n"
        "#endif\n"
        "      }\n"
        "#ifdef VK_USE_PLATFORM_WIN32_KHR\n"
        "   } else if (win32_info && win32_info->handleType) {\n"
        "      uintptr_t raw_handle = reinterpret_cast<uintptr_t>(win32_info->handle);\n"
        "      if (win32_info->handleType != VK_EXTERNAL_MEMORY_HANDLE_TYPE_OPAQUE_WIN32_KMT_BIT ||\n"
        "          raw_handle == 0 || raw_handle > 0x3fffffffu) {\n"
        "         result = vk_error(device, VK_ERROR_INVALID_EXTERNAL_HANDLE);\n"
        "      } else {\n"
        "         result = tu_bo_init_dmabuf(device, &mem->bo,\n"
        "                                    pAllocateInfo->allocationSize,\n"
        "                                    alignment, alloc_flags,\n"
        "                                    static_cast<int>(static_cast<uint32_t>(raw_handle)));\n"
        "      }\n"
        "#endif\n"
        "   } else if (mem->vk.ahardware_buffer) {\n",
        "src/freedreno/vulkan/tu_device.cc: import OPAQUE_WIN32_KMT handle & skip close() on FD_WDDM",
    )
    replace_once(
        tu_dev_cc,
        "      const VkExportMemoryAllocateInfo *export_info =\n"
        "         vk_find_struct_const(pAllocateInfo->pNext, EXPORT_MEMORY_ALLOCATE_INFO);\n"
        "      if (export_info && (export_info->handleTypes &\n"
        "                          (VK_EXTERNAL_MEMORY_HANDLE_TYPE_OPAQUE_FD_BIT |\n"
        "                           VK_EXTERNAL_MEMORY_HANDLE_TYPE_DMA_BUF_BIT_EXT)))\n"
        "         alloc_flags |= TU_BO_ALLOC_SHAREABLE;\n",
        "      const VkExportMemoryAllocateInfo *export_info =\n"
        "         vk_find_struct_const(pAllocateInfo->pNext, EXPORT_MEMORY_ALLOCATE_INFO);\n"
        "      if (export_info && (export_info->handleTypes &\n"
        "                          (VK_EXTERNAL_MEMORY_HANDLE_TYPE_OPAQUE_FD_BIT |\n"
        "                           VK_EXTERNAL_MEMORY_HANDLE_TYPE_DMA_BUF_BIT_EXT\n"
        "#ifdef VK_USE_PLATFORM_WIN32_KHR\n"
        "                           | VK_EXTERNAL_MEMORY_HANDLE_TYPE_OPAQUE_WIN32_KMT_BIT\n"
        "#endif\n"
        "                           )))\n"
        "         alloc_flags |= TU_BO_ALLOC_SHAREABLE;\n",
        "src/freedreno/vulkan/tu_device.cc: mark OPAQUE_WIN32_KMT exported allocations shareable",
    )
    replace_once(
        tu_dev_cc,
        "VKAPI_ATTR VkResult VKAPI_CALL\n"
        "tu_GetMemoryFdPropertiesKHR(VkDevice _device,\n"
        "                            VkExternalMemoryHandleTypeFlagBits handleType,\n"
        "                            int fd,\n"
        "                            VkMemoryFdPropertiesKHR *pMemoryFdProperties)\n"
        "{\n"
        "   VK_FROM_HANDLE(tu_device, device, _device);\n"
        "   assert(handleType == VK_EXTERNAL_MEMORY_HANDLE_TYPE_DMA_BUF_BIT_EXT);\n"
        "   pMemoryFdProperties->memoryTypeBits =\n"
        "      (1 << device->physical_device->memory.non_lazy_type_count) - 1;\n"
        "   return VK_SUCCESS;\n"
        "}\n",
        "VKAPI_ATTR VkResult VKAPI_CALL\n"
        "tu_GetMemoryFdPropertiesKHR(VkDevice _device,\n"
        "                            VkExternalMemoryHandleTypeFlagBits handleType,\n"
        "                            int fd,\n"
        "                            VkMemoryFdPropertiesKHR *pMemoryFdProperties)\n"
        "{\n"
        "   VK_FROM_HANDLE(tu_device, device, _device);\n"
        "   assert(handleType == VK_EXTERNAL_MEMORY_HANDLE_TYPE_DMA_BUF_BIT_EXT);\n"
        "   pMemoryFdProperties->memoryTypeBits =\n"
        "      (1 << device->physical_device->memory.non_lazy_type_count) - 1;\n"
        "   return VK_SUCCESS;\n"
        "}\n\n"
        "#ifdef VK_USE_PLATFORM_WIN32_KHR\n"
        "VKAPI_ATTR VkResult VKAPI_CALL\n"
        "tu_GetMemoryWin32HandleKHR(VkDevice _device,\n"
        "                           const VkMemoryGetWin32HandleInfoKHR *pGetWin32HandleInfo,\n"
        "                           HANDLE *pHandle)\n"
        "{\n"
        "   VK_FROM_HANDLE(tu_device, device, _device);\n"
        "   VK_FROM_HANDLE(tu_device_memory, memory, pGetWin32HandleInfo->memory);\n\n"
        "   if (pGetWin32HandleInfo->handleType != VK_EXTERNAL_MEMORY_HANDLE_TYPE_OPAQUE_WIN32_KMT_BIT)\n"
        "      return vk_error(device, VK_ERROR_FEATURE_NOT_PRESENT);\n"
        "   if (!memory || !memory->bo)\n"
        "      return vk_error(device, VK_ERROR_INVALID_EXTERNAL_HANDLE);\n\n"
        "   int flink_name = tu_bo_export_dmabuf(device, memory->bo);\n"
        "   if (flink_name <= 0)\n"
        "      return vk_error(device, VK_ERROR_OUT_OF_DEVICE_MEMORY);\n\n"
        "   *pHandle = reinterpret_cast<HANDLE>(static_cast<uintptr_t>(static_cast<uint32_t>(flink_name)));\n\n"
        "   if (memory->image) {\n"
        "      struct fdl_layout *l = &memory->image->layout[0];\n"
        "      uint64_t modifier = DRM_FORMAT_MOD_LINEAR;\n"
        "      if (l->ubwc)\n"
        "         modifier = DRM_FORMAT_MOD_QCOM_COMPRESSED;\n"
        "      else if (l->tile_mode == 2)\n"
        "         modifier = DRM_FORMAT_MOD_QCOM_TILED2;\n"
        "      else if (l->tile_mode == 3)\n"
        "         modifier = DRM_FORMAT_MOD_QCOM_TILED3;\n"
        "      if (l->ubwc && fdl_ubwc_enabled(l, 0) &&\n"
        "          l->ubwc_slices[0].offset == 0 &&\n"
        "          memory->image->vk.mip_levels == 1 &&\n"
        "          memory->image->vk.array_layers == 1 &&\n"
        "          memory->image->vk.samples == 1) {\n"
        "         struct {\n"
        "            uint64_t modifier;\n"
        "            uint32_t magic, version, width, height;\n"
        "            uint32_t pixel_offset, pixel_pitch, flag_pitch, total_bytes;\n"
        "            uint32_t flags, reserved;\n"
        "         } ubwc_meta = {\n"
        "            .modifier     = modifier,\n"
        "            .magic        = 0x34574255u,\n"
        "            .version      = 1u,\n"
        "            .width        = memory->image->vk.extent.width,\n"
        "            .height       = memory->image->vk.extent.height,\n"
        "            .pixel_offset = l->slices[0].offset,\n"
        "            .pixel_pitch  = fdl_pitch(l, 0),\n"
        "            .flag_pitch   = fdl_ubwc_pitch(l, 0),\n"
        "            .total_bytes  = l->size,\n"
        "            .flags        = (!l->is_mutable) ? 0x1u : 0u,\n"
        "            .reserved     = 0u,\n"
        "         };\n"
        "         static_assert(sizeof(ubwc_meta) == 48, \"UBW4 metadata wire size\");\n"
        "         tu_bo_set_metadata(device, memory->bo, &ubwc_meta, sizeof(ubwc_meta));\n"
        "      } else {\n"
        "         struct fdl_metadata metadata = { .modifier = modifier };\n"
        "         tu_bo_set_metadata(device, memory->bo, &metadata, sizeof(metadata));\n"
        "      }\n"
        "   }\n"
        "   return VK_SUCCESS;\n"
        "}\n\n"
        "VKAPI_ATTR VkResult VKAPI_CALL\n"
        "tu_GetMemoryWin32HandlePropertiesKHR(VkDevice _device,\n"
        "                                     VkExternalMemoryHandleTypeFlagBits handleType,\n"
        "                                     HANDLE handle,\n"
        "                                     VkMemoryWin32HandlePropertiesKHR *pMemoryWin32HandleProperties)\n"
        "{\n"
        "   VK_FROM_HANDLE(tu_device, device, _device);\n"
        "   if (handleType != VK_EXTERNAL_MEMORY_HANDLE_TYPE_OPAQUE_WIN32_KMT_BIT || handle == NULL)\n"
        "      return vk_error(device, VK_ERROR_INVALID_EXTERNAL_HANDLE);\n"
        "   pMemoryWin32HandleProperties->memoryTypeBits =\n"
        "      (1u << device->physical_device->memory.non_lazy_type_count) - 1u;\n"
        "   return VK_SUCCESS;\n"
        "}\n"
        "#endif\n",
        "src/freedreno/vulkan/tu_device.cc: implement tu_GetMemoryWin32HandleKHR & PropertiesKHR",
    )
    replace_once(
        tu_dev_cc,
        "      struct fdl_metadata metadata = {\n"
        "         .modifier = modifier,\n"
        "      };\n"
        "      tu_bo_set_metadata(device, memory->bo, &metadata, sizeof(metadata));\n"
        "   }\n\n"
        "   return VK_SUCCESS;\n"
        "}\n",
        "#ifdef FD_WDDM\n"
        "      if (l->ubwc && fdl_ubwc_enabled(l, 0) &&\n"
        "          l->ubwc_slices[0].offset == 0 &&\n"
        "          memory->image->vk.mip_levels == 1 &&\n"
        "          memory->image->vk.array_layers == 1 &&\n"
        "          memory->image->vk.samples == 1) {\n"
        "         struct {\n"
        "            uint64_t modifier;\n"
        "            uint32_t magic, version, width, height;\n"
        "            uint32_t pixel_offset, pixel_pitch, flag_pitch, total_bytes;\n"
        "            uint32_t flags, reserved;\n"
        "         } ubwc_meta = {\n"
        "            .modifier     = modifier,\n"
        "            .magic        = 0x34574255u,\n"
        "            .version      = 1u,\n"
        "            .width        = memory->image->vk.extent.width,\n"
        "            .height       = memory->image->vk.extent.height,\n"
        "            .pixel_offset = l->slices[0].offset,\n"
        "            .pixel_pitch  = fdl_pitch(l, 0),\n"
        "            .flag_pitch   = fdl_ubwc_pitch(l, 0),\n"
        "            .total_bytes  = l->size,\n"
        "            .flags        = (!l->is_mutable) ? 0x1u : 0u,\n"
        "            .reserved     = 0u,\n"
        "         };\n"
        "         static_assert(sizeof(ubwc_meta) == 48, \"UBW4 metadata wire size\");\n"
        "         tu_bo_set_metadata(device, memory->bo, &ubwc_meta, sizeof(ubwc_meta));\n"
        "      } else {\n"
        "         struct fdl_metadata metadata = {\n"
        "            .modifier = modifier,\n"
        "         };\n"
        "         tu_bo_set_metadata(device, memory->bo, &metadata, sizeof(metadata));\n"
        "      }\n"
        "#else\n"
        "      struct fdl_metadata metadata = {\n"
        "         .modifier = modifier,\n"
        "      };\n"
        "      tu_bo_set_metadata(device, memory->bo, &metadata, sizeof(metadata));\n"
        "#endif\n"
        "   }\n\n"
        "   return VK_SUCCESS;\n"
        "}\n",
        "src/freedreno/vulkan/tu_device.cc: stamp UBW4 BO metadata in tu_GetMemoryFdKHR on FD_WDDM",
    )

    # =========================================================================
    # 10. tu_formats.cc & tu_buffer.cc: OPAQUE_WIN32_KMT + WDDM sparse format
    # =========================================================================
    tu_formats_cc = root / "src/freedreno/vulkan/tu_formats.cc"
    replace_once(
        tu_formats_cc,
        "   if (info->flags & VK_IMAGE_CREATE_SPARSE_RESIDENCY_BIT) {\n"
        "      if (!(physical_device->has_sparse_prr && physical_device->info->props.ubwc_all_formats_compatible))\n"
        "         return tu_image_unsupported_format(pImageFormatProperties);\n",
        "   if (info->flags & VK_IMAGE_CREATE_SPARSE_RESIDENCY_BIT) {\n"
        "#ifdef FD_WDDM\n"
        "      if (!physical_device->has_sparse_prr)\n"
        "         return tu_image_unsupported_format(pImageFormatProperties);\n"
        "#else\n"
        "      if (!(physical_device->has_sparse_prr && physical_device->info->props.ubwc_all_formats_compatible))\n"
        "         return tu_image_unsupported_format(pImageFormatProperties);\n"
        "#endif\n",
        "src/freedreno/vulkan/tu_formats.cc: allow 2D sparse residency on Adreno 740 WDDM PRR",
    )
    replace_once(
        tu_formats_cc,
        "   case VK_EXTERNAL_MEMORY_HANDLE_TYPE_HOST_ALLOCATION_BIT_EXT:\n",
        "#ifdef VK_USE_PLATFORM_WIN32_KHR\n"
        "   case VK_EXTERNAL_MEMORY_HANDLE_TYPE_OPAQUE_WIN32_KMT_BIT:\n"
        "      if (pImageFormatInfo->type != VK_IMAGE_TYPE_2D)\n"
        "         return vk_errorf(physical_device, VK_ERROR_FORMAT_NOT_SUPPORTED,\n"
        "                          \"OPAQUE_WIN32_KMT unsupported for VkImageType(%d)\",\n"
        "                          pImageFormatInfo->type);\n"
        "      flags = VK_EXTERNAL_MEMORY_FEATURE_DEDICATED_ONLY_BIT |\n"
        "              VK_EXTERNAL_MEMORY_FEATURE_EXPORTABLE_BIT |\n"
        "              VK_EXTERNAL_MEMORY_FEATURE_IMPORTABLE_BIT;\n"
        "      compat_flags = export_flags = VK_EXTERNAL_MEMORY_HANDLE_TYPE_OPAQUE_WIN32_KMT_BIT;\n"
        "      break;\n"
        "#endif\n"
        "   case VK_EXTERNAL_MEMORY_HANDLE_TYPE_HOST_ALLOCATION_BIT_EXT:\n",
        "src/freedreno/vulkan/tu_formats.cc: advertise OPAQUE_WIN32_KMT external image format support",
    )

    replace_once(
        root / "src/freedreno/vulkan/tu_buffer.cc",
        "   case VK_EXTERNAL_MEMORY_HANDLE_TYPE_HOST_ALLOCATION_BIT_EXT:\n"
        "      flags = VK_EXTERNAL_MEMORY_FEATURE_IMPORTABLE_BIT;\n"
        "      compat_flags = VK_EXTERNAL_MEMORY_HANDLE_TYPE_HOST_ALLOCATION_BIT_EXT;\n"
        "      break;\n",
        "   case VK_EXTERNAL_MEMORY_HANDLE_TYPE_HOST_ALLOCATION_BIT_EXT:\n"
        "      flags = VK_EXTERNAL_MEMORY_FEATURE_IMPORTABLE_BIT;\n"
        "      compat_flags = VK_EXTERNAL_MEMORY_HANDLE_TYPE_HOST_ALLOCATION_BIT_EXT;\n"
        "      break;\n"
        "#ifdef VK_USE_PLATFORM_WIN32_KHR\n"
        "   case VK_EXTERNAL_MEMORY_HANDLE_TYPE_OPAQUE_WIN32_KMT_BIT:\n"
        "      flags = VK_EXTERNAL_MEMORY_FEATURE_EXPORTABLE_BIT |\n"
        "              VK_EXTERNAL_MEMORY_FEATURE_IMPORTABLE_BIT;\n"
        "      compat_flags = export_flags = VK_EXTERNAL_MEMORY_HANDLE_TYPE_OPAQUE_WIN32_KMT_BIT;\n"
        "      break;\n"
        "#endif\n",
        "src/freedreno/vulkan/tu_buffer.cc: advertise OPAQUE_WIN32_KMT external buffer support",
    )
    replace_once(
        root / "src/freedreno/vulkan/tu_buffer.cc",
        "      TU_RMV(buffer_bind, dev, buffer);\n\n"
        "      vk_address_binding_report(&instance->vk, &buffer->vk.base,\n"
        "                                buffer->bo->iova, buffer->bo->size,\n"
        "                                VK_DEVICE_ADDRESS_BINDING_TYPE_BIND_EXT);\n",
        "      TU_RMV(buffer_bind, dev, buffer);\n\n"
        "      /* A null memory handle leaves the buffer without a BO to report. */\n"
        "      if (buffer->bo) {\n"
        "         vk_address_binding_report(&instance->vk, &buffer->vk.base,\n"
        "                                   buffer->bo->iova, buffer->bo->size,\n"
        "                                   VK_DEVICE_ADDRESS_BINDING_TYPE_BIND_EXT);\n"
        "      }\n",
        "src/freedreno/vulkan/tu_buffer.cc: skip the bind address report when there is no BO",
    )

    # =========================================================================
    # 11. VK_EXT_image_sliced_view_of_3d (4e18490c) + tu_image.cc WDDM guards
    # =========================================================================
    replace_once(
        root / "src/freedreno/fdl/freedreno_layout.h",
        "   uint32_t base_array_layer;\n"
        "   uint32_t layer_count;\n"
        "   float min_lod_clamp;\n",
        "   uint32_t base_array_layer;\n"
        "   uint32_t layer_count;\n"
        "   uint32_t storage_z_slice_offset;\n"
        "   uint32_t storage_z_slice_count;\n"
        "   float min_lod_clamp;\n",
        "src/freedreno/fdl/freedreno_layout.h: add storage_z_slice_offset/count to fdl_view_args (4e18490c)",
    )
    replace_once(
        root / "src/freedreno/fdl/fd6_view.cc",
        "   memset(view->storage_descriptor, 0, sizeof(view->storage_descriptor));\n\n"
        "   if (CHIP <= A7XX) {\n"
        "      view->storage_descriptor[0] =\n"
        "         A6XX_TEX_MEMOBJ_0_FMT(storage_format) |\n"
        "         COND(util_format_is_srgb(args->format), A6XX_TEX_MEMOBJ_0_SRGB) |\n"
        "         fdl6_texswiz<CHIP>(args, has_z24uint_s8uint) |\n"
        "         A6XX_TEX_MEMOBJ_0_TILE_MODE(tile_mode) |\n"
        "         A6XX_TEX_MEMOBJ_0_SWAP(color_swap);\n"
        "      view->storage_descriptor[1] = view->descriptor[1];\n"
        "      view->storage_descriptor[2] =\n"
        "         A6XX_TEX_MEMOBJ_2_PITCH(pitch) |\n"
        "         A6XX_TEX_MEMOBJ_2_TYPE(fdl6_tex_type(args->type, true));\n"
        "      view->storage_descriptor[3] = view->descriptor[3];\n"
        "      view->storage_descriptor[4] = base_addr[0];\n"
        "      view->storage_descriptor[5] = (base_addr[0] >> 32) | A6XX_TEX_MEMOBJ_5_DEPTH(storage_depth);\n"
        "      for (unsigned i = 6; i <= 10; i++)\n"
        "         view->storage_descriptor[i] = view->descriptor[i];\n"
        "   } else if (CHIP >= A8XX) {\n"
        "      memcpy(view->storage_descriptor, view->descriptor, sizeof(view->storage_descriptor));\n\n"
        "      uint32_t *descriptor = view->storage_descriptor;\n\n"
        "      descriptor[1] = A8XX_TEX_MEMOBJ_1_BASE_HI(base_addr[0] >> 32) |\n"
        "                      A8XX_TEX_MEMOBJ_1_TYPE(fdl6_tex_type(args->type, true)) |\n"
        "                      A8XX_TEX_MEMOBJ_1_DEPTH(storage_depth);\n"
        "      descriptor[3] = A8XX_TEX_MEMOBJ_3_FMT(storage_format) |\n"
        "                      A8XX_TEX_MEMOBJ_3_SWAP(swap) |\n"
        "                      fdl6_texswiz<CHIP>(args, has_z24uint_s8uint);\n"
        "   }\n",
        "   uint64_t storage_base_addr = base_addr[0];\n"
        "   uint64_t storage_ubwc_addr = base_addr[1];\n"
        "   if (args->type == FDL_VIEW_TYPE_3D && args->storage_z_slice_count) {\n"
        "      assert(args->storage_z_slice_offset < storage_depth);\n"
        "      assert(args->storage_z_slice_count <= storage_depth - args->storage_z_slice_offset);\n"
        "      storage_depth = args->storage_z_slice_count;\n"
        "      storage_base_addr += (uint64_t)args->storage_z_slice_offset * layer_size;\n"
        "      storage_ubwc_addr += (uint64_t)args->storage_z_slice_offset * layout->ubwc_layer_size;\n"
        "   }\n\n"
        "   memset(view->storage_descriptor, 0, sizeof(view->storage_descriptor));\n\n"
        "   if (CHIP <= A7XX) {\n"
        "      view->storage_descriptor[0] =\n"
        "         A6XX_TEX_MEMOBJ_0_FMT(storage_format) |\n"
        "         COND(util_format_is_srgb(args->format), A6XX_TEX_MEMOBJ_0_SRGB) |\n"
        "         fdl6_texswiz<CHIP>(args, has_z24uint_s8uint) |\n"
        "         A6XX_TEX_MEMOBJ_0_TILE_MODE(tile_mode) |\n"
        "         A6XX_TEX_MEMOBJ_0_SWAP(color_swap);\n"
        "      view->storage_descriptor[1] = view->descriptor[1];\n"
        "      view->storage_descriptor[2] =\n"
        "         A6XX_TEX_MEMOBJ_2_PITCH(pitch) |\n"
        "         A6XX_TEX_MEMOBJ_2_TYPE(fdl6_tex_type(args->type, true));\n"
        "      view->storage_descriptor[3] = view->descriptor[3];\n"
        "      view->storage_descriptor[4] = storage_base_addr;\n"
        "      view->storage_descriptor[5] = (storage_base_addr >> 32) | A6XX_TEX_MEMOBJ_5_DEPTH(storage_depth);\n"
        "      for (unsigned i = 6; i <= 10; i++)\n"
        "         view->storage_descriptor[i] = view->descriptor[i];\n"
        "      if (ubwc_enabled) {\n"
        "         view->storage_descriptor[7] = storage_ubwc_addr;\n"
        "         view->storage_descriptor[8] = storage_ubwc_addr >> 32;\n"
        "      }\n"
        "   } else if (CHIP >= A8XX) {\n"
        "      memcpy(view->storage_descriptor, view->descriptor, sizeof(view->storage_descriptor));\n\n"
        "      uint32_t *descriptor = view->storage_descriptor;\n\n"
        "      descriptor[0] = A8XX_TEX_MEMOBJ_0_BASE_LO(storage_base_addr);\n"
        "      descriptor[1] = A8XX_TEX_MEMOBJ_1_BASE_HI(storage_base_addr >> 32) |\n"
        "                      A8XX_TEX_MEMOBJ_1_TYPE(fdl6_tex_type(args->type, true)) |\n"
        "                      A8XX_TEX_MEMOBJ_1_DEPTH(storage_depth);\n"
        "      descriptor[3] = A8XX_TEX_MEMOBJ_3_FMT(storage_format) |\n"
        "                      A8XX_TEX_MEMOBJ_3_SWAP(swap) |\n"
        "                      fdl6_texswiz<CHIP>(args, has_z24uint_s8uint);\n"
        "      if (ubwc_enabled && !multi_plane && storage_ubwc_addr != base_addr[1]) {\n"
        "         descriptor[4] = A8XX_TEX_MEMOBJ_4_TILE_MODE(tile_mode) |\n"
        "                         COND(layout->tile_all, A8XX_TEX_MEMOBJ_4_TILE_ALL) |\n"
        "                         COND(util_format_is_srgb(args->format), A8XX_TEX_MEMOBJ_4_SRGB) |\n"
        "                         A8XX_TEX_MEMOBJ_4_FLAG |\n"
        "                         A8XX_TEX_MEMOBJ_4_FLAG_LO(storage_ubwc_addr);\n"
        "         descriptor[5] = COND(is_mutable, A8XX_TEX_MEMOBJ_5_MUTABLEEN) |\n"
        "                         A8XX_TEX_MEMOBJ_5_FLAG_HI(storage_ubwc_addr >> 32) |\n"
        "                         A8XX_TEX_MEMOBJ_5_FLAG_BUFFER_PITCH(ubwc_pitch);\n"
        "      }\n"
        "   }\n",
        "src/freedreno/fdl/fd6_view.cc: offset storage_descriptor for sliced 3D views (A6/A7/A8, 4e18490c)",
    )

    tu_img_cc = root / "src/freedreno/vulkan/tu_image.cc"
    replace_once(
        tu_img_cc,
        "   TU_RMV(image_create, device, image);\n",
        r"""#ifdef FD_WDDM
   if (vk_find_struct_const(pCreateInfo->pNext, WSI_IMAGE_CREATE_INFO_MESA) &&
       fd_wddm_trace_begin()) {
      fprintf(stderr, "Turnip WSI image %ux%u tile=%u ubwc=%u\n",
              pCreateInfo->extent.width, pCreateInfo->extent.height,
              (unsigned)image->layout[0].tile_mode, (unsigned)image->layout[0].ubwc);
   }
#endif
   TU_RMV(image_create, device, image);
""",
        "Turnip: report the selected WSI layout including linear probes",
    )
    replace_once(
        tu_img_cc,
        "   case VK_IMAGE_VIEW_TYPE_3D:\n"
        "      args.type = FDL_VIEW_TYPE_3D;\n"
        "      break;\n",
        "   case VK_IMAGE_VIEW_TYPE_3D:\n"
        "      args.storage_z_slice_offset = iview->vk.storage.z_slice_offset;\n"
        "      args.storage_z_slice_count = iview->vk.storage.z_slice_count;\n"
        "      args.type = FDL_VIEW_TYPE_3D;\n"
        "      break;\n",
        "src/freedreno/vulkan/tu_image.cc: pass storage z_slice_offset/count for 3D views (4e18490c)",
    )
    replace_once(
        tu_img_cc,
        "            if (r8g8_r16 || fmt_list_has_swaps) {\n"
        "               ubwc_enabled = false;\n"
        "               force_linear_tile = true;\n"
        "            }\n",
        "            if (r8g8_r16 || fmt_list_has_swaps) {\n"
        "               ubwc_enabled = false;\n"
        "               if (!(pCreateInfo->flags & VK_IMAGE_CREATE_SPARSE_RESIDENCY_BIT))\n"
        "                  force_linear_tile = true;\n"
        "            }\n",
        "src/freedreno/vulkan/tu_image.cc: keep TILE6_3 on mutable sparse residency images",
    )
    replace_once(
        tu_img_cc,
        "#if DETECT_OS_LINUX || DETECT_OS_BSD\n"
        "   image->vk.drm_format_mod = modifier;\n"
        "#endif\n",
        "#if DETECT_OS_LINUX || DETECT_OS_BSD || defined(FD_WDDM)\n"
        "   image->vk.drm_format_mod = modifier;\n"
        "#endif\n",
        "src/freedreno/vulkan/tu_image.cc: record image->vk.drm_format_mod under FD_WDDM",
    )

    # =========================================================================
    # 12. Turnip D3D12 Shader/Pipeline/3D-Image Stability Fixes (2d5d86f8 + pvtmem)
    # =========================================================================
    tu_shader_cc = root / "src/freedreno/vulkan/tu_shader.cc"
    replace_once(
        tu_shader_cc,
        "   NIR_PASS(_, nir, nir_lower_global_vars_to_local);\n",
        "   NIR_PASS(_, nir, nir_lower_global_vars_to_local);\n"
        "   NIR_PASS(_, nir, nir_lower_variable_initializers, nir_var_function_temp);\n"
        "   NIR_PASS(_, nir, nir_lower_returns);\n"
        "   NIR_PASS(_, nir, nir_inline_functions);\n"
        "   NIR_PASS(_, nir, nir_lower_undef_to_zero, NULL);\n",
        "src/freedreno/vulkan/tu_shader.cc: lower temp initializers, returns, inlines, undefs (2d5d86f8)",
    )
    replace_once(
        tu_shader_cc,
        "   if (pvtmem_bo->per_fiber_size < pvtmem_bytes) {\n"
        "      if (pvtmem_bo->bo)\n"
        "         tu_bo_finish(dev, pvtmem_bo->bo);\n\n"
        "      pvtmem_bo->per_fiber_size =\n"
        "         util_next_power_of_two(align(pvtmem_bytes, 512));\n"
        "      pvtmem_bo->per_sp_size =\n"
        "         align(pvtmem_bo->per_fiber_size *\n"
        "                  dev->physical_device->info->fibers_per_sp,\n"
        "               1 << 12);\n"
        "      if (per_wave && FD_QUIRK(dev->physical_device->info, QCTDD10982019_double_pvtmem_size))\n"
        "         pvtmem_bo->per_sp_size *= 2;\n"
        "      uint32_t total_size =\n"
        "         dev->physical_device->info->num_sp_cores * pvtmem_bo->per_sp_size;\n\n"
        "      VkResult result = tu_bo_init_new(dev, NULL, &pvtmem_bo->bo, total_size,\n"
        "                                       TU_BO_ALLOC_INTERNAL_RESOURCE, \"pvtmem\");\n"
        "      if (result != VK_SUCCESS) {\n"
        "         mtx_unlock(&pvtmem_bo->mtx);\n"
        "         return result;\n"
        "      }\n"
        "   }\n",
        "   if (pvtmem_bo->per_fiber_size < pvtmem_bytes || !pvtmem_bo->bo) {\n"
        "      uint32_t new_per_fiber_size =\n"
        "         util_next_power_of_two(align(pvtmem_bytes, 512));\n"
        "      uint32_t new_per_sp_size =\n"
        "         align(new_per_fiber_size *\n"
        "                  dev->physical_device->info->fibers_per_sp,\n"
        "               1 << 12);\n"
        "      if (per_wave && FD_QUIRK(dev->physical_device->info, QCTDD10982019_double_pvtmem_size))\n"
        "         new_per_sp_size *= 2;\n"
        "      uint32_t total_size =\n"
        "         dev->physical_device->info->num_sp_cores * new_per_sp_size;\n\n"
        "      struct tu_bo *new_bo = NULL;\n"
        "      VkResult result = tu_bo_init_new(dev, NULL, &new_bo, total_size,\n"
        "                                       TU_BO_ALLOC_INTERNAL_RESOURCE, \"pvtmem\");\n"
        "      if (result != VK_SUCCESS) {\n"
        "         mtx_unlock(&pvtmem_bo->mtx);\n"
        "         return result;\n"
        "      }\n\n"
        "      if (pvtmem_bo->bo)\n"
        "         tu_bo_finish(dev, pvtmem_bo->bo);\n\n"
        "      pvtmem_bo->bo = new_bo;\n"
        "      pvtmem_bo->per_fiber_size = new_per_fiber_size;\n"
        "      pvtmem_bo->per_sp_size = new_per_sp_size;\n"
        "   }\n",
        "src/freedreno/vulkan/tu_shader.cc: fix tu_setup_pvtmem OOM NULL-deref",
    )

    replace_once(
        root / "src/freedreno/vulkan/tu_pipeline.cc",
        "      nir_shader *nir = tu_spirv_to_nir(dev, pipeline_mem_ctx, flags,\n"
        "                                        stage_info, &key, MESA_SHADER_COMPUTE);\n\n"
        "      nir_initial_disasm = executable_info ?\n",
        "      nir_shader *nir = tu_spirv_to_nir(dev, pipeline_mem_ctx, flags,\n"
        "                                        stage_info, &key, MESA_SHADER_COMPUTE);\n"
        "      if (!nir) {\n"
        "         result = VK_ERROR_INVALID_SHADER_NV;\n"
        "         goto fail;\n"
        "      }\n\n"
        "      nir_initial_disasm = executable_info ?\n",
        "src/freedreno/vulkan/tu_pipeline.cc: guard NULL nir in tu_compute_pipeline_create (2d5d86f8)",
    )

    tu_blit_cc = root / "src/freedreno/vulkan/tu_clear_blit.cc"
    replace_once(
        tu_blit_cc,
        "   unsigned blit_param = rotate[mirror_y][mirror_x];\n"
        "   if (dst_image->layout[0].nr_samples > 1 ||\n"
        "       src_image->vk.format == VK_FORMAT_BC1_RGB_UNORM_BLOCK ||\n",
        "   unsigned blit_param = rotate[mirror_y][mirror_x];\n"
        "   if (dst_image->vk.image_type == VK_IMAGE_TYPE_3D ||\n"
        "       src_image->vk.image_type == VK_IMAGE_TYPE_3D ||\n"
        "       dst_image->layout[0].nr_samples > 1 ||\n"
        "       src_image->vk.format == VK_FORMAT_BC1_RGB_UNORM_BLOCK ||\n",
        "src/freedreno/vulkan/tu_clear_blit.cc: force r3d_ops for 3D images in tu6_blit_image (2d5d86f8)",
    )
    replace_once(
        tu_blit_cc,
        "   /* note: could use \"R8_UNORM\" when no UBWC */\n"
        "   bool has_unaligned = CHIP >= A7XX; /* If unaligned buffer copies are supported. */\n"
        "   unsigned blit_param = 0;\n"
        "   if (src_format == PIPE_FORMAT_Y8_UNORM) {\n"
        "      ops = &r3d_ops<CHIP>;\n"
        "      blit_param = R3D_COPY;\n"
        "      has_unaligned = false;\n"
        "   }\n",
        "   /* note: could use \"R8_UNORM\" when no UBWC */\n"
        "   bool has_unaligned = CHIP >= A7XX; /* If unaligned buffer copies are supported. */\n"
        "   unsigned blit_param = 0;\n"
        "   if (src_format == PIPE_FORMAT_Y8_UNORM ||\n"
        "       dst_image->vk.image_type == VK_IMAGE_TYPE_3D) {\n"
        "      ops = &r3d_ops<CHIP>;\n"
        "      blit_param = R3D_COPY;\n"
        "      has_unaligned = false;\n"
        "   }\n",
        "src/freedreno/vulkan/tu_clear_blit.cc: force r3d_ops & disable A7xx unaligned A2D on 3D in tu_copy_buffer_to_image (2d5d86f8)",
    )
    replace_once(
        tu_blit_cc,
        "   /* note: could use \"R8_UNORM\" when no UBWC */\n"
        "   unsigned blit_param = 0;\n"
        "   if (dst_format == PIPE_FORMAT_Y8_UNORM) {\n"
        "      ops = &r3d_ops<CHIP>;\n"
        "      blit_param = R3D_COPY;\n"
        "   }\n",
        "   /* note: could use \"R8_UNORM\" when no UBWC */\n"
        "   unsigned blit_param = 0;\n"
        "   if (dst_format == PIPE_FORMAT_Y8_UNORM ||\n"
        "       src_image->vk.image_type == VK_IMAGE_TYPE_3D) {\n"
        "      ops = &r3d_ops<CHIP>;\n"
        "      blit_param = R3D_COPY;\n"
        "   }\n",
        "src/freedreno/vulkan/tu_clear_blit.cc: force r3d_ops for 3D images in tu_copy_image_to_buffer (2d5d86f8)",
    )
    replace_once(
        tu_blit_cc,
        "   const bool is_msaa = dst_image->layout[0].nr_samples > 1;\n\n"
        "   if (is_msaa)\n"
        "      ops = &r3d_ops<CHIP>;\n",
        "   const bool is_msaa = dst_image->layout[0].nr_samples > 1;\n\n"
        "   if (src_image->vk.image_type == VK_IMAGE_TYPE_3D ||\n"
        "       dst_image->vk.image_type == VK_IMAGE_TYPE_3D ||\n"
        "       is_msaa)\n"
        "      ops = &r3d_ops<CHIP>;\n",
        "src/freedreno/vulkan/tu_clear_blit.cc: force r3d_ops for 3D images in tu_copy_image_to_image (2d5d86f8)",
    )
    replace_once(
        tu_blit_cc,
        "   const struct blit_ops *ops = image->layout[0].nr_samples > 1 ? &r3d_ops<CHIP> : &r2d_ops<CHIP>;\n",
        "   const struct blit_ops *ops =\n"
        "      image->vk.image_type == VK_IMAGE_TYPE_3D ||\n"
        "      image->layout[0].nr_samples > 1 ? &r3d_ops<CHIP> : &r2d_ops<CHIP>;\n",
        "src/freedreno/vulkan/tu_clear_blit.cc: force r3d_ops for 3D images in clear_image_cp_blit (2d5d86f8)",
    )
    replace_once(
        tu_blit_cc,
        "      ops->coords(cmd, cs, (VkOffset2D) {}, blt_no_coord, (VkExtent2D) {\n"
        "                     u_minify(image->layout[0].width0, range->baseMipLevel + j),\n"
        "                     u_minify(image->layout[0].height0, range->baseMipLevel + j)\n"
        "                  });\n\n"
        "      struct fdl6_view dst;\n"
        "      const VkImageSubresourceLayers subresource = {\n"
        "         .aspectMask = aspect_mask,\n"
        "         .mipLevel = range->baseMipLevel + j,\n"
        "         .baseArrayLayer = range->baseArrayLayer,\n"
        "         .layerCount = 1,\n"
        "      };\n"
        "      tu_image_view_copy_blit<CHIP>(&dst, image, format, &subresource, 0, false);\n\n"
        "      for (uint32_t i = 0; i < layer_count; i++) {\n"
        "         ops->dst(cs, &dst, i, format);\n"
        "         ops->run(cmd, cs);\n"
        "      }\n",
        "      uint32_t width =\n"
        "         u_minify(image->layout[0].width0, range->baseMipLevel + j);\n"
        "      uint32_t height =\n"
        "         u_minify(image->layout[0].height0, range->baseMipLevel + j);\n\n"
        "      if (ops != &r3d_ops<CHIP>) {\n"
        "         ops->coords(cmd, cs, (VkOffset2D) {}, blt_no_coord,\n"
        "                     (VkExtent2D) { width, height });\n"
        "      }\n\n"
        "      struct fdl6_view dst;\n"
        "      const VkImageSubresourceLayers subresource = {\n"
        "         .aspectMask = aspect_mask,\n"
        "         .mipLevel = range->baseMipLevel + j,\n"
        "         .baseArrayLayer = range->baseArrayLayer,\n"
        "         .layerCount = 1,\n"
        "      };\n"
        "      tu_image_view_copy_blit<CHIP>(&dst, image, format, &subresource, 0, false);\n\n"
        "      for (uint32_t i = 0; i < layer_count; i++) {\n"
        "         if (ops == &r3d_ops<CHIP>) {\n"
        "            const float coords[] = {\n"
        "               0, 0, 0, 0,\n"
        "               (float)width, (float)height, 0, 1,\n"
        "            };\n"
        "            r3d_coords_raw(cmd, cs, coords);\n"
        "         }\n"
        "         ops->dst(cs, &dst, i, format);\n"
        "         ops->run(cmd, cs);\n"
        "      }\n",
        "src/freedreno/vulkan/tu_clear_blit.cc: emit per-slice r3d_coords_raw for 3D clear_image_cp_blit (2d5d86f8)",
    )
    replace_once(
        tu_blit_cc,
        "static bool\n"
        "use_generic_clear_for_image_clear(struct tu_cmd_buffer *cmd,\n"
        "                                  struct tu_image *image)\n"
        "{\n"
        "   const struct fd_dev_info *info = cmd->device->physical_device->info;\n",
        "static bool\n"
        "use_generic_clear_for_image_clear(struct tu_cmd_buffer *cmd,\n"
        "                                  struct tu_image *image)\n"
        "{\n"
        "   if (image->vk.image_type == VK_IMAGE_TYPE_3D)\n"
        "      return false;\n"
        "   const struct fd_dev_info *info = cmd->device->physical_device->info;\n",
        "src/freedreno/vulkan/tu_clear_blit.cc: disable generic clear on 3D images (2d5d86f8)",
    )
    tu_cmd_cc = root / "src/freedreno/vulkan/tu_cmd_buffer.cc"
    replace_once(
        tu_cmd_cc,
        """   if (use_sysmem_rendering(cmd_buffer, &rp_ctx, rp_key))
      tu_cmd_render_sysmem<CHIP>(cmd_buffer, rp_ctx);
   else
      tu_cmd_render_tiles<CHIP>(cmd_buffer, rp_ctx, fdm_offsets);
""",
        """   const bool sysmem = use_sysmem_rendering(cmd_buffer, &rp_ctx, rp_key);
#ifdef FD_WDDM
   int64_t start = fd_wddm_trace_begin();
#endif
   if (sysmem)
      tu_cmd_render_sysmem<CHIP>(cmd_buffer, rp_ctx);
   else
      tu_cmd_render_tiles<CHIP>(cmd_buffer, rp_ctx, fdm_offsets);
#ifdef FD_WDDM
   if (start)
      fd_wddm_trace_end(sysmem ? FD_WDDM_SYSMEM : FD_WDDM_GMEM, start);
#endif
""",
        "Turnip: count render path selections and CPU command emission time",
    )
    replace_once(
        tu_cmd_cc,
        "      if (iview && !(iview->image->vk.create_flags &\n"
        "                     VK_IMAGE_CREATE_SPARSE_BINDING_BIT) &&\n"
        "          !iview->image->mem->bo &&\n",
        "      if (iview && iview->image && iview->image->mem &&\n"
        "          !(iview->image->vk.create_flags &\n"
        "            VK_IMAGE_CREATE_SPARSE_BINDING_BIT) &&\n"
        "          !iview->image->mem->bo &&\n",
        "src/freedreno/vulkan/tu_cmd_buffer.cc: guard NULL image->mem on WDDM shared/swapchain images in tu_cmd_render",
    )

    # The MSM residency array is device-wide. Only dedicated, non-storage
    # UBWC color images have a closed set of writers we can track precisely.
    tu_vk = root / "src/freedreno/vulkan"

    def wddm_after(file, anchor, body):
        replace_once(tu_vk / file, anchor, anchor + "#ifdef FD_WDDM\n" + body + "#endif\n",
                     f"{file}: UBWC submit writes ({anchor.strip()})")

    wddm_after("tu_knl.h", "   uint32_t submit_bo_list_idx;\n",
               "   bool wddm_implicit_writes; /* sticky across incompatible imports */\n")
    wddm_after("tu_knl.h", "tu_bo_finish(struct tu_device *dev, struct tu_bo *bo);\n",
               "void tu_wddm_set_image_writes(struct tu_device *dev, struct tu_bo *bo, bool tracked);\n")
    wddm_after("tu_device.h", "   struct tu_image *image;\n",
               "   bool wddm_track_writes; /* immutable after dedicated allocation */\n")
    wddm_after("tu_device.cc", "      mem->image = NULL;\n   }\n", """
   if (!mem->lazy && mem->bo &&
       (mem->vk.export_handle_types || mem->vk.import_handle_type)) {
      const tu_image *img = mem->image;
      const VkImageUsageFlags2KHR allowed =
         VK_IMAGE_USAGE_TRANSFER_SRC_BIT | VK_IMAGE_USAGE_TRANSFER_DST_BIT |
         VK_IMAGE_USAGE_COLOR_ATTACHMENT_BIT | VK_IMAGE_USAGE_SAMPLED_BIT |
         VK_IMAGE_USAGE_INPUT_ATTACHMENT_BIT | VK_IMAGE_USAGE_ATTACHMENT_FEEDBACK_LOOP_BIT_EXT;
      mem->wddm_track_writes = img && img->layout[0].ubwc &&
         img->vk.mip_levels == 1 && img->vk.array_layers == 1 &&
         img->vk.samples == VK_SAMPLE_COUNT_1_BIT &&
         !vk_format_is_depth_or_stencil(img->vk.format) &&
         !(img->vk.usage & ~allowed) &&
         !(img->vk.create_flags & VK_IMAGE_CREATE_SPARSE_BINDING_BIT);
      tu_wddm_set_image_writes(device, mem->bo, mem->wddm_track_writes);
   }
""")
    wddm_after("tu_cmd_buffer.h", "   VkCommandBufferUsageFlags usage_flags;\n",
               "   struct util_dynarray wddm_writes;\n")
    wddm_after("tu_cmd_buffer.h", "extern const struct vk_command_buffer_ops tu_cmd_buffer_ops;\n", """
static inline void
tu_wddm_image_write(tu_cmd_buffer *cmd, const tu_image *image)
{
   if (!image || (image->vk.create_flags & VK_IMAGE_CREATE_SPARSE_BINDING_BIT) ||
       !image->mem || !image->mem->wddm_track_writes)
      return;

   tu_bo *bo = image->mem->bo;
   util_dynarray_foreach (&cmd->wddm_writes, struct tu_bo *, entry) {
      if (*entry == bo)
         return;
   }
   util_dynarray_append(&cmd->wddm_writes, bo);
}
""")
    for op in ("clear", "fini"):
        wddm_after("tu_cmd_buffer.cc", f"   util_dynarray_{op}(&cmd_buffer->vis_stream_bos);\n",
                   f"   util_dynarray_{op}(&cmd_buffer->wddm_writes);\n")
    wddm_after("tu_cmd_buffer.cc", "      VK_FROM_HANDLE(tu_cmd_buffer, secondary, pCmdBuffers[i]);\n",
               "      util_dynarray_append_dynarray(&cmd->wddm_writes, &secondary->wddm_writes);\n")
    wddm_after("tu_cmd_buffer.cc", "   tu_autotune::rp_ctx_t rp_ctx = NULL;\n", """
   /* Includes dynamic rendering, resolves, GMEM stores and sysmem draws. */
   for (unsigned i = 0; i < cmd_buffer->state.pass->attachment_count; ++i) {
      const tu_image_view *view = cmd_buffer->state.attachments[i];
      if (view)
         tu_wddm_image_write(cmd_buffer, view->image);
   }
""")
    for info in ("pBlitImageInfo", "pCopyBufferToImageInfo", "pCopyImageInfo", "pResolveImageInfo"):
        wddm_after("tu_clear_blit.cc", f"   VK_FROM_HANDLE(tu_image, dst_image, {info}->dstImage);\n",
                   "   tu_wddm_image_write(cmd, dst_image);\n")
    wddm_after("tu_clear_blit.cc",
               "   trace_start_clear_color_image(&cmd->trace, &cmd->cs, cmd, image->vk.format);\n",
               "   tu_wddm_image_write(cmd, image);\n")

    wddm_after("tu_knl_drm.h", "   struct util_dynarray command_bos;\n",
               "   struct tu_cmd_buffer **wddm_cmds;\n   uint32_t wddm_count;\n")
    wddm_after("tu_queue.cc", '#include "tu_knl.h"\n', '#include "tu_knl_drm.h"\n')
    wddm_after("tu_queue.cc", "   if (!submit)\n      goto fail_create_submit;\n", """
   static_cast<tu_msm_queue_submit *>(submit)->wddm_cmds = cmd_buffers;
   static_cast<tu_msm_queue_submit *>(submit)->wddm_count = cmdbuf_count;
""")
    wddm_after("tu_knl_drm_msm.cc", "   return msm_common_get_param(fd, MSM_PIPE_3D0, param, value);\n}\n", """
/* bo_mutex serializes list compaction, imports and the entire ioctl. Keep
 * residency and READ intact, including implicit sync and DWM consumers. */
void
tu_wddm_set_image_writes(tu_device *dev, tu_bo *bo, bool tracked)
{
   mtx_lock(&dev->bo_mutex);
   bo->wddm_implicit_writes |= !tracked;
   auto &entry = dev->submit_bo_list[bo->submit_bo_list_idx];
   if (bo->wddm_implicit_writes)
      entry.flags |= MSM_SUBMIT_BO_WRITE;
   else
      entry.flags &= ~MSM_SUBMIT_BO_WRITE;
   mtx_unlock(&dev->bo_mutex);
}

static void
tu_wddm_submit_writes(tu_device *dev, tu_msm_queue_submit *submit, bool enable)
{
   for (uint32_t i = 0; i < submit->wddm_count; ++i) {
      util_dynarray_foreach (&submit->wddm_cmds[i]->wddm_writes, struct tu_bo *, ptr) {
         tu_bo *bo = *ptr;
         if (bo->wddm_implicit_writes)
            continue;
         auto &entry = dev->submit_bo_list[bo->submit_bo_list_idx];
         if (enable)
            entry.flags |= MSM_SUBMIT_BO_WRITE;
         else
            entry.flags &= ~MSM_SUBMIT_BO_WRITE;
      }
   }
}
""")
    wddm_after("tu_knl_drm_msm.cc", '         MESA_TRACE_SCOPE("DRM_MSM_GEM_SUBMIT");\n',
               "         tu_wddm_submit_writes(queue->device, submit, true);\n")
    wddm_after("tu_knl_drm_msm.cc",
               "                                 DRM_MSM_GEM_SUBMIT,\n"
               "                                 &req, sizeof(req));\n",
               "         tu_wddm_submit_writes(queue->device, submit, false);\n")

    # =========================================================================
    # 13. Mesa 27.0 Zink OpenGL 4.6 WGL on Turnip 27.0 (adreno740_ogl[_x86].dll)
    #     - Direct pinned sibling vulkan_freedreno[_x86].dll ICD loader (ZERO vulkan-1.dll dep!)
    #     - Layer-query shim so raw ICD works with Zink zink_create_instance()
    #     - Windows DLL build-timestamp BLAKE3 disk shader cache (\Adreno740\shader_cache\opengl)
    # =========================================================================
    zink_screen_c = root / "src/gallium/drivers/zink/zink_screen.c"
    replace_once(
        zink_screen_c,
        "   } else {\n"
        "      mesa_loge(\"ZINK: vkGetPipelineCacheData failed (%s)\", vk_Result_to_str(result));\n",
        "   } else {\n"
        "      free(pipeline_data);\n"
        "      mesa_loge(\"ZINK: vkGetPipelineCacheData failed (%s)\", vk_Result_to_str(result));\n",
        "Zink: release failed pipeline cache serialization",
    )
    replace_once(
        zink_screen_c,
        "   caps->max_mem_alloc_size = screen->clamp_video_mem;\n",
        "   caps->max_mem_alloc_size = screen->clamp_video_mem;\n"
        "   if (screen->info.props11.maxMemoryAllocationSize)\n"
        "      caps->max_mem_alloc_size = MIN2(caps->max_mem_alloc_size,\n"
        "                                       screen->info.props11.maxMemoryAllocationSize);\n",
        "Zink: respect the Vulkan allocation limit",
    )
    replace_once(
        zink_screen_c,
        "#if DETECT_OS_WINDOWS\n"
        "#include <io.h>\n"
        "#define VK_LIBNAME \"vulkan-1.dll\"\n"
        "#else\n",
        "#if DETECT_OS_WINDOWS\n"
        "#include <io.h>\n"
        "#include <windows.h>\n"
        "#define VK_LIBNAME \"vulkan-1.dll\"\n\n"
        "static INIT_ONCE g_a740_zink_vk_once = INIT_ONCE_STATIC_INIT;\n"
        "static PFN_vkGetInstanceProcAddr g_a740_zink_icd_gipa = NULL;\n"
        "static PFN_vkGetDeviceProcAddr   g_a740_zink_icd_gdpa = NULL;\n\n"
        "static VKAPI_ATTR VkResult VKAPI_CALL\n"
        "a740_zink_EnumerateInstanceLayerProperties(uint32_t *pCount, VkLayerProperties *pProps)\n"
        "{\n"
        "   (void)pProps;\n"
        "   if (pCount) *pCount = 0;\n"
        "   return VK_SUCCESS;\n"
        "}\n\n"
        "static VKAPI_ATTR VkResult VKAPI_CALL\n"
        "a740_zink_EnumerateDeviceLayerProperties(VkPhysicalDevice pdev, uint32_t *pCount, VkLayerProperties *pProps)\n"
        "{\n"
        "   (void)pdev; (void)pProps;\n"
        "   if (pCount) *pCount = 0;\n"
        "   return VK_SUCCESS;\n"
        "}\n\n"
        "static VKAPI_ATTR PFN_vkVoidFunction VKAPI_CALL\n"
        "a740_zink_GetInstanceProcAddr(VkInstance instance, const char *pName)\n"
        "{\n"
        "   if (!pName || !g_a740_zink_icd_gipa) return NULL;\n"
        "   if (instance != VK_NULL_HANDLE && !g_a740_zink_icd_gdpa) {\n"
        "      PFN_vkGetDeviceProcAddr gdpa = (PFN_vkGetDeviceProcAddr)g_a740_zink_icd_gipa(instance, \"vkGetDeviceProcAddr\");\n"
        "      if (gdpa) g_a740_zink_icd_gdpa = gdpa;\n"
        "   }\n"
        "   if (strcmp(pName, \"vkGetInstanceProcAddr\") == 0)\n"
        "      return (PFN_vkVoidFunction)a740_zink_GetInstanceProcAddr;\n"
        "   if (strcmp(pName, \"vkEnumerateInstanceLayerProperties\") == 0)\n"
        "      return (PFN_vkVoidFunction)a740_zink_EnumerateInstanceLayerProperties;\n"
        "   if (strcmp(pName, \"vkEnumerateDeviceLayerProperties\") == 0)\n"
        "      return (PFN_vkVoidFunction)a740_zink_EnumerateDeviceLayerProperties;\n"
        "   return g_a740_zink_icd_gipa(instance, pName);\n"
        "}\n\n"
        "static VKAPI_ATTR PFN_vkVoidFunction VKAPI_CALL\n"
        "a740_zink_GetDeviceProcAddr(VkDevice device, const char *pName)\n"
        "{\n"
        "   if (g_a740_zink_icd_gdpa)\n"
        "      return g_a740_zink_icd_gdpa(device, pName);\n"
        "   return g_a740_zink_icd_gipa ? g_a740_zink_icd_gipa(VK_NULL_HANDLE, pName) : NULL;\n"
        "}\n\n"
        "static BOOL CALLBACK\n"
        "a740_zink_init_turnip_once(PINIT_ONCE once, PVOID param, PVOID *ctx)\n"
        "{\n"
        "   (void)once; (void)param; (void)ctx;\n"
        "#if defined(_M_IX86) || defined(__i386__)\n"
        "   const char *icd_name = \"vulkan_freedreno_x86.dll\";\n"
        "#else\n"
        "   const char *icd_name = \"vulkan_freedreno.dll\";\n"
        "#endif\n"
        "   HMODULE mod = NULL;\n"
        "   HMODULE self_mod = NULL;\n"
        "   char dir[MAX_PATH] = {0};\n"
        "   if (GetModuleHandleExA(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS | GET_MODULE_HANDLE_EX_FLAG_UNCHANGED_REFCOUNT,\n"
        "                          (LPCSTR)a740_zink_init_turnip_once, &self_mod) && self_mod) {\n"
        "      DWORD n = GetModuleFileNameA(self_mod, dir, (DWORD)sizeof(dir));\n"
        "      if (n > 0 && n < sizeof(dir)) {\n"
        "         char *sl = strrchr(dir, '\\\\');\n"
        "         if (sl) {\n"
        "            char full[MAX_PATH];\n"
        "            *(sl + 1) = '\\0';\n"
        "            if (snprintf(full, sizeof(full), \"%s%s\", dir, icd_name) < (int)sizeof(full))\n"
        "               mod = LoadLibraryExA(full, NULL, LOAD_WITH_ALTERED_SEARCH_PATH);\n"
        "         }\n"
        "      }\n"
        "   }\n"
        "   if (!mod) mod = LoadLibraryExA(icd_name, NULL, LOAD_LIBRARY_SEARCH_SYSTEM32);\n"
        "   if (!mod) mod = LoadLibraryA(icd_name);\n"
        "   if (!mod) return TRUE;\n"
        "   PFN_vkGetInstanceProcAddr gipa = (PFN_vkGetInstanceProcAddr)(void *)GetProcAddress(mod, \"vk_icdGetInstanceProcAddr\");\n"
        "   if (!gipa) { FreeLibrary(mod); return TRUE; }\n"
        "   HMODULE pinned = NULL;\n"
        "   (void)GetModuleHandleExA(GET_MODULE_HANDLE_EX_FLAG_FROM_ADDRESS | GET_MODULE_HANDLE_EX_FLAG_PIN, (LPCSTR)gipa, &pinned);\n"
        "   g_a740_zink_icd_gipa = gipa;\n"
        "   g_a740_zink_icd_gdpa = (PFN_vkGetDeviceProcAddr)gipa(VK_NULL_HANDLE, \"vkGetDeviceProcAddr\");\n"
        "   return TRUE;\n"
        "}\n"
        "#else\n",
        "src/gallium/drivers/zink/zink_screen.c: add pinned direct sibling Turnip Vulkan ICD loader + layer shim",
    )
    replace_once(
        zink_screen_c,
        "#if HAVE_BUILD_ID\n"
        "   /* Hash in the zink driver build. */\n"
        "   const struct build_id_note *note =\n"
        "       build_id_find_nhdr_for_addr(disk_cache_init);\n"
        "   unsigned build_id_len = build_id_length(note);\n"
        "   assert(note && build_id_len <= BUILD_ID_EXPECTED_HASH_LENGTH);\n"
        "   _mesa_blake3_update(&ctx, build_id_data(note), build_id_len);\n"
        "#endif\n",
        "#if HAVE_BUILD_ID\n"
        "   /* Hash in the zink driver build. */\n"
        "   const struct build_id_note *note =\n"
        "       build_id_find_nhdr_for_addr(disk_cache_init);\n"
        "   unsigned build_id_len = build_id_length(note);\n"
        "   assert(note && build_id_len <= BUILD_ID_EXPECTED_HASH_LENGTH);\n"
        "   _mesa_blake3_update(&ctx, build_id_data(note), build_id_len);\n"
        "#elif DETECT_OS_WINDOWS\n"
        "   disk_cache_get_function_identifier((void *)disk_cache_init, &ctx);\n"
        "#endif\n",
        "src/gallium/drivers/zink/zink_screen.c: hash Windows DLL build timestamp into Zink BLAKE3 disk cache key",
    )
    replace_once(
        zink_screen_c,
        "   screen->loader_lib = util_dl_open(VK_LIBNAME);\n"
        "   if (!screen->loader_lib) {\n"
        "      if (!screen->driver_name_is_inferred)\n"
        "         mesa_loge(\"ZINK: failed to load \"VK_LIBNAME);\n"
        "      goto fail;\n"
        "   }\n\n"
        "   screen->vk_GetInstanceProcAddr = (PFN_vkGetInstanceProcAddr)util_dl_get_proc_address(screen->loader_lib, \"vkGetInstanceProcAddr\");\n"
        "   screen->vk_GetDeviceProcAddr = (PFN_vkGetDeviceProcAddr)util_dl_get_proc_address(screen->loader_lib, \"vkGetDeviceProcAddr\");\n",
        "#if DETECT_OS_WINDOWS\n"
        "   InitOnceExecuteOnce(&g_a740_zink_vk_once, a740_zink_init_turnip_once, NULL, NULL);\n"
        "   if (g_a740_zink_icd_gipa) {\n"
        "      screen->loader_lib = NULL; /* pinned for process lifetime */\n"
        "      screen->vk_GetInstanceProcAddr = a740_zink_GetInstanceProcAddr;\n"
        "      screen->vk_GetDeviceProcAddr   = a740_zink_GetDeviceProcAddr;\n"
        "   } else\n"
        "#endif\n"
        "   {\n"
        "      screen->loader_lib = util_dl_open(VK_LIBNAME);\n"
        "      if (!screen->loader_lib) {\n"
        "         if (!screen->driver_name_is_inferred)\n"
        "            mesa_loge(\"ZINK: failed to load \"VK_LIBNAME);\n"
        "         goto fail;\n"
        "      }\n"
        "      screen->vk_GetInstanceProcAddr = (PFN_vkGetInstanceProcAddr)util_dl_get_proc_address(screen->loader_lib, \"vkGetInstanceProcAddr\");\n"
        "      screen->vk_GetDeviceProcAddr = (PFN_vkGetDeviceProcAddr)util_dl_get_proc_address(screen->loader_lib, \"vkGetDeviceProcAddr\");\n"
        "   }\n",
        "src/gallium/drivers/zink/zink_screen.c: use direct pinned sibling Turnip ICD on Windows",
    )

    # 13b. Keep Mesa 27.0 Zink ARM64X stack frames strictly under 16 KiB Windows limit
    #      - zink_create_vertex_state: heap-allocate 111 KiB struct zink_context
    #      - zink_descriptor_program_init: heap-allocate 86 KiB bindings/entries arrays
    replace_once(
        root / "src/gallium/drivers/zink/zink_state.c",
        "   struct zink_context ctx;\n"
        "   ctx.base.screen = pscreen;\n"
        "   struct zink_vertex_elements_state *elems = zink_create_vertex_elements_state(&ctx.base, num_elements, elements);\n"
        "   zstate->velems = *elems;\n"
        "   zink_delete_vertex_elements_state(&ctx.base, elems);\n",
        "   struct zink_context *ctx = CALLOC_STRUCT(zink_context);\n"
        "   if (!ctx) {\n"
        "      zink_vertex_state_destroy(pscreen, &zstate->b);\n"
        "      return NULL;\n"
        "   }\n"
        "   ctx->base.screen = pscreen;\n"
        "   struct zink_vertex_elements_state *elems = zink_create_vertex_elements_state(&ctx->base, num_elements, elements);\n"
        "   if (!elems) {\n"
        "      FREE(ctx);\n"
        "      zink_vertex_state_destroy(pscreen, &zstate->b);\n"
        "      return NULL;\n"
        "   }\n"
        "   zstate->velems = *elems;\n"
        "   zink_delete_vertex_elements_state(&ctx->base, elems);\n"
        "   FREE(ctx);\n",
        "src/gallium/drivers/zink/zink_state.c: heap-allocate 111 KiB zink_context in zink_create_vertex_state",
    )
    replace_once(
        root / "src/gallium/drivers/zink/zink_descriptors.c",
        "bool\n"
        "zink_descriptor_program_init(struct zink_context *ctx, struct zink_program *pg)\n"
        "{\n"
        "   struct zink_screen *screen = zink_screen(ctx->base.screen);\n"
        "   VkDescriptorSetLayoutBinding bindings[ZINK_DESCRIPTOR_BASE_TYPES][MESA_SHADER_STAGES * 64];\n"
        "   VkDescriptorUpdateTemplateEntry entries[ZINK_DESCRIPTOR_BASE_TYPES][MESA_SHADER_STAGES * 64];\n",
        "static __attribute__((noinline)) bool\n"
        "zink_descriptor_program_init_inner(struct zink_context *ctx, struct zink_program *pg,\n"
        "                                   VkDescriptorSetLayoutBinding (*bindings)[MESA_SHADER_STAGES * 64],\n"
        "                                   VkDescriptorUpdateTemplateEntry (*entries)[MESA_SHADER_STAGES * 64]);\n\n"
        "bool\n"
        "zink_descriptor_program_init(struct zink_context *ctx, struct zink_program *pg)\n"
        "{\n"
        "   VkDescriptorSetLayoutBinding (*bindings)[MESA_SHADER_STAGES * 64] =\n"
        "      malloc(sizeof(*bindings) * ZINK_DESCRIPTOR_BASE_TYPES);\n"
        "   VkDescriptorUpdateTemplateEntry (*entries)[MESA_SHADER_STAGES * 64] =\n"
        "      malloc(sizeof(*entries) * ZINK_DESCRIPTOR_BASE_TYPES);\n"
        "   if (!bindings || !entries) {\n"
        "      free(bindings);\n"
        "      free(entries);\n"
        "      return false;\n"
        "   }\n"
        "   bool ok = zink_descriptor_program_init_inner(ctx, pg, bindings, entries);\n"
        "   free(bindings);\n"
        "   free(entries);\n"
        "   return ok;\n"
        "}\n\n"
        "static __attribute__((noinline)) bool\n"
        "zink_descriptor_program_init_inner(struct zink_context *ctx, struct zink_program *pg,\n"
        "                                   VkDescriptorSetLayoutBinding (*bindings)[MESA_SHADER_STAGES * 64],\n"
        "                                   VkDescriptorUpdateTemplateEntry (*entries)[MESA_SHADER_STAGES * 64])\n"
        "{\n"
        "   struct zink_screen *screen = zink_screen(ctx->base.screen);\n",
        "src/gallium/drivers/zink/zink_descriptors.c: heap-allocate 86 KiB descriptor arrays in zink_descriptor_program_init",
    )

    # 6f. ARM64EC (llvm-mingw -marm64x) Vulkan entrypoint tables:
    # Under LLVM ARM64EC, function definitions emit strong `#sym` + weak anti-dependency `sym`,
    # whereas `__attribute__((weak))` declarations emit a COFF weak external with default 0 that
    # overrides the weak anti-dependency — zeroing EVERY entry in tu_*/vk_common_*/wsi_* tables!
    # Fix: on ARM64EC (just like MSVC), drop `__attribute__((weak))` and use `/alternatename` to
    # `vk_entrypoint_stub` (with `vk_function_is_stub` treating stub entries as NULL).
    replace_once(
        root / "src/vulkan/util/vk_dispatch_table_gen.py",
        "#ifdef _MSC_VER\n"
        "VKAPI_ATTR void VKAPI_CALL vk_entrypoint_stub(void);\n"
        "#endif\n",
        "#if defined(_MSC_VER) || defined(_M_ARM64EC) || defined(__arm64ec__)\n"
        "VKAPI_ATTR void VKAPI_CALL vk_entrypoint_stub(void);\n"
        "#endif\n",
        "src/vulkan/util/vk_dispatch_table_gen.py: declare vk_entrypoint_stub on ARM64EC",
    )
    replace_once(
        root / "src/vulkan/util/vk_dispatch_table_gen.py",
        "#ifdef _MSC_VER\n"
        "VKAPI_ATTR void VKAPI_CALL vk_entrypoint_stub(void)\n"
        "{\n"
        "   UNREACHABLE(\"Entrypoint not implemented\");\n"
        "}\n\n"
        "static const void *get_function_target(const void *func)\n"
        "{\n"
        "   const uint8_t *address = func;\n"
        "#ifdef _M_X64\n",
        "#if defined(_MSC_VER) || defined(_M_ARM64EC) || defined(__arm64ec__)\n"
        "VKAPI_ATTR void VKAPI_CALL vk_entrypoint_stub(void)\n"
        "{\n"
        "   UNREACHABLE(\"Entrypoint not implemented\");\n"
        "}\n\n"
        "static const void *get_function_target(const void *func)\n"
        "{\n"
        "   const uint8_t *address = func;\n"
        "#if defined(_M_X64) && !defined(_M_ARM64EC) && !defined(__arm64ec__)\n",
        "src/vulkan/util/vk_dispatch_table_gen.py: define vk_entrypoint_stub & guard _M_X64 on ARM64EC",
    )
    replace_once(
        root / "src/vulkan/util/vk_dispatch_table_gen.py",
        "#ifdef _MSC_VER\n"
        "            if (entry[i] == NULL || vk_function_is_stub(entry[i]))\n"
        "#else\n"
        "            if (entry[i] == NULL)\n"
        "#endif\n",
        "#if defined(_MSC_VER) || defined(_M_ARM64EC) || defined(__arm64ec__)\n"
        "            if (entry[i] == NULL || vk_function_is_stub(entry[i]))\n"
        "#else\n"
        "            if (entry[i] == NULL)\n"
        "#endif\n",
        "src/vulkan/util/vk_dispatch_table_gen.py: skip vk_entrypoint_stub in overwrite path on ARM64EC",
    )
    replace_once(
        root / "src/vulkan/util/vk_dispatch_table_gen.py",
        "#ifdef _MSC_VER\n"
        "            if (entry[i] != NULL &&\n"
        "                (disp[disp_index] == NULL || vk_function_is_stub(disp[disp_index])))\n"
        "#else\n"
        "            if (disp[disp_index] == NULL)\n"
        "#endif\n",
        "#if defined(_MSC_VER) || defined(_M_ARM64EC) || defined(__arm64ec__)\n"
        "            if (entry[i] != NULL && !vk_function_is_stub(entry[i]) &&\n"
        "                (disp[disp_index] == NULL || vk_function_is_stub(disp[disp_index])))\n"
        "#else\n"
        "            if (disp[disp_index] == NULL)\n"
        "#endif\n",
        "src/vulkan/util/vk_dispatch_table_gen.py: skip vk_entrypoint_stub in fallback path on ARM64EC",
    )
    replace_once(
        root / "src/vulkan/util/vk_entrypoints_gen.py",
        "#if !defined(_MSC_VER) && defined(VK_ENTRY_USE_WEAK)\n"
        "#define VK_ENTRY_WEAK __attribute__ ((weak))\n",
        "#if !defined(_MSC_VER) && !defined(_M_ARM64EC) && !defined(__arm64ec__) && defined(VK_ENTRY_USE_WEAK)\n"
        "#define VK_ENTRY_WEAK __attribute__ ((weak))\n",
        "src/vulkan/util/vk_entrypoints_gen.py: disable __attribute__((weak)) on ARM64EC",
    )
    replace_once(
        root / "src/vulkan/util/vk_entrypoints_gen.py",
        "#if defined(_M_ARM64EC)\n"
        "    #pragma comment(linker, \"/alternatename:#${p}_${e.name}=#vk_entrypoint_stub\")\n"
        "#endif\n"
        "#endif\n"
        "#else\n"
        "    % if entrypoints == device_entrypoints:\n"
        "      % for v in tmpl_variants:\n"
        "    extern template\n"
        "    VKAPI_ATTR __attribute__ ((weak)) ${e.return_type} VKAPI_CALL ${tmpl_prefix}_${e.name}${v}(${e.decl_params()});\n"
        "      % endfor\n"
        "    % endif\n"
        "#endif\n",
        "#if defined(_M_ARM64EC)\n"
        "    #pragma comment(linker, \"/alternatename:#${p}_${e.name}=#vk_entrypoint_stub\")\n"
        "#endif\n"
        "#endif\n"
        "#elif defined(_M_ARM64EC) || defined(__arm64ec__)\n"
        "    % if not tmpl_prefix:\n"
        "    __asm__(\".section .drectve,\\\\\\\"yn\\\\\\\"\\\\n.ascii \\\\\\\" /alternatename:${p}_${e.name}=vk_entrypoint_stub /alternatename:#${p}_${e.name}=#vk_entrypoint_stub \\\\\\\"\\\\n\");\n"
        "    % elif entrypoints == device_entrypoints:\n"
        "      % for v in tmpl_variants:\n"
        "    extern template\n"
        "    VKAPI_ATTR ${e.return_type} VKAPI_CALL ${tmpl_prefix}_${e.name}${v}(${e.decl_params()});\n"
        "      % endfor\n"
        "    % endif\n"
        "#else\n"
        "    % if entrypoints == device_entrypoints:\n"
        "      % for v in tmpl_variants:\n"
        "    extern template\n"
        "    VKAPI_ATTR __attribute__ ((weak)) ${e.return_type} VKAPI_CALL ${tmpl_prefix}_${e.name}${v}(${e.decl_params()});\n"
        "      % endfor\n"
        "    % endif\n"
        "#endif\n",
        "src/vulkan/util/vk_entrypoints_gen.py: emit /alternatename .drectve for C and strong extern templates for C++ on ARM64EC",
    )
    replace_once(
        root / "src/vulkan/util/vk_entrypoints_gen.py",
        "    .${e.name} = ${p}_${e.name},\n"
        "    % if e.guard is not None:\n"
        "#elif defined(_MSC_VER)\n"
        "    .${e.name} = (PFN_vkVoidFunction)vk_entrypoint_stub,\n"
        "#endif // ${e.guard}\n",
        "    .${e.name} = ${p}_${e.name},\n"
        "    % if e.guard is not None:\n"
        "#elif defined(_MSC_VER) || defined(_M_ARM64EC) || defined(__arm64ec__)\n"
        "    .${e.name} = (PFN_vkVoidFunction)vk_entrypoint_stub,\n"
        "#endif // ${e.guard}\n",
        "src/vulkan/util/vk_entrypoints_gen.py: use vk_entrypoint_stub for guarded C entrypoints on ARM64EC",
    )
    replace_once(
        root / "src/vulkan/util/vk_entrypoints_gen.py",
        "    .${e.name} = ${tmpl_prefix}_${e.name}${v},\n"
        "    % if e.guard is not None:\n"
        "#elif defined(_MSC_VER)\n"
        "    .${e.name} = (PFN_vkVoidFunction)vk_entrypoint_stub,\n"
        "#endif // ${e.guard}\n",
        "    .${e.name} = ${tmpl_prefix}_${e.name}${v},\n"
        "    % if e.guard is not None:\n"
        "#elif defined(_MSC_VER) || defined(_M_ARM64EC) || defined(__arm64ec__)\n"
        "    .${e.name} = (PFN_vkVoidFunction)vk_entrypoint_stub,\n"
        "#endif // ${e.guard}\n",
        "src/vulkan/util/vk_entrypoints_gen.py: use vk_entrypoint_stub for guarded templated entrypoints on ARM64EC",
    )
    replace_once(
        root / "src/vulkan/runtime/vk_instance.c",
        "#define LOOKUP_VK_ENTRYPOINT(entrypoint) \\\n"
        "   if (strcmp(name, \"vk\" #entrypoint) == 0) \\\n"
        "      return (PFN_vkVoidFunction)entrypoints->entrypoint\n",
        "#if defined(_MSC_VER) || defined(_M_ARM64EC) || defined(__arm64ec__)\n"
        "#define LOOKUP_VK_ENTRYPOINT(entrypoint) \\\n"
        "   if (strcmp(name, \"vk\" #entrypoint) == 0) { \\\n"
        "      PFN_vkVoidFunction _fn = (PFN_vkVoidFunction)entrypoints->entrypoint; \\\n"
        "      return (_fn == (PFN_vkVoidFunction)vk_entrypoint_stub) ? NULL : _fn; \\\n"
        "   }\n"
        "#else\n"
        "#define LOOKUP_VK_ENTRYPOINT(entrypoint) \\\n"
        "   if (strcmp(name, \"vk\" #entrypoint) == 0) \\\n"
        "      return (PFN_vkVoidFunction)entrypoints->entrypoint\n"
        "#endif\n",
        "src/vulkan/runtime/vk_instance.c: return NULL for vk_entrypoint_stub in vk_instance_get_proc_addr on ARM64EC",
    )

    # =========================================================================
    # 13. src/vulkan/runtime/vk_drm_syncobj.c:
    #     Report VK_ERROR_DEVICE_LOST instead of VK_ERROR_UNKNOWN when WDDM KMD
    #     escape fails with EIO/ENODEV/EBADF during adapter stop/restart (TDR or
    #     Disable-PnpDevice), matching Vulkan device-loss semantics so DXVK and
    #     native Vulkan apps recover cleanly without hitting non-DEVICE_LOST hangs.
    # =========================================================================
    vk_syncobj_c = root / "src/vulkan/runtime/vk_drm_syncobj.c"
    replace_once(
        vk_syncobj_c,
        "   int err = device->sync->query(device->sync, &sobj->syncobj, value, 1, 0);\n"
        "   if (err) {\n"
        "      return vk_errorf(device, VK_ERROR_UNKNOWN,\n"
        "                       \"DRM_IOCTL_SYNCOBJ_QUERY failed: %m\");\n"
        "   }\n",
        "   int err = device->sync->query(device->sync, &sobj->syncobj, value, 1, 0);\n"
        "   if (err) {\n"
        "      VkResult vr = (errno == EIO || errno == ENODEV || errno == EBADF)\n"
        "         ? VK_ERROR_DEVICE_LOST : VK_ERROR_UNKNOWN;\n"
        "      return vk_errorf(device, vr,\n"
        "                       \"DRM_IOCTL_SYNCOBJ_QUERY failed: %m\");\n"
        "   }\n",
        "src/vulkan/runtime/vk_drm_syncobj.c: map EIO/ENODEV/EBADF to VK_ERROR_DEVICE_LOST on SYNCOBJ_QUERY",
    )
    replace_once(
        vk_syncobj_c,
        "   if (err && errno == ETIME) {\n"
        "      return VK_TIMEOUT;\n"
        "   } else if (err) {\n"
        "      return vk_errorf(device, VK_ERROR_UNKNOWN,\n"
        "                       \"DRM_IOCTL_SYNCOBJ_WAIT failed: %m\");\n"
        "   }\n",
        "   if (err && errno == ETIME) {\n"
        "      return VK_TIMEOUT;\n"
        "   } else if (err) {\n"
        "      VkResult vr = (errno == EIO || errno == ENODEV || errno == EBADF)\n"
        "         ? VK_ERROR_DEVICE_LOST : VK_ERROR_UNKNOWN;\n"
        "      return vk_errorf(device, vr,\n"
        "                       \"DRM_IOCTL_SYNCOBJ_WAIT failed: %m\");\n"
        "   }\n",
        "src/vulkan/runtime/vk_drm_syncobj.c: map EIO/ENODEV/EBADF to VK_ERROR_DEVICE_LOST on SYNCOBJ_WAIT",
    )

    # =========================================================================
    # 14. Native Vulkan P010 (VK_FORMAT_G10X6_B10X6R10X6_2PLANE_420_UNORM_3PACK16)
    #     for 10-bit HDR HEVC Main10 / VP9 Profile 2 hardware video decode &
    #     DXVK D3D11 VideoProcessor (DXGI_FORMAT_P010).
    #     Adreno 6xx/7xx already exposes linear FMT6_P010 for Gallium P010
    #     (PIPE_FORMAT_X6R10_X6G10X6B10_420_UNORM); wire the Vulkan alias
    #     PIPE_FORMAT_X6G10_X6B10X6R10_420_UNORM with R16_UNORM / R16G16_UNORM
    #     plane formats and forced linear layout (non-UBWC).
    # =========================================================================
    replace_once(
        root / "src/freedreno/fdl/fd6_format_table.c",
        "   _T_(X6R10_X6G10X6B10_420_UNORM, P010, WZYX), /* Gallium P010 */\n",
        "   _T_(X6R10_X6G10X6B10_420_UNORM, P010, WZYX), /* Gallium P010 */\n"
        "   _T_(X6G10_X6B10X6R10_420_UNORM, P010, WZYX), /* Vulkan P010 */\n",
        "src/freedreno/fdl/fd6_format_table.c: expose FMT6_P010 for Vulkan P010",
    )
    replace_once(
        root / "src/freedreno/fdl/fd6_view.cc",
        "   case PIPE_FORMAT_G8_B8R8_420_UNORM:\n"
        "   case PIPE_FORMAT_G8_B8_R8_420_UNORM:\n",
        "   case PIPE_FORMAT_G8_B8R8_420_UNORM:\n"
        "   case PIPE_FORMAT_G8_B8_R8_420_UNORM:\n"
        "   case PIPE_FORMAT_X6G10_X6B10X6R10_420_UNORM:\n",
        "src/freedreno/fdl/fd6_view.cc: YCbCr component swizzle for Vulkan P010",
    )
    replace_once(
        root / "src/freedreno/vulkan/tu_image.cc",
        "   case VK_FORMAT_G8_B8R8_2PLANE_420_UNORM:\n"
        "      /* The 0'th plane of this format has a different UBWC compression */\n"
        "      return !plane ? PIPE_FORMAT_Y8_UNORM : PIPE_FORMAT_R8G8_UNORM;\n",
        "   case VK_FORMAT_G8_B8R8_2PLANE_420_UNORM:\n"
        "      /* The 0'th plane of this format has a different UBWC compression */\n"
        "      return !plane ? PIPE_FORMAT_Y8_UNORM : PIPE_FORMAT_R8G8_UNORM;\n"
        "\n"
        "   case VK_FORMAT_G10X6_B10X6R10X6_2PLANE_420_UNORM_3PACK16:\n"
        "      /* Linear 16-bit per component Y + interleaved UV (DXGI_FORMAT_P010) */\n"
        "      return !plane ? PIPE_FORMAT_R16_UNORM : PIPE_FORMAT_R16G16_UNORM;\n",
        "src/freedreno/vulkan/tu_image.cc: P010 plane formats (R16_UNORM / R16G16_UNORM)",
    )
    replace_once(
        root / "src/freedreno/vulkan/tu_image.cc",
        "   if (format == VK_FORMAT_G8_B8_R8_3PLANE_420_UNORM ||\n"
        "       format == VK_FORMAT_G8B8G8R8_422_UNORM ||\n"
        "       format == VK_FORMAT_B8G8R8G8_422_UNORM)\n"
        "      return false;\n",
        "   if (format == VK_FORMAT_G8_B8_R8_3PLANE_420_UNORM ||\n"
        "       format == VK_FORMAT_G10X6_B10X6R10X6_2PLANE_420_UNORM_3PACK16 ||\n"
        "       format == VK_FORMAT_G8B8G8R8_422_UNORM ||\n"
        "       format == VK_FORMAT_B8G8R8G8_422_UNORM)\n"
        "      return false;\n",
        "src/freedreno/vulkan/tu_image.cc: force linear non-UBWC layout for FMT6_P010",
    )
    replace_once(
        root / "src/freedreno/vulkan/tu_formats.cc",
        "   if (!tiling_possible(vk_format) &&\n"
        "       /* We don't actually support tiling for this format, but we need to\n"
        "        * fake it as it's required by VK_KHR_sampler_ycbcr_conversion.\n"
        "        */\n"
        "       vk_format != VK_FORMAT_G8_B8_R8_3PLANE_420_UNORM) {\n"
        "      optimal = 0;\n"
        "   }\n",
        "   if (!tiling_possible(vk_format) &&\n"
        "       /* We don't actually support tiling for these formats, but we need to\n"
        "        * fake optimalTilingFeatures (backed by force_linear_tile) as\n"
        "        * required by VK_KHR_sampler_ycbcr_conversion and DXVK P010.\n"
        "        */\n"
        "       vk_format != VK_FORMAT_G8_B8_R8_3PLANE_420_UNORM &&\n"
        "       vk_format != VK_FORMAT_G10X6_B10X6R10X6_2PLANE_420_UNORM_3PACK16) {\n"
        "      optimal = 0;\n"
        "   }\n",
        "src/freedreno/vulkan/tu_formats.cc: advertise optimalTilingFeatures for linear-backed P010",
    )

    # =========================================================================
    # 14. Win32 VS_VERSION_INFO (27.0.0.0) for adreno740_ogl.dll & vulkan_freedreno.dll
    #     Fixes GetFileVersionInfoSizeW() probes (e.g. Minecraft Sodium D3DKMT OpenGL ICD
    #     version check) cleanly without requiring a Meson cross-file windres entry.
    # =========================================================================
    wgl_rc = root / "src/gallium/targets/wgl/adreno740_ogl.rc"
    wgl_rc_content = (
        "1 VERSIONINFO\n"
        "FILEVERSION     27,0,0,0\n"
        "PRODUCTVERSION  27,0,0,0\n"
        "FILEFLAGSMASK   0x3fL\n"
        "FILEFLAGS       0x0L\n"
        "FILEOS          0x40004L\n"
        "FILETYPE        0x2L\n"
        "FILESUBTYPE     0x0L\n"
        "BEGIN\n"
        "    BLOCK \"StringFileInfo\"\n"
        "    BEGIN\n"
        "        BLOCK \"040904B0\"\n"
        "        BEGIN\n"
        "            VALUE \"CompanyName\",      \"SharkyWoA / Mesa\\0\"\n"
        "            VALUE \"FileDescription\",  \"Adreno 740 OpenGL 4.6 Zink ICD (Mesa 27.0)\\0\"\n"
        "            VALUE \"FileVersion\",      \"27.0.0.0\\0\"\n"
        f'            VALUE "InternalName",     "{args.zink_name}.dll\\0"\n'
        f'            VALUE "OriginalFilename", "{args.zink_name}.dll\\0"\n'
        "            VALUE \"ProductName\",      \"Mesa 27.0 Zink OpenGL ICD\\0\"\n"
        "            VALUE \"ProductVersion\",   \"27.0.0.0\\0\"\n"
        "        END\n"
        "    END\n"
        "    BLOCK \"VarFileInfo\"\n"
        "    BEGIN\n"
        "        VALUE \"Translation\", 0x0409, 1200\n"
        "    END\n"
        "END\n"
    )
    if not wgl_rc.is_file() or wgl_rc.read_text(encoding="utf-8") != wgl_rc_content:
        wgl_rc.write_text(wgl_rc_content, encoding="utf-8")
        print("[OK] src/gallium/targets/wgl/adreno740_ogl.rc: write Win32 VS_VERSION_INFO (27.0.0.0)")
    else:
        print("[already] src/gallium/targets/wgl/adreno740_ogl.rc")

    replace_once(
        root / "src/gallium/targets/wgl/meson.build",
        "gallium_wgl_name = get_option('gallium-wgl-dll-name')\n"
        "libgallium_wgl = shared_library(\n"
        "  gallium_wgl_name,\n"
        "  ['wgl.c'],\n",
        "gallium_wgl_name = get_option('gallium-wgl-dll-name')\n"
        "wgl_sources = ['wgl.c']\n"
        "_wgl_windres = find_program('aarch64-w64-mingw32-windres', 'i686-w64-mingw32-windres', 'llvm-windres', 'windres', required : false)\n"
        "if _wgl_windres.found()\n"
        "  wgl_sources += custom_target(\n"
        "    'adreno740_ogl.res',\n"
        "    input : 'adreno740_ogl.rc',\n"
        "    output : 'adreno740_ogl.res',\n"
        "    command : [_wgl_windres, '-O', 'res', '-i', '@INPUT@', '-o', '@OUTPUT@'],\n"
        "  )\n"
        "endif\n"
        "libgallium_wgl = shared_library(\n"
        "  gallium_wgl_name,\n"
        "  wgl_sources,\n",
        "src/gallium/targets/wgl/meson.build: embed Win32 VS_VERSION_INFO into adreno740_ogl.dll",
    )

    vk_rc = root / "src/freedreno/vulkan/vulkan_freedreno.rc"
    vk_rc_content = (
        "1 VERSIONINFO\n"
        "FILEVERSION     27,0,0,0\n"
        "PRODUCTVERSION  27,0,0,0\n"
        "FILEFLAGSMASK   0x3fL\n"
        "FILEFLAGS       0x0L\n"
        "FILEOS          0x40004L\n"
        "FILETYPE        0x2L\n"
        "FILESUBTYPE     0x0L\n"
        "BEGIN\n"
        "    BLOCK \"StringFileInfo\"\n"
        "    BEGIN\n"
        "        BLOCK \"040904B0\"\n"
        "        BEGIN\n"
        "            VALUE \"CompanyName\",      \"SharkyWoA / Mesa\\0\"\n"
        "            VALUE \"FileDescription\",  \"Adreno 740 Vulkan 1.4 Turnip ICD (Mesa 27.0)\\0\"\n"
        "            VALUE \"FileVersion\",      \"27.0.0.0\\0\"\n"
        "            VALUE \"InternalName\",     \"vulkan_freedreno.dll\\0\"\n"
        "            VALUE \"OriginalFilename\", \"vulkan_freedreno.dll\\0\"\n"
        "            VALUE \"ProductName\",      \"Mesa 27.0 Turnip Vulkan ICD\\0\"\n"
        "            VALUE \"ProductVersion\",   \"27.0.0.0\\0\"\n"
        "        END\n"
        "    END\n"
        "    BLOCK \"VarFileInfo\"\n"
        "    BEGIN\n"
        "        VALUE \"Translation\", 0x0409, 1200\n"
        "    END\n"
        "END\n"
    )
    if not vk_rc.is_file() or vk_rc.read_text(encoding="utf-8") != vk_rc_content:
        vk_rc.write_text(vk_rc_content, encoding="utf-8")
        print("[OK] src/freedreno/vulkan/vulkan_freedreno.rc: write Win32 VS_VERSION_INFO (27.0.0.0)")
    else:
        print("[already] src/freedreno/vulkan/vulkan_freedreno.rc")

    # 13. Track G Zink OpenGL + Turnip WDDM correctness & pacing fixes (G01/G12/G17/GPL):
    # - G12: Do not advertise VK_EXT_map_memory_placed on FD_WDDM (WDDM mmap ignores requested VA).
    replace_once(
        tu_dev_cc,
        "      .EXT_map_memory_placed = true,\n",
        "#ifndef FD_WDDM\n"
        "      .EXT_map_memory_placed = true,\n"
        "#endif\n",
        "src/freedreno/vulkan/tu_device.cc: disable unimplemented VK_EXT_map_memory_placed on FD_WDDM (G12)",
    )
    replace_once(
        tu_dev_cc,
        "   /* VK_EXT_map_memory_placed */\n"
        "   features->memoryMapPlaced = true;\n"
        "   features->memoryMapRangePlaced = false;\n"
        "   features->memoryUnmapReserve = true;\n",
        "   /* VK_EXT_map_memory_placed */\n"
        "#ifndef FD_WDDM\n"
        "   features->memoryMapPlaced = true;\n"
        "   features->memoryMapRangePlaced = false;\n"
        "   features->memoryUnmapReserve = true;\n"
        "#else\n"
        "   features->memoryMapPlaced = false;\n"
        "   features->memoryMapRangePlaced = false;\n"
        "   features->memoryUnmapReserve = false;\n"
        "#endif\n",
        "src/freedreno/vulkan/tu_device.cc: disable memoryMapPlaced/memoryUnmapReserve features on FD_WDDM (G12)",
    )

    # - G17: Respect live VK_EXT_memory_budget heapBudget in Zink zink_query_memory_info().
    replace_once(
        zink_screen_c,
        "      for (unsigned i = 0; i < mem.memoryProperties.memoryHeapCount; i++) {\n"
        "         if (mem.memoryProperties.memoryHeaps[i].flags & VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT && !screen->is_cpu) {\n"
        "            /* VRAM */\n"
        "            info->total_device_memory += mem.memoryProperties.memoryHeaps[i].size / 1024;\n"
        "            info->avail_device_memory += (mem.memoryProperties.memoryHeaps[i].size - budget.heapUsage[i]) / 1024;\n"
        "         } else {\n"
        "            /* GART */\n"
        "            info->total_staging_memory += mem.memoryProperties.memoryHeaps[i].size / 1024;\n"
        "            info->avail_staging_memory += (mem.memoryProperties.memoryHeaps[i].size - budget.heapUsage[i]) / 1024;\n"
        "         }\n"
        "      }\n",
        "      for (unsigned i = 0; i < mem.memoryProperties.memoryHeapCount; i++) {\n"
        "         uint64_t heap_size = mem.memoryProperties.memoryHeaps[i].size;\n"
        "         uint64_t limit = MIN2(heap_size, budget.heapBudget[i]);\n"
        "         uint64_t avail = limit > budget.heapUsage[i] ? (limit - budget.heapUsage[i]) : 0;\n"
        "         if (mem.memoryProperties.memoryHeaps[i].flags & VK_MEMORY_PROPERTY_DEVICE_LOCAL_BIT && !screen->is_cpu) {\n"
        "            /* VRAM */\n"
        "            info->total_device_memory += heap_size / 1024;\n"
        "            info->avail_device_memory += avail / 1024;\n"
        "         } else {\n"
        "            /* GART */\n"
        "            info->total_staging_memory += heap_size / 1024;\n"
        "            info->avail_staging_memory += avail / 1024;\n"
        "         }\n"
        "      }\n",
        "src/gallium/drivers/zink/zink_screen.c: respect live heapBudget in zink_query_memory_info (G17)",
    )

    # - Zink GPL safety switch on Turnip Windows (matches DXVK RBBM_HANG_DETECT protection; reversible via A740_ZINK_GPL=1)
    replace_once(
        zink_screen_c,
        "   if (!screen->optimal_keys && zink_debug & ZINK_DEBUG_OPTIMAL_KEYS && !(zink_debug & ZINK_DEBUG_QUIET)) {\n",
        "#if DETECT_OS_WINDOWS\n"
        "   if (zink_driverid(screen) == VK_DRIVER_ID_MESA_TURNIP &&\n"
        "       !debug_get_bool_option(\"A740_ZINK_GPL\", false))\n"
        "      screen->info.have_EXT_graphics_pipeline_library = false;\n"
        "#endif\n"
        "   if (!screen->optimal_keys && zink_debug & ZINK_DEBUG_OPTIMAL_KEYS && !(zink_debug & ZINK_DEBUG_QUIET)) {\n",
        "src/gallium/drivers/zink/zink_screen.c: gate Turnip GPL off by default in Windows Zink (A740_ZINK_GPL=1 override)",
    )

    zink_kopper_c = root / "src/gallium/drivers/zink/zink_kopper.c"
    replace_once(
        zink_kopper_c,
        "   const bool infinite = timeout == UINT64_MAX;\n",
        """   const bool infinite = timeout == UINT64_MAX;

#if DETECT_OS_WINDOWS
   /* Turnip already queues DXGI presents. Keep the next blocking acquire
    * behind the previous SwapBuffers on Zink's flush queue. This fence
    * covers QueuePresentKHR handoff. The WSI worker still waits for the
    * producer and rotates DXGI. Wait before handling a resize or taking
    * swapchain->lock, which kopper_present also needs. */
   if (infinite && cdt->async && cdt->type == KOPPER_WIN32 &&
       zink_driverid(screen) == VK_DRIVER_ID_MESA_TURNIP &&
       (cdt->swapchain->scci.presentMode == VK_PRESENT_MODE_IMMEDIATE_KHR ||
        cdt->swapchain->scci.presentMode == VK_PRESENT_MODE_MAILBOX_KHR) &&
       !util_queue_fence_is_signalled(&cdt->swapchain->present_fence))
      util_queue_fence_wait(&cdt->swapchain->present_fence);
#endif
""",
        "Kopper: order Turnip Win32 blocking acquire after the preceding present handoff",
    )
    # Keep partial swapchains private and unwind every failed creation path.
    replace_once(
        zink_kopper_c,
        "       free(cswap);\n"
        "       *result = error;\n",
        "       util_queue_fence_destroy(&cswap->present_fence);\n"
        "       simple_mtx_destroy(&cswap->lock);\n"
        "       free(cswap);\n"
        "       *result = error;\n",
        "Kopper: unwind synchronization objects if vkCreateSwapchainKHR fails",
    )
    replace_once(
        zink_kopper_c,
        "         if (error != VK_SUCCESS)\n"
        "            return error;\n"
        "         res->obj->new_dt = false;\n",
        "         if (error != VK_SUCCESS) {\n"
        "            if (acquire)\n"
        "               VKSCR(DestroySemaphore)(screen->dev, acquire, NULL);\n"
        "            return error;\n"
        "         }\n"
        "         res->obj->new_dt = false;\n",
        "Kopper: destroy pending acquire semaphore on recreation failure",
    )
    replace_once(
        zink_kopper_c,
        "//moar cleanup\n"
        "out:\n"
        "   FREE(cdt);\n",
        "out:\n"
        "   destroy_swapchain(screen, cdt->swapchain);\n"
        "   if (cdt->surface)\n"
        "      VKSCR(DestroySurfaceKHR)(screen->instance, cdt->surface, NULL);\n"
        "   FREE(cdt);\n",
        "Kopper: release the surface on display target creation failure",
    )
    replace_once(
        zink_kopper_c,
        "   cdt->swapchain_serial++;\n"
        "\n"
        "   return kopper_GetSwapchainImages(screen, cdt->swapchain);\n",
        "   cdt->swapchain_serial++;\n"
        "\n"
        "   return VK_SUCCESS;\n",
        "Kopper: publish only a complete swapchain",
    )
    replace_once(
        zink_kopper_c,
        "   if (!cswap)\n"
        "      return error;\n"
        "   prune_old_swapchains(screen, cdt, false);\n",
        "   if (!cswap)\n"
        "      return error;\n"
        "   error = kopper_GetSwapchainImages(screen, cswap);\n"
        "   if (error != VK_SUCCESS) {\n"
        "      /* No image surface caches were initialized. The old chain is retired. */\n"
        "      cswap->num_images = 0;\n"
        "      destroy_swapchain(screen, cswap);\n"
        "      if (cdt->swapchain)\n"
        "         cdt->is_kill = true;\n"
        "      return error;\n"
        "   }\n"
        "   prune_old_swapchains(screen, cdt, false);\n",
        "Kopper: initialize images before publishing a replacement swapchain",
    )

    # - G01: Real WGL -> Kopper swap interval for 120Hz/144Hz Zink OpenGL (eliminates broken 1.75x Sleep throttle)
    replace_once(
        zink_kopper_c,
        "#if DETECT_OS_WINDOWS\n"
        "    // not hooked up yet so let's not sabotage benchmarks\n"
        "    cdt->present_mode = VK_PRESENT_MODE_IMMEDIATE_KHR;\n"
        "#else\n"
        "   assert(interval >= 0); /* TODO: VK_PRESENT_MODE_FIFO_RELAXED_KHR */\n"
        "   if (interval == 0) {\n"
        "      /* Many wayland EGL applications will set SwapInterval 0, and then\n"
        "       * use frame callbacks to do their own pacing. These applications\n"
        "       * don't want tearing artifacts.\n"
        "       *\n"
        "       * In Vulkan we enable tearing updates with the wayland tearing\n"
        "       * control protocol when in IMMEDIATE mode.\n"
        "       *\n"
        "       * Let's use MAILBOX on wayland to prevent breaking these applications.\n"
        "       */\n"
        "      if (cdt->present_modes & BITFIELD_BIT(VK_PRESENT_MODE_IMMEDIATE_KHR) &&\n"
        "          cdt->type != KOPPER_WAYLAND)\n"
        "         cdt->present_mode = VK_PRESENT_MODE_IMMEDIATE_KHR;\n"
        "      else\n"
        "         cdt->present_mode = VK_PRESENT_MODE_MAILBOX_KHR;\n"
        "   } else if (interval > 0) {\n"
        "      cdt->present_mode = VK_PRESENT_MODE_FIFO_KHR;\n"
        "   }\n"
        "   assert(cdt->present_modes & BITFIELD_BIT(cdt->present_mode));\n"
        "#endif\n",
        "   assert(interval >= 0); /* TODO: VK_PRESENT_MODE_FIFO_RELAXED_KHR */\n"
        "   if (interval == 0) {\n"
        "      if (cdt->present_modes & BITFIELD_BIT(VK_PRESENT_MODE_IMMEDIATE_KHR) &&\n"
        "          cdt->type != KOPPER_WAYLAND)\n"
        "         cdt->present_mode = VK_PRESENT_MODE_IMMEDIATE_KHR;\n"
        "      else if (cdt->present_modes & BITFIELD_BIT(VK_PRESENT_MODE_MAILBOX_KHR))\n"
        "         cdt->present_mode = VK_PRESENT_MODE_MAILBOX_KHR;\n"
        "      else\n"
        "         cdt->present_mode = VK_PRESENT_MODE_FIFO_KHR;\n"
        "   } else if (interval > 0) {\n"
        "      cdt->present_mode = VK_PRESENT_MODE_FIFO_KHR;\n"
        "   }\n"
        "   if (!(cdt->present_modes & BITFIELD_BIT(cdt->present_mode)))\n"
        "      cdt->present_mode = VK_PRESENT_MODE_FIFO_KHR;\n",
        "src/gallium/drivers/zink/zink_kopper.c: honor WGL swap interval on Windows (IMMEDIATE vs FIFO) (G01)",
    )
    replace_once(
        root / "src/gallium/drivers/zink/zink_kopper.h",
        "void\nzink_kopper_set_swap_interval(",
        """bool
zink_kopper_try_set_swap_interval(struct pipe_context *pctx, struct pipe_resource *pres, int interval);
void
zink_kopper_set_swap_interval(""",
        "Zink: expose whether Kopper applied the requested interval",
    )
    replace_once(
        zink_kopper_c,
        """void
zink_kopper_set_swap_interval(struct pipe_context *pctx, struct pipe_resource *pres, int interval)
{
   struct zink_resource *res = zink_resource(pres);
   struct zink_screen *screen = zink_screen(pctx->screen);
   assert(res->obj->dt);
   struct kopper_displaytarget *cdt = res->obj->dt;
   VkPresentModeKHR old_present_mode = cdt->present_mode;

   zink_tc_context_unwrap(pctx);
   zink_kopper_sync_idx(res);

   zink_kopper_set_present_mode_for_interval(cdt, interval);

   if (old_present_mode == cdt->present_mode)
      return;
   if (res->obj->dt_idx == UINT32_MAX) {
      /* only update swapchain when there is no current acquire to avoid flickering,
       * otherwise the update is deferred to the next present
       */
      VkResult ret = update_swapchain(screen, cdt, cdt->swapchain->scci.imageExtent.width, cdt->swapchain->scci.imageExtent.height);
      if (ret != VK_SUCCESS) {
         cdt->present_mode = old_present_mode;
         mesa_loge("zink: failed to set swap interval!");
      }
   }
}
""",
        """bool
zink_kopper_try_set_swap_interval(struct pipe_context *pctx, struct pipe_resource *pres, int interval)
{
   if (!pctx || !pres)
      return false;
   struct zink_resource *res = zink_resource(pres);
   struct zink_screen *screen = zink_screen(pctx->screen);
   if (!res || !res->obj || !res->obj->dt)
      return false;
   struct kopper_displaytarget *cdt = res->obj->dt;
   VkPresentModeKHR old_present_mode = cdt->present_mode;

   zink_tc_context_unwrap(pctx);
   zink_kopper_sync_idx(res);

   zink_kopper_set_present_mode_for_interval(cdt, interval);

   if (old_present_mode != cdt->present_mode &&
       res->obj->dt_idx == UINT32_MAX && cdt->swapchain) {
      /* only update swapchain when there is no current acquire to avoid flickering,
       * otherwise the update is deferred to the next present
       */
      VkResult ret = update_swapchain(screen, cdt, cdt->swapchain->scci.imageExtent.width, cdt->swapchain->scci.imageExtent.height);
      if (ret != VK_SUCCESS) {
         cdt->present_mode = old_present_mode;
         mesa_loge("zink: failed to set swap interval!");
         return false;
      }
   }
   /* A deferred mode change must reach the swapchain before WGL caches it. */
   return !cdt->is_kill && cdt->swapchain &&
          cdt->swapchain->scci.presentMode == cdt->present_mode;
}

void
zink_kopper_set_swap_interval(struct pipe_context *pctx, struct pipe_resource *pres, int interval)
{
   zink_kopper_try_set_swap_interval(pctx, pres, interval);
}
""",
        "Zink: preserve the void setter and report missing, deferred or failed updates to WGL",
    )

    stw_st_c = root / "src/gallium/frontends/wgl/stw_st.c"
    replace_once(
        stw_st_c,
        "static void\n"
        "stw_st_fill_private_loader_data(struct stw_st_framebuffer *stwfb, struct kopper_loader_info *out)\n"
        "{\n"
        "   VkWin32SurfaceCreateInfoKHR *win32 = (VkWin32SurfaceCreateInfoKHR *)&out->bos;\n"
        "   win32->sType = VK_STRUCTURE_TYPE_WIN32_SURFACE_CREATE_INFO_KHR;\n"
        "   win32->pNext = NULL;\n"
        "   win32->flags = 0;\n"
        "   win32->hinstance = GetModuleHandle(NULL);\n"
        "   win32->hwnd = stwfb->fb->hWnd;\n"
        "   out->has_alpha = true;\n"
        "}\n",
        "static void\n"
        "stw_st_fill_private_loader_data(struct stw_st_framebuffer *stwfb, struct kopper_loader_info *out)\n"
        "{\n"
        "   memset(out, 0, sizeof(*out));\n"
        "   VkWin32SurfaceCreateInfoKHR *win32 = (VkWin32SurfaceCreateInfoKHR *)&out->bos;\n"
        "   win32->sType = VK_STRUCTURE_TYPE_WIN32_SURFACE_CREATE_INFO_KHR;\n"
        "   win32->pNext = NULL;\n"
        "   win32->flags = 0;\n"
        "   win32->hinstance = GetModuleHandle(NULL);\n"
        "   win32->hwnd = stwfb->fb->hWnd;\n"
        "   out->has_alpha = true;\n"
        "   int interval = stwfb->fb->swap_interval >= 0 ? stwfb->fb->swap_interval : (stw_dev ? stw_dev->swap_interval : 1);\n"
        "   out->initial_swap_interval = interval > 0 ? 1 : 0;\n"
        "}\n",
        "src/gallium/frontends/wgl/stw_st.c: zero-init kopper_loader_info and pass initial_swap_interval (G01)",
    )

    replace_once(
        stw_st_c,
        "   if (stwfb->texture_width != width || stwfb->texture_height != height) {\n",
        "   if (stwfb->texture_width != width || stwfb->texture_height != height) {\n"
        "      stwfb->fb->kopper_interval_applied = false;\n",
        "WGL: invalidate the interval when resize discards color attachments",
    )
    replace_once(
        stw_st_c,
        "               stw_st_fill_private_loader_data(stwfb, &loader_info);\n",
        """               /* A fresh display target starts a new interval generation.
                * Front/back aliases and ordinary swap stamp bumps do not.
                */
               stwfb->fb->kopper_interval_applied = false;
               stw_st_fill_private_loader_data(stwfb, &loader_info);
""",
        "WGL: invalidate cached interval on Kopper drawable creation",
    )
    replace_once(
        root / "src/gallium/frontends/wgl/stw_device.c",
        """      /* clamp the value, just in case we get garbage */
      return CLAMP(devModes.dmDisplayFrequency, 30, 120);
""",
        """      /* Windows reports 0 or 1 for the hardware default. */
      DWORD hz = devModes.dmDisplayFrequency;
      return hz > 1 && hz <= INT32_MAX ? (int)hz : 60;
""",
        "WGL: preserve actual display frequency including 144 Hz",
    )
    replace_once(
        root / "src/gallium/frontends/wgl/stw_framebuffer.h",
        "   int64_t prev_swap_time;\n",
        """   bool kopper_interval_applied;
   int64_t swap_deadline_ns;
   int64_t swap_period_ns;
   HANDLE swap_timer;
""",
        "WGL: per-framebuffer pacing and Kopper interval state",
    )
    stw_fb_c = root / "src/gallium/frontends/wgl/stw_framebuffer.c"
    replace_once(
        stw_fb_c,
        "   stw_st_destroy_framebuffer_locked(fb->drawable);\n",
        """   if (fb->swap_timer && fb->swap_timer != INVALID_HANDLE_VALUE)
      CloseHandle(fb->swap_timer);
   stw_st_destroy_framebuffer_locked(fb->drawable);
""",
        "WGL: release the software pacing timer with its framebuffer",
    )
    replace_once(
        stw_fb_c,
        """/**
 * This is called just before issuing the buffer swap/present.
 * We query the current time and determine if we should sleep before
 * issuing the swap/present.
 * This is a bit of a hack and is certainly not very accurate but it
 * basically works.
 * This is for the WGL_ARB_swap_interval extension.
 */
static void
wait_swap_interval(struct stw_framebuffer *fb, int interval)
{
   /* Note: all time variables here are in units of microseconds */
   int64_t cur_time = os_time_get_nano() / 1000;

   if (fb->prev_swap_time != 0) {
      /* Compute time since previous swap */
      int64_t delta = cur_time - fb->prev_swap_time;
      int64_t min_swap_period =
         1.0e6 / stw_dev->refresh_rate * interval;

      /* If time since last swap is less than wait period, wait.
       * Note that it's possible for the delta to be negative because of
       * rollover.  See https://bugs.freedesktop.org/show_bug.cgi?id=102241
       */
      if ((delta >= 0) && (delta < min_swap_period)) {
         float fudge = 1.75f;  /* emperical fudge factor */
         int64_t wait = (min_swap_period - delta) * fudge;
         os_time_sleep(wait);
      }
   }

   fb->prev_swap_time = cur_time;
}
""",
        """#ifndef CREATE_WAITABLE_TIMER_HIGH_RESOLUTION
#define CREATE_WAITABLE_TIMER_HIGH_RESOLUTION 0x00000002
#endif

/* Software pacing only. Keep the phase across short scheduling delays,
 * but start a fresh period after a missed frame or an interval change.
 */
static void
wait_swap_interval(struct stw_framebuffer *fb, int interval)
{
   const int hz = stw_dev->refresh_rate;
   const int64_t period = (INT64_C(1000000000) * interval + hz / 2) / hz;
   int64_t now = os_time_get_nano();
   int64_t deadline = fb->swap_deadline_ns;
   if (fb->swap_period_ns != period || deadline - now > period)
      deadline = now;

   if (deadline > now) {
      /* Sleep() alone can round a 144 Hz frame up to a full system tick. */
      if (!fb->swap_timer) {
         fb->swap_timer = CreateWaitableTimerExW(NULL, NULL, CREATE_WAITABLE_TIMER_HIGH_RESOLUTION,
                                                TIMER_MODIFY_STATE | SYNCHRONIZE);
         if (!fb->swap_timer)
            fb->swap_timer = INVALID_HANDLE_VALUE;
      }
      now = os_time_get_nano();
      if (deadline > now) {
         LARGE_INTEGER due;
         due.QuadPart = -((deadline - now + 99) / 100);
         if (fb->swap_timer == INVALID_HANDLE_VALUE ||
             !SetWaitableTimer(fb->swap_timer, &due, 0, NULL, NULL, FALSE) ||
             WaitForSingleObject(fb->swap_timer, INFINITE) != WAIT_OBJECT_0)
            os_time_nanosleep_until(deadline);
         now = os_time_get_nano();
      }
   }
   fb->swap_period_ns = period;
   fb->swap_deadline_ns = (now - deadline >= period ? now : deadline) + period;
}
""",
        "WGL: pace software swaps against monotonic nanosecond deadlines",
    )
    replace_once(
        stw_fb_c,
        """   if (interval != 0 && !fb->winsys_framebuffer) {
      wait_swap_interval(fb, interval);
   }
""",
        """   if (interval > 0 && !fb->winsys_framebuffer && !stw_dev->zink) {
      wait_swap_interval(fb, interval);
   } else {
      fb->swap_period_ns = 0;
   }
""",
        "WGL: bypass software pacing for interval zero, winsys presentation and Zink",
    )

    stw_si_c = root / "src/gallium/frontends/wgl/stw_ext_swapinterval.c"
    replace_once(
        stw_si_c,
        "#include <windows.h>\n"
        "\n"
        "#define WGL_WGLEXT_PROTOTYPES\n"
        "\n"
        "#include <GL/gl.h>\n"
        "#include <GL/wglext.h>\n"
        "#include \"util/u_debug.h\"\n"
        "#include \"stw_device.h\"\n"
        "\n"
        "\n"
        "/**\n"
        " * Note that our implementation of swap intervals is a bit of a hack.\n"
        " * We implement it based on querying the time and Sleep()'ing.  We don't\n"
        " * sync to the vblank.\n"
        " */\n"
        "WINGDIAPI BOOL APIENTRY\n"
        "wglSwapIntervalEXT(int interval)\n"
        "{\n"
        "   if (interval < 0) {\n"
        "      SetLastError(ERROR_INVALID_DATA);\n"
        "      return false;\n"
        "   }\n"
        "   if (stw_dev && !os_get_option(\"WGL_SWAP_INTERVAL\")) {\n"
        "      stw_dev->swap_interval = interval;\n"
        "   }\n"
        "   return true;\n"
        "}\n"
        "\n"
        "\n"
        "WINGDIAPI int APIENTRY\n"
        "wglGetSwapIntervalEXT(void)\n"
        "{\n"
        "   return stw_dev ? stw_dev->swap_interval : 0;\n"
        "}\n",
        "#include \"state_tracker/st_context.h\"\n"
        "#include \"main/glthread.h\"\n"
        "\n"
        "#include <windows.h>\n"
        "\n"
        "#define WGL_WGLEXT_PROTOTYPES\n"
        "\n"
        "#include <GL/gl.h>\n"
        "#include <GL/wglext.h>\n"
        "#include \"util/u_debug.h\"\n"
        "#include \"stw_device.h\"\n"
        "#include \"stw_context.h\"\n"
        "#include \"stw_framebuffer.h\"\n"
        "#include \"stw_st.h\"\n"
        "#ifdef GALLIUM_ZINK\n"
        "extern bool zink_kopper_try_set_swap_interval(struct pipe_context *pctx, struct pipe_resource *pres, int interval);\n"
        "#endif\n"
        "\n"
        "WINGDIAPI BOOL APIENTRY\n"
        "wglSwapIntervalEXT(int interval)\n"
        "{\n"
        "   struct stw_context *ctx = stw_dev ? stw_current_context() : NULL;\n"
        "   if (!ctx || !ctx->current_framebuffer) {\n"
        "      SetLastError(ERROR_DC_NOT_FOUND);\n"
        "      return FALSE;\n"
        "   }\n"
        "   if (interval < 0) {\n"
        "      SetLastError(ERROR_INVALID_DATA);\n"
        "      return false;\n"
        "   }\n"
        "   if (!os_get_option(\"WGL_SWAP_INTERVAL\")) {\n"
        "      int eff = (stw_dev->zink && interval > 1) ? 1 : interval;\n"
        "      struct stw_framebuffer *fb = ctx->current_framebuffer;\n"
        """#ifdef GALLIUM_ZINK
      if (stw_dev->zink) {
         stw_framebuffer_lock(fb);
         if (fb->swap_interval == eff && fb->kopper_interval_applied &&
             fb->drawable && !fb->must_resize) {
            stw_framebuffer_unlock(fb);
            return TRUE;
         }
         fb->swap_interval = eff;
         fb->kopper_interval_applied = false;
         stw_framebuffer_unlock(fb);

         if (fb->drawable && ctx->st && ctx->st->pipe) {
            /* The GL worker may itself need the framebuffer lock. */
            _mesa_glthread_finish(ctx->st->ctx);
            stw_framebuffer_lock(fb);
            struct pipe_resource *ptex =
               stw_get_framebuffer_resource(fb->drawable, ST_ATTACHMENT_BACK_LEFT);
            if (!ptex)
               ptex = stw_get_framebuffer_resource(fb->drawable, ST_ATTACHMENT_FRONT_LEFT);
            if (ptex && fb->swap_interval == eff)
               fb->kopper_interval_applied =
                  zink_kopper_try_set_swap_interval(ctx->st->pipe, ptex, eff);
            stw_framebuffer_unlock(fb);
         }
         return TRUE;
      }
#endif
      fb->swap_interval = eff;
"""
        "   }\n"
        "   return true;\n"
        "}\n"
        "\n"
        "\n"
        "WINGDIAPI int APIENTRY\n"
        "wglGetSwapIntervalEXT(void)\n"
        "{\n"
        "   struct stw_context *ctx = stw_current_context();\n"
        "   if (ctx && ctx->current_framebuffer && ctx->current_framebuffer->swap_interval >= 0)\n"
        "      return ctx->current_framebuffer->swap_interval;\n"
        "   return stw_dev ? stw_dev->swap_interval : 0;\n"
        "}\n",
        "src/gallium/frontends/wgl/stw_ext_swapinterval.c: wire wglSwapIntervalEXT directly to Kopper swapchain (G01)",
    )

    print(
        "\nALL Mesa 27.0.0-devel (3b45ed48) Adreno 740 Turnip Vulkan 1.4 + Zink OpenGL 4.6 "
        "(WDDM MSM + Zero-Copy DXGI/GDI WSI + Hybrid PRR Sparse + Win32 ExtMem + "
        "Sliced 3D Views + D3D12 Fixes + ARM64X + Isolated Win32 Shader Caches) patches applied cleanly!"
    )


if __name__ == "__main__":
    main()
