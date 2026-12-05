# -*- coding: utf-8 -*-
"""插件生命周期测试：模拟 QGIS 加载插件的过程。

校验的内容：
    * __init__.classFactory(iface) 能否返回可用实例
    * initGui() 是否注册了菜单项、工具栏图标、帮助项
    * 重复调用 initGui/unload 是否会造成菜单项叠加或残留（QGIS 里很常见）
    * run() 能否真正打开主对话框
    * unload() 是否把窗口关掉、动作清空
    * metadata.txt 是否包含 QGIS 要求的必填字段

为什么要单独测：QGIS 加载插件走的是 classFactory → initGui 这条路径，
上一轮的界面测试绕过了它。这段代码一旦出错，用户看到的就是
"插件已勾选但菜单里什么都没有"，或者"取消勾选后菜单项还在"。
"""
import os
import sys

PLUGIN_PARENT = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else ".")
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
sys.path.insert(0, PLUGIN_PARENT)

from qgis.PyQt.QtWidgets import QApplication  # noqa: E402
from qgis.core import QgsApplication  # noqa: E402

FAILS = []


def check(cond, msg):
    if cond:
        print("  PASS  " + msg)
    else:
        FAILS.append(msg)
        print("  FAIL  " + msg)


class FakeIface(object):
    """记录 iface 调用，模拟 QGIS 主窗口。

    真实 QgisInterface 的 addPluginToMenu / addToolBarIcon 会直接操作
    Qt 的菜单与工具栏，在无 GUI 的环境里无法构造；这里只记录调用，
    重点验证"注册与注销是否成对"。
    """

    def __init__(self):
        self.menu_actions = []      # [(menu, action_text)]
        self.toolbar_actions = []
        self.removed_menu = []
        self.removed_toolbar = []

    def mainWindow(self):
        return None

    def mapCanvas(self):
        return None

    def addPluginToMenu(self, menu, action):
        self.menu_actions.append((menu, action.text()))

    def removePluginMenu(self, menu, action):
        self.removed_menu.append((menu, action.text()))

    def addToolBarIcon(self, action):
        self.toolbar_actions.append(action.text())

    def removeToolBarIcon(self, action):
        self.removed_toolbar.append(action.text())


