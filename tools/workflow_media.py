"""
自媒体工作流编排器 — 一键串联选题→文案→配音→视频→字幕→封面→分发。

用法:
    # 一键全流程
    python tools/workflow_media.py --topic "AI趋势分析" --project-dir projects/my-video

    # 单步执行（断点续跑自动跳过已完成阶段）
    python tools/workflow_media.py --project-dir projects/my-video --only-stage subtitles

    # 跳过某些阶段
    python tools/workflow_media.py --topic "科技热点" --project-dir projects/my-video --skip-stages music,adapt

工作流状态保存在 <project-dir>/workflow_state.json，支持断点续跑。
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from dataclasses import dataclass, field, asdict
from pathlib import Path
from enum import Enum


class Stage(Enum):
    """工作流阶段。"""
    SCRIPT = "script"
    VOICEOVER = "voiceover"
    VIDEO = "video"
    SUBTITLES = "subtitles"
    COVER = "cover"
    MUSIC = "music"
    ADAPT = "adapt"


STAGE_ORDER = list(Stage)


@dataclass
class StageStatus:
    status: str = "pending"  # pending | in_progress | done | skipped | failed
    timestamp: str | None = None
    error: str | None = None
    output_paths: dict = field(default_factory=dict)


@dataclass
class WorkflowState:
    project_dir: str = ""
    current_stage: str = "script"
    topic: str = ""
    stages: dict[str, StageStatus] = field(default_factory=dict)
    meta: dict = field(default_factory=dict)

    def __post_init__(self):
        if not self.stages:
            self.stages = {s.value: StageStatus() for s in STAGE_ORDER}
        if isinstance(self.stages, dict):
            for key, val in self.stages.items():
                if isinstance(val, dict):
                    self.stages[key] = StageStatus(**val)


def load_state(project_dir: str) -> WorkflowState:
    path = Path(project_dir) / "workflow_state.json"
    if path.exists():
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return WorkflowState(**data)
    return WorkflowState(project_dir=project_dir)


def save_state(state: WorkflowState):
    path = Path(state.project_dir) / "workflow_state.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {
        "project_dir": state.project_dir,
        "current_stage": state.current_stage,
        "topic": state.topic,
        "stages": {
            k: asdict(v) if hasattr(v, "__dataclass_fields__") else v
            for k, v in state.stages.items()
        },
        "meta": state.meta,
    }
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def find_python():
    """找到 Python 解释器路径。"""
    return sys.executable


def get_tools_dir() -> Path:
    return Path(__file__).resolve().parent


def run_tool(tool_name: str, args: list[str], cwd: str | None = None) -> bool:
    """运行工具脚本，返回是否成功。"""
    tools_dir = get_tools_dir()
    script = tools_dir / f"{tool_name}.py"
    if not script.exists():
        print(f"  错误: 工具不存在 {script}")
        return False

    cmd = [find_python(), str(script)] + args
    print(f"  执行: {' '.join(cmd)}")
    try:
        result = subprocess.run(cmd, cwd=cwd or str(tools_dir.parent),
                                capture_output=True, text=True, timeout=600)
        if result.stdout:
            for line in result.stdout.strip().split("\n"):
                print(f"    {line}")
        if result.returncode != 0:
            if result.stderr:
                print(f"  错误输出: {result.stderr[:500]}")
            return False
        return True
    except subprocess.TimeoutExpired:
        print("  超时（10分钟）")
        return False
    except Exception as e:
        print(f"  异常: {e}")
        return False


# ── 各阶段实现 ──────────────────────────────────────────────────

def stage_script(state: WorkflowState, args):
    """阶段1：Claude 生成脚本 JSON。此阶段需要用户交互，提示 Claude 编写脚本。"""
    print("\n" + "=" * 60)
    print("  阶段 1/7: 文案生成")
    print("=" * 60)

    script_path = Path(state.project_dir) / "script.json"
    if script_path.exists() and not args.force:
        print(f"  脚本已存在: {script_path}")
        return True

    # 输出提示——脚本由 Claude 在对话中生成
    print(f"  项目目录: {state.project_dir}")
    print(f"  选题: {state.topic}")
    print()
    print("  ┌─────────────────────────────────────────────┐")
    print("  │ 下一步: Claude 需要生成 script.json          │")
    print("  │                                             │")
    print("  │ 请给 Claude 以下提示词:                      │")
    print("  │                                             │")
    print(f"  │ 请为选题「{state.topic}」写一个短视频脚本     │")
    print("  │ 要求:                                       │")
    print("  │   - 5-8个场景，总时长45-90秒                  │")
    print("  │   - 使用 workflow_build.py 兼容的 JSON 格式   │")
    print("  │   - 包含 hook/problem/reveal/cta/outro       │")
    print(f"  │   - 保存到 {script_path}                     │")
    print("  └─────────────────────────────────────────────┘")

    # 创建模板 script.json
    template = {
        "meta": {
            "title": state.topic,
            "topic": state.topic,
            "source": "",
            "target_platforms": ["bilibili", "douyin"],
            "brand": "default",
            "voice": {"provider": "qwen3", "speaker": "Vivian", "language": "Chinese"},
            "total_duration_estimate_s": 60,
        },
        "scenes": [
            {
                "id": "01_hook",
                "type": "hook",
                "narration": "开场白—吸引注意力的核心问题或观点",
                "text_overlays": [
                    {"text": "主标题", "size": 100, "color": "#FFFFFF", "position": "center", "offset_y": -60},
                    {"text": "副标题", "size": 60, "color": "#94A3B8", "position": "center", "offset_y": 60},
                ],
                "duration_seconds": 4.0,
                "background": {"type": "color", "value": "#0F172A"},
            },
            {
                "id": "02_context",
                "type": "info",
                "narration": "背景介绍——数据、事实、关键信息",
                "text_overlays": [
                    {"text": "关键数据", "size": 80, "color": "#FFFFFF", "position": "center", "offset_y": -80},
                    {"text": "详细说明", "size": 50, "color": "#94A3B8", "position": "center", "offset_y": 30},
                ],
                "duration_seconds": 8.0,
                "background": {"type": "color", "value": "#0F172A"},
            },
            {
                "id": "03_cta",
                "type": "cta",
                "narration": "总结——行动号召",
                "text_overlays": [
                    {"text": "关注我", "size": 100, "color": "#FFFFFF", "position": "center", "offset_y": -40},
                    {"text": "获取更多精彩内容", "size": 50, "color": "#FFFFFF", "position": "center", "offset_y": 80},
                ],
                "duration_seconds": 4.0,
                "background": {"type": "color", "value": "#1E40AF"},
            },
        ],
    }
    if not args.dry_run:
        script_path.parent.mkdir(parents=True, exist_ok=True)
        script_path.write_text(
            json.dumps(template, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        print(f"\n  模板已创建: {script_path}（请让 Claude 填充内容）")
        state.meta["script_template"] = str(script_path)

    return True


def _has_tts_keys() -> bool:
    """检查是否有可用的 TTS API 密钥。"""
    from config import get_elevenlabs_api_key, get_qwen3_tts_endpoint_id
    el_key = get_elevenlabs_api_key()
    if el_key and "your" not in el_key.lower():
        return True
    qwen_ep = get_qwen3_tts_endpoint_id()
    if qwen_ep:
        return True
    return False


def stage_voiceover(state: WorkflowState, args):
    """阶段2：生成中文配音。优先用 Qwen3/ElevenLabs，无密钥则用 Edge TTS。"""
    print("\n" + "=" * 60)
    print("  阶段 2/7: 配音生成")
    print("=" * 60)

    script_path = Path(state.project_dir) / "script.json"
    if not script_path.exists():
        print(f"  脚本不存在: {script_path}")
        return False

    with open(script_path, encoding="utf-8") as f:
        script = json.load(f)

    scenes_dir = Path(state.project_dir) / "audio" / "scenes"
    scenes_dir.mkdir(parents=True, exist_ok=True)

    meta = script.get("meta", {})
    voice = meta.get("voice", {})

    # 决定用哪个 TTS 引擎
    if _has_tts_keys():
        # 使用已有的 voiceover.py (Qwen3 / ElevenLabs)
        for scene in script.get("scenes", []):
            narration = scene.get("narration", "")
            if narration:
                txt_path = scenes_dir / f"{scene['id']}.txt"
                txt_path.write_text(narration, encoding="utf-8")

        speaker = voice.get("speaker", args.voice_speaker)
        brand = meta.get("brand", args.brand)
        voiceover_args = [
            "--provider", "qwen3", "--speaker", speaker,
            "--language", "Chinese", "--scene-dir", str(scenes_dir), "--json",
        ]
        if brand and brand != "default":
            voiceover_args.extend(["--brand", brand])
        tool_name = "voiceover"
    else:
        # 使用免费 Edge TTS
        tool_name = "voiceover_edge"
        edge_voice = voice.get("speaker", "zh-CN-XiaoxiaoNeural")
        voiceover_args = [
            "--script-json", str(script_path),
            "--scene-dir", str(scenes_dir),
            "--voice", edge_voice,
            "--json",
        ]

    if args.dry_run:
        print(f"  [dry-run] {tool_name}.py {' '.join(voiceover_args)}")
        return True

    return run_tool(tool_name, voiceover_args)


def stage_video(state: WorkflowState, args):
    """阶段3：视频合成。"""
    print("\n" + "=" * 60)
    print("  阶段 3/7: 视频合成")
    print("=" * 60)

    project_dir = Path(state.project_dir)
    script_path = project_dir / "script.json"
    audio_dir = project_dir / "audio" / "scenes"
    output_path = project_dir / "video_base.mp4"

    build_args = [
        "--script-json", str(script_path),
        "--output", str(output_path),
        "--json",
    ]
    if audio_dir.exists():
        build_args.extend(["--audio-dir", str(audio_dir)])

    if args.dry_run:
        print(f"  [dry-run] workflow_build.py {' '.join(build_args)}")
        return True

    ok = run_tool("workflow_build", build_args)
    if ok:
        state.stages["video"].output_paths["base_video"] = str(output_path)
    return ok


def stage_subtitles(state: WorkflowState, args):
    """阶段4：生成中文字幕并烧录。"""
    print("\n" + "=" * 60)
    print("  阶段 4/7: 字幕生成")
    print("=" * 60)

    project_dir = Path(state.project_dir)
    audio_dir = project_dir / "audio" / "scenes"
    base_video = project_dir / "video_base.mp4"
    subbed_video = project_dir / "video_subbed.mp4"
    srt_path = project_dir / "captions.srt"

    if not audio_dir.exists() or not list(audio_dir.glob("*.mp3")):
        print("  跳过: 没有配音文件")
        return True

    caption_args = [
        "--audio-dir", str(audio_dir),
        "--output-srt", str(srt_path),
        "--json",
    ]
    if base_video.exists():
        caption_args.extend([
            "--input-video", str(base_video),
            "--output-video", str(subbed_video),
        ])

    if args.dry_run:
        print(f"  [dry-run] caption_zh.py {' '.join(caption_args)}")
        return True

    ok = run_tool("caption_zh", caption_args)
    if ok:
        state.stages["subtitles"].output_paths["srt"] = str(srt_path)
        state.stages["subtitles"].output_paths["subbed_video"] = str(subbed_video)
    return ok


def stage_cover(state: WorkflowState, args):
    """阶段5：生成封面图。"""
    print("\n" + "=" * 60)
    print("  阶段 5/7: 封面生成")
    print("=" * 60)

    project_dir = Path(state.project_dir)
    script_path = project_dir / "script.json"

    title = state.topic
    subtitle = None
    if script_path.exists():
        with open(script_path, encoding="utf-8") as f:
            script = json.load(f)
        title = script.get("meta", {}).get("title", state.topic)
        # 用第一个场景的 narration 作为副标题
        scenes = script.get("scenes", [])
        if scenes:
            subtitle = scenes[0].get("narration", "")[:50]

    cover_args = [
        "--title", title,
        "--size", "bilibili",
        "--output", str(project_dir / "cover_bilibili.png"),
        "--json",
    ]
    if subtitle:
        cover_args.extend(["--subtitle", subtitle])

    if args.dry_run:
        print(f"  [dry-run] cover_gen.py {' '.join(cover_args)}")
        return True

    return run_tool("cover_gen", cover_args)


def stage_music(state: WorkflowState, args):
    """阶段6：添加背景音乐（可选）。"""
    print("\n" + "=" * 60)
    print("  阶段 6/7: 背景音乐（可选）")
    print("=" * 60)

    project_dir = Path(state.project_dir)
    music_path = project_dir / "audio" / "music.mp3"

    if not music_path.exists():
        print(f"  跳过: 没有音乐文件 ({music_path})")
        print("  提示: 用 music_gen.py 或 music.py 生成背景音乐")
        return True

    subbed_video = project_dir / "video_subbed.mp4"
    final_video = project_dir / "video_final.mp4"
    input_video = subbed_video if subbed_video.exists() else (project_dir / "video_base.mp4")

    if not input_video.exists():
        print("  跳过: 没有可用的视频文件")
        return True

    addmusic_args = [
        "--music", str(music_path),
        "--music-volume", "0.15",
    ]

    if args.dry_run:
        print(f"  [dry-run] addmusic.py --input {input_video} --output {final_video} {' '.join(addmusic_args)}")
        return True

    return run_tool("addmusic", [
        "--input", str(input_video),
        "--output", str(final_video),
    ] + addmusic_args)


def stage_adapt(state: WorkflowState, args):
    """阶段7：多平台适配。"""
    print("\n" + "=" * 60)
    print("  阶段 7/7: 平台适配")
    print("=" * 60)

    project_dir = Path(state.project_dir)

    # 找到最佳输入视频
    input_video = (project_dir / "video_final.mp4")
    if not input_video.exists():
        input_video = project_dir / "video_subbed.mp4"
    if not input_video.exists():
        input_video = project_dir / "video_base.mp4"
    if not input_video.exists():
        print("  跳过: 没有可用的视频文件")
        return True

    platforms_dir = project_dir / "platforms"

    adapt_args = [
        "--input", str(input_video),
        "--target", "all",
        "--output-dir", str(platforms_dir),
        "--strategy", "center-crop",
        "--json",
    ]

    if args.dry_run:
        print(f"  [dry-run] platform_adapt.py {' '.join(adapt_args)}")
        return True

    return run_tool("platform_adapt", adapt_args)


# ── 编排器 ──────────────────────────────────────────────────────

STAGE_FUNCTIONS = {
    "script": stage_script,
    "voiceover": stage_voiceover,
    "video": stage_video,
    "subtitles": stage_subtitles,
    "cover": stage_cover,
    "music": stage_music,
    "adapt": stage_adapt,
}

STAGE_LABELS = {
    "script": "文案生成",
    "voiceover": "配音生成",
    "video": "视频合成",
    "subtitles": "字幕生成",
    "cover": "封面生成",
    "music": "背景音乐",
    "adapt": "平台适配",
}


def main():
    parser = argparse.ArgumentParser(description="自媒体工作流编排器")
    parser.add_argument("--topic", "-t", default="", help="选题/主题")
    parser.add_argument("--script-json", help="已有脚本 JSON（跳过文案生成阶段）")
    parser.add_argument("--project-dir", "-d", required=True, help="项目目录")
    parser.add_argument("--brand", default="default", help="品牌名")
    parser.add_argument("--voice-speaker", default="Vivian", help="Qwen3 中文说话人")
    parser.add_argument("--skip-stages", default="", help="跳过的阶段（逗号分隔）")
    parser.add_argument("--only-stage", help="仅执行指定阶段")
    parser.add_argument("--force", action="store_true", help="强制重新执行已完成阶段")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--dry-run", action="store_true")

    args = parser.parse_args()

    # 加载或创建状态
    state = load_state(args.project_dir)
    if args.topic:
        state.topic = args.topic

    # 如果提供了已有脚本 JSON，复制到项目目录
    if args.script_json:
        script_src = Path(args.script_json)
        if script_src.exists():
            dest = Path(args.project_dir) / "script.json"
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(script_src.read_text(encoding="utf-8"), encoding="utf-8")
            state.stages["script"].status = "done"
            print(f"脚本已导入: {dest}")

    # 解析跳过和单阶段
    skip_set = set()
    if args.skip_stages:
        skip_set = {s.strip() for s in args.skip_stages.split(",") if s.strip()}

    only_stage = args.only_stage

    if args.dry_run:
        print(f"\n=== 自媒体工作流 (dry-run) ===")
        print(f"选题: {args.topic or '(待定)'}")
        print(f"项目: {args.project_dir}")
        print(f"配音: Qwen3 / {args.voice_speaker}")
        print(f"品牌: {args.brand}")
        print()

    # 执行阶段
    start_time = time.time()
    stages_to_run = [only_stage] if only_stage else [s.value for s in STAGE_ORDER]

    for stage_name in stages_to_run:
        if stage_name in skip_set:
            state.stages[stage_name].status = "skipped"
            print(f"\n  [{STAGE_LABELS.get(stage_name, stage_name)}] 已跳过")
            continue

        stage_status = state.stages[stage_name]
        if stage_status.status == "done" and not args.force:
            print(f"\n  [{STAGE_LABELS.get(stage_name, stage_name)}] 已完成，跳过")
            continue

        stage_fn = STAGE_FUNCTIONS.get(stage_name)
        if not stage_fn:
            continue

        stage_status.status = "in_progress"
        state.current_stage = stage_name
        save_state(state)

        ok = stage_fn(state, args)
        stage_status.status = "done" if ok else "failed"
        stage_status.timestamp = time.strftime("%Y-%m-%dT%H:%M:%S")
        save_state(state)

        if not ok:
            print(f"\n  阶段 [{STAGE_LABELS[stage_name]}] 失败，工作流暂停。")
            print(f"  修复后重新运行以从断点续跑。")
            break

    elapsed = time.time() - start_time
    print(f"\n{'=' * 60}")
    print(f"  工作流完成 ({elapsed:.0f}秒)")

    if args.json:
        print(json.dumps({
            "project_dir": state.project_dir,
            "topic": state.topic,
            "stages": {
                k: {"status": v.status, "output_paths": v.output_paths}
                for k, v in state.stages.items()
            },
            "elapsed_s": elapsed,
        }, ensure_ascii=False, indent=2))

    print(f"  输出目录: {state.project_dir}")
    print(f"  状态文件: {Path(state.project_dir) / 'workflow_state.json'}")


if __name__ == "__main__":
    main()
