"""Render captioned local clips with synthetic narration and a generated music bed."""
import argparse
import json
from pathlib import Path
import hashlib, wave, subprocess
import numpy as np


def audiofile(line):
    return Path(hashlib.sha1(line.encode()).hexdigest()[:12] + ".wav")


def voices(scenes):
    from kokoro_onnx import Kokoro
    import soundfile

    k = Kokoro("kokoro-v1.0.onnx", "voices-v1.0.bin")
    for *_, lines in scenes:
        for line in lines:
            if audiofile(line).exists():
                continue
            spoken = line
            a, sr = k.create(spoken, voice="am_michael", speed=1.03, lang="en-us")
            a = a.astype("float32")
            i = np.flatnonzero(abs(a) > 0.006)
            a = a[max(0, i[0] - 1200) : i[-1] + 2400]
            soundfile.write(audiofile(line), a, sr)
            print(round(len(a) / sr, 1), line, flush=True)


FPS, SR = 30, 24000


def narration(lines):
    audio = [np.zeros(7200)]
    cues = []
    for line in lines:
        with wave.open(str(audiofile(line))) as w:
            assert w.getframerate() == SR
            a = np.frombuffer(w.readframes(w.getnframes()), dtype="<i2").astype(float) / 32768
        a *= 0.14 / max(0.02, np.sqrt(np.mean(a * a)))
        start = sum(map(len, audio)) / SR
        cues.append((start, start + len(a) / SR, line))
        audio.extend([a, np.zeros(8600)])
    a = np.concatenate(audio)
    return np.pad(a, (0, (-len(a)) % (SR // FPS))), cues


def mix(tracks):
    # An original quiet, pulsing underscore. Keep the speech up front.
    a = np.concatenate(tracks)
    t = np.arange(len(a)) / SR
    music = np.zeros_like(t)
    for beat, at in enumerate(np.arange(0, len(a) / SR, 0.75)):
        i = int(at * SR)
        u = t[i : i + SR * 3] - at
        chord = [
            [110, 164.81, 220, 261.63],
            [87.31, 130.81, 220, 329.63],
            [98, 146.83, 196, 293.66],
            [82.41, 123.47, 196, 246.94],
        ][beat // 8 % 4]
        freq = chord[[0, 1, 2, 1, 3, 1, 2, 1][beat % 8]]
        sound = np.sin(2 * np.pi * freq * u) + 0.25 * np.sin(4 * np.pi * freq * u)
        music[i : i + len(u)] += (
            (0.042 if beat % 4 == 0 else 0.018) * sound * np.exp(-2 * u) * (1 - np.exp(-60 * u))
        )
    for at in np.cumsum([0] + [len(x) for x in tracks[:-1]]):
        u = t[at : at + SR] - t[at]
        music[at : at + len(u)] += (
            0.08 * np.sin(2 * np.pi * (68 * u + 5 * (1 - np.exp(-35 * u)))) * np.exp(-7 * u)
        )
    out = np.tanh(a + music) * np.clip((t[-1] - t) * 1.5, 0, 1)
    with wave.open("mix.wav", "wb") as f:
        f.setparams((1, 2, SR, 0, "NONE", ""))
        f.writeframes((out * 30000).astype("<i2").tobytes())


def plate(name, number, title, stat, detail, caption, accent, series, total, tag, hold):
    import cv2
    from PIL import Image, ImageDraw, ImageFont

    img = Image.new("RGB", (1600, 900), "#0a101b")
    d = ImageDraw.Draw(img)
    white = "#f6f4ec"
    muted = "#a9b8ca"

    def write(x, y, s, size, color=white, weight="Black", anchor="lm", limit=1550):
        while True:
            font = ImageFont.truetype("/usr/share/fonts/truetype/lato/Lato-" + weight + ".ttf", size)
            if font.getlength(s) <= limit or size < 14:
                break
            size -= 1
        d.text((x, y), s, fill=color, font=font, anchor=anchor)

    d.polygon([(24, 41), (38, 14), (48, 14), (34, 41)], fill=accent)
    d.polygon([(42, 41), (56, 14), (66, 14), (52, 41)], fill=accent)
    write(84, 28, "AOE IV    /    FILM ROOM", 20)
    write(800, 28, series.upper(), 20, muted, anchor="mm", limit=740)
    write(1576, 28, f"{number:02d}    /    {total:02d}", 19, accent, anchor="rm")
    d.rounded_rectangle((1320, 56, 1576, 775), 12, fill="#121e2e")
    write(1340, 100, name.upper(), 22, accent, limit=215)
    write(1340, 134, tag, 17, muted, limit=215)
    d.line((1340, 175, 1556, 175), fill="#334256", width=2)
    write(1340, 228, title, 31, limit=215)
    write(1340, 347, stat, 77, accent, limit=215)
    write(1340, 409, detail, 22, white, "Bold", limit=215)
    d.line((1340, 477, 1556, 477), fill="#334256", width=2)
    write(1340, 521, "WATCH FOR", 16, muted)
    for j, l in enumerate(hold.split("|")):
        write(1340, 564 + 36 * j, l, 25, white, "Bold", limit=215)
    for j in range(total):
        x = 1340 + int(218 * j / total)
        d.rectangle((x, 734, x + int(218 / total) - 4, 740), fill=accent if j < number else "#354257")
    words = caption.split()
    lines = [caption]
    if len(caption) > 78 and len(words) > 1:
        k = min(range(1, len(words)), key=lambda i: abs(len(" ".join(words[:i])) - len(caption) / 2))
        lines = [" ".join(words[:k]), " ".join(words[k:])]
    for j, l in enumerate(lines):
        write(800, 831 + (j - (len(lines) - 1) / 2) * 41, l, 34, white, "Bold", "mm", 1500)
    return cv2.cvtColor(np.asarray(img), cv2.COLOR_RGB2BGR)


def render(plan, out, series, labels):
    import cv2

    cv2.setNumThreads(2)
    tracks = [narration(x[-1]) for x in plan]
    mix([a for a, c in tracks])
    total = sum(len(a) // 800 for a, c in tracks)
    writer = subprocess.Popen(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "bgr24",
            "-s",
            "1600x900",
            "-r",
            "30",
            "-i",
            "-",
            "-i",
            "mix.wav",
            "-c:v",
            "h264_nvenc",
            "-cq",
            "23",
            "-b:v",
            "0",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            "-af",
            "loudnorm=I=-16:TP=-1.5:LRA=9",
            "-ar",
            "48000",
            "-movflags",
            "+faststart",
            out,
        ],
        stdin=subprocess.PIPE,
    )
    frame = 0
    with writer:
        for idx, (
            (clip, offset, title, stat, detail, lines),
            (a, cues),
            (name, tag, hint, color),
        ) in enumerate(zip(plan, tracks, labels, strict=True)):
            src = Path(clip).resolve(strict=True)
            speed = 1
            with subprocess.Popen(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-threads",
                    "2",
                    "-ss",
                    str(offset),
                    "-i",
                    str(src),
                    "-t",
                    str(len(a) / SR + 0.1),
                    "-vf",
                    f"setpts=PTS/{speed},fps=30,scale=1280:720",
                    "-pix_fmt",
                    "bgr24",
                    "-f",
                    "rawvideo",
                    "-",
                ],
                stdout=subprocess.PIPE,
            ) as cap:
                print(frame / 30, clip, title, flush=True)

                count = len(a) // 800

                cards = [
                    plate(name, idx + 1, title, stat, detail, line, color, series, len(plan), tag, hint)
                    for line in lines
                ]
                for n in range(count):
                    t = n / FPS
                    buf = cap.stdout.read(1280 * 720 * 3)
                    if not buf:
                        raise ValueError(f"Clip too short for narration: {src}")
                    view = np.frombuffer(buf, np.uint8).reshape(720, 1280, 3)
                    cue = max([0] + [i for i, (start, _, _) in enumerate(cues) if t >= start - 0.1])
                    canvas = cards[cue]
                    canvas[56:776, 24:1304] = view
                    cv2.rectangle(canvas, (0, 894), (int(1600 * frame / total), 899), (143, 205, 248), -1)
                    if frame < 10 or total - frame <= 20:
                        canvas = cv2.convertScaleAbs(canvas, alpha=min(1, frame / 10, (total - frame) / 20))
                    writer.stdin.write(canvas.data)
                    frame += 1
                while cap.stdout.read(1024 * 1024):
                    pass
                assert cap.wait() == 0
        if writer.returncode:
            raise RuntimeError("encode failed")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan", type=Path)
    parser.add_argument("--voice", action="store_true")
    parser.add_argument("--output", default="reel.mp4")
    args = parser.parse_args()
    spec = json.loads(args.plan.read_text())
    scenes = []
    labels = []
    for scene in spec["scenes"]:
        lines = scene["lines"]
        if not lines or not all(line.strip() for line in lines):
            parser.error("Each scene needs spoken lines")
        scenes.append(
            (scene["file"], scene.get("offset", 0), scene["title"], scene["stat"], scene["detail"], lines)
        )
        labels.append((scene["map"], scene["tag"], scene["watch"], scene.get("color", "#ffc777")))
    if args.voice:
        voices(scenes)
    else:
        render(scenes, args.output, spec["title"], labels)


if __name__ == "__main__":
    main()
