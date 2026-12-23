# -*- coding: utf-8 -*-
"""
Quest Clusters (任务集) 模组完整读写与解析引擎
================================================

基于 Quest Clusters (modid: quest_clusters, rianfalltwilight-lab/quest-clusters)
源码规范实现（支持 1.20.1 Forge / 1.21.1 NeoForge）：
  - config/ftbquests/quests/quest_clusters/<chapter_id>.snbt
  - config/ftbquests/quests/quest_clusters/editor/<chapter_id>.snbt
  - config/ftbquests/quests/quest_clusters/editor/book.snbt
  - config/ftbquests/quests/quest_clusters/scoring.snbt
  - config/ftbquests/quests/quest_clusters/limits.snbt
  - Canvas elements (quest_enhance:text_v3 / text_v2 / text / gif_v1 / video_v1 / decorative_anchor)
  - Description tables ({quest_enhance_table:<base64url+zlib+json>})
  - Custom task type (quest_clusters:cluster)
"""

import base64
import json
import os
import re
import shutil
import time
import zlib
from typing import Any, Dict, List, Optional, Tuple

try:
    from .snbt import parse, serialize, SNBTDouble, SNBTFloat, SNBTLong, SNBTByte
except ImportError:
    from snbt import parse, serialize, SNBTDouble, SNBTFloat, SNBTLong, SNBTByte


# ---------------------------------------------------------------------------
# 常量与工具函数
# ---------------------------------------------------------------------------

DEFAULT_CLUSTER_COLOR = "#FF3B4252"
VALID_BG_MODES = {"stretch", "tile", "nine_slice"}
VALID_ROUTING = {"straight", "bezier", "orthogonal", "arc"}
VALID_SETTLEMENT_THEMES = {
    "credits", "report", "neon", "terminal", "podium",
    "journey", "arcade", "grimoire", "telemetry", "retro",
}
VALID_PARTICLES = {
    "theme", "none", "confetti", "sakura", "snow",
    "embers", "fireworks", "starlight", "matrix", "runes",
}
VALID_FINALES = {"theme", "none", "shockwave", "fireworks", "spotlight", "glitch"}

TABLE_TAG_RE = re.compile(r"\{quest_enhance_table:([A-Za-z0-9_\-]+)\}")


def normalize_hex_id(raw: Any) -> str:
    """规范化 FTB Quests / Quest Clusters ID（去前导 #，16位十六进制大写，非16位原样保留）"""
    if raw is None:
        return ""
    s = str(raw).strip()
    if s.startswith("#"):
        s = s[1:].strip()
    if len(s) == 16 and all(c in "0123456789abcdefABCDEF" for c in s):
        return s.upper()
    return s


def normalize_argb(color: Any, default: str = DEFAULT_CLUSTER_COLOR) -> str:
    """规范化 ARGB 十六进制颜色字符串 (#AARRGGBB)"""
    if not color:
        return default
    s = str(color).strip()
    if not s.startswith("#"):
        s = "#" + s
    hex_part = s[1:]
    if len(hex_part) == 6 and all(c in "0123456789abcdefABCDEF" for c in hex_part):
        return "#FF" + hex_part.upper()
    if len(hex_part) == 8 and all(c in "0123456789abcdefABCDEF" for c in hex_part):
        return "#" + hex_part.upper()
    return default


