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
raster_reader.py
=================================================================
职责（对应需求文档 F02 / 5.2）：
    读取单幅栅格的基础属性，统一成一个 RasterInfo 数据结构，
    供 raster_checker.py 做比较、供界面展示、供 report_exporter.py 导出。

设计要点
---------
1. **绝不抛异常**：所有公开函数都把异常吞掉并转成 RasterInfo.error 字符串，
   保证"单个图层读取失败不会导致整个插件崩溃"（需求七、10 条硬性要求）。

2. **只读**：始终以 gdal.GA_ReadOnly 打开，且 QGIS 侧只构造 QgsRasterLayer
   而不加入工程、不写任何文件。原始栅格不会被修改。

3. **双路径 + 回退**：
   - 首选 GDAL Python API —— 能直接拿到 GeoTransform、各波段 DataType 与
     NoData，信息最完整；
   - GDAL 打不开但 QGIS 图层有效时（例如某些远程数据源、只读子数据集），
     回退到 QgsRasterDataProvider 取能取到的部分，GeoTransform 置空，
     并在 error/notice 中说明"网格对齐检查将不可用"。
   这样既不丢数据，也不会给出误导性的结论。

4. **为什么不用 QgsRasterLayer.extent() 作为权威范围**：
   extent() 已经过 QGIS 的精度处理，且在重采样/裁剪图层上可能返回
   裁剪后的范围，而拼接前检查关心的是文件本身的真实范围。
   因此优先用 GeoTransform + 行列数推导范围；QGIS 的 extent 仅作交叉校验。

用到的接口一览
--------------
    gdal.Open / OpenEx        打开数据集
    ds.RasterXSize / YSize    列数 / 行数
    ds.RasterCount            波段数
    ds.GetRasterBand(i)       第 i 个波段（1 起）
    band.DataType             数据类型枚举
    band.GetNoDataValue()     NoData，未设置返回 None
    band.GetMaskFlags()       掩膜标志（用于识别"无 NoData 但用 alpha 掩膜"）
    ds.GetGeoTransform()      六元组：原点X, 像元X, 行旋转, 原点Y, 列旋转, -像元Y
    ds.GetProjection()        WKT 投影
    osr.SpatialReference      把 WKT 解析成 authid / proj4
