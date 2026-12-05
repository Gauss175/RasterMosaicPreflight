# -*- coding: utf-8 -*-
"""
test_checker.py  —— 阶段四：检查算法独立验证（不启动 QGIS 界面）

用法（必须经 QGIS 的 Python 环境运行，因为要用 PyQGIS 做跨 CRS 范围转换）：

    tools\\run_python_qgis.bat tools\\test_checker.py
    tools\\run_python_qgis.bat tools\\test_checker.py --dir 别的数据目录

它做三件事：
    1. 用插件真实的 raster_reader.read_raster() 读取样例数据；
    2. 用插件真实的 RasterChecker 跑 7 项检查；
    3. 把结果与"预期结论"对照，逐条打印 通过/不符，最后给出总结。

为什么要单独做这个脚本（而不是直接点界面）：
    需求六/七都强调"先验证数据读取→再验证算法→再做界面整合"。
    算法层出现分歧时，在界面里排查要经过 Qt 信号、表格刷新等多层，
    很难定位；用这个脚本可以把问题锁在纯 Python 层。

预期结论的依据：sample_data 里每个文件的差异都是 create_sample_data.py
刻意造出来的，见该脚本注释与 readme_manifest.csv。
"""

import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PLUGIN_DIR = os.path.join(os.path.dirname(HERE), "raster_mosaic_preflight")
DEFAULT_DATA = os.path.join(os.path.dirname(HERE), "sample_data")

# 让本脚本能 import 插件模块。
# 注意：这里把**插件目录本身**加入 sys.path，然后 `import raster_reader`，
# 而不是 `from raster_mosaic_preflight import raster_reader`。
# 原因：包的 __init__.py 里会导入主类，主类在构造时才注册界面与动作；
# 走包导入会把整个 UI 依赖链拉进来，和"只用算法层"的验证目的不符。
sys.path.insert(0, PLUGIN_DIR)

from raster_reader import read_raster  # noqa: E402
import raster_checker  # noqa: E402

# 样例文件 → 预期状态（以 01_base_utm50 为基准）
EXPECT = {
    "01_base_utm50.tif": {
        "crs": "通过", "resolution": "通过", "band_count": "通过",
        "dtype": "通过", "nodata": "通过", "extent": "通过", "grid": "通过",
    },
    "02_crs_wgs84.tif": {
        "crs": "不兼容",
        # 不同 CRS 下像元数值不可比（10 米 vs 10 度）→ 前置条件不满足，给警告
        "resolution": "警告",
        # 不同 CRS 下范围不可比 → 警告；网格前置条件不满足 → 警告
        "extent": "警告", "grid": "警告",
    },
    "03_res_20m.tif": {
        "crs": "通过", "resolution": "不兼容", "grid": "警告",
    },
    "04_bands_1.tif": {"band_count": "警告", "dtype": "通过"},
    "05_dtype_float32.tif": {"dtype": "警告", "band_count": "通过"},
    "06_nodata_neg9999.tif": {"nodata": "警告"},
    "07_no_overlap.tif": {"extent": "不兼容"},
    "08_grid_offset.tif": {"grid": "不兼容", "resolution": "通过",
                           # 只偏 3.7m（0.37 像元），范围仍大面积重叠，
                           # 交并比不高 → 属于正常重叠，判通过
                           "extent": "通过"},
    # 与 01 左右相邻（边界恰好相接），交面积为 0 —— 必须判为可拼接，
    # 否则"相邻瓦片"这个最常见的正常场景会被误报成"无交集"
    "10_all_match.tif": {"crs": "通过", "grid": "通过", "extent": "通过"},
    # 损坏文件：只有一行"读取失败"总括，不应产出 7 行重复失败
    "09_corrupt.tif": {"read": "检查失败"},
}

ORDER = ["01_base_utm50.tif", "02_crs_wgs84.tif", "03_res_20m.tif",
         "04_bands_1.tif", "05_dtype_float32.tif", "06_nodata_neg9999.tif",
         "07_no_overlap.tif", "08_grid_offset.tif", "09_corrupt.tif",
         "10_all_match.tif"]


