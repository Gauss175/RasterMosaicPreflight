# -*- coding: utf-8 -*-
"""
test_read_rasters.py
=================================================================
Raster Mosaic Preflight —— 阶段一：栅格读取接口验证脚本（独立运行，不依赖插件 UI）

它做什么
    批量读取若干栅格文件，打印并核对以下属性：
        · 文件大小、格式
        · 尺寸（列数 width / 行数 height）
        · 波段数、各波段数据类型、各波段 NoData
        · CRS（authid / 描述 / PROJ 字符串）
        · GeoTransform（左上角原点、X/Y 像元大小、旋转参数）
        · QGIS 图层的 extent 与 rasterUnitsPerPixelX/Y
    同时用【两条独立路径】读取同一文件并交叉比对：
        路径 A：GDAL Python API（osgeo.gdal）—— 底层、权威
        路径 B：PyQGIS（QgsRasterLayer + QgsRasterDataProvider）—— 插件实际要用的
    两者结果不一致时打 [MISMATCH] 标记；这条比对是"接口可信"的证据，
    也是后续 raster_reader.py 只用一条路径取值时的重要依据。

为什么需要它（对应需求文档 阶段一 / 5.3 的"先用最小测试脚本验证接口"）
    QGIS、GDAL、PyQt 的 API 随版本变化（例如 GDAL 3 的轴序变化、
    QgsRasterBandStats 的迁移、QgsRasterDataProvider 的方法增减）。
    先把读取跑通、把字段名和返回值确认下来，再写插件，
    可以避免"界面能打开但数据全是空"这类难以定位的问题。

如何使用
    方式一（推荐，QGIS 自带 Python）：
        cd <仓库根目录>\\tools
        run_python_qgis.bat  test_read_rasters.py

    方式二（显式指定目录 / 文件 / CSV 输出）：
        run_python_qgis.bat  test_read_rasters.py  --dir ..\\sample_data
        run_python_qgis.bat  test_read_rasters.py  a.tif "中文 目录\\b.tif"
        run_python_qgis.bat  test_read_rasters.py  --dir ..\\sample_data --csv out.csv

    不传参数时，默认扫描脚本上一级目录下的 sample_data 文件夹。

输出说明
    * 每个文件一段，字段整齐对齐，便于肉眼核对；
    * 末尾有汇总：成功 N 个 / 失败 M 个 / 不一致 K 个；
    * 退出码：全部正常返回 0；有读取失败但脚本本身正常返回 1；
      脚本自身异常（环境问题）返回 2。便于在批处理里判断。

常见错误与排查（详见同目录 README_test_read_rasters.md）
    "No module named 'qgis'"
        → 没有走 run_python_qgis.bat，而是直接用了系统 Python 或裸 python.exe。
    "ImportError: DLL load failed while importing _core"
        → PATH/PYTHONPATH 没有设好（同样是没走 run_python_qgis.bat）。
    "ERROR 4: ... not recognized as being in a supported file format"
        → 文件损坏或不是真正的 GeoTIFF（本套样例里的 09_corrupt.tif 就是故意的）。
    "Permission denied" / 文件被占用
        → 文件正在被 ArcGIS/QGIS/Excel 等程序打开，关闭后重试。
"""

import os
import sys
import csv
import glob
import shutil

# ---------------------------------------------------------------------------
# 1. 环境探测：GDAL 必装；PyQGIS 可选（缺失时退化为"只测 GDAL"模式）
# ---------------------------------------------------------------------------
ENV = {}

try:
    from osgeo import gdal, osr  # noqa: F401
    ENV["gdal"] = gdal.__version__
except ImportError as exc:
    print("=" * 78)
    print("[环境错误] 无法导入 osgeo.gdal：{}".format(exc))
    print("请使用 tools\\run_python_qgis.bat 启动本脚本，例如：")
    print("    run_python_qgis.bat test_read_rasters.py")
    print("=" * 78)
    sys.exit(2)

