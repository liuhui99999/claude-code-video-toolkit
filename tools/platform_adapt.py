"""
多平台视频格式适配工具 — 将视频转为各平台所需尺寸。

用法:
    python tools/platform_adapt.py --input video.mp4 --target douyin --output video_douyin.mp4
    python tools/platform_adapt.py --input video.mp4 --target all --output-dir ./platforms/
    python tools/platform_adapt.py --input video.mp4 --width 1080 --height 1440

支持策略:
    center-crop  — 居中裁剪（默认）
    letterbox    — 加黑边，不裁切
    blur-fill    — 模糊背景填充
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

PLATFORM_PRESETS = {
    "douyin":      {"width": 1080, "height": 1920, "ratio": "9:16",  "label": "抖音/快手"},
    "kuaishou":    {"width": 1080, "height": 1920, "ratio": "9:16",  "label": "快手"},
    "bilibili":    {"width": 1920, "height": 1080, "ratio": "16:9",  "label": "B站"},
    "youtube":     {"width": 1920, "height": 1080, "ratio": "16:9",  "label": "YouTube"},
    "xiaohongshu": {"width": 1080, "height": 1440, "ratio": "3:4",   "label": "小红书"},
    "instagram":   {"width": 1080, "height": 1080, "ratio": "1:1",   "label": "Instagram"},
    "wechat":      {"width": 1080,  "height": 810,  "ratio": "4:3",  "label": "微信视频号"},
}


def get_video_info(input_path: str) -> dict | None:
    """通过 ffprobe 获取视频宽高信息。"""
    try:
        result = subprocess.run(
            ["ffprobe", "-v", "error", "-select_streams", "v:0",
             "-show_entries", "stream=width,height,duration",
             "-of", "json", input_path],
            capture_output=True, text=True,
        )
        data = json.loads(result.stdout)
        stream = data["streams"][0]
        return {
            "width": stream.get("width", 0),
            "height": stream.get("height", 0),
            "duration": float(stream.get("duration", 0)),
        }
    except Exception:
        return None


def adapt_center_crop(input_path: str, output_path: str,
                      target_w: int, target_h: int) -> bool:
    """居中裁剪适配。"""
    cmd = [
        "ffmpeg", "-y",
        "-i", input_path,
        "-vf", (
            f"scale=iw*max({target_w}/iw\\,{target_h}/ih)"
            f":ih*max({target_w}/iw\\,{target_h}/ih)"
            f",crop={target_w}:{target_h}"
        ),
        "-c:v", "libx264", "-preset", "fast", "-crf", "23",
        "-c:a", "aac", "-b:a", "128k",
        output_path,
    ]
    try:
        subprocess.run(cmd, check=True, capture_output=True, text=True)
        return True
    except subprocess.CalledProcessError as e:
        print(f"裁剪失败: {e.stderr}")
        return False


def adapt_letterbox(input_path: str, output_path: str,
                    target_w: int, target_h: int) -> bool:
    """加黑边适配（不裁切）。"""
    cmd = [
        "ffmpeg", "-y",
        "-i", input_path,
        "-vf", (
            f"scale=iw*min({target_w}/iw\\,{target_h}/ih)"
            f":ih*min({target_w}/iw\\,{target_h}/ih)"
            f",pad={target_w}:{target_h}:({target_w}-iw*min({target_w}/iw\\,{target_h}/ih))/2"
            f":({target_h}-ih*min({target_w}/iw\\,{target_h}/ih))/2:black"
        ),
        "-c:v", "libx264", "-preset", "fast", "-crf", "23",
        "-c:a", "aac", "-b:a", "128k",
        output_path,
    ]
    try:
        subprocess.run(cmd, check=True, capture_output=True, text=True)
        return True
    except subprocess.CalledProcessError as e:
        print(f"Letterbox 失败: {e.stderr}")
        return False


def adapt_blur_fill(input_path: str, output_path: str,
                    target_w: int, target_h: int) -> bool:
    """模糊背景填充适配（适合竖屏转横屏）。"""
    cmd = [
        "ffmpeg", "-y",
        "-i", input_path,
        "-filter_complex",
        (
            f"[0:v]split[orig][blur];"
            f"[blur]scale={target_w}:{target_h}"
            f":force_original_aspect_ratio=increase,crop={target_w}:{target_h}"
            f",boxblur=20:10[bg];"
            f"[orig]scale={target_w}:{target_h}"
            f":force_original_aspect_ratio=decrease[fg];"
            f"[bg][fg]overlay=(W-w)/2:(H-h)/2"
        ),
        "-c:v", "libx264", "-preset", "fast", "-crf", "23",
        "-c:a", "aac", "-b:a", "128k",
        output_path,
    ]
    try:
        subprocess.run(cmd, check=True, capture_output=True, text=True)
        return True
    except subprocess.CalledProcessError as e:
        print(f"Blur-fill 失败: {e.stderr}")
        return False


def main():
    parser = argparse.ArgumentParser(description="多平台视频格式适配")
    parser.add_argument("--input", "-i", required=True, help="输入视频文件")
    parser.add_argument("--target", default="douyin",
                        help=f"目标平台或 'all'。可选: {', '.join(PLATFORM_PRESETS.keys())}")
    parser.add_argument("--width", type=int, help="自定义宽度")
    parser.add_argument("--height", type=int, help="自定义高度")
    parser.add_argument("--strategy", default="center-crop",
                        choices=["center-crop", "letterbox", "blur-fill"],
                        help="适配策略")
    parser.add_argument("--output", "-o", help="输出路径")
    parser.add_argument("--output-dir", help="批量输出目录")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--dry-run", action="store_true")

    args = parser.parse_args()

    # 确定目标列表
    targets = []
    if args.target == "all":
        targets = [(name, preset) for name, preset in PLATFORM_PRESETS.items()]
    elif args.target in PLATFORM_PRESETS:
        preset = PLATFORM_PRESETS[args.target]
        targets = [(args.target, preset)]
    elif args.width and args.height:
        targets = [("custom", {"width": args.width, "height": args.height,
                                "ratio": f"{args.width}:{args.height}", "label": "自定义"})]
    else:
        print(f"错误: 未知平台 '{args.target}'。可选: {', '.join(PLATFORM_PRESETS)}")
        sys.exit(1)

    if args.dry_run:
        print(f"[dry-run] 输入: {args.input}")
        for name, preset in targets:
            print(f"[dry-run] {preset['label']} ({name}): {preset['width']}x{preset['height']}")
        print(f"[dry-run] 策略: {args.strategy}")
        return

    input_path = Path(args.input)
    if not input_path.exists():
        print(f"错误: 文件不存在 {args.input}")
        sys.exit(1)

    base_name = input_path.stem
    results = []

    strategy_fn = {
        "center-crop": adapt_center_crop,
        "letterbox": adapt_letterbox,
        "blur-fill": adapt_blur_fill,
    }[args.strategy]

    for name, preset in targets:
        w, h = preset["width"], preset["height"]
        label = preset["label"]

        if args.output and len(targets) == 1:
            out_path = args.output
        elif args.output_dir:
            out_dir = Path(args.output_dir)
            out_dir.mkdir(parents=True, exist_ok=True)
            out_path = str(out_dir / f"{base_name}_{name}_{w}x{h}.mp4")
        else:
            out_path = str(input_path.parent / f"{base_name}_{name}.mp4")

        print(f"[{label}] {w}x{h} → {out_path}")
        ok = strategy_fn(str(input_path), out_path, w, h)
        results.append({
            "platform": name,
            "label": label,
            "size": f"{w}x{h}",
            "output": out_path,
            "success": ok,
        })

    if args.json:
        print(json.dumps(results, ensure_ascii=False, indent=2))
    else:
        ok_count = sum(1 for r in results if r["success"])
        print(f"完成: {ok_count}/{len(results)} 个")


if __name__ == "__main__":
    main()
