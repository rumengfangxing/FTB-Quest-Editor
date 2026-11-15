# -*- coding: utf-8 -*-
"""
FTB Quests 附属模组数据（Addon Data）通用读取层
================================================

设计目标：**不认识任何具体的附属模组**。

FTB Quests 生态里的附属（Quest Enhance、Quest Clusters、Various Titles…）以及
未来任何一个新附属，与任务书交互的方式无非两种：

  A. 往章节 / data.snbt 里**塞自定义顶层字段**（如 `quest_enhance_decorative_lines`）
  B. 在 `config/ftbquests/quests/` 下**开自己的子目录**存数据
     （如 `quest_clusters/editor/book.snbt`）

本模块对这两种情况都做**结构发现**，而不是维护一张"我认识哪些模组"的名单：

  * 字段发现：用「FTB Quests 原生字段白名单」做差集，多出来的键就是附属字段。
    新附属加了新字段，这里零改动就能看见。
  * 目录发现：`quests/` 下除 `chapters/`、`reward_tables/` 外的子目录，一律视为附属数据区。

这样工具对任何整合包、任何附属都成立，不会因为某个模组改名或没装而失效。

⚠️ 本模块**只读**。附属数据格式归各附属所有，本工具不代它写回；
   需要写的地方由调用方显式指定（当前实现中无写入口）。
"""

import os
import json
from typing import Dict, List, Any, Optional

try:
    from .snbt import parse, serialize
except ImportError:
    from snbt import parse, serialize


# ---------------------------------------------------------------------------
# FTB Quests 原生字段白名单
# ---------------------------------------------------------------------------
# 白名单外的顶层键 = 附属模组塞进来的自定义数据。
# 名单只描述"原版 FTB Quests 有什么"，不描述"哪个附属有什么"，
# 因此新增附属无需修改本文件。
FTB_CHAPTER_KEYS = {
    "id", "filename", "title", "icon", "group", "order_index",
    "default_quest_shape", "default_hide_dependency_lines", "autofocus_id",
    "images", "quests", "quest_links",
    # 部分版本存在 / 兼容性字段
    "disable_quest_links", "progression_mode", "hide_from_quest_book",
}

FTB_DATA_KEYS = {
    "version", "default_autoclaim_rewards", "default_consume_items",
    "default_quest_disable_jei", "default_quest_shape", "default_reward_team",
    "detection_delay", "disable_gui", "drop_book_on_death", "drop_loot_crates",
    "emergency_items_cooldown", "grid_scale", "hide_excluded_quests",
    "lock_message", "loot_crate_no_drop", "pause_game", "progression_mode",
    "show_lock_icons", "title", "emergency_items",
}

# 已知的标准子目录（不算附属数据区）
RESERVED_SUBDIRS = {"chapters", "reward_tables"}

# 单文件读取上限，防止误扫到大文件
MAX_PARSE_BYTES = 4 * 1024 * 1024


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------

def _looks_like_snbt(text: str) -> bool:
    """
    粗筛文件是否**在语法上可能**是 SNBT。

    为什么需要它：本项目解析器是宽容的（为了容错真实任务书里的各种写法），
    但这也意味着畸形输入 `{ this is not snbt ]]` 不会报错，而是被"解析"成
    `{'this': 'is', 'not': 'snbt', '': ''}` —— 一个看起来合法、实则毫无意义的 dict。
    光靠「结果是 dict/list」无法识别这种垃圾。

    这里做**结构前置校验**：去掉注释与 BOM 后，首个非空字符必须是 `{` 或 `[`，
    且末尾闭合字符与首字符匹配。SNBT 的顶层结构只有这两种，够用且不误伤。
    """
    s = text.lstrip("\ufeff")
    # 去掉整行注释
    lines = [ln for ln in s.splitlines() if not ln.strip().startswith(("//", "#"))]
    body = "\n".join(lines).strip()
    if not body:
        return False
    if body[0] not in "[{":
        return False
    # 简单括号配平（忽略引号内的括号，够用）
    pairs = {"{": "}", "[": "]"}
    stack = []
    in_str = None
    esc = False
    for ch in body:
        if in_str:
            if esc:
                esc = False
            elif ch == "\\":
                esc = True
            elif ch == in_str:
                in_str = None
            continue
        if ch in ("\"", "'"):
            in_str = ch
        elif ch in "[{":
            stack.append(ch)
        elif ch in "]}":
            if not stack or pairs[stack.pop()] != ch:
                return False
    return not stack


def _safe_parse_file(path: str) -> Any:
    """
    解析单个 snbt 文件；**解析不出像样结构就返回 None**（不抛异常）。

    两道关：
      1. `_looks_like_snbt` 结构前置校验 —— 挡住畸形文件被"宽容解析"成垃圾 dot
      2. 结果必须是 dict / list（SNBT 只有这两种顶层结构）
    """
    try:
        if os.path.getsize(path) > MAX_PARSE_BYTES:
            return None
        with open(path, "r", encoding="utf-8-sig") as f:   # utf-8-sig 顺手吃掉 BOM
            text = f.read()
    except Exception:
        return None

    if not _looks_like_snbt(text):
        return None
    try:
        parsed = parse(text)
    except Exception:
        return None
    if isinstance(parsed, (dict, list)):
        return parsed
    return None