HAS_QGIS = False
QGIS_APP = None
try:
    from qgis.core import (
        QgsApplication,
        QgsRasterLayer,
        Qgis,
    )
    QGIS_IMPORT_ERROR = None
    HAS_QGIS = True
except ImportError as exc:  # 允许只测 GDAL 的降级模式
    QGIS_IMPORT_ERROR = exc


def init_qgis_application(prefix=None):
    """初始化无 GUI 的 QGIS 应用上下文。

    为什么必须初始化：QgsRasterLayer 的构造依赖 QgsApplication 提供的
    坐标系数据库、数据提供者注册表等全局设施。不初始化时
    QgsRasterLayer 往往 isValid()==False 或直接崩溃。

    用无界面模式（第二个参数 False），可以在命令行/批处理里运行，
    不弹出窗口，也不要求有显示器。
    """
    global QGIS_APP
    if not HAS_QGIS:
        return False
    if QGIS_APP is not None:
        return True
    if not prefix:
        # 不硬编码本机安装位置：优先用启动器已设好的 QGIS_PREFIX_PATH，
        # 其次由 OSGEO4W_ROOT 推算，最后交给 QGIS 自行探测。
        prefix = os.environ.get("QGIS_PREFIX_PATH")
        if not prefix:
            root = os.environ.get("OSGEO4W_ROOT", "")
            if root:
                prefix = os.path.join(root, "apps", "qgis-ltr")
    if prefix:
        QgsApplication.setPrefixPath(prefix, True)
    QGIS_APP = QgsApplication([], False)
    QGIS_APP.initQgis()
    return True


# ---------------------------------------------------------------------------
# 2. 单个栅格的读取（GDAL 路径）
# ---------------------------------------------------------------------------
def read_with_gdal(path):
    """用 GDAL Python API 读取栅格关键属性。

    返回 (info_dict, error_message)；出错时 info_dict 为 None。

    用到的 GDAL 接口及作用：
        gdal.Open(path)              打开数据集，失败返回 None（不抛异常）
        ds.RasterXSize/YSize        列数 / 行数
        ds.RasterCount              波段数
        ds.GetRasterBand(i)         取第 i 个波段（从 1 开始）
        band.DataType               GDAL 数据类型枚举（如 GDT_Byte=1）
        band.GetNoDataValue()       波段 NoData；未设置时返回 None
        ds.GetProjection()          数据集级 WKT 投影字符串（可能为空）
        ds.GetGeoTransform()        六元组变换参数
        ds.GetDriver().ShortName    驱动短名（GTiff / HFA / ...）
    """
    info = {}
    try:
        ds = gdal.Open(path, gdal.GA_ReadOnly)
    except Exception as exc:  # GDAL 4 会抛异常，3.x 返回 None，两者都要兜住
        return None, "打开异常: {}".format(exc)

    if ds is None:
        return None, "gdal.Open 返回 None（文件损坏或不是受支持的栅格格式）"

    try:
        info["driver"] = ds.GetDriver().ShortName if ds.GetDriver() else "?"
        info["width"] = ds.RasterXSize
        info["height"] = ds.RasterYSize
        info["band_count"] = ds.RasterCount

        # GeoTransform = (原X, 像元宽X, 行旋转, 原Y, 列旋转, 像元高Y[-负])
        gt = ds.GetGeoTransform(can_return_null=True)
        info["geotransform"] = tuple(gt) if gt is not None else None
        if gt is not None:
            info["origin_x"] = gt[0]
            info["origin_y"] = gt[3]
            info["px"] = gt[1]
            info["py"] = abs(gt[5])
            info["rot_x"] = gt[4]   # 列方向旋转系数
            info["rot_y"] = gt[2]   # 行方向旋转系数

        # 波段级信息
        bands = []
        for i in range(1, ds.RasterCount + 1):
            band = ds.GetRasterBand(i)
            if band is None:
                bands.append({"index": i, "error": "GetRasterBand 返回 None"})
                continue
            dtype = band.DataType
            nodata = band.GetNoDataValue()  # 未设置 → None
            bands.append({
                "index": i,
                "data_type_int": int(dtype),
                "data_type": gdal.GetDataTypeName(dtype),
                # 注意: gdal.GetDataTypeSize() 返回的是「位(bits)」，
                # 例如 GDT_Byte -> 8。这里换算成字节，与 PyQGIS 的
                # provider.dataTypeSize()（返回字节）口径保持一致，
                # 否则交叉比对会凭空出现 8 vs 1 的假差异。
                "data_type_size": gdal.GetDataTypeSize(dtype) // 8,
                "nodata": nodata,
                "has_nodata": nodata is not None,
            })
        info["bands"] = bands

        # CRS：优先用 EPSG 权威标识，其次 PROJ，最后 WKT
        wkt = ds.GetProjection() or ""
        info["crs_wkt_len"] = len(wkt)
        info["crs_authid"] = ""
        info["crs_name"] = ""
        info["crs_proj"] = ""
        if wkt:
            srs = osr.SpatialReference()
            srs.ImportFromWkt(wkt)
            srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
            info["crs_name"] = srs.GetName() or ""
            info["crs_proj"] = srs.ExportToProj4().strip() if srs.ExportToProj4() else ""
            auth = srs.GetAuthorityName(None)
            code = srs.GetAuthorityCode(None)
            if auth and code:
                info["crs_authid"] = "{}:{}".format(auth, code)

        # 文件层面的属性
        try:
            info["file_size"] = os.path.getsize(path)
        except OSError:
            info["file_size"] = -1
        info["ext"] = os.path.splitext(path)[1].lower()
        return info, None
    finally:
        # 及时释放，避免 Windows 上文件句柄被占用导致后续无法删除/覆盖
        del ds