def _strip_internal(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {
            k: _strip_internal(v)
            for k, v in obj.items()
            if not (isinstance(k, str) and k.startswith("_"))
        }
    if isinstance(obj, list):
        return [_strip_internal(v) for v in obj]
    return obj


def _jsonable(obj: Any) -> Any:
    if isinstance(obj, dict):
        return {str(k): _jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_jsonable(v) for v in obj]
    if isinstance(obj, bool) or obj is None or isinstance(obj, str):
        return obj
    if isinstance(obj, float):
        return float(obj)
    if isinstance(obj, int):
        return int(obj)
    return str(obj)


# ---------------------------------------------------------------------------
# Quest Enhance / Quest Clusters Canvas Element & Description Table 解码
# ---------------------------------------------------------------------------

def parse_canvas_element(click_str: Any) -> Optional[Dict[str, Any]]:
    """
    解析存储在 FTB ChapterImage.click 中的 Quest Clusters Editor 画布元素：
      - quest_enhance:text_v3:<scale>:<font_len>:<font><text>
      - quest_enhance:text_v2:<font_len>:<font><text>
      - quest_enhance:text:<text>
      - quest_enhance:gif_v1:<resource_location>
      - quest_enhance:video_v1:<path>
      - quest_enhance:decorative_anchor:<uuid>
    """
    if not click_str or not isinstance(click_str, str):
        return None
    s = click_str.strip()
    if not s.startswith("quest_enhance:"):
        return None
    body = s[len("quest_enhance:"):]

    if body.startswith("text_v3:"):
        rest = body[len("text_v3:"):]
        parts = rest.split(":", 2)
        if len(parts) == 3:
            try:
                scale = max(0.05, min(10.0, float(parts[0])))
                font_len = int(parts[1])
                tail = parts[2]
                font = tail[:font_len] if font_len > 0 else "minecraft:default"
                text = tail[font_len:]
                return {"kind": "text", "scale": scale, "font": font, "text": text}
            except Exception:
                pass
    if body.startswith("text_v2:"):
        rest = body[len("text_v2:"):]
        parts = rest.split(":", 1)
        if len(parts) == 2:
            try:
                font_len = int(parts[0])
                tail = parts[1]
                font = tail[:font_len] if font_len > 0 else "minecraft:default"
                text = tail[font_len:]
                return {"kind": "text", "scale": 1.0, "font": font, "text": text}
            except Exception:
                pass
    if body.startswith("text:"):
        return {
            "kind": "text",
            "scale": 1.0,
            "font": "minecraft:default",
            "text": body[len("text:"):],
        }
    if body.startswith("gif_v1:"):
        return {"kind": "gif", "resource": body[len("gif_v1:"):]}
    if body.startswith("video_v1:"):
        return {"kind": "video", "path": body[len("video_v1:"):]}
    if body.startswith("decorative_anchor:"):
        return {"kind": "decorative_anchor", "uuid": body[len("decorative_anchor:"):]}
    return None


def decode_description_table(payload: str) -> Optional[Dict[str, Any]]:
    """
    解码 {quest_enhance_table:<payload>}：
    unpadded base64url -> zlib.decompress -> UTF-8 JSON
    """
    if not payload or not isinstance(payload, str):
        return None
    try:
        padded = payload + "=" * ((4 - len(payload) % 4) % 4)
        raw = base64.urlsafe_b64decode(padded.encode("ascii"))
        text = zlib.decompress(raw).decode("utf-8")
        data = json.loads(text)
        if isinstance(data, dict):
            return data
    except Exception:
        return None
    return None


def extract_description_tables_from_chapters(chapters: Dict[str, Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """扫描全包任务描述中的 {quest_enhance_table:...} 并预解码供前端离线渲染"""
    decoded: Dict[str, Dict[str, Any]] = {}
    for ch in chapters.values():
        for q in ch.get("quests", []):
            desc = q.get("description", [])
            lines = desc if isinstance(desc, list) else [str(desc)]
            for ln in lines:
                if not isinstance(ln, str) or "quest_enhance_table:" not in ln:
                    continue
                for m in TABLE_TAG_RE.finditer(ln):
                    payload = m.group(1)
                    if payload not in decoded:
                        tbl = decode_description_table(payload)
                        if tbl is not None:
                            decoded[payload] = tbl
    return decoded


# ---------------------------------------------------------------------------
# QuestClustersManager 主类
# ---------------------------------------------------------------------------

class QuestClustersManager:
    """
    管理 config/ftbquests/quests/quest_clusters/ 下的全部结构化配置。
    严格按照 Quest Clusters 模组源码的 SNBT schema 读写，带时间戳 .bak 备份。
    """

    def __init__(self, quests_dir: str):
        self.quests_dir = os.path.abspath(quests_dir)
        self.root_dir = os.path.join(self.quests_dir, "quest_clusters")
        self.editor_dir = os.path.join(self.root_dir, "editor")

        # chapter_key (文件名不含 .snbt) -> parsed dict {version, chapter, clusters: [...]}
        self.chapter_clusters: Dict[str, Dict[str, Any]] = {}
        # chapter_key -> parsed dict {version, chapter, background, prerequisites, ...}
        self.editor_chapters: Dict[str, Dict[str, Any]] = {}
        # book.snbt -> {version, sidebar_background, line_presets}
        self.editor_book: Dict[str, Any] = {}
        # scoring.snbt -> {version, quests: [...], settlement: {...}}
        self.scoring: Dict[str, Any] = {}
        # limits.snbt -> {quests: {}, rewards: {}, personal: [], batch: {}}
        self.limits: Dict[str, Any] = {}

        self.load_all()

    @property
    def exists(self) -> bool:
        return os.path.isdir(self.root_dir)

    def _safe_read_snbt(self, path: str) -> Optional[Dict[str, Any]]:
        if not os.path.isfile(path):
            return None
        try:
            with open(path, "r", encoding="utf-8-sig") as f:
                parsed = parse(f.read())
            return parsed if isinstance(parsed, dict) else None
        except Exception:
            return None

    def _safe_write_snbt(self, path: str, data: Dict[str, Any], create_backup: bool = True) -> bool:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        to_save = _strip_internal(data)
        try:
            if create_backup and os.path.exists(path):
                bak = path + f".{int(time.time())}.bak"
                shutil.copy2(path, bak)
            text = serialize(to_save)
            with open(path, "w", encoding="utf-8", newline="\n") as f:
                f.write(text)
                f.write("\n")
            return True
        except Exception as e:
            print(f"[-] 保存 Quest Clusters 文件失败 {path}: {e}")
            return False

    def load_all(self):
        self.chapter_clusters.clear()
        self.editor_chapters.clear()
        self.editor_book = {}
        self.scoring = {}
        self.limits = {}

        if not os.path.isdir(self.root_dir):
            return

        reserved_top = {"scoring.snbt", "limits.snbt", "migrations.snbt", "migration_notice.snbt"}

        # 1. 章节任务集 quest_clusters/<chapter>.snbt
        for fn in sorted(os.listdir(self.root_dir)):
            if not fn.endswith(".snbt") or fn in reserved_top:
                continue
            fp = os.path.join(self.root_dir, fn)
            parsed = self._safe_read_snbt(fp)
            if parsed is not None:
                key = fn[:-5]
                parsed["_filename"] = key
                parsed["_filepath"] = fp
                self.chapter_clusters[key] = parsed

        # 2. scoring.snbt
        scoring_fp = os.path.join(self.root_dir, "scoring.snbt")
        parsed_scoring = self._safe_read_snbt(scoring_fp)
        if parsed_scoring is not None:
            self.scoring = parsed_scoring

        # 3. limits.snbt
        limits_fp = os.path.join(self.root_dir, "limits.snbt")
        parsed_limits = self._safe_read_snbt(limits_fp)
        if parsed_limits is not None:
            self.limits = parsed_limits

        # 4. editor/ 目录
        if os.path.isdir(self.editor_dir):
            book_fp = os.path.join(self.editor_dir, "book.snbt")
            parsed_book = self._safe_read_snbt(book_fp)
            if parsed_book is not None:
                self.editor_book = parsed_book

            for fn in sorted(os.listdir(self.editor_dir)):
                if not fn.endswith(".snbt") or fn == "book.snbt":
                    continue
                fp = os.path.join(self.editor_dir, fn)
                parsed = self._safe_read_snbt(fp)
                if parsed is not None:
                    key = fn[:-5]
                    parsed["_filename"] = key
                    parsed["_filepath"] = fp
                    self.editor_chapters[key] = parsed

    # -----------------------------------------------------------------------
    # 章节匹配辅助（同时兼容按 chapter filename 或 chapter.id 查表）
    # -----------------------------------------------------------------------

    def resolve_chapter_file_key(self, chapter_key_or_id: str, chapters: Optional[Dict[str, Dict[str, Any]]] = None) -> str:
        """解析章节对应的 quest_clusters 文件名键（优先已有文件名，其次章节 id）"""
        if chapter_key_or_id in self.chapter_clusters or chapter_key_or_id in self.editor_chapters:
            return chapter_key_or_id
        if chapters and chapter_key_or_id in chapters:
            ch = chapters[chapter_key_or_id]
            cid = str(ch.get("id", "")).strip()
            if cid and (cid in self.chapter_clusters or cid in self.editor_chapters):
                return cid
            return chapter_key_or_id
        return chapter_key_or_id

    def get_clusters_for_chapter(self, chapter_key: str, chapter_id: str = "") -> List[Dict[str, Any]]:
        """获取指定章节的任务集列表（兼容按文件名或 16 位章节 ID 索引）"""
        doc = self.chapter_clusters.get(chapter_key)
        if doc is None and chapter_id:
            doc = self.chapter_clusters.get(chapter_id) or self.chapter_clusters.get(chapter_id.upper())
        if not doc:
            return []
        return list(doc.get("clusters", []))

    def get_editor_for_chapter(self, chapter_key: str, chapter_id: str = "") -> Dict[str, Any]:
        """获取指定章节的 editor extras"""
        doc = self.editor_chapters.get(chapter_key)
        if doc is None and chapter_id:
            doc = self.editor_chapters.get(chapter_id) or self.editor_chapters.get(chapter_id.upper())
        return doc or {}

    def get_cluster_index(self) -> Dict[str, Dict[str, Any]]:
        """返回全局 {cluster_id: {chapter, cluster}} 索引"""
        idx: Dict[str, Dict[str, Any]] = {}
        for ch_key, doc in self.chapter_clusters.items():
            for c in doc.get("clusters", []):
                cid = normalize_hex_id(c.get("id"))
                if cid:
                    idx[cid] = {"chapter": ch_key, "cluster": c}
        return idx

    # -----------------------------------------------------------------------
    # 规范化与写回 API
    # -----------------------------------------------------------------------

    @staticmethod
    def normalize_cluster_dict(cluster: Dict[str, Any]) -> Dict[str, Any]:
        """将任务集字典规范化为符合 Quest Clusters ClusterNbt.java 规范的 SNBT 结构"""
        cid = normalize_hex_id(cluster.get("id"))
        if not cid:
            raise ValueError("cluster 必须包含非空 id")

        out: Dict[str, Any] = {
            "id": cid,
            "title": str(cluster.get("title", ""))[:128],
        }
        subtitle = str(cluster.get("subtitle", "") or "")[:256]
        if subtitle:
            out["subtitle"] = subtitle
        out["color"] = normalize_argb(cluster.get("color"), DEFAULT_CLUSTER_COLOR)
        out["default_expanded"] = bool(cluster.get("default_expanded", True))
        out["x"] = SNBTDouble(float(cluster.get("x", 0.0)))
        out["y"] = SNBTDouble(float(cluster.get("y", 0.0)))
        w = max(0.5, min(64.0, float(cluster.get("width", 3.0))))
        h = max(0.5, min(64.0, float(cluster.get("height", 1.0))))
        out["width"] = SNBTDouble(w)
        out["height"] = SNBTDouble(h)

        # 去重并保持顺序
        seen = set()
        members = []
        for m in cluster.get("members", []) or []:
            nm = normalize_hex_id(m)
            if nm and nm not in seen:
                seen.add(nm)
                members.append(nm)
                if len(members) >= 512:
                    break
        out["members"] = members

        # 可选 style 复合标签
        raw_style = cluster.get("style")
        if isinstance(raw_style, dict) and raw_style:
            style: Dict[str, Any] = {}
            for ckey in ("title_color", "subtitle_color", "border_color", "frame_color"):
                if raw_style.get(ckey):
                    style[ckey] = normalize_argb(raw_style[ckey])
            bg = str(raw_style.get("background", "") or "")[:256]
            if bg:
                style["background"] = bg
                bg_mode = str(raw_style.get("background_mode", "stretch") or "stretch")
                if bg_mode not in VALID_BG_MODES:
                    bg_mode = "stretch"
                style["background_mode"] = bg_mode
                if bg_mode == "nine_slice":
                    sb = max(0, min(64, int(raw_style.get("slice_border", 4))))
                    style["slice_border"] = sb
                if raw_style.get("background_on_frame"):
                    style["background_on_frame"] = True
            if raw_style.get("free_box"):
                style["free_box"] = True
            icon = str(raw_style.get("icon", "") or "")[:1024]
            if icon:
                style["icon"] = icon
            if style:
                out["style"] = style

        return out

    def save_chapter_clusters(
        self,
        chapter_key: str,
        clusters: List[Dict[str, Any]],
        chapter_id: Optional[str] = None,
        create_backup: bool = True,
    ) -> bool:
        """保存章节任务集至 quest_clusters/<chapter_key>.snbt"""
        norm_clusters = [self.normalize_cluster_dict(c) for c in clusters]
        ch_id_val = str(chapter_id or chapter_key)
        payload = {
            "version": 1,
            "chapter": ch_id_val,
            "clusters": norm_clusters,
        }
        fp = os.path.join(self.root_dir, f"{chapter_key}.snbt")
        ok = self._safe_write_snbt(fp, payload, create_backup=create_backup)
        if ok:
            payload["_filename"] = chapter_key
            payload["_filepath"] = fp
            self.chapter_clusters[chapter_key] = payload
        return ok

    def upsert_cluster(
        self,
        chapter_key: str,
        cluster: Dict[str, Any],
        chapter_id: Optional[str] = None,
        create_backup: bool = True,
    ) -> Dict[str, Any]:
        """新增或更新章节中的单个任务集并落盘"""
        norm = self.normalize_cluster_dict(cluster)
        existing = list(self.get_clusters_for_chapter(chapter_key))
        updated = False
        for i, c in enumerate(existing):
            if normalize_hex_id(c.get("id")) == norm["id"]:
                existing[i] = norm
                updated = True
                break
        if not updated:
            existing.append(norm)
        self.save_chapter_clusters(chapter_key, existing, chapter_id=chapter_id, create_backup=create_backup)
        return norm

    def delete_cluster(self, chapter_key: str, cluster_id: str, create_backup: bool = True) -> bool:
        """删除指定章节中的一个任务集"""
        target = normalize_hex_id(cluster_id)
        existing = list(self.get_clusters_for_chapter(chapter_key))
        new_list = [c for c in existing if normalize_hex_id(c.get("id")) != target]
        if len(new_list) == len(existing):
            return False
        return self.save_chapter_clusters(chapter_key, new_list, create_backup=create_backup)

    def set_cluster_members(
        self,
        chapter_key: str,
        cluster_id: str,
        members: List[str],
        mode: str = "replace",
        create_backup: bool = True,
    ) -> Optional[Dict[str, Any]]:
        """设置/追加/移除任务集成员（mode: replace | add | remove）"""
        target = normalize_hex_id(cluster_id)
        existing = list(self.get_clusters_for_chapter(chapter_key))
        for i, c in enumerate(existing):
            if normalize_hex_id(c.get("id")) == target:
                cur = [normalize_hex_id(m) for m in c.get("members", [])]
                incoming = [normalize_hex_id(m) for m in members if normalize_hex_id(m)]
                if mode == "add":
                    merged = list(cur)
                    for m in incoming:
                        if m not in merged:
                            merged.append(m)
                    c["members"] = merged
                elif mode == "remove":
                    rem = set(incoming)
                    c["members"] = [m for m in cur if m not in rem]
                else:
                    c["members"] = incoming
                existing[i] = self.normalize_cluster_dict(c)
                self.save_chapter_clusters(chapter_key, existing, create_backup=create_backup)
                return existing[i]
        return None

    def save_editor_chapter(
        self,
        chapter_key: str,
        extras: Dict[str, Any],
        chapter_id: Optional[str] = None,
        create_backup: bool = True,
    ) -> bool:
        """保存 quest_clusters/editor/<chapter_key>.snbt"""
        payload: Dict[str, Any] = {
            "version": 1,
            "chapter": str(chapter_id or extras.get("chapter") or chapter_key),
        }
        if extras.get("background"):
            payload["background"] = str(extras["background"])
        if extras.get("prerequisites"):
            payload["prerequisites"] = [normalize_hex_id(x) for x in extras["prerequisites"] if normalize_hex_id(x)]
        if extras.get("decorative_lines"):
            lines = []
            for dl in extras["decorative_lines"]:
                if isinstance(dl, dict) and isinstance(dl.get("nodes"), list):
                    nodes = [str(n).strip() for n in dl["nodes"] if str(n).strip()]
                    if len(nodes) >= 2:
                        lines.append({"nodes": nodes})
            if lines:
                payload["decorative_lines"] = lines
        if extras.get("line_preset"):
            payload["line_preset"] = str(extras["line_preset"])
        if extras.get("node_line_presets"):
            payload["node_line_presets"] = [
                {"node": str(x["node"]), "preset": str(x["preset"])}
                for x in extras["node_line_presets"]
                if isinstance(x, dict) and x.get("node") and x.get("preset")
            ]
        if extras.get("hidden_lines"):
            hl = []
            for item in extras["hidden_lines"]:
                if isinstance(item, dict) and item.get("source") and item.get("dependency"):
                    entry: Dict[str, Any] = {
                        "source": str(item["source"]),
                        "dependency": str(item["dependency"]),
                    }
                    if item.get("reveal_on_hover"):
                        entry["reveal_on_hover"] = True
                    hl.append(entry)
            if hl:
                payload["hidden_lines"] = hl
        if extras.get("quests"):
            qlist = []
            for qe in extras["quests"]:
                if isinstance(qe, dict) and qe.get("id"):
                    qitem: Dict[str, Any] = {"id": normalize_hex_id(qe["id"])}
                    if qe.get("box_background"):
                        qitem["box_background"] = str(qe["box_background"])
                    if qe.get("view_background"):
                        qitem["view_background"] = str(qe["view_background"])
                    if qe.get("disable_scroll_paging"):
                        qitem["disable_scroll_paging"] = True
                    qlist.append(qitem)
            if qlist:
                payload["quests"] = qlist
        if extras.get("box_select_excluded_images"):
            payload["box_select_excluded_images"] = sorted({
                normalize_hex_id(x) for x in extras["box_select_excluded_images"] if normalize_hex_id(x)
            })

        fp = os.path.join(self.editor_dir, f"{chapter_key}.snbt")
        ok = self._safe_write_snbt(fp, payload, create_backup=create_backup)
        if ok:
            payload["_filename"] = chapter_key
            payload["_filepath"] = fp
            self.editor_chapters[chapter_key] = payload
        return ok

    def save_editor_book(self, book: Dict[str, Any], create_backup: bool = True) -> bool:
        """保存 quest_clusters/editor/book.snbt"""
        payload: Dict[str, Any] = {"version": 1}
        if book.get("sidebar_background"):
            payload["sidebar_background"] = str(book["sidebar_background"])
        if book.get("line_presets"):
            presets = []
            for p in book["line_presets"][:64]:
                if not isinstance(p, dict) or not p.get("id"):
                    continue
                item: Dict[str, Any] = {
                    "id": str(p["id"])[:32],
                    "name": str(p.get("name", p["id"]))[:64],
                }
                if p.get("texture"):
                    item["texture"] = str(p["texture"])[:256]
                scroll = float(p.get("scroll", 0.0))
                if scroll != 0.0:
                    item["scroll"] = SNBTFloat(max(-20.0, min(20.0, scroll)))
                color = normalize_argb(p.get("color"), "#FFFFFFFF")
                if color != "#FFFFFFFF":
                    item["color"] = color
                width = float(p.get("width", 1.0))
                if width != 1.0:
                    item["width"] = SNBTFloat(max(0.25, min(4.0, width)))
                routing = str(p.get("routing", "straight"))
                if routing in VALID_ROUTING and routing != "straight":
                    item["routing"] = routing
                presets.append(item)
            if presets:
                payload["line_presets"] = presets

        fp = os.path.join(self.editor_dir, "book.snbt")
        ok = self._safe_write_snbt(fp, payload, create_backup=create_backup)
        if ok:
            self.editor_book = payload
        return ok

    def save_scoring(self, scoring: Dict[str, Any], create_backup: bool = True) -> bool:
        """保存 quest_clusters/scoring.snbt"""
        quests_out = []
        for q in scoring.get("quests", []) or []:
            if not isinstance(q, dict) or not q.get("quest"):
                continue
            item: Dict[str, Any] = {"quest": normalize_hex_id(q["quest"])}
            if q.get("node"):
                item["node"] = str(q["node"])
            score = int(q.get("score", 0))
            if score != 0:
                item["score"] = score
            if q.get("opens_settlement"):
                item["opens_settlement"] = True
            quests_out.append(item)

        payload: Dict[str, Any] = {"quests": quests_out}
        raw_s = scoring.get("settlement")
        if isinstance(raw_s, dict) and raw_s:
            s: Dict[str, Any] = {}
            for k in ("title", "intro", "outro", "ranks", "show_max", "leaderboard", "theme",
                      "background", "background_mode", "particles", "music", "rank_sound", "finale", "show_icons"):
                if k in raw_s:
                    s[k] = raw_s[k]
            if "speed" in raw_s:
                s["speed"] = SNBTFloat(max(0.25, min(4.0, float(raw_s["speed"]))))
            if "suspense" in raw_s:
                s["suspense"] = SNBTFloat(max(0.0, min(10.0, float(raw_s["suspense"]))))
            payload["settlement"] = s
        payload["version"] = 1

        fp = os.path.join(self.root_dir, "scoring.snbt")
        ok = self._safe_write_snbt(fp, payload, create_backup=create_backup)
        if ok:
            self.scoring = payload
        return ok

    def save_limits(self, limits: Dict[str, Any], create_backup: bool = True) -> bool:
        """保存 quest_clusters/limits.snbt"""
        quests_map = {}
        for k, v in (limits.get("quests") or {}).items():
            iv = max(0, min(100000, int(v)))
            if iv > 0:
                quests_map[normalize_hex_id(k)] = iv

        rewards_map = {}
        for k, v in (limits.get("rewards") or {}).items():
            if isinstance(v, dict):
                entry = {}
                if int(v.get("team", 0)) > 0:
                    entry["team"] = max(0, min(100000, int(v["team"])))
                if int(v.get("player", 0)) > 0:
                    entry["player"] = max(0, min(100000, int(v["player"])))
                if entry:
                    rewards_map[normalize_hex_id(k)] = entry

        batch_map = {}
        for k, v in (limits.get("batch") or {}).items():
            iv = max(0, min(256, int(v)))
            if iv > 0:
                batch_map[normalize_hex_id(k)] = iv

        personal_list = []
        seen = set()
        for qid in (limits.get("personal") or []):
            nid = normalize_hex_id(qid)
            if nid and nid not in seen:
                seen.add(nid)
                personal_list.append(nid)

        payload = {
            "batch": batch_map,
            "personal": personal_list,
            "quests": quests_map,
            "rewards": rewards_map,
        }
        fp = os.path.join(self.root_dir, "limits.snbt")
        ok = self._safe_write_snbt(fp, payload, create_backup=create_backup)
        if ok:
            self.limits = payload
        return ok

    # -----------------------------------------------------------------------
    # 导出给前端/API 的统一结构化视图 + 完整性校验
    # -----------------------------------------------------------------------

    def collect_texture_refs(self) -> List[str]:
        """收集 Quest Clusters 中引用的全部材质路径（供离线 HTML 内嵌）"""
        refs = []
        seen = set()

        def add(r: Any):
            if isinstance(r, str) and r.strip() and r.strip() not in seen:
                val = r.strip()
                if val.startswith("item:"):
                    val = val[5:].strip()
                if val and val != "auto" and not val.startswith("entity:"):
                    seen.add(val)
                    refs.append(val)

        add(self.editor_book.get("sidebar_background"))
        for p in self.editor_book.get("line_presets", []) or []:
            if isinstance(p, dict):
                add(p.get("texture"))

        for ed in self.editor_chapters.values():
            add(ed.get("background"))
            for qe in ed.get("quests", []) or []:
                if isinstance(qe, dict):
                    add(qe.get("box_background"))
                    add(qe.get("view_background"))

        for doc in self.chapter_clusters.values():
            for c in doc.get("clusters", []) or []:
                st = c.get("style")
                if isinstance(st, dict):
                    add(st.get("background"))
                    add(st.get("icon"))

        settlement = self.scoring.get("settlement")
        if isinstance(settlement, dict):
            add(settlement.get("background"))
            for rk in settlement.get("ranks", []) or []:
                if isinstance(rk, str) and "|image=" in rk:
                    m = re.search(r"\|image=([^|]+)", rk)
                    if m:
                        add(m.group(1))
            for field in ("intro", "outro"):
                for ln in settlement.get(field, []) or []:
                    if isinstance(ln, str) and "{image:" in ln:
                        for m in re.finditer(r"\{image:([^\s}]+)", ln):
                            add(m.group(1))
        return refs

    def to_payload(self, chapters: Optional[Dict[str, Dict[str, Any]]] = None) -> Dict[str, Any]:
        """生成供前端 /api/quests 与离线 HTML 内嵌的完整 Quest Clusters 数据包"""
        # 建立 chapter_key -> clusters 与 chapter_key -> editor 的规范映射
        chapters_clusters_map: Dict[str, List[Dict[str, Any]]] = {}
        chapters_editor_map: Dict[str, Dict[str, Any]] = {}

        if chapters:
            for ch_key, ch in chapters.items():
                cid = str(ch.get("id", ""))
                cl = self.get_clusters_for_chapter(ch_key, cid)
                if cl:
                    chapters_clusters_map[ch_key] = _jsonable(cl)
                ed = self.get_editor_for_chapter(ch_key, cid)
                if ed:
                    chapters_editor_map[ch_key] = _jsonable(_strip_internal(ed))
        else:
            for k, doc in self.chapter_clusters.items():
                chapters_clusters_map[k] = _jsonable(doc.get("clusters", []))
            for k, doc in self.editor_chapters.items():
                chapters_editor_map[k] = _jsonable(_strip_internal(doc))

        tables = extract_description_tables_from_chapters(chapters) if chapters else {}

        return {
            "enabled": bool(
                self.exists
                or chapters_clusters_map
                or chapters_editor_map
                or self.editor_book
                or self.scoring
                or self.limits
            ),
            "clusters": chapters_clusters_map,
            "editor_chapters": chapters_editor_map,
            "editor_book": _jsonable(_strip_internal(self.editor_book)),
            "scoring": _jsonable(_strip_internal(self.scoring)),
            "limits": _jsonable(_strip_internal(self.limits)),
            "description_tables": tables,
        }

    def validate(self, chapters: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
        """校验 Quest Clusters 配置与主任务书之间的一致性"""
        issues: List[Dict[str, Any]] = []
        all_quests: Dict[str, str] = {}
        all_links: Dict[str, str] = {}
        all_images: Dict[str, str] = {}
        chapter_by_id: Dict[str, str] = {}

        for ch_key, ch in chapters.items():
            cid = normalize_hex_id(ch.get("id", ch_key))
            chapter_by_id[ch_key] = ch_key
            if cid:
                chapter_by_id[cid] = ch_key
            for q in ch.get("quests", []):
                qid = normalize_hex_id(q.get("id"))
                if qid:
                    all_quests[qid] = ch_key
            for ql in ch.get("quest_links", []):
                lid = normalize_hex_id(ql.get("id"))
                if lid:
                    all_links[lid] = ch_key
            for img in ch.get("images", []):
                iid = normalize_hex_id(img.get("id"))
                if iid:
                    all_images[iid] = ch_key

        all_movables = set(all_quests.keys()) | set(all_links.keys()) | set(all_images.keys())
        cluster_ids = set()

        # 1. 校验章节任务集成员
        for ch_key, doc in self.chapter_clusters.items():
            for c in doc.get("clusters", []):
                cid = normalize_hex_id(c.get("id"))
                if cid:
                    cluster_ids.add(cid)
                for m in c.get("members", []):
                    nm = normalize_hex_id(m)
                    if nm and nm not in all_movables:
                        issues.append({
                            "type": "cluster_missing_member",
                            "severity": "warning",
                            "chapter": ch_key,
                            "quest_id": cid,
                            "message": f"任务集 [{c.get('title', cid)}] 引用了不存在的成员 ID: {nm}",
                        })

        # 2. 校验 editor 前置任务
        for ch_key, ed in self.editor_chapters.items():
            target_ch = chapter_by_id.get(ch_key) or chapter_by_id.get(normalize_hex_id(ed.get("chapter")))
            for pid in ed.get("prerequisites", []) or []:
                npid = normalize_hex_id(pid)
                if npid not in all_quests:
                    issues.append({
                        "type": "chapter_missing_prerequisite",
                        "severity": "error",
                        "chapter": ch_key,
                        "quest_id": npid,
                        "message": f"章节 [{ch_key}] 的前置任务 ID 不存在: {npid}",
                    })
                elif target_ch and all_quests[npid] == target_ch:
                    issues.append({
                        "type": "chapter_self_prerequisite",
                        "severity": "warning",
                        "chapter": ch_key,
                        "quest_id": npid,
                        "message": f"章节 [{ch_key}] 的前置任务 [{npid}] 位于本章节内部（Quest Clusters 要求前置任务必须位于其他章节）",
                    })

        # 3. 校验 scoring.snbt
        for entry in self.scoring.get("quests", []) or []:
            qid = normalize_hex_id(entry.get("quest"))
            if qid and qid not in all_quests:
                issues.append({
                    "type": "scoring_missing_quest",
                    "severity": "warning",
                    "chapter": "quest_clusters/scoring.snbt",
                    "quest_id": qid,
                    "message": f"计分表 scoring.snbt 引用了不存在的任务 ID: {qid}",
                })

        # 4. 校验 limits.snbt
        for qid in self.limits.get("personal", []) or []:
            nqid = normalize_hex_id(qid)
            if nqid and nqid not in all_quests:
                issues.append({
                    "type": "limits_missing_personal_quest",
                    "severity": "warning",
                    "chapter": "quest_clusters/limits.snbt",
                    "quest_id": nqid,
                    "message": f"limits.snbt personal 列表引用了不存在的任务 ID: {nqid}",
                })

        # 5. 校验 quest_clusters:cluster 任务引用
        for ch_key, ch in chapters.items():
            for q in ch.get("quests", []):
                qid = normalize_hex_id(q.get("id"))
                for t in q.get("tasks", []):
                    if isinstance(t, dict) and t.get("type") == "quest_clusters:cluster":
                        tcid = normalize_hex_id(t.get("cluster"))
                        if tcid and tcid not in cluster_ids:
                            issues.append({
                                "type": "cluster_task_missing_cluster",
                                "severity": "error",
                                "chapter": ch.get("title", ch_key),
                                "quest_id": qid,
                                "message": f"任务 [{q.get('title', qid)}] 的 quest_clusters:cluster 目标引用了不存在的任务集 ID: {tcid}",
                            })

        return issues
