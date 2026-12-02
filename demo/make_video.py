"""Demo video for Recall or Not: Polly narration + Playwright clips of the live site + ffmpeg.

Usage: python demo/make_video.py   -> docs/demo.mp4
"""
import asyncio
import os
import re
import subprocess
import time

import boto3
from playwright.async_api import async_playwright

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
WORK = os.path.join(HERE, "build")
SITE = "https://no54rwhiuaavltvi3hhbdmunye0bodit.lambda-url.us-west-2.on.aws/"
W, H, FPS = 1440, 900, 30
TAIL = 0.5

SCENES = [
    ("hook", "You are flying home from re:Invent with a power bank in your bag. Is it recalled? "
             "Ask an AI and it answers from memory. Memory has a cutoff. Recalls do not."),
    ("play", "Recall or Not is a game show. You guess. The AI alone guesses from memory. Then the record answers."),
    ("verdict", "Claude Sonnet 4.6 on Amazon Bedrock reads the label. Claude Haiku 4.5 double-checks the model number. "
                "Then code checks the live federal recall database. Recalled, June 2025, fire and burn hazards, free replacement."),
    ("proof", "On twelve real products, the AI alone got one right. The record got twelve of twelve. "
              "The model reads. The record decides."),
    ("developers", "Developers get an API key and an MCP tool, so any agent can check a recall before it buys. "
                   "Try it live and beat the AI."),
]


def dur(path):
    return float(subprocess.check_output(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                                          "-of", "csv=p=0", path]).strip())


def tts():
    polly = boto3.client("polly", region_name="us-west-2")
    out = {}
    for name, text in SCENES:
        mp3 = os.path.join(WORK, f"{name}.mp3")
        if not os.path.exists(mp3):
            try:
                r = polly.synthesize_speech(Text=text, VoiceId="Matthew", Engine="generative", OutputFormat="mp3")
            except Exception:
                r = polly.synthesize_speech(Text=text, VoiceId="Matthew", Engine="neural", OutputFormat="mp3")
            open(mp3, "wb").write(r["AudioStream"].read())
        out[name] = (mp3, dur(mp3))
    return out


TOP = """(sel) => { const el = document.querySelector(sel); if (!el) return null;
  const r = el.getBoundingClientRect(); return [r.top + window.scrollY - 20, r.top + window.scrollY + r.height]; }"""


async def glide(page, y0, y1, secs):
    steps = max(int(secs * 30), 1)
    for i in range(steps + 1):
        t = i / steps
        e = t * t * (3 - 2 * t)
        await page.evaluate("(y) => window.scrollTo(0, y)", y0 + (y1 - y0) * e)
        await asyncio.sleep(secs / steps)


async def record(browser, name, fn):
    ctx = await browser.new_context(viewport={"width": W, "height": H}, color_scheme="light",
                                    record_video_dir=os.path.join(WORK, "raw"),
                                    record_video_size={"width": W, "height": H})
    page = await ctx.new_page()
    t0 = time.time()
    marks = {}
    try:
        await fn(page, lambda k="lead": marks.setdefault(k, time.time() - t0))
    except Exception as e:
        print("  !", name, e)
    marks.setdefault("lead", 0.0)
    await asyncio.sleep(0.5)
    path = os.path.join(WORK, f"{name}.webm")
    await ctx.close()
    await page.video.save_as(path)
    await page.video.delete()
    print(f"  {name}: {dur(path):.1f}s marks={marks}")
    return path, marks


async def record_all(secs):
    async def hook(page, mark):
        await page.goto(SITE, wait_until="networkidle")
        await asyncio.sleep(1.0)
        mark()
        await asyncio.sleep(secs["hook"] + 1)

    async def play(page, mark):
        await page.goto(SITE, wait_until="networkidle")
        span = await page.evaluate(TOP, "#play")
        if span:
            await page.evaluate("(y) => window.scrollTo(0, y)", span[0])
        await asyncio.sleep(1.0)
        mark()
        await asyncio.sleep(0.8)
        await page.click("#tab-preset")
        await page.wait_for_selector("[data-preset-id]", state="visible", timeout=20000)
        await asyncio.sleep(1.2)
        await page.click("[data-preset-id]")
        await asyncio.sleep(1.2)
        await page.evaluate("() => document.querySelector('[data-guess=\"not_recalled\"]').click()")
        await asyncio.sleep(1.0)
        await page.evaluate("() => { const b = document.querySelector('#goBtn'); b.scrollIntoView({block:'center', behavior:'smooth'}); }")
        await asyncio.sleep(0.6)
        await page.evaluate("() => document.querySelector('#goBtn').click()")
        await asyncio.sleep(0.5)
        await page.evaluate("() => { const a = document.querySelector('#arena'); a && window.scrollTo({top: a.getBoundingClientRect().top + window.scrollY - 20, behavior:'smooth'}); }")
        await page.wait_for_selector("[data-verdict]", state="attached", timeout=90000)
        await asyncio.sleep(1.5)
        mark("verdict")
        span = await page.evaluate(TOP, "[data-verdict]")
        if span:
            await glide(page, await page.evaluate("window.scrollY"), span[0], 1.0)
            await asyncio.sleep(2.0)
            end = max(span[0] + 200, span[1] - H + 80)
            await glide(page, span[0], end, max(secs["verdict"] - 4.0, 4))
            await asyncio.sleep(2.5)
        else:
            await asyncio.sleep(secs["verdict"] + 1)

    def section(sel, key):
        async def fn(page, mark):
            await page.goto(SITE, wait_until="networkidle")
            span = await page.evaluate(TOP, sel)
            if span:
                await page.evaluate("(y) => window.scrollTo(0, y)", span[0])
            await asyncio.sleep(1.5)
            mark()
            await asyncio.sleep(1.5)
            if span:
                end = max(span[0] + 100, min(span[1] - H + 60, span[0] + 1400))
                await glide(page, span[0], end, max(secs[key] - 3.5, 3))
            await asyncio.sleep(2.5)
        return fn

    async with async_playwright() as p:
        try:
            browser = await p.chromium.launch(channel="chrome")
        except Exception:
            browser = await p.chromium.launch()
        import sys
        jobs = {"hook": hook, "play": play, "proof": section("#proof", "proof"),
                "developers": section("#developers", "developers")}
        only = sys.argv[1:]
        if only:
            jobs = {k: v for k, v in jobs.items() if k in only}
        res = await asyncio.gather(*(record(browser, k, f) for k, f in jobs.items()))
        await browser.close()
    return dict(zip(jobs, res))


