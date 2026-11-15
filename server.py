# -*- coding: utf-8 -*-
"""
FTB Quests 本地可视化服务与 API 引擎
纯 Python 标准库编写，无需额外 pip 依赖。
支持实时浏览器渲染、游戏贴图动态解析输出、SNBT 双向保存回写、独立单文件 HTML 导出。
"""

import os
import sys
import json
import base64
import webbrowser
from http.server import HTTPServer, BaseHTTPRequestHandler
import urllib.parse

# 确保 UTF-8 控制台
if sys.stdout and hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)

from typing import Optional
from quest_manager import QuestManager, find_quests_dir, SNBTDouble, SNBTLong
from texture_extractor import get_extractor, reset_extractor
from chapter_renderer import get_renderer, reset_renderer

CONFIG_FILE = os.path.join(SCRIPT_DIR, ".editor_config.json")
WEB_DIR = os.path.join(SCRIPT_DIR, "web")


def load_saved_pack_root() -> Optional[str]:
    """读取上次打开并成功加载的整合包目录"""
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                p = data.get("last_pack_path")
                if p and os.path.exists(p):
                    return p
        except Exception:
            pass
    return None


def save_pack_root(pack_path: str):
    """保存整合包路径到本地轻量级配置"""
    try:
        data = {}
        if os.path.exists(CONFIG_FILE):
            try:
                with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                    data = json.load(f)
            except Exception:
                pass
        data["last_pack_path"] = os.path.abspath(pack_path)
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception:
        pass


qm: QuestManager = None
extractor = None


def set_active_pack(pack_path: Optional[str] = None) -> bool:
    """动态热切换当前整合包，重载任务数据引擎与材质提取引擎"""
    global qm, extractor
    try:
        quests_dir = find_quests_dir(pack_path)
        if not os.path.exists(quests_dir):
            return False
        qm = QuestManager(quests_dir)
        extractor = reset_extractor(qm.pack_root)
        reset_renderer(qm)
        save_pack_root(qm.pack_root)
        print(f"[+] 当前已激活整合包: 《{qm.pack_name}》 (路径: {qm.pack_root})")
        print(f"    - 任务目录: {qm.quests_dir}")
        print(f"    - 章节数: {len(qm.chapters)}, 分组数: {len(qm.groups)}, 奖励表: {len(qm.reward_tables)}")
        return True
    except Exception as e:
        print(f"[-] 激活整合包失败: {e}")
        return False


# 初始化载入默认或上次记忆的整合包
_saved = load_saved_pack_root()
if not _saved or not set_active_pack(_saved):
    set_active_pack()


class QuestEditorHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        # 简化日志，避免控制台刷屏
        if "404" in format % args or "500" in format % args:
            super().log_message(format, *args)

    def _send_json(self, status: int, payload: dict):
        """统一 JSON 响应，杜绝 404 返回空 body 的情况（2026-10-20 报告 P3-2）"""
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        parsed_url = urllib.parse.urlparse(self.path)
        path = parsed_url.path
        query = urllib.parse.parse_qs(parsed_url.query)

        if path == "/api/quests":
            # 每次请求重新自盘读取，确保获取 AI 或外部工具的最新改动
            qm.load_all()
            total_quests = sum(len(ch.get("quests", [])) for ch in qm.chapters.values())
            response_data = {
                "pack_name": qm.pack_name,
                "pack_path": qm.pack_root,
                "quests_dir": qm.quests_dir,
                "quests_count": total_quests,
                "chapters_count": len(qm.chapters),
                "data": qm.data,
                "groups": qm.groups,
                "chapters": qm.chapters,
                "reward_tables": qm.reward_tables
            }
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(json.dumps(response_data, ensure_ascii=False).encode("utf-8"))
            return

        elif path == "/api/addons":
            # 附属模组数据：字段级 + 目录级自动发现（不绑定任何具体附属）
            qm.load_all()
            try:
                from addon_data import collect_addon_data
            except ImportError:
                from .addon_data import collect_addon_data
            res = collect_addon_data(qm.quests_dir, qm.chapters, qm.data)
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(json.dumps(res, ensure_ascii=False).encode("utf-8"))
            return

        elif path == "/api/current_pack":
            total_quests = sum(len(ch.get("quests", [])) for ch in qm.chapters.values())
            res = {
                "pack_name": qm.pack_name,
                "pack_path": qm.pack_root,
                "quests_dir": qm.quests_dir,
                "chapters_count": len(qm.chapters),
                "quests_count": total_quests,
                "groups_count": len(qm.groups),
                "reward_tables_count": len(qm.reward_tables)
            }
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(json.dumps(res, ensure_ascii=False).encode("utf-8"))
            return

        elif path == "/api/reward_tables":
            qm.load_all()
            tables = qm.get_all_reward_tables_summary()
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(json.dumps(tables, ensure_ascii=False).encode("utf-8"))
            return

        elif path == "/api/reward_table":
            table_id = query.get("id", [""])[0]
            table = qm.get_reward_table(table_id)
            if table:
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(json.dumps(table, ensure_ascii=False).encode("utf-8"))
                return
            self.send_response(404)
            self.end_headers()
            return

        elif path == "/api/validate":
            val = qm.validate()
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.end_headers()
            self.wfile.write(json.dumps(val, ensure_ascii=False).encode("utf-8"))
            return

        elif path == "/api/texture":
            tex_id = query.get("id", [""])[0]
            if tex_id:
                data = extractor.resolve_texture(tex_id)
                if data:
                    self.send_response(200)
                    self.send_header("Content-Type", "image/png")
                    self.send_header("Cache-Control", "no-cache, must-revalidate")
                    self.send_header("Access-Control-Allow-Origin", "*")
                    self.end_headers()
                    self.wfile.write(data)
                    return
            self._send_json(404, {"success": False, "error": f"材质不存在: {tex_id}"})
            return

        elif path == "/api/shape":
            shape_name = query.get("shape", ["circle"])[0]
            kind = query.get("type", ["outline"])[0]
            data = extractor.get_shape_texture_bytes(shape_name, kind)
            if data:
                self.send_response(200)
                self.send_header("Content-Type", "image/png")
                self.send_header("Cache-Control", "no-cache, must-revalidate")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(data)
                return
            self.send_response(404)
            self.end_headers()
            return

        elif path == "/api/quest_icon":
            ch_key = query.get("ch", [""])[0]
            qid = query.get("id", [""])[0]
            ch = qm.chapters.get(ch_key)
            if ch and qid:
                for q in ch.get("quests", []):
                    if str(q.get("id")) == qid:
                        data = extractor.get_quest_icon_bytes(q)
                        if data:
                            self.send_response(200)
                            self.send_header("Content-Type", "image/png")
                            self.send_header("Cache-Control", "no-cache, must-revalidate")
                            self.send_header("Access-Control-Allow-Origin", "*")
                            self.end_headers()
                            self.wfile.write(data)
                            return
            # 回退默认书本
            fallback_data = extractor.resolve_texture("ftbquests:book")
            if fallback_data:
                self.send_response(200)
                self.send_header("Content-Type", "image/png")
                self.end_headers()
                self.wfile.write(fallback_data)
                return
            self.send_response(404)
            self.end_headers()
            return

        elif path == "/api/export_chapter_image":
            import io
            from chapter_renderer import get_renderer
            ch_key = query.get("chapter", [""])[0]

            # scale 参数校验（2026-10-20 报告 P2-3）：
            # 原先非法值静默回退 2.0、且 0 / 负数 / 9999 全部放行，可能产出空图或 OOM。
            raw_scale = query.get("scale", ["2.0"])[0]
            try:
                scale = float(raw_scale)
            except (TypeError, ValueError):
                self._send_json(400, {
                    "success": False,
                    "error": f"非法 scale 参数: {raw_scale!r}，需为 0.25 ~ 4 之间的数字",
                })
                return
            if not (0.25 <= scale <= 4.0):
                self._send_json(400, {
                    "success": False,
                    "error": f"scale 超出允许范围 0.25 ~ 4: {scale}",
                })
                return

            if ch_key and ch_key in qm.chapters:
                renderer = get_renderer()
                img = renderer.render_chapter(ch_key, scale=scale)
                if img:
                    # 同时落盘保存到 exports/ 专门子目录
                    export_dir = os.path.join(SCRIPT_DIR, "exports")
                    os.makedirs(export_dir, exist_ok=True)
                    disk_path = os.path.join(export_dir, f"chapter_{ch_key}.png")
                    try:
                        img.save(disk_path, format="PNG")
                    except Exception:
                        pass

                    buf = io.BytesIO()
                    img.save(buf, format="PNG")
                    data = buf.getvalue()
                    self.send_response(200)
                    self.send_header("Content-Type", "image/png")
                    self.send_header("Content-Disposition", f'attachment; filename="chapter_{ch_key}.png"')
                    self.send_header("Access-Control-Allow-Origin", "*")
                    self.end_headers()
                    self.wfile.write(data)
                    return
            self._send_json(404, {"success": False, "error": f"章节不存在或渲染失败: {ch_key}"})
            return

        elif path == "/api/export_html":
            try:
                out_path = export_standalone_html()
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(json.dumps({"success": True, "path": out_path}).encode("utf-8"))
                return
            except Exception as e:
                self.send_response(500)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(json.dumps({"success": False, "error": str(e)}).encode("utf-8"))
                return

        # 静态网页资源托管
        file_path = os.path.join(WEB_DIR, "index.html" if path == "/" or not path else path.lstrip("/"))
        if os.path.exists(file_path) and os.path.isfile(file_path):
            self.send_response(200)
            if file_path.endswith(".html"):
                self.send_header("Content-Type", "text/html; charset=utf-8")
            elif file_path.endswith(".js"):
                self.send_header("Content-Type", "application/javascript; charset=utf-8")
            elif file_path.endswith(".css"):
                self.send_header("Content-Type", "text/css; charset=utf-8")
            elif file_path.endswith(".png"):
                self.send_header("Content-Type", "image/png")
            self.end_headers()
            with open(file_path, "rb") as f:
                self.wfile.write(f.read())
        else:
            self.send_response(404)
            self.end_headers()
            self.wfile.write(b"404 Not Found")

    def do_POST(self):
        parsed_url = urllib.parse.urlparse(self.path)
        path = parsed_url.path

        if path == "/api/save":
            content_length = int(self.headers.get("Content-Length", 0))
            post_data = self.rfile.read(content_length).decode("utf-8")
            try:
                body = json.loads(post_data)
                ch_key = body.get("chapter_key")
                ch_data = body.get("chapter")

                if ch_key and ch_data:
                    # 类型恢复：确保坐标 float 带 d 标记
                    for q in ch_data.get("quests", []):
                        if "x" in q: q["x"] = SNBTDouble(float(q["x"]))
                        if "y" in q: q["y"] = SNBTDouble(float(q["y"]))
                        if "size" in q: q["size"] = SNBTDouble(float(q["size"]))

                    qm.chapters[ch_key] = ch_data
                    success = qm.save_chapter(ch_key, create_backup=True)

                    self.send_response(200)
                    self.send_header("Content-Type", "application/json; charset=utf-8")
                    self.end_headers()
                    self.wfile.write(json.dumps({"success": success}).encode("utf-8"))
                    return
                else:
                    raise ValueError("缺少 chapter_key 或 chapter 数据")
            except Exception as e:
                self.send_response(500)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.end_headers()
                self.wfile.write(json.dumps({"success": False, "error": str(e)}).encode("utf-8"))
                return

        elif path == "/api/save_reward_table":
            content_length = int(self.headers.get("Content-Length", 0))
            post_data = self.rfile.read(content_length).decode("utf-8")
            try:
                body = json.loads(post_data)
                table_key = body.get("table_key")
                table_data = body.get("table_data")
                if table_key and table_data:
                    success = qm.save_reward_table(table_key, table_data, create_backup=True)
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json; charset=utf-8")
                    self.end_headers()
                    self.wfile.write(json.dumps({"success": success}).encode("utf-8"))
                    return
                else:
                    raise ValueError("缺少 table_key 或 table_data")
            except Exception as e:
                self.send_response(500)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.end_headers()
                self.wfile.write(json.dumps({"success": False, "error": str(e)}).encode("utf-8"))
        elif path == "/api/switch_pack":
            content_length = int(self.headers.get("Content-Length", 0))
            post_data = self.rfile.read(content_length).decode("utf-8")
            try:
                body = json.loads(post_data)
                target_path = body.get("pack_path", "").strip()
                if not target_path:
                    raise ValueError("请提供整合包路径")

                success = set_active_pack(target_path)
                if not success:
                    raise ValueError(f"未在指定路径下找到任务目录 (需包含 config/ftbquests/quests): {target_path}")

                total_quests = sum(len(ch.get("quests", [])) for ch in qm.chapters.values())
                res = {
                    "success": True,
                    "pack_name": qm.pack_name,
                    "pack_path": qm.pack_root,
                    "quests_dir": qm.quests_dir,
                    "chapters_count": len(qm.chapters),
                    "quests_count": total_quests,
                    "groups_count": len(qm.groups),
                    "reward_tables_count": len(qm.reward_tables)
                }
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(json.dumps(res, ensure_ascii=False).encode("utf-8"))
                return
            except Exception as e:
                self.send_response(400)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                self.wfile.write(json.dumps({"success": False, "error": str(e)}).encode("utf-8"))
                return

        self.send_response(404)
        self.end_headers()


