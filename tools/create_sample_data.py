# -*- coding: utf-8 -*-
"""
create_sample_data.py
=================================================================
用途
    为 Raster Mosaic Preflight 插件生成一套"可控的"测试 GeoTIFF。
    每次只改变一个因素（CRS / 分辨率 / 波段数 / 数据类型 / NoData /
    空间范围 / 网格原点），以便把某个异常提示精确归因到某一项参数。
    （对应需求文档 七、测试要求 T01—T10）

安全说明
    * 所有输出只写入 <项目根>/sample_data 目录，不会碰用户的原始数据。
    * 若 sample_data 目录已存在同名文件，会被覆盖——但该目录只由本脚本产生。
    * 使用 --clean 参数可先清空该目录（默认不清理，避免误删）。

运行
    1) 必须使用 QGIS 自带 Python（需要 osgeo.gdal），用 run_python_qgis.bat 启动：
           run_python_qgis.bat  create_sample_data.py
    2) 可选参数：
       --clean    先删除 sample_data 目录再重建
       --out DIR  指定输出目录（默认 <项目根>/sample_data）

生成的测试数据一览
    T01  01_base_utm50.tif            基准：EPSG:32650, 10m, 3 波段, Byte, NoData=0
    T02  02_crs_wgs84.tif             与 T01 仅 CRS 不同（EPSG:4326）
    T03  03_res_20m.tif               与 T01 仅分辨率不同（20m）
    T04  04_bands_1.tif               与 T01 仅波段数不同（1 波段）
    T05  05_dtype_float32.tif         与 T01 仅数据类型不同（Float32）
    T06  06_nodata_neg9999.tif        与 T01 仅 NoData 不同（-9999）
    T07  07_no_overlap.tif            与 T01 空间范围完全不相交（东移 100 km）
    T08  08_grid_offset.tif           分辨率相同但网格原点偏移 3.7 m（3.7/10 非整数）
    T09  09_corrupt.tif               内容为随机字节的"假 GeoTIFF"，用于测试读取失败
    T10  10_all_match.tif             与 T01 参数完全一致（范围相邻、对齐），应全部通过
    中文/空格  "中文 目录"/"中文 影像 01.tif"   中文 + 空格路径
    另外生成    sample_data/readme_manifest.csv    记录每个文件的关键参数，便于核对
"""

import os
import sys
import shutil
import struct
import random

from osgeo import gdal, osr

# ------------------------------------------------------------------
# 常量：所有测试数据使用同一个"原点网格"，方便构造对齐/偏移案例
# UTM 50N 中带，赤道附近。单位：米。
# ------------------------------------------------------------------
EPSG_UTM50N = 32650
EPSG_WGS84 = 4326

BASE_X = 500000.0          # 基准左上角 X（UTM 50N 中央经线附近）
BASE_Y = 3330000.0         # 基准左上角 Y（约北纬 30°）
BASE_PX = 10.0             # 基准像元大小（米）
BASE_WIDTH = 200           # 200 列 × 10 m = 2000 m
BASE_HEIGHT = 150          # 150 行 × 10 m = 1500 m

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECT_ROOT = os.path.dirname(SCRIPT_DIR)
DEFAULT_OUT = os.path.join(PROJECT_ROOT, "sample_data")

# 生成清单，最后写成 CSV 方便人工核对
MANIFEST = []


def _make_srs(epsg):
    """构造 SpatialReference，并强制使用传统 GIS 轴序（X=经度/东, Y=纬度/北）。

    为什么要强制：GDAL 3 起默认按 EPSG 定义的轴序（4326 是 纬度,经度），
    如果不设置，导入 WKT 后再取轴顺序容易与"传统 GIS 顺序"混淆，
    这在后续比较 CRS 与写 GeoTransform 时会造成容易忽视的错误。
    """
    srs = osr.SpatialReference()
    srs.ImportFromEPSG(epsg)
    srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    return srs


