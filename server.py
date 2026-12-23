# -*- coding: utf-8 -*-
"""
FTB Quests 本地可视化服务与 API 引擎
纯 Python 标准库编写，无需额外 pip 依赖。
支持多线程并发响应（防 Edge/Chromium 预连接阻塞）、Quest Clusters (任务集) 完整读写与渲染、
游戏贴图动态解析输出、SNBT 双向保存回写、严格符合游戏实情的独立单文件离线 HTML 导出。
"""

import os
import re
import sys
import json
import base64
import socket
import threading
import webbrowser
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
import urllib.parse

# 确保 UTF-8 控制台
if sys.stdout and hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)

from typing import Optional, Dict
from quest_manager import QuestManager, find_quests_dir, SNBTDouble, SNBTLong
from texture_extractor import get_extractor, reset_extractor
from chapter_renderer import get_renderer, reset_renderer

CONFIG_FILE = os.path.join(SCRIPT_DIR, ".editor_config.json")
WEB_DIR = os.path.join(SCRIPT_DIR, "web")
INLINE_IMG_RE = re.compile(r"\{image:([^\s}]+)")

# 全局读写重入锁：保护多线程并发请求下的 qm / extractor 状态一致性
_state_lock = threading.RLock()


class ConcurrentQuestHTTPServer(ThreadingHTTPServer):
    """多线程 HTTP 服务：防止 Edge/Chromium 推测性预连接（Speculative Preconnect）卡死整个服务"""
    daemon_threads = True
    allow_reuse_address = True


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
    with _state_lock:
        try:
            quests_dir = find_quests_dir(pack_path)
            if not os.path.exists(quests_dir):
                return False
            qm = QuestManager(quests_dir)
            extractor = reset_extractor(qm.pack_root)
            reset_renderer(qm)
            save_pack_root(qm.pack_root)
            total_clusters = sum(len(d.get("clusters", [])) for d in qm.clusters_manager.chapter_clusters.values())
            print(f"[+] 当前已激活整合包: 《{qm.pack_name}》 (路径: {qm.pack_root})")
            print(f"    - 任务目录: {qm.quests_dir}")
            print(f"    - 章节数: {len(qm.chapters)}, 分组数: {len(qm.groups)}, 奖励表: {len(qm.reward_tables)}, 任务集: {total_clusters}")
            return True
        except Exception as e:
            print(f"[-] 激活整合包失败: {e}")
            return False


# 初始化载入默认或上次记忆的整合包
_saved = load_saved_pack_root()
if not _saved or not set_active_pack(_saved):
    set_active_pack()


