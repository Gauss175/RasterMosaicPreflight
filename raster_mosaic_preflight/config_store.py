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
config_store.py
=================================================================
F10 检查配置保存：把"检查项勾选 + 容差参数"存进 QGIS 的用户配置，
下次打开插件自动恢复，或手动切换若干套预设。

为什么用 QgsSettings 而不是自己写 JSON 文件
-------------------------------------------
1. 跟着 QGIS 用户配置走：换机器时用户若迁移了配置，设置也在；
2. 不产生散落的配置文件，卸载插件后 `remove()` 能清干净；
3. 不需要操心路径、权限、编码、并发写。

代价是配置只在本机 QGIS 里可见，无法像文件那样拷给别人。
对本功能（"记住我上次的设置"）来说这个代价可以接受。

键的布局
--------
所有键都在 `raster_mosaic_preflight/config/` 前缀下，与既有的
`raster_mosaic_preflight/last_dir` 并列，互不干扰：

    raster_mosaic_preflight/config/items            逗号分隔的检查项 id
    raster_mosaic_preflight/config/res_rel_tol      分辨率相对容差
    raster_mosaic_preflight/config/grid_abs_tol     网格偏移容差
    raster_mosaic_preflight/config/auto_recheck     是否自动提示重新检查
    raster_mosaic_preflight/config/saved_at         最后一次保存时间

