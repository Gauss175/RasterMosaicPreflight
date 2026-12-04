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
raster_checker.py
=================================================================
职责（对应需求文档 F03 / F04 / 三、3.1 / 3.2）：
    对一批 RasterInfo 逐项做拼接前兼容性检查，产出可直接绑定到
    表格的数据结构（每行 = 一个图层 × 一项检查）。

为什么把"阈值"集中在本文件顶部
--------------------------------
需求 3.2 明确要求"阈值应在代码中集中配置，并在使用说明中公开"，
并且"不要把所有差异一律标记为拼接失败"。因此：

    * 所有数值容差、状态判定都集中在 CheckConfig 里；
    * 每条检查结果都带 rule（用了什么规则）与 tolerance（用了什么容差），
      使"结果有依据"（需求十.3）可被追溯到具体属性 + 规则 + 容差。

四级状态（需求 3.2）
--------------------
    PASS      通过      —— 符合拼接要求
    WARNING   警告      —— 有差异，可能仍需人工确认
    INCOMPAT  不兼容    —— 按规则不适合直接拼接
    FAILED    检查失败  —— 该栅格读取失败，无法判断

关键设计决策与理由
------------------
1. **基准图层（baseline）**：多项检查（分辨率、波段、类型、NoData、范围、
   对齐）本质上都是"两两比较"。对 N 个图层做 N² 次比较既慢又难展示，
   所以引入"当前基准"：默认取列表第一个成功读取的图层，用户可以
   在界面上改成任意一个。所有比较都相对基准进行，结论写成
   "相对 <基准名> 而言"——这样每一条异常都能落到"哪个图层 vs 谁"。
   若一个图层与基准不兼容，**不会**把它自动变成新基准（那会让
   结论随顺序漂移，不可复现）；用户想换视角就手动切换基准。

2. **CRS 比较**（需求三.1 第一条）：优先比较权威标识（EPSG 代码）；
   两边都没有权威标识时，退化为比较规范化 WKT/PROJ4 表达式。
   **绝不只比显示名称**——名称可被本地化，同名可能是不同坐标系，
   不同名也可能是同一坐标系。

3. **分辨率比较**（需求三.1 第二条）：X、Y 分别比较，用可配置相对/绝对
   容差。X 与 Y 也不假设相等（DEM 常有方形像元，但重采样后的数据
   可能有轻微的各向异性）。

4. **网格对齐**（需求 3.1 的特别说明，最容易做错的一项）：
   - 前提：同 CRS 且像元大小一致。"CRS 或分辨率不同时应先给出
     前置条件不满足的提示，避免产生误导性结论"——所以这里返回
     PRECONDITION 而非直接判不兼容。
   - 只对**北向上**栅格（旋转分量为 0）计算"原点差 / 像元大小"，
     且只判断"是否接近整数 + 余数是否接近 0"。
   - 判断用"到最近整数的距离 × 像元大小 ≤ 容差"，而不是直接比较
     浮点商是否等于整数（浮点完全相等是不可靠的）。
   - 含旋转参数时不做整除判断（旋转栅格的原点偏移含义不同），
     标为"无法按整数倍判断，需人工确认"。

5. **空间范围**：先判断是否有交集；无交集 → 不兼容。有交集时进一步
   报告"被覆盖比例"，因为拼接最怕的不是完全不交，而是**部分重叠**：
   重叠区可能只是边角擦碰（通常可接受），也可能大规模重叠
   （数据重复，需人工确认）。因此重叠不是非黑即白，而是分级提示。

6. **不修改任何东西**：本模块是纯函数式比较，只读 RasterInfo，
   不碰原始文件（需求 7.1 一条硬性要求）。

用到的接口
----------
    QgsCoordinateReferenceSystem（crs 比较）
    QgsCoordinateTransform + transformBoundingBox（跨 CRS 范围比较）
    QgsRectangle.intersect()（交集）
