"""出題済みクイズをまとめた横長（16:9）の通常動画を作る。
usage: python3 make_long.py compilations/L001.json videos/L001.mp4
compilation JSON: {"title_card": ..., "subtitle": ..., "series": ..., "quizzes": ["035", "077", ...], ...}
各問題：第N問 → 8秒カウント → 正解・意味・例・由来 → 次の問題。最後に成績の目安とチャンネル登録の案内。
"""
import json, math, subprocess, sys, wave
from pathlib import Path
import numpy as np
from PIL import Image, ImageDraw, ImageFilter

import make_short as ms
from make_short import font, ease_out, pop, text_center, text_w, wrap, fit_one_line
from make_short import FONT_BLACK, FONT_BOLD, SERIF, ACCENT, CORRECT, WHITE, DIM, LABELS

W, H, FPS = 1920, 1080, 30
T_INTRO, T_OUTRO = 6.0, 12.0
# 1問の中の時刻
Q_DUR, C0, C1, REV, MEAN, ORIG = 24.0, 1.0, 9.0, 9.3, 9.9, 11.0
DARK = (25, 25, 45)


def make_background():
    g = np.linspace(0, 1, H)[:, None]
    top, bot = np.array(ms.BG_TOP), np.array(ms.BG_BOT)
    arr = np.broadcast_to((top * (1 - g) + bot * g)[:, None, :], (H, W, 3)).astype(np.uint8)
    img = Image.fromarray(arr.copy()).convert("RGBA")
    ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(ov)
    for x, y, r in [(150, 180, 220), (1800, 120, 180), (1750, 950, 260), (300, 1000, 200)]:
        d.ellipse([x - r, y - r, x + r, y + r], fill=(255, 255, 255, 10))
    return Image.alpha_composite(img, ov.filter(ImageFilter.GaussianBlur(30))).convert("RGB")


def intro_frame(t, comp, bg):
    img = bg.copy(); d = ImageDraw.Draw(img, "RGBA")
    a = pop(t, 0.1, 0.5)
    text_center(d, W / 2, 250, comp["series"], font(FONT_BOLD, 48), (255, 255, 255, 190))
    if a > 0:
        d.rounded_rectangle([260, 350, W - 260, 660], 60, fill=(255, 255, 255, int(245 * min(1, a))))
        # 2026-12-27: 長いタイトル（11字〜）が枠からはみ出したため、枠内に収まる大きさまで縮める
        size = fit_one_line(d, comp["title_card"], SERIF, 150, 80, W - 600).size
        text_center(d, W / 2, 505, comp["title_card"], font(SERIF, max(1, int(size * a))), DARK)
    b = ease_out((t - 0.9) / 0.4)
    if b > 0:
        text_center(d, W / 2 + (1 - b) * 60, 780, comp["subtitle"], font(FONT_BLACK, 84), ACCENT + (int(255 * b),))
    c = ease_out((t - 1.8) / 0.4)
    if c > 0:
        text_center(d, W / 2, 900, comp["rule"], font(FONT_BOLD, 50), (255, 255, 255, int(230 * c)))
    return img


def outro_frame(t, comp, bg):
    img = bg.copy(); d = ImageDraw.Draw(img, "RGBA")
    a = pop(t, 0.1, 0.5)
    text_center(d, W / 2, 150, "おつかれさまでした！", font(FONT_BLACK, max(1, int(96 * a))), ACCENT)
    b = ease_out((t - 0.8) / 0.4)
    if b > 0:
        text_center(d, W / 2, 280, comp.get("outro_question", f"全{len(comp['quizzes'])}問、何問読めましたか？"), font(FONT_BLACK, 66), (255, 255, 255, int(255 * b)))
        y = 360
        for i, (rng, label) in enumerate(comp["ranks"]):
            c = ease_out((t - 1.4 - i * 0.4) / 0.4)
            if c <= 0: continue
            d.rounded_rectangle([460, y, W - 460, y + 96], 48, fill=(255, 255, 255, int(40 * c)), outline=(255, 255, 255, int(110 * c)), width=3)
            text_center(d, 720, y + 48, rng, font(FONT_BLACK, 52), ACCENT + (int(255 * c),))
            text_center(d, 1240, y + 48, label, font(FONT_BLACK, 52), (255, 255, 255, int(255 * c)))
            y += 115
    e = pop(t, 3.8, 0.5)
    if e > 0:
        k = min(1, e)
        d.rounded_rectangle([260, 880, W - 260, 1000], 60, fill=ACCENT + (int(255 * k),))
        text_center(d, W / 2, 940, comp["cta"], font(FONT_BLACK, max(1, int(56 * e))), DARK)
    return img


