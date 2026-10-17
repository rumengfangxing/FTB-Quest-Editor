# -*- coding: utf-8 -*-
"""
Minecraft 整合包材质与模型提取引擎 (Texture & Model Extractor)
无需启动游戏客户端，零额外 pip 依赖，直接从整合包客户端 jar 与 mods/*.jar 提取材质。
支持：
  1. 物品 / 方块 2D/3D 模型纹理链式解析 (支持 layer0..4, particle, front, 动态材质键, parent 继承)
  2. 成就 (Advancement) display.icon.item 深度反解
  3. FTB Quests 专属节点形状边框/底图提取 (circle, square, hexagon, diamond, rsquare, gear 等)
  4. 章节全景大图/生物图鉴 (Chapter Images) 提取
  5. 磁盘按需提取缓存 (.cache/textures/)，瞬时毫秒级响应
"""

import os
import sys
import zipfile
import json
import re
import hashlib
import io
import math
from typing import Optional, Dict, Tuple, Any

try:
    from PIL import Image, ImageEnhance
    HAVE_PIL = True
except ImportError:
    HAVE_PIL = False

try:
    import numpy as np
    HAVE_NUMPY = True
except ImportError:
    HAVE_NUMPY = False

# 确保 UTF-8 控制台
if sys.stdout and hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
CACHE_DIR = os.path.join(SCRIPT_DIR, ".cache")
TEXTURE_CACHE_DIR = os.path.join(CACHE_DIR, "textures")
INDEX_CACHE_FILE = os.path.join(CACHE_DIR, "resource_index.json")

# 核心内置材质别名表 (通用原版与 FTB 原生别名)
SPECIAL_ALIASES = {
    "ftbquests:checkmark": "ftblibrary:textures/icons/check.png",
    "ftbquests:textures/gui/checkmark.png": "ftblibrary:textures/icons/check.png",
    "ftbquests:book": "minecraft:textures/item/book.png",
    "minecraft:book": "minecraft:textures/item/book.png",
    "minecraft:command_block": "minecraft:textures/block/command_block_front.png",
    "ftbquests:barrier": "ftbquests:textures/block/barrier.png",
    "ftbquests:missing_item": "ftbquests:textures/item/missing_item.png",
    "ftbquests:custom_icon": "ftblibrary:textures/icons/color_wheel.png",
}


def find_pack_root(start_dir: Optional[str] = None) -> str:
    """动态向上查找整合包根目录（包含 mods/ 或 config/ 目录的层级）"""
    if start_dir:
        cur = os.path.abspath(start_dir)
        if os.path.exists(os.path.join(cur, "chapters")) and os.path.exists(os.path.join(cur, "data.snbt")):
            cur = os.path.abspath(os.path.join(cur, "..", "..", ".."))
    else:
        cur = os.path.abspath(SCRIPT_DIR)

    while cur and os.path.dirname(cur) != cur:
        if os.path.exists(os.path.join(cur, "mods")) or os.path.exists(os.path.join(cur, "config", "ftbquests")):
            return cur
        cur = os.path.dirname(cur)
    # 默认回退到两级上层目录
    return os.path.abspath(os.path.join(SCRIPT_DIR, "..", ".."))


