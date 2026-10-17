# -*- coding: utf-8 -*-
"""
FTB Quests 命令行任务工具 (AI & 开发者双用 CLI)
支持任务书列举、完整性校验、程序化对齐运算、浏览器渲染与双向写回。
"""

import os
import sys
import argparse
import webbrowser

# 确保 UTF-8 控制台
if sys.stdout and hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)

import server
from server import start_server, export_standalone_html, set_active_pack
from texture_extractor import get_extractor, TEXTURE_CACHE_DIR

class _DynamicQMProxy:
    def __getattr__(self, name):
        return getattr(server.qm, name)

qm = _DynamicQMProxy()


def cmd_textures(args):
    ext = get_extractor()
    target = args.item
    if target:
        data = ext.resolve_texture(target)
        if data:
            print(f"[+] 成功解析贴图: {target} -> {len(data)} 字节 PNG")
        else:
            print(f"[-] 未找到贴图: {target}")
    else:
        print("=" * 68)
        print(f"🎨 整合包真实贴图与模型索引统计")
        print("=" * 68)
        print(f"  - 纹理总数: {len(ext.texture_index)}")
        print(f"  - 模型总数: {len(ext.model_index)}")
        print(f"  - 成就总数: {len(ext.advancement_index)}")
        print(f"  - 缓存目录: {TEXTURE_CACHE_DIR}")
        print("=" * 68)
        print("提示: 可使用 'python ftb_quest_tool.py textures <item_id>' 测试单个物品贴图解析。")


def cmd_list(args):
    print("=" * 68)
    print(f"📖 FTB Quests 章节列表 (共 {len(qm.chapters)} 章, {len(qm.groups)} 大分组)")
    print("=" * 68)

    for gid, gtitle in qm.group_map.items():
        chs = [ch for ch in qm.chapters.values() if ch.get("group") == gid]
        if not chs:
            continue
        print(f"\n📂 分组: {gtitle} ({len(chs)} 篇)")
        for ch in chs:
            fname = ch.get("_filename")
            title = ch.get("title", fname)
            qcount = len(ch.get("quests", []))
            addon_str = f"[{ch.get('_addon_type')}]" if ch.get("_is_addon") else "[核心主线]"
            print(f"  * {fname:20} | {addon_str:16} | 任务: {qcount:2} 个 | 标题: {title}")

    # 未分组章节
    default_chs = [ch for ch in qm.chapters.values() if not ch.get("group") or ch.get("group") not in qm.group_map]
    if default_chs:
        print(f"\n📂 未分组章节 ({len(default_chs)} 篇)")
        for ch in default_chs:
            fname = ch.get("_filename")
            title = ch.get("title", fname)
            qcount = len(ch.get("quests", []))
            print(f"  * {fname:20} | 任务: {qcount:2} 个 | 标题: {title}")


def cmd_check(args):
    val = qm.validate()
    print("=" * 68)
    print(f"🔍 任务书完整性诊断报告")
    print(f"  - 章节总数: {val['total_chapters']}")
    print(f"  - 任务总数: {val['total_quests']}")
    print(f"  - 异常数  : {val['issues_count']}")
    print("=" * 68)

    if val["issues_count"] == 0:
        print("✅ 恭喜！未发现断链依赖或坐标重叠问题。")
    else:
        for idx, iss in enumerate(val["issues"], 1):
            sev = "❌ [严重错误]" if iss["severity"] == "error" else "⚠️ [排版警告]"
            print(f"{idx}. {sev} 章节: {iss['chapter']} | 任务: {iss['quest_id']}")
            print(f"   原因: {iss['message']}")


def cmd_align(args):
    """供 AI 或脚本直接调用的程序化对齐命令"""
    ch_key = args.chapter
    mode = args.mode
    quest_ids = args.quests
    grid = args.grid

    if not quest_ids:
        # 如果未指定具体任务，对该章节所有任务执行网格吸附
        if mode == "snap_grid":
            ch = qm.chapters.get(ch_key)
            if ch:
                quest_ids = [str(q["id"]) for q in ch.get("quests", [])]
        else:
            print("[-] 错误: 请指定要对齐的任务 ID 列表 (--quests ID1 ID2 ...)")
            return

    ok = qm.align_quests(ch_key, quest_ids, mode=mode, grid_snap=grid)
    if ok:
        qm.save_chapter(ch_key, create_backup=True)
        print(f"[+] 章节 [{ch_key}] 中 {len(quest_ids)} 个任务已执行 '{mode}' 对齐并保存回写！")
    else:
        print(f"[-] 对齐执行失败，请检查章节名或任务 ID 是否存在。")


