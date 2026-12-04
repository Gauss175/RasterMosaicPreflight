# 第三方来源与许可说明（THIRD_PARTY）

本文档说明本项目在**代码、思路、图标、测试数据**四个方面的来源情况。
结论先说：**本项目的全部代码为原创编写，未复制、粘贴或改编任何第三方项目的源代码。**

- 核查日期：2026-12-04
- 对应版本：1.0.0

---

## 一、结论摘要

| 方面 | 结论 | 依据 |
| --- | --- | --- |
| 源代码 | **原创**，无第三方代码片段 | 全量 import 扫描 + 关键词扫描，无 `Copyright`/`based on`/`adapted from` 等标记；无 Plugin Builder 等模板骨架痕迹 |
| 实现思路 | 部分概念源自公开的 GIS 通用知识与需求文档 | 见第三节 |
| 图标 | **原创**，程序化绘制 | `tools/make_icon.py` 用 QPainter 绘制，非引用外部图片 |
| 测试数据 | **原创**，程序生成 | `tools/create_sample_data.py` 用 GDAL 生成合成 GeoTIFF |
| 第三方库 | 仅使用运行时依赖，**不打包、不修改** | 见第二节 |

---

## 二、运行时依赖（非本项目代码）

本项目**不包含也不分发**下列软件，仅在运行时导入。它们由用户在安装 QGIS 时一并获得，因此不构成本项目需要随附许可证的"第三方代码"。

| 依赖 | 提供方 | 许可证 | 使用方式 |
| --- | --- | --- | --- |
| QGIS / PyQGIS | QGIS 项目 | GPL-2.0-or-later | `qgis.core`、`qgis.PyQt` |
| Qt 5 / PyQt5 | Qt 项目 / Riverbank | LGPL-3.0 / GPL-3.0（Riverbank 双许可） | 通过 `qgis.PyQt` 间接使用 |
| GDAL / OGR | OSGeo | MIT/X11 风格 | `from osgeo import gdal, osr` |
| Python 标准库 | Python 基金会 | PSF License | `csv`、`io`、`os`、`math`、`datetime` |

**说明**：由于本插件在运行时导入 PyQGIS，而 QGIS 以 GPL-2.0-or-later 分发，本项目采用同一许可证（见第四节），这是分发 QGIS 衍生作品时最清晰的做法，也避免了许可证兼容性问题。

Python 标准库的完整 import 清单（可复现核查）：

```
os, csv, io, math, datetime
osgeo.gdal, osgeo.osr
qgis.core (QgsMapLayer, QgsProject, QgsSettings, Qgis)
qgis.PyQt.QtCore / QtGui / QtWidgets / uic
```

---

## 三、思路与概念来源

以下**概念**来自公开的 GIS 通用知识或需求文档，属于思想层面的借鉴，不涉及代码复制：

| 概念 | 来源 | 本项目如何使用 |
| --- | --- | --- |
| 栅格网格对齐判定（原点差除以像元大小是否为整数） | GIS 领域通用做法，需求文档第 3.1 节亦给出该提示 | `raster_checker.py` 中 `_check_grid()` 自行实现，含浮点容差处理 |
| 用 GeoTransform 反推范围与原点 | GDAL 文档描述的 `GetGeoTransform()` 语义 | 自行封装 `extent_from_geotransform()`，用四角法兼容旋转栅格 |
| CRS 等价性判断 | PROJ/GDAL 的 `IsSame()` 语义 | 改用"先比 authid，再比 PROJ4 规范式"的两级策略（见设计说明） |
| CSV 公式注入防护 | 公开的 CSV 安全实践（OWASP 等） | 自行实现 `sanitize_cell()`，对 `= + - @ \t \r` 开头单元格前置单引号 |
| Qt Designer `.ui` + `uic.loadUi()` 的界面加载方式 | Qt 官方文档与 QGIS 插件开发惯例 | 自行编写 `.ui` 与加载逻辑 |

**关于 QGIS 插件骨架**：本项目未使用 Plugin Builder 或任何插件模板生成。`__init__.py` 的 `classFactory`、`initGui`/`unload` 结构是 QGIS 插件 API 的**必需接口约定**（任何 QGIS 插件都必须这样写），属于 API 用法而非他人代码。经扫描确认，项目中不存在 Plugin Builder 生成的 `doAlgorithm`/`processAlgorithm`/`resources_rc` 等模板特征。

---

## 四、许可证选择说明

本项目采用 **GPL-2.0-or-later**（GNU General Public License v2.0 或更高版本）。

选择理由：

1. **与 QGIS 一致**：QGIS 以 GPL-2.0-or-later 分发，本插件运行时导入 PyQGIS 并与之链接，采用同一许可证可避免许可证冲突。
2. **符合 QGIS 插件仓库要求**：提交到官方 QGIS Plugin Repository 的插件应使用与 QGIS 兼容的许可证。
3. **"or later" 的灵活性**：允许下游按 GPL-3.0 使用，兼容更多项目。

许可证全文见仓库根目录 [LICENSE](LICENSE)（GPL-2.0 官方原文，未做任何修改）。

---

## 五、可供核查的方法

如果对"是否借用他人代码"存疑，可用以下命令自行复核：

```bash
# 1. 扫描所有版权/来源声明
grep -rniE "copyright|license|author|based on|adapted|copied|credit" --include=*.py RasterMosaicPreflight/

# 2. 列出全部 import，确认无未知第三方包
grep -rhE "^\s*(import|from)\s+" --include=*.py RasterMosaicPreflight/ | sort -u

# 3. 确认无 Plugin Builder 等模板特征
grep -rniE "doAlgorithm|processAlgorithm|QgsProcessing|resources_rc" --include=*.py RasterMosaicPreflight/

# 4. 确认无网络请求与危险调用
grep -rniE "requests\.|urllib|socket|os\.system|subprocess|eval\(|exec\(" --include=*.py RasterMosaicPreflight/
```

当前仓库状态下的预期输出：

- 第 1 条：只匹配到本项目自己添加的 GPL 版权头（`Copyright (C) 2026 BinBin`、`gnu.org/licenses` 链接），以及 `raster_reader.py` 里的 `srs.GetAuthorityName()`——后者是 GDAL/OGR 的 API 方法名，与「作者」无关，属关键词误命中。
- 第 3、4 条：无任何输出。

---

## 六、声明

本项目作者（BinBin）声明：

- 项目全部源代码由作者原创编写
- 未复制、未改编任何第三方项目的源代码
- 未使用任何来源不明或授权不清的代码片段
- 如后续贡献者提交的内容涉及第三方代码，应在 PR 中明确标注来源与许可证，并在本文件补充记录

若发现本项目存在未标注的第三方内容，请通过 Issue 指出，作者将及时更正或在文件中补充署名。
