# -*- coding: utf-8 -*-
"""生成 resources.py（把 icon.png 的字节内嵌为 Python 常量）。

为什么不用 pyrcc5：
    本机 pyrcc5.exe 需要 PyQt5 的 Qt5 运行库，而 QGIS 用的是自己的
    Qt 副本，路径不在 PATH，直接调用报
    "The system cannot find the path specified."。

为什么生成的 resources.py 里**不调用** qRegisterResourceData：
    Qt 资源注册块（qt_resource_struct）是二进制结构，结构体字段
    一旦与当前 Qt 版本布局不符，qRegisterResourceData 会在 Qt 内部
    越界读取并**直接崩溃进程**——这是插件里最不该出现的一类风险。
    而本插件的图标是运行时从磁盘 icon.png 加载的，资源注册并非必需。
    因此这里只把字节内嵌导出，需要时用 icon_bytes() 取用；
    这样既保留了需求 5.2 要求的 resources.py，又没有任何崩溃风险。
"""
import os
import sys

PLUGIN_DIR = sys.argv[1] if len(sys.argv) > 1 else "."


def main():
    png = os.path.join(PLUGIN_DIR, "icon.png")
    with open(png, "rb") as fh:
        data = fh.read()

    # 每行 24 字节，便于人工查看与 diff
    lines = []
    for i in range(0, len(data), 24):
        block = data[i:i + 24]
        lines.append("    b'" + "".join("\\x{:02x}".format(b) for b in block) + "'")
    body = "\n".join(lines)

    text = '''# -*- coding: utf-8 -*-
"""resources.py
=================================================================
由 tools/build_resources2.py 自动生成，**请勿手工编辑**。

本文件把 icon.png 的原始字节内嵌为 Python 常量，便于在
"图标文件被误删"或"需要从内存构造 QIcon"时仍能拿到图标。

为什么不注册 Qt 资源（qRegisterResourceData）：
    资源注册块是二进制结构，布局与 Qt 版本强相关；结构不匹配会让
    Qt 内部越界读取并直接崩溃 QGIS。本插件的图标由 raster_mosaic_preflight.py
    在运行时从磁盘 icon.png 加载，不依赖 Qt 资源系统，
    因此这里刻意不做注册，彻底规避该类崩溃风险。
"""

ICON_PNG = (
{body}
)

#: 图标在 Qt 资源命名空间下的预期路径（若将来改用 pyrcc5，
#: 生成的资源会使用该路径；当前实现直接读磁盘文件）
ICON_RESOURCE_PATH = ":/plugins/raster_mosaic_preflight/icon.png"


def icon_bytes():
    """返回 icon.png 的原始字节（bytes）。"""
    return ICON_PNG


def icon_size():
    """返回内嵌图标的字节数，便于自检。"""
    return len(ICON_PNG)
'''.format(body=body)

    out = os.path.join(PLUGIN_DIR, "resources.py")
    with open(out, "w", encoding="utf-8") as fh:
        fh.write(text)
    print("OK", out, os.path.getsize(out), "bytes; png", len(data), "bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
