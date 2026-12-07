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
advice.py
=================================================================
F07 处理建议提示：把"哪里不一致"翻译成"可以怎么办"。

设计原则（与需求 7.1 的只读红线一致）
--------------------------------------
1. **只给建议，不动数据**。本模块是纯文本映射，不 import GDAL、
   不调用任何处理算法，也不可能修改任何栅格。
2. **建议必须具体到可执行动作**，而不是"请检查数据"这种空话。
   每条建议都写清：要做什么、在 QGIS 里用哪个功能、做完要复核什么。
3. **建议按 QGIS 实际菜单路径书写**。V1.1 对应的 QGIS 3.x 菜单为
   「栅格 ▸ 投影 ▸ 变形(重投影)」「栅格 ▸ 对齐栅格…」「栅格 ▸ 拼接…」，
   其中"对齐栅格"在 3.28 起改名，这里同时给出旧名以免用户找不到。
4. **拿不准就不给具体动作**，只提示"需人工确认"。误给一条错误的
   处理建议，比不给建议危害更大——用户可能照着做坏一景数据。

为什么建议不写进"异常原因"列
------------------------------
"异常原因"回答"为什么判成这样"（事实），"处理建议"回答"我该做什么"
（行动）。两者混在一列里，用户在表格里就分不清哪句是判定依据、
哪句是插件在替他做主。因此单列一列、单开一节。
"""

from .raster_checker import (
    STATUS_PASS, STATUS_WARNING, STATUS_INCOMPAT, STATUS_FAILED,
    STATUS_SKIPPED,
)

# ---------------------------------------------------------------------------
# 通用尾巴：反复提醒"插件不会动你的数据"
# ---------------------------------------------------------------------------
_TAIL = "（本插件只做提示，不会自动重投影 / 重采样 / 修改 NoData，原始文件保持不变。）"

#: 各检查项在"不兼容"与"警告"下的建议
_ITEM_ADVICE = {
    "crs": {
        STATUS_INCOMPAT: (
            "建议先把各图层统一到同一坐标系再拼接。可用 QGIS「栅格 ▸ 投影 ▸ "
            "变形(重投影)」输出到新的目标路径（保留原文件），或直接按目标坐标系"
            "重新导出原始数据；统一后重新执行本检查，确认 CRS 一项变为『通过』。"
        ),
        STATUS_WARNING: (
            "两侧都没有坐标系定义，无法判断是否同一套坐标。建议先在数据源端补全"
            "坐标系（QGIS 图层属性 ▸ 源 ▸ 指定 CRS 只改图层元数据，不写回文件），"
            "再重新检查；若确实没有 CRS，拼接前必须人工确认坐标含义。"
        ),
    },
    "resolution": {
        STATUS_INCOMPAT: (
            "像元大小不同，直接拼接会出现网格错位与地物拉伸。建议先确定一个目标"
            "分辨率（通常取更精细的那一档），用「栅格 ▸ 投影 ▸ 变形(重投影)」"
            "统一重采样到该分辨率，再执行本检查确认『像元分辨率』通过。"
        ),
        STATUS_WARNING: (
            "像元大小缺少可比信息或前置条件不满足，无法给出确定的处理动作。"
            "建议先确认每个图层都有 GeoTransform（用 QGIS 图层属性 ▸ 信息查看），"
            "再重新检查。"
        ),
    },
    "band_count": {
        STATUS_INCOMPAT: (
            "波段数不同无法直接叠加成一景。建议先明确目标产品规格：若最终只要单波段，"
            "先用「栅格 ▸ 提取 ▸ 按波段提取」产出单波段副本；若要多波段，需要用"
            "「栅格 ▸ 杂项 ▸ 合并波段」把各图层补齐到相同波段组成，再重新检查。"
        ),
        STATUS_WARNING: (
            "波段数信息缺失，无法比较。建议确认数据可被 GDAL 正常打开"
            "（QGIS 图层属性 ▸ 信息 ▸ 波段），再重新检查。"
        ),
    },
    "dtype": {
        STATUS_INCOMPAT: (
            "波段数据类型不同（例如 Byte 与 Float32 混用）。建议统一到能容纳所有取值"
            "的类型后再拼接：用「栅格 ▸ 转换 ▸ 转换格式」输出副本，类型取参与图层中"
            "范围最大的那个（有小数就必须用浮点型），注意避免溢出与精度损失。"
        ),
        STATUS_WARNING: (
            "数据类型信息缺失，无法比较。建议先在 QGIS 中确认图层可正常渲染，"
            "再重新检查。"
        ),
    },
    "nodata": {
        STATUS_INCOMPAT: (
            "NoData 取值不一致，拼接后空白区可能被当成有效值参与统计或拉伸。"
            "建议在拼接前统一 NoData：用「栅格 ▸ 转换 ▸ 转换格式」或"
            "「栅格 ▸ 提取 ▸ 裁剪栅格」的输出选项指定统一的 NoData 值，"
            "生成副本后再检查。"
        ),
        STATUS_WARNING: (
            "NoData 未设置或信息缺失，无法确认是否一致。建议先明确各图层的有效值范围"
            "（结合数据说明或直方图判断），必要时用转换工具输出带统一 NoData 的副本。"
        ),
    },
    "extent": {
        STATUS_INCOMPAT: (
            "空间范围既无重叠也不相接，说明这些图层不在同一作业区（或坐标系/路径有误）。"
            "建议先核对每幅数据的实际覆盖范围（可用「地图范围可视化」核对），"
            "剔除不属于本作业区的图层后再检查。"
        ),
        STATUS_WARNING: (
            "空间范围比较被前置条件阻断（见异常原因）。建议先解决该前置条件"
            "（通常是统一坐标系），再重新检查范围关系。"
        ),
    },
    "grid": {
        STATUS_INCOMPAT: (
            "像元网格未对齐，直接拼接会出现半像元错位和接缝锯齿。建议用"
            "「栅格 ▸ 对齐栅格…」把各图层对齐到同一网格（以基准图层的范围为参照），"
            "输出副本后重新检查『像元网格对齐』一项。"
        ),
        STATUS_WARNING: (
            "网格对齐无法按整数倍判断（通常是含旋转参数，或 CRS/分辨率不一致）。"
            "建议先统一坐标系与分辨率，再重新检查；仍无法判定时按对齐栅格处理，"
            "并在接缝处人工抽查。"
        ),
    },
    "read": {
        STATUS_FAILED: (
            "该数据读取失败，不参与比较。建议先确认文件完整（是否 0 字节、是否被"
            "其它程序占用、是否为不支持的压缩/加密格式），必要时重新获取原始数据。"
            + _TAIL
        ),
    },
}

#: 检查项落空（用户没勾）时的说明
_SKIPPED_ADVICE = "该项未参与检查；需要时勾选后重新执行检查即可。"

#: 读取失败
_FAILED_ADVICE = (
    "检查过程发生异常，本条结论不可信。建议重新执行检查；若反复出现，"
    "请记录该图层与操作步骤后反馈问题。" + _TAIL
)


def _refine(item, status, reason):
    """对少数"同一个检查项、同一种状态但成因完全不同"的情况细分建议。

    reason 是判定层给出的中文说明，这里只做关键词匹配，不重新做任何计算。
    匹配不到就返回 None，交回通用建议。
    """
    if not reason:
        return None
    r = reason

    if item == "extent":
        if "边界相接" in r:
            return ("两幅范围边界相接、无重叠面积，属正常相邻瓦片，可继续拼接；"
                    "若接缝处出现缝隙，再检查两侧是否使用了相同的像元网格。" + _TAIL)
        if "几乎完全重合" in r:
            return ("两幅范围几乎分毫不差地重合，通常意味着同一景被导入了两次，"
                    "也可能是刻意做的大重叠。建议先确认是否为重复数据；"
                    "若确为重复，拼接前剔除其中之一，否则结果会出现无意义的叠压。")
        if "极小面积重叠" in r:
            return ("仅边角轻微擦碰，一般可直接拼接；建议在接缝处做人工目视抽查，"
                    "确认没有错位。")
        if "基准图层本身" in r:
            return "该行是基准图层自身，范围检查对自身不适用，无需处理。" + _TAIL

    if item == "grid":
        if "旋转参数" in r:
            return ("栅格含旋转参数，无法按整数倍判断网格是否对齐。建议先确认这些旋转"
                    "栅格是否确实需要参与拼接；如需要，请在对齐栅格时以其中一个为参照"
                    "统一网格，并在拼接后人工抽查接缝。")
        if "整数倍" in r and status == STATUS_PASS:
            return None  # 通过项不产出建议

    if item == "resolution" and "前置条件不满足" in r:
        return ("分辨率比较的前提（通常是坐标系一致）未满足，因此本次未做数值比较。"
                "建议先统一坐标系，再重新执行检查，以免漏判分辨率差异。")

    return None


def _with_tail(text):
    """统一给建议补上"只提示、不改数据"的声明。

    各条模板里已经手写了 _TAIL，但模板会增长，靠"每条都记得写"迟早漏一条
    （本轮就漏了 CRS 与读取失败两条）。这里做一次幂等收尾：已经包含就不重复加。
    """
    if not text:
        return text
    if _TAIL in text:
        return text
    return text + _TAIL


def advice_for(row):
    """给一条检查结果生成处理建议文本（纯字符串，不产生副作用）。

    row : raster_checker.CheckResult
    返回 "" 表示"无需处理"（通过 / 未检查）。
    """
    status = getattr(row, "status", "")
    item = getattr(row, "item", "")

    if status in (STATUS_PASS, STATUS_SKIPPED):
        # 通过项没有"要做什么"，硬塞一句"保持现状"只会增加表格噪音
        return ""

    if status == STATUS_FAILED:
        if item == "read":
            return _with_tail(_ITEM_ADVICE["read"][STATUS_FAILED])
        return _with_tail(_FAILED_ADVICE)

    # 先看细分，再看通用表
    refined = _refine(item, status, getattr(row, "reason", ""))
    if refined:
        return _with_tail(refined)

    table = _ITEM_ADVICE.get(item)
    if not table:
        return ("该检查项没有内置建议模板。请依据「异常原因」与「判定规则」人工确认"
                "是否可以拼接。" + _TAIL)
    return _with_tail(table.get(status, ""))


def advice_for_layer(verdict, rows):
    """把一个图层所有问题行汇总成一段建议（用于详情弹窗与报告）。

    只保留"警告 / 不兼容 / 检查失败"三类，按检查项顺序去重，
    避免 7 条检查逐条重复同一句话。
    """
    key = getattr(verdict, "layer_key", None)
    if key is None:
        return ""
    lines = []
    seen = set()
    for row in rows:
        if row.layer_key != key:
            continue
        if row.status not in (STATUS_WARNING, STATUS_INCOMPAT, STATUS_FAILED):
            continue
        if row.item in seen:
            continue
        text = advice_for(row)
        if not text:
            continue
        seen.add(row.item)
        lines.append("· {}（{}）：{}".format(row.item_label, row.status, text))
    if not lines:
        return ""
    return "\n".join(lines)


def overall_advice(rows):
    """整批数据的总体建议（报告首页与界面底部用）。"""
    incompat = {r.item_label for r in rows if r.status == STATUS_INCOMPAT}
    warn = {r.item_label for r in rows if r.status == STATUS_WARNING}
    failed = len([r for r in rows if r.status == STATUS_FAILED])
    if not incompat and not warn and not failed:
        return "所有已检查项均通过，可以直接进入拼接步骤。"
    parts = []
    if incompat:
        parts.append("以下检查项存在不兼容，建议先处理再拼接：" +
                     "、".join(sorted(incompat)) + "。")
    if warn:
        parts.append("以下检查项为警告，需人工确认：" + "、".join(sorted(warn)) + "。")
    if failed:
        parts.append("有 {} 项检查失败（多为数据读取问题），请先解决数据可读性。"
                     .format(failed))
    parts.append("处理方式见各行的「处理建议」列；本插件不会自动修改任何数据。")
    return "".join(parts)


def batch_suggestions(rows):
    """把一批结果聚合成"检查项 × 状态 → 建议"的列表（报告第 5 节用）。

    为什么按检查项聚合而不是逐行输出：
        同一批 10 个图层若都因 CRS 不一致被拦，逐行会打印 10 段一字不差的
        建议，报告瞬间变长十倍且没有新信息。聚合后每种问题只出现一次，
        旁边标出"涉及几个图层"，既能看出问题总量，又不淹没细节
        （逐行建议仍保留在检查明细的「处理建议」列里）。

    返回 list[dict]，键为 `item` / `item_label` / `status` / `layer_count` /
    `text`，按"严重度降序 + 检查项固定顺序"排列，保证同样的结果每次导出的
    顺序一致（便于比对两次检查）。
    """
    from .raster_checker import CHECK_ITEMS

    order = {key: idx for idx, (key, _label) in enumerate(CHECK_ITEMS)}
    severity = {STATUS_INCOMPAT: 0, STATUS_FAILED: 1, STATUS_WARNING: 2}

    groups = {}
    for row in rows or []:
        if row.status not in severity:
            continue
        key = (row.item, row.status)
        bucket = groups.get(key)
        if bucket is None:
            groups[key] = {"row": row,
                           "layers": {row.layer_key},
                           "reasons": set()}
        else:
            bucket["layers"].add(row.layer_key)
            if row.reason:
                bucket["reasons"].add(row.reason)

    result = []
    for (item, status), bucket in groups.items():
        row = bucket["row"]
        text = advice_for(row)
        if not text:
            continue
        # 同一检查项下若出现多种不同的异常原因，把原因也列出来，
        # 否则"网格未对齐"和"存在旋转"会被合并成一句笼统的话。
        reasons = sorted(r for r in bucket["reasons"] if r and r != row.reason)
        if reasons:
            text = "{}（另见具体原因：{}）".format(
                text, "；".join(reasons[:3]))
        result.append({
            "item": item,
            "item_label": row.item_label,
            "status": status,
            "layer_count": len(bucket["layers"]),
            "text": text,
        })

    result.sort(key=lambda d: (severity[d["status"]],
                               order.get(d["item"], 99),
                               d["item_label"]))
    return result
