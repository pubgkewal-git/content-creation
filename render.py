import asyncio
import json
import os
import random
import subprocess
import textwrap

import edge_tts
import requests

PAYLOAD = json.loads(os.environ["PAYLOAD"])
WEBHOOK_URL = os.environ["N8N_WEBHOOK_URL"]
WEBHOOK_SECRET = os.environ["WEBHOOK_SECRET"]

VOICE = PAYLOAD.get("voice", "en-IN-NeerjaNeural")
FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
WORK = "work"
os.makedirs(WORK, exist_ok=True)

# (color 0, color 1) pairs for animated gradient backgrounds
PALETTES = [
    ("0x1a2a6c", "0xb21f1f"),
    ("0x0f2027", "0x2c5364"),
    ("0x42275a", "0x734b6d"),
    ("0x134e5e", "0x71b280"),
    ("0x373b44", "0x4286f4"),
    ("0x8e2de2", "0x4a00e0"),
]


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


def make_segment(i, text, audio, seg):
    dur = duration(audio) + 0.3
    c0, c1 = PALETTES[i % len(PALETTES)]
    caption = "\n".join(textwrap.wrap(text, 26))
    textfile = f"{WORK}/t{i}.txt"
    with open(textfile, "w", encoding="utf-8") as fh:
        fh.write(caption)

    drawtext = (
        f"drawtext=fontfile={FONT}:textfile={textfile}:fontcolor=white:fontsize=60:"
        "line_spacing=18:x=(w-text_w)/2:y=(h-text_h)/2:"
        "box=1:boxcolor=black@0.35:boxborderw=30,"
        "format=yuv420p"
    )
    sources = [
        f"gradients=s=1080x1920:c0={c0}:c1={c1}:x0=0:y0=0:x1=1080:y1=1920:speed=0.02:d={dur:.2f}:r=30",
        f"color=c={c0}:s=1080x1920:d={dur:.2f}:r=30",  # fallback
    ]
    last_err = None
    for src in sources:
        try:
            run([
                "ffmpeg", "-y", "-f", "lavfi", "-i", src, "-i", audio,
                "-vf", drawtext, "-t", f"{dur:.2f}",
                "-map", "0:v", "-map", "1:a",
                "-c:v", "libx264", "-preset", "veryfast",
                "-c:a", "aac", "-ar", "44100", "-ac", "2", seg,
            ])
            return
        except subprocess.CalledProcessError as e:
            last_err = e
    raise last_err


random.seed(PAYLOAD.get("topic", ""))
segments = []
for i, scene in enumerate(PAYLOAD["scenes"]):
    audio = f"{WORK}/a{i}.mp3"
    seg = f"{WORK}/s{i}.mp4"
    asyncio.run(make_voice(scene["narration"], audio))
    make_segment(i, scene["narration"], audio, seg)
    segments.append(seg)

with open(f"{WORK}/list.txt", "w") as fh:
    for s in segments:
        fh.write(f"file '{os.path.basename(s)}'\n")

joined = f"{WORK}/joined.mp4"
run(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", f"{WORK}/list.txt",
     "-c", "copy", joined])

final = "short.mp4"
music = "music/bg.mp3"
if os.path.exists(music):
    run([
        "ffmpeg", "-y", "-i", joined, "-stream_loop", "-1", "-i", music,
        "-filter_complex",
        "[1:a]volume=0.12[m];[0:a][m]amix=inputs=2:duration=first:dropout_transition=0[a]",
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