def _jsonable(obj: Any) -> Any:
    """SNBT 类型（SNBTDouble/Long/Byte…都继承自 float/int）转成 JSON 可序列化的结构"""
    if isinstance(obj, dict):
        return {str(k): _jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_jsonable(v) for v in obj]
    if isinstance(obj, bool) or obj is None or isinstance(obj, str):
        return obj
    if isinstance(obj, float):
        # 整数值的 double 保持 double 语义，但 JSON 里就是 number
        return float(obj)
    if isinstance(obj, int):
        return int(obj)
    return str(obj)


# ---------------------------------------------------------------------------
# 一、字段级发现（往任务书里塞自定义键的附属）
# ---------------------------------------------------------------------------

def find_extra_fields(obj: Dict[str, Any], known: set) -> Dict[str, Any]:
    """返回 obj 中所有不在白名单里的顶层键（即附属自定义字段）"""
    if not isinstance(obj, dict):
        return {}
    return {k: v for k, v in obj.items() if k not in known and not str(k).startswith("_")}


def _candidate_prefixes(key: str) -> List[str]:
    """列出字段名所有可能的前缀（按 `_` 切分，取前 k 段，k=1..n-1）"""
    parts = str(key).split("_")
    return ["_".join(parts[:k]) for k in range(1, len(parts))]


