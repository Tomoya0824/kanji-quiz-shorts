"""試し枠（実験 E4・高い上振れを狙う型）のショートを生成する。
usage: python3 make_challenge.py challenge.json out.mp4

style:
  "ladder" … 段階式「何個読めた？」：5つの語を難しい順に並べ、6秒で読ませてから読みを1つずつ出す（約13秒）
  "spot"   … 「1つだけ間違い」探し：4つの語のうち1つだけ字が誤り。5秒で探させてから正解と解説（約11秒）

調査（2026-12-30・insights.md「100万回クイズの分析」）で、シニア向けの100万回超えショートは
「読まずに一目で参加でき、自分の点数・年齢を言いたくなる」型に集中していたため、
今の3択の知識問題とは別の型として試す。
"""
import json, math, subprocess, sys, wave
from pathlib import Path
import numpy as np
from PIL import Image, ImageDraw
from make_short import (W, H, FPS, FONT_BLACK, FONT_BOLD, SERIF, ACCENT, CORRECT, WHITE, WRONG,
                        font, ease_out, pop, make_background, text_center, text_w, fit_one_line, tone, SR)

DARK = (25, 25, 45)

# ---------- ladder ----------
L_IN, L_C0, L_C1, L_STEP, L_LOOP, L_END = 0.0, 0.8, 6.8, 0.9, 12.6, 13.0

def step(q):  # 読みを出す間隔：語が多いときは短くして、全部を約3.6秒で出し終える
    return min(L_STEP, 3.6 / len(q["items"]))

def ladder_frame(t, q, bg):
    img = bg.copy()
    d = ImageDraw.Draw(img, "RGBA")
    text_center(d, W / 2, 120, q["series"], font(FONT_BOLD, 40), (255, 255, 255, 170))
    text_center(d, W / 2, 245, q["hook"], fit_one_line(d, q["hook"], FONT_BLACK, 88, 56, W - 100), ACCENT)
    items = q["items"]
    top = 380
    rh = min(215, 1150 / len(items))
    k = rh / 215  # 行が多いときは全体を縮める
    for i, it in enumerate(items):
        a = pop(t, L_IN + 0.08 * i, 0.3)
        if a <= 0: continue
        cy = top + rh * i + rh / 2
        x_off = int((1 - min(1, a)) * 120)
        # level pill
        hard = i == len(items) - 1
        d.rounded_rectangle([50 + x_off, cy - 44 * k, 230 + x_off, cy + 44 * k], 44 * k,
                            fill=(WRONG if hard else ACCENT) + (255,))
        text_center(d, 140 + x_off, cy, it["level"], font(FONT_BLACK, int(50 * k)), WHITE if hard else DARK)
        # card
        d.rounded_rectangle([255 + x_off, cy - 92 * k, W - 45 + x_off, cy + 92 * k], 32, fill=(246, 246, 248, 255))
        rt = L_C1 + 0.15 + step(q) * i
        shown = t >= rt
        kf = fit_one_line(d, it["word"], SERIF, int(128 * k), 60, 365 if shown else 700)
        kx = 300 + x_off if shown else (255 + W - 45) / 2 + x_off
        if shown:
            b = d.textbbox((0, 0), it["word"], font=kf)
            d.text((kx - b[0], cy - (b[3] - b[1]) / 2 - b[1]), it["word"], font=kf, fill=DARK)
            s = pop(t, rt, 0.3)
            rf = fit_one_line(d, it["reading"], FONT_BLACK, int(70 * k), 36, 285)  # 札の幅325pxに左右の余白
            layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
            ld = ImageDraw.Draw(layer, "RGBA")
            ld.rounded_rectangle([690 + x_off, cy - 58 * k, W - 65 + x_off, cy + 58 * k], 28, fill=CORRECT + (255,))
            text_center(ld, (690 + W - 65) / 2 + x_off, cy, it["reading"], rf, WHITE)
            if s < 1:
                box = (690, int(cy - 60 * k), W - 60, int(cy + 60 * k))
                part = layer.crop(box)
                sc = max(0.05, s)
                pw, ph = max(1, int(part.width * sc)), max(1, int(part.height * sc))
                part = part.resize((pw, ph))
                img.paste(part, (int((box[0] + box[2]) / 2 - pw / 2), int(cy - ph / 2)), part)
            else:
                img.alpha_composite(layer) if img.mode == "RGBA" else img.paste(layer, (0, 0), layer)
            d = ImageDraw.Draw(img, "RGBA")
        else:
            text_center(d, kx, cy, it["word"], kf, DARK)
    # bottom
    by = top + rh * len(items) + 40
    if L_C0 <= t < L_C1:
        p = (t - L_C0) / (L_C1 - L_C0)
        d.rounded_rectangle([90, by, W - 90, by + 26], 13, fill=(255, 255, 255, 50))
        d.rounded_rectangle([90, by, 90 + (W - 180) * (1 - p), by + 26], 13, fill=ACCENT + (255,))
        left = math.ceil(L_C1 - t)
        text_center(d, W / 2, by + 100, f"あと{left}秒！ いくつ読める？", font(FONT_BLACK, 64), WHITE)
    elif t < L_C0:
        text_center(d, W / 2, by + 100, q.get("prompt", "何個読めるか数えてね！"), font(FONT_BLACK, 64), WHITE)
    elif t >= L_C1 + 0.15 + step(q) * len(items) - 0.4:
        a = pop(t, L_C1 + 0.15 + step(q) * len(items) - 0.4, 0.35)
        if a > 0:
            d.rounded_rectangle([80, by + 30, W - 80, by + 170], 70, fill=ACCENT + (255,))
            text_center(d, W / 2, by + 100, q.get("outro", "何個読めた？ コメントで教えてね！"), fit_one_line(d, q.get("outro", "何個読めた？ コメントで教えてね！"), FONT_BLACK, 58, 36, W - 220), DARK)
    else:
        text_center(d, W / 2, by + 100, "正解は…", font(FONT_BLACK, 64), WHITE)
    if q.get("note"):
        text_center(d, W / 2, H - 50, q["note"], font(FONT_BOLD, 30), (255, 255, 255, 140))
    return img

