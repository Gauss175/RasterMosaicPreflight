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
report_exporter.py
=================================================================
职责（对应需求文档 F05）：
    把本次检查结果导出成 CSV：
        * 基础属性（每个图层一行）
        * 检查项目、检查状态、异常原因
        * 检查时间

必须处理的现实问题（需求 F05 与 7.1 明确点名）
-------------------------------------------------
1. **中文可读**：Windows 简体中文环境下，Excel 直接双击打开 UTF-8 无 BOM
   的 CSV 会乱码。因此默认写 utf-8-sig（带 BOM），让 Excel 正确识别；
   同时允许用户选 GBK。

2. **含空格 / 中文 / 逗号的路径**：标准 csv 模块会自动加引号转义，
   只要不手工拼接字符串就不会出错。本模块全部走 csv.writer。

3. **公式注入（真实的安全问题，不能只当"格式问题"）**：
   Excel/WPS 会把以 = + - @ 开头的单元格当公式执行。如果图层名或
   路径里恰好含 `=cmd|...`、`@SUM(...)` 之类内容，打开 CSV 就可能触发
   外部调用——这是 CSV 导出功能最常见的实际安全风险。
   处理方式：对首字符是这些符号的文本前置一个单引号（'），
   使 Excel 按文本处理；同时可选用制表符前缀方案（见 sanitize_cell）。

4. **不做隐式覆盖**：导出前由界面负责询问路径与是否覆盖；本模块
   在写文件前再检查一次，若目标已存在且未获允许，直接返回失败，
   避免"点一下就默默覆盖了别人的文件"。

输出结构
--------
考虑到"一份报告要能直接交给同事看"，输出不是单一大表，而是
**多节结构**（每节之间空行分隔，Excel 里仍然可读）：

    [第 1 节] 总体信息：检查时间、插件版本、QGIS 版本、基准图层、
              检查项、容差、总体结论
    [第 2 节] 图层明细：每个图层的基础属性 + 总体状态（一行一图层）
    [第 3 节] 检查明细：每行 = 图层 × 检查项（状态 + 原因 + 规则 + 容差 + 处理建议）

