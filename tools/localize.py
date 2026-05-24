#!/usr/bin/env python3
"""
Video localization tool — translate video speech and subtitles between languages.

Pipeline:
    1. Extract audio from video (FFmpeg)
    2. Transcribe audio to SRT (Whisper / faster-whisper / Google STT)
    3. Translate SRT (Claude API / Google Translate / file)
    4. Generate TTS in target language (Edge TTS / Qwen3 / ElevenLabs)
    5. Apply timing correction (FFmpeg atempo per segment)
    6. Replace audio track in video (FFmpeg)
    7. Optionally burn translated subtitles

Usage:
    # Chinese → English (default)
    python tools/localize.py -i video_cn.mp4 -o video_en.mp4

    # English → Chinese with subtitle burn
    python tools/localize.py -i video_en.mp4 -o video_cn.mp4 --source-lang en --target-lang zh --burn-subtitles

    # Keep all intermediate files for review
    python tools/localize.py -i video.mp4 -o out.mp4 --keep-all

    # Translate SRT only (no video processing)
    python tools/localize.py --srt input.srt --source-lang zh --target-lang en --output-srt translated.srt

    # Dry run
    python tools/localize.py -i video.mp4 -o out.mp4 --dry-run
"""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from dotenv import load_dotenv

sys.path.insert(0, str(Path(__file__).parent))

# ── helpers ──────────────────────────────────────────────────────────


def get_media_duration(file_path: str) -> float | None:
    """Get media duration using ffprobe."""
    try:
        result = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration",
             "-of", "csv=p=0", file_path],
            capture_output=True, text=True, timeout=15,
        )
        if result.returncode == 0:
            return float(result.stdout.strip())
    except (FileNotFoundError, ValueError, subprocess.TimeoutExpired):
        pass
    return None


def run_ffmpeg(cmd: list[str], description: str = "") -> bool:
    """Run an FFmpeg command, print errors on failure."""
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        label = f" ({description})" if description else ""
        print(f"FFmpeg error{label}: {result.stderr[-500:]}", file=sys.stderr)
        return False
    return True


# ── step 1: audio extraction ─────────────────────────────────────────


def extract_audio(video_path: str, audio_path: str) -> bool:
    """Extract audio from video using FFmpeg."""
    print(f"Extracting audio from {video_path}...", file=sys.stderr)
    return run_ffmpeg([
        "ffmpeg", "-y",
        "-i", video_path,
        "-vn", "-acodec", "libmp3lame", "-q:a", "2",
        audio_path,
    ], "audio extraction")


# ── step 2: transcription ────────────────────────────────────────────