class QuestEditorHandler(BaseHTTPRequestHandler):
    # 为空闲/预连接 socket 设置 15 秒读超时，避免线程长期挂起
    timeout = 15

    def log_message(self, format, *args):
        if "404" in format % args or "500" in format % args:
            super().log_message(format, *args)

    def handle_one_request(self):
        try:
            super().handle_one_request()
        except (socket.timeout, TimeoutError, ConnectionResetError, ConnectionAbortedError, BrokenPipeError):
            self.close_connection = True

    def _send_bytes(
        self,
        status: int,
        content_type: str,
        body: bytes,
        extra_headers: Optional[Dict[str, str]] = None,
    ):
        """统一二进制响应（强制带 Content-Length 与容错写入，杜绝浏览器连接挂起）"""
        try:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Access-Control-Allow-Origin", "*")
            if extra_headers:
                for k, v in extra_headers.items():
                    self.send_header(k, v)
            self.end_headers()
            if body:
                self.wfile.write(body)
        except (ConnectionResetError, ConnectionAbortedError, BrokenPipeError, socket.timeout, TimeoutError):
            self.close_connection = True

    def _send_json(self, status: int, payload):
        """统一 JSON 响应（带 Content-Length）"""
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send_bytes(status, "application/json; charset=utf-8", body)

    def _read_json_body(self) -> dict:
        content_length = int(self.headers.get("Content-Length", 0))
        post_data = self.rfile.read(content_length).decode("utf-8")
        return json.loads(post_data)

    def do_GET(self):
        parsed_url = urllib.parse.urlparse(self.path)
        path = parsed_url.path
        query = urllib.parse.parse_qs(parsed_url.query)

        if path == "/api/quests":
            with _state_lock:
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
                    "reward_tables": qm.reward_tables,
                    "quest_clusters": qm.clusters_manager.to_payload(qm.chapters),
                }
                body = json.dumps(response_data, ensure_ascii=False).encode("utf-8")
            self._send_bytes(200, "application/json; charset=utf-8", body)
            return

        elif path == "/api/addons":
            try:
                from addon_data import collect_addon_data
            except ImportError:
                from .addon_data import collect_addon_data
            with _state_lock:
                qm.load_all()
                res = collect_addon_data(qm.quests_dir, qm.chapters, qm.data)
            self._send_json(200, res)
            return

        elif path == "/api/quest_clusters":
            with _state_lock:
                qm.load_all()
                payload = qm.clusters_manager.to_payload(qm.chapters)
            self._send_json(200, payload)
            return

        elif path == "/api/current_pack":
            with _state_lock:
                total_quests = sum(len(ch.get("quests", [])) for ch in qm.chapters.values())
                total_clusters = sum(len(d.get("clusters", [])) for d in qm.clusters_manager.chapter_clusters.values())
                res = {
                    "pack_name": qm.pack_name,
                    "pack_path": qm.pack_root,
                    "quests_dir": qm.quests_dir,
                    "chapters_count": len(qm.chapters),
                    "quests_count": total_quests,
                    "groups_count": len(qm.groups),
                    "reward_tables_count": len(qm.reward_tables),
                    "clusters_count": total_clusters,
                }
            self._send_json(200, res)
            return

        elif path == "/api/reward_tables":
            with _state_lock:
                qm.load_all()
                tables = qm.get_all_reward_tables_summary()
            self._send_json(200, tables)
            return

        elif path == "/api/reward_table":
            table_id = query.get("id", [""])[0]
            with _state_lock:
                table = qm.get_reward_table(table_id)
                if table:
                    body = json.dumps(table, ensure_ascii=False).encode("utf-8")
                    self._send_bytes(200, "application/json; charset=utf-8", body)
                    return
            self._send_json(404, {"success": False, "error": f"奖励表不存在: {table_id}"})
            return

        elif path == "/api/validate":
            with _state_lock:
                qm.load_all()
                val = qm.validate()
            self._send_json(200, val)
            return

        elif path == "/api/texture":
            tex_id = query.get("id", [""])[0]
            if tex_id:
                with _state_lock:
                    data = extractor.resolve_texture(tex_id)
                if data:
                    self._send_bytes(200, "image/png", data, {"Cache-Control": "no-cache, must-revalidate"})
                    return
            self._send_json(404, {"success": False, "error": f"材质不存在: {tex_id}"})
            return

        elif path == "/api/shape":
            shape_name = query.get("shape", ["circle"])[0]
            kind = query.get("type", ["outline"])[0]
            with _state_lock:
                data = extractor.get_shape_texture_bytes(shape_name, kind)
            if data:
                self._send_bytes(200, "image/png", data, {"Cache-Control": "no-cache, must-revalidate"})
                return
            self._send_json(404, {"success": False, "error": f"形状贴图不存在: {shape_name}/{kind}"})
            return

        elif path == "/api/quest_icon":
            ch_key = query.get("ch", [""])[0]
            qid = query.get("id", [""])[0]
            data = None
            with _state_lock:
                ch = qm.chapters.get(ch_key)
                if ch and qid:
                    for q in ch.get("quests", []):
                        if str(q.get("id")) == qid:
                            data = extractor.get_quest_icon_bytes(q)
                            break
                if not data:
                    data = extractor.resolve_texture("ftbquests:book")
            if data:
                self._send_bytes(200, "image/png", data, {"Cache-Control": "no-cache, must-revalidate"})
                return
            self._send_json(404, {"success": False, "error": f"任务图标不存在: {qid}"})
            return

        elif path == "/api/export_chapter_image":
            import io
            ch_key = query.get("chapter", [""])[0]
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

            with _state_lock:
                if ch_key and ch_key in qm.chapters:
                    renderer = get_renderer()
                    img = renderer.render_chapter(ch_key, scale=scale)
                else:
                    img = None

            if img:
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
                self._send_bytes(
                    200,
                    "image/png",
                    data,
                    {"Content-Disposition": f'attachment; filename="chapter_{ch_key}.png"'},
                )
                return
            self._send_json(404, {"success": False, "error": f"章节不存在或渲染失败: {ch_key}"})
            return

        elif path == "/api/export_html":
            try:
                out_path = export_standalone_html()
                self._send_json(200, {"success": True, "path": out_path})
                return
            except Exception as e:
                self._send_json(500, {"success": False, "error": str(e)})
                return

        # 静态网页资源托管（强制 Content-Length）
        rel_path = "index.html" if path == "/" or not path else path.lstrip("/")
        file_path = os.path.abspath(os.path.join(WEB_DIR, rel_path))
        if file_path.startswith(os.path.abspath(WEB_DIR)) and os.path.isfile(file_path):
            if file_path.endswith(".html"):
                ctype = "text/html; charset=utf-8"
            elif file_path.endswith(".js"):
                ctype = "application/javascript; charset=utf-8"
            elif file_path.endswith(".css"):
                ctype = "text/css; charset=utf-8"
            elif file_path.endswith(".png"):
                ctype = "image/png"
            else:
                ctype = "application/octet-stream"
            with open(file_path, "rb") as f:
                raw = f.read()
            self._send_bytes(200, ctype, raw, {"Cache-Control": "no-cache"})
        else:
            self._send_bytes(404, "text/plain; charset=utf-8", b"404 Not Found")

    def do_POST(self):
        parsed_url = urllib.parse.urlparse(self.path)
        path = parsed_url.path

        if path == "/api/save":
            try:
                body = self._read_json_body()
                ch_key = body.get("chapter_key")
                ch_data = body.get("chapter")

                if ch_key and ch_data:
                    for q in ch_data.get("quests", []):
                        if "x" in q:
                            q["x"] = SNBTDouble(float(q["x"]))
                        if "y" in q:
                            q["y"] = SNBTDouble(float(q["y"]))
                        if "size" in q:
                            q["size"] = SNBTDouble(float(q["size"]))

                    with _state_lock:
                        qm.chapters[ch_key] = ch_data
                        success = qm.save_chapter(ch_key, create_backup=True)
                    self._send_json(200, {"success": success})
                    return
                raise ValueError("缺少 chapter_key 或 chapter 数据")
            except Exception as e:
                self._send_json(500, {"success": False, "error": str(e)})
                return

        elif path == "/api/clusters/save_chapter":
            try:
                body = self._read_json_body()
                ch_key = body.get("chapter_key")
                clusters = body.get("clusters", [])
                if not ch_key:
                    raise ValueError("缺少 chapter_key")
                with _state_lock:
                    file_key = qm.clusters_manager.resolve_chapter_file_key(ch_key, qm.chapters)
                    ch = qm.chapters.get(ch_key)
                    ch_id = str(ch.get("id", file_key)) if ch else file_key
                    ok = qm.clusters_manager.save_chapter_clusters(file_key, clusters, chapter_id=ch_id, create_backup=True)
                self._send_json(200, {"success": ok, "chapter_file_key": file_key})
                return
            except Exception as e:
                self._send_json(500, {"success": False, "error": str(e)})
                return

        elif path == "/api/clusters/save_editor":
            try:
                body = self._read_json_body()
                scope = body.get("scope", "chapter")
                with _state_lock:
                    if scope == "book":
                        ok = qm.clusters_manager.save_editor_book(body.get("data", {}), create_backup=True)
                        self._send_json(200, {"success": ok})
                        return
                    ch_key = body.get("chapter_key")
                    if not ch_key:
                        raise ValueError("缺少 chapter_key")
                    file_key = qm.clusters_manager.resolve_chapter_file_key(ch_key, qm.chapters)
                    ch = qm.chapters.get(ch_key)
                    ch_id = str(ch.get("id", file_key)) if ch else file_key
                    ok = qm.clusters_manager.save_editor_chapter(file_key, body.get("data", {}), chapter_id=ch_id, create_backup=True)
                self._send_json(200, {"success": ok, "chapter_file_key": file_key})
                return
            except Exception as e:
                self._send_json(500, {"success": False, "error": str(e)})
                return

        elif path == "/api/clusters/save_scoring":
            try:
                body = self._read_json_body()
                with _state_lock:
                    ok = qm.clusters_manager.save_scoring(body.get("scoring", body), create_backup=True)
                self._send_json(200, {"success": ok})
                return
            except Exception as e:
                self._send_json(500, {"success": False, "error": str(e)})
                return

        elif path == "/api/clusters/save_limits":
            try:
                body = self._read_json_body()
                with _state_lock:
                    ok = qm.clusters_manager.save_limits(body.get("limits", body), create_backup=True)
                self._send_json(200, {"success": ok})
                return
            except Exception as e:
                self._send_json(500, {"success": False, "error": str(e)})
                return

        elif path == "/api/save_reward_table":
            try:
                body = self._read_json_body()
                table_key = body.get("table_key")
                table_data = body.get("table_data")
                if table_key and table_data:
                    with _state_lock:
                        success = qm.save_reward_table(table_key, table_data, create_backup=True)
                    self._send_json(200, {"success": success})
                    return
                raise ValueError("缺少 table_key 或 table_data")
            except Exception as e:
                self._send_json(500, {"success": False, "error": str(e)})
                return

        elif path == "/api/switch_pack":
            try:
                body = self._read_json_body()
                target_path = body.get("pack_path", "").strip()
                if not target_path:
                    raise ValueError("请提供整合包路径")

                with _state_lock:
                    success = set_active_pack(target_path)
                    if not success:
                        raise ValueError(f"未在指定路径下找到任务目录 (需包含 config/ftbquests/quests): {target_path}")

                    total_quests = sum(len(ch.get("quests", [])) for ch in qm.chapters.values())
                    total_clusters = sum(len(d.get("clusters", [])) for d in qm.clusters_manager.chapter_clusters.values())
                    res = {
                        "success": True,
                        "pack_name": qm.pack_name,
                        "pack_path": qm.pack_root,
                        "quests_dir": qm.quests_dir,
                        "chapters_count": len(qm.chapters),
                        "quests_count": total_quests,
                        "groups_count": len(qm.groups),
                        "reward_tables_count": len(qm.reward_tables),
                        "clusters_count": total_clusters,
                    }
                self._send_json(200, res)
                return
            except Exception as e:
                self._send_json(400, {"success": False, "error": str(e)})
                return

        self._send_json(404, {"success": False, "error": f"Unknown endpoint: {path}"})


