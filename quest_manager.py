# -*- coding: utf-8 -*-
"""
FTB Quests 任务数据管理器
负责全包任务书的结构化读取、关系解析、坐标与对齐运算、Quest Clusters 集成、CRUD 编辑与保存写回。
"""

import os
import secrets
import shutil
import time
from typing import Dict, List, Any, Optional, Tuple

try:
    from .snbt import parse, serialize, SNBTDouble, SNBTLong, SNBTFloat, SNBTByte
    from .quest_clusters import QuestClustersManager, normalize_hex_id
except ImportError:
    from snbt import parse, serialize, SNBTDouble, SNBTLong, SNBTFloat, SNBTByte
    from quest_clusters import QuestClustersManager, normalize_hex_id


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
        self.reward_tables_by_id: Dict[Any, Dict[str, Any]] = {}
        self.clusters_manager = QuestClustersManager(self.quests_dir)

        self.load_all()

    def load_all(self):
        """完整加载全部任务书配置与 Quest Clusters 数据"""
        # 1. data.snbt
        data_path = os.path.join(self.quests_dir, "data.snbt")
        if os.path.exists(data_path):
            with open(data_path, "r", encoding="utf-8-sig") as f:
                self.data = parse(f.read()) or {}

        # 2. chapter_groups.snbt
        groups_path = os.path.join(self.quests_dir, "chapter_groups.snbt")
        if os.path.exists(groups_path):
            with open(groups_path, "r", encoding="utf-8-sig") as f:
                parsed = parse(f.read()) or {}
                self.groups = parsed.get("chapter_groups", [])
                self.group_map = {g.get("id", ""): g.get("title", "") for g in self.groups}

        # 3. chapters
        self.chapters.clear()
        if os.path.exists(self.chapters_dir):
            for fn in sorted(os.listdir(self.chapters_dir)):
                if fn.endswith(".snbt"):
                    fp = os.path.join(self.chapters_dir, fn)
                    with open(fp, "r", encoding="utf-8-sig") as f:
                        ch = parse(f.read()) or {}
                        base_name = fn[:-5]
                        ch["_filename"] = base_name
                        ch["_filepath"] = fp
                        self._enrich_chapter_metadata(ch)
                        self.chapters[base_name] = ch

        # 4. reward_tables
        self.reward_tables.clear()
        self.reward_tables_by_id = {}
        if os.path.exists(self.rewards_dir):
            for fn in sorted(os.listdir(self.rewards_dir)):
                if fn.endswith(".snbt"):
                    fp = os.path.join(self.rewards_dir, fn)
                    with open(fp, "r", encoding="utf-8-sig") as f:
                        rt = parse(f.read()) or {}
                        base_name = fn[:-5]
                        rt["_filename"] = base_name
                        rt["_filepath"] = fp
                        self.reward_tables[base_name] = rt
                        self._index_reward_table(base_name, rt)

        # 5. 丰富任务奖励中的奖励表关联
        self._enrich_quest_rewards()

        # 6. 加载 Quest Clusters 附属数据
        self.clusters_manager = QuestClustersManager(self.quests_dir)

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

        summary_list.sort(key=lambda x: x.get("order_index", 0))
        return summary_list

    def save_reward_table(self, table_key: str, data: Dict[str, Any], create_backup: bool = True) -> bool:
        """安全持久化保存单个奖励表为规范 SNBT 文件，自动创建时间戳备份"""
        clean_key = table_key.lower().replace(".snbt", "")
        fp = os.path.join(self.rewards_dir, f"{clean_key}.snbt")
        os.makedirs(self.rewards_dir, exist_ok=True)
        to_save = strip_internal_marks(data)

        try:
            if create_backup and os.path.exists(fp):
                bak_path = fp + f".{int(time.time())}.bak"
                shutil.copy2(fp, bak_path)

            snbt_text = serialize(to_save)
            with open(fp, "w", encoding="utf-8", newline="\n") as f:
                f.write(snbt_text)
                f.write("\n")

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

    def generate_hex_id(self) -> str:
        """生成不与现有章节、任务、任务集、奖励表冲突的 16 位大写十六进制 ID"""
        used = set(self.chapters.keys())
        for ch in self.chapters.values():
            if ch.get("id"):
                used.add(str(ch["id"]).upper())
            for q in ch.get("quests", []):
                if q.get("id"):
                    used.add(str(q["id"]).upper())
                for t in q.get("tasks", []):
                    if t.get("id"):
                        used.add(str(t["id"]).upper())
                for r in q.get("rewards", []):
                    if r.get("id"):
                        used.add(str(r["id"]).upper())
            for ql in ch.get("quest_links", []):
                if ql.get("id"):
                    used.add(str(ql["id"]).upper())
        for cid in self.clusters_manager.get_cluster_index().keys():
            used.add(cid.upper())
        for rt_key in self.reward_tables.keys():
            used.add(rt_key.upper())

        for _ in range(1000):
            cand = secrets.token_hex(8).upper()
            # FTB Quests avoids leading 0 or negative signed 64-bit issues? Actually FTB allows 1..7FFFFFFFFFFFFFFF
            if cand[0] in "1234567" and cand not in used:
                return cand
        return secrets.token_hex(8).upper()

    def find_quest(self, quest_id: str) -> Tuple[Optional[str], Optional[Dict[str, Any]]]:
        """按 ID 查找任务，返回 (chapter_key, quest_dict)"""
        target = normalize_hex_id(quest_id)
        for ch_key, ch in self.chapters.items():
            for q in ch.get("quests", []):
                if normalize_hex_id(q.get("id")) == target or str(q.get("id")) == str(quest_id):
                    return ch_key, q
        return None, None

    def search_quests(self, query: str, chapter_key: Optional[str] = None, limit: int = 50) -> List[Dict[str, Any]]:
        """全文搜索任务标题、副标题、描述、目标物品与所属任务集"""
        q_lower = str(query or "").strip().lower()
        if not q_lower:
            return []
        results = []
        target_chapters = {chapter_key: self.chapters[chapter_key]} if (chapter_key and chapter_key in self.chapters) else self.chapters

        for ch_key, ch in target_chapters.items():
            ch_title = ch.get("title", ch_key)
            clusters = self.clusters_manager.get_clusters_for_chapter(ch_key, str(ch.get("id", "")))
            member_to_cluster: Dict[str, str] = {}
            for c in clusters:
                for m in c.get("members", []):
                    member_to_cluster[normalize_hex_id(m)] = c.get("title", "")

            for q in ch.get("quests", []):
                qid = str(q.get("id", ""))
                title = str(q.get("title", ""))
                subtitle = str(q.get("subtitle", ""))
                desc = q.get("description", [])
                desc_str = "\n".join(desc) if isinstance(desc, list) else str(desc)
                cluster_title = member_to_cluster.get(normalize_hex_id(qid), "")

                tasks_text = []
                for t in q.get("tasks", []):
                    if isinstance(t, dict):
                        it = t.get("item")
                        if isinstance(it, dict):
                            tasks_text.append(str(it.get("id", "")))
                        elif it:
                            tasks_text.append(str(it))
                        for k in ("title", "advancement", "entity", "dimension", "stage", "cluster"):
                            if t.get(k):
                                tasks_text.append(str(t[k]))

                haystack = " ".join([qid, title, subtitle, desc_str, cluster_title, " ".join(tasks_text)]).lower()
                if q_lower in haystack:
                    results.append({
                        "chapter_key": ch_key,
                        "chapter_title": ch_title,
                        "quest_id": qid,
                        "title": title,
                        "subtitle": subtitle,
                        "x": float(q.get("x", 0.0)),
                        "y": float(q.get("y", 0.0)),
                        "cluster": cluster_title or None,
                    })
                    if len(results) >= limit:
                        return results
        return results

    # ==========================================================================
    # 程序化 CRUD 接口（供 MCP Server 与 Web API 调用）
    # ==========================================================================

    def create_quest(
        self,
        chapter_key: str,
        quest_data: Dict[str, Any],
        save: bool = True,
        create_backup: bool = True,
    ) -> Dict[str, Any]:
        """在指定章节新建任务并确保 SNBT 类型正确"""
        ch = self.chapters.get(chapter_key)
        if not ch:
            raise ValueError(f"章节不存在: {chapter_key}")

        q = dict(quest_data)
        if not q.get("id"):
            q["id"] = self.generate_hex_id()
        else:
            q["id"] = normalize_hex_id(q["id"])

        q["x"] = SNBTDouble(float(q.get("x", 0.0)))
        q["y"] = SNBTDouble(float(q.get("y", 0.0)))
        if "size" in q and q["size"] is not None:
            q["size"] = SNBTDouble(float(q["size"]))

        # 为未填 ID 的 task / reward 自动补齐 16 位十六进制 ID
        if "tasks" in q and isinstance(q["tasks"], list):
            for t in q["tasks"]:
                if isinstance(t, dict) and not t.get("id"):
                    t["id"] = self.generate_hex_id()
        if "rewards" in q and isinstance(q["rewards"], list):
            for r in q["rewards"]:
                if isinstance(r, dict) and not r.get("id"):
                    r["id"] = self.generate_hex_id()

        ch.setdefault("quests", []).append(q)
        self._enrich_chapter_metadata(ch)
        if save:
            self.save_chapter(chapter_key, create_backup=create_backup)
        return q

    def update_quest(
        self,
        quest_id: str,
        updates: Dict[str, Any],
        save: bool = True,
        create_backup: bool = True,
    ) -> Tuple[str, Dict[str, Any]]:
        """增量更新任务字段并写回 SNBT（传入值为 None 的键将被移除）"""
        ch_key, q = self.find_quest(quest_id)
        if not ch_key or q is None:
            raise ValueError(f"任务不存在: {quest_id}")

        for k, v in updates.items():
            if k in ("id", "_chapter_key"):
                continue
            if v is None:
                q.pop(k, None)
            elif k in ("x", "y", "size"):
                q[k] = SNBTDouble(float(v))
            elif k == "tasks" and isinstance(v, list):
                for t in v:
                    if isinstance(t, dict) and not t.get("id"):
                        t["id"] = self.generate_hex_id()
                q[k] = v
            elif k == "rewards" and isinstance(v, list):
                for r in v:
                    if isinstance(r, dict) and not r.get("id"):
                        r["id"] = self.generate_hex_id()
                q[k] = v
            else:
                q[k] = v

        if save:
            self.save_chapter(ch_key, create_backup=create_backup)
        return ch_key, q

    def delete_quest(
        self,
        quest_id: str,
        cleanup_references: bool = True,
        save: bool = True,
        create_backup: bool = True,
    ) -> Dict[str, Any]:
        """删除指定任务，可选同时清理全包中指向该任务的依赖与任务集成员引用"""
        ch_key, q = self.find_quest(quest_id)
        if not ch_key or q is None:
            raise ValueError(f"任务不存在: {quest_id}")

        target_id = normalize_hex_id(q.get("id"))
        ch = self.chapters[ch_key]
        ch["quests"] = [item for item in ch.get("quests", []) if normalize_hex_id(item.get("id")) != target_id]
        self._enrich_chapter_metadata(ch)

        modified_chapters = {ch_key}
        removed_deps = 0
        removed_cluster_refs = 0

        if cleanup_references:
            for other_key, other_ch in self.chapters.items():
                changed = False
                for oq in other_ch.get("quests", []):
                    deps = oq.get("dependencies")
                    if isinstance(deps, list):
                        new_deps = [d for d in deps if normalize_hex_id(d) != target_id]
                        if len(new_deps) != len(deps):
                            removed_deps += len(deps) - len(new_deps)
                            if new_deps:
                                oq["dependencies"] = new_deps
                            else:
                                oq.pop("dependencies", None)
                            changed = True
                if changed:
                    modified_chapters.add(other_key)

            # 清理 quest_clusters 成员引用
            for ck, doc in list(self.clusters_manager.chapter_clusters.items()):
                clusters = doc.get("clusters", [])
                c_changed = False
                for c in clusters:
                    ms = c.get("members", [])
                    new_ms = [m for m in ms if normalize_hex_id(m) != target_id]
                    if len(new_ms) != len(ms):
                        removed_cluster_refs += len(ms) - len(new_ms)
                        c["members"] = new_ms
                        c_changed = True
                if c_changed and save:
                    self.clusters_manager.save_chapter_clusters(ck, clusters, create_backup=create_backup)

        if save:
            for mk in modified_chapters:
                self.save_chapter(mk, create_backup=create_backup)

        return {
            "deleted_quest_id": target_id,
            "chapter_key": ch_key,
            "removed_dependencies": removed_deps,
            "removed_cluster_refs": removed_cluster_refs,
        }

    def move_quests(
        self,
        chapter_key: str,
        moves: List[Dict[str, Any]],
        save: bool = True,
        create_backup: bool = True,
    ) -> int:
        """批量移动任务坐标：moves=[{id, x, y}] 或相对偏移 {id, dx, dy}"""
        ch = self.chapters.get(chapter_key)
        if not ch:
            raise ValueError(f"章节不存在: {chapter_key}")
        qmap = {normalize_hex_id(q.get("id")): q for q in ch.get("quests", [])}
        moved = 0
        for mv in moves:
            qid = normalize_hex_id(mv.get("id"))
            q = qmap.get(qid)
            if not q:
                continue
            if "x" in mv:
                q["x"] = SNBTDouble(float(mv["x"]))
            elif "dx" in mv:
                q["x"] = SNBTDouble(round(float(q.get("x", 0.0)) + float(mv["dx"]), 4))
            if "y" in mv:
                q["y"] = SNBTDouble(float(mv["y"]))
            elif "dy" in mv:
                q["y"] = SNBTDouble(round(float(q.get("y", 0.0)) + float(mv["dy"]), 4))
            moved += 1
        if moved > 0 and save:
            self.save_chapter(chapter_key, create_backup=create_backup)
        return moved

    def manage_dependencies(
        self,
        quest_id: str,
        add: Optional[List[str]] = None,
        remove: Optional[List[str]] = None,
        replace: Optional[List[str]] = None,
        save: bool = True,
        create_backup: bool = True,
    ) -> Dict[str, Any]:
        """增删或替换指定任务的前置依赖"""
        ch_key, q = self.find_quest(quest_id)
        if not ch_key or q is None:
            raise ValueError(f"任务不存在: {quest_id}")

        cur = [normalize_hex_id(d) for d in q.get("dependencies", [])]
        if replace is not None:
            cur = [normalize_hex_id(d) for d in replace if normalize_hex_id(d)]
        else:
            if add:
                for d in add:
                    nd = normalize_hex_id(d)
                    if nd and nd not in cur:
                        cur.append(nd)
            if remove:
                rem = {normalize_hex_id(d) for d in remove}
                cur = [d for d in cur if d not in rem]

        if cur:
            q["dependencies"] = cur
        else:
            q.pop("dependencies", None)

        if save:
            self.save_chapter(ch_key, create_backup=create_backup)
        return {"chapter_key": ch_key, "quest_id": normalize_hex_id(q["id"]), "dependencies": cur}

    def create_chapter(
        self,
        filename: str,
        title: str,
        group: str = "",
        icon: str = "",
        default_quest_shape: str = "",
        order_index: Optional[int] = None,
        save: bool = True,
    ) -> Dict[str, Any]:
        """新建章节文件"""
        clean_name = filename.strip().replace(".snbt", "")
        if not clean_name:
            raise ValueError("章节文件名不能为空")
        if clean_name in self.chapters:
            raise ValueError(f"章节已存在: {clean_name}")

        if order_index is None:
            max_idx = max((int(c.get("order_index", 0)) for c in self.chapters.values()), default=-1)
            order_index = max_idx + 1

        ch: Dict[str, Any] = {
            "default_hide_dependency_lines": False,
            "default_quest_shape": default_quest_shape,
            "filename": clean_name,
            "group": group,
            "id": self.generate_hex_id(),
            "order_index": int(order_index),
            "quest_links": [],
            "quests": [],
            "title": title,
        }
        if icon:
            ch["icon"] = icon
        ch["_filename"] = clean_name
        ch["_filepath"] = os.path.join(self.chapters_dir, f"{clean_name}.snbt")
        self._enrich_chapter_metadata(ch)
        self.chapters[clean_name] = ch

        if save:
            os.makedirs(self.chapters_dir, exist_ok=True)
            self.save_chapter(clean_name, create_backup=False)
        return ch

    def update_chapter(
        self,
        chapter_key: str,
        updates: Dict[str, Any],
        save: bool = True,
        create_backup: bool = True,
    ) -> Dict[str, Any]:
        """更新章节元数据（title, icon, group, order_index, default_quest_shape 等）"""
        ch = self.chapters.get(chapter_key)
        if not ch:
            raise ValueError(f"章节不存在: {chapter_key}")

        allowed = {
            "title", "icon", "group", "order_index", "default_quest_shape",
            "default_hide_dependency_lines", "autofocus_id", "progression_mode",
            "hide_from_quest_book", "images", "quest_links", "disable_quest_links",
        }
        for k, v in updates.items():
            if k not in allowed:
                continue
            if v is None:
                ch.pop(k, None)
            else:
                ch[k] = v

        self._enrich_chapter_metadata(ch)
        if save:
            self.save_chapter(chapter_key, create_backup=create_backup)
        return ch

    # ==========================================================================
    # 对齐与吸附套件 (解决任务排版脑溢血痛点)
    # ==========================================================================

    def align_quests(self, chapter_key: str, quest_ids: List[str], mode: str, grid_snap: float = 0.5) -> bool:
        """
        对指定章节中的一组选中任务执行自动对齐/分布/吸附:
          - left / right / center_x / top / bottom / center_y
          - distribute_h / distribute_v / snap_grid
        """
        ch = self.chapters.get(chapter_key)
        if not ch:
            return False

        id_set = {normalize_hex_id(x) for x in quest_ids}
        targets = [q for q in ch.get("quests", []) if normalize_hex_id(q.get("id")) in id_set or str(q.get("id")) in quest_ids]
        if not targets:
            return False

        xs = [float(q.get("x", 0.0)) for q in targets]
        ys = [float(q.get("y", 0.0)) for q in targets]

        def _snap(val):
            if grid_snap <= 0:
                return round(val, 4)
            return round(round(val / grid_snap) * grid_snap, 4)

        if mode == "left":
            target_x = _snap(min(xs))
            for q in targets:
                q["x"] = SNBTDouble(target_x)
        elif mode == "right":
            target_x = _snap(max(xs))
            for q in targets:
                q["x"] = SNBTDouble(target_x)
        elif mode == "center_x":
            target_x = _snap(sum(xs) / len(xs))
            for q in targets:
                q["x"] = SNBTDouble(target_x)
        elif mode == "top":
            target_y = _snap(min(ys))
            for q in targets:
                q["y"] = SNBTDouble(target_y)
        elif mode == "bottom":
            target_y = _snap(max(ys))
            for q in targets:
                q["y"] = SNBTDouble(target_y)
        elif mode == "center_y":
            target_y = _snap(sum(ys) / len(ys))
            for q in targets:
                q["y"] = SNBTDouble(target_y)
        elif mode == "distribute_h" and len(targets) > 2:
            sorted_targets = sorted(targets, key=lambda q: float(q.get("x", 0.0)))
            min_x = min(xs)
            max_x = max(xs)
            step = (max_x - min_x) / (len(sorted_targets) - 1)
            for i, q in enumerate(sorted_targets):
                q["x"] = SNBTDouble(_snap(min_x + i * step))
        elif mode == "distribute_v" and len(targets) > 2:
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
        else:
            return False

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

        to_save = strip_internal_marks(ch)

        try:
            os.makedirs(os.path.dirname(fp), exist_ok=True)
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
    # 完整性校验与诊断 (含 FTB Quests + Quest Clusters 一致性检查)
    # ==========================================================================

    def validate(self) -> Dict[str, Any]:
        """全包任务依赖完整性、断链、坐标重叠、循环依赖与 Quest Clusters 校验"""
        quest_index = self.get_all_quests_index()
        issues: List[Dict[str, Any]] = []

        # 1. 章节内任务校验
        for ch_key, ch in self.chapters.items():
            ch_title = ch.get("title", ch_key)
            seen_coords = {}

            for q in ch.get("quests", []):
                qid = str(q.get("id", ""))
                q_title = q.get("title") or qid
                x = float(q.get("x", 0.0))
                y = float(q.get("y", 0.0))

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

                for d in q.get("dependencies", []):
                    d_str = str(d)
                    if d_str not in quest_index:
                        issues.append({
                            "type": "broken_dependency",
                            "severity": "error",
                            "chapter": ch_title,
                            "quest_id": qid,
                            "message": f"任务 [{q_title}] 依赖了不存在的任务 ID: {d_str}"
                        })

            # quest_links 目标校验
            for ql in ch.get("quest_links", []):
                target = str(ql.get("linked_quest", ""))
                if target and target not in quest_index:
                    issues.append({
                        "type": "broken_quest_link",
                        "severity": "error",
                        "chapter": ch_title,
                        "quest_id": str(ql.get("id", "")),
                        "message": f"任务链接引用了不存在的任务 ID: {target}"
                    })

        # 2. 循环依赖检测 (DFS)
        state: Dict[str, int] = {}  # 0=unvisited, 1=visiting, 2=done

        def _dfs(node_id: str, path: List[str]):
            state[node_id] = 1
            q = quest_index.get(node_id)
            if q:
                for dep in q.get("dependencies", []):
                    dep_s = str(dep)
                    if dep_s not in quest_index:
                        continue
                    st = state.get(dep_s, 0)
                    if st == 1:
                        issues.append({
                            "type": "circular_dependency",
                            "severity": "error",
                            "chapter": q.get("_chapter_key", ""),
                            "quest_id": node_id,
                            "message": f"检测到循环依赖: {node_id} -> {dep_s}"
                        })
                    elif st == 0:
                        _dfs(dep_s, path + [dep_s])
            state[node_id] = 2

        for qid in quest_index:
            if state.get(qid, 0) == 0:
                _dfs(qid, [qid])

        # 3. Quest Clusters 校验
        qc_issues = self.clusters_manager.validate(self.chapters)
        issues.extend(qc_issues)

        total_clusters = sum(
            len(doc.get("clusters", [])) for doc in self.clusters_manager.chapter_clusters.values()
        )
        return {
            "total_chapters": len(self.chapters),
            "total_quests": len(quest_index),
            "total_clusters": total_clusters,
            "issues_count": len(issues),
            "issues": issues,
        }
