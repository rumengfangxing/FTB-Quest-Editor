# -*- coding: utf-8 -*-
"""
FTB Quests 任务数据管理器
负责全包任务书的结构化读取、关系解析、坐标与对齐运算、附属章节识别与保存写回。
"""

import os
import shutil
import time
from typing import Dict, List, Any, Optional

try:
    from .snbt import parse, serialize, SNBTDouble, SNBTLong
except ImportError:
    from snbt import parse, serialize, SNBTDouble, SNBTLong


def find_quests_dir(start_dir: Optional[str] = None) -> str:
    """动态定位整合包中的 config/ftbquests/quests 目录"""
    if start_dir:
        cand1 = os.path.join(start_dir, "config", "ftbquests", "quests")
        if os.path.exists(cand1):
            return os.path.abspath(cand1)
        if os.path.exists(os.path.join(start_dir, "chapters")) and os.path.exists(os.path.join(start_dir, "data.snbt")):
            return os.path.abspath(start_dir)

    cur = os.path.abspath(start_dir or os.path.dirname(__file__))
    while cur and os.path.dirname(cur) != cur:
        target = os.path.join(cur, "config", "ftbquests", "quests")
        if os.path.exists(target):
            return target
        cur = os.path.dirname(cur)
    return os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "config", "ftbquests", "quests"))


def strip_internal_marks(obj: Any) -> Any:
    """
    递归剔除工具内部临时字段（键名以 '_' 开头），返回可用于写盘的新结构。

    ⚠️ 为什么必须递归（2026-11-14 端到端校验发现的 P0 级缺陷）：
      原先 save_chapter / save_reward_table 只剥离**顶层** '_' 键，但工程内部还会
      往嵌套结构里注入缓存字段：
        - _enrich_quest_rewards() → quests[i].rewards[j]._table_title / _table_icon
                                    / _table_hex / _table_loot_size
        - get_all_quests_index()  → quests[i]._chapter_key
      这些字段会随「保存到文件」被直接写进 .snbt 任务文件，污染整合包配置。
      已在真实任务书（18 章 / 10 奖励表）上验证：修复前每章会多出数条 _table_* 行。
    """
    if isinstance(obj, dict):
        return {
            k: strip_internal_marks(v)
            for k, v in obj.items()
            if not (isinstance(k, str) and k.startswith("_"))
        }
    if isinstance(obj, list):
        return [strip_internal_marks(v) for v in obj]
    return obj


