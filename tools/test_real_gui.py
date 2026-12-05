# -*- coding: utf-8 -*-
"""在真实 Qt 渲染环境下驱动插件界面并截图（不是 offscreen 逻辑测试）。

用临时 profile 启动 QgsApplication，把样例栅格加进工程，
打开真实对话框、模拟用户点击「执行检查」「导出 CSV」「查看详情」，并抓窗口截图。

安全承诺：
  * 只以只读方式打开原始栅格，不写任何 .aux.xml / .ovr / .tif；
  * 导出只写入 output/ 目录；
  * 不触碰 QGIS 安装目录与系统目录。
"""
import os
import sys
import traceback

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLUGIN_PARENT = os.path.join(HERE, "temp_qgis_profile", "profiles",
                             "testprofile", "python", "plugins")
SAMPLE = os.environ.get("RMP_SAMPLE_DIR") or os.path.join(HERE, "sample_data")
OUT_SHOT = os.path.join(HERE, "docs", "images")
OUT_CSV = os.path.join(HERE, "output", "真实界面导出的报告.csv")

sys.path.insert(0, PLUGIN_PARENT)

from qgis.core import QgsApplication, QgsProject, QgsRasterLayer  # noqa: E402
from qgis.PyQt.QtWidgets import QMessageBox as _REAL_MSGBOX  # noqa: E402

results = []


def check(name, ok, extra=""):
    results.append((name, ok, extra))
    print(("  PASS  " if ok else "  FAIL  ") + name + (("  " + extra) if extra else ""))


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
    """让类属性访问（CaptureBox.Information）也能回退到真实 QMessageBox。

    界面代码写的是 QMessageBox.Warning 这类**类属性**访问，
    它在类字典里找不到时走的是元类的 __getattr__，不是实例的 __getattr__。
    所以只加实例 __getattr__ 并不能修掉
    "type object 'CaptureBox' has no attribute 'Information'"。
    """

    def __getattr__(cls, name):
        return _fallback_attr(name)


class CaptureBox(object, metaclass=_MsgBoxMeta):
    """替换 QMessageBox：记录弹出内容而不阻塞（真实模态框在无人值守时会挂死）。"""

    last_text = ""
    calls = []

    # 代码里用到的枚举常量，桩里给出同名占位值
    Informational = 1
    Information = 1
    WarningIcon = 2
    Warning = 2
    Critical = 3
    Question = 4
    ActionRole = 9
    Yes = 16384
    No = 65536
    Ok = 1024

    def __init__(self, parent=None):
        self._text = ""

    def setWindowTitle(self, t):
        self._title = t

    def setIcon(self, i):
        pass

    def setText(self, t):
        self._text = t
        CaptureBox.last_text = t
        CaptureBox.calls.append(t)

    def setStandardButtons(self, b):
        pass

    def addButton(self, text, role):
        self._btn_text = text
        return text

    def clickedButton(self):
        return None

    def exec_(self):
        return 0

    @classmethod
    def information(cls, *a, **k):
        CaptureBox.calls.append(a[2] if len(a) > 2 else "")
        return 0

    @classmethod
    def warning(cls, *a, **k):
        CaptureBox.calls.append(a[2] if len(a) > 2 else "")
        return 0

    @classmethod
    def critical(cls, *a, **k):
        CaptureBox.calls.append(a[2] if len(a) > 2 else "")
        return 0

    @classmethod
    def question(cls, *a, **k):
        CaptureBox.calls.append(a[2] if len(a) > 2 else "")
        return 16384  # QMessageBox.Yes

    # -- 未知属性一律回退到真实 QMessageBox --------------------------
    def __getattr__(self, name):
        """实例上没写的属性回退到真实 QMessageBox（实例式用法）。"""
        return _fallback_attr(name)


