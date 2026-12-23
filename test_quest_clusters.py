# -*- coding: utf-8 -*-
"""
Quest Clusters (任务集) 读写、解码与校验回归测试
纯临时目录运行，不触碰真实整合包。
"""

import base64
import json
import os
import tempfile
import zlib

from quest_clusters import (
    QuestClustersManager,
    decode_description_table,
    parse_canvas_element,
    normalize_hex_id,
    normalize_argb,
)
from quest_manager import QuestManager
from snbt import parse

passed = 0


def check(cond, msg):
    global passed
    assert cond, f"ASSERTION FAILED: {msg}"
    passed += 1


def run_tests():
    print("=" * 70)
    print("Quest Clusters 适配层 回归测试")
    print("=" * 70)

    # 1. ID 与 ARGB 颜色规范化
    check(normalize_hex_id("#4f1bc00100000001") == "4F1BC00100000001", "hex id normalize")
    check(normalize_argb("#2E3440") == "#FF2E3440", "6-digit RGB -> ARGB")
    check(normalize_argb("80112233") == "#80112233", "8-digit ARGB without #")

    # 2. Canvas element 解析 (text_v3 / text_v2 / text / gif_v1 / decorative_anchor)
    t3 = parse_canvas_element("quest_enhance:text_v3:1.5:17:minecraft:default&6Hello")
    check(t3 and t3["kind"] == "text" and t3["scale"] == 1.5 and t3["font"] == "minecraft:default" and t3["text"] == "&6Hello", "text_v3 parse")
    t2 = parse_canvas_element("quest_enhance:text_v2:17:minecraft:defaultWorld")
    check(t2 and t2["kind"] == "text" and t2["scale"] == 1.0 and t2["text"] == "World", "text_v2 parse")
    anc = parse_canvas_element("quest_enhance:decorative_anchor:1234-5678")
    check(anc and anc["kind"] == "decorative_anchor" and anc["uuid"] == "1234-5678", "decorative_anchor parse")

    # 3. Description table 解码 ({quest_enhance_table:...})
    sample_tbl = {"version": 3, "rows": [["列A", "列B"], ["值1", "值2"]]}
    raw_z = zlib.compress(json.dumps(sample_tbl, ensure_ascii=False).encode("utf-8"))
    b64 = base64.urlsafe_b64encode(raw_z).decode("ascii").rstrip("=")
    decoded = decode_description_table(b64)
    check(decoded == sample_tbl, "description_table zlib+base64url decode")

    # 4. 完整读写往返测试 (clusters, editor, book, scoring, limits)
    with tempfile.TemporaryDirectory() as tmp:
        qdir = os.path.join(tmp, "config", "ftbquests", "quests")
        os.makedirs(os.path.join(qdir, "chapters"), exist_ok=True)
        with open(os.path.join(qdir, "data.snbt"), "w", encoding="utf-8") as f:
            f.write('{ version: 13, title: "TestPack" }\n')
        with open(os.path.join(qdir, "chapter_groups.snbt"), "w", encoding="utf-8") as f:
            f.write('{ chapter_groups: [ { id: "1111111111111111", title: "主线" } ] }\n')
        with open(os.path.join(qdir, "chapters", "CH01.snbt"), "w", encoding="utf-8") as f:
            f.write('''{
\tid: "1000000000000001"
\tfilename: "CH01"
\ttitle: "第一章"
\tgroup: "1111111111111111"
\torder_index: 0
\tquests: [
\t\t{ id: "2000000000000001", title: "起始任务", x: 0.0d, y: 0.0d }
\t\t{ id: "2000000000000002", title: "后续任务", x: 2.0d, y: 0.0d, dependencies: ["2000000000000001"] }
\t]
\tquest_links: []
}
''')

        qc = QuestClustersManager(qdir)
        # 写入任务集
        saved_c = qc.upsert_cluster("1000000000000001", {
            "id": "3000000000000001",
            "title": "基础集群",
            "subtitle": "点击展开",
            "color": "#2E3440",
            "default_expanded": False,
            "x": 1.0,
            "y": 0.0,
            "width": 4.5,
            "height": 1.5,
            "members": ["2000000000000001", "2000000000000002", "2000000000000001"],
            "style": {"border_color": "#FFD23F", "free_box": True},
        })
        check(len(saved_c["members"]) == 2, "members deduplicated")
        check(saved_c["color"] == "#FF2E3440", "cluster color ARGB normalized")

        # 确认磁盘 SNBT 保留 d 后缀
        cluster_snbt_path = os.path.join(qdir, "quest_clusters", "1000000000000001.snbt")
        with open(cluster_snbt_path, "r", encoding="utf-8") as f:
            raw_text = f.read()
        check("1.0d" in raw_text and "4.5d" in raw_text, "cluster coords keep double suffix d")

        # 写入 editor/chapter 与 editor/book
        check(qc.save_editor_chapter("1000000000000001", {
            "background": "fib:textures/gui/quests/bg_test.png",
            "prerequisites": ["2000000000000001"],
            "decorative_lines": [{"nodes": ["q:2000000000000001", "q:2000000000000002"]}],
            "hidden_lines": [{"source": "q:2000000000000002", "dependency": "q:2000000000000001", "reveal_on_hover": True}],
        }), "save_editor_chapter")
        check(qc.save_editor_book({
            "sidebar_background": "fib:textures/gui/quests/bg_sidebar.png",
            "line_presets": [{"id": "gold_line", "name": "金线", "color": "#FFD700", "width": 1.5, "routing": "orthogonal"}],
        }), "save_editor_book")

        # 写入 scoring 与 limits
        check(qc.save_scoring({
            "quests": [{"quest": "2000000000000001", "score": 50, "node": "&e开局节点", "opens_settlement": True}],
            "settlement": {"title": "&6结算", "ranks": ["90=&6S", "0=&7C"], "speed": 1.25},
        }), "save_scoring")
        check(qc.save_limits({
            "personal": ["2000000000000001"],
            "quests": {"2000000000000002": 3},
            "batch": {"2000000000000002": 16},
            "rewards": {},
        }), "save_limits")

        # 重载验证
        qm = QuestManager(qdir)
        payload = qm.clusters_manager.to_payload(qm.chapters)
        check(payload["enabled"] is True, "qc enabled after reload")
        check("CH01" in payload["clusters"] and len(payload["clusters"]["CH01"]) == 1, "chapter mapped by id -> filename key")
        check(payload["editor_chapters"]["CH01"]["background"] == "fib:textures/gui/quests/bg_test.png", "editor bg reloaded")
        check(payload["editor_book"]["sidebar_background"] == "fib:textures/gui/quests/bg_sidebar.png", "book sidebar bg reloaded")
        check(len(payload["scoring"]["quests"]) == 1 and payload["scoring"]["quests"][0]["score"] == 50, "scoring reloaded")
        check("2000000000000001" in payload["limits"]["personal"], "limits personal reloaded")

        # 校验自前置警告 (CH01 的 prerequisite 指向自己内部的任务)
        val = qm.validate()
        types = {iss["type"] for iss in val["issues"]}
        check("chapter_self_prerequisite" in types, "detects chapter_self_prerequisite")

        # 收集材质引用
        tex_refs = qm.clusters_manager.collect_texture_refs()
        check("fib:textures/gui/quests/bg_test.png" in tex_refs, "collects chapter background ref")
        check("fib:textures/gui/quests/bg_sidebar.png" in tex_refs, "collects sidebar background ref")

        # 成员增删与删除任务集
        updated_m = qm.clusters_manager.set_cluster_members("1000000000000001", "3000000000000001", ["2000000000000002"], mode="remove")
        check(updated_m is not None and updated_m["members"] == ["2000000000000001"], "remove member")
        check(qm.clusters_manager.delete_cluster("1000000000000001", "3000000000000001") is True, "delete cluster")

    print("-" * 70)
    print(f"[PASS] 全部通过（共 {passed} 项断言）")


if __name__ == "__main__":
    run_tests()
