# -*- coding: utf-8 -*-
"""对所有插件源码做语法编译检查（不导入，避免依赖 QGIS）。"""
import os
import py_compile
import sys

ROOT = sys.argv[1] if len(sys.argv) > 1 else "."
bad = 0
for dirpath, dirnames, files in os.walk(ROOT):
    dirnames[:] = [d for d in dirnames if d != "__pycache__"]
    for name in sorted(files):
        if not name.endswith(".py"):
            continue
        path = os.path.join(dirpath, name)
        try:
            py_compile.compile(path, doraise=True,
                               cfile=os.path.join(ROOT, "__pycache__",
                                                  name + "c"))
            print("OK  ", os.path.relpath(path, ROOT))
        except py_compile.PyCompileError as exc:
            bad += 1
            print("FAIL", os.path.relpath(path, ROOT))
            print(exc)
print("\n失败文件数:", bad)
sys.exit(1 if bad else 0)