def _format_srt_time(seconds: float) -> str:
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = int(seconds % 60)
    ms = int((seconds % 1) * 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def srt_to_segments(srt_text: str) -> list[dict]:
    """Parse SRT text into list of {text, start, end} segments."""
    segments = []
    pattern = re.compile(
        r'(\d+)\n(\d{2}:\d{2}:\d{2},\d{3}) --> (\d{2}:\d{2}:\d{2},\d{3})\n(.*?)(?=\n\n|\n*$)',
        re.DOTALL,
    )

    def _parse_time(t: str) -> float:
        h, m, s = t.split(":")
        sec, ms = s.split(",")
        return int(h) * 3600 + int(m) * 60 + int(sec) + int(ms) / 1000.0

    for m in pattern.finditer(srt_text.strip() + "\n\n"):
        segments.append({
            "text": m.group(4).replace("\n", " ").strip(),
            "start": _parse_time(m.group(2)),
            "end": _parse_time(m.group(3)),
        })
    return segments


def segments_to_srt(segments: list[dict]) -> str:
    """Convert segments list to SRT string."""
    lines = []
    for i, seg in enumerate(segments, 1):
        lines.append(str(i))
        lines.append(
            f"{_format_srt_time(seg['start'])} --> {_format_srt_time(seg['end'])}"
        )
        lines.append(seg["text"])
        lines.append("")
    return "\n".join(lines)


def transcribe_audio(
    audio_path: str,
    backend: str = "faster",
    model_dir: str | None = None,
    language: str = "zh",
) -> list[dict]:
    """Transcribe audio to segments. Supports: faster, whisper, google, hf."""
    print(f"Transcribing ({backend}, lang={language})...", file=sys.stderr)

    if backend == "google":
        return _transcribe_google(audio_path, language)

    if backend == "hf":
        return _transcribe_hf(audio_path, model_dir, language)

    if backend == "whisper":
        return _transcribe_whisper(audio_path, model_dir or "medium", language)

    # default: faster-whisper
    return _transcribe_faster(audio_path, model_dir, language)


def _transcribe_faster(audio_path: str, model_dir: str | None, language: str) -> list[dict]:
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        print("Error: faster-whisper not installed. pip install faster-whisper", file=sys.stderr)
        sys.exit(1)

    if not model_dir:
        model_dir = str(Path.home() / ".cache" / "whisper")
    model = WhisperModel(model_dir, device="cpu", compute_type="int8")
    segs, _ = model.transcribe(audio_path, language=language)
    return [{"text": s.text.strip(), "start": s.start, "end": s.end} for s in segs]


def _transcribe_whisper(audio_path: str, model_name: str, language: str) -> list[dict]:
    try:
        import whisper
    except ImportError:
        print("Error: openai-whisper not installed. pip install openai-whisper", file=sys.stderr)
        sys.exit(1)

    model = whisper.load_model(model_name)
    result = model.transcribe(audio_path, language=language, verbose=False)
    return [
        {"text": s["text"].strip(), "start": s["start"], "end": s["end"]}
        for s in result.get("segments", [])
    ]


def _transcribe_google(audio_path: str, language: str) -> list[dict]:
    try:
        import speech_recognition as sr
    except ImportError:
        print("Error: SpeechRecognition not installed. pip install SpeechRecognition", file=sys.stderr)
        sys.exit(1)

    total = get_media_duration(audio_path)
    if not total:
        print("Error: cannot determine audio duration", file=sys.stderr)
        return []

    segs = []
    recognizer = sr.Recognizer()
    start = 0.0
    chunk_s = 8.0

    while start < total:
        end = min(start + chunk_s, total)
        tmp = audio_path + f".seg{int(start)}.wav"
        try:
            subprocess.run([
                "ffmpeg", "-y", "-loglevel", "error",
                "-i", audio_path, "-ss", str(start), "-t", str(end - start),
                "-ac", "1", "-ar", "16000", tmp,
            ], capture_output=True, timeout=15, check=True)

            with sr.AudioFile(tmp) as source:
                audio_data = recognizer.record(source)
            text = recognizer.recognize_google(audio_data, language=language)
            if text.strip():
                segs.append({"text": text.strip(), "start": start, "end": end})
        except Exception:
            pass
        finally:
            Path(tmp).unlink(missing_ok=True)
        start = end

    return segs


def _transcribe_hf(audio_path: str, model_dir: str | None, language: str) -> list[dict]:
    try:
        import torch
        from transformers import pipeline
    except ImportError:
        print("Error: transformers/torch not installed.", file=sys.stderr)
        sys.exit(1)

    device = "cuda" if torch.cuda.is_available() else "cpu"
    pipe = pipeline(
        "automatic-speech-recognition", model=model_dir,
        device=device, return_timestamps=True,
    )
    result = pipe(audio_path, return_timestamps=True, generate_kwargs={"language": language})
    return [
        {"text": c["text"].strip(), "start": c["timestamp"][0], "end": c["timestamp"][1]}
        for c in result.get("chunks", [])
    ]


# ── step 3: translation ──────────────────────────────────────────────


def translate_segments(
    segments: list[dict],
    source_lang: str,
    target_lang: str,
    backend: str = "claude",
    api_key: str | None = None,
) -> list[dict]:
    """Translate segments while preserving timestamps."""
    print(f"Translating ({source_lang} → {target_lang}, {backend})...", file=sys.stderr)

    if backend == "file":
        return _translate_file(segments)

    if backend == "google":
        return _translate_google(segments, source_lang, target_lang)

    return _translate_claude(segments, source_lang, target_lang, api_key)


LANG_NAMES = {
    "zh": "Chinese", "en": "English", "ja": "Japanese",
    "ko": "Korean", "es": "Spanish", "fr": "French",
    "de": "German", "pt": "Portuguese", "ru": "Russian",
    "ar": "Arabic", "hi": "Hindi", "th": "Thai", "vi": "Vietnamese",
}


def _translate_claude(
    segments: list[dict],
    source_lang: str,
    target_lang: str,
    api_key: str | None,
) -> list[dict]:
    """Batch translate via Claude API."""
    if not api_key:
        api_key = os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN")
    if not api_key:
        print("Error: No ANTHROPIC_API_KEY found for translation.", file=sys.stderr)
        print("  Set ANTHROPIC_API_KEY or ANTHROPIC_AUTH_TOKEN environment variable.", file=sys.stderr)
        sys.exit(1)

    base_url = os.environ.get("ANTHROPIC_BASE_URL", "https://api.anthropic.com")
    src_name = LANG_NAMES.get(source_lang, source_lang)
    tgt_name = LANG_NAMES.get(target_lang, target_lang)

    import urllib.request
    import urllib.error

    batch_size = 25
    translated = []

    for batch_idx in range(0, len(segments), batch_size):
        batch = segments[batch_idx:batch_idx + batch_size]
        srt_batch = segments_to_srt(batch)

        prompt = (
            f"Translate the following {src_name} subtitles to {tgt_name}.\n"
            f"Preserve the numbering and timestamps EXACTLY. Only translate the text content.\n"
            f"Keep translations concise to fit the original timing.\n"
            f"Return ONLY the translated SRT content, nothing else.\n\n{srt_batch}"
        )

        body = json.dumps({
            "model": os.environ.get("ANTHROPIC_MODEL", "claude-sonnet-4-20250514"),
            "max_tokens": 4096,
            "messages": [{"role": "user", "content": prompt}],
        })

        req = urllib.request.Request(
            f"{base_url}/v1/messages",
            data=body.encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "x-api-key": api_key,
                "anthropic-version": "2023-06-01",
            },
        )

        try:
            resp = urllib.request.urlopen(req, timeout=120)
            data = json.loads(resp.read().decode("utf-8"))
            translated_srt = data["content"][0]["text"]
        except Exception as e:
            print(f"Translation API error: {e}", file=sys.stderr)
            # Fall back to Google Translate for this batch
            print("Falling back to Google Translate for this batch...", file=sys.stderr)
            fallback = _translate_google(batch, source_lang, target_lang)
            translated.extend(fallback)
            continue

        # Parse translated SRT back into segments
        batch_translated = srt_to_segments(translated_srt)

        if len(batch_translated) != len(batch):
            print(
                f"Warning: segment count mismatch ({len(batch_translated)} vs {len(batch)}), "
                f"using original timestamps",
                file=sys.stderr,
            )
            # Map back using original segments
            for i, orig in enumerate(batch):
                t = batch_translated[i]["text"] if i < len(batch_translated) else orig["text"]
                translated.append({"text": t, "start": orig["start"], "end": orig["end"]})
        else:
            for orig, trans in zip(batch, batch_translated):
                translated.append({
                    "text": trans["text"],
                    "start": orig["start"],
                    "end": orig["end"],
                })

    return translated


