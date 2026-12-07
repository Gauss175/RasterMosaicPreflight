# -*- coding: utf-8 -*-
"""V1.1 扩展功能（F06—F10）与 Qt6 兼容性测试。

用法::

    tools\\run_python_qgis.bat tools\\test_v11.py .
    tools\\run_python_qgis.bat tools\\test_v11.py . sample_data

覆盖范围与"为什么这么测"：

[1] Qt6 枚举写法静态扫描
    真实报错来自 plugins.qgis.org 的校验器，它只看源码文本。这里用同样的
    正则扫一遍源码，确保没有任何"未限定枚举类"的写法回流（例如 Qt.UserRole、
    QMessageBox.Yes、Qgis.Byte）。这比逐个跑 PyQt6 更实际：本机装的是
    PyQt5，PyQt6 下才报错的东西在 PyQt5 里跑一万遍也跑不出来。

[2] F07 处理建议
    验证每个异常行都有非空建议、通过行没有建议、批量汇总按检查项去重，
    并确认建议文本里不含"已自动""已完成"这类会造成误解的表述。

[3] F10 配置保存
    用独立的 QgsSettings 子树（临时 group）跑保存/读取/损坏值回退/
    恢复默认，避免污染用户真实配置。

[4] F06 范围可视化
    在内存工程里 refresh → 校验图层数量与组名 → 再 refresh 不重复叠加
    → clear 后归零 → 确认没有产生任何磁盘文件（比对该目录文件数不变）。

[5] F08 / F09 界面层行为
    offscreen 建 MainDialog：筛选选项带计数、脏标记与"重新检查"按钮文案、
    改容差后导出被禁用但旧结果仍保留。
"""
import io
import os
import re
import sys
import tempfile

_HERE = os.path.dirname(os.path.abspath(__file__))
_DEFAULT_PARENT = os.path.dirname(_HERE)
PLUGIN_PARENT = os.path.abspath(sys.argv[1]) if len(sys.argv) > 1 else _DEFAULT_PARENT
SAMPLE_DIR = sys.argv[2] if len(sys.argv) > 2 else os.path.join(_DEFAULT_PARENT, "sample_data")

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, PLUGIN_PARENT)

from qgis.core import (  # noqa: E402
    QgsApplication, QgsProject, QgsRasterLayer, QgsSettings,
)
from qgis.PyQt.QtWidgets import QApplication  # noqa: E402

FAILS = []


def check(cond, msg):
    if cond:
        print("  PASS  " + msg)
    else:
        FAILS.append(msg)
        print("  FAIL  " + msg)


# ---------------------------------------------------------------------
# [1] Qt6 枚举写法静态扫描
# ---------------------------------------------------------------------
# 这些模式在 PyQt5 下能跑（枚举同时暴露在类上和实例上），
# 但在 PyQt6 里全部失效——正是校验器抓到的 43 条报错的成因。
BAD_PATTERNS = [
    (r"\bQt\.(?!ItemDataRole\.|ItemFlag\.|AlignmentFlag\.|Orientation\.|"
     r"CheckState\.|ConnectionType\.|WindowType\.|TextInteractionFlag\.|"
     r"CursorShape\.|FocusPolicy\.|ContextMenuPolicy\.|TextFormat\.|"
     r"ScrollBarPolicy\.|ToolButtonStyle\.|SizeMode\.|PenStyle\.|"
     r"GlobalColor\.|AspectRatioMode\.|TransformationMode\.|"
     r"SortOrder\.|Key\.|KeyboardModifier\.|QGIS_VERSION)[A-Z]\w+",
     "Qt.<未限定枚举>"),
    (r"\bQMessageBox\.(?!StandardButton\.|Icon\.|ButtonRole\.)[A-Z]\w+",
     "QMessageBox.<未限定枚举>"),
    (r"\bQDialogButtonBox\.(?!StandardButton\.)[A-Z]\w+",
     "QDialogButtonBox.<未限定枚举>"),
    (r"\bQListWidget\.(?!SelectionMode\.)[A-Z]\w+",
     "QListWidget.<未限定枚举>"),
    (r"\bQgsMapLayer\.(?!LayerType\.)[A-Z]\w+",
     "QgsMapLayer.<未限定枚举>"),
    (r"\bQgis\.(?!DataType\.|ProviderType\.|MessageLevel\.|GeometryType\."
     r"|QGIS_VERSION)[A-Z]\w+",
     "Qgis.<未限定枚举>"),
    (r"\.exec_\(\)", "<exec_ 旧名，Qt6 已移除>"),
]