def create_raster(path, *, width, height, bands, gdal_type,
                  origin_x, origin_y, px, py,
                  epsg, nodata=None, fill=1.0,
                  rotation=(0.0, 0.0)):
    """创建一个测试 GeoTIFF。

    参数
        path        输出文件完整路径（父目录会自动创建，支持中文/空格）
        width/height 列数/行数
        bands       波段数
        gdal_type   gdal.GDT_Byte / GDT_Float32 ...
        origin_x/y  左上角地理坐标
        px, py      像元大小（py 传正数即可，内部按北向上取负）
        epsg        目标 EPSG 代码
        nodata      写入的 NoData 值（None 表示不设置）
        fill        所有像元的填充值
        rotation    (rot_x, rot_y) 旋转参数，非 0 时用于测试"非北向上"栅格

    返回 gdal.Dataset（调用方负责 Close/置 None）
    """
    os.makedirs(os.path.dirname(path), exist_ok=True)

    if os.path.exists(path):
        try:
            os.remove(path)
        except OSError as exc:
            raise RuntimeError("无法覆盖已存在的文件: {} ({})".format(path, exc))

    drv = gdal.GetDriverByName("GTiff")
    if drv is None:
        raise RuntimeError("当前 GDAL 没有 GTiff 驱动")

    ds = drv.Create(path, width, height, bands, gdal_type,
                    options=["TILED=YES", "COMPRESS=LZW"])
    if ds is None:
        raise RuntimeError("创建栅格失败: {}".format(path))

    # GeoTransform = (左上角X, 东向像元大小, 行旋转, 左上角Y, 列旋转, 北向像元大小)
    ds.SetGeoTransform((origin_x, px, rotation[1], origin_y, rotation[0], -py))

    srs = _make_srs(epsg)
    ds.SetProjection(srs.ExportToWkt())

    # 每个波段填同样的值。
    # 注意: 必须在 ds 仍然打开时写数据——Create() 返回的数据集在
    #       关闭(置 None)之前，文件头可能尚未落盘，此时再 gdal.Open()
    #       会报 "not recognized as being in a supported file format"。
    for i in range(1, bands + 1):
        band = ds.GetRasterBand(i)
        band.Fill(float(fill))
        if nodata is not None:
            band.SetNoDataValue(float(nodata))
        band.FlushCache()
    ds.FlushCache()
    ds = None

    # 记录到清单（这里存绝对路径，写清单时再换算成相对路径）
    MANIFEST.append({
        "file": path,
        "width": width, "height": height, "bands": bands,
        "gdal_type": gdal.GetDataTypeName(gdal_type),
        "origin_x": origin_x, "origin_y": origin_y,
        "px": px, "py": py, "epsg": epsg,
        "nodata": "" if nodata is None else nodata,
    })
    return path


def create_corrupt_file(path):
    """生成一个"看起来像 .tif、实际不是"的文件，用于测试读取失败路径。

    故意写入随机字节而不是合法 TIFF 头，确保 gdal.Open 返回 None
    （而不是抛异常后让调用方以为读到了数据）。
    """
    os.makedirs(os.path.dirname(path), exist_ok=True)
    random.seed(20261203)
    payload = bytes(random.getrandbits(8) for _ in range(2048))
    with open(path, "wb") as fh:
        fh.write(b"NOT_A_TIFF")
        fh.write(payload)
    MANIFEST.append({
        "file": path,
        "width": "", "height": "", "bands": "", "gdal_type": "",
        "origin_x": "", "origin_y": "", "px": "", "py": "",
        "epsg": "", "nodata": "",
    })
    return path


def write_manifest(out_dir):
    """把生成清单写成 CSV（UTF-8-SIG，Excel 可直接双击打开中文不乱码）。"""
    path = os.path.join(out_dir, "readme_manifest.csv")
    cols = ["file", "width", "height", "bands", "gdal_type",
            "origin_x", "origin_y", "px", "py", "epsg", "nodata"]
    with open(path, "w", encoding="utf-8-sig", newline="") as fh:
        fh.write(",".join(cols) + "\n")
        for row in MANIFEST:
            cells = []
            for c in cols:
                v = row[c]
                if c == "file":
                    v = os.path.relpath(v, out_dir)
                cells.append(str(v))
            fh.write(",".join(cells) + "\n")
    return path