def collect(data_dir):
    """按固定顺序收集样例文件；中文目录里的文件也一并纳入。"""
    paths = []
    for name in ORDER:
        p = os.path.join(data_dir, name)
        if os.path.isfile(p):
            paths.append(p)
        else:
            print("[跳过] 缺少样例文件: {}".format(p))
    # 附加：中文+空格路径
    zh = os.path.join(data_dir, "中文 目录", "中文 影像 01.tif")
    if os.path.isfile(zh):
        paths.append(zh)
    return paths


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default=DEFAULT_DATA, help="样例数据目录")
    args = ap.parse_args()

    print("=" * 78)
    print("阶段四验证：7 项检查算法（基准 = 01_base_utm50.tif）")
    print("数据目录: {}".format(args.dir))
    print("=" * 78)

    paths = collect(args.dir)
    if not paths:
        print("没有可用的样例数据，先运行 create_sample_data.py")
        return 2

    infos = [read_raster(p) for p in paths]
    ok = [i for i in infos if i.ok]
    print("读取结果: 共 {} 个，成功 {}，失败 {}".format(
        len(infos), len(ok), len(infos) - len(ok)))
    for i in infos:
        if not i.ok:
            print("   [失败] {} → {}".format(i.name, i.error))

    checker = raster_checker.RasterChecker(infos)
    rows, verdicts = checker.run()

    print("\n基准图层: {}".format(
        checker.baseline.name if checker.baseline else "<无>"))

    # ---- 逐图层打印明细 ------------------------------------------------
    by_layer = {}
    for r in rows:
        by_layer.setdefault(r.layer_key, []).append(r)

    mismatches = []
    for v in verdicts:
        print("\n" + "-" * 78)
        star = " [基准]" if v.is_baseline else ""
        print("图层: {}{}  → 总体: {}".format(v.layer_name, star, v.status))
        if v.read_error:
            print("   读取失败: {}".format(v.read_error))
            continue
        for r in by_layer.get(v.layer_key, []):
            mark = {"通过": "OK  ", "警告": "WARN", "不兼容": "FAIL",
                    "检查失败": "ERR ", "未检查": "--  "}.get(r.status, "??  ")
            print("   [{}] {:<8} {}".format(mark, r.item_label, r.reason))

    # ---- 对照预期 ------------------------------------------------------
    print("\n" + "=" * 78)
    print("对照预期结论")
    print("=" * 78)
    by_name = {}
    for v in verdicts:
        by_name[os.path.basename(v.source or v.layer_name)] = v
    rows_by_name = {}
    for r in rows:
        nm = os.path.basename(r.source or r.layer_name)
        rows_by_name.setdefault(nm, {})[r.item] = r

    checked = 0
    for fname, expect in EXPECT.items():
        got_rows = rows_by_name.get(fname)
        if not got_rows:
            print("   [?] {} 未出现在结果中（样例缺失？）".format(fname))
            continue
        for item, want in expect.items():
            got = got_rows.get(item)
            got_status = got.status if got else "<缺失>"
            checked += 1
            if got_status == want:
                print("   [符合] {:<28} {:<10} = {}".format(fname, item, want))
            else:
                print("   [不符] {:<28} {:<10} 预期 {} 实际 {}".format(
                    fname, item, want, got_status))
                if got is not None:
                    print("          原因说明: {}".format(got.reason))
                mismatches.append((fname, item, want, got_status))

    print("\n" + "=" * 78)
    total = len(rows)
    stat = {}
    for r in rows:
        stat[r.status] = stat.get(r.status, 0) + 1
    print("结果行数 {}：{}".format(
        total, "，".join("{} {}".format(k, v) for k, v in sorted(stat.items()))))
    print("结论对照: 共 {} 项，不符 {}".format(checked, len(mismatches)))
    if mismatches:
        print("!! 存在不符合预期的检查结果，需在上表定位原因后修正规则")
        return 1
    print("全部符合预期。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
