# RasterMosaicPreflight 栅格拼接前检查

> 在多幅栅格影像执行拼接（Mosaic）之前，批量读取它们的关键属性，按固定规则判断是否具备**直接拼接**的条件，并把"能不能拼""哪里不一致""为什么判成这样"以表格和 CSV 报告的形式交给你。

这是一个 QGIS 插件。它是**前置体检工具**，不是拼接工具，也不是数据修复工具——**只读检查，绝不修改原始栅格**。

![检查结果界面](docs/images/02_检查结果.png)

---

## 功能范围（v1.2.0，对应 F01—F10 与 UI-01）

| 编号 | 功能 | 说明 |
| --- | --- | --- |
| F01 | 栅格数据选择 | 从当前 QGIS 工程选取多个栅格图层，或从文件夹批量导入 GeoTIFF |
| F02 | 基础信息读取 | CRS、X/Y 像元分辨率、波段数、各波段数据类型、行列数、空间范围、NoData、文件格式、文件大小 |
| F03 | 兼容性检查 | 7 项：CRS、分辨率、波段数量、数据类型、NoData、空间范围交集、像元网格对齐 |
| F04 | 结果展示 | 四类状态着色（通过 / 警告 / 不兼容 / 检查失败），逐项可查看原因、判定规则与所用容差 |
| F05 | 报告导出 | CSV，UTF-8 BOM，五节结构（含处理建议汇总），中文与含空格路径正常 |
| F06 | 范围可视化 | 把各栅格的四至画成临时内存图层，放进「栅格范围（插件辅助显示，非数据成果）」图层组，辅助判断覆盖关系 |
| F07 | 处理建议 | 按检查项与异常原因给出处置方向，并写明对应的 QGIS 菜单路径；**只给建议，不动数据** |
| F08 | 结果筛选 | 全部 / 仅异常 / 仅不兼容 / 仅警告 / 仅检查失败 / 仅通过 / 仅未检查，选项上带条数 |
| F09 | 重新检查 | 改过规则或容差后旧结果标记为"已过期"但保留供对照，导出禁用，一键重算 |
| F10 | 配置保存 | 7 个检查项与两个容差存进 QGIS 用户配置，下次打开自动载入 |
| UI-01 | 长名称可读 | 图层名中间省略（首尾保留）、名称列可拖宽、悬停看全名与路径、主列表直接给问题摘要 |

**明确不做**：自动重投影、自动重采样、自动修改 NoData、自动拼接、影像配准、辐射校正、大规模影像统计、云端数据管理。F06 只往工程里加内存图层（不落盘、不写原始栅格），F07 只输出文字。

---

## 安装

### 通过 QGIS 插件管理器安装（推荐）

适用于希望安装官方稳定版本的用户。

1. 打开 QGIS。
2. 在菜单栏选择 插件 → 管理并安装插件。
3. 进入插件管理器中的 全部 页面。
4. 在搜索框中输入 "Raster Mosaic Preflight"。
5. 找到插件后，点击 安装插件。
6. 安装完成后，即可在 QGIS 中启用和使用。

«此方式安装的是 QGIS 官方插件仓库中已审核发布的稳定版本。»

### 从 ZIP 安装

1. 下载本仓库 Releases 中的 `raster_mosaic_preflight-x.y.z.zip`
2. QGIS 菜单「插件」→「管理并安装插件…」→ 左侧「从 ZIP 安装」
3. 选择该 ZIP → 点「安装插件」
4. 在「已安装」页确认 **RasterMosaicPreflight** 已勾选

安装后，「插件」菜单下出现「栅格拼接前检查」子菜单，工具栏出现放大镜图标。

> **注意**：请勿用 GitHub 的 "Download ZIP" 按钮下载源码后再安装。那个 ZIP 外层还会多套一层版本目录（且不含 `raster_mosaic_preflight/` 这一层），QGIS 会提示"压缩包内找不到插件"。请用 Releases 里打好的包。

### 手动安装（开发调试用）

把 `raster_mosaic_preflight/` 整个文件夹复制到 QGIS 插件目录：