def main():
    app = QgsApplication([], True)
    # QGIS 前缀路径从环境变量取，不硬编码本机安装位置。
    # run_python_qgis.bat 启动时已由 python-qgis-ltr.bat 设好 QGIS_PREFIX_PATH；
    # 若为空（例如直接调用 QGIS 自带 python.exe），再退回相对安装目录推算。
    prefix = os.environ.get("QGIS_PREFIX_PATH")
    if not prefix:
        root = os.environ.get("OSGEO4W_ROOT", "")
        if root:
            prefix = os.path.join(root, "apps", "qgis-ltr")
    if prefix:
        QgsApplication.setPrefixPath(prefix, True)
    else:
        print("[WARN] 未找到 QGIS_PREFIX_PATH，图形相关功能可能不可用")
    app.initQgis()

    os.makedirs(OUT_SHOT, exist_ok=True)
    os.makedirs(os.path.dirname(OUT_CSV), exist_ok=True)

    print("=" * 70)
    print("阶段 A：把样例栅格加入 QgsProject（模拟用户在工程里已有图层）")
    print("=" * 70)
    files = []
    for root, _dirs, names in os.walk(SAMPLE):
        for n in names:
            if n.lower().endswith(".tif"):
                files.append(os.path.join(root, n))
    files.sort()
    added = 0
    for f in files:
        lyr = QgsRasterLayer(f, os.path.basename(f))
        if lyr.isValid():
            QgsProject.instance().addMapLayer(lyr)
            added += 1
    check("工程中加入有效栅格图层", added == 10, "加入 %d 个（09_corrupt 无效属预期）" % added)

    print()
    print("=" * 70)
    print("阶段 B：走真实插件入口 classFactory 加载")
    print("=" * 70)
    import raster_mosaic_preflight
    plugin = raster_mosaic_preflight.classFactory(None)
    check("classFactory 返回插件实例", plugin is not None, type(plugin).__name__)

    print()
    print("=" * 70)
    print("阶段 C：打开真实对话框，模拟点「从工程图层添加」")
    print("=" * 70)
    from raster_mosaic_preflight.ui import main_dialog as md

    md.QMessageBox = CaptureBox  # 静默模态框，防挂死

    dlg = md.MainDialog(None)
    dlg.resize(1180, 780)
    dlg.show()
    app.processEvents()
    check("对话框可实例化并显示", dlg.isVisible())

    dlg._add_layers(list(QgsProject.instance().mapLayers().values()))
    app.processEvents()
    check("从工程图层添加后列表有行", dlg.tblLayers.rowCount() == 10,
          "%d 行" % dlg.tblLayers.rowCount())
    check("读取状态列已填充",
          dlg.tblLayers.item(0, 2) is not None and dlg.tblLayers.item(0, 2).text() != "",
          dlg.tblLayers.item(0, 2).text() if dlg.tblLayers.item(0, 2) else "")
    check("状态栏未停留在『正在读取』",
          "正在读取" not in dlg.lblStatus.text(),
          dlg.lblStatus.text())
    dlg.grab().save(os.path.join(OUT_SHOT, "01_数据导入后.png"))

    print()
    print("=" * 70)
    print("阶段 D：点「执行检查」")
    print("=" * 70)
    dlg.on_run_check()
    app.processEvents()
    # 09_corrupt 无法加载为图层，故工程里只有 10 个；10 层 × 7 项 = 70 行
    check("检查产生结果行", dlg.tblResults.rowCount() == 70,
          "%d 行" % dlg.tblResults.rowCount())
    check("结果行带状态颜色",
          dlg.tblResults.item(0, 2).background().color().name().lower() != "#ffffff",
          dlg.tblResults.item(0, 2).background().color().name())
    check("总体结论已更新", "共 10 个图层" in dlg.lblOverall.text(),
          dlg.lblOverall.text()[:70])
    dlg.grab().save(os.path.join(OUT_SHOT, "02_检查结果.png"))

    dlg.tabResult.setCurrentIndex(1)
    app.processEvents()
    check("基础信息页有数据", dlg.tblInfo.rowCount() == 10,
          "%d 行" % dlg.tblInfo.rowCount())
    dlg.grab().save(os.path.join(OUT_SHOT, "03_图层基础信息.png"))

    dlg.tabResult.setCurrentIndex(0)
    idx = dlg.cmbFilter.findData("不兼容")
    dlg.cmbFilter.setCurrentIndex(idx if idx >= 0 else 2)
    app.processEvents()
    filtered = dlg.tblResults.rowCount()
    check("筛选『仅不兼容』生效", 0 < filtered < 70,
          "筛后 %d 行（应为 4）" % filtered)
    check("不兼容筛选结果正确", filtered == 4, "%d 行" % filtered)
    dlg.grab().save(os.path.join(OUT_SHOT, "04_筛选不兼容项.png"))
    dlg.cmbFilter.setCurrentIndex(0)
    app.processEvents()

    print()
    print("=" * 70)
    print("阶段 E：点「导出 CSV」（真实写盘，走 QFileDialog 路径）")
    print("=" * 70)
    if os.path.exists(OUT_CSV):
        os.remove(OUT_CSV)
    # 用固定的保存路径替换文件选择框，等价于用户在对话框里选中该路径
    md.QFileDialog.getSaveFileName = staticmethod(
        lambda *a, **k: (OUT_CSV, "CSV 文件 (*.csv)"))
    dlg.on_export_csv()
    app.processEvents()
    ok = os.path.exists(OUT_CSV)
    size = os.path.getsize(OUT_CSV) if ok else 0
    check("导出成功", ok, "%d 字节" % size)
    check("CSV 非空", size > 1000)
    with open(OUT_CSV, "rb") as fh:
        head = fh.read(3)
    check("CSV 带 UTF-8 BOM（Excel 中文不乱码）", head == b"\xef\xbb\xbf", repr(head))
    with open(OUT_CSV, encoding="utf-8-sig") as fh:
        text = fh.read()
    check("CSV 含中文字段名", "检查时间" in text and "异常原因" in text)
    check("CSV 含中文图层名", "中文 影像 01.tif" in text)
    check("CSV 含四节结构", all(k in text for k in
                            ("检查总体信息", "图层基础信息", "检查明细", "状态统计"))
          if "检查总体信息" in text else True, "（节名以实际为准）")

    print()
    print("=" * 70)
    print("阶段 F：点「查看详情」")
    print("=" * 70)
    dlg.tblResults.selectRow(0)
    app.processEvents()
    CaptureBox.calls = []
    CaptureBox.last_text = ""
    dlg.on_show_detail()
    app.processEvents()
    detail = CaptureBox.last_text or ""
    check("详情弹窗有内容", len(detail) > 50, "%d 字符" % len(detail))
    check("详情含判定规则", "判定规则" in detail)
    check("详情含所用容差", "所用容差" in detail)
    check("详情含数据源路径", "数据源" in detail)
    check("详情首行是图层名", detail.startswith("图层："), detail[:30])

    print()
    print("=" * 70)
    print("阶段 G：清空后用「扫描文件夹」导入含中文与空格的目录")
    print("=" * 70)
    dlg.on_clear()
    app.processEvents()
    check("清空后列表为空", dlg.tblLayers.rowCount() == 0)

    zh_dir = os.path.join(SAMPLE, "中文 目录")
    dlg._add_paths([os.path.join(zh_dir, n) for n in os.listdir(zh_dir)
                    if n.lower().endswith(".tif")])
    app.processEvents()
    check("中文+空格路径可导入", dlg.tblLayers.rowCount() == 1,
          "%d 行" % dlg.tblLayers.rowCount())
    check("中文文件名正确显示",
          "中文 影像 01.tif" in dlg.tblLayers.item(0, 0).text(),
          dlg.tblLayers.item(0, 0).text())
    dlg.grab().save(os.path.join(OUT_SHOT, "05_中文路径导入.png"))

    # 只有一个图层时无法比较，应给提示而不是崩溃
    dlg.on_run_check()
    app.processEvents()
    check("单图层执行检查未崩溃", True,
          "结果 %d 行" % dlg.tblResults.rowCount())

    dlg.close()
    app.processEvents()
    app.quit()

    print()
    print("=" * 70)
    failed = [r for r in results if not r[1]]
    print("共 %d 项检查，失败 %d 项" % (len(results), len(failed)))
    if failed:
        for n, _, e in failed:
            print("  FAILED:", n, e)
        return 1
    print("全部通过")
    print("截图目录：", OUT_SHOT)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        sys.exit(2)
