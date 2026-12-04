import json
import os
import subprocess
import time
import requests
from google import genai

USED_FILE = "used_stories.json"
GRAPH_URL = "https://graph.facebook.com/v25.0"

MASTER_PROMPT = """
You are an expert AI video prompt engineer specializing in viral 10-second hyper-realistic Indian baby comedy shorts.
Generate 10 completely different, hilarious 10-second comedy plots at different everyday Indian locations (e.g., Ice Cream Shop, Pani Puri Stall, Chai Tapri, Barber Shop, Toy Shop, Fruit Cart, Sweet Shop, Tailor, Book Stall, Juice Corner).

Main Character: Ultra-cute, chubby Indian baby boy (1-2 years old), massive glossy dark eyes, rosy cheeks, bright graphic t-shirt.
Co-Character: Local friendly Indian vendor matching the location, wearing an apron, expressive facial reactions.

Return ONLY a valid JSON array of 10 objects. Each object MUST have:
- "title": short unique title (e.g. "Ice Cream Sweater")
- "location": short English location description
- "cinematic_prompt": 1-paragraph 4K hyper-realistic 10-second cinematic video prompt (Medium establishing -> Close-up baby -> Close-up vendor -> Medium close-up punchline & shock -> Extreme close-up baby laughing)
- "dialogues": list of exactly 5 objects in order:
  1. {"speaker": "Kid", "text": "..."}
  2. {"speaker": "Shopkeeper", "text": "..."}
  3. {"speaker": "Kid", "text": "..."}
  4. {"speaker": "Shopkeeper", "text": "..."}
  5. {"speaker": "Kid", "text": "हाहाहाहा!"}
  All dialogue text MUST be in natural Devnagri Hinglish/Hindi.
- "caption": engaging Instagram Reels caption with 4-5 hashtags
"""

def generate_10_stories():
    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    res = client.models.generate_content(
        model="gemini-3.5-flash-lite",
        contents=MASTER_PROMPT,
        config={"response_mime_type": "application/json"},
    )
    return json.loads(res.text)

def fmt_ts(sec):
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = int(sec % 60)
    ms = int((sec - int(sec)) * 1000)
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"

def build_dialogue_reel(story, out_mp4="reel.mp4"):
    concat_lines = []
    srt_blocks = []
    t = 0.0

    for i, d in enumerate(story["dialogues"]):
        mp3 = f"line_{i}.mp3"
        is_kid = d["speaker"].lower() == "kid"
        voice = "hi-IN-SwaraNeural" if is_kid else "hi-IN-MadhurNeural"
        pitch = "+35Hz" if is_kid else "+0Hz"
        rate = "+10%" if is_kid else "+0%"

        subprocess.run(
            [
                "edge-tts",
                "--voice", voice,
                f"--pitch={pitch}",
                f"--rate={rate}",
                "--text", d["text"],
                "--write-media", mp3,
            ],
            check=True,
        )
        dur = float(
            subprocess.check_output(
                [
                    "ffprobe", "-v", "error",
                    "-show_entries", "format=duration",
                    "-of", "default=noprint_wrappers=1:nokey=1",
                    mp3,
                ],
                text=True,
            ).strip()
        )
        concat_lines.append(f"file '{mp3}'")
        srt_blocks.append(
            f"{i+1}\n{fmt_ts(t)} --> {fmt_ts(t + dur)}\n{d['speaker']}: {d['text']}\n"
        )
        t += dur

    with open("list.txt", "w") as f:
        f.write("\n".join(concat_lines))
    with open("subs.srt", "w", encoding="utf-8") as f:
        f.write("\n".join(srt_blocks))

    subprocess.run(
        ["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", "list.txt", "-c", "copy", "voice.mp3"],
        check=True,
    )

    vf = (
        "subtitles=subs.srt:force_style="
        "'Alignment=10,FontName=Noto Sans Devanagari,FontSize=15,"
        "PrimaryColour=&H0000FFFF,OutlineColour=&H00000000,"
        "BorderStyle=1,Outline=2,Shadow=1,MarginV=120'"
    )
    subprocess.run(
        [
            "ffmpeg", "-y",
            "-f", "lavfi", "-i", "color=c=#11131a:s=1080x1920:r=30",
            "-i", "voice.mp3",
            "-vf", vf,
            "-c:v", "libx264", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k",
            "-shortest", "-movflags", "+faststart",
            out_mp4,
        ],
        check=True,
    )
    return out_mp4

def upload_to_cloudinary(mp4_path):
    cloud = os.environ["CLOUDINARY_CLOUD_NAME"]
    preset = os.environ["CLOUDINARY_UPLOAD_PRESET"]
    with open(mp4_path, "rb") as f:
        res = requests.post(
            f"https://api.cloudinary.com/v1_1/{cloud}/video/upload",
            data={"upload_preset": preset},
            files={"file": f},
            timeout=180,
        ).json()
    if "secure_url" not in res:
        raise RuntimeError(f"Cloudinary upload failed: {res}")
    return res["secure_url"]

def publish_to_instagram(ig_user_id, token, video_url, caption):
    c = requests.post(
        f"{GRAPH_URL}/{ig_user_id}/media",
        data={
            "media_type": "REELS",
            "video_url": video_url,
            "caption": caption,
            "share_to_feed": "true",
            "access_token": token,
        },
        timeout=60,
    ).json()
    if "id" not in c:
        raise RuntimeError(f"Container creation failed: {c}")

    cid = c["id"]
    for _ in range(30):
        time.sleep(10)
        s = requests.get(
            f"{GRAPH_URL}/{cid}",
            params={"fields": "status_code", "access_token": token},
            timeout=30,
        ).json()
        status = s.get("status_code")
        print(f"Status: {status}")
        if status == "FINISHED":
            break
        if status in ("ERROR", "EXPIRED"):
            raise RuntimeError(f"Processing failed: {s}")
    else:
        raise TimeoutError("Timed out waiting for Instagram processing.")

    p = requests.post(
        f"{GRAPH_URL}/{ig_user_id}/media_publish",
        data={"creation_id": cid, "access_token": token},
        timeout=60,
    ).json()
    if "id" not in p:
        raise RuntimeError(f"Publish failed: {p}")
    print(f"Published Reel ID: {p['id']}")

def main():
    with open(USED_FILE, "r") as f:
        used = json.load(f)

    stories = generate_10_stories()
    chosen = next((s for s in stories if s["title"] not in used), stories[0])
    print(f"Chosen: {chosen['title']} @ {chosen['location']}")
    print(f"Cinematic Prompt: {chosen['cinematic_prompt']}")

    mp4 = build_dialogue_reel(chosen)
    video_url = upload_to_cloudinary(mp4)
    publish_to_instagram(
        os.environ["IG_USER_ID"],
        os.environ["IG_ACCESS_TOKEN"],
        video_url,
        chosen["caption"],
    )

    used.append(chosen["title"])
    with open(USED_FILE, "w") as f:
        json.dump(used, f, indent=2)

if __name__ == "__main__":
    main()