def _translate_google(
    segments: list[dict],
    source_lang: str,
    target_lang: str,
) -> list[dict]:
    """Translate segments using free Google Translate API."""
    try:
        from deep_translator import GoogleTranslator
    except ImportError:
        print("Error: deep-translator not installed. pip install deep-translator", file=sys.stderr)
        print("Or use --translate-backend claude or --translate-backend file", file=sys.stderr)
        sys.exit(1)

    translator = GoogleTranslator(source=source_lang, target=target_lang)
    translated = []
    for i, seg in enumerate(segments):
        try:
            text = translator.translate(seg["text"])
            translated.append({"text": text, "start": seg["start"], "end": seg["end"]})
        except Exception as e:
            print(f"Google translate error at segment {i+1}: {e}", file=sys.stderr)
            translated.append(seg)  # Keep original
        if i % 20 == 0 and i > 0:
            time.sleep(0.5)  # Rate limit avoidance
    return translated


def _translate_file(segments: list[dict]) -> list[dict]:
    """Export SRT, wait for manual translation, re-import."""
    tmp_srt = Path(tempfile.gettempdir()) / "localize_pending_translation.srt"
    tmp_srt.write_text(segments_to_srt(segments), encoding="utf-8")

    print(f"\n{'='*60}", file=sys.stderr)
    print(f"SRT exported to: {tmp_srt}", file=sys.stderr)
    print(f"Please translate the text content and save to the same file.", file=sys.stderr)
    print(f"Press Enter when done...", file=sys.stderr)
    print(f"{'='*60}\n", file=sys.stderr)

    input()
    if tmp_srt.exists():
        translated = srt_to_segments(tmp_srt.read_text(encoding="utf-8"))
        tmp_srt.unlink()
        return translated
    return segments