def quiz_frame(t, idx, n_total, q, bg):
    img = bg.copy(); d = ImageDraw.Draw(img, "RGBA")
    revealed = t >= REV
    # 上部：第N問
    s = pop(t, 0.0, 0.4)
    text_center(d, 330, 95, f"第{idx}問", font(FONT_BLACK, max(1, int(96 * s))), ACCENT)
    text_center(d, 330, 165, f"全{n_total}問", font(FONT_BOLD, 36), (255, 255, 255, 170))
    # 問題カード
    a = ease_out(t / 0.35)
    cx, cy = 560, 470
    d.rounded_rectangle([cx - 420, cy - 240, cx + 420, cy + 240], 48, fill=(255, 255, 255, int(245 * a)))
    nq = len(q["question"])
    size = 300 if nq <= 2 else int(720 / nq)
    text_center(d, cx, cy - 10, q["question"], font(SERIF, size), DARK + (int(255 * a),))
    # ヒント（ショートの hook）
    if not revealed:
        text_center(d, cx, 790, q["hook"], fit_one_line(d, q["hook"], FONT_BLACK, 56, 36, 840), ACCENT)
    # 選択肢（右）
    x0, x1 = 1080, 1800
    for i, c in enumerate(q["choices"]):
        y = 230 + i * 175
        ca = ease_out((t - 0.2 - i * 0.12) / 0.3)
        if ca <= 0: continue
        is_ans = i == q["answer_index"]
        if revealed and is_ans:
            fill, txt, lab_bg = CORRECT + (255,), WHITE, (255, 255, 255, 60)
        elif revealed:
            fill, txt, lab_bg = (60, 60, 90, 200), DIM, (255, 255, 255, 25)
        else:
            fill, txt, lab_bg = (255, 255, 255, int(40 * ca)), WHITE, ACCENT + (int(255 * ca),)
        dx = (1 - ca) * 80
        d.rounded_rectangle([x0 + dx, y, x1 + dx, y + 140], 70, fill=fill, outline=(255, 255, 255, int(120 * ca)), width=3)
        d.ellipse([x0 + dx + 22, y + 22, x0 + dx + 118, y + 118], fill=lab_bg)
        text_center(d, x0 + dx + 70, y + 70, LABELS[i], font(FONT_BLACK, 52), DARK if not revealed else txt)
        text_center(d, (x0 + x1) / 2 + 5 + dx, y + 68, c, fit_one_line(d, c, FONT_BLACK, 66, 34, 430), txt)
        if revealed and is_ans:
            d.ellipse([x1 - 115, y + 30, x1 - 35, y + 110], outline=WHITE, width=10)
    # カウントダウン
    if C0 <= t < C1 + 0.2:
        remain = max(0.0, C1 - t)
        n = math.ceil(remain) if remain > 0 else 0
        rx, ry, r = 1440, 850, 90
        d.ellipse([rx - r, ry - r, rx + r, ry + r], fill=(0, 0, 0, 90))
        d.arc([rx - r, ry - r, rx + r, ry + r], -90, -90 + 360 * remain / (C1 - C0), fill=ACCENT, width=14)
        if n > 0:
            text_center(d, rx, ry - 4, str(n), font(FONT_BLACK, 100), WHITE)
    if revealed and t < MEAN + 0.3:
        s2 = pop(t, REV, 0.4)
        text_center(d, 1440, 850, "正解は…", font(FONT_BLACK, max(1, int(64 * s2))), WHITE)
    # 解説パネル
    if t >= MEAN:
        a = ease_out((t - MEAN) / 0.4)
        f_main, f_ex, f_or = font(FONT_BOLD, 44), font(FONT_BOLD, 38), font(FONT_BOLD, 38)
        main = f"{q.get('meaning_label', '意味')}：{q['answer']}（{q['meaning']}）"
        main_lines = wrap(d, main, f_main, W - 260)[:2]
        ex_lines = wrap(d, q.get("example", ""), f_ex, W - 260)[:1] if q.get("example") else []
        or_lines = wrap(d, f"{q.get('origin_label', '由来')}：{q['origin'].replace(chr(10), '')}", f_or, W - 260)[:2] if q.get("origin") else []
        ph = 36 + 60 * len(main_lines) + 54 * len(ex_lines) + (26 + 52 * len(or_lines) if or_lines else 0)
        y0 = H - 30 - ph + (1 - a) * 60
        d.rounded_rectangle([70, y0, W - 70, y0 + ph], 36, fill=(0, 0, 0, int(170 * a)))
        y = y0 + 18 + 30
        for ln in main_lines:
            text_center(d, W / 2, y, ln, f_main, (255, 255, 255, int(255 * a))); y += 60
        for ln in ex_lines:
            text_center(d, W / 2, y - 2, ln, f_ex, ACCENT + (int(255 * a),)); y += 54
        if or_lines:
            b = ease_out((t - ORIG) / 0.4)
            if b > 0:
                d.line([160, y - 18, W - 160, y - 18], fill=(255, 255, 255, int(60 * b)), width=2)
                y += 10
                for ln in or_lines:
                    text_center(d, W / 2, y, ln, f_or, (200, 220, 255, int(255 * b))); y += 52
    return img


