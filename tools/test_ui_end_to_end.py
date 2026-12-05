# -*- coding: utf-8 -*-
"""界面端到端冒烟测试（无需人工点鼠标）。

做的事情：
    1. 以 offscreen 平台创建 QApplication（不弹真窗口）
    2. 用 uic 加载 ui/main_dialog.ui，构造 MainDialog
    3. 通过真实回调 on_add_files / _add_paths 加入样例数据
    4. 调用 on_run_check（真实按钮回调）
    5. 校验结果表行数、状态配色、总体结论文案
    6. 直接调用报告导出，校验 CSV 能落地且含中文
    7. 校验 add / remove / clear / 重复添加 / 空列表等分支

存在的意义：算法层已验证通过，但界面层的控件名写错、信号没连上、
列表与结果不同步这类问题只有真正把窗口建起来才能发现。
"""
import os
import sys
import tempfile

PLUGIN_PARENT = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else ".")
SAMPLE_DIR = sys.argv[2] if len(sys.argv) > 2 else os.path.join(
    os.path.dirname(PLUGIN_PARENT), "sample_data")

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, PLUGIN_PARENT)

from qgis.PyQt.QtWidgets import QApplication  # noqa: E402
from qgis.PyQt.QtWidgets import QMessageBox as _REAL_MSGBOX  # noqa: E402
from qgis.core import QgsApplication  # noqa: E402


# ---------------------------------------------------------------------
# QMessageBox 桩：offscreen 模式下真实弹窗会阻塞测试进程（模态循环等
# 待用户点击）。这里整体替换成记录器，既能让流程继续，又能校验
# "是否按预期弹出了提示"，比真实点击更可控。
# ---------------------------------------------------------------------
import raster_mosaic_preflight.ui.main_dialog as MD  # noqa: E402


def _fallback_attr(name):
    """取真实 QMessageBox 上的属性；取不到才报错。"""
    if _REAL_MSGBOX is not None:
        try:
            return getattr(_REAL_MSGBOX, name)
        except AttributeError:
            pass
    raise AttributeError(
        "QMessageBox 桩与真实类都没有属性 {!r}".format(name))


class _MsgBoxMeta(type):
    """让类属性访问（_FakeMsgBox.Information）回退到真实 QMessageBox。

    界面代码用的是 QMessageBox.Warning 这类类属性访问，类字典里找不到时
    走元类的 __getattr__，实例的 __getattr__ 不参与。
    """

    def __getattr__(cls, name):
        return _fallback_attr(name)


class _FakeMsgBox(object, metaclass=_MsgBoxMeta):
    """记录所有弹窗调用，并按预设返回 Yes/Ok。

    枚举常量不要在这里硬编码一份"副本"：界面代码用到的常量（Information /
    Informational / ActionRole / ...）会随 Qt 版本和代码改动变化，手抄一份
    迟早漏项，表现为 AttributeError 而不是测试失败。这里改为优先从真实
    QMessageBox 取，取不到才用兜底值，桩就永远不会因为缺常量而崩。
    """

    calls = []
    answer = True          # True -> 相当于用户点 Yes / Ok

    # 兜底值（真 QMessageBox 上都能取到，这里只是保证类定义阶段不报错）
    Information = "information"
    Warning = "warning"
    Critical = "critical"
    Question = "question"
    Yes = 16384
    No = 65536
    Ok = 1024
    ActionRole = 2
    StandardButtons = None

    def __init__(self, *a, **kw):
        self._buttons = []
        self._clicked = None

    # -- 静态便捷方法（界面代码主要用这些）--------------------------
    @classmethod
    def information(cls, parent, title, text, *a, **kw):
        cls.calls.append((cls.Information, title, text))
        return cls.Ok

    @classmethod
    def warning(cls, parent, title, text, *a, **kw):
        cls.calls.append((cls.Warning, title, text))
        return cls.Ok

    @classmethod
    def critical(cls, parent, title, text, *a, **kw):
        cls.calls.append((cls.Critical, title, text))
        return cls.Ok

    @classmethod
    def question(cls, parent, title, text, buttons=None, default=None):
        cls.calls.append((cls.Question, title, text))
        return cls.Yes if cls.answer else cls.No

    # -- 实例式用法（详情弹窗）-------------------------------------
    def setWindowTitle(self, t):
        pass

    def setIcon(self, i):
        pass

    def setText(self, t):
        self._text = t

    def setStandardButtons(self, b):
        pass

    def addButton(self, text, role):
        self._buttons.append(text)
        return text

    def exec_(self):
        type(self).calls.append((type(self).Information, "详情", self._text))
        return 0

    def clickedButton(self):
        return None

    # -- 未知属性一律回退到真实 QMessageBox --------------------------
    def __getattr__(self, name):
        """实例上没写的属性回退到真实 QMessageBox。"""
        return _fallback_attr(name)


