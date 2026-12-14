# Adreno740-UMD-Mesa

[English](README.md) | 中文

> [!CAUTION]
> **分发声明：请勿将本项目及其发布文件发布或转载至酷安，严禁使用任何中国的网盘进行分发。**

高通 Adreno 740 的 Mesa 27.0 Turnip Vulkan 1.4 ICD、Zink 与原生 Freedreno OpenGL WGL ICD 及 WDDM 传输层（支持 `ARM64X` 与 32 位 `x86` WOW64）。

## 主要产物

- `vulkan_freedreno.dll` / `vulkan_freedreno_x86.dll`：Turnip Vulkan 1.4 ICD
- `adreno740_ogl.dll` / `adreno740_ogl_x86.dll`：OpenGL ICD 分发器（支持 Zink 与原生 Freedreno）

作为子模块集成于 [SharkyWoA-sheng](https://github.com/SharkyWoA/SharkyWoA-sheng)。

## 许可证

本项目采用 **GNU Affero General Public License v3.0 或更高版本（`AGPL-3.0-or-later`）** 开源，详见 [LICENSE](LICENSE)。

基于上游 Mesa 3D（MIT 许可证，详见 [license.rst](license.rst)）。