def ts(x):
    ms = int(round(x * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def main():
    os.makedirs(os.path.join(WORK, "raw"), exist_ok=True)
    audio = tts()
    secs = {k: v[1] for k, v in audio.items()}
    print("narration:", {k: round(v, 1) for k, v in secs.items()}, "total", round(sum(secs.values()), 1))
    clips = asyncio.run(record_all(secs))
    play_path, play_marks = clips["play"]
    plan = {
        "hook": (clips["hook"][0], clips["hook"][1]["lead"]),
        "play": (play_path, play_marks["lead"]),
        "verdict": (play_path, max(play_marks.get("verdict", play_marks["lead"] + secs["play"]),
                                   play_marks["lead"] + secs["play"])),
        "proof": (clips["proof"][0], clips["proof"][1]["lead"]),
        "developers": (clips["developers"][0], clips["developers"][1]["lead"]),
    }
    segs, subs, t, n = [], [], 0.0, 1
    for i, (name, text) in enumerate(SCENES):
        src, start = plan[name]
        mp3, s = audio[name]
        seg_len = s + TAIL
        avail = dur(src) - start
        if name == "play":  # the play stage can run long before the verdict; speed nothing, just trim
            pass
        freeze = max(seg_len - avail, 0) + 0.5
        vf = (f"fps={FPS},scale={W}:{H},setsar=1,tpad=stop_mode=clone:stop_duration={freeze:.2f},"
              f"trim=duration={seg_len:.3f},setpts=PTS-STARTPTS")
        out = os.path.join(WORK, f"seg{i}.mp4")
        subprocess.check_call(["ffmpeg", "-y", "-v", "error", "-ss", f"{start:.2f}", "-i", src, "-i", mp3,
                               "-filter_complex", f"[0:v]{vf}[v];[1:a]aresample=44100,apad[a]",
                               "-map", "[v]", "-map", "[a]", "-t", f"{seg_len:.3f}",
                               "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-pix_fmt", "yuv420p",
                               "-r", str(FPS), "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2", out])
        segs.append(out)
        d_out = dur(out)
        parts = [x.strip() for x in re.split(r"(?<=[.!?])\s+", text) if x.strip()]
        total = sum(len(x) for x in parts)
        cur = t
        for k, x in enumerate(parts):
            d = s * len(x) / total
            if k == len(parts) - 1:
                d = t + d_out - cur - 0.05
            subs.append(f"{n}\n{ts(cur)} --> {ts(cur + d)}\n{x}\n")
            cur += d
            n += 1
        t += d_out
    open(os.path.join(WORK, "final.srt"), "w", encoding="utf-8").write("\n".join(subs))
    open(os.path.join(WORK, "list.txt"), "w").write("".join(f"file '{os.path.basename(x)}'\n" for x in segs))
    subprocess.check_call(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", "list.txt",
                           "-c", "copy", "joined.mp4"], cwd=WORK)
    style = ("FontName=Arial,FontSize=16,PrimaryColour=&H00FFFFFF,OutlineColour=&H40141414,BackColour=&H40141414,"
             "BorderStyle=3,Outline=5,Shadow=0,MarginV=18,MarginL=90,MarginR=90")
    final = os.path.join(ROOT, "docs", "demo.mp4")
    subprocess.check_call(["ffmpeg", "-y", "-v", "error", "-i", "joined.mp4",
                           "-vf", f"subtitles=final.srt:force_style='{style}'",
                           "-c:v", "libx264", "-preset", "veryfast", "-crf", "24", "-pix_fmt", "yuv420p",
                           "-c:a", "copy", "-movflags", "+faststart", final], cwd=WORK)
    print("VIDEO:", final, f"{dur(final):.1f}s", os.path.getsize(final) // 1024, "KB")


if __name__ == "__main__":
    main()
