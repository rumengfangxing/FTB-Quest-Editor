# -*- coding: utf-8 -*-
"""
FTB Quests 章节离线高清渲染与图片导出引擎 (Chapter Image Renderer)
使用 Pillow 高清重绘整个章节（包含网格背景、章节大图、贝塞尔依赖连线、FTB 形状边框、真实物品像素贴图与文字）。
对多帧动画（Minecraft vertical sprite strip）自动提取首帧，彻底解决垂直挤压与形变问题。
"""

import os
import sys
import io
import math
import re
from typing import Optional, Dict, Any, Tuple
from PIL import Image, ImageDraw, ImageFont

# 确保 UTF-8 控制台
if sys.stdout and hasattr(sys.stdout, "reconfigure"):
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, SCRIPT_DIR)

from quest_manager import QuestManager
from texture_extractor import get_extractor

# 颜色常量 (FTB 暗色风格)
BG_COLOR = (17, 18, 21, 255)         # #111215
GRID_DOT_COLOR = (34, 37, 46, 255)   # #22252e
LINE_COLOR = (72, 77, 94, 255)       # #484d5e
LINE_ACTIVE = (245, 166, 35, 255)    # #f5a623
TEXT_COLOR = (224, 228, 240, 255)    # #e0e4f0
TEXT_SUB_COLOR = (140, 146, 165, 255)# #8c92a5


def strip_color_codes(text: str) -> str:
    """去除 Minecraft 格式代码 (&a, §e 等)"""
    if not text:
        return ""
    return re.sub(r"[&§][0-9a-fk-or]", "", str(text)).strip()


def extract_single_frame(im: Image.Image) -> Image.Image:
    """
    处理 Minecraft 垂直长条多帧动图 (Sprite Sheet):
    若高度大于宽度且高度是宽度的整数倍 (如 16x64, 16x512, 16x80)，
    严格提取顶部首帧正方形 (0, 0, width, width)，还原正确的正方形纹理。
    """
    w, h = im.size
    if h > w and h % w == 0:
        return im.crop((0, 0, w, w))
    return im


def bezier_points(p0: Tuple[float, float], p1: Tuple[float, float], p2: Tuple[float, float], p3: Tuple[float, float], steps: int = 30):
    """计算三次贝塞尔曲线插值点"""
    points = []
    for i in range(steps + 1):
        t = i / float(steps)
        u = 1.0 - t
        tt = t * t
        uu = u * u
        uuu = uu * u
        ttt = tt * t

        x = uuu * p0[0] + 3 * uu * t * p1[0] + 3 * u * tt * p2[0] + ttt * p3[0]
        y = uuu * p0[1] + 3 * uu * t * p1[1] + 3 * u * tt * p2[1] + ttt * p3[1]
        points.append((x, y))
    return points


def get_default_font(size: int = 14) -> ImageFont.ImageFont:
    """尝试加载系统可用的中文字体或备用等宽字体"""
    font_paths = [
        "C:\\Windows\\Fonts\\msyh.ttc",       # 微软雅黑
        "C:\\Windows\\Fonts\\msyh.ttf",
        "C:\\Windows\\Fonts\\simhei.ttf",     # 黑体
        "C:\\Windows\\Fonts\\simsun.ttc",     # 宋体
        "C:\\Windows\\Fonts\\arial.ttf",
    ]
    for fp in font_paths:
        if os.path.exists(fp):
            try:
                return ImageFont.truetype(fp, size)
            except Exception:
                pass
    return ImageFont.load_default()