def export_standalone_html(output_file: Optional[str] = None) -> str:
    """导出内嵌全量数据与真实游戏贴图的离线单文件 HTML，双击即可在任何电脑浏览器离线打开"""
    if not output_file:
        output_file = os.path.join(SCRIPT_DIR, "exports", "quest_preview.html")
    out_path = os.path.abspath(output_file)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)

    qm.load_all()
    template_path = os.path.join(WEB_DIR, "index.html")
    with open(template_path, "r", encoding="utf-8") as f:
        html_content = f.read()

    summary_list = qm.get_all_reward_tables_summary()
    total_quests = sum(len(ch.get("quests", [])) for ch in qm.chapters.values())
    embedded_data = {
        "pack_name": qm.pack_name,
        "pack_path": qm.pack_root,
        "quests_count": total_quests,
        "chapters_count": len(qm.chapters),
        "data": qm.data,
        "groups": qm.groups,
        "chapters": qm.chapters,
        "reward_tables": qm.reward_tables,
        "reward_tables_summary": summary_list
    }
    json_str = json.dumps(embedded_data, ensure_ascii=False)

    # 预提取所有节点边框、底图、任务图标及章节图片为 Base64
    print(f"[*] 正在提取并内嵌《{qm.pack_name}》全包真实游戏贴图到离线预览文件...")
    embedded_textures = {}

    # 1. 形状贴图与 FTB 原版 GUI 材质
    shapes = ["circle", "square", "hexagon", "diamond", "rsquare", "gear", "heart", "octagon", "pentagon"]
    for s in shapes:
        for k in ["outline", "background"]:
            b = extractor.get_shape_texture_bytes(s, k)
            if b:
                key = f"shape:{s}:{k}"
                embedded_textures[key] = f"data:image/png;base64,{base64.b64encode(b).decode('ascii')}"

    # 内嵌 FTB 核心背景网格与角标
    gui_keys = [
        ("ftblibrary:textures/gui/background_squares.png", "gui:background_squares"),
        ("ftbquests:textures/gui/quest_locked.png", "gui:locked"),
        ("ftbquests:textures/gui/hidden.png", "gui:hidden"),
        ("ftbquests:book", "tex:ftbquests:book")
    ]
    for tex_path, map_key in gui_keys:
        b = extractor.resolve_texture(tex_path)
        if b:
            embedded_textures[map_key] = f"data:image/png;base64,{base64.b64encode(b).decode('ascii')}"

    # 2. 任务图标与章节大图
    for ch_key, ch in qm.chapters.items():
        for q in ch.get("quests", []):
            qid = str(q.get("id"))
            b = extractor.get_quest_icon_bytes(q)
            if b:
                embedded_textures[f"quest:{qid}"] = f"data:image/png;base64,{base64.b64encode(b).decode('ascii')}"

        for img in ch.get("images", []):
            img_ref = img.get("image")
            if img_ref and f"tex:{img_ref}" not in embedded_textures:
                b = extractor.resolve_texture(img_ref)
                if b:
                    embedded_textures[f"tex:{img_ref}"] = f"data:image/png;base64,{base64.b64encode(b).decode('ascii')}"

    # 3. 奖励表图标与掉落物材质预缓存
    for s in summary_list:
        if s.get("icon") and f"tex:{s['icon']}" not in embedded_textures:
            b = extractor.resolve_texture(s["icon"])
            if b:
                embedded_textures[f"tex:{s['icon']}"] = f"data:image/png;base64,{base64.b64encode(b).decode('ascii')}"
        for r in s.get("rewards", []):
            it = r.get("item")
            if it and isinstance(it, str) and f"tex:{it}" not in embedded_textures:
                b = extractor.resolve_texture(it)
                if b:
                    embedded_textures[f"tex:{it}"] = f"data:image/png;base64,{base64.b64encode(b).decode('ascii')}"

    tex_json = json.dumps(embedded_textures, ensure_ascii=False)
    print(f"[+] 内嵌贴图提取完毕: 共内嵌 {len(embedded_textures)} 张高清游戏贴图")

    inject_script = f"""
    <script>
      // 离线内嵌任务书数据与真实贴图资源
      window.EMBEDDED_QUEST_DATA = {json_str};
      window.EMBEDDED_TEXTURES = {tex_json};

      async function loadAllData() {{
        allData = window.EMBEDDED_QUEST_DATA;
        updatePackDisplay();
        renderSidebar();
        const keys = Object.keys(allData.chapters);
        const firstValid = keys.find(k => (allData.chapters[k].quests || []).length > 0) || keys[0];
        if (firstValid) selectChapter(firstValid);
        showToast('已离线载入全量任务书与真实游戏贴图 (已内嵌 ' + Object.keys(window.EMBEDDED_TEXTURES).length + ' 个材质)');
      }}
    </script>
    """
    html_content = html_content.replace("</body>", f"{inject_script}\n</body>")

    out_path = os.path.abspath(output_file)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(html_content)
    return out_path