MD.QMessageBox = _FakeMsgBox

FAILS = []


def check(cond, msg):
    if cond:
        print("  PASS  " + msg)
    else:
        FAILS.append(msg)
        print("  FAIL  " + msg)


class FakeIface(object):
    """最小 iface 替身：界面只用到 mainWindow / mapCanvas。"""

    def mainWindow(self):
        return None

    def mapCanvas(self):
        return None


def main():
    qgs = QgsApplication([], False)
    qgs.initQgis()
    app = QApplication.instance() or QApplication([])

    from raster_mosaic_preflight.ui.main_dialog import MainDialog
    from raster_mosaic_preflight.raster_checker import (
        STATUS_INCOMPAT, STATUS_FAILED, STATUS_PASS, STATUS_WARNING)

    print("\n[1] 构造对话框")
    dlg = MainDialog(FakeIface())
    check(dlg is not None, "MainDialog 构造成功")
    check(dlg.tblLayers.columnCount() == 3, "待检查表 3 列")
    check(dlg.tblResults.columnCount() == 6, "结果表 6 列")
    check(dlg.tblInfo.columnCount() == 14, "基础信息表 14 列")
    check(dlg.btnExport.isEnabled() is False, "初始状态导出按钮禁用")
    check("尚未" in dlg.lblOverall.text(), "初始总体提示为『尚未…』")

    print("\n[2] 加入样例数据（含损坏文件与中文空格路径）")
    names = sorted(os.listdir(SAMPLE_DIR))
    paths = [os.path.join(SAMPLE_DIR, n) for n in names if n.lower().endswith(".tif")]
    sub = os.path.join(SAMPLE_DIR, "中文 目录")
    if os.path.isdir(sub):
        paths += [os.path.join(sub, n) for n in sorted(os.listdir(sub))
                  if n.lower().endswith(".tif")]
    dlg._add_paths(paths)
    check(dlg.tblLayers.rowCount() == len(paths),
          "列表行数={} 与加入文件数={} 一致".format(dlg.tblLayers.rowCount(), len(paths)))
    okn = len([i for i in dlg.infos if i.ok])
    check(okn == len(paths) - 1, "读取成功 {} 个、失败 1 个（损坏文件）".format(okn))

    print("\n[3] 重复添加应被跳过")
    before = len(dlg.infos)
    dlg._add_paths(paths)
    check(len(dlg.infos) == before, "重复添加未增加条目（{} 条）".format(before))

    print("\n[4] 基准下拉框")
    check(dlg.cmbBaseline.count() == okn,
          "基准候选数={} 等于可读图层数={}".format(dlg.cmbBaseline.count(), okn))
    baseline_name = dlg.cmbBaseline.currentText()
    check("01_base_utm50" in baseline_name, "默认基准为第一个可读图层：{}".format(baseline_name))

    print("\n[5] 执行检查")
    dlg.on_run_check()
    check(dlg._checked is True, "已标记为已检查")
    check(dlg.btnExport.isEnabled() is True, "检查后导出按钮可用")
    check(len(dlg._rows) > 0, "产生 {} 条检查结果".format(len(dlg._rows)))
    check(dlg.tblResults.rowCount() == len(dlg._rows),
          "结果表行数={} 等于结果数={}".format(dlg.tblResults.rowCount(), len(dlg._rows)))
    check(dlg.tblResults.rowCount() > 0, "结果表已填充")
    check(len(dlg.tblInfo.item(0, 0).text()) > 0, "基础信息表已填充")

    # 列 2 是状态列，必须带上背景色（配色正确性）
    colored = 0
    for r in range(dlg.tblResults.rowCount()):
        it = dlg.tblResults.item(r, 2)
        if it is not None and it.background().color().isValid():
            colored += 1
    check(colored == dlg.tblResults.rowCount(), "全部 {} 行状态列有配色".format(colored))

    print("\n[6] 过滤功能")
    total = dlg.tblResults.rowCount()
    dlg.cmbFilter.setCurrentIndex(dlg.cmbFilter.findData("bad"))
    bad = dlg.tblResults.rowCount()
    check(0 < bad < total, "『仅异常项』过滤后 {} 行（全部 {} 行）".format(bad, total))
    dlg.cmbFilter.setCurrentIndex(dlg.cmbFilter.findData(STATUS_INCOMPAT))
    inc = dlg.tblResults.rowCount()
    check(0 < inc <= bad, "『仅不兼容』过滤后 {} 行".format(inc))
    dlg.cmbFilter.setCurrentIndex(0)
    check(dlg.tblResults.rowCount() == total, "恢复『全部』后行数复原")

    print("\n[7] 详情弹窗内容（不弹窗，直接校验取数逻辑）")
    bad_rows = [r for r in dlg._rows if r.status == STATUS_INCOMPAT]
    check(len(bad_rows) > 0, "存在不兼容行可查看详情")
    sample = bad_rows[0]
    check(bool(sample.reason), "不兼容行带有原因文本")
    check(bool(sample.rule), "不兼容行带有判定规则")
    check(bool(sample.tolerance), "不兼容行带有容差说明")

    print("\n[8] 总体结论文案")
    txt = dlg.lblOverall.text()
    check("共" in txt and "通过" in txt and "不兼容" in txt, "总体结论包含计数：{}".format(txt[:80]))
    check("拼接失败" not in txt, "总体结论未使用『拼接失败』这类绝对表述")

    print("\n[9] 导出 CSV")
    out = os.path.join(tempfile.gettempdir(), "预检查 报告.csv")
    if os.path.exists(out):
        os.remove(out)
    # 直接走界面自己的导出逻辑（与点按钮同一条路径），只是跳过文件对话框
    from raster_mosaic_preflight import report_exporter
    check(dlg._context is not None, "检查后已生成报告上下文")
    ok, msg = report_exporter.write_csv(out, dlg.infos, dlg._rows,
                                        dlg._verdicts, dlg._context,
                                        overwrite=True)
    check(ok, "导出成功：{}".format(msg))
    check(os.path.exists(out) and os.path.getsize(out) > 500,
          "CSV 已写入且非空 ({} 字节)".format(
              os.path.getsize(out) if os.path.exists(out) else -1))
    if os.path.exists(out):
        raw = open(out, "rb").read()
        check(raw[:3] == b"\xef\xbb\xbf", "CSV 带 UTF-8 BOM（Excel 中文不乱码）")
        text = raw.decode("utf-8-sig")
        for kw in ("检查时间", "基准图层", "异常原因", "中文"):
            check(kw in text, "CSV 含『{}』".format(kw))
        check(dlg.infos[0].name in text, "CSV 含图层名 {}".format(dlg.infos[0].name))

    print("\n[10] 覆盖保护")
    ok2, msg2 = report_exporter.write_csv(out, dlg.infos, dlg._rows,
                                          dlg._verdicts, dlg._context,
                                          overwrite=False)
    check(ok2 is False and "已存在" in msg2, "未允许覆盖时拒绝写入：{}".format(msg2))

    print("\n[11] 移除 / 清空")
    dlg.tblLayers.selectRow(0)
    n0 = len(dlg.infos)
    dlg.on_remove_selected()
    check(len(dlg.infos) == n0 - 1, "移除一行后剩 {} 条".format(len(dlg.infos)))
    check(dlg._checked is False, "移除后旧结果被作废")
    check(dlg.btnExport.isEnabled() is False, "移除后导出按钮禁用")
    dlg.on_clear()   # 确认框已用桩替换，回答 Yes
    check(dlg.tblLayers.rowCount() == 0, "清空后列表为空")
    check(dlg.cmbBaseline.isEnabled() is False, "清空后基准下拉框禁用")

    print("\n[12] 空列表执行检查（应友好提示而非崩溃）")
    try:
        dlg.on_run_check()
        check(True, "空列表执行检查未抛异常")
    except Exception as exc:  # noqa: BLE001
        check(False, "空列表执行检查抛异常: {}".format(exc))

    print("\n[13] 全部读取失败时的处理")
    from raster_mosaic_preflight.raster_reader import read_raster
    bad = read_raster(os.path.join(SAMPLE_DIR, "09_corrupt.tif"))
    dlg.infos = [bad]
    dlg._refresh_layer_table()
    check(dlg.cmbBaseline.isEnabled() is False, "无可读图层时基准下拉框禁用")
    try:
        dlg.on_run_check()
        check(True, "全部失败时执行检查未抛异常")
    except Exception as exc:  # noqa: BLE001
        check(False, "全部失败时抛异常: {}".format(exc))

    # 清理
    dlg.close()
    qgs.exitQgis()

    print("\n" + "=" * 60)
    if FAILS:
        print("失败 {} 项:".format(len(FAILS)))
        for f in FAILS:
            print("  - " + f)
    else:
        print("全部检查项通过")
    print("=" * 60)
    return 1 if FAILS else 0


if __name__ == "__main__":
    sys.exit(main())
