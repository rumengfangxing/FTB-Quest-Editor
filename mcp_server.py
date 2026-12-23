# -*- coding: utf-8 -*-
"""
FTB Quests & Quest Clusters MCP Server (Model Context Protocol over stdio)
==========================================================================

纯 Python 标准库实现（零外部 pip 依赖），严格遵循 MCP stdio JSON-RPC 2.0 规范，
可直接接入 Claude Desktop、Cursor、Antigravity、Windsurf、Cline 等 AI Agent 客户端。

启动方式:
  python mcp_server.py --pack "D:\\Minecraft\\.minecraft\\versions\\MyPack"

或在客户端 mcpServers 配置中设置环境变量 FTB_QUEST_PACK，或启动后调用 switch_pack 工具。
"""

import argparse
import contextlib
import io
import json
import os
import sys
import traceback
from typing import Any, Callable, Dict, List, Optional

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from quest_manager import QuestManager, find_quests_dir, strip_internal_marks
from quest_clusters import normalize_hex_id

SERVER_NAME = "ftb-quest-editor-mcp"
SERVER_VERSION = "2.0.0"
SUPPORTED_PROTOCOLS = ("2025-03-26", "2024-11-05")


def _jsonable(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {str(k): _jsonable(v) for k, v in obj.items() if not (isinstance(k, str) and k.startswith("_"))}
    if isinstance(obj, (list, tuple)):
        return [_jsonable(v) for v in obj]
    if isinstance(obj, bool) or obj is None or isinstance(obj, str):
        return obj
    if isinstance(obj, float):
        return float(obj)
    if isinstance(obj, int):
        return int(obj)
    return str(obj)


class FTBQuestMCPServer:
    def __init__(self, pack_path: Optional[str] = None):
        self.pack_path: Optional[str] = pack_path or os.environ.get("FTB_QUEST_PACK") or None
        self.qm: Optional[QuestManager] = None
        if self.pack_path:
            self._try_load_pack(self.pack_path)
        self._tools: Dict[str, Dict[str, Any]] = {}
        self._handlers: Dict[str, Callable[[Dict[str, Any]], Any]] = {}
        self._register_all_tools()

    def _try_load_pack(self, pack_path: str) -> bool:
        quests_dir = find_quests_dir(pack_path)
        if not os.path.isdir(quests_dir):
            return False
        self.qm = QuestManager(quests_dir)
        self.pack_path = self.qm.pack_root
        return True

    def _require_qm(self) -> QuestManager:
        if self.qm is None:
            raise ValueError("尚未加载任何整合包，请先调用 switch_pack(pack_path=...) 或在启动参数中指定 --pack")
        self.qm.load_all()
        return self.qm

    def _add_tool(self, name: str, description: str, input_schema: Dict[str, Any], handler: Callable[[Dict[str, Any]], Any]):
        self._tools[name] = {
            "name": name,
            "description": description,
            "inputSchema": input_schema,
        }
        self._handlers[name] = handler

    # -----------------------------------------------------------------------
    # 工具注册表
    # -----------------------------------------------------------------------

    def _register_all_tools(self):
        self._add_tool(
            "switch_pack",
            "切换或加载指定路径的 Minecraft 整合包（传入整合包根目录或 config/ftbquests/quests 目录）",
            {
                "type": "object",
                "properties": {
                    "pack_path": {"type": "string", "description": "整合包根目录或 quests 目录绝对路径"},
                },
                "required": ["pack_path"],
            },
            self._tool_switch_pack,
        )
        self._add_tool(
            "get_pack_info",
            "获取当前已加载整合包的概览统计（章节数、任务数、分组数、奖励表数、Quest Clusters 统计）",
            {"type": "object", "properties": {}},
            self._tool_get_pack_info,
        )
        self._add_tool(
            "list_chapters",
            "列出所有任务章节（含章节文件名 key、ID、标题、所属分组、排序、任务数、任务集数、前置章节依赖）",
            {
                "type": "object",
                "properties": {
                    "group_id": {"type": "string", "description": "可选，仅筛选指定分组 ID"},
                },
            },
            self._tool_list_chapters,
        )
        self._add_tool(
            "get_chapter",
            "读取指定章节的完整结构（含任务摘要或全量字段、quest_links、images、所属任务集与 editor extras）",
            {
                "type": "object",
                "properties": {
                    "chapter_key": {"type": "string", "description": "章节文件名（不含 .snbt）"},
                    "include_descriptions": {"type": "boolean", "description": "是否包含每个任务的完整 description（默认 false 以节省上下文）"},
                },
                "required": ["chapter_key"],
            },
            self._tool_get_chapter,
        )
        self._add_tool(
            "search_quests",
            "全文检索任务（匹配标题、副标题、描述、目标物品、任务 ID 与所属任务集名称）",
            {
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "搜索关键词或任务 ID"},
                    "chapter_key": {"type": "string", "description": "可选，限定在某个章节内搜索"},
                    "limit": {"type": "integer", "description": "返回上限，默认 30"},
                },
                "required": ["query"],
            },
            self._tool_search_quests,
        )
        self._add_tool(
            "get_quest",
            "读取单个任务的完整 SNBT 字段、所属章节、所属任务集、计分条目与限制标记",
            {
                "type": "object",
                "properties": {
                    "quest_id": {"type": "string", "description": "16 位十六进制任务 ID"},
                },
                "required": ["quest_id"],
            },
            self._tool_get_quest,
        )
        self._add_tool(
            "create_quest",
            "在指定章节中创建新任务（自动生成不冲突的 16 位十六进制 ID 及 task/reward ID，并自动 .bak 备份写回）",
            {
                "type": "object",
                "properties": {
                    "chapter_key": {"type": "string", "description": "目标章节文件名（不含 .snbt）"},
                    "title": {"type": "string", "description": "任务标题（支持 & 颜色代码）"},
                    "subtitle": {"type": "string", "description": "可选副标题"},
                    "description": {"type": "array", "items": {"type": "string"}, "description": "任务描述行列表"},
                    "x": {"type": "number", "description": "网格 X 坐标（默认 0.0）"},
                    "y": {"type": "number", "description": "网格 Y 坐标（默认 0.0）"},
                    "size": {"type": "number", "description": "可选节点缩放尺寸"},
                    "shape": {"type": "string", "description": "可选节点形状 (circle/square/rsquare/diamond/hexagon/gear/heart/octagon/pentagon/none)"},
                    "icon": {"description": "可选图标（字符串如 minecraft:book 或复合对象）"},
                    "dependencies": {"type": "array", "items": {"type": "string"}, "description": "前置任务 ID 列表"},
                    "dependency_requirement": {"type": "string", "description": "all_completed / one_completed / all_started / one_started"},
                    "hide_until_deps_complete": {"type": "boolean"},
                    "hide_until_deps_visible": {"type": "boolean"},
                    "optional": {"type": "boolean"},
                    "tasks": {"type": "array", "items": {"type": "object"}, "description": "任务目标数组"},
                    "rewards": {"type": "array", "items": {"type": "object"}, "description": "任务奖励数组"},
                    "extra_fields": {"type": "object", "description": "其他任意 FTB Quests 原生字段"},
                },
                "required": ["chapter_key", "title"],
            },
            self._tool_create_quest,
        )
        self._add_tool(
            "update_quest",
            "增量更新指定任务的字段（传入 null 可删除该字段，自动备份写回 SNBT）",
            {
                "type": "object",
                "properties": {
                    "quest_id": {"type": "string", "description": "要修改的任务 ID"},
                    "updates": {"type": "object", "description": "要更新的键值对字典（如 title/subtitle/description/x/y/dependencies/tasks/rewards/hide_until_deps_complete 等）"},
                },
                "required": ["quest_id", "updates"],
            },
            self._tool_update_quest,
        )
        self._add_tool(
            "delete_quest",
            "删除指定任务，并默认自动清理全包中指向该任务的前置依赖与任务集成员引用",
            {
                "type": "object",
                "properties": {
                    "quest_id": {"type": "string", "description": "要删除的任务 ID"},
                    "cleanup_references": {"type": "boolean", "description": "是否同步清理依赖和任务集成员引用（默认 true）"},
                },
                "required": ["quest_id"],
            },
            self._tool_delete_quest,
        )
        self._add_tool(
            "move_quests",
            "批量设置或平移章节中多个任务的坐标（支持绝对 x/y 或相对 dx/dy）",
            {
                "type": "object",
                "properties": {
                    "chapter_key": {"type": "string"},
                    "moves": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "id": {"type": "string"},
                                "x": {"type": "number"},
                                "y": {"type": "number"},
                                "dx": {"type": "number"},
                                "dy": {"type": "number"},
                            },
                            "required": ["id"],
                        },
                    },
                },
                "required": ["chapter_key", "moves"],
            },
            self._tool_move_quests,
        )
        self._add_tool(
            "align_quests",
            "对章节中选中的一组任务执行自动对齐、等距分布或网格吸附并写回 SNBT",
            {
                "type": "object",
                "properties": {
                    "chapter_key": {"type": "string"},
                    "quest_ids": {"type": "array", "items": {"type": "string"}},
                    "mode": {
                        "type": "string",
                        "enum": ["left", "right", "center_x", "top", "bottom", "center_y", "distribute_h", "distribute_v", "snap_grid"],
                    },
                    "grid_snap": {"type": "number", "description": "网格步长，默认 0.5"},
                },
                "required": ["chapter_key", "quest_ids", "mode"],
            },
            self._tool_align_quests,
        )
        self._add_tool(
            "manage_dependencies",
            "为指定任务添加、移除或整体替换前置依赖并写回 SNBT",
            {
                "type": "object",
                "properties": {
                    "quest_id": {"type": "string"},
                    "add": {"type": "array", "items": {"type": "string"}},
                    "remove": {"type": "array", "items": {"type": "string"}},
                    "replace": {"type": "array", "items": {"type": "string"}},
                },
                "required": ["quest_id"],
            },
            self._tool_manage_dependencies,
        )
        self._add_tool(
            "create_chapter",
            "创建新的 FTB Quests 章节 .snbt 文件",
            {
                "type": "object",
                "properties": {
                    "filename": {"type": "string", "description": "章节文件名（不含 .snbt）"},
                    "title": {"type": "string", "description": "章节显示标题"},
                    "group": {"type": "string", "description": "可选分组 ID"},
                    "icon": {"type": "string", "description": "可选章节图标"},
                    "default_quest_shape": {"type": "string", "description": "默认任务形状"},
                    "order_index": {"type": "integer", "description": "可选排序序号"},
                },
                "required": ["filename", "title"],
            },
            self._tool_create_chapter,
        )
        self._add_tool(
            "update_chapter",
            "更新章节元数据（title/icon/group/order_index/default_quest_shape/default_hide_dependency_lines/progression_mode 等）",
            {
                "type": "object",
                "properties": {
                    "chapter_key": {"type": "string"},
                    "updates": {"type": "object"},
                },
                "required": ["chapter_key", "updates"],
            },
            self._tool_update_chapter,
        )
        self._add_tool(
            "list_reward_tables",
            "列出全包所有奖励表及其掉落权重、抽取次数与概率统计",
            {"type": "object", "properties": {}},
            self._tool_list_reward_tables,
        )
        self._add_tool(
            "get_quest_clusters_overview",
            "获取当前整合包完整的 Quest Clusters（任务集）数据总览：章节任务集、背景/前置、计分与限制",
            {"type": "object", "properties": {}},
            self._tool_get_qc_overview,
        )
        self._add_tool(
            "upsert_cluster",
            "在指定章节中新增或更新一个 Quest Clusters 任务集（折叠盒坐标中心 x/y、尺寸 width/height、颜色 color、default_expanded、members、style），并规范写回 quest_clusters/<chapter>.snbt",
            {
                "type": "object",
                "properties": {
                    "chapter_key": {"type": "string", "description": "章节键（文件名或 16 位章节 ID）"},
                    "id": {"type": "string", "description": "可选，16 位十六进制任务集 ID；新建时可省略自动生成"},
                    "title": {"type": "string"},
                    "subtitle": {"type": "string"},
                    "color": {"type": "string", "description": "#AARRGGBB 或 #RRGGBB"},
                    "default_expanded": {"type": "boolean"},
                    "x": {"type": "number", "description": "折叠盒中心 X（网格单位）"},
                    "y": {"type": "number", "description": "折叠盒中心 Y（网格单位）"},
                    "width": {"type": "number", "description": "折叠盒宽度（默认 3.0）"},
                    "height": {"type": "number", "description": "折叠盒高度（默认 1.0）"},
                    "members": {"type": "array", "items": {"type": "string"}, "description": "成员任务/链接/图片 ID 列表"},
                    "style": {"type": "object", "description": "可选 style 复合配置（title_color/border_color/frame_color/background/background_mode/free_box/icon 等）"},
                },
                "required": ["chapter_key", "title"],
            },
            self._tool_upsert_cluster,
        )
        self._add_tool(
            "delete_cluster",
            "从指定章节删除一个 Quest Clusters 任务集",
            {
                "type": "object",
                "properties": {
                    "chapter_key": {"type": "string"},
                    "cluster_id": {"type": "string"},
                },
                "required": ["chapter_key", "cluster_id"],
            },
            self._tool_delete_cluster,
        )
        self._add_tool(
            "set_cluster_members",
            "替换、追加或移除指定任务集的成员 ID 列表",
            {
                "type": "object",
                "properties": {
                    "chapter_key": {"type": "string"},
                    "cluster_id": {"type": "string"},
                    "members": {"type": "array", "items": {"type": "string"}},
                    "mode": {"type": "string", "enum": ["replace", "add", "remove"]},
                },
                "required": ["chapter_key", "cluster_id", "members"],
            },
            self._tool_set_cluster_members,
        )
        self._add_tool(
            "update_editor_extras",
            "更新 Quest Clusters Editor 配置：章节背景 background、章节前置 prerequisites、装饰线条 decorative_lines、隐藏连线 hidden_lines，或全书 book.snbt 的 sidebar_background / line_presets",
            {
                "type": "object",
                "properties": {
                    "scope": {"type": "string", "enum": ["chapter", "book"], "description": "chapter 或 book"},
                    "chapter_key": {"type": "string", "description": "当 scope=chapter 时必填"},
                    "updates": {"type": "object", "description": "要合并更新的字段"},
                },
                "required": ["scope", "updates"],
            },
            self._tool_update_editor_extras,
        )
        self._add_tool(
            "update_scoring",
            "更新 quest_clusters/scoring.snbt 中的任务计分/里程碑文案或 settlement 结算页配置",
            {
                "type": "object",
                "properties": {
                    "upsert_quests": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "quest": {"type": "string"},
                                "score": {"type": "integer"},
                                "node": {"type": "string"},
                                "opens_settlement": {"type": "boolean"},
                            },
                            "required": ["quest"],
                        },
                        "description": "新增或覆盖指定任务的计分条目",
                    },
                    "remove_quest_ids": {"type": "array", "items": {"type": "string"}, "description": "要移除计分的任务 ID"},
                    "settlement_updates": {"type": "object", "description": "要合并更新的 settlement 字段"},
                },
            },
            self._tool_update_scoring,
        )
        self._add_tool(
            "update_limits",
            "更新 quest_clusters/limits.snbt 中的 personal（个人任务）、quests（重复次数上限）、batch（批量提交上限）或 rewards（领奖上限）",
            {
                "type": "object",
                "properties": {
                    "add_personal": {"type": "array", "items": {"type": "string"}},
                    "remove_personal": {"type": "array", "items": {"type": "string"}},
                    "set_quest_limits": {"type": "object", "description": "{quest_id: max_completions}（0 表示移除限制）"},
                    "set_batch_limits": {"type": "object", "description": "{quest_id: max_batch_rounds}（0 表示关闭）"},
                    "set_reward_limits": {"type": "object", "description": "{reward_id: {team, player}}"},
                },
            },
            self._tool_update_limits,
        )
        self._add_tool(
            "validate_pack",
            "对当前整合包执行完整诊断：断链依赖、循环依赖、坐标重叠、任务链接断链、Quest Clusters 成员/前置/计分/任务集目标一致性校验",
            {"type": "object", "properties": {}},
            self._tool_validate_pack,
        )
        self._add_tool(
            "export_offline_html",
            "将当前整合包（含完整任务书、Quest Clusters 数据、真实游戏贴图与 3D 立方体图标）导出为单文件离线 HTML",
            {
                "type": "object",
                "properties": {
                    "output_file": {"type": "string", "description": "可选输出文件路径，默认 exports/quest_preview.html"},
                },
            },
            self._tool_export_offline_html,
        )

    # -----------------------------------------------------------------------
    # 工具实现
    # -----------------------------------------------------------------------

    def _tool_switch_pack(self, args: Dict[str, Any]) -> Dict[str, Any]:
        target = str(args.get("pack_path", "")).strip()
        if not target:
            raise ValueError("pack_path 不能为空")
        if not self._try_load_pack(target):
            raise ValueError(f"未在指定路径找到 config/ftbquests/quests: {target}")
        return self._tool_get_pack_info({})

    def _tool_get_pack_info(self, args: Dict[str, Any]) -> Dict[str, Any]:
        qm = self._require_qm()
        qc = qm.clusters_manager
        total_quests = sum(len(ch.get("quests", [])) for ch in qm.chapters.values())
        total_clusters = sum(len(doc.get("clusters", [])) for doc in qc.chapter_clusters.values())
        return {
            "pack_name": qm.pack_name,
            "pack_root": qm.pack_root,
            "quests_dir": qm.quests_dir,
            "chapters_count": len(qm.chapters),
            "quests_count": total_quests,
            "groups_count": len(qm.groups),
            "reward_tables_count": len(qm.reward_tables),
            "quest_clusters": {
                "enabled": qc.exists,
                "cluster_chapters_count": len(qc.chapter_clusters),
                "total_clusters": total_clusters,
                "editor_chapters_count": len(qc.editor_chapters),
                "has_editor_book": bool(qc.editor_book),
                "scoring_quests_count": len(qc.scoring.get("quests", []) or []),
                "personal_quests_count": len(qc.limits.get("personal", []) or []),
            },
        }

    def _tool_list_chapters(self, args: Dict[str, Any]) -> Dict[str, Any]:
        qm = self._require_qm()
        group_filter = args.get("group_id")
        items = []
        for ch_key, ch in qm.chapters.items():
            if group_filter and ch.get("group", "") != group_filter:
                continue
            cid = str(ch.get("id", ""))
            clusters = qm.clusters_manager.get_clusters_for_chapter(ch_key, cid)
            ed = qm.clusters_manager.get_editor_for_chapter(ch_key, cid)
            items.append({
                "chapter_key": ch_key,
                "id": cid,
                "title": ch.get("title", ch_key),
                "group": ch.get("group", ""),
                "group_title": ch.get("_group_title", "未分组"),
                "order_index": ch.get("order_index", 0),
                "quests_count": len(ch.get("quests", [])),
                "quest_links_count": len(ch.get("quest_links", [])),
                "images_count": len(ch.get("images", [])),
                "clusters_count": len(clusters),
                "background": ed.get("background", ""),
                "prerequisites": ed.get("prerequisites", []),
            })
        items.sort(key=lambda x: (x["group"], x["order_index"], x["chapter_key"]))
        return {"groups": _jsonable(qm.groups), "chapters": items}

    def _tool_get_chapter(self, args: Dict[str, Any]) -> Dict[str, Any]:
        qm = self._require_qm()
        ch_key = str(args["chapter_key"])
        ch = qm.chapters.get(ch_key)
        if not ch:
            raise ValueError(f"章节不存在: {ch_key}")
        include_desc = bool(args.get("include_descriptions", False))
        cid = str(ch.get("id", ""))
        quests_out = []
        for q in ch.get("quests", []):
            item = _jsonable(q)
            if not include_desc and "description" in item:
                item["description_lines_count"] = len(item["description"]) if isinstance(item["description"], list) else 1
                item.pop("description", None)
            quests_out.append(item)
        return {
            "chapter_key": ch_key,
            "id": cid,
            "title": ch.get("title", ch_key),
            "group": ch.get("group", ""),
            "order_index": ch.get("order_index", 0),
            "default_quest_shape": ch.get("default_quest_shape", ""),
            "default_hide_dependency_lines": ch.get("default_hide_dependency_lines", False),
            "progression_mode": ch.get("progression_mode", "default"),
            "quests": quests_out,
            "quest_links": _jsonable(ch.get("quest_links", [])),
            "images": _jsonable(ch.get("images", [])),
            "clusters": _jsonable(qm.clusters_manager.get_clusters_for_chapter(ch_key, cid)),
            "editor_extras": _jsonable(qm.clusters_manager.get_editor_for_chapter(ch_key, cid)),
        }

    def _tool_search_quests(self, args: Dict[str, Any]) -> Dict[str, Any]:
        qm = self._require_qm()
        hits = qm.search_quests(
            args["query"],
            chapter_key=args.get("chapter_key"),
            limit=int(args.get("limit", 30)),
        )
        return {"count": len(hits), "results": hits}

    def _tool_get_quest(self, args: Dict[str, Any]) -> Dict[str, Any]:
        qm = self._require_qm()
        ch_key, q = qm.find_quest(args["quest_id"])
        if not ch_key or q is None:
            raise ValueError(f"任务不存在: {args['quest_id']}")
        qid = normalize_hex_id(q.get("id"))
        ch = qm.chapters[ch_key]
        cid = str(ch.get("id", ""))

        # 查找所属任务集、计分与限制
        member_of = [
            {"id": c.get("id"), "title": c.get("title")}
            for c in qm.clusters_manager.get_clusters_for_chapter(ch_key, cid)
            if qid in [normalize_hex_id(m) for m in c.get("members", [])]
        ]
        scoring_entry = next(
            (e for e in (qm.clusters_manager.scoring.get("quests") or []) if normalize_hex_id(e.get("quest")) == qid),
            None,
        )
        limits = qm.clusters_manager.limits or {}
        limit_info = {
            "personal": qid in [normalize_hex_id(x) for x in (limits.get("personal") or [])],
            "max_completions": (limits.get("quests") or {}).get(qid, 0),
            "max_batch": (limits.get("batch") or {}).get(qid, 0),
        }
        return {
            "chapter_key": ch_key,
            "chapter_title": ch.get("title", ch_key),
            "quest": _jsonable(q),
            "clusters": member_of,
            "scoring": _jsonable(scoring_entry),
            "limits": limit_info,
        }

    def _tool_create_quest(self, args: Dict[str, Any]) -> Dict[str, Any]:
        qm = self._require_qm()
        ch_key = str(args["chapter_key"])
        q_data: Dict[str, Any] = {}
        for k in (
            "title", "subtitle", "description", "x", "y", "size", "shape", "icon",
            "dependencies", "dependency_requirement", "hide_until_deps_complete",
            "hide_until_deps_visible", "optional", "tasks", "rewards",
        ):
            if k in args and args[k] is not None:
                q_data[k] = args[k]
        if isinstance(args.get("extra_fields"), dict):
            q_data.update(args["extra_fields"])
        created = qm.create_quest(ch_key, q_data, save=True, create_backup=True)
        return {"success": True, "chapter_key": ch_key, "quest": _jsonable(created)}

    def _tool_update_quest(self, args: Dict[str, Any]) -> Dict[str, Any]:
        qm = self._require_qm()
        ch_key, updated = qm.update_quest(args["quest_id"], args["updates"], save=True, create_backup=True)
        return {"success": True, "chapter_key": ch_key, "quest": _jsonable(updated)}

    def _tool_delete_quest(self, args: Dict[str, Any]) -> Dict[str, Any]:
        qm = self._require_qm()
        res = qm.delete_quest(
            args["quest_id"],
            cleanup_references=bool(args.get("cleanup_references", True)),
            save=True,
            create_backup=True,
        )
        return {"success": True, **res}

    def _tool_move_quests(self, args: Dict[str, Any]) -> Dict[str, Any]:
        qm = self._require_qm()
        moved = qm.move_quests(args["chapter_key"], args["moves"], save=True, create_backup=True)
        return {"success": True, "chapter_key": args["chapter_key"], "moved_count": moved}

    def _tool_align_quests(self, args: Dict[str, Any]) -> Dict[str, Any]:
        qm = self._require_qm()
        ok = qm.align_quests(
            args["chapter_key"],
            args["quest_ids"],
            mode=args["mode"],
            grid_snap=float(args.get("grid_snap", 0.5)),
        )
        if not ok:
            raise ValueError("对齐失败：章节或目标任务不存在，或参数不合法")
        qm.save_chapter(args["chapter_key"], create_backup=True)
        return {"success": True, "chapter_key": args["chapter_key"], "mode": args["mode"]}

    def _tool_manage_dependencies(self, args: Dict[str, Any]) -> Dict[str, Any]:
        qm = self._require_qm()
        res = qm.manage_dependencies(
            args["quest_id"],
            add=args.get("add"),
            remove=args.get("remove"),
            replace=args.get("replace"),
            save=True,
            create_backup=True,
        )
        return {"success": True, **res}

    def _tool_create_chapter(self, args: Dict[str, Any]) -> Dict[str, Any]:
        qm = self._require_qm()
        ch = qm.create_chapter(
            filename=args["filename"],
            title=args["title"],
            group=args.get("group", ""),
            icon=args.get("icon", ""),
            default_quest_shape=args.get("default_quest_shape", ""),
            order_index=args.get("order_index"),
            save=True,
        )
        return {"success": True, "chapter": _jsonable(ch)}

    def _tool_update_chapter(self, args: Dict[str, Any]) -> Dict[str, Any]:
        qm = self._require_qm()
        ch = qm.update_chapter(args["chapter_key"], args["updates"], save=True, create_backup=True)
        return {"success": True, "chapter_key": args["chapter_key"], "title": ch.get("title", "")}

    def _tool_list_reward_tables(self, args: Dict[str, Any]) -> Dict[str, Any]:
        qm = self._require_qm()
        return {"reward_tables": _jsonable(qm.get_all_reward_tables_summary())}

    def _tool_get_qc_overview(self, args: Dict[str, Any]) -> Dict[str, Any]:
        qm = self._require_qm()
        return qm.clusters_manager.to_payload(qm.chapters)

    def _tool_upsert_cluster(self, args: Dict[str, Any]) -> Dict[str, Any]:
        qm = self._require_qm()
        ch_key = qm.clusters_manager.resolve_chapter_file_key(args["chapter_key"], qm.chapters)
        ch = qm.chapters.get(args["chapter_key"])
        ch_id = str(ch.get("id", ch_key)) if ch else ch_key

        cluster_data = {
            "id": args.get("id") or qm.generate_hex_id(),
            "title": args["title"],
            "subtitle": args.get("subtitle", ""),
            "color": args.get("color", "#FF3B4252"),
            "default_expanded": args.get("default_expanded", True),
            "x": args.get("x", 0.0),
            "y": args.get("y", 0.0),
            "width": args.get("width", 3.0),
            "height": args.get("height", 1.0),
            "members": args.get("members", []),
        }
        if args.get("style"):
            cluster_data["style"] = args["style"]

        saved = qm.clusters_manager.upsert_cluster(ch_key, cluster_data, chapter_id=ch_id, create_backup=True)
        return {"success": True, "chapter_file_key": ch_key, "cluster": _jsonable(saved)}

    def _tool_delete_cluster(self, args: Dict[str, Any]) -> Dict[str, Any]:
        qm = self._require_qm()
        ch_key = qm.clusters_manager.resolve_chapter_file_key(args["chapter_key"], qm.chapters)
        ok = qm.clusters_manager.delete_cluster(ch_key, args["cluster_id"], create_backup=True)
        if not ok:
            raise ValueError(f"未在章节 {ch_key} 中找到任务集 {args['cluster_id']}")
        return {"success": True, "chapter_file_key": ch_key, "deleted_cluster_id": normalize_hex_id(args["cluster_id"])}

    def _tool_set_cluster_members(self, args: Dict[str, Any]) -> Dict[str, Any]:
        qm = self._require_qm()
        ch_key = qm.clusters_manager.resolve_chapter_file_key(args["chapter_key"], qm.chapters)
        updated = qm.clusters_manager.set_cluster_members(
            ch_key,
            args["cluster_id"],
            args["members"],
            mode=args.get("mode", "replace"),
            create_backup=True,
        )
        if updated is None:
            raise ValueError(f"未在章节 {ch_key} 中找到任务集 {args['cluster_id']}")
        return {"success": True, "chapter_file_key": ch_key, "cluster": _jsonable(updated)}

    def _tool_update_editor_extras(self, args: Dict[str, Any]) -> Dict[str, Any]:
        qm = self._require_qm()
        scope = args["scope"]
        updates = args["updates"]
        if scope == "book":
            merged = dict(qm.clusters_manager.editor_book or {})
            for k, v in updates.items():
                if v is None:
                    merged.pop(k, None)
                else:
                    merged[k] = v
            qm.clusters_manager.save_editor_book(merged, create_backup=True)
            return {"success": True, "scope": "book", "editor_book": _jsonable(qm.clusters_manager.editor_book)}
        elif scope == "chapter":
            raw_key = args.get("chapter_key")
            if not raw_key:
                raise ValueError("scope=chapter 时必须提供 chapter_key")
            ch_key = qm.clusters_manager.resolve_chapter_file_key(raw_key, qm.chapters)
            ch = qm.chapters.get(raw_key)
            ch_id = str(ch.get("id", ch_key)) if ch else ch_key
            merged = dict(qm.clusters_manager.get_editor_for_chapter(ch_key, ch_id))
            for k, v in updates.items():
                if v is None:
                    merged.pop(k, None)
                else:
                    merged[k] = v
            qm.clusters_manager.save_editor_chapter(ch_key, merged, chapter_id=ch_id, create_backup=True)
            return {
                "success": True,
                "scope": "chapter",
                "chapter_file_key": ch_key,
                "editor_extras": _jsonable(qm.clusters_manager.editor_chapters.get(ch_key, {})),
            }
        raise ValueError(f"不支持的 scope: {scope}")

    def _tool_update_scoring(self, args: Dict[str, Any]) -> Dict[str, Any]:
        qm = self._require_qm()
        sc = dict(qm.clusters_manager.scoring or {"version": 1, "quests": []})
        quests_list = list(sc.get("quests") or [])
        by_id = {normalize_hex_id(e.get("quest")): dict(e) for e in quests_list if isinstance(e, dict) and e.get("quest")}
        order = [normalize_hex_id(e.get("quest")) for e in quests_list if isinstance(e, dict) and e.get("quest")]

        for entry in args.get("upsert_quests") or []:
            qid = normalize_hex_id(entry["quest"])
            if qid not in by_id:
                order.append(qid)
            merged = dict(by_id.get(qid, {"quest": qid}))
            merged.update(entry)
            merged["quest"] = qid
            by_id[qid] = merged

        remove_set = {normalize_hex_id(x) for x in (args.get("remove_quest_ids") or [])}
        sc["quests"] = [by_id[qid] for qid in order if qid not in remove_set and qid in by_id]

        if isinstance(args.get("settlement_updates"), dict):
            s = dict(sc.get("settlement") or {})
            for k, v in args["settlement_updates"].items():
                if v is None:
                    s.pop(k, None)
                else:
                    s[k] = v
            sc["settlement"] = s

        qm.clusters_manager.save_scoring(sc, create_backup=True)
        return {"success": True, "scoring": _jsonable(qm.clusters_manager.scoring)}

    def _tool_update_limits(self, args: Dict[str, Any]) -> Dict[str, Any]:
        qm = self._require_qm()
        lim = {
            "batch": dict((qm.clusters_manager.limits or {}).get("batch") or {}),
            "personal": list((qm.clusters_manager.limits or {}).get("personal") or []),
            "quests": dict((qm.clusters_manager.limits or {}).get("quests") or {}),
            "rewards": dict((qm.clusters_manager.limits or {}).get("rewards") or {}),
        }
        personal_set = [normalize_hex_id(x) for x in lim["personal"]]
        for qid in args.get("add_personal") or []:
            nq = normalize_hex_id(qid)
            if nq and nq not in personal_set:
                personal_set.append(nq)
        rem_p = {normalize_hex_id(x) for x in (args.get("remove_personal") or [])}
        lim["personal"] = [x for x in personal_set if x not in rem_p]

        for k, v in (args.get("set_quest_limits") or {}).items():
            nk = normalize_hex_id(k)
            if int(v) <= 0:
                lim["quests"].pop(nk, None)
            else:
                lim["quests"][nk] = int(v)

        for k, v in (args.get("set_batch_limits") or {}).items():
            nk = normalize_hex_id(k)
            if int(v) <= 0:
                lim["batch"].pop(nk, None)
            else:
                lim["batch"][nk] = int(v)

        for k, v in (args.get("set_reward_limits") or {}).items():
            nk = normalize_hex_id(k)
            if not v or (int(v.get("team", 0)) <= 0 and int(v.get("player", 0)) <= 0):
                lim["rewards"].pop(nk, None)
            else:
                lim["rewards"][nk] = v

        qm.clusters_manager.save_limits(lim, create_backup=True)
        return {"success": True, "limits": _jsonable(qm.clusters_manager.limits)}

    def _tool_validate_pack(self, args: Dict[str, Any]) -> Dict[str, Any]:
        qm = self._require_qm()
        return qm.validate()

    def _tool_export_offline_html(self, args: Dict[str, Any]) -> Dict[str, Any]:
        qm = self._require_qm()
        # 延迟导入 server 并将其打印输出重定向到 stderr，严禁污染 stdout JSON-RPC 通道
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            import server as srv
            srv.set_active_pack(qm.pack_root)
            out_path = srv.export_standalone_html(args.get("output_file"))
        return {
            "success": True,
            "output_path": out_path,
            "size_bytes": os.path.getsize(out_path) if os.path.exists(out_path) else 0,
            "log": buf.getvalue().strip(),
        }

    # -----------------------------------------------------------------------
    # MCP JSON-RPC 2.0 请求分发
    # -----------------------------------------------------------------------

    def handle_request(self, req: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        method = req.get("method")
        req_id = req.get("id")
        params = req.get("params") or {}

        # Notifications (no id) do not get a response
        if req_id is None:
            return None

        try:
            if method == "initialize":
                client_ver = params.get("protocolVersion", "2024-11-05")
                proto = client_ver if client_ver in SUPPORTED_PROTOCOLS else "2024-11-05"
                return self._ok(req_id, {
                    "protocolVersion": proto,
                    "capabilities": {
                        "tools": {"listChanged": False},
                        "resources": {"subscribe": False, "listChanged": False},
                    },
                    "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
                })

            if method == "ping":
                return self._ok(req_id, {})

            if method == "tools/list":
                return self._ok(req_id, {"tools": list(self._tools.values())})

            if method == "tools/call":
                tool_name = params.get("name")
                tool_args = params.get("arguments") or {}
                if tool_name not in self._handlers:
                    return self._err(req_id, -32601, f"Unknown tool: {tool_name}")
                try:
                    result = self._handlers[tool_name](tool_args)
                    return self._ok(req_id, {
                        "content": [{"type": "text", "text": json.dumps(result, ensure_ascii=False, indent=2)}],
                        "isError": False,
                    })
                except Exception as e:
                    return self._ok(req_id, {
                        "content": [{"type": "text", "text": json.dumps({"error": str(e)}, ensure_ascii=False)}],
                        "isError": True,
                    })

            if method == "resources/list":
                return self._ok(req_id, {
                    "resources": [
                        {
                            "uri": "ftbquests://pack/overview",
                            "name": "Current Modpack Questbook Overview",
                            "mimeType": "application/json",
                        },
                        {
                            "uri": "ftbquests://pack/validation",
                            "name": "Questbook & Quest Clusters Validation Report",
                            "mimeType": "application/json",
                        },
                        {
                            "uri": "ftbquests://quest_clusters/overview",
                            "name": "Quest Clusters Full Structured Data",
                            "mimeType": "application/json",
                        },
                    ]
                })

            if method == "resources/read":
                uri = params.get("uri", "")
                if uri == "ftbquests://pack/overview":
                    data = self._tool_get_pack_info({})
                elif uri == "ftbquests://pack/validation":
                    data = self._tool_validate_pack({})
                elif uri == "ftbquests://quest_clusters/overview":
                    data = self._tool_get_qc_overview({})
                else:
                    return self._err(req_id, -32602, f"Unknown resource URI: {uri}")
                return self._ok(req_id, {
                    "contents": [{
                        "uri": uri,
                        "mimeType": "application/json",
                        "text": json.dumps(data, ensure_ascii=False, indent=2),
                    }]
                })

            return self._err(req_id, -32601, f"Method not found: {method}")
        except Exception as e:
            traceback.print_exc(file=sys.stderr)
            return self._err(req_id, -32603, str(e))

    @staticmethod
    def _ok(req_id: Any, result: Dict[str, Any]) -> Dict[str, Any]:
        return {"jsonrpc": "2.0", "id": req_id, "result": result}

    @staticmethod
    def _err(req_id: Any, code: int, message: str) -> Dict[str, Any]:
        return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}

    def run_stdio(self):
        """标准 MCP stdio 主循环（逐行读取 JSON-RPC 2.0，写入 stdout）"""
        if hasattr(sys.stdin, "reconfigure"):
            try:
                sys.stdin.reconfigure(encoding="utf-8", errors="replace")
                sys.stdout.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass

        for raw_line in sys.stdin:
            line = raw_line.strip()
            if not line:
                continue
            try:
                req = json.loads(line)
            except json.JSONDecodeError as e:
                resp = self._err(None, -32700, f"Parse error: {e}")
                sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
                sys.stdout.flush()
                continue

            resp = self.handle_request(req)
            if resp is not None:
                sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
                sys.stdout.flush()


def main():
    parser = argparse.ArgumentParser(description="FTB Quests & Quest Clusters MCP Server (stdio)")
    parser.add_argument("--pack", type=str, default="", help="整合包根目录或 config/ftbquests/quests 目录路径")
    args = parser.parse_args()
    srv = FTBQuestMCPServer(pack_path=args.pack or None)
    srv.run_stdio()


if __name__ == "__main__":
    main()