class TextureExtractor:
    def __init__(self, pack_root: Optional[str] = None):
        self.pack_root = os.path.abspath(pack_root or find_pack_root())
        self.mods_dir = os.path.join(self.pack_root, "mods")
        
        # 基于整合包绝对路径生成独立缓存 Hash，防止不同包索引混淆
        self.pack_hash = hashlib.md5(self.pack_root.encode("utf-8")).hexdigest()[:12]
        self.index_cache_file = os.path.join(CACHE_DIR, f"resource_index_{self.pack_hash}.json")

        # 索引字典:
        # key: "<ns>:<subpath>" -> (source_path, internal_entry_or_none)
        self.texture_index: Dict[str, Tuple[str, Optional[str]]] = {}
        self.model_index: Dict[str, Tuple[str, Optional[str]]] = {}
        self.advancement_index: Dict[str, Tuple[str, Optional[str]]] = {}
        
        # 内存已提取缓存: key -> bytes
        self._mem_cache: Dict[str, bytes] = {}
        
        os.makedirs(TEXTURE_CACHE_DIR, exist_ok=True)
        self.build_index()

    def _get_all_asset_sources(self) -> Tuple[list, list]:
        """
        自动探测整合包内所有资产源：
          1. 压缩文件类: mods/*.jar, pack_root/*.jar, versions/*/*.jar, resourcepacks/*.zip
          2. 本地文件夹类: kubejs/assets/, resourcepacks/*/assets/, config/ftbquests/
        """
        zips = []
        loose_folders = []

        # A. 整合包根目录 Jars
        if os.path.exists(self.pack_root):
            for fn in os.listdir(self.pack_root):
                if fn.endswith(".jar"):
                    zips.append(os.path.join(self.pack_root, fn))

        # B. mods 目录
        if os.path.exists(self.mods_dir):
            for fn in os.listdir(self.mods_dir):
                if fn.endswith(".jar"):
                    zips.append(os.path.join(self.mods_dir, fn))

        # C. 材质包目录与常用外置资源加载器 (OpenLoader, GlobalPacks, Pax)
        def add_pack_folder_sources(dir_path: str):
            if os.path.exists(dir_path):
                for item in os.listdir(dir_path):
                    ip = os.path.join(dir_path, item)
                    if item.endswith(".zip"):
                        zips.append(ip)
                    elif os.path.isdir(ip):
                        assets_sub = os.path.join(ip, "assets")
                        if os.path.exists(assets_sub):
                            loose_folders.append(assets_sub)
                        else:
                            loose_folders.append(ip)

        add_pack_folder_sources(os.path.join(self.pack_root, "resourcepacks"))
        add_pack_folder_sources(os.path.join(self.pack_root, "openloader", "resources"))
        add_pack_folder_sources(os.path.join(self.pack_root, "config", "openloader", "resources"))
        add_pack_folder_sources(os.path.join(self.pack_root, "globalpacks", "resources"))
        add_pack_folder_sources(os.path.join(self.pack_root, "global_packs", "required_resources"))
        add_pack_folder_sources(os.path.join(self.pack_root, "global_packs", "resources"))

        # D. KubeJS 自定义资产与数据目录
        kjs_assets = os.path.join(self.pack_root, "kubejs", "assets")
        if os.path.exists(kjs_assets):
            loose_folders.append(kjs_assets)
        kjs_data = os.path.join(self.pack_root, "kubejs", "data")
        if os.path.exists(kjs_data):
            loose_folders.append(kjs_data)

        # E. FTB Quests 自定义图片与配置目录 config/ftbquests
        ftb_assets = os.path.join(self.pack_root, "config", "ftbquests")
        if os.path.exists(ftb_assets):
            loose_folders.append(ftb_assets)

        # F. 启动器公共版本库嗅探 (若当前包在 versions/ 下，探测兄弟版本)
        parent_dir = os.path.dirname(self.pack_root)
        if os.path.basename(parent_dir).lower() == "versions" and os.path.exists(parent_dir):
            for sibling in os.listdir(parent_dir):
                sib_path = os.path.join(parent_dir, sibling)
                if os.path.isdir(sib_path):
                    for fn in os.listdir(sib_path):
                        if fn.endswith(".jar"):
                            zips.append(os.path.join(sib_path, fn))

        # 去重
        zips = list(dict.fromkeys(zips))
        loose_folders = list(dict.fromkeys(loose_folders))
        return zips, loose_folders

    def build_index(self, force_rebuild: bool = False):
        """扫描并建立全包材质、模型与成就资源索引"""
        if not force_rebuild and os.path.exists(self.index_cache_file):
            try:
                with open(self.index_cache_file, "r", encoding="utf-8") as f:
                    data = json.load(f)
                    self.texture_index = data.get("textures", {})
                    self.model_index = data.get("models", {})
                    self.advancement_index = data.get("advancements", {})
                    if self.texture_index:
                        return
            except Exception:
                pass

        print(f"[*] 正在自动全景扫描整合包资产源并建立索引 [{os.path.basename(self.pack_root)}]...")
        zips, loose_folders = self._get_all_asset_sources()
        
        tex_idx = {}
        model_idx = {}
        adv_idx = {}

        # 1. 扫描所有 Jars 与 Zip 材质包
        for zp in zips:
            try:
                with zipfile.ZipFile(zp, "r") as z:
                    for name in z.namelist():
                        if name.startswith("assets/") and name.endswith(".png"):
                            parts = name.split("/", 2)
                            if len(parts) >= 3:
                                ns = parts[1]
                                sub = parts[2]
                                tex_idx[f"{ns}:{sub}"] = (zp, name)
                                if sub.startswith("textures/"):
                                    tex_idx[f"{ns}:{sub[9:]}"] = (zp, name)

                        elif name.startswith("assets/") and "/models/" in name and name.endswith(".json"):
                            parts = name.split("/", 2)
                            if len(parts) >= 3:
                                ns = parts[1]
                                sub = parts[2]
                                model_idx[f"{ns}:{sub}"] = (zp, name)
                                if sub.startswith("models/"):
                                    model_idx[f"{ns}:{sub[7:-5]}"] = (zp, name)

                        elif name.startswith("data/") and "/advancements/" in name and name.endswith(".json"):
                            parts = name.split("/", 2)
                            if len(parts) >= 3:
                                ns = parts[1]
                                prefix = f"data/{ns}/advancements/"
                                if name.startswith(prefix):
                                    adv_id = name[len(prefix):-5]
                                    adv_idx[f"{ns}:{adv_id}"] = (zp, name)
            except Exception:
                pass

        # 2. 扫描所有本地解压目录 (KubeJS、OpenLoader、解压材质包、FTB 本地图片)
        for folder in loose_folders:
            try:
                for root, _, files in os.walk(folder):
                    for fn in files:
                        full_p = os.path.join(root, fn)
                        rel = os.path.relpath(full_p, folder).replace("\\", "/")
                        parts = rel.split("/", 1)

                        if fn.endswith(".png"):
                            base_id = fn[:-4]
                            tex_idx[f"ftbquests:{fn}"] = (full_p, None)
                            tex_idx[f"ftbquests:{base_id}"] = (full_p, None)
                            tex_idx[f"ftbquests:textures/{fn}"] = (full_p, None)
                            tex_idx[rel] = (full_p, None)
                            if rel.endswith(".png"):
                                tex_idx[rel[:-4]] = (full_p, None)
                            tex_idx[f"ftbquests:{rel}"] = (full_p, None)

                        if len(parts) >= 2:
                            ns = parts[0]
                            sub = parts[1]
                            if fn.endswith(".png"):
                                tex_idx[f"{ns}:{sub}"] = (full_p, None)
                                if sub.startswith("textures/"):
                                    tex_idx[f"{ns}:{sub[9:]}"] = (full_p, None)
                            elif fn.endswith(".json") and "/models/" in rel:
                                model_idx[f"{ns}:{sub}"] = (full_p, None)
                                if sub.startswith("models/"):
                                    model_idx[f"{ns}:{sub[7:-5]}"] = (full_p, None)
                            elif fn.endswith(".json") and "/advancements/" in rel:
                                if sub.startswith("advancements/"):
                                    adv_idx[f"{ns}:{sub[13:-5]}"] = (full_p, None)
            except Exception:
                pass

        self.texture_index = tex_idx
        self.model_index = model_idx
        self.advancement_index = adv_idx

        # 写入包特定持久化缓存
        try:
            with open(self.index_cache_file, "w", encoding="utf-8") as f:
                json.dump({
                    "textures": self.texture_index,
                    "models": self.model_index,
                    "advancements": self.advancement_index
                }, f)
        except Exception:
            pass

        print(f"[+] 全景资产索引完成: {len(self.texture_index)} 纹理, {len(self.model_index)} 模型, {len(self.advancement_index)} 成就")

    def read_zip_entry(self, jar_path: str, entry_name: Optional[str] = None) -> Optional[bytes]:
        """安全读取 Jar 内指定资源字节，若 entry_name 为 None 则直接读取本地文件"""
        if not entry_name:
            try:
                with open(jar_path, "rb") as f:
                    return f.read()
            except Exception:
                return None
        try:
            with zipfile.ZipFile(jar_path, "r") as z:
                return z.read(entry_name)
        except Exception:
            return None

    def _get_cached_or_read(self, jar_path: str, entry_name: str, cache_key: str) -> Optional[bytes]:
        if cache_key in self._mem_cache:
            return self._mem_cache[cache_key]

        # 磁盘缓存检查
        safe_hash = hashlib.md5(cache_key.encode("utf-8")).hexdigest()
        disk_path = os.path.join(TEXTURE_CACHE_DIR, f"{safe_hash}.png")
        if os.path.exists(disk_path):
            try:
                with open(disk_path, "rb") as f:
                    content = f.read()
                    self._mem_cache[cache_key] = content
                    return content
            except Exception:
                pass

        # 提取并保存
        content = self.read_zip_entry(jar_path, entry_name)
        if content:
            self._mem_cache[cache_key] = content
            try:
                with open(disk_path, "wb") as f:
                    f.write(content)
            except Exception:
                pass
        return content

    def render_isometric_cube(self, top_img: Any, left_img: Any, right_img: Any, target_size: int = 64) -> Any:
        """
        高保真等轴测 3D 方块光栅化渲染器：
        精确还原 Minecraft 原版 GUI 30度等轴投影几何与漫反射明暗光照 (顶面 100%, 左面 80%, 右面 60%)
        """
        s = 16
        # 切割多帧垂直动图，取第1帧
        def extract_single_frame(im: Any) -> Any:
            if im.height > im.width and im.height % im.width == 0:
                return im.crop((0, 0, im.width, im.width))
            return im

        top = extract_single_frame(top_img).convert("RGBA").resize((s, s), Image.Resampling.NEAREST)
        left = extract_single_frame(left_img).convert("RGBA").resize((s, s), Image.Resampling.NEAREST)
        right = extract_single_frame(right_img).convert("RGBA").resize((s, s), Image.Resampling.NEAREST)

        # 漫反射光照: Top=1.0, Left=0.80, Right=0.60
        left = ImageEnhance.Brightness(left).enhance(0.80)
        right = ImageEnhance.Brightness(right).enhance(0.60)

        # 几何参数
        R = target_size * 0.44
        cos30 = math.sqrt(3) / 2.0
        sin30 = 0.5
        H = R * 0.95

        cx = target_size / 2.0
        cy = target_size / 2.0 - 2

        p_center = (cx, cy - H + 2 + 2 * R * sin30)
        p_top_right = (cx + R * cos30, cy - H + 2 + R * sin30)
        p_top_left = (cx - R * cos30, cy - H + 2 + R * sin30)

        v_tr = (p_top_right[0] - p_center[0], p_top_right[1] - p_center[1])
        v_tl = (p_top_left[0] - p_center[0], p_top_left[1] - p_center[1])
        v_down = (0, H)

        def solve_bary(p, o, v1, v2):
            det = v1[0] * v2[1] - v1[1] * v2[0]
            if abs(det) < 1e-6: return -1, -1
            dx = p[0] - o[0]
            dy = p[1] - o[1]
            a = (dx * v2[1] - dy * v2[0]) / det
            b = (v1[0] * dy - v1[1] * dx) / det
            return a, b

        if HAVE_NUMPY:
            out_arr = np.zeros((target_size, target_size, 4), dtype=np.uint8)
            top_arr = np.array(top)
            left_arr = np.array(left)
            right_arr = np.array(right)

            for y in range(target_size):
                for x in range(target_size):
                    p = (x + 0.5, y + 0.5)
                    # 顶面
                    a, b = solve_bary(p, p_center, v_tr, v_tl)
                    if 0.0 <= a <= 1.0 and 0.0 <= b <= 1.0:
                        tx = int(min(s - 1, max(0, a * s)))
                        ty = int(min(s - 1, max(0, b * s)))
                        out_arr[y, x] = top_arr[ty, tx]
                        continue
                    # 左面 (正面)
                    a, b = solve_bary(p, p_center, v_tl, v_down)
                    if 0.0 <= a <= 1.0 and 0.0 <= b <= 1.0:
                        tx = int(min(s - 1, max(0, (1.0 - a) * s)))
                        ty = int(min(s - 1, max(0, b * s)))
                        out_arr[y, x] = left_arr[ty, tx]
                        continue
                    # 右面 (侧面)
                    a, b = solve_bary(p, p_center, v_tr, v_down)
                    if 0.0 <= a <= 1.0 and 0.0 <= b <= 1.0:
                        tx = int(min(s - 1, max(0, a * s)))
                        ty = int(min(s - 1, max(0, b * s)))
                        out_arr[y, x] = right_arr[ty, tx]
                        continue
            return Image.fromarray(out_arr, "RGBA")
        else:
            out = Image.new("RGBA", (target_size, target_size), (0, 0, 0, 0))
            for y in range(target_size):
                for x in range(target_size):
                    p = (x + 0.5, y + 0.5)
                    a, b = solve_bary(p, p_center, v_tr, v_tl)
                    if 0.0 <= a <= 1.0 and 0.0 <= b <= 1.0:
                        out.putpixel((x, y), top.getpixel((int(min(s - 1, max(0, a * s))), int(min(s - 1, max(0, b * s))))))
                        continue
                    a, b = solve_bary(p, p_center, v_tl, v_down)
                    if 0.0 <= a <= 1.0 and 0.0 <= b <= 1.0:
                        out.putpixel((x, y), left.getpixel((int(min(s - 1, max(0, (1.0 - a) * s))), int(min(s - 1, max(0, b * s))))))
                        continue
                    a, b = solve_bary(p, p_center, v_tr, v_down)
                    if 0.0 <= a <= 1.0 and 0.0 <= b <= 1.0:
                        out.putpixel((x, y), right.getpixel((int(min(s - 1, max(0, a * s))), int(min(s - 1, max(0, b * s))))))
            return out

    def render_chest_3d(self, chest_bytes: bytes, target_size: int = 64) -> Optional[bytes]:
        """从 Minecraft 原版 64x64 箱子贴图中解析箱盖、箱身和银锁扣，渲染为 3D 箱子"""
        if not HAVE_PIL:
            return None
        try:
            img = Image.open(io.BytesIO(chest_bytes)).convert("RGBA")
            top = img.crop((14, 0, 28, 14)).resize((16, 16), Image.Resampling.NEAREST)
            front = Image.new('RGBA', (14, 15), (0, 0, 0, 0))
            front.paste(img.crop((14, 14, 28, 19)), (0, 0))
            front.paste(img.crop((14, 34, 28, 44)), (0, 5))
            latch = img.crop((1, 1, 3, 5))
            front.paste(latch, (6, 3), latch)
            front = front.resize((16, 16), Image.Resampling.NEAREST)
            side = Image.new('RGBA', (14, 15), (0, 0, 0, 0))
            side.paste(img.crop((28, 14, 42, 19)), (0, 0))
            side.paste(img.crop((28, 34, 42, 44)), (0, 5))
            side = side.resize((16, 16), Image.Resampling.NEAREST)

            cube = self.render_isometric_cube(top, front, side, target_size=target_size)
            buf = io.BytesIO()
            cube.save(buf, format="PNG")
            return buf.getvalue()
        except Exception:
            return None

    def render_skull_head_3d(self, img: Image.Image, target_size: int = 64) -> Image.Image:
        """从 64x64 或 64x32 的生物/玩家皮肤材质中提取头颅六面，叠加外层帽子/饰品，渲染为等轴测 3D 头部图标"""
        w, h = img.size
        u = w // 64 if w >= 64 else 1
        top = img.crop((8 * u, 0 * u, 16 * u, 8 * u)).convert("RGBA")
        front = img.crop((8 * u, 8 * u, 16 * u, 16 * u)).convert("RGBA")
        side = img.crop((16 * u, 8 * u, 24 * u, 16 * u)).convert("RGBA")

        # 检查外层/帽子层 (Hat Layer): top=(40,0,48,8), front=(40,8,48,16), side=(48,8,56,16)
        if w >= 64 * u and h >= 16 * u:
            try:
                hat_top = img.crop((40 * u, 0 * u, 48 * u, 8 * u)).convert("RGBA")
                hat_front = img.crop((40 * u, 8 * u, 48 * u, 16 * u)).convert("RGBA")
                hat_side = img.crop((48 * u, 8 * u, 56 * u, 16 * u)).convert("RGBA")
                get_alpha = lambda im: [p[3] for p in (im.get_flattened_data() if hasattr(im, "get_flattened_data") else im.getdata())]
                if any(a > 10 for a in get_alpha(hat_top)):
                    top.paste(hat_top, (0, 0), hat_top)
                if any(a > 10 for a in get_alpha(hat_front)):
                    front.paste(hat_front, (0, 0), hat_front)
                if any(a > 10 for a in get_alpha(hat_side)):
                    side.paste(hat_side, (0, 0), hat_side)
            except Exception:
                pass

        return self.render_isometric_cube(top, front, side, target_size=target_size)

    def resolve_skull_head(self, item_id: str, target_size: int = 64) -> Optional[bytes]:
        """为原版与模组生物头颅、遗物(如 Age of Mythology)动态提取皮肤并渲染 3D 头颅"""
        if not HAVE_PIL or not item_id:
            return None

        cache_key = f"skull:{item_id}:{target_size}"
        if cache_key in self._mem_cache:
            return self._mem_cache[cache_key]

        safe_hash = hashlib.md5(cache_key.encode("utf-8")).hexdigest()
        disk_path = os.path.join(TEXTURE_CACHE_DIR, f"skull_{safe_hash}.png")
        if os.path.exists(disk_path):
            try:
                with open(disk_path, "rb") as f:
                    content = f.read()
                    self._mem_cache[cache_key] = content
                    return content
            except Exception:
                pass

        ns, path = item_id.split(":", 1) if ":" in item_id else ("minecraft", item_id)
        candidates = []

        # 仅针对 Minecraft 原版规范头颅及标准实体头颅
        vanilla_skull_map = {
            "minecraft:zombie_head": "minecraft:textures/entity/zombie/zombie.png",
            "minecraft:skeleton_skull": "minecraft:textures/entity/skeleton/skeleton.png",
            "minecraft:wither_skeleton_skull": "minecraft:textures/entity/skeleton/wither_skeleton.png",
            "minecraft:creeper_head": "minecraft:textures/entity/creeper/creeper.png",
            "minecraft:piglin_head": "minecraft:textures/entity/piglin/piglin.png",
            "minecraft:dragon_head": "minecraft:textures/entity/enderdragon/dragon.png",
        }
        if item_id in vanilla_skull_map:
            candidates.append(vanilla_skull_map[item_id])

        clean_p = path
        if clean_p.endswith("_head") or clean_p.endswith("_skull"):
            clean_p = clean_p[:-5]
            candidates.extend([
                f"{ns}:textures/entity/{clean_p}/{clean_p}.png",
                f"{ns}:textures/entity/{clean_p}.png",
                f"{ns}:textures/item/{path}.png",
            ])

        for c in candidates:
            if c in self.texture_index:
                jp, ename = self.texture_index[c]
                raw = self._get_cached_or_read(jp, ename, c)
                if raw:
                    try:
                        img = Image.open(io.BytesIO(raw))
                        if img.width >= 16 and img.height >= 16:
                            cube = self.render_skull_head_3d(img, target_size=target_size)
                            buf = io.BytesIO()
                            cube.save(buf, format="PNG")
                            res_bytes = buf.getvalue()
                            self._mem_cache[cache_key] = res_bytes
                            try:
                                with open(disk_path, "wb") as f:
                                    f.write(res_bytes)
                            except Exception:
                                pass
                            return res_bytes
                    except Exception:
                        pass
        return None

    def resolve_and_render_3d(self, item_id: str, target_size: int = 64) -> Optional[bytes]:
        """
        深度解析方块模型，提取顶、前、侧三面纹理并离线渲染为游戏内等轴测 3D 物品图标。
        如果目标为纯 2D 手持物品（如剑、药水、注射器），自动返回 None。
        """
        if not HAVE_PIL or not item_id:
            return None

        # 检查 3D 缓存
        cache_key = f"3d:{item_id}:{target_size}"
        if cache_key in self._mem_cache:
            return self._mem_cache[cache_key]

        safe_hash = hashlib.md5(cache_key.encode("utf-8")).hexdigest()
        disk_path = os.path.join(TEXTURE_CACHE_DIR, f"3d_{safe_hash}.png")
        if os.path.exists(disk_path):
            try:
                with open(disk_path, "rb") as f:
                    content = f.read()
                    self._mem_cache[cache_key] = content
                    return content
            except Exception:
                pass

        # 1. 优先尝试生物/玩家头颅与遗物 (BEWLR / builtin/entity)
        skull_bytes = self.resolve_skull_head(item_id, target_size=target_size)
        if skull_bytes:
            return skull_bytes

        # 2. 箱子特殊处理
        if item_id in ("minecraft:chest", "minecraft:trapped_chest", "chest"):
            chest_raw = self.read_zip_entry(
                *self.texture_index.get("minecraft:textures/entity/chest/normal.png", (None, None))
            ) if "minecraft:textures/entity/chest/normal.png" in self.texture_index else None
            if chest_raw:
                cbytes = self.render_chest_3d(chest_raw, target_size=target_size)
                if cbytes:
                    self._mem_cache[cache_key] = cbytes
                    try:
                        with open(disk_path, "wb") as f: f.write(cbytes)
                    except Exception: pass
                    return cbytes

        # 3. 模型树追踪
        ns, path = item_id.split(":", 1) if ":" in item_id else ("minecraft", item_id)
        candidates = [f"{ns}:item/{path}", f"{ns}:block/{path}"]
        raw_textures = {}
        elements_list = None
        is_block = False
        is_skull = False

        for start_mkey in candidates:
            cur_mkey = start_mkey
            depth = 0
            while cur_mkey and depth < 6:
                depth += 1
                if cur_mkey in self.model_index:
                    jp, mp = self.model_index[cur_mkey]
                    try:
                        data = json.loads(self.read_zip_entry(jp, mp))
                        parent = str(data.get("parent", ""))
                        # 纯 2D 物品排除
                        if "item/generated" in parent or "item/handheld" in parent or "builtin/generated" in parent:
                            return None
                        if "skull" in parent.lower() or "skull" in cur_mkey.lower() or parent == "builtin/entity":
                            is_skull = True
                        if "elements" in data and elements_list is None:
                            elements_list = data["elements"]
                        if "block/" in parent or "block/" in cur_mkey or "elements" in data:
                            is_block = True
                        for k, v in data.get("textures", {}).items():
                            if k not in raw_textures:
                                raw_textures[k] = str(v)
                        pns, psub = parent.split(":", 1) if ":" in parent else ("minecraft", parent)
                        cand_parents = [f"{pns}:{psub}", f"{pns}:models/{psub}"]
                        found = False
                        for cp in cand_parents:
                            if cp in self.model_index:
                                cur_mkey = cp
                                found = True
                                break
                        if not found:
                            break
                    except Exception:
                        break
                else:
                    break
            if is_block or is_skull:
                break

        if is_skull:
            s_bytes = self.resolve_skull_head(item_id, target_size=target_size)
            if s_bytes:
                return s_bytes

        if not is_block and not raw_textures:
            return None

        # 4. 解析变量引用 (例如 "0": "#altar", "altar": "goety:block/dark_altar")
        def resolve_var(ref: str, tex_map: dict) -> str:
            visited = set()
            while ref and ref.startswith("#"):
                var_name = ref[1:]
                if var_name in visited or var_name not in tex_map:
                    break
                visited.add(var_name)
                ref = tex_map[var_name]
            return ref

        resolved_textures = {
            k: resolve_var(v, raw_textures)
            for k, v in raw_textures.items()
            if not resolve_var(v, raw_textures).startswith("#")
        }

        # 5. 若包含 Blockbench elements 元素树，提取顶面与侧面 UV 进行精准贴图重组渲染
        if elements_list:
            best_up_face = None
            best_up_score = -1
            for el in elements_list:
                faces = el.get("faces", {})
                if "up" in faces:
                    f = el.get("from", [0, 0, 0])
                    t = el.get("to", [16, 16, 16])
                    area = abs((t[0] - f[0]) * (t[2] - f[2]))
                    y = max(f[1], t[1])
                    score = y * 50 + area
                    if score > best_up_score:
                        best_up_score = score
                        best_up_face = faces["up"]

            best_side_face = None
            best_side_score = -1
            for el in elements_list:
                faces = el.get("faces", {})
                f = el.get("from", [0, 0, 0])
                t = el.get("to", [16, 16, 16])
                for sname in ["north", "south", "west", "east"]:
                    if sname in faces:
                        area = abs((t[0] - f[0]) * (t[1] - f[1])) if sname in ["north", "south"] else abs((t[2] - f[2]) * (t[1] - f[1]))
                        if area > best_side_score:
                            best_side_score = area
                            best_side_face = faces[sname]

            if best_up_face and best_side_face:
                up_tex_ref = resolve_var(best_up_face.get("texture", ""), raw_textures)
                side_tex_ref = resolve_var(best_side_face.get("texture", ""), raw_textures)
                if (not up_tex_ref or up_tex_ref.startswith("#")) and resolved_textures:
                    up_tex_ref = next(iter(resolved_textures.values()))
                if (not side_tex_ref or side_tex_ref.startswith("#")) and resolved_textures:
                    side_tex_ref = next(iter(resolved_textures.values()))

                up_bytes = self._resolve_raw_texture_bytes(up_tex_ref)
                side_bytes = self._resolve_raw_texture_bytes(side_tex_ref)

                if up_bytes and side_bytes:
                    try:
                        up_sheet = Image.open(io.BytesIO(up_bytes)).convert("RGBA")
                        side_sheet = Image.open(io.BytesIO(side_bytes)).convert("RGBA")

                        def crop_face(sheet: Image.Image, face_data: dict) -> Image.Image:
                            uv = face_data.get("uv")
                            if uv and len(uv) == 4:
                                u_scale = sheet.width / 16.0
                                v_scale = sheet.height / 16.0
                                x1 = int(min(uv[0], uv[2]) * u_scale)
                                x2 = int(max(uv[0], uv[2]) * u_scale)
                                y1 = int(min(uv[1], uv[3]) * v_scale)
                                y2 = int(max(uv[1], uv[3]) * v_scale)
                                if x2 > x1 and y2 > y1:
                                    return sheet.crop((x1, y1, x2, y2)).resize((16, 16), Image.Resampling.NEAREST)
                            return sheet.resize((16, 16), Image.Resampling.NEAREST)

                        top_img = crop_face(up_sheet, best_up_face)
                        side_img = crop_face(side_sheet, best_side_face)
                        cube = self.render_isometric_cube(top_img, side_img, side_img, target_size=target_size)
                        buf = io.BytesIO()
                        cube.save(buf, format="PNG")
                        res_bytes = buf.getvalue()
                        self._mem_cache[cache_key] = res_bytes
                        try:
                            with open(disk_path, "wb") as f: f.write(res_bytes)
                        except Exception: pass
                        return res_bytes
                    except Exception:
                        pass

        # 6. 标准方块：提取顶、前、侧三面纹理引用
        top_ref = (resolved_textures.get("top") or resolved_textures.get("up") or
                   resolved_textures.get("end") or resolved_textures.get("all") or
                   resolved_textures.get("0") or resolved_textures.get("base"))
        left_ref = (resolved_textures.get("front") or resolved_textures.get("north") or
                    resolved_textures.get("side") or resolved_textures.get("all") or
                    resolved_textures.get("1") or resolved_textures.get("2") or
                    resolved_textures.get("layer0"))
        right_ref = (resolved_textures.get("east") or resolved_textures.get("side") or
                     resolved_textures.get("south") or resolved_textures.get("all") or
                     resolved_textures.get("0") or resolved_textures.get("1") or left_ref)

        if not (top_ref or left_ref or right_ref):
            if is_block and resolved_textures:
                any_tex = next(iter(resolved_textures.values()))
                top_ref = left_ref = right_ref = any_tex
            else:
                return None

        top_ref = top_ref or left_ref or right_ref
        left_ref = left_ref or top_ref or right_ref
        right_ref = right_ref or left_ref or top_ref

        # 7. 读取原始贴图数据
        t_bytes = self._resolve_raw_texture_bytes(top_ref)
        l_bytes = self._resolve_raw_texture_bytes(left_ref)
        r_bytes = self._resolve_raw_texture_bytes(right_ref)

        if not (t_bytes and l_bytes and r_bytes):
            return None

        try:
            top_img = Image.open(io.BytesIO(t_bytes))
            left_img = Image.open(io.BytesIO(l_bytes))
            right_img = Image.open(io.BytesIO(r_bytes))

            cube = self.render_isometric_cube(top_img, left_img, right_img, target_size=target_size)
            buf = io.BytesIO()
            cube.save(buf, format="PNG")
            res_bytes = buf.getvalue()

            self._mem_cache[cache_key] = res_bytes
            try:
                with open(disk_path, "wb") as f:
                    f.write(res_bytes)
            except Exception:
                pass
            return res_bytes
        except Exception:
            return None

    def _resolve_raw_texture_bytes(self, tref: str) -> Optional[bytes]:
        """辅助方法：通过纹理路径快速读取原始 PNG 字节"""
        if not tref: return None
        tns, tsub = tref.split(":", 1) if ":" in tref else ("minecraft", tref)
        for c in [f"{tns}:{tsub}.png", f"{tns}:textures/{tsub}.png", f"{tns}:{tsub}"]:
            if c in self.texture_index:
                jp, ename = self.texture_index[c]
                return self._get_cached_or_read(jp, ename, c)
        return None

    def resolve_texture(self, raw_id: Any) -> Optional[bytes]:
        """
        核心解析函数：输入任意物品 ID、方块 ID、材质路径、成就 ID 或字典对象，
        自动通过纹理库与模型树反解，返回 PNG 图像字节流。
        """
        if not raw_id:
            return None

        if isinstance(raw_id, dict):
            raw_id = raw_id.get("id", "")

        if not isinstance(raw_id, str):
            return None

        raw_id = raw_id.strip()
        if not raw_id:
            return None

        # 剥离 NBT 串，例如 {id: "minecraft:iron_sword", Count: 1b}
        if raw_id.startswith("{"):
            m = re.search(r'id:\s*"([^"]+)"', raw_id)
            if m:
                raw_id = m.group(1)
            else:
                return None

        # 别名映射
        if raw_id in SPECIAL_ALIASES:
            raw_id = SPECIAL_ALIASES[raw_id]

        # 0. 本地未打包在 Jar 中的磁盘文件直查 (支持绝对路径、相对整合包根目录、config/ftbquests、kubejs 等路径)
        clean_id = raw_id.replace("\\", "/")
        disk_candidates = [
            raw_id,
            os.path.join(self.pack_root, clean_id),
            os.path.join(self.pack_root, "config", "ftbquests", clean_id),
            os.path.join(self.pack_root, "config", "ftbquests", "quests", clean_id),
            os.path.join(self.pack_root, "config", "ftbquests", "quests", "images", clean_id),
            os.path.join(self.pack_root, "kubejs", "assets", clean_id),
        ]
        for dcand in disk_candidates:
            for final_p in [dcand, dcand + ".png" if not dcand.endswith(".png") else dcand]:
                if os.path.exists(final_p) and os.path.isfile(final_p):
                    try:
                        with open(final_p, "rb") as f:
                            return f.read()
                    except Exception:
                        pass

        # 1. 如果是成就 ID，反解其 display.icon.item
        if raw_id in self.advancement_index:
            jp, apath = self.advancement_index[raw_id]
            try:
                content = self.read_zip_entry(jp, apath)
                if content:
                    adata = json.loads(content.decode("utf-8", errors="ignore"))
                    icon_item = adata.get("display", {}).get("icon", {}).get("item")
                    if icon_item and icon_item != raw_id:
                        res = self.resolve_texture(icon_item)
                        if res:
                            return res
            except Exception:
                pass

        ns, path = raw_id.split(":", 1) if ":" in raw_id else ("minecraft", raw_id)

        # 2. 如果是方块物品，优先尝试 3D 等轴测建模渲染
        if not path.startswith("textures/") and not raw_id.endswith(".png"):
            block_3d = self.resolve_and_render_3d(raw_id)
            if block_3d:
                return block_3d

        # 2. 直接纹理匹配候选
        candidates = [
            f"{ns}:{path}",
            f"{ns}:{path}.png",
            f"{ns}:textures/{path}.png",
            f"{ns}:textures/item/{path}.png",
            f"{ns}:textures/block/{path}.png",
            f"{ns}:textures/gui/{path}.png",
            f"{ns}:item/{path}.png",
            f"{ns}:block/{path}.png",
            f"{ns}:textures/item/{path}_front.png",
            f"{ns}:textures/block/{path}_front.png",
            f"{ns}:textures/block/{path}_top.png",
            f"{ns}:textures/block/{path}_side.png",
        ]
        for c in candidates:
            if c in self.texture_index:
                jp, ename = self.texture_index[c]
                return self._get_cached_or_read(jp, ename, c)

        # 3. 模型探测 (支持层级 parent 继承、多层深度解析)
        model_candidates = [
            f"{ns}:item/{path}",
            f"{ns}:block/{path}",
            f"{ns}:block/{path}/item",
            f"{ns}:block/{path}/block",
        ]
        for mkey in model_candidates:
            cur_mkey = mkey
            depth = 0
            while cur_mkey and depth < 6:
                depth += 1
                if cur_mkey in self.model_index:
                    jp, mpath = self.model_index[cur_mkey]
                    try:
                        m_content = self.read_zip_entry(jp, mpath)
                        if not m_content:
                            break
                        m_data = json.loads(m_content.decode("utf-8", errors="ignore"))
                        textures = m_data.get("textures", {})
                        
                        # 优先查找标准层
                        preferred_keys = [
                            "layer0", "layer1", "all", "texture", "front", "top", "side",
                            "cross", "metal", "log", "axis", "base", "0", "1", "2", "3", "4", "5"
                        ]
                        for pk in preferred_keys:
                            if pk in textures:
                                tref = textures[pk]
                                tns, tsub = tref.split(":", 1) if ":" in tref else ("minecraft", tref)
                                for c in [f"{tns}:{tsub}.png", f"{tns}:textures/{tsub}.png", f"{tns}:{tsub}"]:
                                    if c in self.texture_index:
                                        t_jp, t_name = self.texture_index[c]
                                        return self._get_cached_or_read(t_jp, t_name, c)

                        # 如果没有优先键，查找 textures 中的任意可用图片
                        for tref in textures.values():
                            if isinstance(tref, str) and not tref.startswith("#"):
                                tns, tsub = tref.split(":", 1) if ":" in tref else ("minecraft", tref)
                                for c in [f"{tns}:{tsub}.png", f"{tns}:textures/{tsub}.png", f"{tns}:{tsub}"]:
                                    if c in self.texture_index:
                                        t_jp, t_name = self.texture_index[c]
                                        return self._get_cached_or_read(t_jp, t_name, c)

                        # 沿 parent 继续查找
                        parent = m_data.get("parent")
                        if parent and not parent.startswith("minecraft:item/generated") and not parent.startswith("builtin/"):
                            cur_mkey = parent
                            continue
                    except Exception:
                        pass
                break

        return None

    def get_quest_icon_bytes(self, quest: Dict[str, Any]) -> Optional[bytes]:
        """为特定任务对象提取最佳匹配图标"""
        # 1. 显式 icon
        raw_icon = quest.get("icon")
        if raw_icon:
            b = self.resolve_texture(raw_icon)
            if b:
                return b

        # 2. 检查 tasks
        for t in quest.get("tasks", []):
            if t.get("item"):
                b = self.resolve_texture(t["item"])
                if b:
                    return b
            if t.get("icon"):
                b = self.resolve_texture(t["icon"])
                if b:
                    return b
            if t.get("advancement"):
                b = self.resolve_texture(t["advancement"])
                if b:
                    return b
            if t.get("type") == "checkmark":
                b = self.resolve_texture("ftbquests:checkmark")
                if b:
                    return b

        # 3. 检查 rewards
        for r in quest.get("rewards", []):
            if r.get("item"):
                b = self.resolve_texture(r["item"])
                if b:
                    return b

        # 4. 默认回退：任务书
        return self.resolve_texture("ftbquests:book")

    def get_shape_texture_bytes(self, shape: str = "circle", kind: str = "outline") -> Optional[bytes]:
        """
        获取 FTB Quests 边框或底图
        shape: circle, square, hexagon, diamond, rsquare, gear, heart, octagon, pentagon
        kind: outline, background, shape
        """
        shape = (shape or "circle").lower()
        kind = kind.lower()
        if kind not in ("outline", "background", "shape"):
            kind = "outline"

        key = f"ftbquests:textures/shapes/{shape}/{kind}.png"
        if key in self.texture_index:
            jp, ename = self.texture_index[key]
            return self._get_cached_or_read(jp, ename, key)

        # 回退至 circle
        fallback_key = f"ftbquests:textures/shapes/circle/{kind}.png"
        if fallback_key in self.texture_index:
            jp, ename = self.texture_index[fallback_key]
            return self._get_cached_or_read(jp, ename, fallback_key)
        return None


# 全局单例
_extractor_instance: Optional[TextureExtractor] = None

def get_extractor(pack_root: Optional[str] = None) -> TextureExtractor:
    global _extractor_instance
    if _extractor_instance is None or (pack_root and os.path.abspath(pack_root) != _extractor_instance.pack_root):
        _extractor_instance = TextureExtractor(pack_root)
    return _extractor_instance

def reset_extractor(pack_root: Optional[str] = None) -> TextureExtractor:
    global _extractor_instance
    _extractor_instance = TextureExtractor(pack_root)
    return _extractor_instance


if __name__ == "__main__":
    ext = get_extractor()
    print("Testing sample items:")
    for item in [
        "spore:scanner",
        "civil:civil_detector",
        "minecraft:iron_pickaxe",
        "create:gearbox",
        "goety:lightning_focus",
        "ftbquests:textures/shapes/circle/outline.png",
        "spore:textures/gui/creatures/hindenburg.png"
    ]:
        data = ext.resolve_texture(item)
        print(f"  {item:50} -> {'✅ ' + str(len(data)) + ' bytes' if data else '❌ NOT FOUND'}")