def _extract_item_ref(val) -> Optional[str]:
    if isinstance(val, str) and val.strip():
        return val.strip()
    if isinstance(val, dict):
        it_id = val.get("id")
        if isinstance(it_id, str) and it_id.strip():
            return it_id.strip()
    return None


def export_standalone_html(output_file: Optional[str] = None) -> str:
    """导出内嵌全量数据（含 Quest Clusters）与真实游戏贴图的离线单文件 HTML，双击即可离线高保真浏览与模拟"""
    if not output_file:
        output_file = os.path.join(SCRIPT_DIR, "exports", "quest_preview.html")
    out_path = os.path.abspath(output_file)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)

    with _state_lock:
        qm.load_all()
        template_path = os.path.join(WEB_DIR, "index.html")
        with open(template_path, "r", encoding="utf-8") as f:
            html_content = f.read()

        summary_list = qm.get_all_reward_tables_summary()
        total_quests = sum(len(ch.get("quests", [])) for ch in qm.chapters.values())
        qc_payload = qm.clusters_manager.to_payload(qm.chapters)

        embedded_data = {
            "pack_name": qm.pack_name,
            "pack_path": qm.pack_root,
            "quests_count": total_quests,
            "chapters_count": len(qm.chapters),
            "data": qm.data,
            "groups": qm.groups,
            "chapters": qm.chapters,
            "reward_tables": qm.reward_tables,
            "reward_tables_summary": summary_list,
            "quest_clusters": qc_payload,
        }
        json_str = json.dumps(embedded_data, ensure_ascii=False).replace("</", "<\\/")

        print(f"[*] 正在提取并内嵌《{qm.pack_name}》全包真实游戏贴图与 Quest Clusters 材质到离线预览文件...")
        embedded_textures = {}

        def embed_tex(ref: Optional[str], map_key: Optional[str] = None):
            if not ref:
                return
            key = map_key or f"tex:{ref}"
            if key in embedded_textures:
                return
            b = extractor.resolve_texture(ref)
            if b:
                embedded_textures[key] = f"data:image/png;base64,{base64.b64encode(b).decode('ascii')}"

        # 1. 形状贴图与 FTB 原版 GUI 材质
        shapes = ["circle", "square", "hexagon", "diamond", "rsquare", "gear", "heart", "octagon", "pentagon"]
        for s in shapes:
            for k in ["outline", "background"]:
                b = extractor.get_shape_texture_bytes(s, k)
                if b:
                    embedded_textures[f"shape:{s}:{k}"] = f"data:image/png;base64,{base64.b64encode(b).decode('ascii')}"

        gui_keys = [
            ("ftblibrary:textures/gui/background_squares.png", "gui:background_squares"),
            ("ftbquests:textures/gui/quest_locked.png", "gui:locked"),
            ("ftbquests:textures/gui/hidden.png", "gui:hidden"),
            ("ftbquests:book", "tex:ftbquests:book"),
        ]
        for tex_path, map_key in gui_keys:
            embed_tex(tex_path, map_key)

        # 2. 章节图标、任务图标、任务/奖励物品图标、章节大图、描述内嵌 {image:...}
        for ch_key, ch in qm.chapters.items():
            embed_tex(_extract_item_ref(ch.get("icon")))
            for q in ch.get("quests", []):
                qid = str(q.get("id"))
                b = extractor.get_quest_icon_bytes(q)
                if b:
                    embedded_textures[f"quest:{qid}"] = f"data:image/png;base64,{base64.b64encode(b).decode('ascii')}"

                for t in q.get("tasks", []):
                    if isinstance(t, dict):
                        embed_tex(_extract_item_ref(t.get("item")))
                        embed_tex(_extract_item_ref(t.get("icon")))
                for r in q.get("rewards", []):
                    if isinstance(r, dict):
                        embed_tex(_extract_item_ref(r.get("item")))
                        embed_tex(_extract_item_ref(r.get("icon")))

                desc = q.get("description", [])
                lines = desc if isinstance(desc, list) else [str(desc)]
                for ln in lines:
                    if isinstance(ln, str) and "{image:" in ln:
                        for m in INLINE_IMG_RE.finditer(ln):
                            embed_tex(m.group(1))

            for img in ch.get("images", []):
                embed_tex(img.get("image"))

        # 3. 奖励表图标与掉落物材质预缓存
        for s in summary_list:
            embed_tex(_extract_item_ref(s.get("icon")))
            for r in s.get("rewards", []):
                embed_tex(_extract_item_ref(r.get("item")))

        # 4. Quest Clusters 专属材质（章节背景、侧边栏背景、任务集背景/图标、结算页背景）
        for ref in qm.clusters_manager.collect_texture_refs():
            embed_tex(ref)

    tex_json = json.dumps(embedded_textures, ensure_ascii=False).replace("</", "<\\/")
    print(f"[+] 内嵌贴图提取完毕: 共内嵌 {len(embedded_textures)} 张高清游戏贴图")

    inject_script = f"""
    <script>
      window.IS_OFFLINE_EXPORT = true;
      window.EMBEDDED_QUEST_DATA = {json_str};
      window.EMBEDDED_TEXTURES = {tex_json};
    </script>
    """
    html_content = html_content.replace("</head>", f"{inject_script}\n</head>", 1)
    engine_js_path = os.path.join(WEB_DIR, "quest_engine.js")
    if os.path.exists(engine_js_path):
        with open(engine_js_path, "r", encoding="utf-8") as ef:
            engine_js = ef.read().replace("</script>", "<\\/script>")
        html_content = html_content.replace(
            '<script src="/quest_engine.js"></script>',
            f"<script>\n{engine_js}\n</script>",
            1,
        )

    with open(out_path, "w", encoding="utf-8") as f:
        f.write(html_content)
    return out_path


