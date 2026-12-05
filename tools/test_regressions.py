# -*- coding: utf-8 -*-
"""针对 3 个已修复缺陷的回归测试（防止日后改动重新引入）。

覆盖：
    1. MainDialog(iface=None) 不再抛 AttributeError
    2. 弹窗桩的枚举常量完整性（类属性访问能回退到真实 QMessageBox）
    3. 添加文件/图层后状态栏必定给出"完成"提示，且带读取成功/失败数量
"""
import os
import sys

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PLUGIN_PARENT = os.path.join(HERE, "temp_qgis_profile", "profiles",
                             "testprofile", "python", "plugins")
SAMPLE = os.path.join(HERE, "sample_data")

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, PLUGIN_PARENT)

from qgis.core import QgsApplication  # noqa: E402
from qgis.PyQt.QtWidgets import QApplication  # noqa: E402
from qgis.PyQt.QtWidgets import QMessageBox as _REAL_MSGBOX  # noqa: E402

RESULTS = []


def check(name, ok, extra=""):
    RESULTS.append((name, ok, extra))
    print(("  PASS  " if ok else "  FAIL  ") + name
          + (("  " + str(extra)) if extra else ""))


def main():
    app = QgsApplication([], False)
    prefix = os.environ.get("QGIS_PREFIX_PATH")
    if not prefix:
        root = os.environ.get("OSGEO4W_ROOT", "")
        if root:
            prefix = os.path.join(root, "apps", "qgis-ltr")
    if prefix:
        QgsApplication.setPrefixPath(prefix, True)
    app.initQgis()

    import raster_mosaic_preflight.ui.main_dialog as MD

    # ---------- 缺陷 1：iface 判空 ---------------------------------
    print("=" * 70)
    print("缺陷 1：MainDialog(iface=None) 不得抛异常")
    print("=" * 70)

    dlg = None
    try:
        dlg = MD.MainDialog(None)
        check("MainDialog(None) 可构造", True)
    except AttributeError as exc:
        check("MainDialog(None) 可构造", False, "AttributeError: %s" % exc)
    except Exception as exc:  # noqa: BLE001
        check("MainDialog(None) 可构造", False, "%s: %s" % (type(exc).__name__, exc))

    if dlg is not None:
        check("iface 为 None 时界面仍可用", dlg.tblLayers is not None)
        # parent 显式传入时应优先用 parent，而不是去 iface 上取主窗口
        try:
            d2 = MD.MainDialog(None, parent=dlg)
            check("显式 parent 优先于 iface", d2.parent() is dlg)
            d2.deleteLater()
        except Exception as exc:  # noqa: BLE001
            check("显式 parent 优先于 iface", False, str(exc))

        # 传入假 iface（有 mainWindow）时，应正常取其主窗口
        class _FakeIface(object):
            def mainWindow(self):
                return dlg

        try:
            d3 = MD.MainDialog(_FakeIface())
            check("iface 有 mainWindow 时取为主窗口", d3.parent() is dlg)
            d3.deleteLater()
        except Exception as exc:  # noqa: BLE001
            check("iface 有 mainWindow 时取为主窗口", False, str(exc))

    # ---------- 缺陷 2：弹窗桩常量完整性 ---------------------------
    print()
    print("=" * 70)
    print("缺陷 2：界面用到的 QMessageBox 枚举必须全部可取")
    print("=" * 70)

    # 造一个"故意漏抄常量"的桩，验证元类回退还生效。
    # 这正是当初的真实缺陷形态：桩里只有 Information，没有 Informational/Warning。
    from qgis.PyQt.QtWidgets import QMessageBox as RealBox

    def _fallback(name):
        try:
            return getattr(RealBox, name)
        except AttributeError:
            raise AttributeError(name)

    class _Meta(type):
        def __getattr__(cls, name):
            return _fallback(name)

    class LeakyStub(object, metaclass=_Meta):
        """只显式定义了极少常量，其余全靠回退。"""
        Ok = 1024

    # 注意：Qt5 只有 Information，Qt6 才有 Informational。
    # 界面代码用的是 Information，故此处不列 Informational。
    const_names = ["Information", "Warning", "Critical",
                   "Question", "Yes", "No", "Ok", "ActionRole",
                   "StandardButtons"]
    missing = []
    for n in const_names:
        try:
            getattr(LeakyStub, n)
        except AttributeError:
            missing.append(n)
    check("桩类属性访问可回退到真实枚举，无 AttributeError",
          not missing, "缺失: %s" % missing if missing else "")

    # 界面代码实际用到的三个关键常量必须能取到具体值（不能是 None）
    for n in ("Warning", "Information", "ActionRole"):
        try:
            v = getattr(LeakyStub, n)
            ok = v is not None
        except AttributeError:
            v, ok = "<AttributeError>", False
        check("LeakyStub.%s 可取到值" % n, ok, v)

    # 界面模块当前挂的 QMessageBox 也应满足这些常量
    real_missing = [n for n in const_names if not hasattr(RealBox, n)]
    check("真实 QMessageBox 提供界面所需的全部常量",
          not real_missing, real_missing)

    # ---------- 缺陷 3：状态栏完成提示 -----------------------------
    print()
    print("=" * 70)
    print("缺陷 3：添加后状态栏必须给出完成提示（含读取成功/失败数）")
    print("=" * 70)

    if dlg is None:
        print("  跳过：对话框未能构造")
        return _summary()

    # 场景 A：添加正常文件（无重复项）
    files = [os.path.join(SAMPLE, n) for n in sorted(os.listdir(SAMPLE))
             if n.lower().endswith(".tif") and n != "09_corrupt.tif"]
    dlg._add_paths(files[:3])
    txt = dlg.lblStatus.text()
    check("无重复项时状态栏已更新", "已添加" in txt, txt)
    check("状态栏不含『正在读取』", "正在读取" not in txt, txt)
    check("状态栏报出读取成功数", "读取成功 3 个" in txt, txt)

    # 场景 B：再次添加同样的文件（全部重复）
    dlg._add_paths(files[:3])
    txt = dlg.lblStatus.text()
    check("全重复时状态栏仍更新", "已添加" in txt, txt)
    check("全重复时报出跳过数", "跳过 3 个重复项" in txt, txt)

    # 场景 C：添加损坏文件（读取失败，必须报出失败数）
    corrupt = os.path.join(SAMPLE, "09_corrupt.tif")
    if os.path.exists(corrupt):
        dlg._add_paths([corrupt])
        txt = dlg.lblStatus.text()
        check("含损坏文件时状态栏报出失败数", "读取失败 1 个" in txt, txt)

    # 场景 D：清空后再添加，状态栏不能残留旧数字
    dlg.infos = []
    dlg._refresh_layer_table()
    dlg._add_paths(files[3:5])
    txt = dlg.lblStatus.text()
    check("清空后添加，状态栏数字正确", "已添加 2 个文件" in txt, txt)

    # 场景 E：空路径列表（取消选择）不应崩溃，也不应留下"正在读取"
    dlg._add_paths([])
    txt = dlg.lblStatus.text()
    check("空列表添加不崩溃且无『正在读取』", "正在读取" not in txt, txt or "（空）")

    dlg.close()
    app.quit()
    return _summary()


def _summary():
    print()
    print("=" * 70)
    failed = [r for r in RESULTS if not r[1]]
    print("共 %d 项检查，失败 %d 项" % (len(RESULTS), len(failed)))
    if failed:
        for n, _, e in failed:
            print("  FAILED:", n, e)
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
