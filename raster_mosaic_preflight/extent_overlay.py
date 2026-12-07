# -*- coding: utf-8 -*-
#
# Raster Mosaic Preflight - 栅格拼接前检查 QGIS 插件
# Copyright (C) 2026 BinBin
#
# 本程序是自由软件：你可以依据自由软件基金会发布的 GNU 通用公共许可证
# （第 2 版或你选择的任何更新版本）条款重新分发和/或修改它。
#
# 本程序基于"有用"的目的分发，但不提供任何担保；甚至不提供适销性或
# 特定用途适用性的默示担保。详见 GNU 通用公共许可证。
#
# 你应当已随本程序收到 GNU 通用公共许可证的副本；如果没有，
# 请参见 <https://www.gnu.org/licenses/>。
#
"""
extent_overlay.py
=================================================================
F06 栅格范围可视化：把各栅格的空间范围画成内存图层，叠加在地图画布上，
帮助用户直观判断"谁覆盖了哪里""有没有漏区、重叠区"。

三条硬性约束（需求 7.1）
------------------------
1. **不产生任何磁盘文件**。图层类型固定用 `memory` provider，
   只在内存里存在，关闭工程即消失。
2. **不修改源栅格**。范围来自 `RasterInfo.extent`（读取阶段已由
   GeoTransform 推算得到），这里只做坐标变换与绘制。
3. **可清除、可更新、不重复叠加**。所有辅助图层统一挂在一个专用图层组
   下，重复调用先删旧组再建新组，避免画布上堆出十几份同名图层。

为什么不直接用 QgsRubberBand
-----------------------------
橡皮筋属于画布临时图元：不能单独控制显隐、不能图例化、不会随工程保存、
多个范围叠在一起时也无法逐个查询。内存矢量图层在功能上更完整，
且仍是"只读辅助显示"——它不是数据成果，用户一眼能看出这是插件生成的。

关于跨 CRS
----------
不同图层可能处于不同坐标系。范围在多源 CRS 下直接画会错位，因此这里
把每个范围都变换到**当前工程坐标系**后再绘制；变换失败的图层跳过，
并在返回的报告中记一条原因，绝不静默错画。
"""

from qgis.core import (
    QgsFeature, QgsGeometry, QgsCoordinateReferenceSystem,
    QgsCoordinateTransform, QgsProject, QgsVectorLayer, QgsField,
    QgsFillSymbol, QgsSingleSymbolRenderer, QgsLayerTreeGroup,
)

from qgis.PyQt.QtCore import QVariant
from qgis.PyQt.QtGui import QColor

from .raster_checker import STATUS_PASS, STATUS_WARNING, STATUS_INCOMPAT, STATUS_FAILED

#: 插件生成的辅助图层组名。带中文括号前缀，便于用户在图层树里辨认，
#: 也便于"清除"时精确定位——不依赖用户是否改过组名。
GROUP_NAME = "栅格范围（插件辅助显示，非数据成果）"

#: 图层名前缀，同样是清除定位用
LAYER_PREFIX = "范围 · "

#: 每种总体状态一套配色：填充半透明、边框实色。
#: 与结果表格的状态配色同色系，用户不用重新记一套颜色含义。
_STATUS_COLORS = {
    STATUS_PASS: ("#1a7a3c", 26),        # 绿：可拼
    STATUS_WARNING: ("#8a6100", 30),     # 黄：需确认
    STATUS_INCOMPAT: ("#a4271a", 40),    # 红：不兼容
    STATUS_FAILED: ("#4a5560", 20),      # 灰：读取失败（通常没有范围）
}


def _color(status):
    hex_color, alpha = _STATUS_COLORS.get(status, ("#5b6570", 24))
    c = QColor(hex_color)
    c.setAlpha(alpha)
    return c


def _outline(status):
    hex_color, _alpha = _STATUS_COLORS.get(status, ("#5b6570", 24))
    return QColor(hex_color)


