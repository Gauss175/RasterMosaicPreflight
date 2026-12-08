# -*- coding: utf-8 -*-
"""UI-01（长数据名称的界面优化）专项测试。

用法::

    tools\\run_python_qgis.bat tools\\test_ui01.py
    tools\\run_python_qgis.bat tools\\test_ui01.py . sample_data

覆盖范围与"为什么这么测"
------------------------
[1] display 纯函数
    elide_middle 的首尾保留规则、elide_middle_to_width 的像素二分、
    split_path_for_tooltip 的反斜杠与 /vsi* 处理、layer_summary 的各分支。
    这些规则是"长名称能不能分得清"的根本，写成纯函数后可逐条断言，
    不必靠眼睛看截图。

[2] 稳定标识关联
    在临时目录里造出「同名不同目录」「相似前缀」「超长名」「中文+空格」
    四类文件，导入后检查：
      * 列表行数、infos 数量正确；
      * 每个 RasterInfo.key 互不相同（不同目录同名文件不合并）；
      * 检查结果行的 layer_key 全部能反查到 info（没有串行）。

[3] 名称列
    * 待检查表改为 4 列（新增"问题摘要"）；
    * 名称列宽度可被程序拖动（setColumnWidth 后宽度确实改变）；
    * 拖动后显示文本按新宽度重新省略（窄了才是省略版，宽了恢复全名）；
    * 悬停提示含完整名称与完整路径。

[4] 问题摘要列
    检查前显示"未检查"，检查后通过图层显示"通过（N 项）"，
    异常图层显示带检查项名的摘要；完整说明在 tooltip 里。

[5] 回归
    筛选、显式刷新、CSV 导出在长名称场景下仍然正确（导出用完整名称，
    不是省略文本）。
"""
import os
import shutil
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_DEFAULT_PARENT = os.path.dirname(_HERE)
PLUGIN_PARENT = os.path.abspath(sys.argv[1]) if len(sys.argv) > 1 else _DEFAULT_PARENT
SAMPLE_DIR = sys.argv[2] if len(sys.argv) > 2 else os.path.join(_DEFAULT_PARENT, "sample_data")

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, PLUGIN_PARENT)

from qgis.core import QgsApplication  # noqa: E402
from qgis.PyQt.QtCore import Qt  # noqa: E402
from qgis.PyQt.QtWidgets import QApplication  # noqa: E402

FAILS = []


def check(cond, msg):
    if cond:
        print("  PASS  " + msg)
    else:
        FAILS.append(msg)
        print("  FAIL  " + msg)


# ---------------------------------------------------------------------
# 用来制造"长名称"场景的文件名
# ---------------------------------------------------------------------
# 真实 Landsat 命名，改一处产品编号 → 可见差异只在末尾"B1 / B2"
LONG_A = "LC08_L1TP_121043_20250107_20250111_02_T1_B1.TIF"
LONG_B = "LC08_L1TP_121043_20250107_20250111_02_T1_B2.TIF"
# 与本目录 LONG_A 同名，但放在另一个目录里
DUP_NAME = "01_base_utm50.tif"
# 中文 + 空格 + 较长的描述，检查按像素省略时中文不会被切掉扩展名
CN_NAME = "2025年 冬季 拼接用 正射影像 全部波段 最终版 修订二.TIF"


def _prepare_cases(tmp):
    """在临时目录里造出 UI-01 的各类文件名，返回 (路径列表, 说明)。"""
    src_base = os.path.join(SAMPLE_DIR, "01_base_utm50.tif")
    src_match = os.path.join(SAMPLE_DIR, "10_all_match.tif")
    d1 = os.path.join(tmp, "a_dir_long_prefix")
    d2 = os.path.join(tmp, "b_dir_long_prefix")
    d3 = os.path.join(tmp, "中文 目录 带空格")
    for d in (d1, d2, d3):
        os.makedirs(d, exist_ok=True)

    paths = []
    # 相似前缀：同一目录下两个只差波段号的文件
    for name in (LONG_A, LONG_B):
        dst = os.path.join(d1, name)
        shutil.copyfile(src_base, dst)
        paths.append(dst)
    # 同名不同目录：两边都叫 01_base_utm50.tif
    for d in (d1, d2):
        dst = os.path.join(d, DUP_NAME)
        shutil.copyfile(src_base, dst)
        paths.append(dst)
    # 中文 + 空格 + 长名
    dst = os.path.join(d3, CN_NAME)
    shutil.copyfile(src_match, dst)
    paths.append(dst)
    return paths


