<div align="center">

<h1>video-dub-pipeline 🎙️</h1>

<p align="center">
  <img src="https://img.shields.io/badge/python-3.14-3776ab?style=for-the-badge" alt="python: 3.14">
  <img src="https://img.shields.io/badge/speech%20and%20translation-any%20OpenAI--compatible%20API-1c2620?style=for-the-badge" alt="speech and translation: any OpenAI-compatible API">
  <img src="https://img.shields.io/badge/GPU-not%20needed-2c7a4b?style=for-the-badge" alt="GPU: not needed">
  <img src="https://img.shields.io/badge/license-MIT-30363d?style=for-the-badge" alt="license: MIT">
</p>

<h3>English | <a href="README.md">繁體中文</a></h3>

Turn foreign-language videos into versions with <b>bilingual subtitles and a Chinese voice-over</b>,<br>
and upload them to YouTube or Bilibili.

<br>

![A finished video, with a line of English and a line of Chinese subtitles burned in at the bottom](docs/images/subtitles.png)

<i>The video, lines and API replies in this picture are for demonstration. The API was a fake server on this machine, and no real speech model was used.</i>

</div>

Speech recognition, translation and speech synthesis all go through an OpenAI-compatible API (`/v1/audio/transcriptions`, `/v1/chat/completions`, `/v1/audio/speech`). No model runs on your machine, and you need no GPU and no Docker. Any service with those endpoints works, whether it is OpenAI, another compatible provider or a gateway you host. Set the base URL, models and API key in `config/.env`.

## Features 🎯

- [x] **Bilingual subtitles** as `.srt` and `.ass`, either as a soft track or burned into the picture
- [x] **Chinese voice-over** that speeds up segments that run too long and never cuts them off
- [x] **Proofread before dubbing**: fix the translation first, then generate the voice
- [x] **Keep the original sound**, under the voice-over or as a separate audio track
- [x] **Resume after a failure**, without calling the API again for steps already done
- [x] **Watch a folder** and process new videos as they arrive
- [x] **Audio-only files** (podcasts, for example) work too
- [x] **Upload to YouTube and Bilibili**, never the same video in the same language twice
- [x] **Glossary**, so that names and terms are translated the same way every time

## How it works 🧭

```mermaid
flowchart TD
    A["videos/input/*.mp4"] -->|"ffmpeg extracts audio"| B["Speech recognition<br>timed segments"]
    B --> C["Translation<br>with the glossary"]
    C --> S["Bilingual subtitles<br>.srt, .ass"]
    C -.->|"--review"| R["Review file<br>edit it, then go on"]
    R -.->|"--use-review"| S
    R -.->|"--use-review"| D
    C --> D["Speech synthesis<br>placed on the subtitle timing"]
    S --> M["ffmpeg builds the video<br>videos/output/"]
    D --> M
    M --> Y["YouTube<br>OAuth"]
    M --> L["Bilibili<br>Cookie"]
    Y --> Q["SQLite<br>upload history, no repeats"]
    L --> Q
```

> The provider has to support all three endpoints (chat, transcriptions and speech), and the TTS voice has to support the target language. If an endpoint isn't available or a model doesn't exist, that step fails right away. Model names depend on the provider. Change the matching variables in `config/.env`.

## Requirements 📦

| You need | What for |
| :-- | :-- |
| Python 3.14 | Running it |
| ffmpeg on PATH | Extracting audio and building the video. Encodes with `libx264` by default. With an NVIDIA card, set `FFMPEG_VIDEO_CODEC=h264_nvenc` to go faster |
| An OpenAI-compatible API and an API key | Speech recognition, translation and speech synthesis |
| YouTube or Bilibili credentials | Only if you want to upload |

## Installation 🚀

```bash
git clone https://github.com/jackychenlu/video-dub-pipeline.git
cd video-dub-pipeline
start.bat        # Windows
./start.sh       # Git Bash / Linux
```

The script creates `.venv`, installs the dependencies and makes `config/.env` from `config/.env.example`. Then fill in `config/.env`:

| Variable | What it is |
|------|------|
| `API_BASE_URL` | Root address of the OpenAI-compatible API, without `/v1`. Default: `https://api.openai.com` |
| `API_KEY` | API key for that service |
| `CHAT_MODEL` | Model used for translation. Default: `gpt-4o-mini` |
| `ASR_MODEL`, `TTS_MODEL`, `TTS_VOICE` | Speech-to-text model, text-to-speech model and voice. Defaults: `whisper-1`, `tts-1`, `alloy` |
| `API_MAX_RETRIES`, `API_RETRY_MAX_WAIT` | How many times to retry after a temporary API failure (408, 429, 5xx, dropped connection or timeout), and the longest wait each time in seconds. Defaults: 3 times, 60 seconds |
| `YOUTUBE_*` | See [docs/YOUTUBE_API_SETUP.md](docs/YOUTUBE_API_SETUP.md) (Chinese) |
| `BILIBILI_COOKIE`, `BILIBILI_CSRF` | See [docs/BILIBILI_API_SETUP.md](docs/BILIBILI_API_SETUP.md) (Chinese) |
| `BILIBILI_COPYRIGHT`, `BILIBILI_SOURCE` | Mark the upload as original (`original`, the default) or reposted (`repost`, which needs a source). See [how to choose](docs/BILIBILI_API_SETUP.md#自製或轉載) (Chinese) |

## Usage 🎮

The paths below are for Windows. On Linux, use `.venv/bin/python` in place of `.venv/Scripts/python`.

```bash
# Process every video in a folder (or give a single file)
.venv/Scripts/python -m src.pipeline --input videos/input --lang zh-TW --upload youtube,bilibili

# Keep the original music and ambient sound under the voice-over (0 to 1)
.venv/Scripts/python -m src.pipeline --input videos/input --background-volume 0.3

# Watch a folder, and process each new video once it has finished copying
.venv/Scripts/python scripts/watch_folder.py --upload youtube,bilibili

# Test one step at a time
.venv/Scripts/python -m src.translation.translator "Hello world"
.venv/Scripts/python -m src.audio.audio_client asr sample.mp3
.venv/Scripts/python -m src.audio.audio_client tts "測試語音合成" --out test.wav
```

Input files are checked first. A file that is damaged, incomplete or silent is marked as failed without calling the API.

Audio-only files (an mp3 or m4a podcast, for example) can be processed too, but you only get the voice-over `.dub.wav` and the `.srt` and `.ass` subtitles. No video is made and nothing is uploaded.
Give such a file directly with `--input`. When you give a folder, or watch one, only files with a video extension are picked up.

After several videos, it lists the result of each one. The exit code is 1 if any video or upload failed, or if the folder had no videos.

Results go to `videos/output/`: `<name>.zh-TW.mp4`, `.srt`, `.ass` and `<name>.dub.wav`. Task progress and upload history are in `data/video_dub.db`.

## Proofreading before the voice-over ✍️

Machine translation makes mistakes. Stop after the translation, fix it, then make the voice-over:

```bash
# 1. Stop after translating. Creates videos/output/<name>.zh-TW.review.srt
.venv/Scripts/python -m src.pipeline --input videos/input/demo.mp4 --review

# 2. Edit the review file in a text or subtitle editor, then dub from it. ASR and translation are not called again
.venv/Scripts/python -m src.pipeline --input videos/input/demo.mp4 --use-review --upload youtube
```

```
12
00:00:41,200 --> 00:00:44,000
# Let's ship it on Friday.
我們星期五上線。
```

- Lines starting with `# ` are the original text. They are there for comparison and for the bilingual subtitles, and are not spoken. Delete them to get subtitles in one language.
- You can change the translation and the times. Delete a whole segment to leave it out of the voice-over.
- If a review file already exists, `--review` won't overwrite it. Delete it first to make a new one.

## Keeping the original sound 🎵

By default the finished video only has the voice-over. To keep the original music and ambient sound:

| What it does | Command line | `config/.env` |
|---|---|---|
| Plays it under the voice-over, and lowers it while someone is speaking | `--background-volume 0.3` | `BACKGROUND_VOLUME=0.3` |
| Saves it as a second audio track that you can switch to in the player | `--keep-original-audio` | `KEEP_ORIGINAL_AUDIO=true` |

The background is the whole original audio track, so you will also hear the original speaker faintly. Neither option applies to audio-only files.

## Resuming after a failure 🔁

If something fails partway, run the same command again. Finished ASR, translation and TTS segments are reused from `data/cache/` (`CACHE_DIR`)
without calling the API. The subtitle files and the final video are made again on your machine. If the input file, target language, model, voice, API address, glossary or prompt has changed,
the steps it affects run again.

Once a video has succeeded, its cache is deleted, so running a finished video again redoes everything. If an upload failed, the cache is kept so that you can upload later.
To drop earlier results and start over, or to clear out videos you won't run again, delete `data/cache/`.

## Keeping the voice in step with the picture ⏱️

A translation often takes longer to say than the original. When a voice segment is longer than `TTS_FIT_THRESHOLD` times the time available (until the next segment starts; default 1.1),
it is generated again at a faster speed, up to `TTS_MAX_SPEED` (default 1.5; set 1.0 to turn this off). Each segment that is sped up costs one more TTS call.
If it still doesn't fit at the top speed, the speech is not cut off, and later gaps absorb the delay. When it's done, the log shows how many segments were sped up and the delay in seconds.
The TTS model has to support the `speed` parameter. If it doesn't, a warning is logged and the normal speed is used.

## Glossary 📖

Edit `config/glossary.yaml`. A larger `priority` comes first, and the prompt takes the first 100 entries. `enabled: false` turns an entry off for now.

```yaml
- source: "RAG"
  target: "RAG"
  lang_pair: en-zh
  context: "檢索增強生成"
  priority: 100
```

## Project layout 📁

```
config/            .env.example, glossary.yaml
prompts/           translation.txt (translation prompt)
src/pipeline.py    Main pipeline
src/audio/         Speech client (ASR, TTS)
src/translation/   Translation client
src/review.py      Reads and writes review files
src/video/         ffmpeg: extracts audio, builds the video
src/upload/        YouTube and Bilibili uploads
src/db/            SQLite: tasks and upload history
scripts/watch_folder.py Folder watcher
tests/             Unit tests (fake HTTP server, no real API needed)
```

## Please note ⚠️

- **Bilibili uploads**: Bilibili has no public upload API for individual developers, so this project calls the website's own endpoints with a cookie that you supply.
  This may break Bilibili's terms of service, and your account could be restricted or banned. Whether to use it, and anything that follows from it, is your own decision and responsibility.
  This project does not encourage breaking any platform's terms. Details are in [docs/BILIBILI_API_SETUP.md](docs/BILIBILI_API_SETUP.md) (Chinese).
- **Copyright**: only process and upload videos you have the right to use. Before you translate, dub or upload someone else's work, make sure you have permission.
- **Credentials**: keep API keys, OAuth tokens and cookies only in `config/.env` and `tokens/` (both in .gitignore), and never commit them.

## FAQ 🤔

### ❓ One step fails as soon as it starts

See which endpoint the message names. The provider has to support all three endpoints, and the model names have to match the provider's.

### ❓ The voice-over is too fast

It speeds up when the translation is longer than the original. Set `TTS_MAX_SPEED` to `1.0` to turn that off, though the voice may then fall behind the picture.

### ❓ Running it again redid everything

The cache is deleted once a video succeeds, so running it again starts from the beginning. It only resumes after a failure or a failed upload.

### ❓ I can still hear the original speaker

That's because the whole original track plays in the background. Lower `BACKGROUND_VOLUME`, or set it to `0`.

## Development 🛠️

```bash
.venv/Scripts/python -m pytest
```

The tests use a fake HTTP server and need no real API. To contribute, see [CONTRIBUTING.md](CONTRIBUTING.md) (Chinese).

## License 📝

MIT License, see [LICENSE](LICENSE).