- Windows：`%APPDATA%\QGIS\QGIS3\profiles\default\python\plugins\`
- Linux：`~/.local/share/QGIS/QGIS3/profiles/default/python/plugins/`
- macOS：`~/Library/Application Support/QGIS/QGIS3/profiles/default/python/plugins/`

重启 QGIS 后在插件管理器中勾选。

---

## 环境要求

| 项 | 要求 |
| --- | --- |
| QGIS | 3.28 及以上（**实测**于 3.44.14 LTR） |
| Python | 3.x（QGIS 自带，实测 3.12.14） |
| GDAL | QGIS 自带的 GDAL（实测 3.13.3） |

依赖仅限 QGIS 自带的 PyQGIS / PyQt5 / GDAL Python 绑定，**不需要 pip 安装任何第三方包**。

---

## 快速上手

1. 在 QGIS 中打开插件，点「添加栅格文件/文件夹」，选中一个含 GeoTIFF 的目录
2. 观察「读取状态」列，确认每个文件都读取成功
3. 在「基准图层」下拉框中选择作为参照的那一幅（默认取第一个读取成功的图层）
4. 勾选要执行的检查项（默认全开）
5. 点「执行检查」，查看结果表格
6. 双击任意一行查看详情（判定规则、所用容差、两边的具体取值、处理建议）
7. 结果里异常项多时，点「显示范围」把各栅格四至画到地图上，确认谁和谁挨着
8. 点「导出 CSV」，保存检查报告

详细操作、状态含义与常见问题见 [docs/03_使用说明.md](docs/03_使用说明.md)。

---

## 判定逻辑的几个设计取舍

这些是使用中最容易被误解的地方，写在这里避免误读：

**1. 相邻瓦片判"通过"，不是"不兼容"。**
两幅影像边贴边相邻时，交集面积为 0。如果按"无交集 = 不兼容"，会把最常见的正常拼接场景误报为失败。插件计算两幅范围之间的缝隙宽度，缝隙在一个像元容差内即判「通过（边界相接，可参与拼接）」。

**2. CRS 不同时，不比较分辨率数值。**
`10 度` 与 `10 米` 在数值上相等，但完全不可比。当两图层 CRS 不同，分辨率检查直接给「前置条件不满足」警告，而不是一个语气笃定但错误的结论。

**3. 重叠判据用交并比（IoU），阈值 0.9999。**
真实镶嵌作业常为接缝羽化有意保留几十到几百米重叠，重叠本身完全正常。只有两幅范围几乎分毫不差，才典型指向"同一景被导入两次"。阈值放低会把正常作业误报成重复数据。

**4. 参数差异 ≠ 拼接失败。**
插件区分「警告」（需人工确认，如波段数、数据类型、NoData 不同）与「不兼容」（通常需先处理，如 CRS、分辨率、范围无交集）。不会把所有差异一律标成"拼接失败"。

**5. 所有阈值集中在一处，且在文档中公开。**
阈值定义在 `raster_checker.py` 的 `CheckConfig` 类中，`docs/03_使用说明.md` 逐条列出默认值与含义，导出的 CSV 也会记录本次检查实际使用的容差——每一条结论都可追溯。

---

## 目录结构

```
raster_mosaic_preflight/
├── LICENSE                     GPL-2.0 全文（plugins.qgis.org 强制要求）
├── __init__.py                 插件入口，classFactory(iface)
├── metadata.txt                插件元数据
├── raster_mosaic_preflight.py  外壳层：菜单、工具栏、帮助
├── raster_reader.py            数据读取层：GDAL + PyQGIS 双通道交叉校验
├── raster_checker.py           检查算法层：7 项规则 + 4 状态 + CheckConfig 阈值
├── advice.py                   处理建议：检查项 × 状态 × 原因 → 文本（F07）
├── extent_overlay.py           范围可视化：只加内存图层，不落盘（F06）
├── config_store.py             配置存取：QgsSettings + 值域校验（F10）
├── display.py                  显示层纯函数：中间省略、提示框文本、问题摘要（UI-01）
├── report_exporter.py          CSV 报告：五节结构 + 公式注入防护
├── resources.py                内嵌图标字节（不注册 Qt 资源，规避崩溃）
├── resources.qrc               Qt 资源描述
├── icon.png                    插件图标
└── ui/
    ├── __init__.py
    ├── main_dialog.ui          Qt Designer 界面（五区布局）
    └── main_dialog.py          界面逻辑