写入一律走类型显式化的 `setValue(key, value)`；读取时做范围与类型校验，
损坏的值不会让插件崩，只会退回默认值。
"""

from datetime import datetime

from qgis.core import QgsSettings

from .raster_checker import CHECK_ITEMS, CheckConfig

#: 配置根前缀
PREFIX = "raster_mosaic_preflight/config/"

_KEY_ITEMS = PREFIX + "items"
_KEY_RES_REL_TOL = PREFIX + "res_rel_tol"
_KEY_GRID_ABS_TOL = PREFIX + "grid_abs_tol"
_KEY_AUTO_RECHECK = PREFIX + "auto_recheck"
_KEY_SAVED_AT = PREFIX + "saved_at"

#: 所有已知键（`reset()` 用）
_ALL_KEYS = (_KEY_ITEMS, _KEY_RES_REL_TOL, _KEY_GRID_ABS_TOL,
             _KEY_AUTO_RECHECK, _KEY_SAVED_AT)

#: 容差允许区间。上界按"再大就没有检查意义"取，下界取 0（严格相等）。
_RES_REL_TOL_RANGE = (0.0, 1.0)
_GRID_ABS_TOL_RANGE = (0.0, 100000.0)

DEFAULT_ITEMS = tuple(key for key, _label in CHECK_ITEMS)
DEFAULT_RES_REL_TOL = CheckConfig().res_rel_tol
DEFAULT_GRID_ABS_TOL = CheckConfig().grid_abs_tol


class SavedConfig(object):
    """一份检查配置。字段名与界面控件一一对应，便于直接来回搬。"""

    __slots__ = ("items", "res_rel_tol", "grid_abs_tol", "auto_recheck")

    def __init__(self, items=None, res_rel_tol=None, grid_abs_tol=None,
                 auto_recheck=True):
        self.items = list(items) if items is not None else list(DEFAULT_ITEMS)
        self.res_rel_tol = (DEFAULT_RES_REL_TOL if res_rel_tol is None
                            else float(res_rel_tol))
        self.grid_abs_tol = (DEFAULT_GRID_ABS_TOL if grid_abs_tol is None
                             else float(grid_abs_tol))
        self.auto_recheck = bool(auto_recheck)

    def __eq__(self, other):
        if not isinstance(other, SavedConfig):
            return NotImplemented
        return (list(self.items) == list(other.items)
                and _close(self.res_rel_tol, other.res_rel_tol)
                and _close(self.grid_abs_tol, other.grid_abs_tol)
                and self.auto_recheck == other.auto_recheck)

    def __ne__(self, other):
        result = self.__eq__(other)
        return NotImplemented if result is NotImplemented else not result

    def __repr__(self):
        return ("SavedConfig(items={!r}, res_rel_tol={!r}, grid_abs_tol={!r}, "
                "auto_recheck={!r})").format(
                    self.items, self.res_rel_tol, self.grid_abs_tol,
                    self.auto_recheck)

    def describe(self):
        """一句话描述，用于状态栏反馈。"""
        names = [label for key, label in CHECK_ITEMS
                 if key in self.items]
        return "{} 项检查（{}），分辨率相对容差 {}，网格偏移容差 {}".format(
            len(self.items),
            "、".join(names) if names else "无",
            _fmt(self.res_rel_tol),
            _fmt(self.grid_abs_tol))


def _close(a, b, tol=1e-12):
    try:
        return abs(float(a) - float(b)) <= tol
    except (TypeError, ValueError):
        return a == b


def _fmt(value):
    """容差值显示：去掉无意义的尾随零，但不丢精度。"""
    text = "{:.8f}".format(float(value)).rstrip("0").rstrip(".")
    return text or "0"


def _clamp(value, bounds, fallback):
    try:
        number = float(value)
    except (TypeError, ValueError):
        return fallback
    low, high = bounds
    if number != number:          # NaN
        return fallback
    return min(max(number, low), high)


class ConfigStore(object):
    """QgsSettings 的薄封装。只读写本插件自己的键。"""

    def __init__(self, settings=None):
        self.settings = settings or QgsSettings()

    # -- 读 ------------------------------------------------------------
    def load(self):
        """读取已保存配置；任何一项缺失或非法都退回该字段的默认值。

        返回 `(cfg, is_saved)`：`is_saved` 表示用户是否真的保存过——
        用于区分"用户主动保存的空勾选"与"从没配置过"。
        """
        cfg = SavedConfig()
        saved = False

        raw_items = self._read_str(_KEY_ITEMS)
        if raw_items is not None:
            known = set(key for key, _label in CHECK_ITEMS)
            picked = [x.strip() for x in raw_items.split(",") if x.strip()]
            cfg.items = [x for x in picked if x in known]
            saved = True

        raw_rel = self.settings.value(_KEY_RES_REL_TOL, None)
        if raw_rel is not None:
            cfg.res_rel_tol = _clamp(raw_rel, _RES_REL_TOL_RANGE,
                                     DEFAULT_RES_REL_TOL)
            saved = True

        raw_grid = self.settings.value(_KEY_GRID_ABS_TOL, None)
        if raw_grid is not None:
            cfg.grid_abs_tol = _clamp(raw_grid, _GRID_ABS_TOL_RANGE,
                                      DEFAULT_GRID_ABS_TOL)
            saved = True

        raw_auto = self.settings.value(_KEY_AUTO_RECHECK, None)
        if raw_auto is not None:
            cfg.auto_recheck = _as_bool(raw_auto, True)
            saved = True

        return cfg, saved

    def saved_at(self):
        """最后一次保存的时间文本；没保存过返回空串。"""
        return self._read_str(_KEY_SAVED_AT) or ""

    def _read_str(self, key):
        """读字符串型配置。

        QgsSettings 在 PyQt5 上对不存在的键可能返回 None，也可能返回空串，
        取决于 Qt 版本与是否显式指定 type；这里统一把两者都当作"没有"。
        """
        try:
            value = self.settings.value(key, None, type=str)
        except TypeError:            # 某些 Qt 版本不接受 type= 关键字组合
            value = self.settings.value(key, None)
        if value is None:
            return None
        if isinstance(value, (list, tuple)):
            value = ",".join(str(x) for x in value)
        text = str(value)
        return text if text != "" else None

    # -- 写 ------------------------------------------------------------
    def save(self, cfg):
        """写入一份配置，返回 `(ok, message)`。"""
        try:
            text_items = ",".join(cfg.items)
            self.settings.setValue(_KEY_ITEMS, text_items)
            self.settings.setValue(_KEY_RES_REL_TOL, float(cfg.res_rel_tol))
            self.settings.setValue(_KEY_GRID_ABS_TOL, float(cfg.grid_abs_tol))
            self.settings.setValue(_KEY_AUTO_RECHECK, bool(cfg.auto_recheck))
            self.settings.setValue(
                _KEY_SAVED_AT, datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
        except Exception as exc:     # noqa: BLE001 - 配置写失败不该中断检查
            return False, "配置保存失败：{}".format(exc)
        try:
            self.settings.sync()
        except Exception:            # noqa: BLE001 # nosec B110 - 同步失败不影响内存值
            pass
        return True, "检查配置已保存，下次打开插件会自动恢复。"

    def reset(self):
        """清除本插件的全部配置键。返回 `(ok, message)`。"""
        try:
            for key in _ALL_KEYS:
                self.settings.remove(key)
            self.settings.sync()
        except Exception as exc:     # noqa: BLE001
            return False, "恢复默认设置失败：{}".format(exc)
        return True, "已恢复默认检查配置（不会影响原始数据）。"


def _as_bool(value, fallback):
    if isinstance(value, bool):
        return value
    text = str(value).strip().lower()
    if text in ("1", "true", "yes", "on"):
        return True
    if text in ("0", "false", "no", "off"):
        return False
    return fallback


def config_from_ui(items, res_rel_tol, grid_abs_tol, auto_recheck=True):
    """从界面控件值构造 SavedConfig，做过钳位与类型收敛。

    单独拆出来是为了让界面层不直接依赖 `_clamp` 这类内部函数，
    同时给测试留一个纯函数入口。
    """
    chosen = set(items or [])
    ordered = [key for key, _label in CHECK_ITEMS if key in chosen]
    return SavedConfig(
        items=ordered,
        res_rel_tol=_clamp(res_rel_tol, _RES_REL_TOL_RANGE, DEFAULT_RES_REL_TOL),
        grid_abs_tol=_clamp(grid_abs_tol, _GRID_ABS_TOL_RANGE,
                            DEFAULT_GRID_ABS_TOL),
        auto_recheck=bool(auto_recheck),
    )