# ---------- spot ----------
S_IN, S_C0, S_C1, S_REVEAL, S_OUTRO, S_LOOP, S_END = 0.0, 0.7, 5.7, 5.9, 9.4, 10.6, 11.0

def _draw_word(d, cx, cy, word, f, colors):
    total = sum(text_w(d, ch, f) for ch in word)
    x = cx - total / 2
    for ch, c in zip(word, colors):
        b = d.textbbox((0, 0), ch, font=f)
        d.text((x - b[0], cy - (b[3] - b[1]) / 2 - b[1]), ch, font=f, fill=c)
        x += text_w(d, ch, f)
    return cx - total / 2, total

def spot_frame(t, q, bg):
    img = bg.copy()
    d = ImageDraw.Draw(img, "RGBA")
    text_center(d, W / 2, 120, q["series"], font(FONT_BOLD, 40), (255, 255, 255, 170))
    text_center(d, W / 2, 245, q["hook"], fit_one_line(d, q["hook"], FONT_BLACK, 88, 56, W - 100), ACCENT)
    text_center(d, W / 2, 350, q["prompt"], fit_one_line(d, q["prompt"], FONT_BLACK, 62, 40, W - 120), WHITE)
    items = q["items"]
    wi = q["wrong_index"]
    revealed = t >= S_REVEAL
    cw, ch_ = 470, 300
    for i, it in enumerate(items):
        a = pop(t, S_IN + 0.08 * i, 0.3)
        if a <= 0: continue
        col, row = i % 2, i // 2
        cx = W / 2 + (col - 0.5) * (cw + 40)
        cy = 640 + row * (ch_ + 40)
        shake = 0
        if revealed and i == wi:
            shake = int(14 * math.sin((t - S_REVEAL) * 50) * max(0, 1 - (t - S_REVEAL) / 0.5))
        dim = revealed and i != wi
        d.rounded_rectangle([cx - cw / 2 + shake, cy - ch_ / 2, cx + cw / 2 + shake, cy + ch_ / 2], 36,
                            fill=(246, 246, 248, 120 if dim else 255),
                            outline=(WRONG + (255,)) if revealed and i == wi else None, width=10)
        f = fit_one_line(d, it, SERIF, 120, 60, cw - 50)
        colors = [DARK + ((110,) if dim else (255,))] * len(it)
        if revealed and i == wi:
            colors[q["wrong_char"]] = WRONG
        _draw_word(d, cx + shake, cy, it, f, colors)
    by = 1340
    if S_C0 <= t < S_C1:
        p = (t - S_C0) / (S_C1 - S_C0)
        d.rounded_rectangle([90, by, W - 90, by + 26], 13, fill=(255, 255, 255, 50))
        d.rounded_rectangle([90, by, 90 + (W - 180) * (1 - p), by + 26], 13, fill=ACCENT + (255,))
        text_center(d, W / 2, by + 110, f"あと{math.ceil(S_C1 - t)}秒！", font(FONT_BLACK, 72), WHITE)
    if revealed:
        a = ease_out((t - S_REVEAL - 0.6) / 0.3)
        if a > 0:
            d.rounded_rectangle([60, by - 40, W - 60, by + 300], 30, fill=(0, 0, 0, int(150 * a)))
            text_center(d, W / 2, by + 40, q["fix"], fit_one_line(d, q["fix"], FONT_BLACK, 76, 44, W - 160),
                        CORRECT + (int(255 * a),))
            lines = q["explain"].split("\n")
            for k, line in enumerate(lines):
                text_center(d, W / 2, by + 150 + k * 80, line,
                            fit_one_line(d, line, FONT_BOLD, 52, 34, W - 160), (255, 255, 255, int(255 * a)))
    if t >= S_OUTRO:
        a = pop(t, S_OUTRO, 0.35)
        d.rounded_rectangle([80, by + 340, W - 80, by + 480], 70, fill=ACCENT + (255,))
        text_center(d, W / 2, by + 410, q.get("outro", "何秒で見つけた？ コメントで！"), font(FONT_BLACK, 58), DARK)
    return img

