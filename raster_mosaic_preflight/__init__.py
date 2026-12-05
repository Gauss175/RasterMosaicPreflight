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
__init__.py
=================================================================
Raster Mosaic Preflight（QGIS 栅格拼接前置检查插件）的包入口。

QGIS 加载插件时会执行本文件，并调用 classFactory(iface)。
QGIS 只认这个固定名称的工厂函数，返回的对象必须实现
initGui() 与 unload() 两个方法。

为什么把真正的插件类放在 raster_mosaic_preflight.py 里：
    * 便于单独 import 做单元测试，不必依赖 QGIS 启动流程；
    * 与需求文档 5.2 规定的目录结构保持一致。

本文件不做任何耗时操作（不读文件、不建窗口），
因为它在 QGIS 启动扫描插件时就会被执行，太慢会拖慢启动。
"""


def classFactory(iface):  # noqa: N802 - QGIS 规定的函数名，必须保持驼峰
    """QGIS 插件工厂函数（名称与签名由 QGIS 固定）。

    参数
        iface : QgisInterface
            QGIS 主窗口接口，提供 addPluginToMenu / addToolBarIcon /
            messageBar 等能力。

    返回
        RasterMosaicPreflight 实例（实现了 initGui / unload）

    异常处理
        这里故意不再 try/except：如果 import 阶段就失败（例如文件缺失），
        让异常抛给 QGIS，用户在"插件"对话框里能看到明确的错误信息，
        比静默返回 None 更容易排查。
    """
    from .raster_mosaic_preflight import RasterMosaicPreflight
    return RasterMosaicPreflight(iface)
