# -*- coding: utf-8 -*-
"""生成插件图标 icon.png（64x64），并写出 resources.qrc。

用 QPainter 绘制而不是引用外部图片：图标尺寸/配色可控，
且不引入额外二进制素材，便于随源码分发。
"""
import os
import sys

from qgis.PyQt.QtCore import QRectF, Qt
from qgis.PyQt.QtGui import (QBrush, QColor, QFont, QImage, QPainter,
                             QPainterPath, QPen)

OUT_DIR = sys.argv[1] if len(sys.argv) > 1 else "."


def draw(size=64):
    img = QImage(size, size, QImage.Format_ARGB32)
    img.fill(Qt.transparent)
    p = QPainter(img)
    p.setRenderHint(QPainter.Antialiasing, True)

    # 圆角底板：深蓝灰，与 QGIS 默认深色工具栏协调
    path = QPainterPath()
    path.addRoundedRect(QRectF(2, 2, size - 4, size - 4), 12, 12)
    p.fillPath(path, QBrush(QColor("#1f3b57")))

    # 三块错叠的栅格瓦片，表示"多景影像"
    tiles = [
        (QRectF(12, 14, 20, 15), QColor("#5aa9e6")),
        (QRectF(24, 24, 20, 15), QColor("#8fd18a")),
        (QRectF(14, 34, 20, 15), QColor("#f0c04a")),
    ]
    for rect, color in tiles:
        p.setPen(QPen(QColor("#ffffff"), 1.4))
        p.setBrush(QBrush(color))
        p.drawRect(rect)

    # 右下角放大镜：表示"检查/审查"
    p.setPen(QPen(QColor("#ffffff"), 3.2))
    p.setBrush(Qt.NoBrush)
    p.drawEllipse(QRectF(36, 34, 16, 16))
    p.drawLine(48, 47, 54, 53)

    p.end()
    return img


def main():
    img = draw(64)
    path = os.path.join(OUT_DIR, "icon.png")
    if not img.save(path, "PNG"):
        print("SAVE_FAILED", path)
        return 1
    print("OK", path, os.path.getsize(path), "bytes")

    qrc = """<!DOCTYPE RCC>
<RCC version="1.0">
    <qresource prefix="/plugins/raster_mosaic_preflight">
        <file>icon.png</file>
    </qresource>
</RCC>
"""
    qrc_path = os.path.join(OUT_DIR, "resources.qrc")
    with open(qrc_path, "w", encoding="utf-8") as fh:
        fh.write(qrc)
    print("OK", qrc_path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