# ---------- common ----------
def timeline(q):
    if q["style"] == "ladder":
        return ladder_frame, L_LOOP, L_END
    return spot_frame, S_LOOP, S_END

def make_frame(t, q, bg):
    fn, t_loop, _ = timeline(q)
    if t >= t_loop:
        a = ease_out((t - t_loop) / 0.3)
        return Image.blend(fn(t_loop - 1 / FPS, q, bg).convert("RGB"), fn(0.7, q, bg).convert("RGB"), a)
    return fn(t, q, bg)

def make_audio(q, path):
    _, _, t_end = timeline(q)
    n = int(SR * t_end); out = np.zeros(n); t = np.arange(n) / SR
    chords = [[261.6, 329.6, 392.0], [220.0, 261.6, 329.6], [174.6, 220.0, 261.6], [196.0, 246.9, 293.7]]
    for k in range(int(t_end / 2) + 1):
        s0 = int(k * 2 * SR); s1 = min(n, s0 + 2 * SR); st = t[s0:s1] - k * 2
        env = np.minimum(1, st / 0.3) * np.minimum(1, (2 - st) / 0.3)
        for f in chords[k % 4]:
            out[s0:s1] += 0.035 * np.sin(2 * np.pi * f * st) * env
    def add(sec, sig):
        s0 = int(sec * SR)
        if 0 <= s0 < n: out[s0:s0 + len(sig)] += sig[: n - s0]
    add(0.0, tone(110, 0.35, 0.5, 9) + tone(165, 0.35, 0.3, 9))
    if q["style"] == "ladder":
        for i in range(int(L_C1 - L_C0)):
            add(L_C0 + i, tone(1500, 0.08, 0.35, 40))
        for i in range(len(q["items"])):
            add(L_C1 + 0.15 + step(q) * i, tone(659.3 + 90 * i, 0.4, 0.25, 6) + tone(1318.5 + 180 * i, 0.4, 0.1, 8))
    else:
        for i in range(int(S_C1 - S_C0)):
            add(S_C0 + i, tone(1500, 0.08, 0.35, 40))
        for i, f in enumerate([523.3, 659.3, 784.0, 1046.5]):
            add(S_REVEAL + i * 0.08, tone(f, 0.9, 0.22, 3))
    out *= np.minimum(1, (t_end - t) / 0.3)
    out = np.clip(out / max(1e-6, np.abs(out).max()) * 0.8, -1, 1)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR)
        w.writeframes((out * 32767).astype(np.int16).tobytes())

def make_cover(q, outpath):
    """表紙：答えの出ない冒頭の画面（読み・正解は出さない）。"""
    bg = make_background()
    fn, _, _ = timeline(q)
    img = fn(0.6, q, bg).convert("RGB")
    img.save(outpath, "JPEG", quality=88)
    print("cover", outpath)

def main(qpath, outpath):
    q = json.loads(Path(qpath).read_text(encoding="utf-8"))
    _, _, t_end = timeline(q)
    wav = Path(outpath).with_suffix(".wav")
    make_audio(q, wav)
    bg = make_background().convert("RGBA")
    proc = subprocess.Popen([
        "ffmpeg", "-y", "-loglevel", "error",
        "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
        "-i", str(wav),
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "160k", "-shortest", "-movflags", "+faststart", str(outpath)],
        stdin=subprocess.PIPE)
    for i in range(int(t_end * FPS)):
        proc.stdin.write(make_frame(i / FPS, q, bg).convert("RGB").tobytes())
    proc.stdin.close(); proc.wait()
    wav.unlink()
    print("done", outpath)
    make_cover(q, str(Path(outpath).with_name(Path(outpath).stem + "_cover.jpg")))

if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