def main():
    qgs = QgsApplication([], False)
    qgs.initQgis()
    app = QApplication.instance() or QApplication([])

    print("\n[1] classFactory 返回值")
    import raster_mosaic_preflight as pkg
    iface = FakeIface()
    plugin = pkg.classFactory(iface)
    check(plugin is not None, "classFactory 返回非 None")
    check(hasattr(plugin, "initGui") and hasattr(plugin, "unload"),
          "实例具备 initGui / unload")

    print("\n[2] initGui 注册界面元素")
    plugin.initGui()
    check(len(iface.menu_actions) == 2, "注册 2 个菜单项，实际 {}".format(
        len(iface.menu_actions)))
    check(len(iface.toolbar_actions) == 1, "注册 1 个工具栏按钮，实际 {}".format(
        len(iface.toolbar_actions)))
    texts = [t for _, t in iface.menu_actions]
    check(any("打开" in t for t in texts), "菜单含『打开…』项：{}".format(texts))
    check("使用说明" in texts, "菜单含『使用说明』项")

    print("\n[3] run() 打开主对话框")
    plugin.run()
    check(plugin.dlg is not None, "对话框已创建")
    check(plugin.dlg.isVisible(), "对话框已显示")
    first_dlg = plugin.dlg
    plugin.run()      # 再点一次：应当复用，不产生第二个窗口
    check(plugin.dlg is first_dlg, "重复点击复用同一个窗口（不叠加）")

    print("\n[4] unload 清理")
    before_menu = len(iface.menu_actions)
    before_tb = len(iface.toolbar_actions)
    plugin.unload()
    check(plugin.dlg is None, "对话框引用已清空")
    # 注意：注册次数是"历史累计"，不会因注销而减少；这里要比的是
    # 注销次数 == 注册次数（成对），而不是注销后注册列表还剩几条。
    check(len(iface.removed_menu) == before_menu,
          "菜单项注销次数({})与注册次数({})成对".format(
              len(iface.removed_menu), before_menu))
    check(len(iface.removed_toolbar) == before_tb,
          "工具栏注销次数({})与注册次数({})成对".format(
              len(iface.removed_toolbar), before_tb))
    check(plugin.actions == [], "actions 列表已清空")

    print("\n[5] 反复 initGui / unload 不叠加")
    plugin.initGui()
    # 不先 unload 就直接再 initGui：模拟插件仓库"重新加载"这类异常调用顺序
    plugins_before = len(plugin.actions)
    plugin.initGui()
    check(len(plugin.actions) == plugins_before,
          "未 unload 就再次 initGui 时动作数不翻倍（{} → {}）".format(
              plugins_before, len(plugin.actions)))
    plugin.unload()
    check(plugin.actions == [], "最终 actions 已清空")
    # 注销与注册必须始终成对，否则 QGIS 菜单会残留幽灵项
    check(len(iface.removed_menu) == len(iface.menu_actions),
          "累计注销次数({})等于累计注册次数({})".format(
              len(iface.removed_menu), len(iface.menu_actions)))
    check(len(iface.removed_toolbar) == len(iface.toolbar_actions),
          "累计工具栏注销({})等于累计添加({})".format(
              len(iface.removed_toolbar), len(iface.toolbar_actions)))

    print("\n[6] run() 在界面初始化异常时不崩溃")
    import raster_mosaic_preflight.raster_mosaic_preflight as PM

    class _BrokenDialog(object):
        def __init__(self, *a, **kw):
            raise RuntimeError("模拟界面构造失败")

    original = PM.MainDialog
    PM.MainDialog = _BrokenDialog
    # 同时替换 QMessageBox，避免模态框阻塞
    class _MB(object):
        Critical = "critical"
        calls = []

        @classmethod
        def critical(cls, parent, title, text, *a, **kw):
            cls.calls.append((title, text))
            return 0

    original_mb = PM.QMessageBox
    PM.QMessageBox = _MB
    try:
        plugin.run()
        check(plugin.dlg is None, "构造失败后不保留脏引用")
        check(len(_MB.calls) == 1, "给出了错误提示而不是抛异常")
    finally:
        PM.MainDialog = original
        PM.QMessageBox = original_mb

    print("\n[7] metadata.txt 必填字段")
    meta_path = os.path.join(PLUGIN_PARENT, "raster_mosaic_preflight",
                             "metadata.txt")
    fields = {}
    with open(meta_path, "r", encoding="utf-8") as fh:
        for line in fh:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                k, v = line.split("=", 1)
                fields[k.strip()] = v.strip()
    for key in ("name", "description", "version", "qgisMinimumVersion",
                "author", "email", "about", "category", "icon"):
        check(key in fields and fields[key] != "", "metadata 含 {}={}".format(
            key, fields.get(key, "<缺失>")))
    check(fields.get("hasProcessingProvider", "no").lower() == "no",
          "hasProcessingProvider=no（本插件不注册 Processing provider）")

    print("\n[8] 图标文件与资源")
    icon = os.path.join(PLUGIN_PARENT, "raster_mosaic_preflight", "icon.png")
    check(os.path.exists(icon) and os.path.getsize(icon) > 100,
          "icon.png 存在且非空 ({} 字节)".format(
              os.path.getsize(icon) if os.path.exists(icon) else 0))
    from raster_mosaic_preflight import resources
    check(resources.icon_size() > 100,
          "resources.icon_size()={} 与文件一致".format(resources.icon_size()))
    check(resources.icon_bytes()[:8] == b"\x89PNG\r\n\x1a\n",
          "内嵌字节是合法 PNG 头（未注册 Qt 资源，避免结构不符崩溃）")

    print("\n[9] 界面文件存在")
    ui = os.path.join(PLUGIN_PARENT, "raster_mosaic_preflight", "ui",
                      "main_dialog.ui")
    check(os.path.exists(ui), "ui/main_dialog.ui 存在（需求 5.2 目录结构）")
    qrc = os.path.join(PLUGIN_PARENT, "raster_mosaic_preflight", "resources.qrc")
    check(os.path.exists(qrc), "resources.qrc 存在（需求 5.2 目录结构）")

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