# ---------------------------------------------------------------------------
# 3. 单个栅格的读取（PyQGIS 路径）
# ---------------------------------------------------------------------------
def read_with_qgis(path):
    """用 QgsRasterLayer / QgsRasterDataProvider 读取栅格关键属性。

    返回 (info_dict, error_message)；PyQGIS 不可用时返回 (None, 原因)。

    用到的 PyQGIS 接口及作用：
        QgsRasterLayer(path, name)     构造图层（不加入工程，只做读取）
        layer.isValid()                QGIS 是否成功识别该数据源
        layer.crs()                    QgsCoordinateReferenceSystem
        layer.extent()                 QgsRectangle（图层 CRS 下的范围）
        layer.width()/height()         列数 / 行数
        layer.rasterUnitsPerPixelX/Y() 像元大小
        layer.dataProvider()           QgsRasterDataProvider
        provider.bandCount()           波段数
        provider.dataType(i)           第 i 波段数据类型（Qgis.DataType 枚举）
        provider.sourceNoDataValue(i)  第 i 波段 NoData
        provider.dataTypeSize(i)       单像元字节数
    """
    if not HAS_QGIS:
        return None, "PyQGIS 不可用: {}".format(QGIS_IMPORT_ERROR)
    if not init_qgis_application():
        return None, "QgsApplication 初始化失败"

    try:
        layer = QgsRasterLayer(path, os.path.basename(path))
        if not layer.isValid():
            return None, "QgsRasterLayer.isValid() 为 False"

        prov = layer.dataProvider()
        info = {
            "width": layer.width(),
            "height": layer.height(),
            "band_count": prov.bandCount() if prov else -1,
            "crs_authid": layer.crs().authid(),
            "crs_name": layer.crs().description(),
            "crs_proj": layer.crs().toProj(),
            "extent": layer.extent().toString(),
            "px": layer.rasterUnitsPerPixelX(),
            "py": layer.rasterUnitsPerPixelY(),
            "provider": prov.description() if prov else "?",
        }
        bands = []
        for i in range(1, info["band_count"] + 1):
            dtype = prov.dataType(i)
            nodata = prov.sourceNoDataValue(i)
            has_nodata = bool(prov.sourceHasNoDataValue(i)) if hasattr(
                prov, "sourceHasNoDataValue") else True
            bands.append({
                "index": i,
                "data_type_int": int(dtype),
                # Qgis.DataType 是枚举，转成可读名字
                "data_type": _qgis_datatype_name(dtype),
                "data_type_size": prov.dataTypeSize(i),
                "nodata": nodata,
                "has_nodata": has_nodata,
            })
        info["bands"] = bands
        return info, None
    except Exception as exc:  # noqa: BLE001 - 任何 PyQGIS 异常都不应中断脚本
        return None, "PyQGIS 读取异常: {}".format(exc)