```

本仓库另含开发验证资料，**不在插件安装包内**：

| 路径 | 内容 |
| --- | --- |
| `tools/` | 测试脚本与构建脚本 |
| `sample_data/` | 11 个测试 GeoTIFF，覆盖 10 种差异场景 + 1 个损坏样本 |
| `docs/` | 需求分析、设计说明、使用说明、测试报告、交付清单 |
| `docs/images/` | 真实 Qt 渲染下的界面截图 |

---

## 开发与测试

测试脚本通过 QGIS 自带的 Python 运行，不依赖外部环境：

```bash
# 语法检查
python tools/check_syntax.py

# 数据读取层：11 个样本文件，GDAL 与 PyQGIS 双路径交叉比对
"<QGIS>/bin/python-qgis-ltr.bat" tools/test_read_rasters.py --dir sample_data

# 检查算法层：27 项结论断言
"<QGIS>/bin/python-qgis-ltr.bat" tools/test_checker.py --dir sample_data

# 界面层 / 外壳层 / 真实渲染层 / 缺陷回归 / 1.1 增量
"<QGIS>/bin/python-qgis-ltr.bat" tools/test_ui_end_to_end.py . sample_data
"<QGIS>/bin/python-qgis-ltr.bat" tools/test_plugin_lifecycle.py .
"<QGIS>/bin/python-qgis-ltr.bat" tools/test_real_gui.py
"<QGIS>/bin/python-qgis-ltr.bat" tools/test_regressions.py
"<QGIS>/bin/python-qgis-ltr.bat" tools/test_v11.py
```

打包（会校验 ZIP 结构能否被 QGIS 正确识别）：

```bash
python tools/package_plugin.py
```

测试数据可用 `python tools/create_sample_data.py` 重新生成。

---

## 已知限制

1. **未在 QGIS 3.28 实机验证**：metadata 声明支持 3.28+，实测仅在 3.44.14 LTR 完成。
2. **非北向上栅格**：网格对齐只给警告不做判断（旋转栅格的网格对齐判定需要更复杂的几何推理）。
3. **无 CRS 的栅格**：三态逻辑已实现，但测试样本中无此类数据，该分支仅靠代码审查保证。
4. **大文件性能**：插件只读属性不读像素，理论上与文件大小无关；数千文件时的列表刷新性能未实测。
5. **非本地 GDAL 图层**：WMS/WMTS 等非 GDAL 提供者的图层无法获取 GeoTransform 与 NoData，会被拒绝并提示原因。
6. **PyQt6 / QGIS 4 未实机验证**：代码只用 PyQt5 5.15 起同时存在的限定名枚举（`Qt.AlignmentFlag.AlignLeft` 这类），理论上兼容 PyQt6，但当前环境无 PyQt6 可测。
7. **范围图层是显示用的**：F06 画的内存图层不会保存进工程，也不会进 CSV 报告；需要留档请截图或另存。
8. **处理建议是通用方向**：F07 给的是处置方向和对应 QGIS 菜单，不替你判断业务约定。

---

## 贡献

欢迎提 Issue 和 PR。提交前请：

- 保持 `raster_checker.py` 中所有阈值集中在 `CheckConfig`，不要在检查逻辑里硬编码数字
- 新增检查项时同步更新 `docs/03_使用说明.md` 的容差表
- 修改判定逻辑请补对应的测试断言（`tools/test_checker.py` 的 `EXPECT` 表）

---

## 许可证

本项目以 **GNU General Public License v2.0 或更高版本**（GPL-2.0-or-later）发布，见 [LICENSE](LICENSE)。

选择 GPL 的原因：本插件运行在 QGIS 之中并导入 PyQGIS 模块，QGIS 本身以 GPL-2.0-or-later 授权。采用同一许可证是分发 QGIS 衍生作品时最清晰、最不易引发争议的做法。

---

## 致谢与来源说明

本项目的实现思路受《Raster_Mosaic_Preflight_项目需求规格说明书_V1.0》指导。具体来源情况见 [THIRD_PARTY.md](THIRD_PARTY.md)——**代码为原创编写，未复制任何第三方项目的源代码**。