class ChapterRenderer:
    def __init__(self, qm: Optional[QuestManager] = None):
        self.qm = qm or QuestManager()
        self.ext = get_extractor(self.qm.pack_root)
        self.grid_spacing = 48  # 高清渲染像素间距
        self.base_node_size = 54 # 节点基础像素尺寸

    def render_chapter(self, chapter_key: str, scale: float = 1.0) -> Optional[Image.Image]:
        """
        渲染指定章节为超清高质量 Image 对象
        """
        ch = self.qm.chapters.get(chapter_key)
        if not ch:
            return None

        quests = ch.get("quests", [])
        images = ch.get("images", [])

        if not quests and not images:
            # 空章节返回默认画板
            img = Image.new("RGBA", (800, 600), BG_COLOR)
            draw = ImageDraw.Draw(img)
            f = get_default_font(20)
            draw.text((400, 300), f"章节 [{chapter_key}] 暂无任务内容", fill=TEXT_SUB_COLOR, font=f, anchor="mm")
            return img

        # 1. 计算世界坐标包围盒 (Bounding Box)
        xs = []
        ys = []
        for q in quests:
            xs.append(float(q.get("x", 0.0)))
            ys.append(float(q.get("y", 0.0)))

        for ci in images:
            cx = float(ci.get("x", 0.0))
            cy = float(ci.get("y", 0.0))
            cw = float(ci.get("width", 1.0))
            ch_h = float(ci.get("height", 1.0))
            xs.extend([cx - cw / 2, cx + cw / 2])
            ys.extend([cy - ch_h / 2, cy + ch_h / 2])

        min_x = min(xs) if xs else 0.0
        max_x = max(xs) if xs else 0.0
        min_y = min(ys) if ys else 0.0
        max_y = max(ys) if ys else 0.0

        # 四周留白 3 个网格单位
        padding_grid = 3.0
        bbox_min_x = min_x - padding_grid
        bbox_max_x = max_x + padding_grid
        bbox_min_y = min_y - padding_grid
        bbox_max_y = max_y + padding_grid

        grid = int(self.grid_spacing * scale)
        node_base = int(self.base_node_size * scale)

        width_units = bbox_max_x - bbox_min_x
        height_units = bbox_max_y - bbox_min_y

        img_w = max(600, int(width_units * grid))
        img_h = max(400, int(height_units * grid))

        # 坐标投影函数: (wx, wy) -> (px, py)
        def to_px(wx: float, wy: float) -> Tuple[float, float]:
            px = (wx - bbox_min_x) * grid
            py = (wy - bbox_min_y) * grid
            return px, py

        # 创建画布
        canvas = Image.new("RGBA", (img_w, img_h), BG_COLOR)
        draw = ImageDraw.Draw(canvas)

        # 2. 绘制 FTB 真实暗色网格底图 (background_squares.png 平铺)
        bg_squares_bytes = self.ext.resolve_texture("ftblibrary:textures/gui/background_squares.png")
        tiled_success = False
        if bg_squares_bytes:
            try:
                bg_sq = Image.open(io.BytesIO(bg_squares_bytes)).convert("RGBA")
                bw, bh = bg_sq.size
                for gx in range(0, img_w, bw):
                    for gy in range(0, img_h, bh):
                        canvas.paste(bg_sq, (gx, gy))
                tiled_success = True
            except Exception:
                pass

        if not tiled_success:
            dot_r = max(1, int(1.5 * scale))
            for gx in range(0, img_w, grid):
                for gy in range(0, img_h, grid):
                    draw.ellipse([gx - dot_r, gy - dot_r, gx + dot_r, gy + dot_r], fill=GRID_DOT_COLOR)

        # 3. 绘制章节大图 / 生物图鉴 (Chapter Images)
        for ci in images:
            img_ref = ci.get("image")
            if not img_ref:
                continue

            raw_bytes = self.ext.resolve_texture(img_ref)
            if not raw_bytes:
                continue

            try:
                ci_im = Image.open(io.BytesIO(raw_bytes)).convert("RGBA")
                # 关键修复：多帧动图切片提取首帧！
                ci_im = extract_single_frame(ci_im)

                # 缩放至目标网格尺寸
                cw = max(4, int(float(ci.get("width", 1.0)) * grid))
                ch_h = max(4, int(float(ci.get("height", 1.0)) * grid))
                ci_im = ci_im.resize((cw, ch_h), Image.Resampling.NEAREST)

                # 旋转处理
                rot = float(ci.get("rotation", 0.0))
                if rot != 0.0:
                    ci_im = ci_im.rotate(-rot, expand=True, resample=Image.Resampling.BICUBIC)

                cx, cy = to_px(float(ci.get("x", 0.0)), float(ci.get("y", 0.0)))
                corner = ci.get("corner", False) or ci.get("align_to_corner", False)
                if corner:
                    paste_x = int(cx)
                    paste_y = int(cy)
                else:
                    paste_x = int(cx - ci_im.width / 2)
                    paste_y = int(cy - ci_im.height / 2)

                canvas.alpha_composite(ci_im, (paste_x, paste_y))
            except Exception as e:
                pass

        # 4. 绘制三次贝塞尔依赖传送带连线 (带有 FTB Quests 真实箭头指向 > > >)
        quest_map = {q.get("id"): q for q in quests}
        track_w = max(3, int(5.5 * scale))
        border_w = track_w + max(2, int(2 * scale))

        for q in quests:
            deps = q.get("dependencies", [])
            for dep_id in deps:
                parent = quest_map.get(dep_id)
                if not parent:
                    continue

                p1 = to_px(float(parent.get("x", 0.0)), float(parent.get("y", 0.0)))
                p2 = to_px(float(q.get("x", 0.0)), float(q.get("y", 0.0)))

                dx = p2[0] - p1[0]
                dy = p2[1] - p1[1]

                c1 = (p1[0] + dx * 0.4, p1[1])
                c2 = (p2[0] - dx * 0.4, p2[1])

                pts = bezier_points(p1, c1, c2, p2, steps=40)
                
                # A. 传送带外边框
                for i in range(len(pts) - 1):
                    draw.line([pts[i], pts[i+1]], fill=(32, 34, 44, 255), width=border_w)

                # B. 传送带内层
                for i in range(len(pts) - 1):
                    draw.line([pts[i], pts[i+1]], fill=(70, 75, 94, 255), width=track_w)

                # C. 沿着切线方向绘制 FTB 真实箭头指示 (> > >)
                step_interval = max(5, int(8 * (1.0 / max(0.5, scale))))
                arr_len = max(2.5, 3.2 * scale)
                arr_wing = max(2.0, 2.6 * scale)

                for k in range(4, len(pts) - 4, 6):
                    cur_pt = pts[k]
                    prev_pt = pts[k - 1]
                    vx = cur_pt[0] - prev_pt[0]
                    vy = cur_pt[1] - prev_pt[1]
                    v_len = math.hypot(vx, vy)
                    if v_len > 0.001:
                        ux = vx / v_len
                        uy = vy / v_len
                        nx = -uy
                        ny = ux

                        tip = (cur_pt[0] + ux * arr_len, cur_pt[1] + uy * arr_len)
                        w1 = (cur_pt[0] - ux * arr_len + nx * arr_wing, cur_pt[1] - uy * arr_len + ny * arr_wing)
                        w2 = (cur_pt[0] - ux * arr_len - nx * arr_wing, cur_pt[1] - uy * arr_len - ny * arr_wing)

                        chevron_w = max(1, int(1.8 * scale))
                        draw.line([w1, tip], fill=(130, 138, 162, 255), width=chevron_w)
                        draw.line([w2, tip], fill=(130, 138, 162, 255), width=chevron_w)

        # 5. 绘制所有任务节点 (FTB Quests 真实边框贴图 + 真实图标 + 标题)
        font_title = get_default_font(max(10, int(13 * scale)))
        
        for q in quests:
            qx, qy = to_px(float(q.get("x", 0.0)), float(q.get("y", 0.0)))
            size_scale = float(q.get("size", 1.0))
            node_size = max(16, int(node_base * size_scale))
            half = node_size // 2

            shape = (q.get("shape") or "circle").lower()

            # A. 形状底图 (background.png)
            bg_bytes = self.ext.get_shape_texture_bytes(shape, "background")
            if bg_bytes:
                try:
                    bg_im = Image.open(io.BytesIO(bg_bytes)).convert("RGBA")
                    bg_im = extract_single_frame(bg_im)
                    bg_im = bg_im.resize((node_size, node_size), Image.Resampling.NEAREST)
                    canvas.alpha_composite(bg_im, (int(qx - half), int(qy - half)))
                except Exception:
                    pass
            else:
                draw.ellipse([qx - half, qy - half, qx + half, qy + half], fill=(38, 40, 50, 255))

            # B. 中心任务图标 (精准复刻 Minecraft 多帧切片处理)
            icon_bytes = self.ext.get_quest_icon_bytes(q)
            if icon_bytes:
                try:
                    icon_im = Image.open(io.BytesIO(icon_bytes)).convert("RGBA")
                    # 关键修复：切片提取首帧！
                    icon_im = extract_single_frame(icon_im)

                    icon_scale = float(q.get("icon_scale", 1.0))
                    icon_size = max(12, int(node_size * (2.0 / 3.0) * icon_scale))
                    icon_im = icon_im.resize((icon_size, icon_size), Image.Resampling.NEAREST)

                    icon_half = icon_size // 2
                    canvas.alpha_composite(icon_im, (int(qx - icon_half), int(qy - icon_half)))
                except Exception:
                    pass

            # C. 形状外边框贴图 (outline.png)
            outline_bytes = self.ext.get_shape_texture_bytes(shape, "outline")
            if outline_bytes:
                try:
                    out_im = Image.open(io.BytesIO(outline_bytes)).convert("RGBA")
                    out_im = extract_single_frame(out_im)
                    out_im = out_im.resize((node_size, node_size), Image.Resampling.NEAREST)
                    canvas.alpha_composite(out_im, (int(qx - half), int(qy - half)))
                except Exception:
                    pass
            else:
                draw.ellipse([qx - half, qy - half, qx + half, qy + half], outline=(82, 87, 107, 255), width=max(1, int(2 * scale)))

            # D. FTB Quests 状态角标 (左上角隐藏眼睛 👁️, 右下角锁定锁头 🔒)
            badge_size = max(10, int(14 * scale))
            if q.get("hide") or q.get("invisible") or q.get("hide_until_deps_visible"):
                eye_bytes = self.ext.resolve_texture("ftbquests:textures/gui/hidden.png")
                if eye_bytes:
                    try:
                        eye_im = Image.open(io.BytesIO(eye_bytes)).convert("RGBA")
                        eye_im = eye_im.resize((badge_size, badge_size), Image.Resampling.NEAREST)
                        canvas.alpha_composite(eye_im, (int(qx - half), int(qy - half)))
                    except Exception:
                        pass

            if q.get("dependencies"):
                lock_bytes = self.ext.resolve_texture("ftbquests:textures/gui/quest_locked.png")
                if lock_bytes:
                    try:
                        lock_im = Image.open(io.BytesIO(lock_bytes)).convert("RGBA")
                        lock_im = lock_im.resize((badge_size, badge_size), Image.Resampling.NEAREST)
                        canvas.alpha_composite(lock_im, (int(qx + half - badge_size), int(qy + half - badge_size)))
                    except Exception:
                        pass

            # E. 节点下方任务标题
            raw_title = q.get("title")
            if raw_title:
                clean_title = strip_color_codes(raw_title)
                draw.text((qx, qy + half + int(4 * scale)), clean_title, fill=TEXT_COLOR, font=font_title, anchor="mt")

        # 6. 左上角章节标题与水印装饰
        ch_title = strip_color_codes(ch.get("title") or chapter_key)
        group_name = strip_color_codes(ch.get("_group_title") or "")
        group_tag = f"[{group_name}] " if group_name and group_name != "未分组" else ""
        header_text = f"{group_tag}{ch_title} ({len(quests)} 任务)"

        font_header = get_default_font(max(14, int(18 * scale)))
        text_x = 24
        
        # 尝试在标题前绘制真实任务书小图标
        book_bytes = self.ext.resolve_texture("ftbquests:book")
        if book_bytes:
            try:
                b_img = Image.open(io.BytesIO(book_bytes)).convert("RGBA")
                b_size = max(16, int(18 * scale))
                b_img = b_img.resize((b_size, b_size), Image.Resampling.NEAREST)
                canvas.paste(b_img, (text_x, 21), b_img)
                text_x += b_size + 8
            except Exception:
                pass

        draw.text((text_x, 20), header_text, fill=(255, 255, 255, 240), font=font_header)
        draw.text((24, max(46, int(46 * scale))), "FTB Quests 离线高保真渲染引擎 • 实际游戏贴图生成", fill=(120, 126, 145, 200), font=get_default_font(max(10, int(12 * scale))))

        # 若为空章节，在画布正中提示
        if not quests:
            tip_font = get_default_font(max(14, int(18 * scale)))
            draw.text((img_w // 2, img_h // 2), "— 本章节暂无任务 (筹备中) —", fill=(120, 126, 145, 180), font=tip_font, anchor="mm")

        return canvas

    def export_chapter_image(self, chapter_key: str, output_path: str, scale: float = 1.0) -> bool:
        """渲染并导出为 PNG 图像文件"""
        img = self.render_chapter(chapter_key, scale=scale)
        if not img:
            return False

        out_dir = os.path.dirname(os.path.abspath(output_path))
        os.makedirs(out_dir, exist_ok=True)
        img.save(output_path, "PNG")
        return True


_renderer_instance: Optional[ChapterRenderer] = None

def get_renderer(qm: Optional[QuestManager] = None) -> ChapterRenderer:
    global _renderer_instance
    if _renderer_instance is None or (qm and _renderer_instance.qm != qm):
        _renderer_instance = ChapterRenderer(qm)
    return _renderer_instance

def reset_renderer(qm: Optional[QuestManager] = None) -> ChapterRenderer:
    global _renderer_instance
    _renderer_instance = ChapterRenderer(qm)
    return _renderer_instance


if __name__ == "__main__":
    renderer = get_renderer()
    out_dir = os.path.join(SCRIPT_DIR, "exports")
    os.makedirs(out_dir, exist_ok=True)
    out_file = os.path.join(out_dir, "chapter_test.png")
    print(f"[*] 正在渲染并导出章节 [{test_ch}] 到 {out_file}...")
    success = renderer.export_chapter_image(test_ch, out_file, scale=1.0)
    if success:
        print(f"[+] 导出成功！尺寸: {Image.open(out_file).size}")
    else:
        print("[-] 导出失败")