def cmd_render(args):
    export_dir = os.path.join(SCRIPT_DIR, "exports")
    os.makedirs(export_dir, exist_ok=True)
    html_path = getattr(args, "output", "") or os.path.join(export_dir, "quest_preview.html")
    export_standalone_html(html_path)
    print(f"[+] 任务书已成功渲染至 HTML: {html_path}")
    if args.open:
        webbrowser.open(f"file:///{html_path}")


def cmd_export_image(args):
    from chapter_renderer import get_renderer
    renderer = get_renderer()
    ch_key = args.chapter
    scale = args.scale
    out = args.output

    export_dir = os.path.join(SCRIPT_DIR, "exports")
    os.makedirs(export_dir, exist_ok=True)

    if ch_key == "all":
        out_dir = out or export_dir
        os.makedirs(out_dir, exist_ok=True)
        count = 0
        print(f"[*] 正在批量导出全包 {len(qm.chapters)} 个章节的高清渲染图...")
        for ck in qm.chapters.keys():
            fn = os.path.join(out_dir, f"chapter_{ck}.png")
            if renderer.export_chapter_image(ck, fn, scale=scale):
                count += 1
                print(f"  [+] 已导出: {ck} -> {fn}")
        print(f"[+] 批量导出完成: 共成功导出 {count} 个章节图片到 {out_dir}")
    else:
        if not out:
            out = os.path.join(export_dir, f"chapter_{ch_key}.png")
        ok = renderer.export_chapter_image(ch_key, out, scale=scale)
        if ok:
            print(f"[+] 章节 [{ch_key}] 已成功导出高清渲染图: {out}")
            if args.open:
                webbrowser.open(f"file:///{os.path.abspath(out)}")
        else:
            print(f"[-] 导出失败，未找到章节: {ch_key}")

def cmd_rewards(args):
    """奖励表管理与奖池查看 CLI 命令"""
    target = args.table
    qm.load_all()
    summary_list = qm.get_all_reward_tables_summary()

    if target:
        table = qm.get_reward_table(target)
        if not table:
            print(f"[-] 未找到奖励表: {target}")
            return
        fname = table.get("_filename", target)
        title = table.get("title", fname)
        loot_size = table.get("loot_size", 1)
        rewards = table.get("rewards", [])
        total_w = sum(float(r.get("weight", 1.0)) for r in rewards)
        if total_w <= 0: total_w = 1.0

        print("=" * 72)
        print(f"🎁 奖励表奖池详情: [{fname}] {title}")
        print(f"   ID: {table.get('id')} | 图标: {table.get('icon')} | 抽取次数: {loot_size} | 总权重: {total_w:.2f}")
        if table.get("loot_crate"):
            print(f"   📦 战利品箱配置: {table['loot_crate']}")
        print("=" * 72)
        print(f"{'#':<3} {'类型':<8} {'权重':<8} {'概率':<8} {'数量':<5} {'物品/指令':<36}")
        print("-" * 72)
        for idx, r in enumerate(rewards, 1):
            w = float(r.get("weight", 1.0))
            pct = (w / total_w) * 100.0
            r_type = r.get("type", "item" if r.get("item") else ("command" if r.get("command") else "unknown"))
            cnt = r.get("count", 1)
            target_str = r.get("title") or r.get("command") or str(r.get("item"))
            if len(target_str) > 36:
                target_str = target_str[:33] + "..."
            print(f"{idx:<3} {r_type:<8} {w:<8.1f} {pct:<7.2f}% x{cnt:<4} {target_str:<36}")
        print("=" * 72)
    else:
        print("=" * 72)
        print(f"🎁 FTB Quests 奖励表概览 (全包共 {len(summary_list)} 组独立奖池)")
        print("=" * 72)
        print(f"{'序号':<5} {'文件名/Hex':<18} {'抽取':<6} {'总权重':<8} {'奖励项':<6} {'标题':<24}")
        print("-" * 72)
        for s in summary_list:
            print(f"[{s['order_index']:<2}]   {s['filename']:<18} x{s['loot_size']:<5} {s['total_weight']:<8.1f} {s['rewards_count']:<6} {s['title']:<24}")
        print("=" * 72)
        print("提示: 可使用 'python ftb_quest_tool.py rewards <table_hex_or_id>' 查看指定奖池的全部概率明细。")