def start_server(port=8520, open_browser=True):
    with _state_lock:
        total_quests = sum(len(ch.get("quests", [])) for ch in qm.chapters.values())
        total_clusters = sum(len(d.get("clusters", [])) for d in qm.clusters_manager.chapter_clusters.values())
        pack_name = qm.pack_name
        pack_root = qm.pack_root
        quests_dir = qm.quests_dir
        chapters_cnt = len(qm.chapters)
        groups_cnt = len(qm.groups)
        rt_cnt = len(qm.reward_tables)

    last_error = None
    for candidate in range(port, port + 20):
        try:
            server = ConcurrentQuestHTTPServer(("127.0.0.1", candidate), QuestEditorHandler)
        except OSError as e:
            last_error = e
            continue

        url = f"http://127.0.0.1:{candidate}"
        if candidate != port:
            print(f"[!] 端口 {port} 被占用，已顺延至 {candidate}")
        print("=" * 68)
        print("  📖 FTB Quests + Quest Clusters 任务书高保真渲染与编辑器已启动！")
        print(f"  🔗 浏览器访问入口: {url}  (多线程并发模式)")
        print(f"  📦 当前整合包: 《{pack_name}》 ({pack_root})")
        print(f"  📂 监控任务目录: {quests_dir}")
        print(f"  📊 统计: {chapters_cnt} 章节 | {total_quests} 任务 | {groups_cnt} 分组 | {rt_cnt} 奖励表 | {total_clusters} 任务集")
        print("  🎨 实际游戏贴图 & Quest Clusters 渲染引擎: [已就绪]")
        print("  🤖 MCP Agent 入口: python mcp_server.py --pack \"" + pack_root + "\"")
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