"""

import math

# ---------------------------------------------------------------------------
# 状态常量（与界面颜色一一对应，见 ui/main_dialog.py）
# ---------------------------------------------------------------------------
STATUS_PASS = "通过"
STATUS_WARNING = "警告"
STATUS_INCOMPAT = "不兼容"
STATUS_FAILED = "检查失败"

#: 未检查（用户没有勾选该项，或该项被前置条件跳过）
STATUS_SKIPPED = "未检查"

#: 检查项在内部使用的稳定 id —— 界面勾选框、CSV 列、配置键都用它，
#: 避免中文文案以后改字导致配置失配。
CHECK_ITEMS = [
    ("crs", "坐标系（CRS）"),
    ("resolution", "像元分辨率"),
    ("band_count", "波段数量"),
    ("dtype", "波段数据类型"),
    ("nodata", "NoData 值"),
    ("extent", "空间范围（交集）"),
    ("grid", "像元网格对齐"),
]

#: id → 中文名，供报告/日志使用
ITEM_LABELS = dict(CHECK_ITEMS)


# ---------------------------------------------------------------------------
# 集中配置
# ---------------------------------------------------------------------------
class CheckConfig(object):
    """检查参数（全部容差与判定阈值集中在此，需求 3.2）。

    所有字段都可由界面"检查规则区"覆盖；这里的默认值经过实测，
    对常见遥感影像（10m/30m/1m 像元）不会产生误报。
    """

    def __init__(self, **kw):
        # --- 分辨率容差 ------------------------------------------------
        # 采用"相对容差 + 绝对容差"双保险：相对容差处理 30m vs 30.0000001m
        # 这类浮点噪声；绝对容差处理极小像元（0.01m）时的舍入误差。
        # 判定式：|a-b| <= max(abs_tol, rel_tol * max(|a|,|b|))
        self.res_abs_tol = 1e-6      # 米（或 CRS 单位）为单位
        self.res_rel_tol = 1e-6

        # --- 网格对齐容差 ----------------------------------------------
        # 原点差相对像元大小的余量。例如 10m 像元、偏移 0.0001m 视为对齐。
        # 用"地面距离（米）"表达而不是"像元比例"，因为用户更容易理解
        # "偏移小于 1 毫米" 这种说法。
        self.grid_abs_tol = 1e-3     # 单位同 CRS

        # --- 数值比较容差（NoData / 数据类型强度）---------------------
        self.nodata_abs_tol = 1e-9

        # --- 空间范围 --------------------------------------------------
        # 边贴边的相邻瓦片是正常拼接场景，其交集面积恰好为 0。
        # 若只判断"交集是否为空"，相邻瓦片会被误报为"无交集/不兼容"，
        # 属于需求十.4 明令要避免的误报。因此这里允许一个"缝隙容差"：
        # 两范围之间只要缝隙不超过该容差（以像元为单位换算成地面距离），
        # 就按"边界相接"处理，判为可拼接。
        self.overlap_edge_tol_px = 1.0

        # 重叠比例高于此值且交并比同样很高时，视为"范围几乎完全重合"，
        # 提示人工确认是重复导入还是有意的大重叠。
        # 用交并比（IoU）而不是单边重叠率：单边重叠率 99% 可能只是
        # "小图叠在大图上"，IoU 高才说明两幅范围基本一样大且重合。
        #
        # 阈值取 0.9999 而不是 0.9/0.98 的原因：真实镶嵌作业里相邻影像
        # 常为实现接缝羽化而**有意**保留几十到几百米的重叠，重叠本身
        # 完全正常。真正值得提示的只有"两幅范围几乎分毫不差"——
        # 那才典型地指向同一景被导入两次。阈值放低会把正常作业误报成
        # 重复数据（需求十.4 要求避免误报）。
        self.overlap_confirm_iou = 0.9999
        # 低于此重叠率视为边角轻微擦碰，可拼接，不提示。
        self.overlap_min_ratio = 0.001

        for k, v in kw.items():
            if hasattr(self, k):
                setattr(self, k, v)
            else:
                # 未知键直接报错，避免用户以为改了配置其实没生效
                raise KeyError("未知的检查参数: {}".format(k))

    # -- 供界面/文档展示 ----------------------------------------------
    def describe(self):
        """返回 [(参数名, 展示值, 含义), ...]，用于"规则说明"面板与 CSV。"""
        return [
            ("res_abs_tol", self.res_abs_tol, "分辨率绝对容差（CRS 单位）"),
            ("res_rel_tol", self.res_rel_tol, "分辨率相对容差（比例）"),
            ("grid_abs_tol", self.grid_abs_tol, "网格原点偏移容差（CRS 单位）"),
            ("nodata_abs_tol", self.nodata_abs_tol, "NoData 比较容差"),
            ("overlap_min_ratio", self.overlap_min_ratio, "视为擦边重叠的最小比例"),
            ("overlap_confirm_iou", self.overlap_confirm_iou,
             "视为范围几乎重合、需人工确认的交并比阈值"),
            ("overlap_edge_tol_px", self.overlap_edge_tol_px,
             "判定边界相接所允许的缝隙（像元）"),
        ]


# ---------------------------------------------------------------------------
# 单条检查结果
# ---------------------------------------------------------------------------
class CheckResult(object):
    """一行检查结果（绑定到结果表格的一行）。

    字段刻意保持扁平，方便直接塞进 CSV 与 QTableWidget。
    """

    __slots__ = ("layer_key", "layer_name", "source", "item", "item_label",
                 "status", "value", "baseline_name", "baseline_value",
                 "reason", "rule", "tolerance", "detail")

    def __init__(self, layer_key, layer_name, source, item, status,
                 value="", baseline_name="", baseline_value="",
                 reason="", rule="", tolerance="", detail=""):
        self.layer_key = layer_key
        self.layer_name = layer_name
        self.source = source
        self.item = item
        self.item_label = ITEM_LABELS.get(item, item)
        self.status = status
        self.value = value
        self.baseline_name = baseline_name
        self.baseline_value = baseline_value
        self.reason = reason
        self.rule = rule
        self.tolerance = tolerance
        self.detail = detail          # 供"详情"弹窗使用的补充文本

    def __repr__(self):
        return "<CheckResult {} {} {}>".format(
            self.layer_name, self.item, self.status)


class LayerVerdict(object):
    """一个图层的总体结论（取所有已检查项里最差的状态）。"""

    __slots__ = ("layer_key", "layer_name", "source", "status",
                 "counts", "is_baseline", "read_error")

    def __init__(self, layer_key, layer_name, source, status,
                 counts=None, is_baseline=False, read_error=""):
        self.layer_key = layer_key
        self.layer_name = layer_name
        self.source = source
        self.status = status
        self.counts = counts or {}
        self.is_baseline = is_baseline
        self.read_error = read_error


#: 状态严重度，用于"取最差"与排序
SEVERITY = {
    STATUS_PASS: 0,
    STATUS_SKIPPED: 1,
    STATUS_WARNING: 2,
    STATUS_INCOMPAT: 3,
    STATUS_FAILED: 4,
}


def worst_status(statuses):
    """从若干状态里取最严重的一个。

    空集合返回"未检查"——此时没有任何检查项被执行，不能说"通过"。
    非空集合从"通过"起算：如果所有项都是通过，结果就是通过。

    注意：不能把"未检查"当作初值。SEVERITY 里"未检查"的等级高于"通过"，
    用它当起点会让"全部通过"被算成"未检查"（这是一个真实踩过的坑：
    每项都 OK 的图层在总览里显示"未检查"）。
    """
    seen = False
    best = STATUS_PASS
    for s in statuses:
        seen = True
        if SEVERITY.get(s, 0) > SEVERITY.get(best, 0):
            best = s
    return best if seen else STATUS_SKIPPED


# ---------------------------------------------------------------------------
# 工具函数
# ---------------------------------------------------------------------------
def _num(v, nd=6):
    """数值 → 简洁字符串，避免表格里出现 30.000000000001。"""
    if v is None:
        return ""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return str(v)
    if f == int(f) and abs(f) < 1e15:
        return str(int(f))
    return "{:.{}g}".format(f, max(nd, 1))


def _close(a, b, abs_tol, rel_tol=0.0):
    """通用近似相等：|a-b| <= max(abs_tol, rel_tol*max(|a|,|b|))。

    为什么不用 math.isclose 的默认值：默认 rel_tol=1e-9 对"米"为单位的
    像元大小过严（1e-9 * 30 = 3e-8 米），而实际数据经重投影/格式转换后
    常有 1e-6 量级的抖动。这里把两个容差显式暴露给用户配置。
    """
    try:
        a, b = float(a), float(b)
    except (TypeError, ValueError):
        return False
    scale = max(abs(a), abs(b), 1e-30)
    return abs(a - b) <= max(abs_tol, rel_tol * scale)


def _fmt_extent(ext):
    """范围 → "(xmin, ymin, xmax, ymax)" 形式，便于对照。"""
    if not ext:
        return "<无范围>"
    return "({:.6g}, {:.6g}, {:.6g}, {:.6g})".format(*ext)


def _pick_defined(value, unit_hint=""):
    """给"分辨率"这类可能取 X 或 Y 的字段生成展示串。"""
    return "{} {}".format(_num(value), unit_hint).strip()


# ---------------------------------------------------------------------------
# 主检查器
# ---------------------------------------------------------------------------
class RasterChecker(object):
    """执行 7 项检查。构造时传入图层列表与基准，调用 run() 得到结果。

    用法：
        checker = RasterChecker(infos, config, enabled_items, baseline_key)
        rows, verdicts = checker.run()
    """

    def __init__(self, infos, config=None, enabled_items=None,
                 baseline_key=None):
        """
        infos        : RasterInfo 列表（含 ok=False 的失败项）
        config       : CheckConfig；缺省用默认值
        enabled_items: 要执行的检查项 id 集合；None 表示全部
        baseline_key : 基准图层的 RasterInfo.key；None 表示自动挑选
        """
        self.infos = list(infos or [])
        self.config = config or CheckConfig()
        self.enabled = set(enabled_items) if enabled_items is not None else {
            k for k, _ in CHECK_ITEMS}
        self.rows = []
        self.verdicts = []

        # 基准只从"读取成功"的图层里挑；全部失败时 baseline 为 None，
        # 此时所有检查项都会因为没有参照物而给出说明性结果，而不是崩溃。
        ok_infos = [i for i in self.infos if i.ok]
        self.baseline = None
        if baseline_key:
            for i in ok_infos:
                if i.key == baseline_key:
                    self.baseline = i
                    break
        if self.baseline is None and ok_infos:
            self.baseline = ok_infos[0]

    # -- 对外 ----------------------------------------------------------
    def run(self):
        """执行全部检查，返回 (rows, verdicts)。**永不抛异常**。"""
        self.rows = []
        self.verdicts = []
        for info in self.infos:
            try:
                self._check_layer(info)
            except Exception as exc:  # noqa: BLE001
                # 单层检查内部异常，不能中断整批（需求 7.1）
                self.rows.append(CheckResult(
                    info.key, info.name, info.source, "internal", STATUS_FAILED,
                    reason="检查过程发生内部异常: {}".format(exc),
                    rule="插件内部保护", tolerance="—"))
        self._build_verdicts()
        return self.rows, self.verdicts

    # -- 单个图层 ------------------------------------------------------
    def _check_layer(self, info):
        # 读取失败：7 项检查都没法做，只产出一行"检查失败"总括
        # （而不是 7 行重复的失败，避免表格噪音）
        if not info.ok:
            self.rows.append(CheckResult(
                info.key, info.name, info.source, "read", STATUS_FAILED,
                value="",
                reason=info.error or "无法读取该栅格",
                rule="读取失败时不做属性比较",
                tolerance="—",
                detail=self._failed_detail(info)))
            return

        for item, _label in CHECK_ITEMS:
            if item not in self.enabled:
                self.rows.append(CheckResult(
                    info.key, info.name, info.source, item, STATUS_SKIPPED,
                    value="", reason="用户未启用该检查项",
                    rule="—", tolerance="—"))
                continue
            handler = getattr(self, "_check_" + item, None)
            if handler is None:
                continue
            try:
                handler(info)
            except Exception as exc:  # noqa: BLE001
                self.rows.append(CheckResult(
                    info.key, info.name, info.source, item, STATUS_FAILED,
                    reason="该项检查异常: {}".format(exc),
                    rule="插件内部保护", tolerance="—"))

    @staticmethod
    def _failed_detail(info):
        lines = ["读取路径: {}".format(info.reader or "—")]
        if info.error:
            lines.append("错误信息: {}".format(info.error))
        if info.notes:
            lines.append("备注: " + "；".join(info.notes))
        return "\n".join(lines)

    # -- 基准相关 ------------------------------------------------------
    def _no_baseline(self, info, item, reason=None):
        """没有可比对的基准时，给出"无法判断"而不是判错。"""
        self.rows.append(CheckResult(
            info.key, info.name, info.source, item, STATUS_WARNING,
            value="", reason=reason or "没有可用的基准图层，无法比较",
            rule="需要至少两个可读取的图层", tolerance="—"))
        return True

    # ------------------------------------------------------------------
    # 1) CRS
    # ------------------------------------------------------------------
    def _check_crs(self, info):
        base = self.baseline
        if base is None:
            self._no_baseline(info, "crs")
            return

        my = info.crs_authid or info.crs_canonical or ""
        ref = base.crs_authid or base.crs_canonical or ""
        rule = ("优先比较权威标识（如 EPSG 代码）；权威标识不同或缺失时，"
                "再比较规范化 WKT/PROJ4 表达式；不比较显示名称")

        # 双方都没有 CRS：不能判通过（不知道是不是同一套），给警告
        if not my and not ref:
            self.rows.append(CheckResult(
                info.key, info.name, info.source, "crs", STATUS_WARNING,
                value="<未定义>", baseline_name=base.name,
                baseline_value="<未定义>",
                reason="两个图层都没有定义坐标系，无法确认是否可以拼接",
                rule=rule, tolerance="—"))
            return
        # 一方缺失：明确指向是哪一个缺失
        if not my or not ref:
            missing = info.name if not my else base.name
            self.rows.append(CheckResult(
                info.key, info.name, info.source, "crs", STATUS_INCOMPAT,
                value=info.crs_display, baseline_name=base.name,
                baseline_value=base.crs_display,
                reason="图层「{}」没有坐标系定义，与另一图层不可直接拼接".format(missing),
                rule=rule, tolerance="—"))
            return

        # 判定顺序：
        #   1) 两边都有权威标识且相同 → 同一 CRS
        #   2) 权威标识不同（或某一边缺失）→ 用规范化表达式复核一次。
        #      复核是有意义的：EPSG:4326 与 OGC:CRS84 是同一坐标系的不同编码，
        #      而自定义 UTM 50N 的 ESRI WKT 也可能与 EPSG:32650 数学等价。
        #      但**不能**只靠名称——名称可本地化、可重复。
        #   3) 复核也失败 → 判定为不同
        same = False
        if info.crs_authid and base.crs_authid:
            same = (info.crs_authid == base.crs_authid)
        if not same and info.crs_canonical and base.crs_canonical:
            same = (info.crs_canonical == base.crs_canonical)
            if same and info.crs_authid and base.crs_authid \
                    and info.crs_authid != base.crs_authid:
                # 数学等价但编码不同：判通过，同时把情况写进说明，
                # 避免用户以后看到两个不同 EPSG 却"通过"而困惑
                rule = (rule + "；本例两个编码不同但 PROJ4 表达式一致，"
                               "已按等价坐标系处理")

        if same:
            self.rows.append(CheckResult(
                info.key, info.name, info.source, "crs", STATUS_PASS,
                value=info.crs_display, baseline_name=base.name,
                baseline_value=base.crs_display,
                reason="与基准坐标系一致",
                rule=rule, tolerance="精确一致"))
        else:
            self.rows.append(CheckResult(
                info.key, info.name, info.source, "crs", STATUS_INCOMPAT,
                value=info.crs_display, baseline_name=base.name,
                baseline_value=base.crs_display,
                reason=("坐标系不同：本图层为 {}，基准为 {}；"
                        "直接拼接会产生位置错位，需要先统一坐标系").format(
                            info.crs_display, base.crs_display),
                rule=rule, tolerance="精确一致",
                detail=self._crs_detail(info, base)))

    @staticmethod
    def _crs_detail(info, base):
        return ("本图层 CRS: {}\n  名称: {}\n  PROJ4: {}\n"
                "基准 CRS: {}\n  名称: {}\n  PROJ4: {}\n"
                "提示：本插件只做检查，不会自动重投影。").format(
            info.crs_display, info.crs_name or "—", info.crs_proj or "—",
            base.crs_display, base.crs_name or "—", base.crs_proj or "—")

    # ------------------------------------------------------------------
    # 2) 分辨率
    # ------------------------------------------------------------------
    def _check_resolution(self, info):
        base = self.baseline
        if base is None:
            self._no_baseline(info, "resolution")
            return
        if info.px is None or info.py is None:
            self.rows.append(CheckResult(
                info.key, info.name, info.source, "resolution", STATUS_WARNING,
                value="<未知>", baseline_name=base.name,
                baseline_value=self._res_str(base),
                reason="该栅格缺少像元尺寸信息（可能没有 GeoTransform）",
                rule="需要 GeoTransform 才能比较", tolerance="—"))
            return
        if base.px is None or base.py is None:
            self.rows.append(CheckResult(
                info.key, info.name, info.source, "resolution", STATUS_WARNING,
                value=self._res_str(info), baseline_name=base.name,
                baseline_value="<未知>",
                reason="基准图层缺少像元尺寸信息，无法比较",
                rule="需要 GeoTransform 才能比较", tolerance="—"))
            return

        cfg = self.config

        # 前置条件：不同 CRS 下，"10 米"和"10 度"都是 10，数值相等但物理
        # 含义完全不同。若直接比较大小就会给出"分辨率一致"的假结论
        # （这正是需求 3.1 提醒的"误导性结论"）。因此先检查坐标系。
        rel = self._crs_relation(info, base)
        if rel != "same":
            why = ("两图层坐标系不同" if rel == "diff"
                   else "至少有一个图层未定义坐标系")
            self.rows.append(CheckResult(
                info.key, info.name, info.source, "resolution", STATUS_WARNING,
                value=self._res_str(info), baseline_name=base.name,
                baseline_value=self._res_str(base),
                reason=("前置条件不满足：{}，像元数值不可直接比较"
                        "（单位可能是米或度）；请先确认并统一坐标系"
                        "再判断分辨率").format(why),
                rule="不同 CRS 下不判定分辨率是否一致",
                tolerance="—"))
            return

        ok_x = _close(info.px, base.px, cfg.res_abs_tol, cfg.res_rel_tol)
        ok_y = _close(info.py, base.py, cfg.res_abs_tol, cfg.res_rel_tol)

        rule = ("X、Y 分别比较；|a-b| <= max(绝对容差, 相对容差 × max(|a|,|b|))")
        tol = "绝对 {} / 相对 {}".format(_num(cfg.res_abs_tol), _num(cfg.res_rel_tol))

        if ok_x and ok_y:
            self.rows.append(CheckResult(
                info.key, info.name, info.source, "resolution", STATUS_PASS,
                value=self._res_str(info), baseline_name=base.name,
                baseline_value=self._res_str(base),
                reason="与基准像元大小一致", rule=rule, tolerance=tol))
        else:
            parts = []
            if not ok_x:
                parts.append("X 方向 {} vs {}".format(_num(info.px), _num(base.px)))
            if not ok_y:
                parts.append("Y 方向 {} vs {}".format(_num(info.py), _num(base.py)))
            self.rows.append(CheckResult(
                info.key, info.name, info.source, "resolution", STATUS_INCOMPAT,
                value=self._res_str(info), baseline_name=base.name,
                baseline_value=self._res_str(base),
                reason=("像元大小不同（{}）；不同分辨率直接拼接会产生"
                        "拉伸/压缩失真，需要先重采样").format("；".join(parts)),
                rule=rule, tolerance=tol))

    @staticmethod
    def _res_str(info):
        return "{} × {}".format(_num(info.px), _num(info.py))

    # ------------------------------------------------------------------
    # 3) 波段数量
    # ------------------------------------------------------------------
    def _check_band_count(self, info):
        base = self.baseline
        if base is None:
            self._no_baseline(info, "band_count")
            return
        if info.band_count is None or base.band_count is None:
            self.rows.append(CheckResult(
                info.key, info.name, info.source, "band_count", STATUS_WARNING,
                value="<未知>", baseline_name=base.name,
                baseline_value=_num(base.band_count),
                reason="波段数量信息缺失，无法比较",
                rule="需要成功读取波段数", tolerance="—"))
            return
        rule = "波段数不同即给警告（需求 3.1 判定：不判为不兼容）"
        if info.band_count == base.band_count:
            self.rows.append(CheckResult(
                info.key, info.name, info.source, "band_count", STATUS_PASS,
                value="{} 波段".format(info.band_count), baseline_name=base.name,
                baseline_value="{} 波段".format(base.band_count),
                reason="与基准波段数一致", rule=rule, tolerance="精确一致"))
        else:
            self.rows.append(CheckResult(
                info.key, info.name, info.source, "band_count", STATUS_WARNING,
                value="{} 波段".format(info.band_count), baseline_name=base.name,
                baseline_value="{} 波段".format(base.band_count),
                reason=("波段数不同（本图层 {}，基准 {}）；"
                        "拼接后可能出现空波段或波段被截断，需人工确认").format(
                            info.band_count, base.band_count),
                rule=rule, tolerance="精确一致"))

    # ------------------------------------------------------------------
    # 4) 波段数据类型
    # ------------------------------------------------------------------
    def _check_dtype(self, info):
        base = self.baseline
        if base is None:
            self._no_baseline(info, "dtype")
            return
        if not info.band_dtypes or not base.band_dtypes:
            self.rows.append(CheckResult(
                info.key, info.name, info.source, "dtype", STATUS_WARNING,
                value="<未知>", baseline_name=base.name,
                baseline_value=base.band_summary or "<未知>",
                reason="缺少波段数据类型信息，无法比较",
                rule="需要成功读取波段类型", tolerance="—"))
            return

        rule = ("按波段序号逐一比较；类型不同给警告（需求 3.1 判定："
                "不判为不兼容），并在说明中标注是精度提升还是下降")
        # 波段数不同时，只比较两边都存在的波段，剩余差异由"波段数量"项负责
        n = min(len(info.band_dtypes), len(base.band_dtypes))
        diffs = []
        for i in range(n):
            a, b = info.band_dtypes[i], base.band_dtypes[i]
            if a != b:
                diffs.append((i + 1, a, b,
                              _dtype_direction(b, a)))

        if not diffs:
            self.rows.append(CheckResult(
                info.key, info.name, info.source, "dtype", STATUS_PASS,
                value=info.band_summary, baseline_name=base.name,
                baseline_value=base.band_summary,
                reason="共 {} 个波段的类型与基准一致".format(n),
                rule=rule, tolerance="精确一致"))
            return

        descr = []
        for idx, a, b, direction in diffs:
            descr.append("B{}: {} ← {}".format(idx, a, b))
            if direction:
                descr[-1] += "（{}）".format(direction)
        self.rows.append(CheckResult(
            info.key, info.name, info.source, "dtype", STATUS_WARNING,
            value=info.band_summary, baseline_name=base.name,
            baseline_value=base.band_summary,
            reason="数据类型不同：" + "；".join(descr),
            rule=rule, tolerance="精确一致",
            detail=self._dtype_detail(info, base, diffs)))

    @staticmethod
    def _dtype_detail(info, base, diffs):
        lines = ["本图层波段类型: {}".format(info.band_summary),
                 "基准波段类型: {}".format(base.band_summary)]
        loses = [d for d in diffs if "下降" in (d[3] or "")]
        if loses:
            lines.append("注意：有 {} 个波段从高精度转为低精度，"
                         "拼接时可能发生截断或饱和。".format(len(loses)))
        lines.append("提示：本插件只做检查，不会自动转换数据类型。")
        return "\n".join(lines)

    # ------------------------------------------------------------------
    # 5) NoData
    # ------------------------------------------------------------------
    def _check_nodata(self, info):
        base = self.baseline
        if base is None:
            self._no_baseline(info, "nodata")
            return
        if not info.band_nodata or not base.band_nodata:
            self.rows.append(CheckResult(
                info.key, info.name, info.source, "nodata", STATUS_WARNING,
                value="<未知>", baseline_name=base.name,
                baseline_value=base.nodata_summary or "<未知>",
                reason="缺少 NoData 信息，无法比较",
                rule="需要成功读取 NoData", tolerance="—"))
            return

        cfg = self.config
        rule = ("逐波段比较 NoData；不同即给警告并要求人工确认"
                "（需求 3.1：不判为不兼容）")
        tol = "绝对 {}".format(_num(cfg.nodata_abs_tol))
        n = min(len(info.band_nodata), len(base.band_nodata))
        diffs = []
        for i in range(n):
            a, b = info.band_nodata[i], base.band_nodata[i]
            if a is None and b is None:
                continue
            if (a is None) != (b is None):
                diffs.append((i + 1, a, b))
                continue
            if not _close(a, b, cfg.nodata_abs_tol):
                diffs.append((i + 1, a, b))

        if not diffs:
            self.rows.append(CheckResult(
                info.key, info.name, info.source, "nodata", STATUS_PASS,
                value=info.nodata_summary, baseline_name=base.name,
                baseline_value=base.nodata_summary,
                reason="NoData 设置与基准一致", rule=rule, tolerance=tol))
            return

        descr = []
        for idx, a, b in diffs:
            sa = "<未设置>" if a is None else _num(a)
            sb = "<未设置>" if b is None else _num(b)
            descr.append("B{}: {} ← {}".format(idx, sa, sb))
        self.rows.append(CheckResult(
            info.key, info.name, info.source, "nodata", STATUS_WARNING,
            value=info.nodata_summary, baseline_name=base.name,
            baseline_value=base.nodata_summary,
            reason=("NoData 不一致（" + "；".join(descr) + "）；"
                    "拼接后可能出现黑边/白边或被误当作有效值，"
                    "需要人工确认"),
            rule=rule, tolerance=tol,
            detail=self._nodata_detail(info, base, diffs)))

    @staticmethod
    def _nodata_detail(info, base, diffs):
        lines = ["本图层 NoData: {}".format(info.nodata_summary),
                 "基准 NoData: {}".format(base.nodata_summary)]
        for idx, a, b in diffs:
            if a is None or b is None:
                lines.append(
                    "B{}：一方未设置 NoData。未设置时，像元值 {}（或 0）"
                    "会被当成有效数据参与拼接。".format(idx, "0"))
        lines.append("提示：本插件只做检查，不会修改任何 NoData 值。")
        return "\n".join(lines)

    # ------------------------------------------------------------------
    # 6) 空间范围
    # ------------------------------------------------------------------
    def _check_extent(self, info):
        base = self.baseline
        if base is None:
            self._no_baseline(info, "extent")
            return
        if not info.extent or not base.extent:
            self.rows.append(CheckResult(
                info.key, info.name, info.source, "extent", STATUS_WARNING,
                value=_fmt_extent(info.extent), baseline_name=base.name,
                baseline_value=_fmt_extent(base.extent),
                reason="缺少空间范围信息（可能没有 GeoTransform），无法判断是否相交",
                rule="需要有效的范围", tolerance="—"))
            return

        rule = ("前置条件：同 CRS。满足后先判断是否有交集；交集面积为零但"
                "两范围边界相接（缝隙在容差内）时判为可拼接；无交集且不相接"
                "→ 不兼容；有交集时用交并比判断是否为范围几乎完全重合")

        # 前置条件：同 CRS（需求 3.1）。
        # 为什么不同 CRS 时不做"把范围转换过去再比"：bbox 转换只有在两侧
        # 坐标系都正确时才有意义。若某个图层的 CRS 标错（实际数据是另一个
        # 坐标系），转换后得到的框会跑到地球另一端，于是算出"毫无交集"，
        # 给出一个语气非常确定、实际上完全错误的"不兼容"结论——正是需求
        # 3.1 明令要避免的误导性结论。宁可诚实地说"前置条件不满足"。
        rel = self._crs_relation(info, base)
        if rel != "same":
            why = ("两图层坐标系不同，范围数值不可直接比较，也无法可靠转换"
                   if rel == "diff" else "至少有一个图层未定义坐标系")
            self.rows.append(CheckResult(
                info.key, info.name, info.source, "extent", STATUS_WARNING,
                value=_fmt_extent(info.extent), baseline_name=base.name,
                baseline_value=_fmt_extent(base.extent),
                reason=("前置条件不满足：{}；请先统一坐标系再判断空间范围"
                        "是否有交集").format(why),
                rule=rule, tolerance="—"))
            return
        ref_ext = tuple(base.extent)

        # 基准自身：与自己比较永远是"完全重合"，但那是恒真的废话，
        # 不能因此给基准图层打上"可能是重复数据"的警告。
        if info.key == base.key:
            self.rows.append(CheckResult(
                info.key, info.name, info.source, "extent", STATUS_PASS,
                value=_fmt_extent(info.extent), baseline_name=base.name,
                baseline_value="（基准本身）",
                reason="这是基准图层本身，范围检查不适用；其他图层将与之比较",
                rule=rule, tolerance="—",
                detail=self._extent_detail(info, base, ref_ext, None)))
            return

        cfg = self.config
        # 缝隙容差：以基准像元大小为准换算成地面距离，1 个像元以内都算"相接"
        px = base.px or info.px or 0.0
        py = base.py or info.py or 0.0
        edge_tol_x = cfg.overlap_edge_tol_px * px
        edge_tol_y = cfg.overlap_edge_tol_px * py
        tol = "边界相接容差 {} × {}（像元）".format(
            _num(cfg.overlap_edge_tol_px), _num(px))

        inter = _intersect(info.extent, ref_ext)
        gap_x, gap_y = _gap(info.extent, ref_ext)

        # --- 情况 A：有实际重叠面积 -----------------------------------
        if inter is not None:
            owned, shared, union = _area_stats(info.extent, ref_ext, inter)
            ratio = (shared / owned) if owned > 0 else 0.0
            iou = (shared / union) if union > 0 else 0.0
            pct = "{:.2%}".format(min(ratio, 1.0))

            if iou >= cfg.overlap_confirm_iou:
                # 几乎没有"净增益"的重叠：典型是同一景被导入两次
                self.rows.append(CheckResult(
                    info.key, info.name, info.source, "extent", STATUS_WARNING,
                    value=_fmt_extent(info.extent), baseline_name=base.name,
                    baseline_value=_fmt_extent(base.extent),
                    reason=("与基准范围几乎完全重合（交并比 {:.2%}）；"
                            "可能是重复导入的同一景数据，需人工确认").format(iou),
                    rule=rule, tolerance=tol,
                    detail=self._extent_detail(info, base, ref_ext, inter)))
            elif ratio < cfg.overlap_min_ratio:
                self.rows.append(CheckResult(
                    info.key, info.name, info.source, "extent", STATUS_PASS,
                    value=_fmt_extent(info.extent), baseline_name=base.name,
                    baseline_value=_fmt_extent(base.extent),
                    reason=("与基准仅有极小面积重叠（占本图层 {}），"
                            "属于边角相接，可参与拼接").format(pct),
                    rule=rule, tolerance=tol,
                    detail=self._extent_detail(info, base, ref_ext, inter)))
            else:
                self.rows.append(CheckResult(
                    info.key, info.name, info.source, "extent", STATUS_PASS,
                    value=_fmt_extent(info.extent), baseline_name=base.name,
                    baseline_value=_fmt_extent(base.extent),
                    reason=("与基准范围有交集（重叠占本图层 {}，"
                            "交并比 {:.2%}），可参与拼接").format(pct, iou),
                    rule=rule, tolerance=tol,
                    detail=self._extent_detail(info, base, ref_ext, inter)))
            return

        # --- 情况 B：交面积为 0，但可能是"边界相接" -------------------
        # 相邻瓦片正是这种情形：xmax(本) == xmin(基准)，差值 0。
        # 这必须判为可拼接，否则最常见的正常场景会被误报（需求十.4）。
        if gap_x <= edge_tol_x and gap_y <= edge_tol_y:
            self.rows.append(CheckResult(
                info.key, info.name, info.source, "extent", STATUS_PASS,
                value=_fmt_extent(info.extent), baseline_name=base.name,
                baseline_value=_fmt_extent(base.extent),
                reason=("与基准范围边界相接（无重叠面积，缝隙 X={}、Y={}，"
                        "在容差内），属于相邻瓦片，可参与拼接").format(
                            _num(gap_x), _num(gap_y)),
                rule=rule, tolerance=tol,
                detail=self._extent_detail(info, base, ref_ext, None)))
            return

        # --- 情况 C：既无重叠也不相接 ---------------------------------
        self.rows.append(CheckResult(
            info.key, info.name, info.source, "extent", STATUS_INCOMPAT,
            value=_fmt_extent(info.extent), baseline_name=base.name,
            baseline_value=_fmt_extent(base.extent),
            reason=("空间范围与基准既无重叠也不相接（缝隙 X={}、Y={}）；"
                    "两幅影像不覆盖同一连续区域，拼不成一幅完整影像").format(
                        _num(gap_x), _num(gap_y)),
            rule=rule, tolerance=tol,
            detail=self._extent_detail(info, base, ref_ext, None)))

    @staticmethod
    def _extent_detail(info, base, ref_ext, inter):
        lines = ["本图层范围: {}".format(_fmt_extent(info.extent)),
                 "基准范围: {}".format(_fmt_extent(base.extent))]
        if ref_ext is not None and tuple(ref_ext) != tuple(base.extent):
            lines.append("基准范围（转换到本图层坐标系后）: {}".format(
                _fmt_extent(ref_ext)))
        if inter:
            w = inter[2] - inter[0]
            h = inter[3] - inter[1]
            shared = max(w, 0) * max(h, 0)
            own = max(info.extent[2] - info.extent[0], 0) * \
                max(info.extent[3] - info.extent[1], 0)
            lines.append("交集范围: {}".format(_fmt_extent(inter)))
            lines.append("交集尺寸: {} × {}".format(_num(w), _num(h)))
            if own > 0:
                lines.append("交集占本图层面积: {:.2%}".format(
                    min(shared / own, 1.0)))
        return "\n".join(lines)

    # ------------------------------------------------------------------
    # 7) 像元网格对齐
    # ------------------------------------------------------------------
    def _check_grid(self, info):
        base = self.baseline
        if base is None:
            self._no_baseline(info, "grid")
            return

        rule = ("前置条件：同 CRS 且像元大小一致。满足后仅对北向上栅格"
                "判断原点差是否为像元大小的整数倍；"
                "余量用地面距离容差比较，不做浮点精确相等")

        # --- 前置条件 1：必须有 GeoTransform ---------------------------
        if not info.has_geotransform or not base.has_geotransform:
            self.rows.append(CheckResult(
                info.key, info.name, info.source, "grid", STATUS_WARNING,
                value="<无 GeoTransform>", baseline_name=base.name,
                baseline_value="<无 GeoTransform>",
                reason="缺少 GeoTransform，无法判断网格是否对齐（需人工确认）",
                rule=rule, tolerance="—"))
            return

        # --- 前置条件 2：同 CRS ---------------------------------------
        rel = self._crs_relation(info, base)
        if rel != "same":
            why = ("两图层坐标系不同" if rel == "diff"
                   else "至少有一个图层未定义坐标系")
            self.rows.append(CheckResult(
                info.key, info.name, info.source, "grid", STATUS_WARNING,
                value="—", baseline_name=base.name, baseline_value="—",
                reason=("前置条件不满足：{}，"
                        "不能在当前坐标系下判断网格对齐；"
                        "请先确认并统一坐标系再检查").format(why),
                rule=rule, tolerance="—"))
            return

        # --- 前置条件 3：像元大小一致 ---------------------------------
        cfg = self.config
        if info.px is None or base.px is None or info.py is None or base.py is None:
            self.rows.append(CheckResult(
                info.key, info.name, info.source, "grid", STATUS_WARNING,
                value="<未知>", baseline_name=base.name, baseline_value="<未知>",
                reason="缺少像元大小信息，无法判断网格对齐",
                rule=rule, tolerance="—"))
            return
        if not (_close(info.px, base.px, cfg.res_abs_tol, cfg.res_rel_tol)
                and _close(info.py, base.py, cfg.res_abs_tol, cfg.res_rel_tol)):
            self.rows.append(CheckResult(
                info.key, info.name, info.source, "grid", STATUS_WARNING,
                value=self._res_str(info), baseline_name=base.name,
                baseline_value=self._res_str(base),
                reason=("前置条件不满足：两图层像元大小不同，"
                        "不能按整数倍判断网格对齐；请先统一分辨率再检查"),
                rule=rule, tolerance="—"))
            return

        # --- 旋转栅格：不按整数倍判断 --------------------------------
        if not (info.is_north_up and base.is_north_up):
            self.rows.append(CheckResult(
                info.key, info.name, info.source, "grid", STATUS_WARNING,
                value="含旋转参数", baseline_name=base.name,
                baseline_value=("含旋转参数" if not base.is_north_up else "北向上"),
                reason=("栅格含旋转参数（非北向上），原点偏移不适用"
                        "“整数倍像元”判断，需人工确认网格关系"),
                rule=rule, tolerance="—"))
            return

        # --- 正式判断：原点差 / 像元大小 -----------------------------
        dx = info.origin_x - base.origin_x
        dy = info.origin_y - base.origin_y
        px, py = base.px, base.py
        tol = "原点偏移容差 {}".format(_num(cfg.grid_abs_tol))

        # 到最近整数格线的余量（换算成地面距离，便于理解）
        rem_x = _grid_remainder(dx, px)
        rem_y = _grid_remainder(dy, py)
        aligned_x = rem_x <= cfg.grid_abs_tol
        aligned_y = rem_y <= cfg.grid_abs_tol

        detail = ("本图层原点: ({}, {})\n基准原点: ({}, {})\n"
                  "原点差: (dx={}, dy={})\n"
                  "X: dx/px = {:.6f}，余量 {}\n"
                  "Y: dy/py = {:.6f}，余量 {}").format(
            _num(info.origin_x), _num(info.origin_y),
            _num(base.origin_x), _num(base.origin_y),
            _num(dx), _num(dy),
            dx / px if px else 0.0, _num(rem_x),
            dy / py if py else 0.0, _num(rem_y))

        if aligned_x and aligned_y:
            shift_x = int(round(dx / px)) if px else 0
            shift_y = int(round(dy / py)) if py else 0
            self.rows.append(CheckResult(
                info.key, info.name, info.source, "grid", STATUS_PASS,
                value="对齐", baseline_name=base.name, baseline_value="—",
                reason=("网格对齐：原点偏移为像元大小的整数倍"
                        "（X 方向 {} 格、Y 方向 {} 格）").format(shift_x, shift_y),
                rule=rule, tolerance=tol, detail=detail))
        else:
            bad = []
            if not aligned_x:
                bad.append("X 方向偏移 {} 格后余 {}（不足一个像元）".format(
                    _num(dx / px if px else 0), _num(rem_x)))
            if not aligned_y:
                bad.append("Y 方向偏移 {} 格后余 {}（不足一个像元）".format(
                    _num(dy / py if py else 0), _num(rem_y)))
            self.rows.append(CheckResult(
                info.key, info.name, info.source, "grid", STATUS_INCOMPAT,
                value="未对齐", baseline_name=base.name, baseline_value="—",
                reason=("像元网格未对齐（{}）；直接拼接会产生半像元错位或"
                        "重采样抖动，建议先按基准网格对齐").format("；".join(bad)),
                rule=rule, tolerance=tol, detail=detail))

    @staticmethod
    def _crs_relation(info, base):
        """判断两图层 CRS 的关系，返回 "same" / "diff" / "unknown"。

        为什么需要三态而不是布尔值：两个图层都"没有定义坐标系"时，
        既不能说它们坐标系相同，也不能说"坐标系不同"。若强行二选一，
        提示文案就会写错方向——对用户说"请先统一坐标系"，可两个图层
        连坐标系都没定义，用户按这句话去操作会找不到入口。
        """
        a_auth, b_auth = info.crs_authid, base.crs_authid
        a_has = bool(info.crs_wkt or a_auth)
        b_has = bool(base.crs_wkt or b_auth)
        if not a_has and not b_has:
            return "unknown"
        if not a_has or not b_has:
            return "diff"
        if a_auth and b_auth:
            if a_auth == b_auth:
                return "same"
            if info.crs_canonical and info.crs_canonical == base.crs_canonical:
                return "same"
            return "diff"
        if info.crs_canonical and info.crs_canonical == base.crs_canonical:
            return "same"
        return "diff"

    @classmethod
    def _same_crs(cls, info, base):
        """两图层是否确认为同一 CRS（"unknown" 一律视为不满足前置条件）。"""
        return cls._crs_relation(info, base) == "same"

    # ------------------------------------------------------------------
    # 汇总
    # ------------------------------------------------------------------
    def _build_verdicts(self):
        by_layer = {}
        for row in self.rows:
            by_layer.setdefault(row.layer_key, []).append(row)

        for info in self.infos:
            rows = by_layer.get(info.key, [])
            counts = {}
            for r in rows:
                counts[r.status] = counts.get(r.status, 0) + 1
            # 读取失败单独处理：状态固定为"检查失败"
            if not info.ok:
                status = STATUS_FAILED
            else:
                status = worst_status([r.status for r in rows])
                # 全部为"未检查"（用户没勾任何项）时，就保持"未检查"，
                # 不能显示成"通过"——那会让人误以为已经验过
            self.verdicts.append(LayerVerdict(
                info.key, info.name, info.source, status,
                counts=counts,
                is_baseline=(self.baseline is not None
                             and info.key == self.baseline.key),
                read_error="" if info.ok else (info.error or "读取失败")))


# ---------------------------------------------------------------------------
# 几何辅助
# ---------------------------------------------------------------------------
def _intersect(a, b):
    """两个 (xmin,ymin,xmax,ymax) 的交集；无交集返回 None。

    自己实现而不用 QgsRectangle：本函数需要能在没有 QGIS 的环境下
    被单元测试直接调用，且逻辑极简单，避免引入额外依赖。
    """
    if not a or not b:
        return None
    xmin = max(a[0], b[0])
    ymin = max(a[1], b[1])
    xmax = min(a[2], b[2])
    ymax = min(a[3], b[3])
    if xmax <= xmin or ymax <= ymin:
        return None
    return (xmin, ymin, xmax, ymax)


def _overlap_ratio(own_ext, inter):
    """交集面积占"本图层"面积的比例（0~1）。

    为什么用本图层而不是基准：表格每一行描述的是"本图层 vs 基准"，
    用本图层的面积占比，用户可以直观看到"我这一景有多大比例是重复的"。
    """
    try:
        own = max(own_ext[2] - own_ext[0], 0) * max(own_ext[3] - own_ext[1], 0)
        if own <= 0:
            return 0.0
        shared = abs(inter[2] - inter[0]) * abs(inter[3] - inter[1])
        return max(0.0, min(shared / own, 1.0))
    except (TypeError, IndexError, ZeroDivisionError):
        return 0.0


def _area_stats(own_ext, ref_ext, inter):
    """返回 (本图层面积, 交集面积, 并集面积)，单位同 CRS（通常是平方米）。

    "并集面积"用 面积和 - 交集 计算（容斥原理），比合并多边形简单且
    对轴对齐矩形是精确的。交并比（IoU）用它来算。
    """
    def area(e):
        try:
            return max(e[2] - e[0], 0.0) * max(e[3] - e[1], 0.0)
        except (TypeError, IndexError):
            return 0.0

    owned = area(own_ext)
    ref_area = area(ref_ext)
    shared = area(inter)
    union = max(owned + ref_area - shared, 0.0)
    return owned, shared, union


def _gap(a, b):
    """两个轴对齐矩形在 X / Y 方向上的缝隙宽度（相接或重叠时为 0）。

    用途：判断"边界相接"——相邻瓦片的交集面积恰好为 0，
    但缝隙也是 0。只判断交集是否为空会把这种情况误报为无交集。
    """
    try:
        gap_x = max(a[0] - b[2], b[0] - a[2], 0.0)
        gap_y = max(a[1] - b[3], b[1] - a[3], 0.0)
        return gap_x, gap_y
    except (TypeError, IndexError):
        return float("inf"), float("inf")


def _grid_remainder(delta, pixel):
    """原点差相对像元大小的余量，换算成地面距离（非负）。

    算法：q = delta / pixel；取 q 到最近整数的距离，再乘回像元大小。
    这样得到的是"偏离最近格线的实际地面距离"，可直接与绝对容差比较。
    注意：不能用 q % 1 == 0 判断，浮点下永远不成立。
    """
    try:
        if not pixel:
            return float("inf")
        q = float(delta) / float(pixel)
        frac = abs(q - round(q))
        return abs(frac * float(pixel))
    except (TypeError, ValueError, ZeroDivisionError):
        return float("inf")


# 数据类型位宽 / 精度等级（仅用于生成更具体的说明，不改变状态）
_DTYPE_RANK = {
    "Byte": (8, 0), "Int8": (8, 0), "UInt16": (16, 0), "Int16": (16, 0),
    "UInt32": (32, 0), "Int32": (32, 0), "Float32": (32, 1),
    "Float64": (64, 2), "CInt16": (32, 0), "CInt32": (64, 0),
    "CFloat32": (64, 1), "CFloat64": (128, 2),
    "ARGB32": (32, 0),
}


def _dtype_direction(from_type, to_type):
    """描述"从基准类型 → 本图层类型"是精度提升还是下降。

    返回 ""（无法判断）、"精度提升" 或 "精度下降，可能截断/饱和"。
    这个信息只写进说明文字，不改变状态等级——需求要求"避免误报"，
    而且 Float→Byte 也可能是有意的拉伸结果，不能替用户下结论。
    """
    a = _DTYPE_RANK.get(from_type)
    b = _DTYPE_RANK.get(to_type)
    if not a or not b:
        return ""
    if b > a:
        return "精度提升"
    if b < a:
        return "精度下降，可能截断/饱和"
    return ""