def frame_key(t, n):
    """同じ見た目になる時刻は同じキーにして描画を使い回す（静止区間は1回だけ描く）。"""
    if t < T_INTRO:
        return ("i", min(round(t * 15), round(3.0 * 15)))
    tq = t - T_INTRO
    k = int(tq // Q_DUR)
    if k >= n:
        return ("o", min(round((t - T_INTRO - n * Q_DUR) * 15), round(5.0 * 15)))
    lt = tq - k * Q_DUR
    if 0.8 <= lt < C0: lt = 0.8
    if lt >= ORIG + 0.6: lt = ORIG + 0.6
    return ("q", k, round(lt * 15))


def render(key, comp, qs, bg):
    if key[0] == "i":
        return intro_frame(key[1] / 15, comp, bg)
    if key[0] == "o":
        return outro_frame(key[1] / 15, comp, bg)
    _, k, lt = key
    return quiz_frame(lt / 15, k + 1, len(qs), qs[k], bg)


# ---------- audio ----------
SR = 44100
def tone(freq, dur, vol=0.3, decay=6.0):
    t = np.arange(int(SR * dur)) / SR
    return vol * np.sin(2 * np.pi * freq * t) * np.exp(-decay * t)


def make_audio(path, total, n):
    N = int(SR * total)
    out = np.zeros(N)
    chords = [[261.6, 329.6, 392.0, 493.9], [220.0, 261.6, 329.6, 392.0],
              [174.6, 220.0, 261.6, 329.6], [196.0, 246.9, 293.7, 392.0]]
    seg = np.arange(2 * SR) / SR
    env = np.minimum(1, seg / 0.3) * np.minimum(1, (2 - seg) / 0.3)
    pads = [sum(0.03 * np.sin(2 * np.pi * f * seg) for f in ch) * env for ch in chords]
    for k in range(int(total / 2) + 1):
        s0 = k * 2 * SR
        if s0 >= N: break
        p = pads[k % 4]; out[s0:s0 + len(p)] += p[:N - s0]
    def add(sec, sig):
        s0 = int(sec * SR)
        if s0 >= N: return
        out[s0:s0 + len(sig)] += sig[:N - s0]
    add(0.1, tone(880, 0.4, 0.25) + tone(1320, 0.4, 0.15))
    for k in range(n):
        b = T_INTRO + k * Q_DUR
        add(b, tone(880, 0.3, 0.22) + tone(1320, 0.3, 0.12))
        for i in range(int(C1 - C0)):
            add(b + C0 + i, tone(1500, 0.06, 0.18, 40))
        for i, f in enumerate([523.3, 659.3, 784.0, 1046.5]):
            add(b + REV + i * 0.08, tone(f, 0.9, 0.22, 3))
    add(T_INTRO + n * Q_DUR + 0.1, sum(tone(f, 1.2, 0.18, 2) for f in [523.3, 659.3, 784.0]))
    t = np.arange(N) / SR
    out *= np.minimum(1, (total - t) / 1.0)
    out = np.clip(out / max(1e-6, np.abs(out).max()) * 0.8, -1, 1)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR)
        w.writeframes((out * 32767).astype(np.int16).tobytes())


