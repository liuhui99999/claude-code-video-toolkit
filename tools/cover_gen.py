"""
视频封面图生成工具 — 使用 PIL 合成中文封面图。

用法:
    python tools/cover_gen.py --title "AI真的会取代程序员吗？" --size bilibili --output cover.png
    python tools/cover_gen.py --title "我的视频" --subtitle "深度分析" --brand default --size douyin

支持的平台尺寸:
    bilibili (1920x1080), douyin (1080x1920), xiaohongshu (1080x1440), youtube (1920x1080)
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import sys
from pathlib import Path

try:
    from PIL import Image, ImageDraw, ImageFont, ImageFilter
except ImportError:
    print("需要安装 Pillow: pip install Pillow")
    sys.exit(1)

from config import find_workspace_root, get_brand_dir

# ── 平台预设尺寸 ──────────────────────────────────────────────────
PLATFORM_SIZES = {
    "bilibili":    (1920, 1080),
    "youtube":     (1920, 1080),
    "douyin":      (1080, 1920),
    "kuaishou":    (1080, 1920),
    "xiaohongshu": (1080, 1440),
    "instagram":   (1080, 1080),
}

# ── 跨平台中文字体候选 ────────────────────────────────────────────
_CN_FONT_CANDIDATES = {
    "Windows": {
        "regular": [
            "C:/Windows/Fonts/msyh.ttc",
            "C:/Windows/Fonts/simsun.ttc",
            "C:/Windows/Fonts/simhei.ttf",
        ],
        "bold": [
            "C:/Windows/Fonts/msyhbd.ttc",
            "C:/Windows/Fonts/simhei.ttf",
        ],
    },
    "Darwin": {
        "regular": [
            "/System/Library/Fonts/PingFang.ttc",
            "/System/Library/Fonts/STHeiti Light.ttc",
        ],
        "bold": [
            "/System/Library/Fonts/PingFang.ttc",
            "/System/Library/Fonts/STHeiti Medium.ttc",
        ],
    },
    "Linux": {
        "regular": [
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
            "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
        ],
        "bold": [
            "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
            "/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc",
        ],
    },
}


def load_cn_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    """加载中文字体，找不到则回退到默认字体。"""
    system = platform.system()
    key = "bold" if bold else "regular"
    candidates = _CN_FONT_CANDIDATES.get(system, {}).get(key, [])
    for path in candidates:
        if Path(path).exists():
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


def load_brand_colors(brand_name: str | None) -> dict:
    """从品牌配置加载颜色，找不到则返回默认色。"""
    defaults = {
        "primary": "#3B82F6",
        "primaryDark": "#1E40AF",
        "bgDark": "#0F172A",
        "bgLight": "#FFFFFF",
        "textLight": "#94A3B8",
        "textDark": "#F8FAFC",
    }
    if not brand_name:
        return defaults
    brand_dir = get_brand_dir(brand_name)
    if not brand_dir:
        return defaults
    try:
        with open(brand_dir / "brand.json") as f:
            data = json.load(f)
        colors = data.get("colors", {})
        return {
            "primary": colors.get("primary", defaults["primary"]),
            "primaryDark": colors.get("primaryDark", defaults["primaryDark"]),
            "bgDark": colors.get("bgDark", defaults["bgDark"]),
            "bgLight": colors.get("bgLight", defaults["bgLight"]),
            "textLight": colors.get("textLight", defaults["textLight"]),
            "textDark": colors.get("textDark", defaults["textDark"]),
        }
    except (OSError, json.JSONDecodeError):
        return defaults


def hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    """将 #RRGGBB 转为 (R, G, B)。"""
    c = hex_color.lstrip("#")
    return tuple(int(c[i:i + 2], 16) for i in (0, 2, 4))


def _interp_color(c1: tuple, c2: tuple, t: float) -> tuple:
    return tuple(int(a + (b - a) * t) for a, b in zip(c1, c2))


def draw_gradient_bg(size: tuple[int, int], color_top: str, color_bottom: str) -> Image.Image:
    """绘制垂直渐变色背景。"""
    w, h = size
    img = Image.new("RGBA", (w, h))
    pixels = img.load()
    top_rgb = hex_to_rgb(color_top)
    bot_rgb = hex_to_rgb(color_bottom)
    for y in range(h):
        t = y / max(h - 1, 1)
        r, g, b = _interp_color(top_rgb, bot_rgb, t)
        for x in range(w):
            pixels[x, y] = (r, g, b, 255)
    return img


