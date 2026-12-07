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
raster_mosaic_preflight.py
=================================================================
插件主类：负责在 QGIS 里注册菜单、工具栏按钮、帮助，并创建主对话框。

本文件只做"外壳"工作，不含任何检查逻辑：
    * 菜单 / 工具栏图标 / 帮助的注册与注销（initGui / unload）
    * 打开主对话框（ui/main_dialog.py）
    * 释放对话框以保证插件被禁用后不残留窗口

需求 5.2 要求该文件存在，且与 __init__.py 的 classFactory 配合使用。
"""

import os

from qgis.PyQt.QtGui import QIcon
from qgis.PyQt.QtWidgets import QMessageBox

try:  # Qt5: QAction 在 QtWidgets；Qt6: 已移到 QtGui
    from qgis.PyQt.QtGui import QAction
except ImportError:  # pragma: no cover - 仅 Qt5 走到这里
    from qgis.PyQt.QtWidgets import QAction

from .ui.main_dialog import MainDialog

PLUGIN_NAME = "栅格拼接前检查"
ICON_NAME = "icon.png"


class RasterMosaicPreflight(object):
    """插件主体。

    QGIS 的插件生命周期只有两步：
        initGui() —— 插件被勾选时调用，用于注册界面元素
        unload()  —— 插件被取消勾选或 QGIS 退出时调用，用于清理
    这两步必须成对，否则重复勾选/取消会让菜单项叠加或残留。
    """

    def __init__(self, iface):
        """
        参数
            iface : QgisInterface，QGIS 主窗口接口
        """
        self.iface = iface
        self.plugin_dir = os.path.dirname(os.path.abspath(__file__))

        self.actions = []
        # 单独记"加进过工具栏的动作"：菜单项和工具栏按钮不是同一批，
        # 只有 action_run 进过工具栏。若注销时对所有动作不分成一律调
        # removeToolBarIcon，QGIS 会对从未添加过的动作做无效移除；虽然
        # 多数版本只是空操作，但没必要留下这种不配对的调用。
        self._toolbar_actions = []
        self.menu = PLUGIN_NAME
        self.dlg = None          # 主对话框（延迟到第一次点击才创建）

    # ==============================================================
    # 生命周期
    # ==============================================================
    def initGui(self):
        """注册菜单项与工具栏按钮。

        重复调用是安全的：QGIS 在某些操作（例如插件仓库里"重新加载"）下
        可能连续调用 initGui 而不先 unload。这里先做一次幂等清理，保证
        无论调用多少次，菜单里都只有一组项目。
        """
        if self.actions:
            self.unload()
        self._toolbar_actions = []

        icon = QIcon(os.path.join(self.plugin_dir, ICON_NAME))

        # 主操作：打开对话框
        self.action_run = QAction(icon, "打开{}…".format(PLUGIN_NAME), None)
        self.action_run.setToolTip(
            "检查多个栅格图层的坐标系、分辨率、波段等属性是否适合拼接（只读）")
        self.action_run.triggered.connect(self.run)
        self.iface.addToolBarIcon(self.action_run)
        self.iface.addPluginToMenu(self.menu, self.action_run)
        self.actions.append(self.action_run)
        self._toolbar_actions.append(self.action_run)

        # 帮助：单独入口，避免用户非要去看 metadata
        self.action_help = QAction("使用说明", None)
        self.action_help.triggered.connect(self.show_help)
        self.iface.addPluginToMenu(self.menu, self.action_help)
        self.actions.append(self.action_help)

    def unload(self):
        """注销菜单项与工具栏按钮，并关闭已打开的对话框。"""
        # 先关窗口：否则插件被禁用后，已打开的对话框仍持有旧模块对象，
        # 再次启用插件会出现"两个窗口各自的状态"这种诡异现象。
        if self.dlg is not None:
            try:
                self.dlg.close()
                self.dlg.deleteLater()
            except RuntimeError:
                # 对话框已被 Qt 销毁，属正常情况
                pass
            self.dlg = None

        for action in self.actions:
            self.iface.removePluginMenu(self.menu, action)
        for action in self._toolbar_actions:
            self.iface.removeToolBarIcon(action)
        self.actions = []
        self._toolbar_actions = []

    # ==============================================================
    # 主操作
    # ==============================================================
    def run(self):
        """打开主对话框（单例）。

        每次打开都新建对话框而不是复用旧实例的原因：
            复用会保留上一次的列表与结果，用户以为"新打开是干净的"，
            容易拿着旧结果去导出，属于误导。
        但同一时刻只允许一个窗口，故用 dlg 引用去重。
        """
        if self.dlg is not None and self.dlg.isVisible():
            self.dlg.raise_()
            self.dlg.activateWindow()
            return

        try:
            self.dlg = MainDialog(self.iface)
            self.dlg.show()
        except Exception as exc:  # noqa: BLE001
            # 界面初始化失败时给出可读提示，而不是让 QGIS 弹出 Python 错误栈
            self.dlg = None
            QMessageBox.critical(
                self.iface.mainWindow(), "插件启动失败",
                "无法打开检查窗口：\n{}\n\n"
                "请确认 QGIS 版本不低于 3.28，并查看"
                "「插件 → Python 控制台」中的详细错误。".format(exc))

    def show_help(self):
        """显示简明的使用说明（不依赖外部文件，离线可用）。"""
        QMessageBox.information(
            self.iface.mainWindow(), "{} — 使用说明".format(PLUGIN_NAME),
            "1. 点工具栏按钮打开窗口。\n"
            "2. 用「从工程图层添加」选择工程中的多个栅格，\n"
            "   或用「添加栅格文件 / 扫描文件夹」导入磁盘文件。\n"
            "3. 在「基准图层」里选择比较的参照图层（默认第一个）。\n"
            "4. 勾选要执行的检查项，按需调整容差。\n"
            "5. 点「执行检查」，在结果表查看状态与原因。\n"
            "6. 点「查看详情」可看到判定规则、所用容差与处理建议，\n"
            "   对来自工程的图层还能直接定位到该图层。\n"
            "7. 结果表最后一列「处理建议」会针对异常项给出处理方向，\n"
            "   例如统一 CRS、重采样或对齐网格——只是提示，不会自动执行。\n"
            "8. 用结果表上方的「显示」下拉框，可只看警告 / 不兼容 / 检查失败。\n"
            "9. 改过检查项、容差或数据后，按钮会变成「重新检查」，点一下即可刷新。\n"
            "10. 点「保存配置」记住常用的检查项与容差，下次打开自动恢复。\n"
            "11. 需要确认覆盖关系时点「显示范围」，把各栅格范围画到地图上，\n"
            "    用完点「清除范围」移除（只是内存图层，不写文件、不改数据）。\n"
            "12. 点「导出 CSV」保存报告（UTF-8，Excel 可直接打开）。\n"
            "\n"
            "注意事项：\n"
            "· 本插件只读取属性，不修改、不重投影、不重采样任何原始数据。\n"
            "· 坐标系或分辨率不同时，像元数值不可直接比较，\n"
            "  插件会先提示「前置条件不满足」，再给结论。\n"
            "· 判定结果只说明「是否适合直接拼接」，\n"
            "  不代表数据质量本身的好坏。")