def main():
    parser = argparse.ArgumentParser(description="FTB Quests 任务书 CLI 工具")
    parser.add_argument("--pack", type=str, default="", help="指定目标整合包根目录或版本目录")
    subparsers = parser.add_subparsers(dest="command", help="子命令")

    # list
    p_list = subparsers.add_parser("list", help="列出全部章节、分组与附属状态")

    # check
    p_check = subparsers.add_parser("check", help="完整性诊断与断链校验")

    # align
    p_align = subparsers.add_parser("align", help="对指定任务执行对齐/分布/网格吸附")
    p_align.add_argument("chapter", help="目标章节文件名 (如 10769A603E6964C4)")
    p_align.add_argument("mode", choices=["left", "right", "top", "bottom", "center_x", "center_y", "distribute_h", "distribute_v", "snap_grid"], help="对齐模式")
    p_align.add_argument("-q", "--quests", nargs="+", help="参与对齐的任务 ID 列表", default=[])
    p_align.add_argument("-g", "--grid", type=float, default=0.5, help="吸附网格步长 (默认 0.5)")

    # render
    p_render = subparsers.add_parser("render", help="导出离线 HTML 并在浏览器中呈现")
    p_render.add_argument("--output", help="自定义输出 HTML 路径 (默认 exports/quest_preview.html)", default="")
    p_render.add_argument("-o", "--open", action="store_true", help="自动在默认浏览器中打开")

    # export-image
    p_exp_img = subparsers.add_parser("export-image", help="导出章节高清渲染图片 (PNG)")
    p_exp_img.add_argument("chapter", help="章节文件名/ID 或 'all' (导出全包)")
    p_exp_img.add_argument("-o", "--output", help="输出图片路径或目录", default="")
    p_exp_img.add_argument("-s", "--scale", type=float, default=1.5, help="高清缩放比例 (默认 1.5)")
    p_exp_img.add_argument("--open", action="store_true", help="导出后自动打开图片")

    # rewards
    p_rewards = subparsers.add_parser("rewards", help="查看和管理奖励表 (Reward Tables)")
    p_rewards.add_argument("table", nargs="?", default="", help="可选：指定奖励表 Hex 文件名或 ID")

    # serve
    p_serve = subparsers.add_parser("serve", help="启动交互式 Web 编辑器")
    p_serve.add_argument("-p", "--port", type=int, default=8520, help="服务端口")
    p_serve.add_argument("--no-browser", action="store_true", help="不自动弹出浏览器")

    # textures
    p_textures = subparsers.add_parser("textures", help="检查贴图索引或测试物品材质解析")
    p_textures.add_argument("item", nargs="?", help="要测试解析的物品/方块/材质 ID (如 spore:scanner, create:gearbox)", default="")

    args = parser.parse_args()

    if args.pack:
        from server import set_active_pack
        set_active_pack(args.pack)

    if args.command == "list":
        cmd_list(args)
    elif args.command == "check":
        cmd_check(args)
    elif args.command == "rewards":
        cmd_rewards(args)
    elif args.command == "align":
        cmd_align(args)
    elif args.command == "render":
        cmd_render(args)
    elif args.command == "export-image":
        cmd_export_image(args)
    elif args.command == "textures":
        cmd_textures(args)
    elif args.command == "serve":
        start_server(port=args.port, open_browser=not args.no_browser)
    else:
        # 默认无参数启动可视化服务
        start_server(port=8520, open_browser=True)


if __name__ == "__main__":
    main()
