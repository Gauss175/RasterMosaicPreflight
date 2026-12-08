# -*- coding: utf-8 -*-
"""为 UI-01 生成"长名称列表"演示截图。

用法::

    tools\\run_python_qgis.bat tools\\make_ui01_screenshots.py

做四件事，分别存一张 PNG 到 docs/images/：
    01  长名称导入后（名称列窄，中间省略）
    02  名称列拖宽后（恢复全名）
    03  检查完成后的"问题摘要"列
    04  同名不同目录的两行 + 悬停提示要点（用 tooltip 文本输出，截图只作辅助）

临时目录建在系统 temp 下，跑完即删；样例数据由 sample_data 复制而来，
不修改任何原始文件。
"""
import os
import shutil
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_PARENT = os.path.dirname(_HERE)
sys.path.insert(0, _PARENT)

# 刻意**不**设置 QT_QPA_PLATFORM=offscreen：offscreen 平台缺少字体目录，
# 截出来的窗口是一片空白灰框（Qt 报 "Cannot find font directory"），
# 对汇报没有意义。这里用真实平台但把窗口 grab 成图片，不会弹给用户。
# 不设置 offscreen 的代价是本机会短暂创建窗口对象，进程结束即释放。


from qgis.core import QgsApplication  # noqa: E402
from qgis.PyQt.QtWidgets import QApplication  # noqa: E402

SAMPLE_DIR = os.path.join(_PARENT, "sample_data")
OUT_DIR = os.path.join(_PARENT, "docs", "images")


class _Box(object):
    Information = Warning = Critical = Question = 0
    Ok = Yes = No = Cancel = 0
    ActionRole = 0
    StandardButton = type("S", (), {"Ok": 0, "Yes": 0, "No": 0, "Cancel": 0})
    Icon = type("I", (), {"Warning": 0, "Information": 0, "Critical": 0, "Question": 0})
    ButtonRole = type("B", (), {"ActionRole": 0})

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


class _Iface(object):
    def mainWindow(self):
        return None

    def mapCanvas(self):
        return None


def _demo_root():
    """挑选一个"中性"的临时目录。

    截图会公开发布，里面会出现完整的目录路径。用系统的 %TEMP% 会把
    `C:\\Users\\<用户名>\\AppData\\...` 拍进图里，等于公开本机用户名，
    所以这里优先用盘符下的短路径；都不存在才退回系统临时目录。
    """
    for base in ("D:\\demo_data", "E:\\demo_data", tempfile.gettempdir()):
        if not os.path.isdir(base):
            try:
                os.makedirs(base, exist_ok=True)
            except OSError:
                continue
        probe = os.path.join(base, "ui01_probe")
        try:
            os.makedirs(probe, exist_ok=True)
            os.rmdir(probe)
        except OSError:
            continue
        return os.path.join(base, "RMP_UI01_演示数据")
    return tempfile.mkdtemp(prefix="rmp_ui01_shot_")


def _prepare(tmp):
    """造一组"真实世界里会遇到的长名称"。"""
    src_base = os.path.join(SAMPLE_DIR, "01_base_utm50.tif")
    src_warn = os.path.join(SAMPLE_DIR, "03_res_20m.tif")
    d_a = os.path.join(tmp, "Landsat_2025_冬季_项目A")
    d_b = os.path.join(tmp, "备份盘_Landsat_2025_冬季_项目A")
    for d in (d_a, d_b):
        os.makedirs(d, exist_ok=True)

    names = [
        (d_a, "LC08_L1TP_121043_20250107_20250111_02_T1_B1.TIF", src_base),
        (d_a, "LC08_L1TP_121043_20250107_20250111_02_T1_B2.TIF", src_base),
        (d_a, "LC08_L1TP_121043_20250107_20250111_02_T1_B3.TIF", src_warn),
        # 同名不同目录
        (d_a, "01_base_utm50.tif", src_base),
        (d_b, "01_base_utm50.tif", src_base),
        # 中文 + 空格 + 超长
        (d_a, "2025年 冬季 拼接用 正射影像 全部波段 最终版 修订二.TIF", src_base),
    ]
    paths = []
    for folder, name, src in names:
        dst = os.path.join(folder, name)
        shutil.copyfile(src, dst)
        paths.append(dst)
    return paths