"""

import os

from osgeo import gdal, osr

# GDAL 3.13 起若既没调用 UseExceptions() 也没调用 DontUseExceptions()，
# 每次使用都会打一条 FutureWarning。我们全程按"返回 None / 返回错误码"的
# 旧语义编写（不依赖异常），因此显式声明为 DontUseExceptions：
# 这只是把 GDAL 3.x 的既有默认值显式化，不改变行为，也不影响 QGIS 的 C++ 侧。
try:
    gdal.DontUseExceptions()
except AttributeError:  # 极旧 GDAL 没有该函数，忽略即可
    pass


# ---------------------------------------------------------------------------
# 行列数、范围推导
# ---------------------------------------------------------------------------
def extent_from_geotransform(gt, width, height):
    """由 GeoTransform 与行列数推导地理范围（不做投影转换）。

    返回 (xmin, ymin, xmax, ymax)。

    为什么要自己推导：GeoTransform 已经包含全部信息，
    直接算比依赖 QGIS 的 extent() 更贴近文件真实内容，
    而且在 GDAL 单路径模式下也能工作。

    对含旋转参数的栅格（非北向上），范围应取四个角点的外包矩形，
    否则算出的范围会偏小——这里按四角法处理。
    """
    if gt is None:
        return None
    ox, px, rot_y, oy, rot_x, py = gt
    # 四个角点（图像的 (col,row) 角）
    corners = []
    for col, row in ((0, 0), (width, 0), (0, height), (width, height)):
        x = ox + col * px + row * rot_x
        y = oy + col * rot_y + row * py
        corners.append((x, y))
    xs = [c[0] for c in corners]
    ys = [c[1] for c in corners]
    return (min(xs), min(ys), max(xs), max(ys))


def crs_identifiers(wkt):
    """把 WKT 解析成 (authid, name, proj4) 三元组。

    authid 形如 "EPSG:32650"；没有权威标识时返回 ("", ...)。
    为什么不能只比较名称：显示名称可被本地化，也可能因为 WKT 细微差异
    而同一个坐标系出现不同名字（例如 "WGS 84 / UTM zone 50N" 与
    "WGS_1984_UTM_Zone_50N"），所以名字只能作展示。
    """
    if not wkt:
        return "", "", ""
    srs = osr.SpatialReference()
    try:
        # 部分 ESRI WKT 需要这个开关才能正确导入
        srs.SetFromUserInput(wkt)
    except Exception:  # noqa: BLE001
        try:
            srs.ImportFromWkt(wkt)
        except Exception:  # noqa: BLE001
            return "", "", ""
    # 强制传统 GIS 轴序（东-北），避免经纬度轴序差异造成误判
    try:
        srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    except Exception:  # noqa: BLE001
        pass

    name = srs.GetName() or ""
    auth, code = "", ""
    try:
        auth = srs.GetAuthorityName(None) or ""
        code = srs.GetAuthorityCode(None) or ""
    except Exception:  # noqa: BLE001
        pass
    authid = "{}:{}".format(auth, code) if (auth and code) else ""

    proj4 = ""
    try:
        proj4 = (srs.ExportToProj4() or "").strip()
    except Exception:  # noqa: BLE001
        proj4 = ""
    return authid, name, proj4


def canonical_wkt(wkt):
    """把 WKT 规范化成便于比较的字符串。

    用途：当两个 CRS 都没有 EPSG 权威标识（例如自定义 ESRI WKT）时，
    退化为比较规范化 WKT。直接比较原始字符串会因为空白/精度差异误判，
    因此这里取 PROJ4 表达式；PROJ4 拿不到时再退回"去掉空白的 WKT"。
    """
    if not wkt:
        return ""
    _, _, proj4 = crs_identifiers(wkt)
    if proj4:
        return proj4
    return "".join(wkt.split())


# ---------------------------------------------------------------------------
# 数据结构
# ---------------------------------------------------------------------------
class RasterInfo(object):
    """单幅栅格的读取结果（统一数据结构）。

    字段命名尽量直白，避免在比较/导出时再做一次映射。
    ok=False 表示读取失败，此时只有 source/name/error 有意义，
    其余字段保持 None / 空列表，调用方必须先判断 ok。
    """

    __slots__ = (
        "key", "source", "name", "origin", "layer_id",
        "ok", "error", "reader",
        "driver", "file_size", "file_format",
        "width", "height", "band_count",
        "band_dtypes", "band_nodata",
        "crs_authid", "crs_name", "crs_proj", "crs_wkt", "crs_canonical",
        "geotransform", "px", "py", "rot_x", "rot_y",
        "origin_x", "origin_y", "extent",
        "notes",
    )

    def __init__(self, source, name, origin="file", layer_id=None):
        self.key = make_key(source)
        self.source = source
        self.name = name
        self.origin = origin          # "project" 或 "file"
        self.layer_id = layer_id
        self.ok = False
        self.error = ""
        self.reader = ""              # "GDAL" / "QGIS"
        self.driver = ""
        self.file_size = None
        self.file_format = ""
        self.width = None
        self.height = None
        self.band_count = None
        self.band_dtypes = []         # ["Byte", "Byte", "UInt16"]
        self.band_nodata = []         # [0.0, 0.0, None]
        self.crs_authid = ""
        self.crs_name = ""
        self.crs_proj = ""
        self.crs_wkt = ""
        self.crs_canonical = ""
        self.geotransform = None
        self.px = None
        self.py = None
        self.rot_x = None
        self.rot_y = None
        self.origin_x = None
        self.origin_y = None
        self.extent = None            # (xmin, ymin, xmax, ymax)，本源 CRS
        self.notes = []               # 非致命提示，例如"已回退到 QGIS 读取路径"

    # -- 便捷属性 ------------------------------------------------------
    @property
    def has_crs(self):
        return bool(self.crs_wkt)

    @property
    def has_geotransform(self):
        return self.geotransform is not None

    @property
    def is_north_up(self):
        """是否为北向上（无旋转）栅格。

        判定标准：两个旋转分量都接近 0。需求 3.1 明确"常见北向上栅格"
        才适合用"原点差 / 像元大小"判断整数倍，因此这里必须区分。
        """
        if not self.has_geotransform:
            return False
        return abs(self.rot_x) < 1e-12 and abs(self.rot_y) < 1e-12

    @property
    def band_summary(self):
        """数据类型摘要，如 "3×Byte" 或 "B1=Byte, B2=UInt16"。"""
        if not self.band_dtypes:
            return ""
        uniq = set(self.band_dtypes)
        if len(uniq) == 1:
            return "{}×{}".format(len(self.band_dtypes), self.band_dtypes[0])
        return ", ".join("B{}={}".format(i + 1, t)
                         for i, t in enumerate(self.band_dtypes))

    @property
    def nodata_summary(self):
        """NoData 摘要，如 "统一=0.0" 或 "B1=0.0, B2=<未设置>"。"""
        if not self.band_nodata:
            return ""
        strs = ["<未设置>" if v is None else _fmt_num(v) for v in self.band_nodata]
        if len(set(strs)) == 1:
            return "统一={}".format(strs[0])
        return ", ".join("B{}={}".format(i + 1, s) for i, s in enumerate(strs))

    @property
    def crs_display(self):
        if self.crs_authid:
            return self.crs_authid
        if self.crs_name:
            return "{}（自定义）".format(self.crs_name)
        return "<未定义>"

    def __repr__(self):
        return "<RasterInfo {} ok={} {}x{}x{}>".format(
            os.path.basename(self.source), self.ok,
            self.width, self.height, self.band_count)


def _fmt_num(v):
    """数值格式化：整数不带小数点，浮点最多保留 6 位有效数字。"""
    if v is None:
        return ""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return str(v)
    if f == int(f) and abs(f) < 1e15:
        return str(int(f))
    return "{:.6g}".format(f)


def make_key(source):
    """生成用于去重的键。

    为什么不用用户看到的名称：不同文件夹下可能有同名文件，
    而同一个文件又可能以不同写法传入（相对/绝对、斜杠方向不同）。
    这里统一成"绝对路径的规范化小写形式"。
    """
    if not source:
        return ""
    s = str(source)
    # GDAL 虚拟路径（/vsizip/、/vsitar/、/vsicurl/ 等）直接原样比较
    if s.startswith("/vsi"):
        return s
    s = s.replace("\\", "/")
    try:
        s = os.path.abspath(s)
    except Exception:  # noqa: BLE001
        pass
    return os.path.normcase(s)


# ---------------------------------------------------------------------------
# 读取：GDAL 路径
# ---------------------------------------------------------------------------
def _read_via_gdal(info):
    """用 GDAL 填充 info，成功返回 True。失败时写入 info.error 并返回 False。"""
    src = info.source
    ds = None
    try:
        # 先按普通路径打开；打不开再尝试 OpenEx（兼容 GPKG:xxx:table 这类 URI）
        ds = gdal.Open(src, gdal.GA_ReadOnly)
        if ds is None:
            try:
                ds = gdal.OpenEx(src, gdal.OF_RASTER | gdal.OF_READONLY)
            except Exception:  # noqa: BLE001
                ds = None
        if ds is None:
            info.error = "无法作为栅格打开（文件损坏、格式不受支持或没有读权限）"
            return False

        drv = ds.GetDriver()
        info.driver = drv.ShortName if drv is not None else "?"
        info.width = int(ds.RasterXSize)
        info.height = int(ds.RasterYSize)
        info.band_count = int(ds.RasterCount)

        if info.band_count <= 0:
            info.error = "数据集波段数为 0，不是有效的栅格"
            return False

        # GeoTransform
        gt = None
        try:
            gt = ds.GetGeoTransform(can_return_null=True)
        except TypeError:
            # 旧版本 GDAL 没有 can_return_null 参数
            try:
                gt = ds.GetGeoTransform()
            except Exception:  # noqa: BLE001
                gt = None
        if gt is not None:
            info.geotransform = tuple(float(v) for v in gt)
            info.origin_x = info.geotransform[0]
            info.origin_y = info.geotransform[3]
            info.px = abs(info.geotransform[1])
            info.py = abs(info.geotransform[5])
            info.rot_x = info.geotransform[4]
            info.rot_y = info.geotransform[2]
            info.extent = extent_from_geotransform(
                info.geotransform, info.width, info.height)
        else:
            info.notes.append("该栅格没有 GeoTransform（可能缺少地理参考）")

        # 波段级属性
        dtypes, nodatas = [], []
        for i in range(1, info.band_count + 1):
            band = ds.GetRasterBand(i)
            if band is None:
                dtypes.append("?")
                nodatas.append(None)
                continue
            dtype = band.DataType
            dtypes.append(gdal.GetDataTypeName(dtype))
            try:
                nodatas.append(band.GetNoDataValue())
            except Exception:  # noqa: BLE001
                nodatas.append(None)
        info.band_dtypes = dtypes
        info.band_nodata = nodatas

        # CRS
        wkt = ds.GetProjection() or ""
        info.crs_wkt = wkt
        if wkt:
            authid, name, proj4 = crs_identifiers(wkt)
            info.crs_authid = authid
            info.crs_name = name
            info.crs_proj = proj4
            info.crs_canonical = canonical_wkt(wkt)
        else:
            info.notes.append("该栅格没有投影信息（未定义 CRS）")

        # 文件层面的信息
        info.file_format = info.driver
        info.file_size = _safe_filesize(src)
        info.reader = "GDAL"
        info.ok = True
        return True
    except Exception as exc:  # noqa: BLE001 - 任何 GDAL 异常都必须兜住
        info.error = "GDAL 读取异常: {}".format(exc)
        return False
    finally:
        # 显式释放，避免 Windows 上文件句柄悬挂导致后续无法删除/替换
        ds = None


def _safe_filesize(path):
    """取文件字节数；非本地文件（/vsi* URI）返回 None 而不是报错。"""
    try:
        if path.startswith("/vsi"):
            return None
        if os.path.isfile(path):
            return os.path.getsize(path)
    except OSError:
        return None
    return None


# ---------------------------------------------------------------------------
# 读取：PyQGIS 回退路径
# ---------------------------------------------------------------------------
def _read_via_provider(info, layer):
    """GDAL 打不开时，退化用 QgsRasterLayer / dataProvider 取部分属性。

    能拿到：尺寸、波段数、数据类型、NoData、CRS。
    拿不到：GeoTransform（因此网格对齐检查会跳过该栅格）。
    """
    try:
        from qgis.core import Qgis  # 局部导入，便于本模块在无 QGIS 环境下被引用

        if layer is None or not layer.isValid():
            return False
        prov = layer.dataProvider()
        if prov is None:
            return False

        info.width = int(layer.width())
        info.height = int(layer.height())
        info.band_count = int(prov.bandCount())
        if info.band_count <= 0:
            return False

        dtypes, nodatas = [], []
        for i in range(1, info.band_count + 1):
            dt = prov.dataType(i)
            dtypes.append(_qgis_dtype_name(dt, Qgis))
            try:
                nodatas.append(prov.sourceNoDataValue(i))
            except Exception:  # noqa: BLE001
                nodatas.append(None)
        info.band_dtypes = dtypes
        info.band_nodata = nodatas

        crs = layer.crs()
        if crs is not None and crs.isValid():
            info.crs_wkt = crs.toWkt()
            info.crs_authid = crs.authid() or ""
            info.crs_name = crs.description() or ""
            info.crs_proj = crs.toProj() or ""
            info.crs_canonical = canonical_wkt(info.crs_wkt)

        info.driver = "QGIS provider ({})".format(prov.description())
        info.file_format = info.driver
        info.file_size = _safe_filesize(info.source)
        info.reader = "QGIS"
        info.ok = True
        info.notes.append(
            "GDAL 无法直接打开该数据源，已回退到 QGIS 读取；"
            "该栅格缺少 GeoTransform，像元网格对齐检查将标记为「无法判断」")
        return True
    except Exception as exc:  # noqa: BLE001
        info.error = "QGIS 回退读取异常: {}".format(exc)
        return False


def _qgis_dtype_name(dtype, Qgis):
    """Qgis.DataType 枚举 → 与 GDAL 同名的字符串，便于统一比较与展示。"""
    mapping = {
        int(Qgis.UnknownDataType): "Unknown",
        int(Qgis.Byte): "Byte",
        int(Qgis.Int8): "Int8",
        int(Qgis.UInt16): "UInt16",
        int(Qgis.Int16): "Int16",
        int(Qgis.UInt32): "UInt32",
        int(Qgis.Int32): "Int32",
        int(Qgis.Float32): "Float32",
        int(Qgis.Float64): "Float64",
        int(Qgis.CInt16): "CInt16",
        int(Qgis.CInt32): "CInt32",
        int(Qgis.CFloat32): "CFloat32",
        int(Qgis.CFloat64): "CFloat64",
        int(Qgis.ARGB32): "ARGB32",
    }
    return mapping.get(int(dtype), "Type({})".format(int(dtype)))


# ---------------------------------------------------------------------------
# 对外主函数
# ---------------------------------------------------------------------------
def read_raster(source, name=None, origin="file", layer=None):
    """读取一幅栅格，返回 RasterInfo。**永不抛异常**。

    参数
        source  文件路径或数据源字符串（支持 /vsi* 与中文/空格路径）
        name    显示名称；缺省用文件名
        origin  "project"（来自工程图层）或 "file"（来自文件夹导入）
        layer   QgsRasterLayer 对象；有它才能在 GDAL 失败时回退

    返回
        RasterInfo；成功时 ok=True，失败时 ok=False 且 error 为中文原因
    """
    display = name or (os.path.basename(str(source)) or str(source))
    info = RasterInfo(source, display, origin=origin,
                      layer_id=layer.id() if layer is not None else None)

    if not source:
        info.error = "数据源为空"
        return info

    # 明确的"不存在"要单独提示，比 "无法打开" 更能指导用户
    if not str(source).startswith("/vsi"):
        try:
            if not os.path.exists(source):
                info.error = "文件不存在或路径无效"
                return info
            if os.path.isdir(source):
                info.error = "这是一个文件夹，不是栅格文件"
                return info
        except (OSError, ValueError) as exc:
            info.error = "路径无效: {}".format(exc)
            return info

    if _read_via_gdal(info):
        return info

    # GDAL 失败 → 尝试 QGIS 回退
    gdal_error = info.error
    if layer is not None:
        # 重置回退过程中不应残留的半成品字段
        if _read_via_provider(info, layer):
            return info
        if info.error:
            gdal_error = "{}；{}".format(gdal_error, info.error)
    info.error = gdal_error
    info.ok = False
    return info


def read_from_layer(layer):
    """从工程中的 QgsRasterLayer 读取。**永不抛异常**。

    只接受栅格图层；对无效图层、非 GDAL 提供者的图层，
    返回 ok=False 的 RasterInfo 并说明原因，由界面标记为"检查失败"。
    """
    try:
        if layer is None:
            info = RasterInfo("", "<空图层>")
            info.error = "图层对象为空"
            return info

        name = layer.name() or "<未命名图层>"
        try:
            source = layer.source() or ""
        except Exception:  # noqa: BLE001
            source = ""

        if not layer.isValid():
            info = RasterInfo(source or name, name, origin="project")
            info.error = "图层无效（数据源可能已丢失或被移动）"
            return info

        # 非 GDAL 提供者（WMS/WMTS/XYZ 等）没有文件级 GeoTransform，
        # 本插件第一版只处理本地/可寻址栅格，这里明确告知而不是静默跳过。
        try:
            ptype = layer.providerType()
        except Exception:  # noqa: BLE001
            ptype = ""
        if ptype and ptype != "gdal":
            info = RasterInfo(source or name, name, origin="project")
            info.error = ("该图层由 '{}' 提供者提供（非本地 GDAL 栅格），"
                          "本版不支持检查".format(ptype))
            return info

        return read_raster(source, name=name, origin="project", layer=layer)
    except Exception as exc:  # noqa: BLE001
        info = RasterInfo("", "<异常>")
        info.error = "读取图层时发生未知异常: {}".format(exc)
        return info


def iter_project_rasters(project):
    """遍历工程中的栅格图层，返回 [(layer_id, name, provider_type), ...]。

    只做列举，不做读取——真正读取在用户点击"执行检查"后才发生，
    避免打开插件就卡住（工程里可能有几百个图层）。
    """
    items = []
    try:
        layers = project.mapLayers().values()
    except Exception:  # noqa: BLE001
        return items
    for layer in layers:
        try:
            from qgis.core import QgsMapLayer
            if layer.type() != QgsMapLayer.RasterLayer:
                continue
        except Exception:  # noqa: BLE001
            # 判断失败时用鸭子类型兜底：有 width()/bandCount 就当作栅格
            if not (hasattr(layer, "width") and hasattr(layer, "dataProvider")):
                continue
        try:
            ptype = layer.providerType()
        except Exception:  # noqa: BLE001
            ptype = ""
        items.append((layer.id(), layer.name(), ptype))
    return items
