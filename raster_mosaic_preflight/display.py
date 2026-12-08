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
display.py
=================================================================
界面显示文本的纯函数工具（UI-01：长数据名称的界面优化）。

本模块**不导入 Qt**，也不读写任何文件，因此可以被
tools/test_ui01.py 在没有界面、没有 QGIS 的环境里直接断言，
也可以在需要"把一段文字塞进固定宽度"的地方复用（下拉框、状态栏）。

为什么单独拆一个模块
--------------------
名称截断与"问题摘要"看起来是界面细节，但它们直接决定用户能否把
一条检查结果对应回具体文件。把这类规则写成纯函数有两个好处：

    * 规则可以被测试固定下来（"首尾必须保留什么"是可断言的），
      而不是只能靠肉眼看截图；
    * 截断只影响**显示文本**，任何逻辑都不允许拿它当匹配键——
      真正的关联键是 RasterInfo.key（规范化绝对路径），
      见 raster_reader.make_key()。
"""

#: 中间省略号的三种写法里，用单个字符 U+2026 而不是 "..."：
#: 前者只占一个字符宽，同样宽度下能多留一个真实字符。
ELLIPSIS = "\u2026"

#: 默认的省略后最大字符数。取值参考：列表可见宽度约 200 px，
#: 中文按 12 px/字、英文按 7 px/字估算，48 个字符已能覆盖
#: 绝大多数 `LC08_L1TP_121043_20250107_20250111_02_T1_B1.tif` 这样的名称。
DEFAULT_MAX_CHARS = 48


def elide_middle(text, max_chars=DEFAULT_MAX_CHARS, keep_tail=0):
    """中间省略：保留开头一段与末尾一段，中间以 U+2026 折叠。

    为什么是"中间"而不是"末尾"
    --------------------------
    栅格文件名（尤其是 Landsat / Sentinel 的自动命名）信息量两端分布：
    开头是传感器与路径行（LC08_L1TP_121043…），末尾是日期、处理级别、
    波段号与扩展名（…_02_T1_B1.tif）。按末尾截断会把"这一景是哪一波段"
    这个最关键的信息先切掉，于是多景同名前缀的文件看起来完全一样。
    保留尾部后，`…_02_T1_B1.tif` 与 `…_02_T1_B2.tif` 一眼可分。

    参数
        text       原始文本
        max_chars  省略后的最大字符数（含省略号）；<= 0 表示不省略
        keep_tail  至少保留的尾部字符数；0 表示按比例（约 45%）

    返回
        省略后的字符串。**只用于显示**，不可作为匹配键。
    """
    if text is None:
        return ""
    s = str(text)
    if max_chars <= 0 or len(s) <= max_chars:
        return s
    if max_chars <= 3:
        # 宽度小到放不下"a…b"这种结构时，宁可只留省略号也不产生
        # 空字符串——空单元格会让人以为是数据丢了
        return ELLIPSIS

    room = max_chars - 1                    # 给省略号留一个字符
    if keep_tail <= 0:
        keep_tail = max(6, int(room * 0.45))
    # 尾部需求不能超过可用空间的一半以上，否则头部会只剩两三个字符，
    # 前缀就失去区分作用了
    keep_tail = min(keep_tail, max(4, room - 4))
    head = room - keep_tail
    if head < 1:
        head = 1
        keep_tail = room - 1
    return s[:head] + ELLIPSIS + (s[-keep_tail:] if keep_tail else "")


def elide_middle_to_width(text, width_px, measure, max_chars=400):
    """按**像素宽度**做中间省略。

    为什么不能只按字符数
    --------------------
    同样的 48 个字符，全英文约 336 px，全中文约 576 px。按字符数省略，
    中文名会被 Qt 再做一次右侧截断，末尾的波段号与扩展名就丢了——
    正是 UI-01 要解决的问题。所以这里用二分查找，直接问"这个宽度放得下
    多长的中间省略结果"。

    参数
        text      原始文本
        width_px  可用宽度（像素）；<= 0 时不处理
        measure   callable(str) -> 像素宽度，通常传
                  `lambda s: table.fontMetrics().horizontalAdvance(s)`
        max_chars 二分上界，防止超长文本把二分次数抬高

    返回
        省略后的文本；只用于显示，不可作为匹配键。
    """
    if not text:
        return ""
    s = str(text)
    if width_px is None or width_px <= 0:
        return s
    try:
        if measure(s) <= width_px:
            return s
    except Exception:  # noqa: BLE001 # nosec B110 - 度量失败时退回字符数近似
        return elide_middle(s, DEFAULT_MAX_CHARS)
    lo, hi = 3, min(len(s), max_chars)
    best = ELLIPSIS
    while lo <= hi:
        mid = (lo + hi) // 2
        cand = elide_middle(s, mid)
        if measure(cand) <= width_px:
            best = cand
            lo = mid + 1
        else:
            hi = mid - 1
    return best


def tail_of(text, max_chars=DEFAULT_MAX_CHARS):
    """只保留尾部（用于"最近使用的目录"这类前缀无意义的场景）。"""
    if text is None:
        return ""
    s = str(text)
    if max_chars <= 0 or len(s) <= max_chars:
        return s
    if max_chars <= 3:
        return ELLIPSIS
    return ELLIPSIS + s[-(max_chars - 1):]


def split_path_for_tooltip(source):
    """把数据源拆成 (文件所在目录, 文件名)，供提示文字使用。

    不调用 os.path 是为了同时正确处理 Windows 反斜杠、正斜杠与
    GDAL 虚拟路径（/vsizip/…、/vsicurl/…）——后者根本没有本地目录。
    """
    if not source:
        return "", ""
    s = str(source).replace("\\", "/")
    if s.startswith("/vsi"):
        # 虚拟路径：整个串本身就是"数据源"，不硬拆目录
        return "", s
    idx = s.rfind("/")
    if idx < 0:
        return "", s
    folder, name = s[:idx], s[idx + 1:]
    return folder, name


def name_tooltip(name, source, note=""):
    """名称列/结果列的悬停提示：完整名称 + 完整路径。

    为什么必须带完整路径
    --------------------
    列表里只显示文件名，而"不同目录下的同名文件"恰恰是长名称场景里最容易
    混淆的情况：两行都叫 `LC08_..._B1.tif`，看不出区别。悬停时给出
    完整路径，才能一眼确认是哪一份数据。
    """
    folder, base = split_path_for_tooltip(source)
    lines = ["完整名称：{}".format(name or base or "（未知）")]
    if folder:
        lines.append("所在目录：{}".format(folder))
    if base and base != (name or ""):
        lines.append("文件名：{}".format(base))
    if source:
        lines.append("数据源：{}".format(source))
    if note:
        lines.append("")
        lines.append(note)
    return "\n".join(lines)


def _sort_items(labels):
    """按检查项固定顺序排列，避免同一批数据每次刷新顺序都不一样。"""
    from .raster_checker import CHECK_ITEMS
    order = {key: i for i, (key, _label) in enumerate(CHECK_ITEMS)}
    return sorted(labels, key=lambda pair: order.get(pair[0], 99))


def layer_summary(verdict, rows=None, max_chars=42):
    """把某图层的检查结论压成一句可以放进列表单元格的短摘要。

    参数
        verdict  LayerVerdict 或 None（尚未检查）
        rows     该图层的 CheckResult 列表；用于列出具体是哪些检查项异常
        max_chars 摘要最大字符数。

    返回
        (摘要文本, 状态, 完整说明)。状态用于给单元格上色；
        完整说明放进单元格 tooltip，保证信息不因缩短而丢失。

    为什么摘要里要带检查项名
    ------------------------
    只说"不兼容"等于没说：用户还得逐条点开详情才能知道是坐标系不一致
    还是分辨率不一致。带上检查项名（"不兼容：坐标系、像元分辨率"），
    在列表里就能判断该先改哪一样。
    """
    if verdict is None:
        return "未检查", "未检查", "尚未执行检查；点击「执行检查」后这里会显示该图层的结论。"

    status = getattr(verdict, "status", "未检查")
    read_error = getattr(verdict, "read_error", "") or ""
    counts = getattr(verdict, "counts", None) or {}

    if read_error:
        tip = "读取失败：{}\n该文件无法读取，其余检查项均未执行。".format(read_error)
        return elide_middle("读取失败：" + read_error, max_chars), "检查失败", tip

    if status == "通过":
        n = counts.get("通过", 0)
        text = "通过（{} 项）".format(n) if n else "通过"
        tip = ("结论：通过（全部 {} 项检查均通过，可以直接进入拼接步骤）。"
               .format(n) if n else "结论：通过（全部检查项均通过）。")
        return text, status, tip

    if status == "未检查":
        return ("未检查（未勾选检查项）", status,
                "结论：未检查。没有勾选任何检查项，或该图层被前置条件跳过。")

    # 警告 / 不兼容：列出具体的检查项
    bad_pairs = []
    for row in (rows or []):
        if getattr(row, "layer_key", None) != getattr(verdict, "layer_key", None):
            continue
        if row.status in ("警告", "不兼容", "检查失败"):
            bad_pairs.append((row.item, row.item_label))
    seen = []
    for pair in _sort_items(bad_pairs):
        if pair not in seen:
            seen.append(pair)

    detail_lines = ["结论：{}".format(status)]
    if seen:
        detail_lines.append("涉及检查项：")
        detail_lines += ["  · {}（{}）".format(label, _status_of(rows, verdict, key))
                         for key, label in seen]
    else:
        detail_lines.append("（该图层所有检查项均已通过或跳过）")

    if seen:
        body = "、".join(label for _key, label in seen)
        text = "{}：{}".format(status, body)
    else:
        text = status
    return elide_middle(text, max_chars), status, "\n".join(detail_lines)


def _status_of(rows, verdict, item_key):
    """取某图层某检查项的状态（同一图层同一项只会有一行）。"""
    for row in (rows or []):
        if (getattr(row, "layer_key", None) == getattr(verdict, "layer_key", None)
                and getattr(row, "item", None) == item_key):
            return row.status
    return verdict.status