# ── step 4: TTS generation ───────────────────────────────────────────


TTS_DEFAULTS = {
    "edge": {
        "en": "en-US-AriaNeural",
        "zh": "zh-CN-XiaoxiaoNeural",
        "ja": "ja-JP-NanamiNeural",
        "ko": "ko-KR-SunHiNeural",
    },
    "qwen3": {
        "en": "Ryan",
        "zh": "Vivian",
        "ja": "Ono_Anna",
        "ko": "Sohee",
    },
}


def generate_tts_segments(
    segments: list[dict],
    output_dir: Path,
    provider: str = "edge",
    voice: str | None = None,
    target_lang: str = "en",
) -> list[dict]:
    """Generate TTS audio for each segment. Returns [{segment, audio_path, duration}, ...]."""
    provider = provider.lower()
    if voice is None:
        voice = TTS_DEFAULTS.get(provider, {}).get(target_lang, "")

    print(f"Generating TTS ({provider}, voice={voice}, {len(segments)} segments)...", file=sys.stderr)

    if provider == "edge":
        return _tts_edge(segments, output_dir, voice)
    elif provider == "qwen3":
        return _tts_qwen3(segments, output_dir, voice, target_lang)
    elif provider == "elevenlabs":
        return _tts_elevenlabs(segments, output_dir, voice)
    else:
        print(f"Unknown TTS provider: {provider}", file=sys.stderr)
        sys.exit(1)


def _tts_edge(segments: list[dict], output_dir: Path, voice: str) -> list[dict]:
    """Generate TTS using Microsoft Edge TTS (free)."""
    try:
        import edge_tts
    except ImportError:
        print("Error: edge-tts not installed. pip install edge-tts", file=sys.stderr)
        sys.exit(1)

    import asyncio

    async def _gen():
        results = []
        for i, seg in enumerate(segments):
            mp3_path = output_dir / f"seg_{i:04d}.mp3"
            text = seg["text"]
            if not text.strip():
                results.append({
                    "segment_index": i, "audio_path": str(mp3_path),
                    "duration": 0.0, "success": False, "error": "empty text",
                })
                continue

            communicate = edge_tts.Communicate(text, voice)
            await communicate.save(str(mp3_path))

            dur = get_media_duration(str(mp3_path)) or 0
            results.append({
                "segment_index": i, "audio_path": str(mp3_path),
                "duration": dur, "success": True,
            })
        return results

    try:
        loop = asyncio.get_event_loop()
        if loop.is_running():
            import nest_asyncio
            nest_asyncio.apply()
            return loop.run_until_complete(_gen())
        return loop.run_until_complete(_gen())
    except RuntimeError:
        return asyncio.run(_gen())