def _qgis_datatype_name(dtype):
    """把 Qgis.DataType 枚举值映射成与 GDAL 同名的字符串，便于比对。

    为什么要映射：Qgis.Byte==1 与 gdal.GDT_Byte==1 数值恰好相同，
    但 Qgis.Float32==6 而 gdal.GDT_Float32==6 也相同——这只是巧合，
    不同版本仍可能变化，因此显式映射比直接比较整数更安全。
    """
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
        int(Qgis.ARGB32_Premultiplied): "ARGB32_Premultiplied",
    }
    return mapping.get(int(dtype), "QgisType({})".format(int(dtype)))


# ---------------------------------------------------------------------------
# 4. 交叉比对
# ---------------------------------------------------------------------------
def compare(g, q):
    """比较 GDAL 与 PyQGIS 两条路径读出的关键字段，返回差异列表。"""
    diffs = []
    if g is None or q is None:
        return diffs

    for key, label in (("width", "列数"), ("height", "行数"),
                       ("band_count", "波段数")):
        if g.get(key) != q.get(key):
            diffs.append("{}: GDAL={} / QGIS={}".format(label, g.get(key), q.get(key)))

    # 像元大小允许极小浮点误差
    for key, label in (("px", "X像元"), ("py", "Y像元")):
        gv, qv = g.get(key), q.get(key)
        if gv is None or qv is None:
            continue
        if abs(float(gv) - float(qv)) > 1e-9:
            diffs.append("{}: GDAL={} / QGIS={}".format(label, gv, qv))

    # CRS：authid 都非空时直接比；否则退化为 PROJ 字符串比
    g_auth, q_auth = g.get("crs_authid", ""), q.get("crs_authid", "")
    if g_auth and q_auth:
        if g_auth != q_auth:
            diffs.append("CRS: GDAL={} / QGIS={}".format(g_auth, q_auth))
    elif g.get("crs_proj") and q.get("crs_proj"):
        if g["crs_proj"] != q["crs_proj"]:
            diffs.append("CRS(PROJ): GDAL={} / QGIS={}".format(
                g["crs_proj"], q["crs_proj"]))

    # 波段数据类型与 NoData
    gb, qb = g.get("bands", []), q.get("bands", [])
    for i in range(min(len(gb), len(qb))):
        if gb[i].get("data_type") != qb[i].get("data_type"):
            diffs.append("波段{}数据类型: GDAL={} / QGIS={}".format(
                i + 1, gb[i].get("data_type"), qb[i].get("data_type")))
        gn, qn = gb[i].get("nodata"), qb[i].get("nodata")
        if (gn is None) != (qn is None):
            diffs.append("波段{} NoData 有无不一致: GDAL={} / QGIS={}".format(
                i + 1, gn, qn))
        elif gn is not None and qn is not None and abs(float(gn) - float(qn)) > 1e-9:
            diffs.append("波段{} NoData: GDAL={} / QGIS={}".format(i + 1, gn, qn))
    return diffs