def group_fields_by_prefix(fields: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """
    按「**有证据的**共同前缀」归并附属字段。

    ⚠️ 为什么不能简单地按第一段或最后一段切（两个都试过，都是错的）：
       - `rsplit("_", 1)`（取末段之前）：`quest_enhance_chapter_background`
         会被切成 `quest_enhance_chapter`，同模组字段被拆散。
       - `split("_", 1)[0]`（取首段）：modid 本身含下划线时（`quest_enhance`、
         `quest_clusters`）会被切成 `quest`，反而把**不同模组**混到一起。
       根本原因：字段名里没有可靠的分隔符来界定 modid 边界。

       所以改为**只认证据**：某前缀被 ≥2 个字段共享，才作为一个分组；
       孤立的字段不猜归属，统一放进 `_other`。
       这样宁可少分组，也不会把不同模组的字段混为一谈。

    :return: {前缀或 "_other": {字段名: 值}}
    """
    keys = list(fields.keys())

    # 统计每个候选前缀的支持度
    support: Dict[str, int] = {}
    for k in keys:
        for p in _candidate_prefixes(k):
            support[p] = support.get(p, 0) + 1

    # 优先长前缀（更精确），支持度 ≥2 才采用
    ranked = sorted(
        ((p, c) for p, c in support.items() if c >= 2),
        key=lambda pc: (-len(pc[0].split("_")), -pc[1]),
    )

    out: Dict[str, Dict[str, Any]] = {}
    assigned = set()
    for prefix, _cnt in ranked:
        members = [k for k in keys if k.startswith(prefix + "_") and k not in assigned]
        if len(members) < 2:
            continue
        out.setdefault(prefix, {})
        for m in members:
            out[prefix][m] = fields[m]
            assigned.add(m)

    for k in keys:
        if k not in assigned:
            out.setdefault("_other", {})[k] = fields[k]
    return out


def scan_chapter_fields(chapters: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """
    扫描全部章节 + data.snbt，汇总附属字段。

    :param chapters: {chapter_key: chapter_dict}（QuestManager.chapters）
    :return: {
        "prefixes": {前缀: {字段名: 出现次数}},
        "chapters": {章节key: {字段名: 值}},
        "total_hits": int,
    }
    """
    prefix_counts: Dict[str, Dict[str, int]] = {}
    per_chapter: Dict[str, Dict[str, Any]] = {}
    total = 0

    for ch_key, ch in chapters.items():
        extra = find_extra_fields(ch, FTB_CHAPTER_KEYS)
        # 剔除工具内部字段
        extra = {k: v for k, v in extra.items() if not str(k).startswith("_")}
        if not extra:
            continue
        per_chapter[ch_key] = _jsonable(extra)
        total += len(extra)
        for prefix, kv in group_fields_by_prefix(extra).items():
            bucket = prefix_counts.setdefault(prefix, {})
            for field_name in kv:
                bucket[field_name] = bucket.get(field_name, 0) + 1

    return {
        "prefixes": prefix_counts,
        "chapters": per_chapter,
        "total_hits": total,
    }


# ---------------------------------------------------------------------------
# 二、目录级发现（在 quests/ 下开子目录的附属）
# ---------------------------------------------------------------------------

def discover_data_dirs(quests_dir: str) -> List[str]:
    """列出 quests/ 下所有非标准子目录（附属数据区）"""
    if not os.path.isdir(quests_dir):
        return []
    found = []
    for name in sorted(os.listdir(quests_dir)):
        full = os.path.join(quests_dir, name)
        if not os.path.isdir(full):
            continue
        if name in RESERVED_SUBDIRS or name.startswith("."):
            continue
        found.append(name)
    return found


def is_addon_path(path: str, quests_dir: str) -> bool:
    """
    判断某个文件是否位于**附属数据目录**内（即不属于 FTB Quests 原生结构）。

    本工具对这些文件是**只读**的：不解析为章节、不写回、不生成 .bak。
    数据格式归各附属自己所有，代它写回只会破坏它。
    """
    try:
        abs_p = os.path.abspath(path)
        abs_q = os.path.abspath(quests_dir)
        rel = os.path.relpath(abs_p, abs_q)
    except (ValueError, OSError):
        return False
    if rel.startswith(".."):
        return False
    first = rel.replace("\\", "/").split("/")[0]
    return first in discover_data_dirs(abs_q)


def scan_data_dir(dir_path: str, max_files: int = 500) -> Dict[str, Any]:
    """
    递归读取一个附属数据目录下的全部 .snbt 文件。

    :return: {
        "path": 绝对路径,
        "files": {相对路径: 解析结果},
        "file_count": int,
        "bytes": int,
        "errors": [相对路径...],
    }
    """
    result = {
        "path": os.path.abspath(dir_path),
        "files": {},
        "file_count": 0,
        "bytes": 0,
        "errors": [],
    }
    if not os.path.isdir(dir_path):
        return result

    for root, dirs, files in os.walk(dir_path):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        for fn in sorted(files):
            if not fn.endswith(".snbt"):
                continue
            if result["file_count"] >= max_files:
                return result
            full = os.path.join(root, fn)
            rel = os.path.relpath(full, dir_path).replace("\\", "/")
            try:
                result["bytes"] += os.path.getsize(full)
            except OSError:
                pass
            parsed = _safe_parse_file(full)
            if parsed is None:
                result["errors"].append(rel)
                continue
            result["files"][rel] = _jsonable(parsed)
            result["file_count"] += 1
    return result


def scan_all_addon_dirs(quests_dir: str) -> Dict[str, Any]:
    """扫描全部附属数据目录"""
    out = {}
    for name in discover_data_dirs(quests_dir):
        out[name] = scan_data_dir(os.path.join(quests_dir, name))
    return out


# ---------------------------------------------------------------------------
# 三、统一入口
# ---------------------------------------------------------------------------

def collect_addon_data(quests_dir: str, chapters: Dict[str, Dict[str, Any]],
                       data_snbt: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """
    一次性汇总「附属在任务书里留下的所有痕迹」，供 API/前端消费。

    :param quests_dir: config/ftbquests/quests
    :param chapters:   QuestManager.chapters
    :param data_snbt:  data.snbt 解析结果
    :return: {
        "fields":  字段级发现结果（见 scan_chapter_fields）,
        "data_fields": data.snbt 里的附属字段,
        "dirs":    目录级发现结果（见 scan_all_addon_dirs）,
        "summary": 给 UI 一句话用的概览,
    }
    """
    fields = scan_chapter_fields(chapters)

    data_extra = {}
    if isinstance(data_snbt, dict):
        data_extra = {k: v for k, v in find_extra_fields(data_snbt, FTB_DATA_KEYS).items()
                      if not str(k).startswith("_")}

    dirs = scan_all_addon_dirs(quests_dir)

    prefixes = sorted(p for p in fields["prefixes"].keys() if p != "_other")
    other = fields["prefixes"].get("_other", {}) or {}
    summary_parts = []
    if prefixes:
        summary_parts.append("任务书内嵌字段: " + "、".join(prefixes))
    if other:
        # _other 说明：前缀无法唯一归属到某个模组，直接列字段名比列 "_other" 有用
        names = sorted(other.keys())
        shown = "、".join(names[:3]) + ("…" if len(names) > 3 else "")
        summary_parts.append(f"其它附属字段 {len(names)} 个（{shown}）")
    if data_extra:
        summary_parts.append(f"data.snbt 附属字段 {len(data_extra)} 个")
    if dirs:
        summary_parts.append("数据目录: " + "、".join(
            f"{k}({v['file_count']})" for k, v in dirs.items()))
    if not summary_parts:
        summary_parts.append("未发现附属数据")

    return {
        "fields": fields,
        "data_fields": _jsonable(data_extra),
        "dirs": dirs,
        "summary": "；".join(summary_parts),
    }


if __name__ == "__main__":
    # 手工自检：python addon_data.py <整合包根目录>
    import sys
    if len(sys.argv) < 2:
        print("用法: python addon_data.py <整合包根目录>")
        raise SystemExit(1)
    from quest_manager import QuestManager
    qm = QuestManager(sys.argv[1])
    res = collect_addon_data(qm.quests_dir, qm.chapters, qm.data)
    print(json.dumps(res, ensure_ascii=False, indent=2)[:4000])
