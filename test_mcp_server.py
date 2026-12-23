# -*- coding: utf-8 -*-
"""
FTB Quests & Quest Clusters MCP Server 端到端回归测试
在临时整合包目录上验证 JSON-RPC 2.0 MCP 协议、全部核心工具 CRUD、Quest Clusters 编辑与离线 HTML 导出。
"""

import json
import os
import tempfile

from mcp_server import FTBQuestMCPServer

passed = 0


def check(cond, msg):
    global passed
    assert cond, f"ASSERTION FAILED: {msg}"
    passed += 1


def call_tool(srv: FTBQuestMCPServer, name: str, args: dict):
    resp = srv.handle_request({
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": name, "arguments": args},
    })
    check(resp is not None and "result" in resp, f"tool {name} returned result")
    res = resp["result"]
    check(res.get("isError") is False, f"tool {name} succeeded: {res}")
    return json.loads(res["content"][0]["text"])


def run_tests():
    print("=" * 70)
    print("FTB Quests MCP Server 回归测试")
    print("=" * 70)

    with tempfile.TemporaryDirectory() as tmp:
        qdir = os.path.join(tmp, "config", "ftbquests", "quests")
        os.makedirs(os.path.join(qdir, "chapters"), exist_ok=True)
        os.makedirs(os.path.join(qdir, "reward_tables"), exist_ok=True)
        with open(os.path.join(qdir, "data.snbt"), "w", encoding="utf-8") as f:
            f.write('{ version: 13, title: "MCPTestPack" }\n')
        with open(os.path.join(qdir, "chapter_groups.snbt"), "w", encoding="utf-8") as f:
            f.write('{ chapter_groups: [ { id: "1000000000000001", title: "测试分组" } ] }\n')

        srv = FTBQuestMCPServer()

        # 1. MCP initialize & tools/list & resources/list
        init = srv.handle_request({
            "jsonrpc": "2.0",
            "id": 0,
            "method": "initialize",
            "params": {"protocolVersion": "2024-11-05"},
        })
        check(init["result"]["protocolVersion"] == "2024-11-05", "initialize protocolVersion")
        tlist = srv.handle_request({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        tool_names = {t["name"] for t in tlist["result"]["tools"]}
        check({"switch_pack", "create_quest", "upsert_cluster", "export_offline_html", "validate_pack"}.issubset(tool_names), "core MCP tools registered")

        # 2. switch_pack & create_chapter
        info = call_tool(srv, "switch_pack", {"pack_path": tmp})
        check(info["pack_name"] == os.path.basename(tmp), "switch_pack loaded")

        ch = call_tool(srv, "create_chapter", {"filename": "ch_intro", "title": "&6序章", "group": "1000000000000001"})
        check(ch["success"] is True and ch["chapter"]["filename"] == "ch_intro", "create_chapter")

        # 3. create_quest & dependencies & align
        q1 = call_tool(srv, "create_quest", {
            "chapter_key": "ch_intro",
            "title": "&e第一步",
            "x": 0.0,
            "y": 0.0,
            "tasks": [{"type": "checkmark", "title": "确认阅读"}],
        })["quest"]
        q2 = call_tool(srv, "create_quest", {
            "chapter_key": "ch_intro",
            "title": "&a第二步",
            "x": 2.3,
            "y": 0.2,
            "dependencies": [q1["id"]],
            "hide_until_deps_complete": True,
        })["quest"]
        check(len(q1["id"]) == 16 and len(q2["id"]) == 16 and q1["id"] != q2["id"], "unique 16-hex quest IDs")

        # align_quests
        call_tool(srv, "align_quests", {"chapter_key": "ch_intro", "quest_ids": [q1["id"], q2["id"]], "mode": "top", "grid_snap": 0.5})
        got_q2 = call_tool(srv, "get_quest", {"quest_id": q2["id"]})["quest"]
        check(got_q2["y"] == 0.0, "align_quests persisted to SNBT")

        # 4. Quest Clusters CRUD via MCP
        cl = call_tool(srv, "upsert_cluster", {
            "chapter_key": "ch_intro",
            "title": "新手引导集",
            "subtitle": "点击展开",
            "color": "#2E3440",
            "default_expanded": False,
            "x": 1.0,
            "y": 0.0,
            "width": 4.0,
            "height": 1.0,
            "members": [q1["id"], q2["id"]],
        })["cluster"]
        check(len(cl["members"]) == 2, "upsert_cluster saved")

        call_tool(srv, "update_editor_extras", {
            "scope": "chapter",
            "chapter_key": "ch_intro",
            "updates": {"background": "minecraft:textures/block/stone.png"},
        })
        call_tool(srv, "update_scoring", {
            "upsert_quests": [{"quest": q1["id"], "score": 25, "node": "&e完成序章第一步"}],
            "settlement_updates": {"title": "&6测试结算"},
        })
        call_tool(srv, "update_limits", {"add_personal": [q1["id"]]})

        # 5. search_quests & validate_pack & resources/read
        hits = call_tool(srv, "search_quests", {"query": "新手引导集"})
        check(hits["count"] == 2, "search_quests matches cluster title")
        val = call_tool(srv, "validate_pack", {})
        check(val["issues_count"] == 0 and val["total_clusters"] == 1, f"validate_pack clean: {val}")

        res_read = srv.handle_request({
            "jsonrpc": "2.0",
            "id": 9,
            "method": "resources/read",
            "params": {"uri": "ftbquests://pack/overview"},
        })
        check("MCPTestPack" in res_read["result"]["contents"][0]["text"] or os.path.basename(tmp) in res_read["result"]["contents"][0]["text"], "resources/read overview")

        # 6. export_offline_html via MCP
        out_html = os.path.join(tmp, "preview.html")
        exp = call_tool(srv, "export_offline_html", {"output_file": out_html})
        check(exp["success"] is True and os.path.exists(out_html) and exp["size_bytes"] > 10000, "export_offline_html created file")
        with open(out_html, "r", encoding="utf-8") as f:
            html_txt = f.read()
        check("window.IS_OFFLINE_EXPORT = true" in html_txt and "新手引导集" in html_txt and "toggleSimMode" in html_txt, "offline HTML contains embedded clusters & sim engine")

        # 7. delete_quest cleans up dependencies & cluster refs
        del_res = call_tool(srv, "delete_quest", {"quest_id": q1["id"], "cleanup_references": True})
        check(del_res["removed_dependencies"] == 1 and del_res["removed_cluster_refs"] == 1, "delete_quest cleaned deps & cluster refs")

    print("-" * 70)
    print(f"[PASS] 全部通过（共 {passed} 项断言）")


if __name__ == "__main__":
    run_tests()
