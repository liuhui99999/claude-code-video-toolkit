---
description: Localize video speech between languages (e.g., Chinese → English)
---

# Localize Video

Translate video speech and subtitles between languages using AI transcription, translation, and TTS.

This is a **utility command** - it works on any video file without requiring a project structure.

## Pipeline

```
Input Video → Extract Audio → Transcribe (STT) → Translate → TTS (target lang) → Timing Correction → Replace Audio → Output Video
                                                                                         |
                                                                                    (optional) Burn Subtitles
```

## Entry Point

### Step 1: Get Input Video

Ask the user for the input video:

```
/localize - Translate video speech between languages

Enter the path to the video you want to localize:
```

If user provides a path, verify it exists. If not found, list recent MP4 files:
```bash
find . -name "*.mp4" -type f -mtime -7 | head -10
```

### Step 2: Choose Languages

Ask the user for source and target languages:

```
Source language? [zh/en/ja/ko/auto]
Target language? [en/zh/ja/ko]

Default: Chinese → English
```

If user just provides a video path, assume zh→en.

### Step 3: Translation Review

```
How should we handle translation?

1. Auto-translate with Claude and proceed (fastest)
2. Auto-translate, let me review SRT before TTS (recommended)
3. I have my own translated SRT file
```

If option 2: translate to SRT, show to user, pause for edits, then continue.
If option 3: ask for SRT file path, skip translation step.

### Step 4: Choose TTS Provider

```
Which TTS provider for the target language voice?

1. Edge TTS (free, good quality, no API key needed) — recommended
2. Qwen3-TTS (free, self-hosted, requires RunPod/Modal)
3. ElevenLabs (paid, highest quality)
```

Default to Edge TTS. Auto-select appropriate voice for target language.

### Step 5: Output Options

```
Output: {input_stem}_{target_lang}.mp4

Additional options:
- Burn translated subtitles into video? [y/N]
- Keep intermediate files for review? [y/N]
```

### Step 6: Execute

Run the localize tool:

```bash
python tools/localize.py \
  --input "INPUT_PATH" \
  --output "OUTPUT_PATH" \
  --source-lang "SOURCE" \
  --target-lang "TARGET" \
  --stt-backend faster \
  --translate-backend claude \
  --tts-provider edge \
  --sync-mode stretch \
  --json
```

With subtitle burn:
```bash
python tools/localize.py \
  --input "INPUT_PATH" \
  --output "OUTPUT_PATH" \
  --source-lang "SOURCE" \
  --target-lang "TARGET" \
  --burn-subtitles \
  --json
```

For review workflow (step 3 option 2):
```bash
# Step 1: Extract + Transcribe + Translate SRT only
python tools/localize.py --srt intermediate.srt --source-lang SOURCE --target-lang TARGET --output-srt translated.srt

# Show translated SRT to user, let them edit
# Step 2: After approval, continue with --transcript
python tools/localize.py \
  --input "INPUT_PATH" \
  --output "OUTPUT_PATH" \
  --transcript translated.srt \
  --tts-provider edge \
  --json
```

### Step 7: Report Results

Parse the JSON output and report:

```
Localization complete!

Input:  video_cn.mp4 (45.2s, zh)
Output: video_en.mp4 (47.1s, en)
Segments: 15
TTS: Edge TTS (en-US-AriaNeural)
Subtitles: translated.srt

Duration change: +1.9s (due to language length differences)

Keep intermediate files? [y/N]
```

---

## Quick Mode

For experienced users, support direct invocation:

```
/localize my_video.mp4 --target-lang en
/localize my_video.mp4 --target-lang en --burn-subtitles
/localize my_video.mp4 --source-lang en --target-lang zh --tts-provider qwen3
```

---

## Tool Reference

| Option | Description |
|--------|-------------|
| `--input, -i` | Input video file |
| `--output, -o` | Output video file |
| `--srt` | SRT-only mode: translate SRT without video |
| `--output-srt` | SRT-only mode: output translated SRT |
| `--source-lang` | Source language (default: zh) |
| `--target-lang` | Target language (default: en) |
| `--stt-backend` | STT: faster, whisper, google, hf (default: faster) |
| `--translate-backend` | Translation: claude, google, file (default: claude) |
| `--tts-provider` | TTS: edge, qwen3, elevenlabs (default: edge) |
| `--tts-voice` | TTS voice name/ID override |
| `--sync-mode` | Timing sync: stretch, vspeed, none (default: stretch) |
| `--max-stretch` | Max audio stretch ratio (default: 1.5) |
| `--burn-subtitles` | Burn translated subtitles into video |
| `--keep-all` | Keep intermediate files |
| `--dry-run` | Preview without execution |

## Use Cases

- **Content export (出海)**: Localize Chinese content for English-speaking audiences (YouTube, TikTok)
- **Content import**: Localize English content for Chinese platforms (Bilibili, Douyin)
- **Learning**: Generate subtitled videos in target language for language learning
- **Accessibility**: Add translated subtitles to existing videos
- **Batch translation**: Use `--srt` mode to translate subtitle files only

## Language Codes

| Code | Language | Edge TTS Voice | Qwen3 Speaker |
|------|----------|----------------|---------------|
| zh | Chinese | zh-CN-XiaoxiaoNeural | Vivian |
| en | English | en-US-AriaNeural | Ryan |
| ja | Japanese | ja-JP-NanamiNeural | Ono_Anna |
| ko | Korean | ko-KR-SunHiNeural | Sohee |

## Error Handling

| Error | Solution |
|-------|----------|
| `No ANTHROPIC_API_KEY found` | Set `ANTHROPIC_API_KEY` env var for Claude translation |
| `Failed to extract audio` | Check FFmpeg is installed |
| `No speech detected` | Check audio quality, try different STT backend |
| `edge-tts not installed` | `pip install edge-tts` |
| `Translation API error` | Falls back to Google Translate automatically |
| `Subtitle burn failed` | Video outputs without subtitles; SRT file still available |

## Evolution

This command evolves through use. If something's awkward or missing:

**Local improvements:**
1. Say "improve this" → Claude captures in `_internal/BACKLOG.md`
2. Edit `.claude/commands/localize.md` → Update `_internal/CHANGELOG.md`