def _tts_qwen3(segments: list[dict], output_dir: Path, speaker: str, language: str) -> list[dict]:
    """Generate TTS using Qwen3-TTS cloud GPU."""
    from qwen3_tts import generate_audio

    results = []
    for i, seg in enumerate(segments):
        mp3_path = output_dir / f"seg_{i:04d}.mp3"
        text = seg["text"]
        if not text.strip():
            results.append({
                "segment_index": i, "audio_path": str(mp3_path),
                "duration": 0.0, "success": False, "error": "empty text",
            })
            continue

        r = generate_audio(
            text=text, output_path=str(mp3_path),
            speaker=speaker, language=language,
            verbose=False,
        )
        dur = get_media_duration(str(mp3_path)) if r.get("success") else 0
        results.append({
            "segment_index": i, "audio_path": str(mp3_path),
            "duration": dur, "success": r.get("success", False),
            "error": r.get("error") if not r.get("success") else None,
        })
    return results


def _tts_elevenlabs(segments: list[dict], output_dir: Path, voice_id: str) -> list[dict]:
    """Generate TTS using ElevenLabs."""
    api_key = os.environ.get("ELEVENLABS_API_KEY")
    if not api_key:
        print("Error: ELEVENLABS_API_KEY not set.", file=sys.stderr)
        sys.exit(1)

    from elevenlabs import VoiceSettings, save
    from elevenlabs.client import ElevenLabs

    client = ElevenLabs(api_key=api_key)
    results = []

    for i, seg in enumerate(segments):
        mp3_path = output_dir / f"seg_{i:04d}.mp3"
        text = seg["text"]
        if not text.strip():
            results.append({
                "segment_index": i, "audio_path": str(mp3_path),
                "duration": 0.0, "success": False, "error": "empty text",
            })
            continue

        try:
            audio = client.text_to_speech.convert(
                text=text, voice_id=voice_id,
                model_id="eleven_multilingual_v2",
                voice_settings=VoiceSettings(stability=0.5, similarity_boost=0.75),
            )
            save(audio, str(mp3_path))
            dur = get_media_duration(str(mp3_path)) or 0
            results.append({
                "segment_index": i, "audio_path": str(mp3_path),
                "duration": dur, "success": True,
            })
        except Exception as e:
            results.append({
                "segment_index": i, "audio_path": str(mp3_path),
                "duration": 0.0, "success": False, "error": str(e),
            })
    return results


# ── step 5: timing correction ────────────────────────────────────────


def apply_timing_correction(
    segments: list[dict],
    tts_results: list[dict],
    output_dir: Path,
    sync_mode: str = "stretch",
    max_stretch: float = 1.5,
) -> list[str]:
    """Apply timing correction to TTS segments. Returns list of corrected audio paths."""
    print(f"Applying timing correction (mode={sync_mode}, max_stretch={max_stretch})...", file=sys.stderr)

    corrected_paths = []

    for seg, tts in zip(segments, tts_results):
        orig_dur = seg["end"] - seg["start"]
        tts_dur = tts.get("duration", 0)
        src_path = tts.get("audio_path", "")
        out_path = str(Path(src_path).with_name(f"{Path(src_path).stem}_adj.mp3"))

        if not src_path or not Path(src_path).exists():
            corrected_paths.append(src_path)
            continue

        if orig_dur <= 0.01 or tts_dur <= 0.01:
            shutil.copy(src_path, out_path)
            corrected_paths.append(out_path)
            continue

        if sync_mode == "none":
            corrected_paths.append(src_path)
            continue

        if sync_mode == "stretch":
            ratio = orig_dur / tts_dur
            ratio = max(1.0 / max_stretch, min(max_stretch, ratio))

            if abs(ratio - 1.0) < 0.03:
                # Near 1:1, just copy
                shutil.copy(src_path, out_path)
            else:
                # Use FFmpeg atempo (supports 0.5–2.0 per filter, chain for extremes)
                run_ffmpeg([
                    "ffmpeg", "-y", "-i", src_path,
                    "-filter:a", f"atempo={ratio:.4f}",
                    out_path,
                ], f"atempo {ratio:.2f}")

            corrected_paths.append(out_path)

        elif sync_mode == "vspeed":
            # vspeed mode: keep original TTS, adjust video speed later
            corrected_paths.append(src_path)

    return corrected_paths