# ---------------------------------------------------------------------------
# 5. 输出
# ---------------------------------------------------------------------------
def fmt_size(num_bytes):
    """把字节数格式化成易读的 KB/MB。"""
    if num_bytes is None or num_bytes < 0:
        return "?"
    units = ["B", "KB", "MB", "GB", "TB"]
    val = float(num_bytes)
    for unit in units:
        if val < 1024.0 or unit == units[-1]:
            return "{:.2f} {}".format(val, unit) if unit != "B" else "{:.0f} B".format(val)
        val /= 1024.0
    return "{:.2f} TB".format(val)


def print_report(path, gdal_info, gdal_err, qgis_info, qgis_err, diffs):
    """打印单个文件的结构化报告。"""
    print()
    print("-" * 78)
    print("文件: {}".format(path))
    # 文件大小与能否读取无关，独立取——09_corrupt.tif 正是"存在但读不了"的用例
    try:
        stat_size = os.path.getsize(path) if os.path.exists(path) else None
    except OSError:
        stat_size = None
    print("      存在={}  大小={}".format(
        os.path.exists(path), fmt_size(stat_size)))
    print("-" * 78)

    if gdal_err:
        print("  [GDAL 读取失败] {}".format(gdal_err))

    if gdal_info:
        gi = gdal_info
        print("  [GDAL 路径]  驱动={}  格式={}".format(gi.get("driver"), gi.get("ext")))
        print("               尺寸={} 列 x {} 行   波段数={}".format(
            gi.get("width"), gi.get("height"), gi.get("band_count")))
        print("               CRS={}  ({})".format(
            gi.get("crs_authid") or "<无权威标识>", gi.get("crs_name") or "<无名称>"))
        if gi.get("crs_proj"):
            print("               PROJ={}".format(gi["crs_proj"]))
        gt = gi.get("geotransform")
        if gt:
            print("               GeoTransform={}".format(
                tuple(round(v, 6) for v in gt)))
            print("               原点=({:.4f}, {:.4f})  X像元={:.6f}  Y像元={:.6f}  "
                  "旋转=({:.6g}, {:.6g})".format(
                      gi["origin_x"], gi["origin_y"], gi["px"], gi["py"],
                      gi["rot_x"], gi["rot_y"]))
        else:
            print("               GeoTransform=<无（可能不是地理参考栅格）>")
        for b in gi.get("bands", []):
            print("               波段 {:<2} 类型={:<8} ({:>2} 字节)  NoData={}".format(
                b.get("index"), b.get("data_type", "?"),
                b.get("data_type_size", 0),
                b.get("nodata") if b.get("has_nodata") else "<未设置>"))

    if qgis_err:
        print("  [PyQGIS 读取] {}".format(qgis_err))
    elif qgis_info:
        qi = qgis_info
        print("  [PyQGIS 路径] CRS={}  Provider={}".format(
            qi.get("crs_authid") or "<无>", qi.get("provider")))
        print("                extent={}".format(qi.get("extent")))
        print("                X像元={:.6f}  Y像元={:.6f}".format(qi["px"], qi["py"]))

    if diffs:
        print("  [MISMATCH] 两条路径结果不一致 {} 处：".format(len(diffs)))
        for d in diffs:
            print("             - {}".format(d))
    elif gdal_info and qgis_info:
        print("  [OK] 两条路径结果一致")