def main():
    # 与 test_real_gui.py 一致：带 GUI 初始化，前缀路径从环境取，不硬编码。
    app = QgsApplication([], True)
    prefix = os.environ.get("QGIS_PREFIX_PATH")
    if not prefix:
        root = os.environ.get("OSGEO4W_ROOT", "")
        if root:
            prefix = os.path.join(root, "apps", "qgis-ltr")
    if prefix:
        QgsApplication.setPrefixPath(prefix, True)
    app.initQgis()
    if QApplication.instance() is None:
        QApplication([])

    import raster_mosaic_preflight.ui.main_dialog as MD

    real = MD.QMessageBox
    MD.QMessageBox = _Box
    tmp = _demo_root()
    try:
        paths = _prepare(tmp)
        dlg = MD.MainDialog(_Iface())
        dlg.resize(1280, 820)
        dlg.show()
        app.processEvents()

        dlg._add_paths(paths)
        app.processEvents()

        os.makedirs(OUT_DIR, exist_ok=True)

        # 01：窄名称列 → 中间省略（110 px 只够放下头尾各几个字符）
        dlg.tblLayers.setColumnWidth(0, 110)
        app.processEvents()
        dlg.grab().save(os.path.join(OUT_DIR, "06_UI01_长名称_中间省略.png"))

        # 02：拖宽 → 全名。真实场景里用户会顺手把左侧面板也拖宽，
        # 否则 300 px 的名称列会把路径列挤出可视区、出现横向滚动条。
        # 真实场景：用户先把窗口拉宽、再拖名称列，否则 1280 px 下左侧
        # 放不下 44 字符的 Landsat 全名（实测需约 520 px）。
        dlg.resize(1520, 820)
        dlg.splitterMain.setSizes([1010, 470])
        app.processEvents()
        # 500 px 才放得下 47 字符的 Landsat 全名；此时路径列收缩到最小
        # 60 px（可以悬停查看），名称/摘要/状态三列都完整可见
        dlg.tblLayers.setColumnWidth(0, 500)
        # 右侧结果表有最小宽度，左面板最多只能拉到约 800 px；500+200+84
        # 会超出可视宽度 767 px，所以演示"拖宽"时把摘要列临时收窄。
        # 用户实际用的时候，这两列哪个优先完全由自己决定。
        dlg.tblLayers.setColumnWidth(1, 110)
        dlg.tblLayers.setColumnWidth(3, 74)
        app.processEvents()
        dlg.grab().save(os.path.join(OUT_DIR, "07_UI01_名称列拖宽_显示全名.png"))
        dlg.resize(1280, 820)

        # 03：检查完成 → 问题摘要列（复位左面板与名称列，回到默认观感）
        dlg.splitterMain.setSizes([542, 699])
        app.processEvents()
        dlg.tblLayers.setColumnWidth(0, 130)
        dlg.tblLayers.setColumnWidth(1, 200)
        dlg.tblLayers.setColumnWidth(3, 90)
        dlg.on_run_check()
        app.processEvents()
        dlg.grab().save(os.path.join(OUT_DIR, "08_UI01_问题摘要列.png"))

        # 把关键 tooltip 文本打出来，便于核对提示内容
        print("\n悬停提示样例（第 1 行名称列）：")
        print("  " + dlg.tblLayers.item(0, 0).toolTip().replace("\n", "\n  "))
        print("\n问题摘要样例：")
        for r in range(dlg.tblLayers.rowCount()):
            print("  [{}] {}  |  摘要={}".format(
                r,
                dlg.tblLayers.item(r, 0).data(MD.MainDialog._FULL_TEXT_ROLE),
                dlg.tblLayers.item(r, 1).text()))

        print("\n截图已写入：{}".format(OUT_DIR))
        dlg.close()
    finally:
        MD.QMessageBox = real
        shutil.rmtree(tmp, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
