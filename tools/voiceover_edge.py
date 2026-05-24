"""
免费中文配音工具 — 使用 Microsoft Edge TTS。

用法:
    # 单个文本生成配音
    python tools/voiceover_edge.py --text "你好世界" --output out.mp3

    # 从脚本 JSON 生成逐场景配音
    python tools/voiceover_edge.py --script-json projects/my-video/script.json --scene-dir audio/scenes

    # 指定声音
    python tools/voiceover_edge.py --script-json script.json --voice zh-CN-YunxiNeural

可用中文声音:
    zh-CN-XiaoxiaoNeural   (女声，默认)
    zh-CN-YunxiNeural      (男声)
    zh-CN-XiaoyiNeural     (女声)
    zh-CN-YunjianNeural    (男声)
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

try:
    import edge_tts
except ImportError:
    print("需要安装 edge-tts: pip install edge-tts")
    sys.exit(1)

from config import find_workspace_root

CN_VOICES = [
    "zh-CN-XiaoxiaoNeural",
    "zh-CN-YunxiNeural",
    "zh-CN-XiaoyiNeural",
    "zh-CN-YunjianNeural",
]


async def text_to_speech(text: str, output_path: str, voice: str,
                         rate: str = "+0%", pitch: str = "+0Hz") -> bool:
    """将文本转为 MP3 音频。"""
    communicate = edge_tts.Communicate(text, voice, rate=rate, pitch=pitch)
    Path(output_path).parent.mkdir(parents=True, exist_ok=True)
    await communicate.save(output_path)
    return True


async def generate_scenes(script_json: dict, scene_dir: str, voice: str,
                          rate: str = "+0%", pitch: str = "+0Hz") -> list[dict]:
    """从脚本 JSON 为每个场景生成配音 MP3。"""
    scenes = script_json.get("scenes", [])
    if not scenes:
        print("警告: 脚本中没有场景")
        return []

    output_dir = Path(scene_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    results = []

    for scene in scenes:
        narration = scene.get("narration", "")
        if not narration:
            continue

        scene_id = scene.get("id", f"scene_{len(results)}")
        out_path = output_dir / f"{scene_id}.mp3"
        print(f"  生成: {scene_id}.mp3 ({len(narration)} 字)")

        try:
            await text_to_speech(narration, str(out_path), voice, rate, pitch)
            results.append({
                "scene_id": scene_id,
                "output": str(out_path),
                "chars": len(narration),
                "success": True,
            })
        except Exception as e:
            print(f"  失败 [{scene_id}]: {e}")
            results.append({
                "scene_id": scene_id,
                "error": str(e),
                "success": False,
            })

    return results


async def generate_single(text: str, output_path: str, voice: str,
                          rate: str = "+0%", pitch: str = "+0Hz") -> dict:
    """生成单个配音文件。"""
    ok = await text_to_speech(text, output_path, voice, rate, pitch)
    return {
        "output": output_path,
        "chars": len(text),
        "success": ok,
    }


def main():
    parser = argparse.ArgumentParser(description="免费中文配音工具 (Edge TTS)")
    parser.add_argument("--text", help="单个文本")
    parser.add_argument("--script-json", help="脚本 JSON 文件路径")
    parser.add_argument("--scene-dir", default="./audio/scenes", help="场景音频输出目录")
    parser.add_argument("--output", "-o", help="单文件输出路径")
    parser.add_argument("--voice", default="zh-CN-XiaoxiaoNeural",
                        help=f"中文声音。可选: {', '.join(CN_VOICES)}")
    parser.add_argument("--rate", default="+0%", help="语速调整")
    parser.add_argument("--pitch", default="+0Hz", help="音调调整")
    parser.add_argument("--json", action="store_true", help="JSON 格式输出")
    parser.add_argument("--dry-run", action="store_true")

    args = parser.parse_args()

    if args.dry_run:
        print(f"[dry-run] 声音: {args.voice}")
        if args.script_json:
            print(f"[dry-run] 脚本: {args.script_json}")
            print(f"[dry-run] 输出目录: {args.scene_dir}")
        if args.text:
            print(f"[dry-run] 文本 ({len(args.text)} 字): {args.text[:50]}...")
        return

    if args.script_json:
        with open(args.script_json, encoding="utf-8") as f:
            script = json.load(f)
        print(f"配音: {script['meta'].get('title', '无标题')} ({len(script.get('scenes', []))} 个场景)")

        results = asyncio.run(generate_scenes(
            script, args.scene_dir, args.voice, args.rate, args.pitch
        ))

        ok = sum(1 for r in results if r["success"])
        print(f"完成: {ok}/{len(results)} 个场景")
        if args.json:
            print(json.dumps(results, ensure_ascii=False, indent=2))

    elif args.text and args.output:
        result = asyncio.run(generate_single(
            args.text, args.output, args.voice, args.rate, args.pitch
        ))
        if result["success"]:
            print(f"配音已生成: {args.output}")
        if args.json:
            print(json.dumps(result, ensure_ascii=False))

    else:
        print("错误: 需要 --script-json 或 (--text + --output)")
        sys.exit(1)


if __name__ == "__main__":
    main()