# ---------------------------------------------------------------------------
# 6. 收集待测文件
# ---------------------------------------------------------------------------
def collect_files(argv):
    """根据命令行参数收集待测文件列表。

    规则：
      * 若给出 --dir DIR，则扫描该目录（含一层子目录）下所有 .tif/.tiff；
      * 其余非选项参数视为具体文件路径（支持中文与空格，原样使用）；
      * 两者都没给时，默认用脚本上一级目录的 sample_data。
    """
    files = []
    dirs = []
    # 这些选项后面跟一个"值参数"，必须连同值一起跳过，
    # 否则 --csv out.csv 会把 out.csv 误当成待测栅格文件。
    VALUE_OPTS = {"--dir", "--csv", "--out"}
    i = 0
    while i < len(argv):
        a = argv[i]
        if a in VALUE_OPTS:
            if a == "--dir" and i + 1 < len(argv):
                dirs.append(argv[i + 1])
            i += 2
            continue
        if a.startswith("-"):
            i += 1
            continue
        files.append(a)
        i += 1

    if not dirs and not files:
        default_dir = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "sample_data")
        dirs.append(default_dir)

    for d in dirs:
        if not os.path.isdir(d):
            print("[警告] 目录不存在，已跳过: {}".format(d))
            continue
        # 本层
        for pat in ("*.tif", "*.tiff", "*.TIF", "*.TIFF"):
            files.extend(sorted(glob.glob(os.path.join(d, pat))))
        # 一层子目录（覆盖"中文 目录"这类）
        for sub in sorted(os.listdir(d)):
            subp = os.path.join(d, sub)
            if os.path.isdir(subp):
                for pat in ("*.tif", "*.tiff", "*.TIF", "*.TIFF"):
                    files.extend(sorted(glob.glob(os.path.join(subp, pat))))

    # 去重但保持顺序
    seen = set()
    uniq = []
    for f in files:
        key = os.path.normcase(os.path.abspath(f))
        if key in seen:
            continue
        seen.add(key)
        uniq.append(f)
    return uniq


# ---------------------------------------------------------------------------
# 7. 主流程
# ---------------------------------------------------------------------------
def print_environment():
    """打印环境信息——这份输出要直接抄进"测试报告"的环境记录一节。"""
    print("=" * 78)
    print(" Raster Mosaic Preflight — 阶段一 栅格读取接口验证")
    print("=" * 78)
    print(" Python : {}".format(sys.version.split()[0]))
    print(" 解释器 : {}".format(sys.executable))
    print(" GDAL   : {}".format(ENV.get("gdal", "?")))

    if HAS_QGIS:
        try:
            from qgis.core import Qgis
            print(" QGIS   : {}".format(Qgis.version()))
        except Exception:  # noqa: BLE001
            print(" QGIS   : <导入成功但版本读取失败>")
        try:
            from qgis.PyQt.QtCore import QT_VERSION_STR, PYQT_VERSION_STR
            print(" Qt     : {}   PyQt: {}".format(QT_VERSION_STR, PYQT_VERSION_STR))
        except Exception:  # noqa: BLE001
            print(" Qt     : <读取失败>")
        print(" 运行模式: GDAL + PyQGIS 双路径交叉比对")
    else:
        print(" QGIS   : 不可用（{}）".format(QGIS_IMPORT_ERROR))
        print(" 运行模式: 仅 GDAL 单路径（PyQGIS 部分跳过）")
    print(" 工作目录: {}".format(os.getcwd()))
    print("=" * 78)