def chapters(comp, qs):
    def mmss(s):
        s = int(s); return f"{s // 60}:{s % 60:02d}"
    lines = ["0:00 オープニング"]
    for k, q in enumerate(qs):
        lines.append(f"{mmss(T_INTRO + k * Q_DUR)} 第{k + 1}問 {q['question']}")
    lines.append(f"{mmss(T_INTRO + len(qs) * Q_DUR)} 結果発表")
    return "\n".join(lines)


def make_cover(comp, qs, outpath):
    """一覧に出す表紙（16:9・1280x720）。タイトルと、出題する問題を3つ（答えは出さない）並べる。"""
    bg = make_background()
    img = bg.copy(); d = ImageDraw.Draw(img, "RGBA")
    text_center(d, W / 2, 95, comp["series"], font(FONT_BOLD, 52), (255, 255, 255, 200))
    d.rounded_rectangle([170, 160, W - 170, 470], 60, fill=(255, 255, 255, 250))
    tf = fit_one_line(d, comp["title_card"], SERIF, 190, 90, W - 440)
    text_center(d, W / 2, 315, comp["title_card"], tf, DARK)
    text_center(d, W / 2, 570, comp["subtitle"], font(FONT_BLACK, 110), ACCENT)
    samples = [q["question"].replace("\n", "") for q in qs[:3]]
    cw, gap = 480, 60
    x0 = (W - (cw * 3 + gap * 2)) / 2
    for i, s in enumerate(samples):
        x = x0 + i * (cw + gap)
        d.rounded_rectangle([x, 690, x + cw, 900], 36, fill=(255, 255, 255, 40), outline=(255, 255, 255, 120), width=4)
        f = fit_one_line(d, s, SERIF, 110, 50, cw - 60)
        text_center(d, x + cw / 2, 795, s, f, WHITE)
    text_center(d, W / 2, 990, "全問わかったら天才！", font(FONT_BLACK, 64), WHITE)
    img.convert("RGB").resize((1280, 720), Image.LANCZOS).save(outpath, "JPEG", quality=90)
    print("cover", outpath)


def main(cpath, outpath):
    comp = json.loads(Path(cpath).read_text(encoding="utf-8"))
    qs = [json.loads(Path(f"quizzes/{n}.json").read_text(encoding="utf-8")) for n in comp["quizzes"]]
    n = len(qs)
    total = T_INTRO + n * Q_DUR + T_OUTRO
    wav = Path(outpath).with_suffix(".wav")
    make_audio(wav, total, n)
    bg = make_background()
    proc = subprocess.Popen([
        "ffmpeg", "-y", "-loglevel", "error",
        "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
        "-i", str(wav),
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "22", "-tune", "stillimage", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "128k", "-shortest", "-movflags", "+faststart", str(outpath)],
        stdin=subprocess.PIPE)
    last_key, last = None, None
    for i in range(int(total * FPS)):
        key = frame_key(i / FPS, n)
        if key != last_key:
            last = render(key, comp, qs, bg).convert("RGB").tobytes(); last_key = key
        proc.stdin.write(last)
    proc.stdin.close(); proc.wait()
    wav.unlink()
    print("done", outpath, f"{total:.1f}s")
    print(chapters(comp, qs))
    make_cover(comp, qs, str(Path(outpath).with_name(Path(outpath).stem + "_cover.jpg")))


if __name__ == "__main__":
    if sys.argv[1] == "--cover":   # 表紙だけ作る：python3 make_long.py --cover compilations/L001.json videos/L001_cover.jpg
        c = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
        make_cover(c, [json.loads(Path(f"quizzes/{n}.json").read_text(encoding="utf-8")) for n in c["quizzes"]], sys.argv[3])
    else:
        main(sys.argv[1], sys.argv[2])