class ExtentOverlay(object):
    """范围可视化图层的创建 / 更新 / 清除。

    用法::

        overlay = ExtentOverlay(QgsProject.instance())
        report = overlay.refresh(infos, verdicts)   # 返回 OverlayReport
        overlay.clear()                             # 移除全部辅助图层
        n = ExtentOverlay.layer_count(project)      # 当前有几个辅助图层
    """

    def __init__(self, project=None, canvas=None):
        self.project = project or QgsProject.instance()
        self.canvas = canvas

    # -- 查询 ----------------------------------------------------------
    @staticmethod
    def find_group(project=None):
        """返回插件专属图层组；不存在则返回 None。"""
        project = project or QgsProject.instance()
        root = project.layerTreeRoot()
        for child in root.children():
            if isinstance(child, QgsLayerTreeGroup) and child.name() == GROUP_NAME:
                return child
        return None

    @classmethod
    def layer_count(cls, project=None):
        """当前画布上由本插件生成的辅助图层数量。"""
        group = cls.find_group(project)
        if group is None:
            return 0
        return len(group.findLayers())

    # -- 清除 ----------------------------------------------------------
    def clear(self):
        """移除全部辅助图层与图层组，返回被移除的图层数。

        只删本插件自己建的东西：按组名+层名前缀双重定位，
        不会误删用户自己的图层（哪怕名字碰巧含"范围"）。
        """
        project = self.project
        group = self.find_group(project)
        removed = 0
        if group is None:
            return 0
        for layer_node in list(group.findLayers()):
            layer = layer_node.layer()
            if layer is None:
                continue
            name = layer.name()
            if not name.startswith(LAYER_PREFIX) and not name.startswith("范围 "):
                continue          # 不是本插件建的，跳过
            project.removeMapLayer(layer.id())
            removed += 1
        # 组空了就删组；就算没删干净也不影响下次 refresh（会重新用同名组）
        root = project.layerTreeRoot()
        if group.findLayers():
            # 仍有残留图层（不是我们的），保留组但清空名字标记
            pass
        else:
            root.removeChildNode(group)
        if self.canvas is not None:
            try:
                self.canvas.refresh()
            except Exception:  # noqa: BLE001 # nosec B110 - 无画布时跳过刷新
                pass
        return removed

    # -- 生成 ----------------------------------------------------------
    def refresh(self, infos, verdicts=None):
        """重建辅助图层。返回 (ok, message)。

        参数
        ----
        infos    : list[RasterInfo]，读取成功且带 extent 的才会被画出来
        verdicts : list[LayerVerdict]，用于给每个范围上色；可为 None
        """
        self.clear()

        project = self.project
        dest_crs = project.crs()
        if dest_crs is None or not dest_crs.isValid():
            # 工程没设坐标系时，退化为按"第一个可读图层的 CRS"绘制，
            # 否则所有坐标都在各自 CRS 下，画出来必然是错的。
            dest_crs = self._fallback_crs(infos)
        if dest_crs is None:
            return False, "工程与数据都没有可用的坐标系，无法在地图上定位范围。"

        verdict_by_key = {}
        for v in (verdicts or []):
            verdict_by_key[v.layer_key] = v

        drawn, skipped = 0, []
        for info in infos:
            if not info.ok or not info.extent:
                continue
            rect = self._transformed_rect(info, dest_crs)
            if rect is None:
                skipped.append("{}（坐标系无法转换）".format(info.name))
                continue

            verdict = verdict_by_key.get(info.key)
            status = getattr(verdict, "status", "") or STATUS_PASS
            if info.crs_authid and not getattr(verdict, "status", ""):
                status = STATUS_PASS

            layer = self._make_layer(info, rect, status, dest_crs)
            if layer is None:
                skipped.append("{}（图层创建失败）".format(info.name))
                continue
            project.addMapLayer(layer, False)   # False: 不自动加到根节点
            self._attach(layer)
            drawn += 1

        if drawn == 0:
            return False, "没有可显示的范围（数据均读取失败或缺少 GeoTransform）。"

        if self.canvas is not None:
            try:
                self.canvas.refresh()
            except Exception:  # noqa: BLE001 # nosec B110 - 无画布时跳过刷新
                pass

        msg = "已在地图画布上显示 {} 个栅格范围".format(drawn)
        if skipped:
            msg += "；{} 个未能显示：{}".format(len(skipped), "、".join(skipped))
        msg += "。这些是内存图层，不会写出任何文件，可随时用「清除范围显示」移除。"
        return True, msg

    # -- 内部 ----------------------------------------------------------
    @staticmethod
    def _fallback_crs(infos):
        for info in infos:
            if not info.ok or not info.crs_wkt:
                continue
            crs = QgsCoordinateReferenceSystem()
            if crs.createFromWkt(info.crs_wkt) and crs.isValid():
                return crs
        return None

    @staticmethod
    def _transformed_rect(info, dest_crs):
        """把 RasterInfo.extent 变换到目标 CRS，返回 QgsRectangle 或 None。

        extent 是按图层自身 CRS 记录的 (xmin, ymin, xmax, ymax)。
        同 CRS 时直接构造，跨 CRS 时用 transformBoundingBox——
        注意必须用 transformBoundingBox 而不是对四个角点逐个变换：
        后者在含投影畸变时会让轴对齐外接框偏小（漏掉真实覆盖）。
        """
        from qgis.core import QgsRectangle

        xmin, ymin, xmax, ymax = info.extent
        rect = QgsRectangle(xmin, ymin, xmax, ymax)

        src_crs = QgsCoordinateReferenceSystem()
        if info.crs_wkt:
            src_crs.createFromWkt(info.crs_wkt)
        if not src_crs.isValid():
            # 源图层没有 CRS：只能假设它与工程一致，否则一律不画。
            # 强行画出来会在错误位置上给出"覆盖良好"的假象，比不画更糟。
            return None
        if src_crs == dest_crs:
            return rect
        try:
            xform = QgsCoordinateTransform(src_crs, dest_crs, QgsProject.instance())
            out = xform.transformBoundingBox(rect)
        except Exception:  # noqa: BLE001
            return None
        if out is None or out.isEmpty() or out.isNull():
            return None
        return out

    def _make_layer(self, info, rect, status, dest_crs):
        """为一个图层建一个单要素的内存多边形图层。"""
        name = "{}{}".format(LAYER_PREFIX, info.name)
        layer = QgsVectorLayer(
            "Polygon?crs={}".format(dest_crs.authid() or "EPSG:4326"),
            name, "memory")
        if not layer.isValid():
            return None

        provider = layer.dataProvider()
        provider.addAttributes([
            QgsField("图层名称", QVariant.String),
            QgsField("检查结论", QVariant.String),
            QgsField("读取状态", QVariant.String),
            QgsField("数据源", QVariant.String),
        ])
        layer.updateFields()

        feat = QgsFeature(layer.fields())
        geom = QgsGeometry.fromRect(rect)
        feat.setGeometry(geom)
        feat["图层名称"] = info.name
        feat["检查结论"] = status
        feat["读取状态"] = "读取成功" if info.ok else (info.error or "读取失败")
        feat["数据源"] = info.source
        provider.addFeatures([feat])
        layer.updateExtents()

        # 半透明填充 + 实线边框：既能看出覆盖范围，又不挡住底图。
        # 填充色写成 "R,G,B,A" 而不是 #AARRGGBB：QgsFillSymbol.createSimple
        # 对十六进制带 alpha 的解析在 3.28~3.44 之间表现不一致，用分量写法
        # 在各版本都可靠（这也是 Qt5/Qt6 双兼容的稳妥选择）。
        fill = _color(status)
        fill_rgba = "{},{},{},{}".format(
            fill.red(), fill.green(), fill.blue(), fill.alpha())
        symbol = QgsFillSymbol.createSimple({
            "color": fill_rgba,
            "outline_color": _outline(status).name(),
            "outline_width": "0.6",
            "outline_style": "solid",
            "style": "solid",
        })
        layer.setRenderer(QgsSingleSymbolRenderer(symbol))
        layer.setOpacity(1.0)
        return layer

    def _attach(self, layer):
        """把图层挂到插件专属图层组（组不存在则创建，置顶）。"""
        root = self.project.layerTreeRoot()
        group = self.find_group(self.project)
        if group is None:
            group = root.insertGroup(0, GROUP_NAME)
            group.setExpanded(False)
        group.addLayer(layer)
