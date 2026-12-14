# Adreno740-UMD-Mesa

English | [中文](README.zh-CN.md)

> [!CAUTION]
> **分发声明：请勿将本项目及其发布文件发布或转载至酷安，严禁使用任何中国的网盘进行分发。**

Mesa 27.0 Turnip Vulkan 1.4 ICD, Zink and native Freedreno OpenGL WGL ICDs, and the WDDM transport overlay (`ARM64X` and `x86` WOW64) for Qualcomm Adreno 740.

## Outputs

- `vulkan_freedreno.dll` / `vulkan_freedreno_x86.dll` — Turnip Vulkan 1.4 ICD
- `adreno740_ogl.dll` / `adreno740_ogl_x86.dll` — OpenGL ICD dispatcher (Zink and native Freedreno)

Built as part of [SharkyWoA-sheng](https://github.com/SharkyWoA/SharkyWoA-sheng).

## License

Licensed under the **GNU Affero General Public License v3.0 or later (`AGPL-3.0-or-later`)**. See [LICENSE](LICENSE).

Built on upstream Mesa 3D (MIT License; see [license.rst](license.rst)).
