import asyncio
import json
import os
import subprocess
import sys

import edge_tts
import requests

PAYLOAD = json.loads(os.environ["PAYLOAD"])
PEXELS_KEY = os.environ["PEXELS_API_KEY"]
WEBHOOK_URL = os.environ["N8N_WEBHOOK_URL"]
WEBHOOK_SECRET = os.environ["WEBHOOK_SECRET"]

VOICE = PAYLOAD.get("voice", "en-IN-NeerjaNeural")
WORK = "work"
os.makedirs(WORK, exist_ok=True)


def run(cmd):
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)


def duration(path):
    out = subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", path]
    )
    return float(out.strip())


async def make_voice(text, path):
    await edge_tts.Communicate(text, VOICE).save(path)


def fetch_clip(query, path):
    r = requests.get(
        "https://api.pexels.com/videos/search",
        headers={"Authorization": PEXELS_KEY},
        params={"query": query, "orientation": "portrait", "per_page": 5},
        timeout=30,
    )
    r.raise_for_status()
    videos = r.json().get("videos", [])
    if not videos:
        r = requests.get(
            "https://api.pexels.com/videos/search",
            headers={"Authorization": PEXELS_KEY},
            params={"query": "nature", "orientation": "portrait", "per_page": 5},
            timeout=30,
        )
        r.raise_for_status()
        videos = r.json()["videos"]
    files = [f for f in videos[0]["video_files"] if f.get("file_type") == "video/mp4"]
    files.sort(key=lambda f: abs((f.get("height") or 0) - 1280))
    url = files[0]["link"]
    with requests.get(url, stream=True, timeout=120) as resp:
        resp.raise_for_status()
        with open(path, "wb") as fh:
            for chunk in resp.iter_content(1 << 20):
                fh.write(chunk)


segments = []
for i, scene in enumerate(PAYLOAD["scenes"]):
    audio = f"{WORK}/a{i}.mp3"
    clip = f"{WORK}/c{i}.mp4"
    seg = f"{WORK}/s{i}.mp4"
    asyncio.run(make_voice(scene["narration"], audio))
    fetch_clip(scene["search_query"], clip)
    dur = duration(audio) + 0.3
    run([
        "ffmpeg", "-y", "-stream_loop", "-1", "-i", clip, "-i", audio,
        "-t", f"{dur:.2f}",
        "-vf", "scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,fps=30,format=yuv420p",
        "-map", "0:v", "-map", "1:a",
        "-c:v", "libx264", "-preset", "veryfast", "-c:a", "aac", "-ar", "44100", "-ac", "2",
        seg,
    ])
    segments.append(seg)

with open(f"{WORK}/list.txt", "w") as fh:
    for s in segments:
        fh.write(f"file '{os.path.basename(s)}'\n")

joined = f"{WORK}/joined.mp4"
run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", f"{WORK}/list.txt", "-c", "copy", joined])

final = "short.mp4"
music = "music/bg.mp3"
if os.path.exists(music):
    run([
        "ffmpeg", "-y", "-i", joined, "-stream_loop", "-1", "-i", music,
        "-filter_complex", "[1:a]volume=0.12[m];[0:a][m]amix=inputs=2:duration=first:dropout_transition=0[a]",
        "-map", "0:v", "-map", "[a]", "-c:v", "copy", "-c:a", "aac", "-shortest", final,
    ])
else:
    os.replace(joined, final)

print("Rendered", final, f"{duration(final):.1f}s")

with open(final, "rb") as fh:
    resp = requests.post(
        WEBHOOK_URL,
        headers={"X-Secret": WEBHOOK_SECRET},
        data={
            "topic": PAYLOAD["topic"],
            "title": PAYLOAD["title"],
            "description": PAYLOAD["description"],
            "tags": ",".join(PAYLOAD.get("tags", [])),
        },
        files={"file": ("short.mp4", fh, "video/mp4")},
        timeout=600,
    )
print("n8n responded", resp.status_code, resp.text[:300])
resp.raise_for_status()
