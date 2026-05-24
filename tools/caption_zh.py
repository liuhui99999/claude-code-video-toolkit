"""
中文字幕生成工具 — 双后端中文字幕生成。

用法:
    # Google 免费 API（无需下载模型，需外网）
    python tools/caption_zh.py --audio video.mp3 --backend google

    # 本地 Whisper 模型（离线，更准确）
    python tools/caption_zh.py --audio video.mp3 --model medium

    # 使用手动下载的模型文件
    python tools/caption_zh.py --audio video.mp3 --model-path /path/to/model.pt

    # 整个场景目录 + 烧录到视频
    python tools/caption_zh.py --audio-dir audio/scenes --input-video raw.mp4 --output-video subbed.mp4

依赖:
    pip install openai-whisper         # whisper 后端
    pip install SpeechRecognition       # google 后端

离线模型下载（whisper 后端需要）:
    首次运行会自动下载模型到 ~/.cache/whisper/。
    如果网络不通，手动下载 tiny.pt (~72MB) 或 medium.pt (~1.5GB) 放到该目录:
    https://openaipublic.azureedge.net/main/whisper/models/.../medium.pt
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import subprocess
import sys
from pathlib import Path

from config import find_workspace_root

def _find_ffmpeg() -> str | None:
    """查找 ffmpeg 路径。"""
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except ImportError:
        pass
    return "ffmpeg"


def _get_audio_duration_ffmpeg(audio_path: str, ffmpeg: str) -> float | None:
    """通过 ffmpeg 获取音频时长（从 stderr 解析）。"""
    try:
        result = subprocess.run(
            [ffmpeg, "-i", audio_path, "-f", "null", "NUL"],
            capture_output=True, text=True, timeout=15
        )
        import re
        match = re.search(r"Duration: (\d+):(\d+):(\d+)\.(\d+)", result.stderr)
        if match:
            h, m, s, ms = map(int, match.groups())
            return h * 3600 + m * 60 + s + ms / 100.0
    except Exception:
        pass
    return None


# ── 跨平台中文字体候选 ──────────────────────────────────────────────
_CN_FONT_CANDIDATES = {
    "Windows": [
        "C:/Windows/Fonts/msyh.ttc",       # 微软雅黑
        "C:/Windows/Fonts/msyhbd.ttc",     # 微软雅黑 Bold
        "C:/Windows/Fonts/simhei.ttf",     # 黑体
        "C:/Windows/Fonts/simsun.ttc",     # 宋体
    ],
    "Darwin": [
        "/System/Library/Fonts/PingFang.ttc",
        "/System/Library/Fonts/STHeiti Medium.ttc",
        "/System/Library/Fonts/STHeiti Light.ttc",
    ],
    "Linux": [
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/droid/DroidSansFallbackFull.ttf",
    ],
}


def detect_chinese_font(bold: bool = False) -> str:
    """返回系统中可用的中文字体路径。"""
    system = platform.system()
    candidates = _CN_FONT_CANDIDATES.get(system, [])
    for path in candidates:
        if Path(path).exists():
            return path
    return ""


def get_ffmpeg_font_config() -> str | None:
    """返回 ffmpeg subtitle filter 可用的字体名或路径。"""
    font_path = detect_chinese_font()
    if font_path:
        return font_path
    return None


def get_audio_duration(audio_path: str) -> float | None:
    """通过 ffprobe 获取音频时长（秒），失败则用 ffmpeg。"""
    try:
        result = subprocess.run(
            ["ffprobe", "-v", "quiet", "-show_entries", "format=duration",
             "-of", "csv=p=0", audio_path],
            capture_output=True, text=True,
        )
        return float(result.stdout.strip())
    except (subprocess.CalledProcessError, ValueError, FileNotFoundError):
        pass
    # fallback: use ffmpeg
    ffmpeg = _find_ffmpeg()
    if ffmpeg:
        return _get_audio_duration_ffmpeg(audio_path, ffmpeg)
    return None


def load_whisper_model(model_name: str = "medium", model_path: str = ""):
    """延迟加载 whisper 模型。支持指定本地模型路径。"""
    try:
        import whisper

        if model_path and Path(model_path).exists():
            return whisper.load_model(model_path)
        return whisper.load_model(model_name)
    except ImportError:
        print("错误: 需要安装 openai-whisper: pip install openai-whisper")
        sys.exit(1)
    except Exception as e:
        print(f"Whisper 模型加载失败: {e}")
        print("提示: 首次使用需下载模型，请检查网络连接。")
        print("或使用 --backend google 作为后备方案（无需下载模型）。")
        sys.exit(1)


def transcribe_audio(audio_path: str, model, language: str = "zh") -> list[dict]:
    """Whisper 转录音频，返回 [{text, start, end}, ...] 段落列表。"""
    result = model.transcribe(audio_path, language=language, verbose=False)
    segments = []
    for seg in result.get("segments", []):
        segments.append({
            "text": seg["text"].strip(),
            "start": seg["start"],
            "end": seg["end"],
        })
    return segments


def transcribe_google(audio_path: str, language: str = "zh-CN") -> list[dict]:
    """使用 Google Web Speech API 转录音频（免费，无需模型下载）。

    将音频切分为短片段以适配 API 限制。需要 SpeechRecognition。
    """
    try:
        import speech_recognition as sr
    except ImportError:
        print("错误: 需要安装 SpeechRecognition: pip install SpeechRecognition")
        sys.exit(1)

    # 先尝试用 ffmpeg 转 wav 并切分；失败则用 pydub
    segments = _google_with_ffmpeg(audio_path, language, sr)
    if segments is not None:
        return _deduplicate_segments(segments)

    segments = _google_with_wave(audio_path, language, sr)
    if segments is not None:
        return _deduplicate_segments(segments)

    print("错误: 无法处理音频文件，请确保安装了 ffmpeg 或提供 WAV 格式文件")
    return []


def _google_with_ffmpeg(audio_path: str, language: str, sr_module) -> list[dict] | None:
    """使用 ffmpeg 切分音频为短片段，逐段识别。"""
    ffmpeg = _find_ffmpeg()
    if not ffmpeg:
        return None

    # 检查 ffmpeg 可用性
    try:
        subprocess.run([ffmpeg, "-version"], capture_output=True, timeout=5, check=True)
    except Exception:
        return None

    total_seconds = _get_audio_duration_ffmpeg(audio_path, ffmpeg)
    if not total_seconds or total_seconds <= 0:
        return None

    chunk_s = 10.0
    recognizer = sr_module.Recognizer()
    segments = []

    start = 0.0
    while start < total_seconds:
        end = min(start + chunk_s, total_seconds)
        tmp_wav = audio_path + f".seg{int(start)}.wav"

        try:
            subprocess.run([
                ffmpeg, "-y", "-loglevel", "error",
                "-i", audio_path, "-ss", str(start), "-t", str(end - start),
                "-ac", "1", "-ar", "16000", tmp_wav
            ], capture_output=True, timeout=15, check=True)

            with sr_module.AudioFile(tmp_wav) as source:
                audio_data = recognizer.record(source)
            text = recognizer.recognize_google(audio_data, language=language)
            segments.append({
                "text": text.strip(),
                "start": start,
                "end": end,
            })
        except Exception as e:
            # Google API 偶尔无响应或识别不出内容，跳过
            pass
        finally:
            Path(tmp_wav).unlink(missing_ok=True)

        start = end

    return segments


def _google_with_wave(audio_path: str, language: str, sr_module) -> list[dict] | None:
    """单次识别整个音频文件（适用于短音频 WAV 文件）。"""
    recognizer = sr_module.Recognizer()
    try:
        with sr_module.AudioFile(audio_path) as source:
            audio_data = recognizer.record(source)
        text = recognizer.recognize_google(audio_data, language=language)
        return [{"text": text.strip(), "start": 0.0, "end": 1.0}]
    except Exception:
        return None


def transcribe_faster(audio_path: str, model_dir: str, language: str = "zh") -> list[dict]:
    """使用 faster-whisper (CTranslate2) 本地模型转录音频。"""
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        print("错误: 需要安装 faster-whisper: pip install faster-whisper")
        sys.exit(1)

    import cpuinfo
    cpu_name = cpuinfo.get_cpu_info().get("brand_raw", "cpu")
    device = "cpu"

    model = WhisperModel(model_dir, device=device, compute_type="int8")
    segments, _ = model.transcribe(audio_path, language=language)

    results = []
    for seg in segments:
        results.append({
            "text": seg.text.strip(),
            "start": seg.start,
            "end": seg.end,
        })
    return results


def transcribe_hf(audio_path: str, model_dir: str, language: str = "zh") -> list[dict]:
    """使用 HuggingFace transformers 本地模型转录音频。

    支持 ModelScope 下载的 pytorch_model.bin + config.json 格式。
    """
    try:
        import torch
        from transformers import pipeline
    except ImportError:
        print("错误: 需要安装 transformers: pip install transformers torch")
        sys.exit(1)

    # PyTorch 2.6+ 默认 weights_only=True，旧格式模型需要 False
    _orig_load = torch.load
    def _patched_load(*args, **kwargs):
        kwargs["weights_only"] = False
        return _orig_load(*args, **kwargs)
    torch.load = _patched_load

    device = "cuda" if torch.cuda.is_available() else "cpu"
    print(f"  设备: {device}")

    pipe = pipeline(
        "automatic-speech-recognition",
        model=model_dir,
        device=device,
        return_timestamps=True,
    )
    result = pipe(audio_path, return_timestamps=True, generate_kwargs={"language": language})
    segments = []
    for chunk in result.get("chunks", []):
        segments.append({
            "text": chunk["text"].strip(),
            "start": chunk["timestamp"][0],
            "end": chunk["timestamp"][1],
        })
    return segments


def _deduplicate_segments(segments: list[dict]) -> list[dict]:
    """合并相同文本的连续片段。"""
    if not segments:
        return segments
    merged = [segments[0]]
    for seg in segments[1:]:
        if seg["text"] == merged[-1]["text"]:
            merged[-1]["end"] = seg["end"]
        else:
            merged.append(seg)
    return merged


def _format_srt_time(seconds: float) -> str:
    """将秒数转为 SRT 时间格式 HH:MM:SS,mmm。"""
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = int(seconds % 60)
    ms = int((seconds % 1) * 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def segments_to_srt(segments: list[dict]) -> str:
    """将段落列表转为 SRT 格式字符串。"""
    lines = []
    for i, seg in enumerate(segments, 1):
        lines.append(str(i))
        lines.append(f"{_format_srt_time(seg['start'])} --> {_format_srt_time(seg['end'])}")
        lines.append(seg["text"])
        lines.append("")
    return "\n".join(lines)


def combine_scene_transcripts(
    scene_dir: str, model, language: str = "zh", use_google: bool = False
) -> list[dict]:
    """转录场景目录中所有 mp3，按顺序拼接时间偏移。"""
    scene_path = Path(scene_dir)
    mp3_files = sorted(scene_path.glob("*.mp3"))
    if not mp3_files:
        print(f"警告: {scene_dir} 中没有找到 mp3 文件")
        return []

    all_segments = []
    cumulative_offset = 0.0

    for mp3 in mp3_files:
        duration = get_audio_duration(str(mp3)) or 0
        if use_google:
            segs = transcribe_google(str(mp3), language)
        else:
            segs = transcribe_audio(str(mp3), model, language)
        for seg in segs:
            seg["start"] += cumulative_offset
            seg["end"] += cumulative_offset
        all_segments.extend(segs)
        cumulative_offset += duration

    return all_segments


def burn_subtitles(
    video_path: str, srt_path: str, output_path: str,
    font_path: str | None = None,
) -> bool:
    """使用 ffmpeg 将字幕烧录到视频中。"""
    # 构建字体样式——优先用字体名而非文件路径（ffmpeg 兼容性更好）
    style = "FontSize=28,PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,Outline=2,Shadow=1,MarginV=60"
    font_file = font_path or get_ffmpeg_font_config()
    style_name = f"FontName=Microsoft YaHei,{style}"

    # 构建两个尝试方案
    vf_name = f"subtitles={srt_path}:force_style='{style_name}'"

    # 方案2：用字体文件路径
    if font_file:
        escaped = font_file.replace("\\", "/").replace(":", "\\:")
        vf_file = f"subtitles={srt_path}:force_style='FontFile={escaped},{style}'"
    else:
        vf_file = vf_name

    ffmpeg = _find_ffmpeg() or "ffmpeg"

    for vf in [vf_name, vf_file]:
        cmd = [
            ffmpeg, "-y",
            "-i", video_path,
            "-vf", vf,
            "-c:v", "libx264", "-preset", "fast",
            "-c:a", "copy",
            output_path,
        ]
        try:
            subprocess.run(cmd, check=True, capture_output=True, text=True)
            return True
        except subprocess.CalledProcessError:
            continue

    return False


def main():
    parser = argparse.ArgumentParser(description="中文字幕生成工具 (openai-whisper)")
    parser.add_argument("--audio", help="单个音频文件路径")
    parser.add_argument("--audio-dir", help="场景音频目录（按文件名排序拼接）")
    parser.add_argument("--output-srt", default="captions.srt", help="SRT 字幕输出路径")
    parser.add_argument("--input-video", help="要烧录字幕的视频文件")
    parser.add_argument("--output-video", help="烧录字幕后的视频输出路径")
    parser.add_argument("--language", default="zh", help="语音语言代码（默认: zh）")
    parser.add_argument("--model", default="medium", help="Whisper 模型大小 (tiny/base/small/medium/large-v3)")
    parser.add_argument("--model-path", help="本地 openai-whisper .pt 模型文件路径")
    parser.add_argument("--model-dir", help="HuggingFace 格式模型目录（model.bin + config.json）")
    parser.add_argument("--backend", default="faster", choices=["whisper", "google", "hf", "faster"],
                        help="转录后端: whisper(本地模型) 或 google(免费API,无需下载)")
    parser.add_argument("--font", help="烧录使用的字体路径")
    parser.add_argument("--json", action="store_true", help="输出 JSON 格式结果")
    parser.add_argument("--dry-run", action="store_true")

    args = parser.parse_args()

    if not args.audio and not args.audio_dir:
        print("错误: 需要指定 --audio 或 --audio-dir")
        sys.exit(1)

    if args.dry_run:
        print(f"[dry-run] 后端: {args.backend}")
        if args.backend == "whisper":
            print(f"[dry-run] 模型: {args.model}")
        if args.audio:
            print(f"[dry-run] 转录: {args.audio}")
        if args.audio_dir:
            print(f"[dry-run] 转录目录: {args.audio_dir}")
        print(f"[dry-run] 输出 SRT: {args.output_srt}")
        if args.input_video and args.output_video:
            print(f"[dry-run] 烧录: {args.input_video} -> {args.output_video}")
        return

    # 转录
    use_google = args.backend == "google"
    use_hf = args.backend == "hf"
    use_faster = args.backend == "faster"

    # 自动发现模型目录
    model_dir = args.model_dir or args.model_path
    if not model_dir and (use_faster or not use_google):
        # 检查默认位置
        default_whisper = Path.home() / ".cache" / "whisper"
        if (default_whisper / "model.bin").exists() or (default_whisper / "pytorch_model.bin").exists():
            model_dir = str(default_whisper)
            print(f"自动发现模型: {model_dir}")

    if use_faster or model_dir:
        if not model_dir:
            print("错误: 需要 --model-dir 指定模型目录")
            print("提示: 将 whisper 模型放入 C:/Users/hankun/.cache/whisper/ 即可自动发现")
            sys.exit(1)
        if not Path(model_dir).is_dir():
            print(f"错误: 模型目录不存在: {model_dir}")
            sys.exit(1)
        print(f"使用本地模型: {model_dir}")
        transcribe_fn = transcribe_faster if (use_faster or args.model_dir) else transcribe_hf
        if args.audio:
            segments = transcribe_fn(args.audio, model_dir, args.language)
        else:
            # HF 场景目录转录
            scene_path = Path(args.audio_dir)
            mp3_files = sorted(scene_path.glob("*.mp3"))
            all_segments = []
            offset = 0.0
            for mp3 in mp3_files:
                dur = get_audio_duration(str(mp3)) or 0
                segs = transcribe_fn(str(mp3), model_dir, args.language)
                for seg in segs:
                    seg["start"] += offset
                    seg["end"] += offset
                all_segments.extend(segs)
                offset += dur
            segments = all_segments
    elif use_google:
        print("使用 Google Web Speech API 转录（免费，无需模型）")
        if args.audio:
            segments = transcribe_google(args.audio, args.language)
        else:
            segments = combine_scene_transcripts(args.audio_dir, None, args.language, use_google=True)
    else:
        model = load_whisper_model(args.model, args.model_path)
        if args.audio:
            segments = transcribe_audio(args.audio, model, args.language)
        else:
            segments = combine_scene_transcripts(args.audio_dir, model, args.language)

    if not segments:
        print("警告: 未识别到语音内容")
        return

    # 输出 SRT
    srt_content = segments_to_srt(segments)
    Path(args.output_srt).write_text(srt_content, encoding="utf-8")
    print(f"字幕已写入: {args.output_srt} ({len(segments)} 段)")

    if args.json:
        total_duration = segments[-1]["end"] if segments else 0
        result = {
            "srt_path": str(Path(args.output_srt).resolve()),
            "segments_count": len(segments),
            "total_duration_s": total_duration,
            "segments": segments,
        }
        print(json.dumps(result, ensure_ascii=False))

    # 烧录字幕
    if args.input_video and args.output_video:
        font_path = args.font if args.font else None
        ok = burn_subtitles(args.input_video, args.output_srt, args.output_video, font_path)
        if ok:
            print(f"字幕已烧录: {args.output_video}")
        else:
            print(f"字幕烧录失败，但 SRT 可用: {args.output_srt}")


if __name__ == "__main__":
    main()
