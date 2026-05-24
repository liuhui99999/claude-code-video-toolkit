"""
moviepy + PIL 视频合成工具 — 读取脚本 JSON，按场景合成中文视频。

用法:
    python tools/workflow_build.py --script-json projects/my-video/script.json --output video.mp4
    python tools/workflow_build.py --script-json script.json --audio-dir audio/scenes --music music.mp3
"""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import sys
from pathlib import Path

try:
    from PIL import Image, ImageDraw, ImageFont
    from moviepy import (
        AudioFileClip,
        ColorClip,
        CompositeAudioClip,
        CompositeVideoClip,
        ImageClip,
        VideoFileClip,
        vfx,
    )
    from moviepy.audio.fx.AudioFadeIn import AudioFadeIn
    from moviepy.audio.fx.AudioFadeOut import AudioFadeOut
    from moviepy.audio.fx.MultiplyVolume import MultiplyVolume
except ImportError as e:
    print(f"缺少依赖: {e}")
    print("安装: pip install -r tools/requirements.txt")
    sys.exit(1)

from config import find_workspace_root

# ── 中文字体 ────────────────────────────────────────────────────
_CN_FONT_CANDIDATES = {
    "Windows": {
        "regular": ["C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/simhei.ttf"],
        "bold": ["C:/Windows/Fonts/msyhbd.ttc", "C:/Windows/Fonts/simhei.ttf"],
    },
    "Darwin": {
        "regular": ["/System/Library/Fonts/PingFang.ttc"],
        "bold": ["/System/Library/Fonts/PingFang.ttc"],
    },
    "Linux": {
        "regular": ["/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"],
        "bold": ["/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"],
    },
}


def load_font(size: int, bold: bool = False):
    system = platform.system()
    key = "bold" if bold else "regular"
    for path in _CN_FONT_CANDIDATES.get(system, {}).get(key, []):
        if Path(path).exists():
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


# ── PIL 文字渲染（缓存） ─────────────────────────────────────────
TEXT_CACHE_DIR = None


def _get_cache_dir() -> Path:
    global TEXT_CACHE_DIR
    if TEXT_CACHE_DIR is None:
        root = find_workspace_root()
        TEXT_CACHE_DIR = root / ".text_cache"
        TEXT_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    return TEXT_CACHE_DIR