def start_server(port=8520, open_browser=True):
    total_quests = sum(len(ch.get("quests", [])) for ch in qm.chapters.values())
    # 端口占用时顺延重试。
    # ⚠️ 原实现写作 `while port < 8540`，当 --port 传入 ≥ 8540（README 示例中的 8888 就是）
    #    循环条件直接为假、函数体一次都不执行，进程静默退出 0，看起来像"服务没反应"。
    #    现改为「从请求端口起顺延最多 20 个」，并在全部失败时明确报错。
    last_error = None
    for candidate in range(port, port + 20):
        try:
            server = HTTPServer(("127.0.0.1", candidate), QuestEditorHandler)
        except OSError as e:
            last_error = e
            continue

        url = f"http://127.0.0.1:{candidate}"
        if candidate != port:
            print(f"[!] 端口 {port} 被占用，已顺延至 {candidate}")
        print("=" * 68)
        print("  📖 FTB Quests 任务书高保真渲染与编辑器已启动！")
        print(f"  🔗 浏览器访问入口: {url}")
        print(f"  📦 当前整合包: 《{qm.pack_name}》 ({qm.pack_root})")
        print(f"  📂 监控任务目录: {qm.quests_dir}")
        print(f"  📊 统计: {len(qm.chapters)} 章节 | {total_quests} 任务 | {len(qm.groups)} 分组 | {len(qm.reward_tables)} 奖励表")
        print("  🎨 实际游戏贴图实时渲染引擎: [已就绪]")
        print("  ⭐ 支持在网页中实时拖拽对齐、网格吸附、保存写回 SNBT、热切换整合包")
        print("  按 Ctrl+C 可停止服务")
        print("=" * 68)

        if open_browser:
            webbrowser.open(url)

        server.serve_forever()
        return

    print(f"[-] 无法启动服务：端口 {port} ~ {port + 19} 均不可用（{last_error}）")
    raise SystemExit(1)


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description="FTB Quests 任务书可视化服务与离线导出工具")
    parser.add_argument("--pack", type=str, default="", help="指定整合包根目录或版本目录 (如 .minecraft/versions/MyPack 或 .../config/ftbquests/quests)")
    parser.add_argument("--port", type=int, default=8520, help="服务端口 (默认 8520)")
    parser.add_argument("--no-browser", action="store_true", help="不自动打开浏览器")
    parser.add_argument("--export", type=str, nargs="?", const="default", default="", help="导出为单文件离线 HTML (默认保存至 exports/quest_preview.html)")
    args = parser.parse_args()

    if args.pack:
        if not set_active_pack(args.pack):
            print(f"[-] 警告: 未能从指定路径加载整合包: {args.pack}，已回退默认")

    if args.export:
        target = None if args.export == "default" else args.export
        path = export_standalone_html(target)
        print(f"[+] 已成功导出离线任务书预览文件: {path}")
        if not args.no_browser:
            webbrowser.open(f"file:///{path}")
    else:
        start_server(port=args.port, open_browser=not args.no_browser)
