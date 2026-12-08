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
main_dialog.py
=================================================================
主界面逻辑：负责用户交互与三个模块的串联。

职责边界（刻意划清，避免算法与界面互相污染）：
    * raster_reader.read_raster / read_from_layer  —— 只负责读数据
    * raster_checker.RasterChecker                  —— 只负责判定
    * report_exporter.write_csv                     —— 只负责导出
    * advice                                        —— 只负责把异常翻译成处理建议
    * extent_overlay.ExtentOverlay                  —— 只负责把范围画到画布上
    * config_store.ConfigStore                      —— 只负责记住检查参数
    * 本文件                                        —— 只负责把结果摆到界面上

因此本文件里**没有任何栅格计算或规则判断**，全部通过调用上面三个模块完成。
这样算法层可以在没有 QGIS 界面的环境里被单独测试（见 tools/test_checker.py）。

界面文件是 ui/main_dialog.ui（Qt Designer 格式），运行时用 uic.loadUi 加载，
而不是把它编译成 Python。原因：需求 5.2 明确要求目录里保留 .ui 文件，
保留 .ui 也便于后续用 Designer 直接改布局而不用改代码。
"""

import os

from qgis.PyQt import uic
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QBrush, QColor
from qgis.PyQt.QtWidgets import (
    QApplication, QDialog, QDialogButtonBox, QFileDialog, QListWidgetItem,
    QMessageBox, QTableWidgetItem, QVBoxLayout, QListWidget, QLabel,
    QHeaderView,
)

from qgis.core import QgsProject

from ..raster_reader import read_raster, read_from_layer, iter_project_rasters
from ..raster_checker import (
    STATUS_PASS, STATUS_WARNING, STATUS_INCOMPAT,
    STATUS_FAILED, STATUS_SKIPPED, CHECK_ITEMS, CheckConfig, RasterChecker,
)
from .. import report_exporter
from .. import advice
from .. import display
from ..config_store import ConfigStore, config_from_ui
from ..extent_overlay import ExtentOverlay

UI_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                       "main_dialog.ui")

#: 状态配色（需求 3.2：通过=绿、警告=黄、不兼容=红、检查失败=灰）
#: 用浅色背景 + 深色前景，保证在深浅两种 QGIS 主题下文字都清晰可读。
STATUS_STYLE = {
    STATUS_PASS: (QColor("#e8f6ec"), QColor("#1a7a3c")),
    STATUS_WARNING: (QColor("#fdf3d8"), QColor("#8a6100")),
    STATUS_INCOMPAT: (QColor("#fde9e7"), QColor("#a4271a")),
    STATUS_FAILED: (QColor("#eceff1"), QColor("#4a5560")),
    STATUS_SKIPPED: (QColor("#f4f6f8"), QColor("#5b6570")),
}

#: 支持的栅格后缀（需求 F01：.tif / .tiff；其余常见格式也一并放行，
#: 因为 GDAL 能打开就说明可检查，硬性只放 tif 反而限制用户）
RASTER_SUFFIXES = (".tif", ".tiff", ".img", ".vrt", ".jp2", ".png", ".bmp")


class LayerPickerDialog(QDialog):
    """工程栅格图层选择对话框（可多选）。

    为什么不直接用 QgsMapLayerComboBox：
        它一次只能选一个图层，而需求 F01 要求"可同时选择多个栅格图层"。
    """

    def __init__(self, parent=None):
        QDialog.__init__(self, parent)
        self.setWindowTitle("选择要检查的栅格图层")
        self.resize(560, 420)

        self._layers = []          # [(layer, display_text)]
        self._list = QListWidget(self)
        self._list.setSelectionMode(QListWidget.SelectionMode.MultiSelection)

        btn = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
                               self)
        btn.button(QDialogButtonBox.StandardButton.Ok).setText("添加所选")
        btn.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
        btn.accepted.connect(self.accept)
        btn.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("勾选（按住 Ctrl / Shift 可多选）后点「添加所选」：",
                                self))
        layout.addWidget(self._list)
        layout.addWidget(btn)

    def set_layers(self, items):
        """填充候选图层。items = [(layer_id, name, provider_type), ...]。"""
        self._list.clear()
        self._layers = []
        project = QgsProject.instance()
        for layer_id, name, ptype in items:
            layer = project.mapLayer(layer_id)
            if layer is None:
                continue
            note = "" if (ptype == "gdal" or not ptype) else "（{} 来源，无法检查）".format(ptype)
            item = QListWidgetItem("{}{}".format(name, note))
            item.setData(Qt.ItemDataRole.UserRole, layer_id)
            self._list.addItem(item)
            self._layers.append(layer_id)

    def selected_layer_ids(self):
        return [i.data(Qt.ItemDataRole.UserRole) for i in self._list.selectedItems()]


class MainDialog(QDialog):
    """插件主对话框。"""

    def __init__(self, iface, parent=None):
        # 优先用显式 parent；否则取 iface 的主窗口。
        # iface 为 None 时（例如脚本化调用）退回无父窗口，
        # 避免因 "iface 没有 mainWindow" 而直接抛 AttributeError。
        if parent is None and iface is not None:
            parent = iface.mainWindow()
        QDialog.__init__(self, parent)
        uic.loadUi(UI_PATH, self)

        self.iface = iface
        self.project = QgsProject.instance()

        # --- 运行状态 --------------------------------------------------
        self.infos = []            # list[RasterInfo]，顺序即列表顺序
        self._rows = []            # list[CheckResult]，当前检查结果
        self._verdicts = []        # list[LayerVerdict]
        self._context = None       # 报告上下文（导出用）
        self._checked = False      # 是否已成功执行过一次检查
        self._busy = False         # 防止重复提交（需求 E：检查期间避免重复提交）
        #: F09：规则/数据改动后结果是否已过期。与 _checked 分开，是为了在
        #: 结果过期时仍然把上一次的结果留在界面上供人对照，而不是直接清空——
        #: 用户改容差往往就是想看"改了参数结果差多少"。
        self._dirty = False
        #: F10：配置读写。这里先建好，界面初始化完成后立刻载入一次。
        self._config_store = ConfigStore()
        #: F06：范围可视化。画布在真正要画的时候才去取（脚本化调用时没有画布）。
        self._overlay = ExtentOverlay(self.project)

        self._setup_tables()
        self._setup_filter()
        self._connect_signals()
        self._apply_saved_config()

        self.progressBar.setVisible(False)
        self.btnExport.setEnabled(False)
        self._update_baseline_combo()
        self._update_overall_label()

    # ==============================================================
    # 初始化
    # ==============================================================
    def _setup_tables(self):
        """设置表格的列宽策略与禁止编辑。"""
        for table in (self.tblLayers, self.tblResults, self.tblInfo):
            table.setEditTriggers(table.NoEditTriggers)
            table.verticalHeader().setVisible(False)
            table.setWordWrap(False)

        # 结果表按内容自适应，但"异常原因""处理建议"两列允许很长，给较大初值。
        # 最后一列（处理建议）用拉伸填满剩余宽度，避免右侧留大片空白。
        # 表头用短名：7 列挤在半屏宽度里，长表头会被省略成"常原因 / 说"，
        # 反而比短名更难读；完整含义放在单元格 tooltip 与"查看详情"里。
        self.tblResults.setHorizontalHeaderLabels(
            ["图层名称", "检查项", "状态", "本图层值", "基准值", "异常原因", "处理建议"])
        header = self.tblResults.horizontalHeader()
        header.setStretchLastSection(True)
        widths = [108, 74, 68, 76, 76, 112]
        for col, width in enumerate(widths):
            if col < self.tblResults.columnCount():
                self.tblResults.setColumnWidth(col, width)

        # 初值按"左侧面板默认约 540 px"反推：名称 130 + 摘要 200 + 状态 84
        # = 414，剩下的约 120 px 都给路径列。四列之和小于可视宽度，
        # 所以打开时不会出现横向滚动条（这是实测截图里真实出现过的毛病：
        # 初值给太大，状态列被切掉一半，只剩一个"读"字）。
        self.tblLayers.setColumnWidth(0, 130)
        self.tblLayers.setColumnWidth(1, 200)
        self.tblLayers.setColumnWidth(2, 84)
        self.tblLayers.setColumnWidth(3, 90)

        # ---- UI-01：长名称的列宽策略 ----
        # 列序刻意是「名称 / 问题摘要 / 读取状态 / 数据源路径」：
        # 左侧面板只有 300—400 px 宽，四列放不下。把最长的"数据源路径"
        # 放在最后一列，窗口不够宽时被推出可视区的是它（本来也可以悬停查看），
        # 而"名称 + 问题摘要 + 状态"这三个决定判断的列始终可见。
        # 早期版本把路径放在第 2 列，结果摘要列被挤到可视区之外，必须横向
        # 滚动才能看到——那正是 UI-01 要消灭的情形。
        #   * 名称列：Interactive，用户可拖动（UI-01-02 的硬要求）；
        #   * 问题摘要列：Interactive，给一个够读的初值，且**不会**被名称列挤压；
        #   * 状态列：固定 84 px，永远完整显示"读取成功"这种状态词；
        #   * 路径列：Interactive + "最后列拉伸"，吃掉剩余宽度。它是四列里
        #     最长、也最适合"让位"的一列：用户把名称列拖宽时，先收缩的是
        #     路径列，"名称 + 摘要 + 状态"这三列保持原样——这正是 UI-01
        #     要的"拖动名称列不挤压核心摘要列"。
        #     这里不用 ResizeMode.Stretch：Stretch 模式下 Qt 会按"平均分
        #     剩余空间"重新算宽，多个 Stretch 列之间会互相挤，实测会在
        #     1280 px 窗口下反而撑出横向滚动条。setStretchLastSection 只
        #     让最后一列吸收差额，行为最可预期。
        hdr = self.tblLayers.horizontalHeader()
        hdr.setStretchLastSection(True)
        hdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        hdr.setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        # 状态列用 Interactive + 固定 84 px，而不是 ResizeToContents：
        # ResizeToContents 在"名称列被拖得很宽、总宽超出可视区"时会跟着
        # 被压缩到只剩一个字（实测变成"读"），状态词反而看不清了。
        # 固定宽度后超宽只会出现横向滚动条，不会牺牲任何一列的文字完整性。
        hdr.setSectionResizeMode(2, QHeaderView.ResizeMode.Interactive)
        hdr.setSectionResizeMode(3, QHeaderView.ResizeMode.Interactive)
        # 最小节宽：防止把名称列拖成 0 宽（看起来像界面坏了）。
        # 注意这是 QHeaderView 的方法，不是 QTableWidget 的。
        hdr.setMinimumSectionSize(60)

        self.tblInfo.horizontalHeader().setStretchLastSection(True)

        # 结果表的名称列同样可拖动；其余列维持固定初值。
        # 这里仍保留"最后一列拉伸"，因为处理建议列本来就是吃剩余宽度的。
        rhdr = self.tblResults.horizontalHeader()
        rhdr.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        rhdr.setMinimumSectionSize(120)

        # 列宽一变就重算名称列的中间省略，保证"拖窄了也不会丢尾部波段号"
        hdr.sectionResized.connect(self._on_layer_header_resized)
        rhdr.sectionResized.connect(self._on_result_header_resized)

        # 左侧只放"选择数据 + 待检查列表"，右侧需要容纳 7 列结果表。
        # 不在 .ui 里写死 splitter 尺寸，是因为 .ui 的尺寸换算受 DPI 影响，
        # 在高分屏上会得到和设计值不同的实际宽度；按比例给一个初始分配即可，
        # 用户仍可自由拖动。
        try:
            total = max(self.width(), 1000)
            # 0.40 而不是 0.30：左侧四列（名称/摘要/状态/路径）在 0.30 时
            # 只剩约 360 px，"问题摘要"被压到几十像素，只能显示"通过…"，
            # 违背 UI-01 的初衷。0.40 时摘要列约有 180 px，能显示
            # "不兼容：像元分辨率、像元网格对齐"这样的完整短句。
            # 右侧结果表本来就可横向滚动，让出 10% 不影响 7 列的可用性。
            self.splitterMain.setSizes([int(total * 0.45), int(total * 0.55)])
        except (AttributeError, TypeError):   # pragma: no cover - 老版本 .ui
            pass

    def _setup_filter(self):
        """结果过滤下拉框（需求 D：异常筛选可扩展）。"""
        self.cmbFilter.clear()
        self.cmbFilter.addItem("全部结果", "all")
        self.cmbFilter.addItem("仅异常项（警告 / 不兼容 / 检查失败）", "bad")
        self.cmbFilter.addItem("仅不兼容", STATUS_INCOMPAT)
        self.cmbFilter.addItem("仅警告", STATUS_WARNING)
        self.cmbFilter.addItem("仅检查失败", STATUS_FAILED)
        self.cmbFilter.addItem("仅通过", STATUS_PASS)
        self.cmbFilter.addItem("仅未检查", STATUS_SKIPPED)

    def _refresh_filter_labels(self):
        """把各状态条数直接写进下拉选项文字（F08）。

        只在选中某一项后才知道"还有多少条在别的类别里"是件很费劲的事，
        所以把计数放进选项文字；同时把"仅异常项"的数值单列出来，
        因为拼接前真正需要处理的就是这一部分。
        """
        cnt = {}
        for row in self._rows:
            cnt[row.status] = cnt.get(row.status, 0) + 1
        bad_n = (cnt.get(STATUS_WARNING, 0) + cnt.get(STATUS_INCOMPAT, 0)
                 + cnt.get(STATUS_FAILED, 0))
        labels = [
            ("全部结果", "all", len(self._rows)),
            ("仅异常项（警告 / 不兼容 / 检查失败）", "bad", bad_n),
            ("仅不兼容", STATUS_INCOMPAT, cnt.get(STATUS_INCOMPAT, 0)),
            ("仅警告", STATUS_WARNING, cnt.get(STATUS_WARNING, 0)),
            ("仅检查失败", STATUS_FAILED, cnt.get(STATUS_FAILED, 0)),
            ("仅通过", STATUS_PASS, cnt.get(STATUS_PASS, 0)),
            ("仅未检查", STATUS_SKIPPED, cnt.get(STATUS_SKIPPED, 0)),
        ]
        current = self.cmbFilter.currentData()
        blocker = self.cmbFilter.blockSignals(True)
        self.cmbFilter.clear()
        for text, data, count in labels:
            # 未检查项为 0 时也保留该选项，避免选项在不同次检查间跳来跳去
            self.cmbFilter.addItem("{}（{}）".format(text, count), data)
        idx = self.cmbFilter.findData(current)
        self.cmbFilter.setCurrentIndex(idx if idx >= 0 else 0)
        self.cmbFilter.blockSignals(blocker)

    def _connect_signals(self):
        self.btnAddProjectLayers.clicked.connect(self.on_add_project_layers)
        self.btnAddFiles.clicked.connect(self.on_add_files)
        self.btnAddFolder.clicked.connect(self.on_add_folder)
        self.btnRemove.clicked.connect(self.on_remove_selected)
        self.btnClear.clicked.connect(self.on_clear)

        self.cmbBaseline.currentIndexChanged.connect(self._on_baseline_changed)

        self.btnSelectAllItems.clicked.connect(self.on_toggle_all_items)
        self.spnResRelTol.valueChanged.connect(self._on_tolerance_changed)
        self.spnGridTol.valueChanged.connect(self._on_tolerance_changed)
        # 每个检查项复选框单独接信号：以前只有"全选"和"容差"会提示重检，
        # 用户单独取消一项时界面毫无反应，容易拿着旧结果去拼接。
        for _key, box in self._item_checkboxes():
            box.toggled.connect(self._on_item_toggled)

        self.btnSaveConfig.clicked.connect(self.on_save_config)
        self.btnLoadConfig.clicked.connect(self.on_load_config)
        self.btnResetConfig.clicked.connect(self.on_reset_config)

        self.btnShowExtent.clicked.connect(self.on_show_extent)
        self.btnClearExtent.clicked.connect(self.on_clear_extent)

        self.btnRun.clicked.connect(self.on_run_check)
        self.btnExport.clicked.connect(self.on_export_csv)
        self.btnDetail.clicked.connect(self.on_show_detail)
        self.btnClose.clicked.connect(self.reject)
        self.cmbFilter.currentIndexChanged.connect(self._refresh_result_table)
        self.tblResults.itemSelectionChanged.connect(self._on_result_selected)

    # ==============================================================
    # A. 数据选择
    # ==============================================================
    def on_add_project_layers(self):
        """从工程中添加栅格图层（多选）。"""
        items = iter_project_rasters(self.project)
        # 只保留尚未加入列表的图层，避免用户面对一堆"已存在"
        existing = {(i.layer_id or "") for i in self.infos if i.layer_id}
        items = [it for it in items if it[0] not in existing]
        if not items:
            QMessageBox.information(
                self, "没有可添加的图层",
                "工程中没有未加入列表的栅格图层。\n"
                "请先把栅格数据拖入 QGIS 工程，或使用「添加栅格文件」。")
            return

        dlg = LayerPickerDialog(self)
        dlg.set_layers(items)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        ids = dlg.selected_layer_ids()
        if not ids:
            return

        layers = []
        for lid in ids:
            layer = self.project.mapLayer(lid)
            if layer is not None:
                layers.append(layer)
        self._add_layers(layers)

    def on_add_files(self):
        """直接选择栅格文件（可多选），用于不在工程中的文件。"""
        last_dir = self._last_dir()
        paths, _ = QFileDialog.getOpenFileNames(
            self, "选择栅格文件", last_dir,
            "栅格文件 (*.tif *.tiff *.img *.vrt *.jp2);;所有文件 (*)")
        if not paths:
            return
        self._remember_dir(paths[0])
        self._add_paths(paths)

    def on_add_folder(self):
        """扫描整个文件夹（含子目录）下的栅格文件。"""
        folder = QFileDialog.getExistingDirectory(self, "选择包含栅格文件的文件夹",
                                                  self._last_dir())
        if not folder:
            return
        self._remember_dir(folder)

        found = []
        for root, dirs, files in os.walk(folder):
            dirs.sort()
            for name in sorted(files):
                if os.path.splitext(name)[1].lower() in RASTER_SUFFIXES:
                    found.append(os.path.join(root, name))
        if not found:
            QMessageBox.information(
                self, "未找到栅格文件",
                "该文件夹（含子目录）下没有找到 .tif / .tiff 等栅格文件。")
            return

        # 文件过多时先确认：逐个打开元数据需要时间，让用户知情
        if len(found) > 100:
            ret = QMessageBox.question(
                self, "文件较多",
                "在该文件夹中发现 {} 个栅格文件，全部读取元数据可能需要一些时间。\n"
                "是否继续？".format(len(found)),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.Yes)
            if ret != QMessageBox.StandardButton.Yes:
                return
        self._add_paths(found)

    def _add_paths(self, paths):
        """把文件路径批量加入待检查列表。"""
        self._set_busy(True, "正在读取栅格信息…")
        added = []
        skipped = 0
        try:
            existing = {i.key for i in self.infos}
            from ..raster_reader import make_key
            total = len(paths)
            for idx, path in enumerate(paths):
                key = make_key(path)
                if key in existing:
                    skipped += 1
                    continue
                self.progressBar.setMaximum(total)
                self.progressBar.setValue(idx + 1)
                info = read_raster(path, origin="file")
                self.infos.append(info)
                existing.add(key)
                added.append(info)
                QApplication.processEvents()
        finally:
            self._set_busy(False)

        self._refresh_layer_table()
        # 无论是否跳过了重复项，都要用一条"完成"提示覆盖掉
        # _set_busy 写入的"正在读取…"。否则读取结束后状态栏会一直停在
        # "正在读取图层信息…"，用户无法判断是否真的读完了。
        self.set_status(self._add_summary("文件", added, skipped))

    def _add_layers(self, layers):
        """把工程图层批量加入列表。"""
        self._set_busy(True, "正在读取图层信息…")
        added = []
        skipped = 0
        try:
            existing = {i.key for i in self.infos}
            total = len(layers)
            for idx, layer in enumerate(layers):
                self.progressBar.setMaximum(total)
                self.progressBar.setValue(idx + 1)
                info = read_from_layer(layer)
                if info.key in existing:
                    skipped += 1
                    QApplication.processEvents()
                    continue
                self.infos.append(info)
                existing.add(info.key)
                added.append(info)
                QApplication.processEvents()
        finally:
            self._set_busy(False)

        self._refresh_layer_table()
        # 同上：读取结束后必须覆盖"正在读取…"的提示。
        self.set_status(self._add_summary("图层", added, skipped))

    @staticmethod
    def _add_summary(unit, added_infos, skipped):
        """生成"添加完成"的状态栏文案。

        只说"已添加 N 个"是不够的：新增的图层里可能有一部分读取失败，
        用户看到列表里出现"读取失败"却没有任何文字说明，会以为是程序出错。
        因此把"读取成功 / 读取失败"一并报出来，添加操作的结果一眼可见。
        """
        total = len(added_infos)
        ok = sum(1 for i in added_infos if i.ok)
        failed = total - ok
        parts = ["已添加 {} 个{}".format(total, unit)]
        if total:
            parts.append("读取成功 {} 个".format(ok))
            if failed:
                parts.append("读取失败 {} 个".format(failed))
        if skipped:
            parts.append("跳过 {} 个重复项".format(skipped))
        return "，".join(parts) + "。"

    def on_remove_selected(self):
        """移除列表中选中的行。"""
        rows = sorted({idx.row() for idx in self.tblLayers.selectedIndexes()},
                      reverse=True)
        if not rows:
            QMessageBox.information(self, "未选择", "请先在列表中选择要移除的图层。")
            return
        for r in rows:
            if 0 <= r < len(self.infos):
                self.infos.pop(r)
        self._invalidate_result()
        self._refresh_layer_table()

    def on_clear(self):
        """清空列表（含结果），需确认以免误删。"""
        if not self.infos:
            return
        ret = QMessageBox.question(
            self, "确认清空",
            "将清空待检查列表和已有检查结果，是否继续？\n"
            "（不会删除任何磁盘文件）",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
        if ret != QMessageBox.StandardButton.Yes:
            return
        self.infos = []
        self._invalidate_result()
        self._refresh_layer_table()

    # ==============================================================
    # B. 待检查列表
    # ==============================================================
    def _refresh_layer_table(self):
        """按 self.infos 重建列表，并同步基准下拉框。

        UI-01 要点（四列：名称 / 问题摘要 / 读取状态 / 数据源路径）
        ----------------------------------------------------------
        * 名称列与路径列的超长文本用"中间省略"，首尾都保留；完整文本存在
          单元格的 UserRole+1，悬停提示里给出完整名称与完整路径。
        * 第 2 列"问题摘要"直接说清这个图层的问题是什么（哪个检查项不兼容），
          不必点开详情就能判断；没有问题时显示"未检查"或"通过（N 项）"。
        * 行与图层的对应关系**只**由 self.infos 的下标与 RasterInfo.key 决定，
          与显示文本无关——同名文件放在不同目录也不会串行。
        """
        table = self.tblLayers
        table.blockSignals(True)
        table.setRowCount(len(self.infos))
        for row, info in enumerate(self.infos):
            # ---- 名称列 ----
            name_tip = display.name_tooltip(info.name, info.source,
                                            "" if info.ok else (info.error or ""))
            self._fill_name_cell(table, row, 0, info.name, name_tip)

            # ---- 读取状态列（ResizeToContents，文本不会被截断）----
            state = "读取成功" if info.ok else (info.error or "读取失败")
            if not info.ok:
                state = "读取失败：" + state if not state.startswith("读取失败") else state
            cell = self._item(state)
            bg, fg = STATUS_STYLE[STATUS_PASS if info.ok else STATUS_FAILED]
            cell.setBackground(QBrush(bg))
            cell.setForeground(QBrush(fg))
            if info.origin == "project":
                cell.setToolTip("来源：QGIS 工程图层\n{}".format(info.source or ""))
            else:
                cell.setToolTip(state)
            table.setItem(row, 2, cell)

            # ---- 数据源路径列（最后一列；同样首尾保留）----
            # 放最后是因为它最长、且悬停也能看全：窗口不够宽时先牺牲它，
            # 而不是把"问题摘要"挤到可视区外。
            path_tip = display.name_tooltip(info.name, info.source)
            self._fill_name_cell(table, row, 3, info.source, path_tip)
        table.blockSignals(False)

        # ---- 问题摘要列 ----
        # 单拆成 _refresh_layer_summary_column()：检查完成/结果过期时要单独
        # 刷新它，不该为此重建整张表（会丢选中行与滚动位置）。
        self._refresh_layer_summary_column()

        self._update_baseline_combo()
        # 列表变化后总体结论也要跟着刷新，否则列表已经清空、底部还写着
        # 上一次的"共 11 个图层"，读数直接对不上。
        self._update_overall_label()
        # 首行填充后按实际列宽再省一次，保证窗口刚打开时就是首尾保留的效果
        self._relayout_names(table, [0, 3])
        if not self.infos:
            table.setToolTip("待检查列表为空。\n"
                             "可点「添加工程图层」「添加文件」或「添加文件夹」导入栅格。")
        else:
            table.setToolTip("")

    def _refresh_layer_summary_column(self):
        """只重算"问题摘要"列（UI-01），不动名称/路径/状态。

        为什么单拆一个方法：检查完成与"结果过期"两处都需要更新摘要，
        而它们都不应该重建整张表——重建会把用户选中的行和滚动位置清掉，
        也可能让省略文本按旧宽度重算一遍、造成一次视觉跳动。
        """
        table = self.tblLayers
        if table.rowCount() == 0:
            return
        verdict_by_key = {v.layer_key: v for v in getattr(self, "_verdicts", [])}
        table.blockSignals(True)
        try:
            for row, info in enumerate(self.infos):
                if row >= table.rowCount():
                    break
                verdict = verdict_by_key.get(info.key)
                if not info.ok:
                    text = display.elide_middle("读取失败：" + (info.error or ""), 44)
                    status = STATUS_FAILED
                    detail = "该文件无法读取，兼容性检查项均未执行。\n{}".format(
                        info.error or "")
                else:
                    text, status, detail = display.layer_summary(
                        verdict, self._rows, max_chars=44)
                # F09 结果过期时在摘要前加标记：列表里看到的结论已经不是
                # 当前规则的结论，这一点必须写在用户看得到的地方。
                if self._checked and self._dirty and verdict is not None:
                    text = "〔过期〕" + text
                    detail = "当前显示的是上一次检查的结论，规则或数据已改动。" \
                             "点击「重新检查」刷新。\n\n" + detail
                item = self._item(text)
                sbg, sfg = STATUS_STYLE.get(status, STATUS_STYLE[STATUS_SKIPPED])
                item.setBackground(QBrush(sbg))
                item.setForeground(QBrush(sfg))
                tip_lines = [detail]
                if verdict is not None and getattr(verdict, "counts", None):
                    tip_lines += ["", "各状态计数：" + "，".join(
                        "{} {}".format(k, v) for k, v in verdict.counts.items())]
                tip_lines += ["", "（双击或选中后点「显示详情」可查看完整检查报告）"]
                item.setToolTip("\n".join(tip_lines))
                # 摘要列现在是第 1 列（紧跟名称，保证在窄面板里也可见）
                table.setItem(row, 1, item)
        finally:
            table.blockSignals(False)

    def _update_baseline_combo(self):
        """刷新基准图层下拉框，尽量保留用户原来的选择。"""
        prev = self.cmbBaseline.currentData()
        ok_infos = [i for i in self.infos if i.ok]

        self.cmbBaseline.blockSignals(True)
        self.cmbBaseline.clear()
        for info in ok_infos:
            self.cmbBaseline.addItem("{}（{})".format(info.name, info.crs_display),
                                     info.key)
        if not ok_infos:
            self.cmbBaseline.addItem("（暂无可读取的图层）", None)
            self.cmbBaseline.setEnabled(False)
        else:
            self.cmbBaseline.setEnabled(True)
            # 保留原选择；基数变了就回退到第一项
            idx = self.cmbBaseline.findData(prev) if prev else -1
            self.cmbBaseline.setCurrentIndex(idx if idx >= 0 else 0)
        self.cmbBaseline.blockSignals(False)

    def _on_baseline_changed(self, _index):
        """改基准后旧结果失效（F09）。"""
        self._mark_dirty("基准图层已更改")

    def _on_tolerance_changed(self, _value):
        """改容差后旧结果失效（F09）。"""
        self._mark_dirty("容差已更改")

    def _on_item_toggled(self, _checked):
        """单独勾选/取消某个检查项后旧结果失效（F09）。"""
        self._mark_dirty("检查项已更改")

    def _mark_dirty(self, cause):
        """把已有结果标记为"已过期"，但不立刻清空。

        设计取舍：清空会让用户失去对照（改一个容差就把上次结果全擦掉，
        没法比较），因此这里保留表格内容、只在状态栏提示并高亮重检按钮。
        导出按钮同时禁用——避免把过期结果当成果导出去。
        `chkAutoRecheck` 关掉时只改按钮高亮，不写提示文案，给"我知道在做什么"
        的用户一个安静的界面。
        """
        if not self._checked:
            return
        self._dirty = True
        self.btnExport.setEnabled(False)
        self._update_run_button()
        if self.chkAutoRecheck.isChecked():
            self.set_status(
                "{}，当前结果已过期（仍在下方保留供对照）。请点击「重新检查」刷新。"
                .format(cause))

    def _update_run_button(self):
        """按状态决定「执行检查 / 重新检查」的文案与强调（F09）。"""
        if self._dirty and self._checked:
            self.btnRun.setText("重新检查")
            self.btnRun.setStyleSheet(
                "QPushButton { background-color: #fff3cd; border: 1px solid #8a6100; "
                "color: #6b4b00; font-weight: bold; }")
        else:
            self.btnRun.setText("执行检查")
            self.btnRun.setStyleSheet("")

    # ==============================================================
    # C. 检查规则
    # ==============================================================
    def _item_checkboxes(self):
        """返回 [(检查项 id, 复选框), ...]。"""
        return [
            ("crs", self.chkCrs),
            ("resolution", self.chkResolution),
            ("band_count", self.chkBandCount),
            ("dtype", self.chkDtype),
            ("nodata", self.chkNodata),
            ("extent", self.chkExtent),
            ("grid", self.chkGrid),
        ]

    def _enabled_items(self):
        return {key for key, box in self._item_checkboxes() if box.isChecked()}

    def on_toggle_all_items(self):
        """全选/全不选：以"是否有任意一项勾选"决定方向。"""
        boxes = [box for _, box in self._item_checkboxes()]
        target = not any(box.isChecked() for box in boxes)
        for box in boxes:
            box.setChecked(target)
        # setChecked 会触发每个复选框的 toggled → _on_item_toggled → _mark_dirty，
        # 但只在状态真的变化时才触发。这里再显式调一次，保证"本来就全选、
        # 又点了一下全选"这种无变化的情形也能给出正确提示。
        self._mark_dirty("检查项已更改")

    def _build_config(self):
        """从界面控件构造 CheckConfig。

        只覆盖界面暴露的两个容差；其余用 CheckConfig 的默认值，
        保证"界面上没暴露的参数"也有明确、可公开的取值（需求 3.2）。
        """
        return CheckConfig(res_rel_tol=float(self.spnResRelTol.value()),
                           grid_abs_tol=float(self.spnGridTol.value()))

    # ==============================================================
    # 执行检查
    # ==============================================================
    def on_run_check(self):
        """执行检查。界面做全部前置校验，失败时不进入计算。"""
        if self._busy:
            return

        if not self.infos:
            QMessageBox.information(self, "没有数据",
                                    "请先添加要检查的栅格图层或文件。")
            return

        enabled = self._enabled_items()
        if not enabled:
            QMessageBox.information(self, "未选择检查项",
                                    "请至少勾选一项检查内容。")
            return

        if not any(i.ok for i in self.infos):
            QMessageBox.warning(
                self, "没有可用的基准图层",
                "列表中所有数据都读取失败，无法进行比较。\n"
                "请检查文件是否损坏、路径是否有效。")
            return

        try:
            config = self._build_config()
        except (TypeError, ValueError) as exc:
            QMessageBox.warning(self, "参数无效", "检查参数无效：{}".format(exc))
            return

        baseline_key = self.cmbBaseline.currentData()
        self._set_busy(True, "正在检查…")
        try:
            checker = RasterChecker(self.infos, config=config,
                                    enabled_items=enabled,
                                    baseline_key=baseline_key)
            rows, verdicts = checker.run()
            self._rows = rows
            self._verdicts = verdicts
            self._context = report_exporter.build_report_context(
                self.infos, rows, verdicts, checker.baseline, config,
                enabled, baseline_key=baseline_key)
            self._checked = True
            self._dirty = False
        except Exception as exc:  # noqa: BLE001
            # 算法层声明永不抛异常；真抛了说明是插件缺陷，
            # 这里兜底给用户一个可读提示，而不是让 QGIS 崩掉。
            self._rows, self._verdicts, self._context = [], [], None
            self._checked = False
            QMessageBox.critical(self, "检查失败",
                                 "执行检查时发生内部错误：\n{}".format(exc))
            return
        finally:
            self._set_busy(False)

        self._refresh_result_table()
        self._refresh_info_table()
        # UI-01：检查完成后刷新"问题摘要"列——它是从 verdict 推出来的，
        # 只有在拿到结论之后才有内容。列表本身（含名称/路径）不重建，
        # 用户的选中行与滚动位置因此保持不变。
        self._refresh_layer_summary_column()
        self._update_overall_label()
        self._update_run_button()
        self._update_overlay_hint()
        self.btnExport.setEnabled(True)
        if self._context:
            self.set_status("检查完成：{} 条结果，时间 {}".format(
                len(self._rows), self._context.get("checked_at_str", "")))

    def _refresh_result_table(self):
        """按当前过滤条件填充结果表。"""
        table = self.tblResults
        mode = self.cmbFilter.currentData()
        rows = self._filtered_rows(mode)

        table.blockSignals(True)
        table.setRowCount(len(rows))
        for r, row in enumerate(rows):
            # UI-01：名称列同样做中间省略，完整名称+完整路径放进 tooltip。
            # 关联对象仍挂在 UserRole 上，与显示文本无关。
            name_item = self._fill_name_cell(
                table, r, 0, row.layer_name,
                display.name_tooltip(row.layer_name, row.source,
                                     "判定规则：{}\n所用容差：{}"
                                     .format(row.rule, row.tolerance)))
            name_item.setData(Qt.ItemDataRole.UserRole, row)
            table.setItem(r, 1, self._item(row.item_label))
            status_item = self._item(row.status)
            bg, fg = STATUS_STYLE.get(row.status, STATUS_STYLE[STATUS_SKIPPED])
            status_item.setBackground(QBrush(bg))
            status_item.setForeground(QBrush(fg))
            table.setItem(r, 2, status_item)
            table.setItem(r, 3, self._item(row.value))
            table.setItem(r, 4, self._item(row.baseline_value))
            table.setItem(r, 5, self._item(row.reason))
            advice_item = self._item(advice.advice_for(row))
            advice_item.setToolTip(advice_item.text())
            table.setItem(r, 6, advice_item)
        table.blockSignals(False)
        table.resizeRowsToContents()
        # 填完后按当前列宽重算一次省略（列宽可能在表格为空时被拖过）
        self._relayout_names(table, [0])
        self._refresh_filter_labels()
        self._update_empty_hint(len(rows))

    def _update_empty_hint(self, shown):
        """结果表为空时给一句"为什么空"的说明（F08）。

        筛出 0 行有两种完全不同的原因：还没检查、或者当前筛选条件下确实没有。
        只说"空表"会让人以为是程序出错，所以按情况区分文案。
        """
        table = self.tblResults
        if shown == 0 and not self._rows:
            table.setToolTip("尚未执行检查，表格为空。")
        elif shown == 0:
            table.setToolTip(
                "当前筛选条件下没有匹配的结果（共 {} 条）。"
                "可切换「显示」下拉框查看其它类别。".format(len(self._rows)))
        else:
            total = len(self._rows)
            if shown < total:
                table.setToolTip("已筛选：显示 {} / {} 条结果。".format(shown, total))
            else:
                table.setToolTip("共 {} 条结果。".format(total))

    def _filtered_rows(self, mode):
        if mode == "all" or not mode:
            return self._rows
        if mode == "bad":
            return [r for r in self._rows
                    if r.status in (STATUS_WARNING, STATUS_INCOMPAT,
                                    STATUS_FAILED)]
        return [r for r in self._rows if r.status == mode]

    def _refresh_info_table(self):
        """填充"图层基础信息"页（需求 F02 的完整属性展示）。"""
        table = self.tblInfo
        table.blockSignals(True)
        table.setRowCount(len(self.infos))
        for row, info in enumerate(self.infos):
            if not info.ok:
                values = [info.name, "", "", "", "", "", "", "", "", "", "", "",
                          "", "读取失败：" + (info.error or "")]
            else:
                size = ""
                if info.file_size is not None:
                    size = "{:.1f} KB".format(info.file_size / 1024.0)
                extent = ""
                if info.extent:
                    extent = "({:.6g}, {:.6g}) - ({:.6g}, {:.6g})".format(*info.extent)
                values = [
                    info.name,
                    info.crs_display,
                    info.crs_name or "",
                    _num(info.px), _num(info.py),
                    _num(info.width), _num(info.height),
                    _num(info.band_count),
                    info.band_summary,
                    info.nodata_summary,
                    extent,
                    info.file_format or "",
                    size,
                    "读取成功（{}）".format(info.reader or "-"),
                ]
            for col, text in enumerate(values):
                table.setItem(row, col, self._item(text))
        table.blockSignals(False)

    def _update_overall_label(self):
        """底部总体结论（需求 F04：总体结论 + 逐项结果 + 原因）。"""
        if not self.infos:
            self.lblOverall.setText("尚未添加数据。")
            return
        total = len(self.infos)
        ok_n = len([i for i in self.infos if i.ok])
        bad_n = total - ok_n

        if not self._checked or not self._context:
            self.lblOverall.setText(
                "共 {} 个图层，读取成功 {} 个，读取失败 {} 个；尚未执行检查。"
                .format(total, ok_n, bad_n))
            return

        cnt = {}
        for row in self._rows:
            cnt[row.status] = cnt.get(row.status, 0) + 1
        parts = ["共 {} 个图层（读取成功 {}，失败 {}）".format(total, ok_n, bad_n)]
        parts.append("通过 {} 项、警告 {} 项、不兼容 {} 项、检查失败 {} 项".format(
            cnt.get(STATUS_PASS, 0), cnt.get(STATUS_WARNING, 0),
            cnt.get(STATUS_INCOMPAT, 0), cnt.get(STATUS_FAILED, 0)))
        incompat_layers = [v.layer_name for v in self._verdicts
                           if v.status == STATUS_INCOMPAT]
        if incompat_layers:
            shown = "、".join(incompat_layers[:5])
            more = "" if len(incompat_layers) <= 5 else " 等 {} 个".format(
                len(incompat_layers))
            parts.append("存在不兼容项的图层：{}{}，需处理后再拼接".format(shown, more))
        self.lblOverall.setText("；".join(parts) + "。")

    # ==============================================================
    # F06 范围可视化
    # ==============================================================
    def _canvas(self):
        """取当前地图画布；脚本化调用（iface 为 None）时返回 None。"""
        if self.iface is None:
            return None
        try:
            return self.iface.mapCanvas()
        except Exception:  # noqa: BLE001
            return None

    def on_show_extent(self):
        """把各栅格范围画到画布上（只读辅助显示）。"""
        if not self.infos:
            QMessageBox.information(self, "没有数据",
                                    "请先添加要检查的栅格图层或文件。")
            return
        canvas = self._canvas()
        if canvas is None:
            QMessageBox.information(
                self, "没有地图画布",
                "当前环境没有可用的地图画布，无法显示范围。\n"
                "在 QGIS 主窗口中打开本插件即可使用该功能。")
            return

        overlay = ExtentOverlay(self.project, canvas)
        ok, message = overlay.refresh(self.infos, self._verdicts)
        # 保留一个实例句柄，便于"清除"时复用同一对象
        self._overlay = overlay
        self.set_status(message)
        self._update_overlay_hint()
        if not ok:
            QMessageBox.information(self, "无法显示范围", message)

    def on_clear_extent(self):
        """移除插件生成的全部范围辅助图层。"""
        removed = self._overlay.clear()
        canvas = self._canvas()
        if canvas is not None:
            try:
                canvas.refresh()
            except Exception:  # noqa: BLE001 # nosec B110 - 无画布时跳过刷新
                pass
        if removed:
            self.set_status("已移除 {} 个范围辅助图层（原始数据未受影响）。"
                            .format(removed))
        else:
            self.set_status("当前没有需要清除的范围辅助图层。")
        self._update_overlay_hint()

    def _update_overlay_hint(self):
        """在列表下方提示当前画布上有多少个辅助图层。"""
        try:
            count = ExtentOverlay.layer_count(self.project)
        except Exception:  # noqa: BLE001
            count = 0
        if count:
            self.lblOverlayHint.setText(
                "当前地图上有 {} 个范围辅助图层（内存图层，不写入磁盘）。"
                .format(count))
        else:
            self.lblOverlayHint.setText("范围图层仅用于显示，不参与检查计算。")

    # ==============================================================
    # F10 配置保存 / 载入
    # ==============================================================
    def _collect_config(self):
        """把界面当前状态收成一份配置。"""
        return config_from_ui(
            self._enabled_items(),
            self.spnResRelTol.value(),
            self.spnGridTol.value(),
            self.chkAutoRecheck.isChecked())

    def _apply_config(self, cfg):
        """把一份配置写回界面控件。"""
        wanted = set(cfg.items)
        for key, box in self._item_checkboxes():
            box.blockSignals(True)
            box.setChecked(key in wanted)
            box.blockSignals(False)
        for spin, value in ((self.spnResRelTol, cfg.res_rel_tol),
                            (self.spnGridTol, cfg.grid_abs_tol)):
            spin.blockSignals(True)
            spin.setValue(float(value))
            spin.blockSignals(False)
        self.chkAutoRecheck.blockSignals(True)
        self.chkAutoRecheck.setChecked(bool(cfg.auto_recheck))
        self.chkAutoRecheck.blockSignals(False)

    def _apply_saved_config(self):
        """启动时载入上次保存的配置；没有保存过就保持 .ui 里的默认值。"""
        try:
            cfg, is_saved = self._config_store.load()
        except Exception:  # noqa: BLE001 # nosec B110 - 配置损坏时用默认值启动
            return
        if not is_saved:
            self._update_overlay_hint()
            return
        self._apply_config(cfg)
        saved_at = self._config_store.saved_at()
        self.set_status(
            "已载入上次保存的检查配置{}。".format(
                "（{}）".format(saved_at) if saved_at else ""))
        self._update_overlay_hint()

    def on_save_config(self):
        """保存当前检查项与容差（F10）。"""
        cfg = self._collect_config()
        ok, message = self._config_store.save(cfg)
        if ok:
            self.set_status("{}当前设置：{}".format(message, cfg.describe()))
        else:
            QMessageBox.warning(self, "保存失败", message)

    def on_load_config(self):
        """重新载入已保存的配置（F10）。"""
        cfg, is_saved = self._config_store.load()
        if not is_saved:
            QMessageBox.information(
                self, "没有已保存的配置",
                "还没有保存过检查配置。先调好检查项与容差，再点「保存配置」。")
            return
        self._apply_config(cfg)
        self._mark_dirty("已切换检查配置")
        saved_at = self._config_store.saved_at()
        self.set_status("已载入检查配置{}：{}".format(
            "（{}）".format(saved_at) if saved_at else "", cfg.describe()))

    def on_reset_config(self):
        """清除已保存配置并回到默认值（F10）。"""
        ret = QMessageBox.question(
            self, "恢复默认配置",
            "将清除本插件保存的检查项与容差设置，恢复为默认值。\n"
            "（不会影响任何栅格数据）",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        if ret != QMessageBox.StandardButton.Yes:
            return
        ok, message = self._config_store.reset()
        if not ok:
            QMessageBox.warning(self, "恢复失败", message)
            return
        self._apply_config(config_from_ui(
            [key for key, _label in CHECK_ITEMS],
            CheckConfig().res_rel_tol, CheckConfig().grid_abs_tol, True))
        self._mark_dirty("已恢复默认检查配置")
        self.set_status(message)

    # ==============================================================
    # D. 详情
    # ==============================================================
    def _on_result_selected(self):
        has = bool(self.tblResults.selectedItems())
        self.btnDetail.setEnabled(has)

    def on_show_detail(self):
        """显示所选结果行的完整说明，并可定位到对应图层。"""
        items = self.tblResults.selectedItems()
        if not items:
            QMessageBox.information(self, "未选择", "请先选择一行结果。")
            return
        # UI-01：不能直接读 selectedItems()[0] 的 UserRole——用户可能点的是
        # 第 3 列的"本图层值"，那一列没有挂对象。统一回到第 0 列取，
        # 因为完整对象只存在名称列上。
        r = items[0].row()
        anchor = self.tblResults.item(r, 0)
        row = anchor.data(Qt.ItemDataRole.UserRole) if anchor is not None else None
        if row is None:
            return

        info = next((i for i in self.infos if i.key == row.layer_key), None)
        lines = [
            "图层：{}".format(row.layer_name),
            "数据源：{}".format(row.source),
            "",
            "检查项：{}".format(row.item_label),
            "检查状态：{}".format(row.status),
            "",
            "本图层取值：{}".format(row.value or "（无）"),
        ]
        if row.baseline_name:
            lines.append("基准图层：{}".format(row.baseline_name))
            lines.append("基准取值：{}".format(row.baseline_value or "（无）"))
        lines += [
            "",
            "异常原因 / 说明：",
            "  {}".format(row.reason or "（无）"),
            "",
            "判定规则：{}".format(row.rule or "（无）"),
            "所用容差：{}".format(row.tolerance or "（无）"),
        ]
        suggestion = advice.advice_for(row)
        if suggestion:
            lines += ["", "处理建议（仅供参考，插件不会自动改动数据）：",
                      "  " + suggestion]
        if row.detail:
            lines += ["", "补充信息：", row.detail]
        if info is not None and info.notes:
            lines += ["", "读取提示："] + ["  - {}".format(n) for n in info.notes]

        dlg = QMessageBox(self)
        dlg.setWindowTitle("检查详情")
        dlg.setIcon(QMessageBox.Icon.Warning if row.status in (
            STATUS_WARNING, STATUS_INCOMPAT, STATUS_FAILED) else QMessageBox.Icon.Information)
        dlg.setText("\n".join(lines))
        dlg.setStandardButtons(QMessageBox.StandardButton.Ok)

        # 只有来自工程的图层才能定位（文件导入的图层没在工程里）
        can_locate = (info is not None and info.layer_id
                      and self.project.mapLayer(info.layer_id) is not None)
        locate_btn = None
        if can_locate:
            locate_btn = dlg.addButton("定位到该图层", QMessageBox.ButtonRole.ActionRole)
        dlg.exec()
        if locate_btn is not None and dlg.clickedButton() is locate_btn:
            self._locate_layer(info.layer_id)

    def _locate_layer(self, layer_id):
        """在 QGIS 画布里缩放到指定图层（只改显示，不动数据）。"""
        layer = self.project.mapLayer(layer_id)
        if layer is None:
            return
        try:
            canvas = self.iface.mapCanvas()
            canvas.setExtent(layer.extent())
            canvas.refresh()
        except Exception:  # noqa: BLE001 # nosec B110 - 无画布/无界面时静默跳过预览
            pass

    # ==============================================================
    # E. 导出
    # ==============================================================
    def on_export_csv(self):
        """导出 CSV。导出前必须已执行检查。"""
        if not self._checked or self._context is None:
            QMessageBox.information(self, "尚未检查",
                                    "请先执行检查，再导出结果。")
            return

        default_name = report_exporter.default_filename()
        start_dir = os.path.join(self._last_dir() or os.path.expanduser("~"),
                                 default_name)
        path, _ = QFileDialog.getSaveFileName(
            self, "导出检查报告", start_dir,
            "CSV 文件 (*.csv);;所有文件 (*)")
        if not path:
            return
        if not path.lower().endswith(".csv"):
            path += ".csv"
        self._remember_dir(path)

        # 覆盖确认：交给用户决定，不做隐式覆盖（需求 E：导出前提示保存位置）
        overwrite = False
        if os.path.exists(path):
            ret = QMessageBox.question(
                self, "文件已存在",
                "目标文件已存在：\n{}\n\n是否覆盖？".format(path),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
            if ret != QMessageBox.StandardButton.Yes:
                return
            overwrite = True

        ok, message = report_exporter.write_csv(
            path, self.infos, self._rows, self._verdicts, self._context,
            encoding="utf-8-sig", overwrite=overwrite)
        if ok:
            QMessageBox.information(
                self, "导出成功",
                "{}\n\n编码：UTF-8（带 BOM），可直接用 Excel 打开，中文不会乱码。"
                .format(message))
            self.set_status("已导出报告：{}".format(path))
        else:
            QMessageBox.warning(self, "导出失败", message)

    # ==============================================================
    # 辅助
    # ==============================================================
    def _item(self, text):
        """构造一个不可编辑的表格单元。"""
        item = QTableWidgetItem("" if text is None else str(text))
        item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
        return item

    # ---- UI-01：名称列的中间省略 ----
    # 完整文本存放在 UserRole+1（专用角色），显示文本只是它的省略版。
    # 任何逻辑都不读显示文本：结果与图层的关联键始终是 layer_key，
    # 所以省略、拖动、改列宽都不会影响筛选、详情与导出。
    _FULL_TEXT_ROLE = Qt.ItemDataRole.UserRole + 1

    @staticmethod
    def _text_width(table, text):
        """按表格当前字体量出文本像素宽度（不含单元格内边距）。"""
        return table.fontMetrics().horizontalAdvance(text)

    def _elide_for_column(self, table, col, text):
        """把 text 省略到 col 列的可用宽度，保留首尾。"""
        if not text:
            return ""
        # 左右各留 4 px 内边距，避免省略号紧贴边框被裁掉
        avail = table.columnWidth(col) - 12
        return display.elide_middle_to_width(
            text, avail, lambda s: self._text_width(table, s))

    def _fill_name_cell(self, table, row, col, text, tip):
        """填一个"可省略的名称单元格"：显示省略版，记住完整版。"""
        full = "" if text is None else str(text)
        item = self._item(self._elide_for_column(table, col, full))
        item.setData(self._FULL_TEXT_ROLE, full)
        if tip:
            item.setToolTip(tip)
        table.setItem(row, col, item)
        return item

    def _relayout_names(self, table, cols):
        """列宽变化后，按新宽度重算这些列的省略文本。

        只改显示文本，不碰 UserRole 里的对象，也不再查任何数据，
        因此拖动列宽是纯界面操作、零副作用。
        """
        if table.rowCount() == 0:
            return
        try:
            table.blockSignals(True)
            for col in cols:
                for row in range(table.rowCount()):
                    item = table.item(row, col)
                    if item is None:
                        continue
                    full = item.data(self._FULL_TEXT_ROLE)
                    if full is None:
                        full = item.text()
                        item.setData(self._FULL_TEXT_ROLE, full)
                    new_text = self._elide_for_column(table, col, full)
                    if item.text() != new_text:
                        item.setText(new_text)
        finally:
            table.blockSignals(False)

    def _on_layer_header_resized(self, col, _old, _new):
        """待检查列表：只对名称列与路径列做重排，其它列不受影响。"""
        if col in (0, 3):
            self._relayout_names(self.tblLayers, [col])

    def _on_result_header_resized(self, col, _old, _new):
        """结果表：名称列（第 0 列）拖动后重排。"""
        if col == 0:
            self._relayout_names(self.tblResults, [col])

    def _set_busy(self, busy, message=""):
        """进入/退出"忙碌"状态：禁用会改数据的按钮，显示进度条。"""
        self._busy = busy
        for widget in (self.btnAddProjectLayers, self.btnAddFiles,
                       self.btnAddFolder, self.btnRemove, self.btnClear,
                       self.btnRun, self.btnExport, self.btnSelectAllItems,
                       self.btnShowExtent, self.btnClearExtent,
                       self.btnSaveConfig, self.btnLoadConfig,
                       self.btnResetConfig):
            widget.setEnabled(not busy)
        if busy:
            self.progressBar.setVisible(True)
            self.progressBar.setMaximum(0)   # 0/0 = 忙碌指示
        else:
            self.progressBar.setVisible(False)
            self.progressBar.setMaximum(100)
            self.progressBar.setValue(0)
            # 恢复按钮可用性：导出按钮还取决于是否已有结果，
            # 且结果过期时不允许导出（F09）
            self.btnExport.setEnabled(bool(self._checked) and not self._dirty)
        if message:
            self.set_status(message)
        QApplication.processEvents()

    def set_status(self, text):
        """在底部状态行显示一条运行提示。

        为什么不复用 lblOverall：总体结论（多少图层、多少不兼容）是用户
        需要持续看到的结论，而"正在读取…""已导出…"这类是一次性过程提示。
        两者挤在同一个 QLabel 里，过程提示会覆盖掉结论，用户就再也看不到
        总体判断了（这是界面上真实踩到的问题）。
        """
        self.lblStatus.setText(text)

    def _invalidate_result(self):
        """列表变化后旧结果作废，避免"结果与列表不一致"的错觉。"""
        if self._checked:
            self._checked = False
            self._dirty = False
            self._rows = []
            self._verdicts = []
            self._context = None
            self.tblResults.setRowCount(0)
            self.btnExport.setEnabled(False)
        self._update_run_button()
        self._update_empty_hint(0)

    def _last_dir(self):
        """记住上次使用的目录，避免每次都从根目录翻。"""
        try:
            from qgis.core import QgsSettings
            return QgsSettings().value("raster_mosaic_preflight/last_dir", "",
                                       type=str)
        except Exception:  # noqa: BLE001
            return ""

    def _remember_dir(self, path):
        """保存最近目录（文件取所在目录）。"""
        try:
            from qgis.core import QgsSettings
            folder = path if os.path.isdir(path) else os.path.dirname(path)
            if folder:
                QgsSettings().setValue("raster_mosaic_preflight/last_dir", folder)
        except Exception:  # noqa: BLE001 # nosec B110 - 设置写入失败不影响主流程
            pass


def _num(value):
    """数值转简洁字符串（空白表示无值）。"""
    if value is None:
        return ""
    try:
        f = float(value)
    except (TypeError, ValueError):
        return str(value)
    if f == int(f) and abs(f) < 1e15:
        return str(int(f))
    return "{:.10g}".format(f)