def main(argv):
    clean = "--clean" in argv
    out_dir = DEFAULT_OUT
    if "--out" in argv:
        idx = argv.index("--out")
        if idx + 1 < len(argv):
            out_dir = os.path.abspath(argv[idx + 1])

    print("=" * 70)
    print("生成测试数据目录:", out_dir)
    print("GDAL 版本:", gdal.__version__)
    print("=" * 70)

    if clean and os.path.isdir(out_dir):
        print("[--clean] 删除旧目录:", out_dir)
        shutil.rmtree(out_dir)
    os.makedirs(out_dir, exist_ok=True)

    B = gdal.GDT_Byte
    F32 = gdal.GDT_Float32

    # ---- T01 基准 ----
    create_raster(
        os.path.join(out_dir, "01_base_utm50.tif"),
        width=BASE_WIDTH, height=BASE_HEIGHT, bands=3, gdal_type=B,
        origin_x=BASE_X, origin_y=BASE_Y, px=BASE_PX, py=BASE_PX,
        epsg=EPSG_UTM50N, nodata=0, fill=1,
    )

    # ---- T02 仅 CRS 不同 ----
    # 同一片地理区域，但声明为 WGS84 经纬度（数值不同，仅用于检查逻辑）
    create_raster(
        os.path.join(out_dir, "02_crs_wgs84.tif"),
        width=BASE_WIDTH, height=BASE_HEIGHT, bands=3, gdal_type=B,
        origin_x=BASE_X, origin_y=BASE_Y, px=BASE_PX, py=BASE_PX,
        epsg=EPSG_WGS84, nodata=0, fill=1,
    )

    # ---- T03 仅分辨率不同（20 m）----
    create_raster(
        os.path.join(out_dir, "03_res_20m.tif"),
        width=BASE_WIDTH, height=BASE_HEIGHT, bands=3, gdal_type=B,
        origin_x=BASE_X, origin_y=BASE_Y, px=20.0, py=20.0,
        epsg=EPSG_UTM50N, nodata=0, fill=1,
    )

    # ---- T04 仅波段数不同（1 波段）----
    create_raster(
        os.path.join(out_dir, "04_bands_1.tif"),
        width=BASE_WIDTH, height=BASE_HEIGHT, bands=1, gdal_type=B,
        origin_x=BASE_X, origin_y=BASE_Y, px=BASE_PX, py=BASE_PX,
        epsg=EPSG_UTM50N, nodata=0, fill=1,
    )

    # ---- T05 仅数据类型不同（Float32）----
    create_raster(
        os.path.join(out_dir, "05_dtype_float32.tif"),
        width=BASE_WIDTH, height=BASE_HEIGHT, bands=3, gdal_type=F32,
        origin_x=BASE_X, origin_y=BASE_Y, px=BASE_PX, py=BASE_PX,
        epsg=EPSG_UTM50N, nodata=0.0, fill=1.5,
    )

    # ---- T06 仅 NoData 不同（-9999）----
    create_raster(
        os.path.join(out_dir, "06_nodata_neg9999.tif"),
        width=BASE_WIDTH, height=BASE_HEIGHT, bands=3, gdal_type=F32,
        origin_x=BASE_X, origin_y=BASE_Y, px=BASE_PX, py=BASE_PX,
        epsg=EPSG_UTM50N, nodata=-9999.0, fill=1,
    )

    # ---- T07 空间范围完全不相交（东移 100 km）----
    create_raster(
        os.path.join(out_dir, "07_no_overlap.tif"),
        width=BASE_WIDTH, height=BASE_HEIGHT, bands=3, gdal_type=B,
        origin_x=BASE_X + 100000.0, origin_y=BASE_Y, px=BASE_PX, py=BASE_PX,
        epsg=EPSG_UTM50N, nodata=0, fill=1,
    )

    # ---- T08 分辨率相同但网格原点偏移 3.7 m ----
    # 3.7 / 10 = 0.37，明显不是整数 → 网格未对齐
    create_raster(
        os.path.join(out_dir, "08_grid_offset.tif"),
        width=BASE_WIDTH, height=BASE_HEIGHT, bands=3, gdal_type=B,
        origin_x=BASE_X + 3.7, origin_y=BASE_Y + 3.7, px=BASE_PX, py=BASE_PX,
        epsg=EPSG_UTM50N, nodata=0, fill=1,
    )

    # ---- T09 损坏文件 ----
    create_corrupt_file(os.path.join(out_dir, "09_corrupt.tif"))

    # ---- T10 参数完全一致、范围相邻且网格对齐 ----
    # 与 T01 左右相邻：向右平移 2000 m（= 200 × 10 m，整数倍）
    create_raster(
        os.path.join(out_dir, "10_all_match.tif"),
        width=BASE_WIDTH, height=BASE_HEIGHT, bands=3, gdal_type=B,
        origin_x=BASE_X + BASE_WIDTH * BASE_PX, origin_y=BASE_Y,
        px=BASE_PX, py=BASE_PX,
        epsg=EPSG_UTM50N, nodata=0, fill=1,
    )

    # ---- 中文 + 空格路径 ----
    create_raster(
        os.path.join(out_dir, "中文 目录", "中文 影像 01.tif"),
        width=BASE_WIDTH, height=BASE_HEIGHT, bands=3, gdal_type=B,
        origin_x=BASE_X, origin_y=BASE_Y - BASE_HEIGHT * BASE_PX,
        px=BASE_PX, py=BASE_PX,
        epsg=EPSG_UTM50N, nodata=0, fill=7,
    )

    manifest_path = write_manifest(out_dir)

    print()
    print("生成完毕，共 {} 个文件：".format(len(MANIFEST)))
    for row in MANIFEST:
        print("  - {:<34} {}x{}x{} {}".format(
            os.path.relpath(row["file"], out_dir), row["width"], row["height"],
            row["bands"], row["gdal_type"]))
    print()
    print("参数清单:", manifest_path)
    print()
    print("下一步：运行 tools\\test_read_rasters.py 验证读取接口。")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except Exception as exc:  # noqa: BLE001 - 顶层兜底，打印清晰错误
        print("[FATAL] 生成测试数据失败:", exc)
        import traceback
        traceback.print_exc()
        sys.exit(1)