def concat_audio_segments(corrected_paths: list[str], output_path: str) -> bool:
    """Concatenate corrected audio segments into one audio file."""
    print(f"Concatenating {len(corrected_paths)} audio segments...", file=sys.stderr)

    # Filter out non-existent paths
    valid = [p for p in corrected_paths if p and Path(p).exists()]
    if not valid:
        print("Error: No valid audio segments to concatenate", file=sys.stderr)
        return False

    if len(valid) == 1:
        shutil.copy(valid[0], output_path)
        return True

    # Build concat list
    concat_list = output_path + ".concat.txt"
    with open(concat_list, "w") as f:
        for p in valid:
            escaped = p.replace("'", "'\\''")
            f.write(f"file '{escaped}'\n")

    ok = run_ffmpeg([
        "ffmpeg", "-y", "-f", "concat", "-safe", "0",
        "-i", concat_list, "-c", "copy", output_path,
    ], "audio concat")

    Path(concat_list).unlink(missing_ok=True)
    return ok


# ── step 6: audio replacement ────────────────────────────────────────


def replace_audio(video_path: str, audio_path: str, output_path: str) -> bool:
    """Replace audio track in video using FFmpeg."""
    print(f"Replacing audio in video...", file=sys.stderr)
    return run_ffmpeg([
        "ffmpeg", "-y",
        "-i", video_path, "-i", audio_path,
        "-c:v", "copy", "-map", "0:v:0", "-map", "1:a:0",
        "-shortest",
        output_path,
    ], "audio replacement")


# ── step 7: subtitle burning ─────────────────────────────────────────


def burn_subtitles(video_path: str, srt_path: str, output_path: str) -> bool:
    """Burn subtitles into video using FFmpeg."""
    print(f"Burning subtitles into video...", file=sys.stderr)

    # Try with Microsoft YaHei font name first (for Chinese), then Arial (for English)
    vf_chinese = (
        f"subtitles={srt_path}:"
        f"force_style='FontName=Microsoft YaHei,FontSize=24,"
        f"PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,Outline=2,Shadow=1,MarginV=60'"
    )
    vf_english = (
        f"subtitles={srt_path}:"
        f"force_style='FontName=Arial,FontSize=24,"
        f"PrimaryColour=&H00FFFFFF,OutlineColour=&H00000000,Outline=2,MarginV=60'"
    )

    cmd = [
        "ffmpeg", "-y", "-i", video_path,
        "-c:v", "libx264", "-preset", "fast", "-c:a", "copy",
    ]

    # Try variants
    for vf in [vf_chinese, vf_english]:
        test_cmd = cmd + ["-vf", vf, output_path]
        try:
            result = subprocess.run(test_cmd, capture_output=True, text=True)
            if result.returncode == 0:
                return True
        except Exception:
            continue

    print("Warning: Subtitle burn failed, video without subtitles.", file=sys.stderr)
    return False


# ── main ──────────────────────────────────────────────────────────────