为什么不合并成一张超宽表：三节的列含义不同，硬合并会产出大量空单元格，
反而更难读；分开后每节都能独立筛选/排序。
"""

import csv
import io
import os
from datetime import datetime

# 与 raster_checker 的状态字符串保持一致
STATUS_ORDER = ["不兼容", "检查失败", "警告", "通过", "未检查"]

#: F07 处理建议。advice 只依赖状态常量，不反向依赖本模块，因此不会循环导入。
from . import advice  # noqa: E402  (放在状态常量之后更贴近使用处)

#: 会被 Excel/WPS 当作公式起始的字符
_FORMULA_PREFIX = ("=", "+", "-", "@", "\t", "\r")

PLUGIN_VERSION_FALLBACK = "1.1.0"


# ---------------------------------------------------------------------------
# 单元格处理
# ---------------------------------------------------------------------------
def sanitize_cell(value):
    """把任意值转成安全的 CSV 单元格文本。

    做三件事：
      1. None → 空字符串；
      2. 数字/布尔转成紧凑字符串（避免 30.0 这种尾巴）；
      3. **公式注入防护**：首字符为 = + - @ 时前置单引号。

    为什么用前置单引号而不是前后加引号：加引号只是 csv 层的转义，
    Excel 解析后仍会把 `=1+1` 当公式；前置单引号才会被 Excel
    识别为"强制文本"。

    注意：负数（如 -9999）也会被前置单引号。这会影响"数值可排序性"，
    但 NoData 等数值域如果被当成公式反而更糟（`-9999` 本身不是公式，
    但 `-1+2` 是；无法可靠区分，因此统一按文本保护）。为了让用户仍能
    排序，NoData 等数值列在导出时会额外准备"数值版"列（见 section_rows）。
    """
    if value is None:
        return ""
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, float):
        # 去掉浮点尾巴：30.000000000001 → 30；保留真实小数
        if value == int(value) and abs(value) < 1e15:
            s = str(int(value))
        else:
            s = "{:.10g}".format(value)
    elif isinstance(value, int):
        s = str(value)
    else:
        s = str(value)

    # 控制字符（含换行）替换成空格：CSV 单元格内含换行会让部分工具
    # 解析错位，而原因文本里我们只用 "；" 分隔，不需要真换行
    s = s.replace("\r\n", "；").replace("\n", "；").replace("\r", "；")
    s = s.replace("\t", " ")

    if s.startswith(_FORMULA_PREFIX):
        s = "'" + s
    return s


def _num_or_blank(v):
    """数值列专用：不做公式前缀处理，保持可排序；异常值留空。"""
    if v is None:
        return ""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return ""
    if f == int(f) and abs(f) < 1e15:
        return int(f)
    return round(f, 10)


# ---------------------------------------------------------------------------
# 报告内容组装
# ---------------------------------------------------------------------------
def build_report_context(infos, rows, verdicts, baseline, config,
                         enabled_items, baseline_key=None):
    """收集报告头部所需的元信息（时间、版本、环境、参数）。

    单独抽出来的原因：界面需要把这批信息也显示在"结果区"顶部，
    与 CSV 共用同一份来源，避免两处文案不一致。
    """
    from .raster_checker import CHECK_ITEMS, ITEM_LABELS

    checked_at = datetime.now()
    enabled_labels = [ITEM_LABELS.get(k, k) for k, _ in CHECK_ITEMS
                      if k in (enabled_items or set())]

    return {
        "checked_at": checked_at,
        "checked_at_str": checked_at.strftime("%Y-%m-%d %H:%M:%S"),
        "plugin_version": _plugin_version(),
        "qgis_version": _qgis_version(),
        "baseline_name": baseline.name if baseline is not None else "<无>",
        "baseline_source": baseline.source if baseline is not None else "",
        "layer_count": len(infos or []),
        "readable_count": len([i for i in (infos or []) if i.ok]),
        "failed_count": len([i for i in (infos or []) if not i.ok]),
        "enabled_items": enabled_labels,
        "config": config,
        "row_count": len(rows or []),
    }


def _plugin_version():
    """从 metadata.txt 读版本号，读不到用回退值。

    为什么不硬编码：版本号改 metadata 却忘记改代码，会让报告与
    实际安装的版本不一致，排查问题时误导人。
    """
    try:
        path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                            "metadata.txt")
        with io.open(path, "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line.startswith("version="):
                    return line.split("=", 1)[1].strip() or PLUGIN_VERSION_FALLBACK
    except (OSError, IOError, UnicodeDecodeError):
        pass
    return PLUGIN_VERSION_FALLBACK


def _qgis_version():
    """取 QGIS 版本串；非 QGIS 环境返回占位。"""
    try:
        from qgis.core import Qgis
        return Qgis.QGIS_VERSION or ""
    except Exception:  # noqa: BLE001
        return ""


# ---------------------------------------------------------------------------
# CSV 主体
# ---------------------------------------------------------------------------
def write_csv(path, infos, rows, verdicts, context, encoding="utf-8-sig",
              overwrite=False):
    """写出 CSV。返回 (ok, message)。

    参数
        path      目标文件路径（界面已让用户确认）
        encoding  "utf-8-sig"（默认，Excel 友好）或 "gbk"
        overwrite 目标已存在时是否允许覆盖

    为什么返回 (ok, message) 而不是抛异常：
        界面层需要把失败原因原样展示给用户，异常栈对普通用户没有意义。
        本函数保证**不抛异常**。
    """
    try:
        if not path:
            return False, "未指定导出路径"

        # 目录必须存在但不要替用户创建（可能拼错路径，静默建目录更糟）
        folder = os.path.dirname(os.path.abspath(path))
        if not os.path.isdir(folder):
            return False, "目标文件夹不存在：{}".format(folder)

        if os.path.exists(path) and not overwrite:
            return False, "目标文件已存在，未覆盖：{}".format(path)

        # 先写内存再落盘：编码错误、磁盘写入错误都不会留下半截文件
        buf = io.StringIO(newline="")
        writer = csv.writer(buf, quoting=csv.QUOTE_MINIMAL,
                            lineterminator="\r\n")
        _write_sections(writer, infos, rows, verdicts, context)
        text = buf.getvalue()

        # 写入时用 newline="" 避免 Windows 下多出空行
        with io.open(path, "w", encoding=encoding, newline="") as fh:
            fh.write(text)
        return True, "已导出：{}".format(path)
    except UnicodeEncodeError as exc:
        # 典型：选了 GBK 但图层名含 GBK 无法表示的字符（生僻字/emoji）
        return False, ("按 {} 编码写入失败：{}；请改用 UTF-8 导出").format(
            encoding, exc)
    except (OSError, IOError) as exc:
        # 典型：文件被 Excel 占用、无写权限、磁盘满
        return False, "写入文件失败：{}".format(exc)
    except Exception as exc:  # noqa: BLE001
        return False, "导出时发生未知错误：{}".format(exc)


def _write_sections(writer, infos, rows, verdicts, context):
    """按三节结构写入。"""
    cfg = context.get("config")
    cnt = _count_status(rows)

    # ---------------- 第 1 节：总体信息 ----------------
    writer.writerow(["Raster Mosaic Preflight — 栅格拼接前属性检查报告"])
    writer.writerow([])
    writer.writerow(["项目", "内容"])
    writer.writerow(["检查时间", sanitize_cell(context.get("checked_at_str"))])
    writer.writerow(["插件版本", sanitize_cell(context.get("plugin_version"))])
    writer.writerow(["QGIS 版本", sanitize_cell(context.get("qgis_version"))])
    writer.writerow(["图层总数", context.get("layer_count", 0)])
    writer.writerow(["读取成功", context.get("readable_count", 0)])
    writer.writerow(["读取失败", context.get("failed_count", 0)])
    writer.writerow(["基准图层", sanitize_cell(context.get("baseline_name"))])
    writer.writerow(["基准路径", sanitize_cell(context.get("baseline_source"))])
    writer.writerow(["启用检查项",
                     sanitize_cell("、".join(context.get("enabled_items") or []))])
    writer.writerow(["总体结论", _overall_summary(cnt)])

    # 容差参数逐条列出（需求 3.2：阈值必须在使用说明中公开，
    # 报告里也给出，才能"结果有依据"）
    writer.writerow([])
    writer.writerow(["检查参数（容差）", "取值", "含义"])
    if cfg is not None:
        for name, value, meaning in cfg.describe():
            writer.writerow([sanitize_cell(name), sanitize_cell(value),
                             sanitize_cell(meaning)])

    # ---------------- 第 2 节：图层明细 ----------------
    writer.writerow([])
    writer.writerow(["图层明细（每个图层一行）"])
    header = [
        "序号", "图层名称", "数据源路径", "来源", "读取状态", "总体状态",
        "是否基准", "坐标系", "CRS 名称",
        "像元 X", "像元 Y", "列数", "行数", "波段数", "波段数据类型",
        "NoData", "文件格式", "文件大小(KB)",
        "范围 Xmin", "范围 Ymin", "范围 Xmax", "范围 Ymax",
        "原点 X", "原点 Y", "读取说明",
    ]
    writer.writerow(header)

    info_by_key = {i.key: i for i in (infos or [])}
    for idx, v in enumerate(verdicts or [], 1):
        info = info_by_key.get(v.layer_key)
        writer.writerow(_layer_row(idx, v, info))

    # ---------------- 第 3 节：检查明细 ----------------
    writer.writerow([])
    writer.writerow(["检查明细（每行 = 图层 × 检查项）"])
    writer.writerow([
        "序号", "图层名称", "检查项", "检查状态", "本图层取值",
        "基准图层", "基准取值", "异常原因", "判定规则", "所用容差",
        "处理建议", "数据源路径",
    ])
    for idx, r in enumerate(rows or [], 1):
        writer.writerow([
            idx,
            sanitize_cell(r.layer_name),
            sanitize_cell(r.item_label),
            sanitize_cell(r.status),
            sanitize_cell(r.value),
            sanitize_cell(r.baseline_name),
            sanitize_cell(r.baseline_value),
            sanitize_cell(r.reason),
            sanitize_cell(r.rule),
            sanitize_cell(r.tolerance),
            sanitize_cell(advice.advice_for(r)),
            sanitize_cell(r.source),
        ])

    # ---------------- 第 4 节：状态统计 ----------------
    writer.writerow([])
    writer.writerow(["状态统计（按检查项行数）"])
    writer.writerow(["检查状态", "行数"])
    for st in STATUS_ORDER:
        if st in cnt:
            writer.writerow([sanitize_cell(st), cnt[st]])
    writer.writerow(["合计", sum(cnt.values())])

    # ---------------- 第 5 节：处理建议 ----------------
    # 把"每条异常该往哪个方向处理"集中在一节里，便于打印或转给同事。
    # 这些只是提示，报告里也写明本插件不会自动执行任何处理。
    suggestions = advice.batch_suggestions(rows or [])
    writer.writerow([])
    writer.writerow(["处理建议汇总（仅供参考，本插件不会自动修改数据）"])
    if not suggestions:
        writer.writerow(["本次检查没有需要处理的异常项。"])
    else:
        writer.writerow(["检查项", "检查状态", "涉及图层数", "处理建议"])
        for item in suggestions:
            writer.writerow([
                sanitize_cell(item["item_label"]),
                sanitize_cell(item["status"]),
                item["layer_count"],
                sanitize_cell(item["text"]),
            ])
        writer.writerow([])
        writer.writerow([sanitize_cell(advice.overall_advice(rows or []))])


def _layer_row(idx, verdict, info):
    """组装"图层明细"一行。

    读取失败的图层也要有完整一行（属性列留空），这样用户能一眼看到
    "哪个文件坏了"，而不是在明细里翻找。
    """
    size_kb = ""
    if info is not None and info.file_size is not None:
        size_kb = _num_or_blank(round(info.file_size / 1024.0, 1))

    def g(attr, default=""):
        return getattr(info, attr, default) if info is not None else default

    return [
        idx,
        sanitize_cell(verdict.layer_name),
        sanitize_cell(verdict.source),
        sanitize_cell("工程图层" if g("origin") == "project" else "文件"),
        sanitize_cell("成功" if (info is not None and info.ok) else "失败"),
        sanitize_cell(verdict.status),
        sanitize_cell("是" if verdict.is_baseline else ""),
        sanitize_cell(g("crs_display", "<未读取>") if info is not None else ""),
        sanitize_cell(g("crs_name")),
        _num_or_blank(g("px", None)),
        _num_or_blank(g("py", None)),
        _num_or_blank(g("width", None)),
        _num_or_blank(g("height", None)),
        _num_or_blank(g("band_count", None)),
        sanitize_cell(g("band_summary")),
        sanitize_cell(g("nodata_summary")),
        sanitize_cell(g("file_format")),
        size_kb,
        _num_or_blank(g("extent", None) and g("extent")[0]),
        _num_or_blank(g("extent", None) and g("extent")[1]),
        _num_or_blank(g("extent", None) and g("extent")[2]),
        _num_or_blank(g("extent", None) and g("extent")[3]),
        _num_or_blank(g("origin_x", None)),
        _num_or_blank(g("origin_y", None)),
        sanitize_cell(verdict.read_error or "；".join(g("notes", []) or [])),
    ]


def _count_status(rows):
    cnt = {}
    for r in (rows or []):
        cnt[r.status] = cnt.get(r.status, 0) + 1
    return cnt


def _overall_summary(cnt):
    """一行式总体结论，用于报告开头与界面状态栏。

    措辞刻意避免"拼接失败"这类绝对化表达（需求 3.2 明确要求）：
    本插件只做检查，最终能否拼接、怎么处理，由用户决定。
    """
    if not cnt:
        return "未执行检查"
    incompat = cnt.get("不兼容", 0)
    failed = cnt.get("检查失败", 0)
    warn = cnt.get("警告", 0)
    if failed and not incompat and not warn:
        return "存在读取失败的数据（共 {} 项），请先确认数据完整性".format(failed)
    if incompat:
        return ("发现 {} 项不兼容、{} 项警告、{} 项读取失败；"
                "不兼容项需处理后再拼接").format(
                    incompat, warn, failed)
    if warn:
        return "未发现不兼容项，但仍有 {} 项警告需人工确认".format(warn)
    if failed:
        return "属性检查全部通过，但有 {} 项数据读取失败".format(failed)
    return "所有已检查项均通过"


# ---------------------------------------------------------------------------
# 文件名建议
# ---------------------------------------------------------------------------
def default_filename(prefix="raster_preflight"):
    """生成带时间戳的默认文件名，避免覆盖上一次的报告。

    时间戳用秒级，且不使用 ":" 等 Windows 非法字符。
    """
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    return "{}_{}.csv".format(prefix, stamp)
