# 开发工具与测试脚本说明

本目录是开发期用的脚本，**不属于插件本体**。插件本体只有 `../RasterMosaicPreflight/` 一个目录，交付给用户的 ZIP 里不包含本目录。

## 运行方式

所有需要 QGIS 环境的脚本，都必须通过 QGIS 自带的 Python 启动器运行（系统 Python 缺 DLL 依赖，会报 `ImportError: DLL load failed while importing QtCore`）：

```bat
tools\run_python_qgis.bat tools\<脚本名>.py [参数]
```

`run_python_qgis.bat` 是对它的薄封装。**该文件必须保持纯 ASCII**——在默认 OEM 代码页下，.bat 里的中文注释会被误解码，cmd.exe 会把注释碎片当命令执行，报 `'调用' is not recognized` 之类的错。

## 脚本一览

| 脚本 | 用途 | 需要 QGIS | 典型用法 |
| --- | --- | --- | --- |
| `run_python_qgis.bat` | 包装 `python-qgis-ltr.bat` | — | `run_python_qgis.bat <脚本> [参数]` |
| `create_sample_data.py` | 生成 11 个可控测试 GeoTIFF | 是（GDAL） | `create_sample_data.py [--clean]` |
| `make_icon.py` | 生成 `icon.png` 与 `resources.qrc` | 是（QPainter） | `make_icon.py` |
| `build_resources2.py` | 由 PNG 生成 `resources.py` | 否 | `build_resources2.py` |
| `check_syntax.py` | 全量 `py_compile` 语法检查 | 否 | `check_syntax.py` |
| `test_read_rasters.py` | 阶段一：数据读取层验证（GDAL 与 PyQGIS 双路径比对） | 是 | `test_read_rasters.py --dir sample_data` |
| `test_checker.py` | 阶段四：7 项检查算法验证（27 项结论断言） | 是 | `test_checker.py --dir sample_data` |
| `test_ui_end_to_end.py` | 阶段五：界面端到端（13 组） | 是 | `test_ui_end_to_end.py . sample_data` |
| `test_plugin_lifecycle.py` | 阶段二：插件生命周期（9 组） | 是 | `test_plugin_lifecycle.py .` |
| `package_plugin.py` | 打包 ZIP 并校验结构 | 否 | `package_plugin.py` |

## 为什么 `pyrcc5` 没被使用

QGIS 自带的 `pyrcc5.exe`（位于 `<QGIS>\apps\Python3xx\Scripts\`）确实存在，但直接调用报 `The system cannot find the path specified.`——它是独立 PyQt5 可执行文件，需要 Qt5 运行库在 PATH 上。故改用 `build_resources2.py` 自行生成。

且生成的 `resources.py` **刻意不调用 `qRegisterResourceData`**：Qt 资源注册块是二进制结构，布局与 Qt 版本不符会越界读取并让整个 QGIS 崩溃。改为内嵌 PNG 字节 + `icon_bytes()` / `icon_size()`，图标由插件运行时从磁盘加载。

## 测试脚本的设计约束

1. **算法层不依赖 PyQt**，因此 `test_checker.py` 可以在 headless 下直接断言"某图层某项应为警告"。
2. **界面测试必须替换 `QMessageBox`**：`offscreen` 平台下真实模态框会无限阻塞（等不到用户点击），表现为测试进程挂死。替换为记录器桩后既能继续流程，又能校验"是否按预期弹出了提示"。
3. **测试输出中的 `QFontDatabase: Cannot find font directory` 是无头环境噪音**，可忽略。

## 已知环境坑

- 从 MSYS/Git Bash 调 cmd 时，`cmd //c "..."` 不生效（只打印 cmd 头部），必须用：
  ```bash
  MSYS2_ARG_CONV_EXCL='*' /c/Windows/System32/cmd.exe /c "..."
  ```
- **.bat 文件必须纯 ASCII**（原因见上）。
- **Python 字符串内不要用中文全角引号**（`"` `"`），它们会被当作字符串终止符导致 `SyntaxError: invalid syntax. Perhaps you forgot a comma?`。本项目 `raster_reader.py` 曾因此报错，已改用 `「」`。