def write_csv(rows, csv_path):
    """把读取结果写成 CSV（UTF-8-SIG，Excel 直接打开中文不乱码）。"""
    cols = ["文件", "是否存在", "读取状态", "驱动", "列数", "行数", "波段数",
            "CRS", "CRS名称", "X像元", "Y像元", "原点X", "原点Y",
            "旋转X", "旋转Y", "波段数据类型", "波段NoData", "文件大小(字节)",
            "GDAL错误", "PyQGIS错误", "交叉比对差异"]
    try:
        # newline="" 是 csv 模块在 Windows 上的标准写法，避免多出空行
        with open(csv_path, "w", encoding="utf-8-sig", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(cols)
            for r in rows:
                w.writerow([r.get(c, "") for c in cols])
        print("\n[CSV] 已写出: {}".format(csv_path))
    except OSError as exc:
        print("\n[CSV 写入失败] {}: {}".format(csv_path, exc))


def main(argv):
    print_environment()

    if HAS_QGIS:
        if not init_qgis_application():
            print("[警告] QgsApplication 初始化失败，将只用 GDAL 路径。")

    files = collect_files(argv)
    print("\n待测文件 {} 个：".format(len(files)))
    for f in files:
        print("  - {}".format(f))

    if not files:
        print("\n没有找到任何 .tif/.tiff 文件。")
        print("请先生成样例数据：")
        print("    run_python_qgis.bat create_sample_data.py")
        return 2

    csv_path = None
    if "--csv" in argv:
        idx = argv.index("--csv")
        if idx + 1 < len(argv):
            csv_path = os.path.abspath(argv[idx + 1])

    rows = []
    ok = fail = mismatch = 0

    for path in files:
        gdal_info, gdal_err = read_with_gdal(path)
        qgis_info, qgis_err = read_with_qgis(path)
        diffs = compare(gdal_info, qgis_info)

        print_report(path, gdal_info, gdal_err, qgis_info, qgis_err, diffs)

        if gdal_info and qgis_info:
            ok += 1
        elif gdal_info or qgis_info:
            ok += 1  # 至少一条路径成功就计入成功
        else:
            fail += 1
        if diffs:
            mismatch += 1

        row = {
            "文件": path,
            "是否存在": "是" if os.path.exists(path) else "否",
            "读取状态": "成功" if (gdal_info or qgis_info) else "失败",
        }
        if gdal_info:
            gi = gdal_info
            row.update({
                "驱动": gi.get("driver"),
                "列数": gi.get("width"),
                "行数": gi.get("height"),
                "波段数": gi.get("band_count"),
                "CRS": gi.get("crs_authid"),
                "CRS名称": gi.get("crs_name"),
                "X像元": gi.get("px"),
                "Y像元": gi.get("py"),
                "原点X": gi.get("origin_x"),
                "原点Y": gi.get("origin_y"),
                "旋转X": gi.get("rot_x"),
                "旋转Y": gi.get("rot_y"),
                "波段数据类型": "; ".join(
                    "B{}={}".format(b["index"], b.get("data_type"))
                    for b in gi.get("bands", [])),
                "波段NoData": "; ".join(
                    "B{}={}".format(b["index"],
                                    b.get("nodata") if b.get("has_nodata") else "未设置")
                    for b in gi.get("bands", [])),
                "文件大小(字节)": gi.get("file_size"),
            })
        row["GDAL错误"] = gdal_err or ""
        row["PyQGIS错误"] = qgis_err or ""
        row["交叉比对差异"] = " | ".join(diffs)
        rows.append(row)

    # ---- 汇总 ----
    print()
    print("=" * 78)
    print("汇总：共 {} 个文件；读取成功 {}；读取失败 {}；双路径不一致 {} 个".format(
        len(files), ok, fail, mismatch))
    if HAS_QGIS:
        print("说明：'读取失败'是预期内的用例（如 09_corrupt.tif），"
              "只要脚本没有崩溃即视为通过。")
    print("=" * 78)

    if csv_path:
        write_csv(rows, csv_path)

    # 退出码：有失败的读取时返回 1，方便批处理判断"是否全部正常"
    return 1 if fail else 0


if __name__ == "__main__":
    try:
        code = main(sys.argv[1:])
    except KeyboardInterrupt:
        print("\n[中断] 用户取消。")
        code = 130
    except Exception as exc:  # noqa: BLE001
        print("\n[FATAL] 脚本自身异常: {}".format(exc))
        import traceback
        traceback.print_exc()
        code = 2
    finally:
        # 无论成功失败都要退出 QGIS 上下文，否则部分平台上进程可能挂住
        if QGIS_APP is not None:
            try:
                QGIS_APP.exitQgis()
            except Exception:  # noqa: BLE001
                pass

    # 用 os._exit 风险大（不刷缓冲），这里直接 sys.exit，标准输出已在 finally 前写完
    sys.exit(code)