def parse_args():
    p = argparse.ArgumentParser(
        description="Video localization tool — translate speech between languages",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python tools/localize.py -i video_cn.mp4 -o video_en.mp4
  python tools/localize.py -i video_en.mp4 -o video_cn.mp4 --source-lang en --target-lang zh --burn-subtitles
  python tools/localize.py -i video.mp4 -o out.mp4 --keep-all
  python tools/localize.py --srt input.srt --target-lang en --output-srt translated.srt
        """,
    )
    p.add_argument("--input", "-i", help="Input video file")
    p.add_argument("--output", "-o", help="Output video file (or SRT file in SRT-only mode)")
    p.add_argument("--srt", help="SRT-only mode: input SRT file to translate")
    p.add_argument("--output-srt", help="SRT-only mode: output translated SRT file")
    p.add_argument("--source-lang", default="zh", help="Source language code (default: zh)")
    p.add_argument("--target-lang", default="en", help="Target language code (default: en)")
    p.add_argument("--stt-backend", default="faster",
                   choices=["faster", "whisper", "google", "hf"],
                   help="STT backend (default: faster)")
    p.add_argument("--model-dir", help="Whisper model directory or model name")
    p.add_argument("--tts-provider", default="edge",
                   choices=["edge", "qwen3", "elevenlabs"],
                   help="TTS provider (default: edge)")
    p.add_argument("--tts-voice", help="TTS voice name/ID")
    p.add_argument("--tts-speed", type=float, default=1.0, help="TTS speed multiplier")
    p.add_argument("--translate-backend", default="claude",
                   choices=["claude", "google", "file"],
                   help="Translation backend (default: claude)")
    p.add_argument("--sync-mode", default="stretch",
                   choices=["stretch", "vspeed", "none"],
                   help="Timing sync mode (default: stretch)")
    p.add_argument("--max-stretch", type=float, default=1.5,
                   help="Max audio stretch ratio (default: 1.5)")
    p.add_argument("--burn-subtitles", action="store_true",
                   help="Burn translated subtitles into video")
    p.add_argument("--keep-all", action="store_true",
                   help="Keep all intermediate files")
    p.add_argument("--json", action="store_true", help="Output as JSON")
    p.add_argument("--dry-run", action="store_true", help="Preview without execution")
    return p.parse_args()


def main():
    load_dotenv()
    args = parse_args()

    # Validate
    if args.srt:
        if not args.output_srt:
            print("Error: --output-srt required with --srt", file=sys.stderr)
            sys.exit(1)
    else:
        if not args.input or not args.output:
            print("Error: --input and --output required (or use --srt mode)", file=sys.stderr)
            sys.exit(1)

    verbose = not args.json

    # ── SRT-only mode ─────────────────────────────────────────────
    if args.srt:
        if args.dry_run:
            print(f"[dry-run] Translate: {args.srt} ({args.source_lang}→{args.target_lang})")
            print(f"[dry-run] Backend: {args.translate_backend}")
            return

        srt_text = Path(args.srt).read_text(encoding="utf-8")
        segments = srt_to_segments(srt_text)
        if not segments:
            print("Error: No segments found in SRT", file=sys.stderr)
            sys.exit(1)

        translated = translate_segments(
            segments, args.source_lang, args.target_lang,
            backend=args.translate_backend,
        )
        Path(args.output_srt).write_text(segments_to_srt(translated), encoding="utf-8")
        print(f"Translated SRT saved: {args.output_srt} ({len(translated)} segments)", file=sys.stderr)
        return

    # ── Full video pipeline ──────────────────────────────────────
    if not Path(args.input).exists():
        print(f"Error: Input file not found: {args.input}", file=sys.stderr)
        sys.exit(1)

    input_duration = get_media_duration(args.input)

    if args.dry_run:
        result = {
            "dry_run": True, "input": args.input, "output": args.output,
            "source_lang": args.source_lang, "target_lang": args.target_lang,
            "stt_backend": args.stt_backend,
            "translate_backend": args.translate_backend,
            "tts_provider": args.tts_provider,
            "sync_mode": args.sync_mode,
            "burn_subtitles": args.burn_subtitles,
            "input_duration": input_duration,
        }
        if args.json:
            print(json.dumps(result, indent=2))
        else:
            print(f"Would localize: {args.input} ({args.source_lang}→{args.target_lang})")
            print(f"  STT: {args.stt_backend} | Translate: {args.translate_backend}")
            print(f"  TTS: {args.tts_provider} | Sync: {args.sync_mode}")
            print(f"  Burn subtitles: {args.burn_subtitles}")
            if input_duration:
                print(f"  Duration: {input_duration:.1f}s")
        return

    # Work directory for intermediates
    work_dir = Path(args.output).parent / f"_localize_{Path(args.output).stem}"
    work_dir.mkdir(parents=True, exist_ok=True)

    try:
        # Step 1: Extract audio
        extracted_audio = work_dir / "extracted.mp3"
        if not extract_audio(args.input, str(extracted_audio)):
            print("Error: Audio extraction failed", file=sys.stderr)
            sys.exit(1)

        # Step 2: Transcribe
        segments = transcribe_audio(
            str(extracted_audio),
            backend=args.stt_backend,
            model_dir=args.model_dir,
            language=args.source_lang,
        )
        if not segments:
            print("Error: No speech detected", file=sys.stderr)
            sys.exit(1)

        original_srt = segments_to_srt(segments)
        srt_path = work_dir / "original.srt"
        srt_path.write_text(original_srt, encoding="utf-8")
        if verbose:
            print(f"Transcription: {len(segments)} segments → {srt_path}", file=sys.stderr)

        # Step 3: Translate
        translated_segments = translate_segments(
            segments, args.source_lang, args.target_lang,
            backend=args.translate_backend,
        )
        translated_srt = segments_to_srt(translated_segments)
        translated_srt_path = work_dir / "translated.srt"
        translated_srt_path.write_text(translated_srt, encoding="utf-8")
        if verbose:
            print(f"Translation: {len(translated_segments)} segments → {translated_srt_path}", file=sys.stderr)

        # Step 4: Generate TTS
        tts_dir = work_dir / "tts_segments"
        tts_dir.mkdir(exist_ok=True)
        tts_results = generate_tts_segments(
            translated_segments, tts_dir,
            provider=args.tts_provider,
            voice=args.tts_voice,
            target_lang=args.target_lang,
        )

        # Step 5: Timing correction
        corrected_paths = apply_timing_correction(
            translated_segments, tts_results, tts_dir,
            sync_mode=args.sync_mode,
            max_stretch=args.max_stretch,
        )

        # Step 6: Concat corrected segments
        final_audio = work_dir / "final_audio.mp3"
        if not concat_audio_segments(corrected_paths, str(final_audio)):
            print("Error: Audio concatenation failed", file=sys.stderr)
            sys.exit(1)

        # Step 7: Replace audio
        output_no_subs = work_dir / "output_no_subs.mp4"
        if not replace_audio(args.input, str(final_audio), str(output_no_subs)):
            print("Error: Audio replacement failed", file=sys.stderr)
            sys.exit(1)

        # Step 8: Optionally burn subtitles
        if args.burn_subtitles:
            if not burn_subtitles(str(output_no_subs), str(translated_srt_path), args.output):
                # Fallback: copy without subs
                shutil.copy(str(output_no_subs), args.output)
                print(f"Output (without subtitles): {args.output}", file=sys.stderr)
            else:
                print(f"Output (with subtitles): {args.output}", file=sys.stderr)
        else:
            shutil.copy(str(output_no_subs), args.output)

        output_duration = get_media_duration(args.output)

        result = {
            "success": True,
            "input": args.input,
            "output": args.output,
            "source_lang": args.source_lang,
            "target_lang": args.target_lang,
            "segments": len(segments),
            "tts_provider": args.tts_provider,
        }
        if input_duration:
            result["input_duration"] = round(input_duration, 2)
        if output_duration:
            result["output_duration"] = round(output_duration, 2)

        if args.json:
            print(json.dumps(result, indent=2))
        else:
            print(f"\nLocalization complete: {args.output}", file=sys.stderr)
            print(f"  Segments: {len(segments)}", file=sys.stderr)
            if input_duration and output_duration:
                print(f"  Duration: {input_duration:.1f}s → {output_duration:.1f}s", file=sys.stderr)

    finally:
        if not args.keep_all:
            shutil.rmtree(work_dir, ignore_errors=True)
        else:
            print(f"Intermediate files kept at: {work_dir}", file=sys.stderr)


if __name__ == "__main__":
    main()
