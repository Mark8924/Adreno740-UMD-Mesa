#!/usr/bin/env python3
"""Exercise the applied WDDM Z32 allocation, copy and LRZ paths on the host."""
import argparse
import os
import re
from pathlib import Path
import subprocess
import tempfile


def section(text, first, after):
    start = text.index(first)
    return text[start:text.index(after, start)]


def source(mesa):
    fd = mesa / "src/gallium/drivers/freedreno"
    resource = (fd / "freedreno_resource.c").read_text()
    header = (fd / "freedreno_resource.h").read_text()
    layout = (fd / "a6xx/fd6_resource.cc").read_text()
    blit = (fd / "a6xx/fd6_blitter.cc").read_text()
    copy = (fd / "freedreno_blitter.c").read_text()
    draw = (fd / "a6xx/fd6_draw.cc").read_text()
    emit = (fd / "a6xx/fd6_emit.cc").read_text()
    gmem = (fd / "a6xx/fd6_gmem.cc").read_text()
    shim = (mesa / "src/freedreno/drm/wddm/fd_wddm_compat.h").read_text()
    assert 'fd_z32_ubwc, "A740_FD_Z32_UBWC", true' in layout
    assert 'fd_z32_lrz, "A740_FD_Z32_LRZ", true' in layout
    assert "pscreen->resource_create = fd_wddm_resource_create;" in resource
    assert "if (ubwc && !can_do_ubwc(prsc))" in layout
    assert "a740_plain_z32" not in layout[layout.index("layout_resource_for_handle("):]
    transfer = section(resource, "\nfd_resource_transfer_map(", "\n}")
    assert transfer.index("if (ret) {") < transfer.index("fd_invalidate_z32_lrz")
    assert "fd_invalidate_z32_lrz" in (fd / "freedreno_batch.c").read_text()
    assert "surface_written(batch, img->resource)" in (fd / "freedreno_draw.c").read_text()
    assert "GRAS_LRZ_DEPTH_CLEAR(CHIP, subpass->clear_depth)" in gmem
    assert "i * zsbuf->lrz_layout.lrz_buffer_size" in blit
    assert "zsbuf->lrz_direction = FD_LRZ_UNKNOWN" in draw
    assert "fd6_ctx->last.lrz.enable && fd_wddm_trace_enabled()" in draw
    case = section(blit[blit.index("handle_zs_blit("):], "   case PIPE_FORMAT_Z32_UNORM:", "   case PIPE_FORMAT_Z24X8_UNORM:")
    hooks = []
    for start in ("\nfd_blit(", "\nfd_resource_copy_region("):
        body = section(copy, start, "\n}")
        assert body.index("fd_invalidate_z32_lrz") < body.index("ctx->blit")
        hooks.append(section(body, "   fd_invalidate_z32_lrz(", "#endif"))
    formats = section(layout, "static bool\nok_ubwc_format(", "static bool\nis_z24s8(")
    # The mock format table maps plain and combined Z32 exactly like FDL.
    names = sorted(set(re.findall(r"\bFMT6_\w+", formats)) | {"FMT6_32_FLOAT", "FMT6_32_UINT", "FMT6_16_UNORM"})
    parts = {
        "formats": "enum { " + ", ".join(names) + " };",
        "ubwc": formats,
        "events": section(shim, "enum fd_wddm_event {", "void fd_wddm_count("),
        "invalidate": section(header, "#define FD_RESOURCE_PLAIN_Z32", "bool fd_stream_snapshots_enabled"),
        "z32": section(header, "static inline bool\nis_z32(", "\n}") + "\n}",
        "layout": section(layout, "#ifdef FD_WDDM\nDEBUG_GET_ONCE_BOOL_OPTION(fd_z32", "static bool\nlayout_resource_for_handle"),
        "map": section(transfer, "      if (usage & PIPE_MAP_WRITE)", "#endif"),
        "fc": section(gmem, "template <chip CHIP>\nstatic inline bool\nlrzfc_enabled", "\n}") + "\n}",
        "create": section(resource, "static struct pipe_resource *\nfd_wddm_resource_create(", "#endif"),
        "validate": section(layout, "enum fd6_format_status\nfd6_check_valid_format(", "\n}") + "\n}",
        "depth_copy": case, "blit_hook": hooks[0], "region_hook": hooks[1],
        "clear": section(draw, "static bool\ndo_lrz_clear(", "static bool\nfd6_clear("),
        "direction": section(emit, "   if (zsa->base.depth_enabled && (rsc->lrz_direction", "   if (zsa->invalidate_lrz"),
        "lock": section(emit, "   if (zsa->base.depth_writemask &&", "   return lrz;"),
    }
    code = Path(__file__).with_name("fd740_z32.cpp").read_text()
    for key, value in parts.items():
        marker = "// " + key + "\n"
        assert code.count(marker) == 1
        code = code.replace(marker, value + "\n")
    return code


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mesa", type=Path)
    code = source(parser.parse_args().mesa)
    with tempfile.TemporaryDirectory() as tmp:
        exe = Path(tmp) / "z32"
        subprocess.run([os.environ.get("CXX", "c++"), "-std=c++20", "-O1", "-Wall",
                        "-Wextra", "-Werror", "-fsanitize=address,undefined",
                        "-fno-sanitize-recover=all", "-x", "c++", "-", "-o", exe],
                       input=code, text=True, check=True)
        subprocess.run([exe], check=True)


if __name__ == "__main__":
    main()