def main():
    qgs = QgsApplication([], False)
    qgs.initQgis()
    QApplication.instance() or QApplication([])

    from raster_mosaic_preflight import display
    from raster_mosaic_preflight.raster_reader import read_raster
    from raster_mosaic_preflight.raster_checker import CheckConfig, RasterChecker

    # =================================================================
    # [1] display 纯函数
    # =================================================================
    print("\n[1] display 纯函数：首尾省略与提示文字")

    s = LONG_A
    out = display.elide_middle(s, 30)
    check(len(out) <= 30, "elide_middle 结果不超过上限：{} 字".format(len(out)))
    check(out.startswith("LC08_L1TP"), "保留开头传感器/路径前缀：{}".format(out[:10]))
    check(out.endswith(".TIF"), "保留扩展名（末尾）：{}".format(out[-4:]))
    check("B1" in out, "保留波段号：{}".format(out))

    out_b = display.elide_middle(LONG_B, 30)
    check(out != out_b, "仅差波段号的两个长名称省略后仍可区分")
    check(out_b.endswith("_B2.TIF"), "第二个文件尾部保留 B2：{}".format(out_b[-8:]))

    check(display.elide_middle("短名.tif", 30) == "短名.tif", "不超长时原样返回")
    check(display.elide_middle("", 30) == "", "空串原样返回")
    check(display.elide_middle("abcdef", 3) == display.ELLIPSIS,
          "宽度极小时返回单个省略号而不是空串")
    check(display.elide_middle(None, 30) == "", "None 返回空串")

    # 按像素省略：中文比英文宽，同样的像素预算应当出更短的字符数
    cn = CN_NAME
    en = LONG_A
    px_per_char = 10  # 模拟每字符 10 px，让二分有确定结果
    cn_out = display.elide_middle_to_width(cn, 120, lambda t: len(t) * px_per_char)
    en_out = display.elide_middle_to_width(en, 120, lambda t: len(t) * px_per_char)
    check(len(cn_out) <= 12 and len(en_out) <= 12,
          "像素省略：结果宽度不超过预算（{} / {} 字）".format(len(cn_out), len(en_out)))
    check(cn_out.endswith(".TIF"), "中文长名省略后仍保留扩展名：{}".format(cn_out[-6:]))
    wide = display.elide_middle_to_width(cn, 10000, lambda t: len(t) * px_per_char)
    check(wide == cn, "像素预算足够时返回完整文本")
    check(display.elide_middle_to_width(cn, 0, len) == cn, "预算为 0 时不处理")

    def boom(_t):
        raise RuntimeError("measure failed")

    fallback = display.elide_middle_to_width(en, 50, boom)
    check(len(fallback) <= display.DEFAULT_MAX_CHARS,
          "度量函数异常时退回按字符省略，不抛异常")

    folder, base = display.split_path_for_tooltip(r"D:\data\landsat\LC08_B1.TIF")
    check(folder == "D:/data/landsat" and base == "LC08_B1.TIF",
          "反斜杠路径正确拆分：{} | {}".format(folder, base))
    folder, base = display.split_path_for_tooltip("/vsizip/D:/a/b.zip/inner.tif")
    check(folder == "" and base.startswith("/vsizip/"), "/vsi* 虚拟路径不拆目录")
    check(display.split_path_for_tooltip("") == ("", ""), "空数据源返回空二元组")

    tip = display.name_tooltip(LONG_A, r"D:\long\dir\LC08_L1TP_121043_20250107_20250111_02_T1_B1.TIF")
    check("完整名称：" in tip and LONG_A in tip, "提示含完整名称")
    check("D:/long/dir" in tip, "提示含完整目录")
    check("数据源：" in tip, "提示含数据源全路径")

    # layer_summary 分支
    text, status, detail = display.layer_summary(None, [])
    check(text == "未检查" and status == "未检查", "无结论时摘要为『未检查』")
    check(detail, "无结论时仍有说明文字（不留空提示）")

    infos = []
    tmp = tempfile.mkdtemp(prefix="rmp_ui01_")
    try:
        paths = _prepare_cases(tmp)

        # =============================================================
        # [2] 稳定标识关联
        # =============================================================
        print("\n[2] 稳定标识：同名不同目录 / 相似前缀 / 中文空格长名")
        for p in paths:
            infos.append(read_raster(p))
        check(len(infos) == 5, "读取到 5 个文件：{}".format(len(infos)))
        keys = [i.key for i in infos]
        check(len(set(keys)) == len(keys), "5 个 key 互不相同（同名文件未合并）")
        check(all(i.ok for i in infos), "5 个文件全部读取成功")

        dup = [i for i in infos if i.name == DUP_NAME]
        check(len(dup) == 2, "两个同名文件的显示名称相同：{}".format(DUP_NAME))
        check(len({i.key for i in dup}) == 2, "同名文件的 key 仍然不同（靠路径区分）")
        tip_dup = [display.name_tooltip(i.name, i.source) for i in dup]
        check(tip_dup[0] != tip_dup[1], "两个同名文件的悬停提示不同（路径可区分）")
        check("a_dir_long_prefix" in tip_dup[0] and "b_dir_long_prefix" in tip_dup[1],
              "提示里能直接读出所在目录")

        checker = RasterChecker(infos, CheckConfig(), baseline_key=infos[0].key)
        rows, verdicts = checker.run()
        by_key = {i.key: i for i in infos}
        missing = [r.layer_key for r in rows if r.layer_key not in by_key]
        check(not missing, "所有结果行的 layer_key 都能反查到 RasterInfo")
        check(all(r.layer_name for r in rows), "结果行都带名称（供显示）")
        key_of_name = {}
        for r in rows:
            key_of_name.setdefault(r.layer_name, set()).add(r.layer_key)
        multi = {k: v for k, v in key_of_name.items() if len(v) > 1}
        check(DUP_NAME in multi and len(multi[DUP_NAME]) == 2,
              "同名文件在结果里按 key 分成两组，未串行")

        # elide 后仍能反查：拿省略文本当键必然失败，说明关联不依赖显示文本
        elided = display.elide_middle(LONG_A, 20)
        check(elided != LONG_A, "长名称确实被省略（{}）".format(elided))
        check(not any(r.layer_name == elided for r in rows),
              "省略文本不参与任何匹配（结果里仍是完整名称）")

        # layer_summary 在真实数据上
        verdict = verdicts[0]
        text, status, detail = display.layer_summary(verdict, rows, max_chars=42)
        check(text and len(text) <= 42, "真实结论摘要非空且不超长：{}".format(text))
        check(detail.startswith("结论：") or "通过" in detail,
              "摘要的完整说明给出可直接读的结论：{}".format(detail[:20]))

        # =============================================================
        # [3][4] 界面层
        # =============================================================
        print("\n[3] 界面层：4 列表格 / 列宽可拖动 / 省略随宽度重算")
        import raster_mosaic_preflight.ui.main_dialog as MD

        class _Box(object):
            """同上：屏幕上不弹窗，只记录调用。"""

            def __init__(self, *a, **k):
                pass

            def setText(self, t):
                pass

            def setIcon(self, i):
                pass

            def setWindowTitle(self, t):
                pass

            def addButton(self, *a, **k):
                return None

            def exec(self):
                return 0

            def exec_(self):
                return 0

            def clickedButton(self):
                return None

            def setStandardButtons(self, b):
                pass

            Information = Warning = Critical = Question = 0
            Ok = Yes = No = Cancel = 0
            ActionRole = 0
            StandardButton = type("S", (), {"Ok": 0, "Yes": 0, "No": 0, "Cancel": 0})
            Icon = type("I", (), {"Warning": 0, "Information": 0, "Critical": 0,
                                  "Question": 0})
            ButtonRole = type("B", (), {"ActionRole": 0})

        class _Iface(object):
            def mainWindow(self):
                return None

            def mapCanvas(self):
                return None

        real_box = MD.QMessageBox
        MD.QMessageBox = _Box
        try:
            dlg = MD.MainDialog(_Iface())
            check(dlg.tblLayers.columnCount() == 4, "待检查表 4 列（新增问题摘要）")
            headers = [dlg.tblLayers.horizontalHeaderItem(c).text()
                       for c in range(dlg.tblLayers.columnCount())]
            check(headers[1] == "问题摘要", "第 2 列标题为『问题摘要』：{}".format(headers))
            check(headers[3] == "数据源路径", "路径列在最后一列（窗口窄时先牺牲它）：{}".format(headers))

            dlg._add_paths(paths)
            check(dlg.tblLayers.rowCount() == 5, "列表 5 行")

            # 名称列可拖动：程序改列宽后实际宽度跟着变
            dlg.tblLayers.setColumnWidth(0, 400)
            check(dlg.tblLayers.columnWidth(0) == 400, "名称列可被拖宽到 400 px")
            dlg.tblLayers.setColumnWidth(0, 120)
            check(dlg.tblLayers.columnWidth(0) == 120, "名称列可被拖窄到 120 px")

            # 窄列时显示省略版，宽列时恢复全名
            row_long = [r for r, i in enumerate(dlg.infos) if i.name == LONG_A][0]
            item = dlg.tblLayers.item(row_long, 0)
            narrow_text = item.text()
            check(narrow_text != LONG_A, "窄列下长名称被省略：{}".format(narrow_text))
            check(narrow_text.endswith(".TIF"), "省略后仍保留扩展名")
            check(item.data(MD.MainDialog._FULL_TEXT_ROLE) == LONG_A,
                  "完整名称仍完整保存在 UserRole+1")
            dlg.tblLayers.setColumnWidth(0, 900)
            check(dlg.tblLayers.item(row_long, 0).text() == LONG_A,
                  "拖宽后自动恢复完整名称（省略随列宽重算）")
            dlg.tblLayers.setColumnWidth(0, 140)

            tip = dlg.tblLayers.item(row_long, 0).toolTip()
            check(LONG_A in tip, "名称列悬停提示含完整名称")
            check("数据源：" in tip, "名称列悬停提示含完整路径")
            path_tip = dlg.tblLayers.item(row_long, 3).toolTip()
            check(paths[row_long].replace("\\", "/") in path_tip.replace("\\", "/"),
                  "路径列悬停提示含完整路径")

            # 同名文件两行：显示文本相同、tooltip 不同、key 不同
            rows_dup = [r for r, i in enumerate(dlg.infos) if i.name == DUP_NAME]
            check(len(rows_dup) == 2, "同名文件占两行")
            check(dlg.tblLayers.item(rows_dup[0], 0).toolTip()
                  != dlg.tblLayers.item(rows_dup[1], 0).toolTip(),
                  "同名文件两行的提示不同，可区分")

            print("\n[4] 问题摘要列")
            summary_before = [dlg.tblLayers.item(r, 1).text()
                              for r in range(dlg.tblLayers.rowCount())]
            check(all(t == "未检查" for t in summary_before),
                  "检查前摘要列全部为『未检查』：{}".format(summary_before[0]))

            dlg.on_run_check()
            summary_after = [dlg.tblLayers.item(r, 1).text()
                             for r in range(dlg.tblLayers.rowCount())]
            check(any("通过" in t for t in summary_after),
                  "检查后至少一行显示『通过』摘要：{}".format(summary_after[0]))
            check(all(t for t in summary_after), "摘要列无空单元格")
            bad = [t for t in summary_after if t.startswith(("不兼容", "警告", "检查失败"))]
            check(bad, "异常行摘要以状态词开头：{}".format(bad[:1]))
            check(all(("：" in t) for t in bad),
                  "异常摘要带具体检查项名（不只是一个状态词）")
            tip_sum = dlg.tblLayers.item(0, 1).toolTip()
            check("各状态计数" in tip_sum or "结论：" in tip_sum,
                  "摘要列悬停提示含完整说明")

            print("\n[5] 回归：筛选 / 详情 / 导出")
            before_bad = len(dlg._rows)
            dlg.cmbFilter.setCurrentIndex(dlg.cmbFilter.findData("bad"))
            shown = dlg.tblResults.rowCount()
            check(shown <= before_bad, "按异常筛选后行数不增加")
            dlg.cmbFilter.setCurrentIndex(0)
            check(dlg.tblResults.rowCount() == before_bad, "切回全部后行数恢复")

            # 结果表名称列也做省略且完整名在 UserRole+1
            dlg.tblResults.setColumnWidth(0, 80)
            r0 = dlg.tblResults.item(0, 0)
            check(r0.data(MD.MainDialog._FULL_TEXT_ROLE) is not None,
                  "结果表名称列同样保存完整文本")
            check(r0.data(Qt.ItemDataRole.UserRole) is not None,
                  "结果表名称列仍挂着 CheckResult 对象（详情可用）")

            # 详情：选中第 3 列时也能正确定位（以前只挂第 0 列）
            dlg.tblResults.setCurrentCell(0, 3)
            try:
                dlg.on_show_detail()
                detail_ok = True
            except Exception as exc:  # noqa: BLE001
                detail_ok = False
                print("      异常：{}".format(exc))
            check(detail_ok, "选中非名称列时『显示详情』不报错")

            # 导出：CSV 里必须是完整名称。
            # 不走 on_export_csv（它会弹保存对话框），直接调导出器，
            # 但数据全部取自对话框当前状态，等于验证了"导出用的不是省略文本"。
            from raster_mosaic_preflight import report_exporter
            csv_path = os.path.join(tmp, "ui01_export.csv")
            ok, msg = report_exporter.write_csv(
                csv_path, dlg.infos, dlg._rows, dlg._verdicts, dlg._context,
                encoding="utf-8-sig", overwrite=True)
            check(ok, "CSV 导出成功：{}".format(msg))
            check(os.path.isfile(csv_path), "CSV 已生成")
            with open(csv_path, "rb") as fh:
                raw = fh.read()
            text = raw.decode("utf-8-sig", "replace")
            check(LONG_A in text, "CSV 中图层名称是完整名称而非省略文本")
            check(display.ELLIPSIS not in text, "CSV 中不含省略号（导出不受截断影响）")
            check(CN_NAME in text, "中文长名在 CSV 中完整保留")

            dlg.close()
        finally:
            MD.QMessageBox = real_box
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print("\n" + "=" * 60)
    if FAILS:
        print("失败 {} 项:".format(len(FAILS)))
        for f in FAILS:
            print("  - " + f)
        return 1
    print("全部检查项通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