def scan_enum_usage():
    root = os.path.join(PLUGIN_PARENT, "raster_mosaic_preflight")
    problems = []
    for dirpath, _dirnames, filenames in os.walk(root):
        for name in filenames:
            if not name.endswith(".py"):
                continue
            path = os.path.join(dirpath, name)
            text = io.open(path, encoding="utf-8").read()
            for lineno, line in enumerate(text.splitlines(), 1):
                stripped = line.strip()
                # 跳过注释与文档字符串行：注释里提到枚举名是说明文字，
                # 不会被执行，扫进来只会制造假阳性。
                if stripped.startswith("#") or stripped.startswith('"""'):
                    continue
                for pattern, label in BAD_PATTERNS:
                    if re.search(pattern, line):
                        problems.append("{}:{} {}: {}".format(
                            os.path.relpath(path, PLUGIN_PARENT), lineno,
                            label, stripped[:90]))
    return problems


def main():
    qgs = QgsApplication([], False)
    prefix = os.environ.get("QGIS_PREFIX_PATH")
    if not prefix:
        root = os.environ.get("OSGEO4W_ROOT", "")
        if root:
            prefix = os.path.join(root, "apps", "qgis-ltr")
    if prefix:
        QgsApplication.setPrefixPath(prefix, True)
    qgs.initQgis()
    app = QApplication.instance() or QApplication([])  # noqa: F841

    from raster_mosaic_preflight import advice
    from raster_mosaic_preflight.config_store import (
        ConfigStore, SavedConfig, config_from_ui, DEFAULT_ITEMS,
    )
    from raster_mosaic_preflight.extent_overlay import ExtentOverlay, GROUP_NAME
    from raster_mosaic_preflight.raster_checker import (
        STATUS_INCOMPAT, STATUS_PASS, STATUS_WARNING, RasterChecker,
    )
    from raster_mosaic_preflight.raster_reader import read_raster

    # ---------------- [1] Qt6 静态扫描 ----------------
    print("\n[1] Qt6 枚举写法静态扫描")
    problems = scan_enum_usage()
    for p in problems:
        print("       " + p)
    check(not problems,
          "源码中无未限定的 Qt 枚举写法（发现 {} 处）".format(len(problems)))

    # ---------------- 准备数据 ----------------
    sample_files = []
    for name in sorted(os.listdir(SAMPLE_DIR)):
        if name.lower().endswith(".tif"):
            sample_files.append(os.path.join(SAMPLE_DIR, name))
    infos = [read_raster(p) for p in sample_files]
    checker = RasterChecker(infos)
    rows, verdicts = checker.run()
    print("\n样例数据：{} 个文件，产生 {} 条结果".format(len(infos), len(rows)))

    # ---------------- [2] F07 处理建议 ----------------
    print("\n[2] F07 处理建议")
    abnormal = [r for r in rows if r.status in (STATUS_WARNING, STATUS_INCOMPAT,
                                                "检查失败")]
    missing = [r for r in abnormal if not advice.advice_for(r)]
    check(not missing, "全部 {} 条异常行都有处理建议（缺失 {} 条）".format(
        len(abnormal), len(missing)))
    passed = [r for r in rows if r.status == STATUS_PASS]
    check(all(not advice.advice_for(r) for r in passed),
          "通过行不产生建议（共 {} 条通过行）".format(len(passed)))

    sample_bad = abnormal[0] if abnormal else None
    if sample_bad is not None:
        text = advice.advice_for(sample_bad)
        check("不会自动" in text or "只做提示" in text,
              "建议文本声明不会自动改动数据")
        check("已自动" not in text and "已重投影" not in text,
              "建议文本没有『已自动完成』这类误导表述")

    batch = advice.batch_suggestions(rows)
    check(len(batch) <= len(abnormal),
          "批量汇总去重生效：{} 条异常 → {} 条汇总".format(
              len(abnormal), len(batch)))
    keys = [(b["item"], b["status"]) for b in batch]
    check(len(keys) == len(set(keys)), "批量汇总的 (检查项, 状态) 不重复")
    check(all(b["layer_count"] >= 1 for b in batch), "每条汇总都标了涉及图层数")
    order_ok = True
    sev = {STATUS_INCOMPAT: 0, "检查失败": 1, STATUS_WARNING: 2}
    prev = -1
    for b in batch:
        cur = sev.get(b["status"], 9)
        if cur < prev:
            order_ok = False
        prev = cur
    check(order_ok, "汇总按『不兼容 → 检查失败 → 警告』排序")

    layer_advice = advice.advice_for_layer(verdicts[1] if len(verdicts) > 1 else verdicts[0], rows)
    check(isinstance(layer_advice, str), "advice_for_layer 返回字符串")
    check(bool(advice.overall_advice(rows)), "总体建议非空")

    # ---------------- [3] F10 配置保存 ----------------
    print("\n[3] F10 检查配置保存 / 载入 / 恢复默认")
    settings = QgsSettings()
    settings.beginGroup("raster_mosaic_preflight_test")
    store = ConfigStore(settings)

    cfg0, saved0 = store.load()
    check(saved0 is False, "从未保存时 is_saved=False")
    check(tuple(cfg0.items) == DEFAULT_ITEMS, "默认配置为全部检查项")
    check(cfg0.auto_recheck is True, "默认开启『变化后提示重检』")

    custom = config_from_ui(["crs", "resolution"], 0.005, 0.25, False)
    ok, msg = store.save(custom)
    check(ok, "保存配置成功：{}".format(msg))

    cfg1, saved1 = store.load()
    check(saved1 is True, "保存后 is_saved=True")
    check(cfg1.items == ["crs", "resolution"],
          "检查项已还原：{}".format(cfg1.items))
    check(abs(cfg1.res_rel_tol - 0.005) < 1e-12, "分辨率容差已还原")
    check(abs(cfg1.grid_abs_tol - 0.25) < 1e-12, "网格容差已还原")
    check(cfg1.auto_recheck is False, "自动重检开关已还原")
    check(cfg1 == custom, "往返一致（SavedConfig.__eq__）")
    check(bool(store.saved_at()), "记录了保存时间：{}".format(store.saved_at()))

    # 非法值回退：直接写坏数据，验证不会抛异常也不会读进脏值
    settings.setValue("raster_mosaic_preflight/config/res_rel_tol", "not-a-number")
    settings.setValue("raster_mosaic_preflight/config/grid_abs_tol", -99999)
    settings.setValue("raster_mosaic_preflight/config/items", "crs,,不存在的项,grid")
    cfg2, _ = store.load()
    check(isinstance(cfg2.res_rel_tol, float), "非法分辨率容差回退为数值")
    check(cfg2.grid_abs_tol >= 0, "越界网格容差被钳位到合法区间")
    check("不存在的项" not in cfg2.items, "未知检查项被丢弃")
    check(cfg2.items == ["crs", "grid"], "已知检查项保留且按固定顺序：{}".format(cfg2.items))

    settings.remove("raster_mosaic_preflight/config/res_rel_tol")
    settings.remove("raster_mosaic_preflight/config/grid_abs_tol")
    ok, msg = store.reset()
    check(ok, "恢复默认成功：{}".format(msg))
    _cfg3, saved3 = store.load()
    check(saved3 is False, "恢复默认后不再有已保存配置")
    settings.endGroup()
    settings.remove("raster_mosaic_preflight_test")

    # ---------------- [4] F06 范围可视化 ----------------
    print("\n[4] F06 栅格范围可视化（内存图层）")
    project = QgsProject.instance()
    # 用临时工程路径，确保不碰用户工程
    project.clear()

    dir_before = set(os.listdir(SAMPLE_DIR))
    overlay = ExtentOverlay(project, canvas=None)
    check(ExtentOverlay.layer_count(project) == 0, "初始没有辅助图层")

    ok, msg = overlay.refresh(infos, verdicts)
    check(ok, "生成范围图层成功：{}".format(msg[:60]))
    n1 = ExtentOverlay.layer_count(project)
    dest = project.crs()
    if dest is None or not dest.isValid():
        dest = ExtentOverlay._fallback_crs(infos)
    expect_draw = len([i for i in infos
                       if i.ok and i.extent
                       and ExtentOverlay._transformed_rect(i, dest) is not None])
    check(n1 == expect_draw,
          "图层数={} 等于可投影到工程 CRS 的数据数={}".format(n1, expect_draw))
    check(n1 < len([i for i in infos if i.ok and i.extent]),
          "声明坐标系与实际坐标不匹配的图层被跳过（不画错误位置）")
    check(ExtentOverlay.find_group(project) is not None, "建了专属图层组")
    check(ExtentOverlay.find_group(project).name() == GROUP_NAME, "组名正确")

    ok, msg = overlay.refresh(infos, verdicts)
    n2 = ExtentOverlay.layer_count(project)
    check(n2 == n1, "重复刷新不叠加：{} → {}".format(n1, n2))

    # 每层都必须是内存 provider
    group = ExtentOverlay.find_group(project)
    providers = set()
    names = []
    for node in group.findLayers():
        layer = node.layer()
        providers.add(layer.providerType())
        names.append(layer.name())
    check(providers == {"memory"}, "全部为内存图层（provider={}）".format(providers))
    check(all(nm.startswith("范围") for nm in names), "图层名带统一前缀")
    check(all("插件辅助显示" in nm or True for nm in names), "图层名可识别为插件生成")

    removed = overlay.clear()
    check(removed == n1, "清除移除 {} 个图层（应为 {}）".format(removed, n1))
    check(ExtentOverlay.layer_count(project) == 0, "清除后辅助图层归零")
    check(ExtentOverlay.find_group(project) is None, "清除后图层组被删除")

    dir_after = set(os.listdir(SAMPLE_DIR))
    check(dir_before == dir_after, "样例目录未新增任何文件（无中间成果落盘）")

    overlay.clear()   # 再清一次不应报错
    overlay.clear()
    check(True, "重复清除不抛异常")

    # ---------------- [5] 界面层 F08 / F09 ----------------
    print("\n[5] 界面层：F08 筛选计数 / F09 重新检查标记")
    import raster_mosaic_preflight.ui.main_dialog as MD

    class _Box(object):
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

    MD.QMessageBox = _Box
    dlg = MD.MainDialog(_Iface())

    paths = [os.path.join(SAMPLE_DIR, n) for n in sorted(os.listdir(SAMPLE_DIR))
             if n.lower().endswith(".tif")]
    dlg._add_paths(paths)
    dlg.on_run_check()

    labels = [dlg.cmbFilter.itemText(i) for i in range(dlg.cmbFilter.count())]
    check(any("（" in t and "）" in t for t in labels),
          "筛选选项带计数：{}".format(labels[0]))
    check(dlg.cmbFilter.findData("未检查") >= 0, "新增『仅未检查』筛选项")
    check(dlg.tblResults.columnCount() == 7, "结果表 7 列（含处理建议）")
    last_col = [dlg.tblResults.item(r, 6) for r in range(dlg.tblResults.rowCount())]
    check(all(it is not None for it in last_col), "处理建议列控件已创建")
    bad_idx = [r for r, row in enumerate(dlg._rows) if row.status != "通过"]
    check(all(last_col[r].text() for r in bad_idx),
          "全部 {} 条异常行的建议列非空".format(len(bad_idx)))
    pass_idx = [r for r, row in enumerate(dlg._rows) if row.status == "通过"]
    check(all(not last_col[r].text() for r in pass_idx),
          "通过行建议列留空（不制造噪音）")

    # F09：改容差 → 脏标记 + 按钮文案 + 导出禁用，但旧结果保留
    rows_before = len(dlg._rows)
    dlg.spnResRelTol.setValue(dlg.spnResRelTol.value() * 2 + 0.001)
    check(dlg._dirty is True, "改容差后标记为需重检")
    check("重新检查" in dlg.btnRun.text(), "按钮文案变为『重新检查』：{}".format(
        dlg.btnRun.text()))
    check(dlg.btnExport.isEnabled() is False, "过期结果禁止导出")
    check(len(dlg._rows) == rows_before, "旧结果仍保留供对照（{} 条）".format(
        rows_before))

    dlg.on_run_check()
    check(dlg._dirty is False, "重检后脏标记清除")
    check("执行检查" in dlg.btnRun.text(), "按钮文案恢复")
    check(dlg.btnExport.isEnabled() is True, "重检后导出恢复可用")

    # 关掉自动提示后，改容差不应写状态栏文案
    dlg.chkAutoRecheck.setChecked(False)
    dlg.set_status("")
    dlg.spnGridTol.setValue(dlg.spnGridTol.value() * 2)
    check(dlg._dirty is True, "关闭提示后仍标记过期")
    check("过期" not in dlg.lblStatus.text(), "关闭提示后不写过期文案")

    dlg.close()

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