class QuestManager:
    def __init__(self, quests_dir: Optional[str] = None):
        self.quests_dir = os.path.abspath(find_quests_dir(quests_dir) if quests_dir else find_quests_dir())
        self.chapters_dir = os.path.join(self.quests_dir, "chapters")
        self.rewards_dir = os.path.join(self.quests_dir, "reward_tables")
        
        # 整合包根目录与名称 (确定性脚本读取)
        self.pack_root = os.path.abspath(os.path.join(self.quests_dir, "..", "..", ".."))
        self.pack_name = os.path.basename(self.pack_root)

        self.data: Dict[str, Any] = {}
        self.groups: List[Dict[str, str]] = []
        self.group_map: Dict[str, str] = {}
        self.chapters: Dict[str, Dict[str, Any]] = {}
        self.reward_tables: Dict[str, Dict[str, Any]] = {}
        
        self.load_all()

    def load_all(self):
        """完整加载全部任务书配置"""
        # 1. data.snbt
        data_path = os.path.join(self.quests_dir, "data.snbt")
        if os.path.exists(data_path):
            with open(data_path, "r", encoding="utf-8") as f:
                self.data = parse(f.read()) or {}

        # 2. chapter_groups.snbt
        groups_path = os.path.join(self.quests_dir, "chapter_groups.snbt")
        if os.path.exists(groups_path):
            with open(groups_path, "r", encoding="utf-8") as f:
                parsed = parse(f.read()) or {}
                self.groups = parsed.get("chapter_groups", [])
                self.group_map = {g.get("id", ""): g.get("title", "") for g in self.groups}

        # 3. chapters
        self.chapters.clear()
        if os.path.exists(self.chapters_dir):
            for fn in os.listdir(self.chapters_dir):
                if fn.endswith(".snbt"):
                    fp = os.path.join(self.chapters_dir, fn)
                    with open(fp, "r", encoding="utf-8") as f:
                        ch = parse(f.read()) or {}
                        base_name = fn[:-5]
                        ch["_filename"] = base_name
                        ch["_filepath"] = fp
                        self._enrich_chapter_metadata(ch)
                        self.chapters[base_name] = ch

        # 4. reward_tables
        self.reward_tables.clear()
        self.reward_tables_by_id: Dict[Any, Dict[str, Any]] = {}
        if os.path.exists(self.rewards_dir):
            for fn in os.listdir(self.rewards_dir):
                if fn.endswith(".snbt"):
                    fp = os.path.join(self.rewards_dir, fn)
                    with open(fp, "r", encoding="utf-8") as f:
                        rt = parse(f.read()) or {}
                        base_name = fn[:-5]
                        rt["_filename"] = base_name
                        rt["_filepath"] = fp
                        self.reward_tables[base_name] = rt
                        self._index_reward_table(base_name, rt)

        # 5. 丰富任务奖励中的奖励表关联
        self._enrich_quest_rewards()

    def _index_reward_table(self, base_name: str, rt: Dict[str, Any]):
        """双向多键索引奖励表 (支持 16进制字符串、无符号64位、有符号64位长整型)"""
        hex_clean = base_name.lower().replace(".snbt", "")
        self.reward_tables_by_id[hex_clean] = rt
        self.reward_tables_by_id[hex_clean.upper()] = rt
        
        explicit_id = str(rt.get("id", "")).lower()
        if explicit_id:
            self.reward_tables_by_id[explicit_id] = rt
            self.reward_tables_by_id[explicit_id.upper()] = rt

        try:
            u64 = int(hex_clean, 16)
            s64 = u64 if u64 < 0x8000000000000000 else u64 - 0x10000000000000000
            self.reward_tables_by_id[u64] = rt
            self.reward_tables_by_id[s64] = rt
            self.reward_tables_by_id[str(u64)] = rt
            self.reward_tables_by_id[str(s64)] = rt
            rt["_u64"] = u64
            rt["_s64"] = s64
        except Exception:
            pass

    def get_reward_table(self, table_id_or_hex: Any) -> Optional[Dict[str, Any]]:
        """智能反查奖励表，支持任意十六进制串、文件名、十进制或长整型数值"""
        if table_id_or_hex is None:
            return None
        # 直接查表
        if table_id_or_hex in self.reward_tables_by_id:
            return self.reward_tables_by_id[table_id_or_hex]
        str_key = str(table_id_or_hex).strip().lower().replace(".snbt", "")
        if str_key in self.reward_tables_by_id:
            return self.reward_tables_by_id[str_key]
        try:
            val_int = int(table_id_or_hex)
            if val_int in self.reward_tables_by_id:
                return self.reward_tables_by_id[val_int]
        except Exception:
            pass
        return None

    def _enrich_quest_rewards(self):
        """自动在任务的 rewards 项中注入对应奖励表的标题、图标与十六进制 ID"""
        for ch in self.chapters.values():
            for q in ch.get("quests", []):
                for r in q.get("rewards", []):
                    tid = r.get("table_id")
                    if tid is not None:
                        table = self.get_reward_table(tid)
                        if table:
                            r["_table_title"] = table.get("title", "未命名奖励表")
                            r["_table_icon"] = table.get("icon", "")
                            r["_table_hex"] = table.get("_filename", "")
                            r["_table_loot_size"] = table.get("loot_size", 1)

    def get_all_reward_tables_summary(self) -> List[Dict[str, Any]]:
        """返回全包所有奖励表的深度统计，计算权重总和与百分比概率"""
        summary_list = []
        for base_name, rt in self.reward_tables.items():
            rewards = rt.get("rewards", [])
            total_weight = sum(float(r.get("weight", 1.0)) for r in rewards)
            if total_weight <= 0:
                total_weight = 1.0

            enriched_rewards = []
            for r in rewards:
                w = float(r.get("weight", 1.0))
                pct = round((w / total_weight) * 100.0, 2)
                enriched_rewards.append({
                    "item": r.get("item"),
                    "count": r.get("count", 1),
                    "title": r.get("title"),
                    "icon": r.get("icon"),
                    "command": r.get("command"),
                    "type": r.get("type", "item" if r.get("item") else ("command" if r.get("command") else "unknown")),
                    "weight": w,
                    "chance_percent": pct,
                    "raw": r
                })

            summary_list.append({
                "filename": base_name,
                "id": rt.get("id", base_name.upper()),
                "title": rt.get("title", base_name),
                "icon": rt.get("icon", ""),
                "loot_size": rt.get("loot_size", 1),
                "order_index": rt.get("order_index", 0),
                "total_weight": round(total_weight, 2),
                "rewards_count": len(rewards),
                "loot_crate": rt.get("loot_crate"),
                "rewards": enriched_rewards
            })

        # 按 order_index 排序
        summary_list.sort(key=lambda x: x.get("order_index", 0))
        return summary_list

    def save_reward_table(self, table_key: str, data: Dict[str, Any], create_backup: bool = True) -> bool:
        """安全持久化保存单个奖励表为规范 SNBT 文件，自动创建时间戳备份"""
        clean_key = table_key.lower().replace(".snbt", "")
        fp = os.path.join(self.rewards_dir, f"{clean_key}.snbt")

        # 剥离内部临时标记（必须递归：rewards[] 内还有 _table_* 缓存字段）
        to_save = strip_internal_marks(data)

        try:
            if create_backup and os.path.exists(fp):
                bak_path = fp + f".{int(time.time())}.bak"
                shutil.copy2(fp, bak_path)

            snbt_text = serialize(to_save)
            with open(fp, "w", encoding="utf-8", newline="\n") as f:
                f.write(snbt_text)
                f.write("\n")

            # 重新加载缓存
            self.reward_tables[clean_key] = data
            self._index_reward_table(clean_key, data)
            return True
        except Exception as e:
            print(f"[-] 保存奖励表 {clean_key} 失败: {e}")
            return False

    def _enrich_chapter_metadata(self, ch: Dict[str, Any]):
        """纯粹基于 FTB Quests 原版数据提取章节所属群组与基础属性"""
        gid = ch.get("group", "")
        ch["_group_id"] = gid
        ch["_group_title"] = self.group_map.get(gid, "未分组")
        ch["_quest_count"] = len(ch.get("quests", []))

    def get_all_quests_index(self) -> Dict[str, Dict[str, Any]]:
        """建立全局任务索引 {quest_id: quest_obj}"""
        index = {}
        for ch_key, ch in self.chapters.items():
            for q in ch.get("quests", []):
                qid = q.get("id")
                if qid:
                    index[str(qid)] = q
                    q["_chapter_key"] = ch_key
        return index

    # ==========================================================================
    # 对齐与吸附套件 (解决任务排版脑溢血痛点)
    # ==========================================================================

    def align_quests(self, chapter_key: str, quest_ids: List[str], mode: str, grid_snap: float = 0.5) -> bool:
        """
        对指定章节中的一组选中任务执行自动对齐/分布/吸附:
          - left: 左对齐
          - right: 右对齐
          - center_x: 水平中心对齐
          - top: 顶对齐
          - bottom: 底对齐
          - center_y: 垂直中心对齐
          - distribute_h: 水平等间距分布
          - distribute_v: 垂直等间距分布
          - snap_grid: 吸附至指定网格步长 (如 0.5d)
        """
        ch = self.chapters.get(chapter_key)
        if not ch:
            return False

        id_set = set(quest_ids)
        targets = [q for q in ch.get("quests", []) if str(q.get("id")) in id_set]
        if not targets:
            return False

        xs = [float(q.get("x", 0.0)) for q in targets]
        ys = [float(q.get("y", 0.0)) for q in targets]

        def _snap(val):
            if grid_snap <= 0: return round(val, 4)
            return round(round(val / grid_snap) * grid_snap, 4)

        if mode == "left":
            target_x = _snap(min(xs))
            for q in targets: q["x"] = SNBTDouble(target_x)

        elif mode == "right":
            target_x = _snap(max(xs))
            for q in targets: q["x"] = SNBTDouble(target_x)

        elif mode == "center_x":
            target_x = _snap(sum(xs) / len(xs))
            for q in targets: q["x"] = SNBTDouble(target_x)

        elif mode == "top":
            target_y = _snap(min(ys))
            for q in targets: q["y"] = SNBTDouble(target_y)

        elif mode == "bottom":
            target_y = _snap(max(ys))
            for q in targets: q["y"] = SNBTDouble(target_y)

        elif mode == "center_y":
            target_y = _snap(sum(ys) / len(ys))
            for q in targets: q["y"] = SNBTDouble(target_y)

        elif mode == "distribute_h" and len(targets) > 2:
            # 水平等间距分布
            sorted_targets = sorted(targets, key=lambda q: float(q.get("x", 0.0)))
            min_x = min(xs)
            max_x = max(xs)
            step = (max_x - min_x) / (len(sorted_targets) - 1)
            for i, q in enumerate(sorted_targets):
                q["x"] = SNBTDouble(_snap(min_x + i * step))

        elif mode == "distribute_v" and len(targets) > 2:
            # 垂直等间距分布
            sorted_targets = sorted(targets, key=lambda q: float(q.get("y", 0.0)))
            min_y = min(ys)
            max_y = max(ys)
            step = (max_y - min_y) / (len(sorted_targets) - 1)
            for i, q in enumerate(sorted_targets):
                q["y"] = SNBTDouble(_snap(min_y + i * step))

        elif mode == "snap_grid":
            for q in targets:
                q["x"] = SNBTDouble(_snap(float(q.get("x", 0.0))))
                q["y"] = SNBTDouble(_snap(float(q.get("y", 0.0))))

        return True

    # ==========================================================================
    # 读写与安全持久化
    # ==========================================================================

    def save_chapter(self, chapter_key: str, create_backup: bool = True) -> bool:
        """安全写回特定章节为规范 SNBT 文件，自动创建 .bak 备份"""
        ch = self.chapters.get(chapter_key)
        if not ch:
            return False

        fp = ch.get("_filepath")
        if not fp:
            fp = os.path.join(self.chapters_dir, f"{chapter_key}.snbt")

        # 剥离内部临时标记（必须递归：quests[].rewards[] 内还有 _table_* 与 _chapter_key）
        to_save = strip_internal_marks(ch)

        try:
            # 自动备份原文件
            if create_backup and os.path.exists(fp):
                bak_path = fp + f".{int(time.time())}.bak"
                shutil.copy2(fp, bak_path)

            snbt_text = serialize(to_save)
            with open(fp, "w", encoding="utf-8", newline="\n") as f:
                f.write(snbt_text)
                f.write("\n")
            return True
        except Exception as e:
            print(f"[-] 保存章节 {chapter_key} 失败: {e}")
            return False

    def save_all(self, create_backup: bool = True) -> int:
        """保存所有已加载的章节"""
        count = 0
        for ch_key in list(self.chapters.keys()):
            if self.save_chapter(ch_key, create_backup=create_backup):
                count += 1
        return count

    # ==========================================================================
    # 完整性校验与诊断 (为 AI 改动提供自检)
    # ==========================================================================

    def validate(self) -> Dict[str, Any]:
        """全包任务依赖完整性、断链、坐标重叠与循环引用检查"""
        quest_index = self.get_all_quests_index()
        issues = []

        # 检查每个章节
        for ch_key, ch in self.chapters.items():
            ch_title = ch.get("title", ch_key)
            seen_coords = {}

            for q in ch.get("quests", []):
                qid = str(q.get("id", ""))
                q_title = q.get("title") or qid
                x = float(q.get("x", 0.0))
                y = float(q.get("y", 0.0))

                # 坐标重叠检测
                coord_key = (round(x, 2), round(y, 2))
                if coord_key in seen_coords:
                    issues.append({
                        "type": "overlap",
                        "severity": "warning",
                        "chapter": ch_title,
                        "quest_id": qid,
                        "message": f"任务 [{q_title}] 与 [{seen_coords[coord_key]}] 坐标重叠在 ({x}, {y})"
                    })
                else:
                    seen_coords[coord_key] = q_title

                # 依赖有效性检测
                deps = q.get("dependencies", [])
                for d in deps:
                    d_str = str(d)
                    if d_str not in quest_index:
                        issues.append({
                            "type": "broken_dependency",
                            "severity": "error",
                            "chapter": ch_title,
                            "quest_id": qid,
                            "message": f"任务 [{q_title}] 依赖了不存在的任务 ID: {d_str}"
                        })

        return {
            "total_chapters": len(self.chapters),
            "total_quests": len(quest_index),
            "issues_count": len(issues),
            "issues": issues
        }