def render_text_png(text: str, size: int, hex_color: str) -> str:
    """将文字渲染为透明 PNG，按内容哈希缓存。"""
    cache = _get_cache_dir()
    key = hashlib.sha1(f"{text}|{size}|{hex_color}".encode()).hexdigest()[:16]
    path = cache / f"{key}.png"
    if path.exists():
        return str(path)

    font = load_font(size, bold=(size >= 72))
    bbox = ImageDraw.Draw(Image.new("RGBA", (1, 1))).textbbox((0, 0), text, font=font)
    tw = bbox[2] - bbox[0]
    th = bbox[3] - bbox[1]
    pad = max(20, size // 3)

    img = Image.new("RGBA", (tw + pad * 2, th + pad * 2), (0, 0, 0, 0))
    rgb = tuple(int(hex_color.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4))
    ImageDraw.Draw(img).text(
        (pad - bbox[0], pad - bbox[1]), text, font=font, fill=(*rgb, 255)
    )
    img.save(path)
    return str(path)


def text_clip(text: str, *, size: int, color: str, duration: float,
              start: float, position=("center", "center")):
    """创建一个带文字叠加的 ImageClip。"""
    return (
        ImageClip(render_text_png(text, size, color))
        .with_duration(duration)
        .with_start(start)
        .with_position(position)
    )


def fade_in_out(clip, fin: float = 0.3, fout: float = 0.3):
    return clip.with_effects([vfx.FadeIn(fin), vfx.FadeOut(fout)])


def color_bg(rgb_hex: str, size: tuple, duration: float, start: float = 0.0):
    rgb = tuple(int(rgb_hex.lstrip("#")[i:i + 2], 16) for i in (0, 2, 4))
    return ColorClip(size, color=rgb).with_duration(duration).with_start(start)


# ── 场景构建 ──────────────────────────────────────────────────


def build_hook_scene(scene: dict, audio_start: float, canvas: tuple) -> list:
    """hook 场景：深色背景 + 大字冲击标题。"""
    clips = []
    dur = scene.get("duration_seconds", 4.0)
    start = audio_start
    w, h = canvas

    bg_color = scene.get("background", {}).get("value", "#0F172A")
    clips.append(color_bg(bg_color, canvas, dur, start))

    overlays = scene.get("text_overlays", [])
    for i, ov in enumerate(overlays):
        ov_size = ov.get("size", 100)
        ov_color = ov.get("color", "#FFFFFF")
        pos = ov.get("position", "center")
        offset_y = ov.get("offset_y", -(len(overlays) - 1) * 60 + i * 120 + h // 3)
        actual_pos = (pos, offset_y) if pos == "center" else pos
        clips.append(fade_in_out(text_clip(
            ov["text"], size=ov_size, color=ov_color,
            duration=max(dur - 0.3, 0.5), start=start + 0.15,
            position=actual_pos,
        )))
    return clips


def build_info_scene(scene: dict, audio_start: float, canvas: tuple) -> list:
    """info 场景: 深色背景 + 数据/要点文字。"""
    clips = []
    dur = scene.get("duration_seconds", 8.0)
    start = audio_start
    w, h = canvas

    bg_color = scene.get("background", {}).get("value", "#0F172A")
    clips.append(color_bg(bg_color, canvas, dur, start))

    overlays = scene.get("text_overlays", [])
    # info 场景用交错时间逐个出现
    stagger = dur / max(len(overlays) + 1, 1)
    for i, ov in enumerate(overlays):
        ov_start = start + stagger * (i + 0.3)
        ov_dur = min(dur - stagger * (i + 0.3) - 0.2, stagger * 1.5)
        ov_size = ov.get("size", 60)
        ov_color = ov.get("color", "#FFFFFF")
        offset_y = ov.get("offset_y", h // 3 + i * 140)
        clips.append(fade_in_out(text_clip(
            ov["text"], size=ov_size, color=ov_color,
            duration=max(ov_dur, 1.0), start=ov_start,
            position=("center", offset_y),
        ), fin=0.2, fout=0.2))
    return clips


def build_cta_scene(scene: dict, audio_start: float, canvas: tuple) -> list:
    """cta 场景: 品牌色背景 + 号召行动文字。"""
    clips = []
    dur = scene.get("duration_seconds", 4.0)
    start = audio_start
    w, h = canvas

    bg_color = scene.get("background", {}).get("value", "#1E40AF")
    clips.append(color_bg(bg_color, canvas, dur, start))

    overlays = scene.get("text_overlays", [])
    for i, ov in enumerate(overlays):
        ov_size = ov.get("size", 100)
        ov_color = ov.get("color", "#FFFFFF")
        offset_y = ov.get("offset_y", h // 3 + i * 150)
        clips.append(fade_in_out(text_clip(
            ov["text"], size=ov_size, color=ov_color,
            duration=dur - 0.2, start=start + 0.1,
            position=("center", offset_y),
        )))
    return clips


def build_outro_scene(scene: dict, audio_start: float, canvas: tuple) -> list:
    """outro 场景: 深色背景 + Logo/URL。"""
    clips = []
    dur = scene.get("duration_seconds", 3.0)
    start = audio_start
    w, h = canvas

    bg_color = scene.get("background", {}).get("value", "#0F172A")
    clips.append(color_bg(bg_color, canvas, dur, start))

    overlays = scene.get("text_overlays", [])
    for i, ov in enumerate(overlays):
        ov_size = ov.get("size", 60)
        ov_color = ov.get("color", "#94A3B8")
        offset_y = ov.get("offset_y", h * 2 // 3 + i * 80)
        clips.append(fade_in_out(text_clip(
            ov["text"], size=ov_size, color=ov_color,
            duration=dur - 0.2, start=start + 0.1,
            position=("center", offset_y),
        )))
    return clips


def build_default_scene(scene: dict, audio_start: float, canvas: tuple) -> list:
    """默认场景：居中文字。"""
    clips = []
    dur = scene.get("duration_seconds", 4.0)
    start = audio_start
    w, h = canvas

    bg_color = scene.get("background", {}).get("value", "#0F172A")
    clips.append(color_bg(bg_color, canvas, dur, start))

    overlays = scene.get("text_overlays", [])
    for i, ov in enumerate(overlays):
        ov_size = ov.get("size", 80)
        ov_color = ov.get("color", "#FFFFFF")
        offset_y = ov.get("offset_y", h // 3 + i * 140)
        clips.append(fade_in_out(text_clip(
            ov["text"], size=ov_size, color=ov_color,
            duration=dur - 0.2, start=start + 0.1,
            position=("center", offset_y),
        )))
    return clips


SCENE_BUILDERS = {
    "hook": build_hook_scene,
    "problem": build_hook_scene,
    "info": build_info_scene,
    "reveal": build_hook_scene,
    "cta": build_cta_scene,
    "outro": build_outro_scene,
    "credits": build_outro_scene,
}


def build_full_video(
    script_json: dict,
    audio_dir: str | None = None,
    music_path: str | None = None,
    output: str = "out.mp4",
    width: int = 1920,
    height: int = 1080,
    fps: int = 30,
):
    """从脚本 JSON 构建完整视频。"""
    scenes = script_json.get("scenes", [])
    if not scenes:
        print("错误: 脚本中没有场景")
        return None

    canvas = (width, height)
    all_clips = []
    audio_start = 0.0

    # 构建每个场景的视频层
    for scene in scenes:
        scene_type = scene.get("type", "default")
        builder = SCENE_BUILDERS.get(scene_type, build_default_scene)
        scene_clips = builder(scene, audio_start, canvas)
        all_clips.extend(scene_clips)
        audio_start += scene.get("duration_seconds", 4.0)

    total_duration = audio_start

    final = CompositeVideoClip(all_clips, size=canvas).with_duration(total_duration)

    # 混音
    audio_clips = []
    if audio_dir:
        audio_path = Path(audio_dir)
        mp3_files = sorted(audio_path.glob("*.mp3"))
        if mp3_files:
            audio_pos = 0.0
            for mp3 in mp3_files:
                try:
                    ac = (
                        AudioFileClip(str(mp3))
                        .with_start(audio_pos)
                    )
                    audio_pos += ac.duration
                    audio_clips.append(ac)
                except Exception as e:
                    print(f"音频加载失败 {mp3.name}: {e}")

    if music_path and Path(music_path).exists():
        try:
            music = (
                AudioFileClip(music_path)
                .with_effects([
                    MultiplyVolume(0.18),
                    AudioFadeIn(0.5),
                    AudioFadeOut(1.5),
                ])
                .with_duration(total_duration)
            )
            audio_clips.insert(0, music)
        except Exception as e:
            print(f"背景音乐加载失败: {e}")

    if audio_clips:
        final = final.with_audio(CompositeAudioClip(audio_clips))

    final.write_videofile(
        output, fps=fps, codec="libx264", audio_codec="aac",
        preset="medium", threads=4,
    )
    print(f"视频已生成: {output}")
    return output


def main():
    parser = argparse.ArgumentParser(description="moviepy+PIL 视频合成工具")
    parser.add_argument("--script-json", required=True, help="脚本 JSON 文件路径")
    parser.add_argument("--audio-dir", help="场景配音目录")
    parser.add_argument("--music", help="背景音乐文件")
    parser.add_argument("--output", "-o", default="out.mp4", help="输出视频路径")
    parser.add_argument("--width", type=int, default=1920)
    parser.add_argument("--height", type=int, default=1080)
    parser.add_argument("--fps", type=int, default=30)
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--dry-run", action="store_true")

    args = parser.parse_args()

    if args.dry_run:
        print(f"[dry-run] 脚本: {args.script_json}")
        print(f"[dry-run] 画布: {args.width}x{args.height} @{args.fps}fps")
        print(f"[dry-run] 输出: {args.output}")
        return

    with open(args.script_json, encoding="utf-8") as f:
        script = json.load(f)

    meta = script.get("meta", {})
    print(f"视频: {meta.get('title', '无标题')} ({len(script.get('scenes', []))} 个场景)")

    output = build_full_video(
        script_json=script,
        audio_dir=args.audio_dir,
        music_path=args.music,
        output=args.output,
        width=args.width,
        height=args.height,
        fps=args.fps,
    )

    if args.json and output:
        print(json.dumps({
            "video_path": str(Path(output).resolve()),
            "scenes": len(script.get("scenes", [])),
        }, ensure_ascii=False))


if __name__ == "__main__":
    main()
