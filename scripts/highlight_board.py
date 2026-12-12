"""Illustrate recorded attack and move commands from replay_report, not simulated units."""
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont
import sys, math, json, subprocess, functools
import cv2 as cv, numpy as np

cv.setNumThreads(1)
C = ["#49e6bf", "#75ccff", "#a4ef78", "#ff795e", "#ffbf6e", "#e38ba6"]


@functools.lru_cache(None)
def font(n, w="Bold"):
    return ImageFont.truetype("/usr/share/fonts/truetype/lato/Lato-" + w + ".ttf", n)


def rgb(c):
    return tuple(bytes.fromhex(c[1:]))


ink = "#eef5fc"
faint = "#9caec5"
muted = "#627a92"
grid = "#203244"
gold = "#ffd48c"
panel = "#111e2c"
bg = "#09131f"


def clock(t):
    return "%02d:%02d" % (t // 60, t % 60)


def render(gid, test=False):
    d = json.loads(Path(gid + ".data").read_text())
    s = json.loads(Path(gid + ".json").read_text())[0]
    epoch = s["t0"]
    end = s["t1"]
    focus = complex(s["x"], s["z"])
    npers = len(d["players"])
    twos = npers == 4
    half = {4: 256, 6: 320, 8: 384}.get(npers, 384)
    star = s["player"]
    colors = ["#ffce68" if p["name"] == star else "#64b8bd" if p["ours"] else "#db7883" for p in d["players"]]
    labels = [
        p["name"] if p["ours"] else "Rival " + str(i - sum(p["ours"] for p in d["players"]) + 1)
        for i, p in enumerate(d["players"])
    ]
    angle = complex(0.70710678, 0.70710678)

    def pt(x, z, local=False):
        v = complex(x, z)
        if local:
            origin, scale, v = complex(1247, 458), 295 / 65, v - focus
        else:
            origin, scale = complex(369, 450), 320 / (half * math.sqrt(2))
        a = origin + scale * (v * angle).conjugate()
        return round(a.real), round(a.imag)

    def area(x, z):
        return abs(complex(x, z) - focus) < 65

    base = Image.new("RGB", (1600, 900), bg)
    brush = ImageDraw.Draw(base)

    def text(x, y, txt, n, col=ink, w="Bold", anchor="lm", back=False):
        ft = font(n, w)
        if back:
            a, b, c, e = brush.textbbox((x, y), txt, font=ft, anchor=anchor)
            brush.rounded_rectangle((a - 6, b - 5, c + 6, e + 5), 3, fill=bg)
        brush.text((x, y), txt, font=ft, anchor=anchor, fill=col)

    text(42, 46, "REPLAY ORDERS", 27, gold, "Black")
    text(316, 46, "/", 25, muted)
    text(350, 46, d["map"], 31)
    text(1558, 46, "" + clock(epoch) + " – " + clock(end), 25, faint, "Heavy", "rm")
    brush.line((42, 91, 1558, 91), fill=grid, width=2)
    brush.line((739, 118, 739, 794), fill=grid, width=2)
    text(42, 131, "MAP", 22, faint, "Black")
    text(781, 131, "GOLD   /   " + star, 22, gold, "Black")
    brush.polygon(
        [pt(-half, -half), pt(half, -half), pt(half, half), pt(-half, half)],
        fill=panel,
        outline="#587289",
        width=2,
    )
    for i in range(-half + 32, half, 32):
        brush.line([pt(i, -half), pt(i, half)], fill=grid, width=1)
        brush.line([pt(-half, i), pt(half, i)], fill=grid, width=1)
    cx, cy = pt(focus.real, focus.imag)
    rr = round(65 * 320 / (half * math.sqrt(2)))
    for i in range(-2, 3):
        x, y = 1247 + i * 98, 458 + i * 98
        r = math.sqrt(295**2 - (i * 98) ** 2)
        brush.line((x, 458 - r, x, 458 + r), fill=grid)
        brush.line((1247 - r, y, 1247 + r, y), fill=grid)
    for r in [98, 196, 295]:
        brush.ellipse((1247 - r, 458 - r, 1247 + r, 458 + r), outline=grid if r < 295 else "#587289", width=2)
    brush.ellipse((cx - rr, cy - rr, cx + rr, cy + rr), outline=gold, width=3)
    anchors = []
    localtags = []
    for i, p in enumerate(d["players"]):
        builds = [
            (t, x, z, b)
            for t, j, x, z, b, k in d["builds"]
            if j == i and t <= epoch and max(abs(x), abs(z)) <= half
        ]
        if not builds:
            continue
        x, z = np.median([r[1:3] for r in builds[:6]], axis=0)
        ax, ay = pt(x, z)
        for t, x, z, b in builds:
            bx, by = pt(x, z)
            brush.rectangle((bx - 3, by - 3, bx + 3, by + 3), fill=colors[i])
            if area(x, z):
                px, py = pt(x, z, True)
                brush.rounded_rectangle(
                    (px - 8, py - 8, px + 8, py + 8), radius=3, fill=bg, outline=colors[i], width=3
                )
                if b in [
                    "Town Center",
                    "Baugr Fort",
                    "Outpost",
                    "Village",
                    "Mill",
                    "Mining Camp",
                    "Dock",
                    "Dragon Pavilion",
                    "Lumber Camp",
                    "Jiangnan Tower",
                ]:
                    localtags.append((px, py, b, i))
        ay += -38 if ay < 450 else 38
        if abs(ax - cx) < rr + 70 and abs(ay - cy) < rr + 22:
            ax = cx - rr - 80 if cx > 369 else cx + rr + 80
        ay = max(161, min(764, ay))
        ax = max(110, min(629, ax))
        while any(abs(qx - ax) < 142 and abs(qy - ay) < 29 for qx, qy in anchors):
            ay += 31
        anchors.append((ax, ay))
        text(ax, ay, labels[i], 23, colors[i], "Heavy", "mm", True)
    used = []
    for x, y, b, i in sorted(localtags, key=lambda q: abs(q[0] - 1247), reverse=True):
        if any(abs(u - x) < 158 and abs(v - y) < 57 for u, v in used):
            continue
        used.append((x, y))
        text(x, y + 24, b, 19, colors[i], "Bold", "mm", True)
        if len(used) >= 4:
            break
    brush.line((42, 806, 1558, 806), fill=grid, width=2)
    text(42, 851, "Approximate order locations", 23, faint)
    text(443, 851, "×   Attack", 23, ink, "Heavy")
    text(619, 851, "•   Move", 23, ink, "Heavy")
    text(784, 851, "□   Build", 23, ink, "Heavy")
    text(1558, 851, "Commands only  /  No unit positions", 23, faint, "Bold", "rm")
    text(782, 606, "ATTACK ORDERS", 18, faint, "Black")
    brush.line((782, 624, 971, 624), fill=muted)
    text(1562, 131, "65 map units", 21, faint, "Bold", "rm")
    raw = np.asarray(base)
    points = [
        (t, i, x, z, k, area(x, z))
        for t, i, x, z, k in d["moves"]
        if epoch <= t < end and max(abs(x), abs(z)) <= half
    ]
    active = [
        i
        for i in range(npers)
        if labels[i] == star
        and any(j == i and k and local and epoch <= t < end for t, j, x, z, k, local in points)
    ]

    def frame(t):
        a = raw.copy()
        counts = [0] * npers
        for order, i, x, z, k, local in points:
            if order > t:
                continue
            age = t - order
            if k and local and order >= epoch:
                counts[i] += 1
            if age > (16 if k else 8):
                continue
            for close in range(2 if local else 1):
                u, v = pt(x, z, close)
                col = tuple(int(c * max(0, min(1, 1.15 - age / (14 if k else 7)))) for c in rgb(colors[i]))
                if k:
                    r = (13 if close else 9) if labels[i] == star else (7 if close else 4)
                    if age < 2:
                        cv.circle(
                            a,
                            (u, v),
                            int(r * (1.4 + age * 2.2)),
                            tuple(int(c * (1 - age / 2)) for c in col),
                            2,
                            cv.LINE_AA,
                        )
                    for sign in (-1, 1):
                        cv.line(a, (u - r, v + sign * r), (u + r, v - sign * r), (12, 20, 29), 7, cv.LINE_AA)
                        cv.line(
                            a,
                            (u - r, v + sign * r),
                            (u + r, v - sign * r),
                            col,
                            4 if close else 3,
                            cv.LINE_AA,
                        )
                else:
                    cv.circle(a, (u, v), 5 if close else 3, col, -1, cv.LINE_AA)
        cv.putText(a, clock(t), (1000, 60), cv.FONT_HERSHEY_DUPLEX, 1.25, rgb(ink), 2, cv.LINE_AA)
        cv.line(a, (42, 91), (int(42 + 1516 * (t - epoch) / (end - epoch)), 91), rgb(gold), 3, cv.LINE_AA)
        a[580:782, 774:976] = raw[580:782, 774:976]
        for row, i in enumerate(active):
            y = 656 + row * 36
            cv.putText(a, labels[i], (785, y), cv.FONT_HERSHEY_DUPLEX, 0.61, rgb(colors[i]), 1, cv.LINE_AA)
            cv.putText(
                a, str(counts[i]), (937, y), cv.FONT_HERSHEY_DUPLEX, 0.65, rgb(colors[i]), 2, cv.LINE_AA
            )
        return a

    if test:
        Image.fromarray(frame(epoch + 30)).save(gid + ".png")
        return
    dest = Path(gid + ".map.mp4")
    proc = subprocess.Popen(
        [
            "ffmpeg",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "-s",
            "1600x900",
            "-r",
            "30",
            "-i",
            "-",
            "-c:v",
            "h264_nvenc",
            "-cq",
            "20",
            "-b:v",
            "0",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            str(dest),
        ],
        stdin=subprocess.PIPE,
    )
    with proc:
        for n in range(30 * 18):
            proc.stdin.write(frame(epoch + (end - epoch) * n / 540).data)
    if proc.returncode:
        raise RuntimeError(gid)
    print(gid, "rendered", flush=True)


if __name__ == "__main__":
    for gid in sys.argv[1:]:
        if gid != "--test":
            render(gid, "--test" in sys.argv)
