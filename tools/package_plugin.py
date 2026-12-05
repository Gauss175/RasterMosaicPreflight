# -*- coding: utf-8 -*-
"""打包插件为可通过「从 ZIP 安装」导入的压缩包。

QGIS 的「从 ZIP 安装插件」对压缩包结构有硬性要求，这是最容易出错的一步：

  1. ZIP 根目录必须直接是一个插件文件夹（文件夹名即插件目录名），
     不能把 __init__.py 和 metadata.txt 平铺在 ZIP 根，也不能多套一层
     dist/ 之类的外层目录 —— 否则 QGIS 会说"压缩包内找不到插件"。
  2. 不要在 ZIP 里放 __pycache__、*.pyc、.git 等无关内容。旧的 .pyc
     尤其危险：Python 可能优先加载与源码版本不匹配的字节码。
  3. 文件路径分隔符必须是正斜杠 /，Windows 反斜杠在部分解压实现下
     会被当成转义或直接失败。

用法：
    python package_plugin.py [--outdir <目录>] [--no-verify]
"""
import argparse
import os
import sys
import zipfile

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_PLUGIN_DIR = os.path.join(HERE, "raster_mosaic_preflight")

# 这些目录/后缀一律不进包
EXCLUDE_DIRS = {"__pycache__", ".git", ".idea", ".vscode", "dist", "build"}
EXCLUDE_SUFFIXES = (".pyc", ".pyo", ".pyd", ".bak", ".orig", ".rej", ".log",
                    ".zip", ".7z", ".rar", "~")


def _iter_files(plugin_dir):
    """按稳定顺序遍历插件目录，产出 (绝对路径, 包内相对路径)。"""
    collected = []
    for root, dirs, files in os.walk(plugin_dir):
        dirs[:] = sorted(d for d in dirs if d not in EXCLUDE_DIRS)
        for name in sorted(files):
            if name.endswith(EXCLUDE_SUFFIXES):
                continue
            full = os.path.join(root, name)
            rel = os.path.relpath(full, plugin_dir)
            collected.append((full, rel.replace(os.sep, "/")))
    return collected


def _verify_zip(zip_path, plugin_name):
    """回读 ZIP，确认结构能被 QGIS 正确识别。"""
    problems = []
    with zipfile.ZipFile(zip_path, "r") as zf:
        names = zf.namelist()
        bad = zf.testzip()
        if bad is not None:
            problems.append("压缩包内文件损坏：{}".format(bad))

    if not names:
        problems.append("压缩包为空")
        return problems

    # 根目录必须只有一个插件文件夹
    tops = {n.split("/")[0] for n in names}
    if len(tops) != 1:
        problems.append("ZIP 根目录应只有一个文件夹，实际为：{}".format(
            sorted(tops)))
    elif tops.pop() != plugin_name:
        problems.append("ZIP 根目录文件夹名与插件名不一致")

    required = ["__init__.py", "metadata.txt"]
    for req in required:
        if "{}/{}".format(plugin_name, req) not in names:
            problems.append("缺少必需文件 {}/{}".format(plugin_name, req))

    if any("\\" in n for n in names):
        problems.append("存在反斜杠路径（QGIS 解压可能失败）")
    if any("__pycache__" in n or n.endswith(".pyc") for n in names):
        problems.append("压缩包内混入了 __pycache__ / .pyc")

    return problems


def main(argv):
    parser = argparse.ArgumentParser(description="打包 QGIS 插件为 ZIP")
    parser.add_argument("--plugin-dir", default=DEFAULT_PLUGIN_DIR,
                        help="插件源码目录")
    parser.add_argument("--outdir", default=os.path.join(HERE, "dist"),
                        help="ZIP 输出目录")
    parser.add_argument("--no-verify", action="store_true",
                        help="跳过打包后的结构校验（不建议）")
    args = parser.parse_args(argv[1:])

    plugin_dir = os.path.abspath(args.plugin_dir)
    if not os.path.isdir(plugin_dir):
        print("错误：插件目录不存在：{}".format(plugin_dir))
        return 2

    plugin_name = os.path.basename(plugin_dir)
    version = None
    meta = os.path.join(plugin_dir, "metadata.txt")
    if os.path.exists(meta):
        with open(meta, "r", encoding="utf-8") as fh:
            for line in fh:
                if line.strip().startswith("version="):
                    version = line.split("=", 1)[1].strip()
                    break
    if not version:
        print("警告：未能从 metadata.txt 读到 version，文件名将不含版本号")

    os.makedirs(args.outdir, exist_ok=True)
    zip_name = "{}-{}.zip".format(plugin_name, version) if version \
        else "{}.zip".format(plugin_name)
    zip_path = os.path.join(args.outdir, zip_name)
    if os.path.exists(zip_path):
        os.remove(zip_path)

    files = _iter_files(plugin_dir)
    # 压缩级别用 DEFLATED：.ui/.py 都是文本，压缩率不错；
    # icon.png 已经是压缩格式，DEFLATED 也不会变大多少。
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for full, rel in files:
            zf.write(full, arcname="{}/{}".format(plugin_name, rel))

    print("已打包：{}".format(zip_path))
    print("文件数：{}，压缩后大小：{:.1f} KB".format(
        len(files), os.path.getsize(zip_path) / 1024.0))
    for _, rel in files:
        print("    {}".format(rel))

    if args.no_verify:
        return 0

    problems = _verify_zip(zip_path, plugin_name)
    if problems:
        print("\n结构校验未通过：")
        for p in problems:
            print("  - " + p)
        return 1
    print("\n结构校验通过：根目录为单个插件文件夹，必需文件齐全，"
          "无 .pyc / 无多余层级。")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