def draw_centered_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    y: int,
    font: ImageFont.FreeTypeFont,
    color: str,
    canvas_width: int,
) -> int:
    """在画布上居中绘制文本，返回文字实际高度。"""
    bbox = draw.textbbox((0, 0), text, font=font)
    tw = bbox[2] - bbox[0]
    th = bbox[3] - bbox[1]
    x = (canvas_width - tw) // 2
    draw.text((x - bbox[0], y - bbox[1]), text, font=font, fill=color)
    return th


def render_cover(
    title: str,
    subtitle: str | None = None,
    size: tuple[int, int] = (1920, 1080),
    colors: dict | None = None,
    logo_path: str | None = None,
    output: str = "cover.png",
):
    """生成封面图。"""
    if colors is None:
        colors = load_brand_colors(None)

    w, h = size

    # 背景渐变
    bg = draw_gradient_bg(size, colors["bgDark"], colors["primaryDark"])
    draw = ImageDraw.Draw(bg)

    # 标题（大字居中）
    title_size = min(w // 10, 120)
    title_font = load_cn_font(title_size, bold=True)
    title_y = h // 3
    draw_centered_text(draw, title, title_y, title_font, colors["textDark"], w)

    # 副标题
    if subtitle:
        sub_size = min(w // 22, 60)
        sub_font = load_cn_font(sub_size)
        sub_y = title_y + title_size + 60
        draw_centered_text(draw, subtitle, sub_y, sub_font, colors["textLight"], w)

    # Logo（右下角）
    if logo_path and Path(logo_path).exists():
        try:
            logo = Image.open(logo_path).convert("RGBA")
            logo_h = h // 10
            logo_ratio = logo.width / logo.height
            logo_w = int(logo_h * logo_ratio)
            logo = logo.resize((logo_w, logo_h), Image.LANCZOS)
            margin = 40
            bg.paste(logo, (w - logo_w - margin, h - logo_h - margin), logo)
        except Exception as e:
            print(f"[封面] Logo 添加失败: {e}")

    # 装饰线（主色水平线）
    line_y = h - h // 6
    line_w = w // 3
    line_x = (w - line_w) // 2
    draw.rectangle([line_x, line_y, line_x + line_w, line_y + 4], fill=colors["primary"])

    bg.save(output)
    return output


def main():
    parser = argparse.ArgumentParser(description="视频封面图生成工具")
    parser.add_argument("--title", required=True, help="封面主标题")
    parser.add_argument("--subtitle", help="封面副标题")
    parser.add_argument("--brand", help="品牌名（加载品牌色）")
    parser.add_argument("--size", default="bilibili",
                        help=f"平台预设或 WxH。预设: {', '.join(PLATFORM_SIZES.keys())}")
    parser.add_argument("--logo", help="Logo 图片路径")
    parser.add_argument("--output", "-o", default="cover.png", help="输出路径")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--dry-run", action="store_true")

    args = parser.parse_args()

    # 解析尺寸
    if args.size.lower() in PLATFORM_SIZES:
        canvas = PLATFORM_SIZES[args.size.lower()]
    else:
        parts = args.size.split("x")
        if len(parts) == 2 and parts[0].isdigit() and parts[1].isdigit():
            canvas = (int(parts[0]), int(parts[1]))
        else:
            print(f"错误: 无效尺寸 '{args.size}'。可选: {', '.join(PLATFORM_SIZES)} 或 WxH")
            sys.exit(1)

    if args.dry_run:
        print(f"[dry-run] 标题: {args.title}")
        print(f"[dry-run] 副标题: {args.subtitle or '(无)'}")
        print(f"[dry-run] 尺寸: {canvas[0]}x{canvas[1]}")
        print(f"[dry-run] 输出: {args.output}")
        return

    colors = load_brand_colors(args.brand)

    output = render_cover(
        title=args.title,
        subtitle=args.subtitle,
        size=canvas,
        colors=colors,
        logo_path=args.logo,
        output=args.output,
    )

    if args.json:
        print(json.dumps({
            "output": str(Path(output).resolve()),
            "size": f"{canvas[0]}x{canvas[1]}",
            "title": args.title,
        }, ensure_ascii=False))
    else:
        print(f"封面已生成: {output}")


if __name__ == "__main__":
    main()
