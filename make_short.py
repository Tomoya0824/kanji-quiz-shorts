"""漢字3択クイズのショート動画を quiz.json から生成する。
usage: python3 make_short.py quiz.json out.mp4
"""
import json, math, subprocess, sys, wave
from pathlib import Path
import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageFilter

W, H, FPS = 1080, 1920, 30
# 0秒目から問題を全部見せる → 3秒カウント → 答え・意味・由来 → CTA → 冒頭の画面に戻してループ
T_HOOK, T_COUNT0, T_COUNT1, T_REVEAL, T_CTA, T_LOOP, T_END = 0.0, 1.2, 4.2, 4.5, 9.5, 11.9, 12.4
FONT_BLACK = "/usr/share/fonts/opentype/noto/NotoSansCJK-Black.ttc"
FONT_BOLD = "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"
SERIF = "/usr/share/fonts/opentype/noto/NotoSerifCJK-Bold.ttc"

BG_TOP, BG_BOT = (18, 24, 54), (40, 22, 70)
ACCENT = (255, 196, 61)
CORRECT = (52, 199, 120)
WHITE = (255, 255, 255)
DIM = (120, 120, 150)
LABELS = ["A", "B", "C"]
WRONG = (235, 70, 80)
# 実験 E1（experiments.md）：q["anim"] == "eliminate" のとき、不正解を1つずつ消してから正解を出す
ANIM = False
T_ELIM = (4.0, 5.5)   # 不正解を消す時刻
T_DRUM = 5.9          # 「正解は…」でためる
# 実験 E3（experiments.md）：q["ending"] == "loop" のとき、フォロー誘導の帯を出さずに約11.0秒で冒頭へつなぐ
ENDING = None

_fonts = {}
def font(path, size, index=0):
    size = max(1, int(size))
    k = (path, size)
    if k not in _fonts:
        _fonts[k] = ImageFont.truetype(path, size, index=index)
    return _fonts[k]

def ease_out(x):
    x = max(0.0, min(1.0, x))
    return 1 - (1 - x) ** 3

def pop(t, start, dur=0.35):
    x = (t - start) / dur
    if x <= 0: return 0.0
    if x >= 1: return 1.0
    return 1 + 2.7 * (x - 1) ** 3 + 1.7 * (x - 1) ** 2  # back-ease

def make_background():
    g = np.linspace(0, 1, H)[:, None]
    top, bot = np.array(BG_TOP), np.array(BG_BOT)
    arr = (top * (1 - g) + bot * g)[:, :, None].repeat(1, 2)
    arr = np.broadcast_to((top * (1 - g) + bot * g)[:, None, :], (H, W, 3)).astype(np.uint8)
    img = Image.fromarray(arr.copy()).convert("RGBA")
    ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(ov)
    for x, y, r in [(80, 300, 220), (1000, 120, 160), (980, 1500, 260), (60, 1800, 180)]:
        d.ellipse([x - r, y - r, x + r, y + r], fill=(255, 255, 255, 10))
    return Image.alpha_composite(img, ov.filter(ImageFilter.GaussianBlur(30))).convert("RGB")

def text_center(d, cx, cy, s, f, fill):
    b = d.textbbox((0, 0), s, font=f)
    d.text((cx - (b[2] - b[0]) / 2 - b[0], cy - (b[3] - b[1]) / 2 - b[1]), s, font=f, fill=fill)

def frame(t, q, bg):
    if t >= T_LOOP:  # 最後は冒頭の画面に戻してループ再生を自然にする
        a = ease_out((t - T_LOOP) / 0.3)
        return Image.blend(_frame(T_LOOP - 1 / FPS, q, bg), _frame(0.0, q, bg), a)
    return _frame(t, q, bg)

def text_w(d, s, f):
    b = d.textbbox((0, 0), s, font=f)
    return b[2] - b[0]

def wrap(d, text, f, maxw):
    """文字単位で折り返す（日本語向け）。"""
    lines, cur = [], ""
    for ch in text:
        if ch == "\n":
            lines.append(cur); cur = ""; continue
        if cur and text_w(d, cur + ch, f) > maxw and ch not in "、。，．？！?!」』）)ー〜…":
            lines.append(cur); cur = ch
        else:
            cur += ch
    if cur: lines.append(cur)
    return lines

def fit_one_line(d, text, path, start, minimum, maxw):
    size = start
    while size > minimum and text_w(d, text, font(path, size)) > maxw:
        size -= 2
    return font(path, size)

def _frame(t, q, bg):
    img = bg.copy()
    d = ImageDraw.Draw(img, "RGBA")
    revealed = q.get("reveal", True) and t >= T_REVEAL
    endcard = (not q.get("reveal", True)) and t >= T_COUNT1
    style = q.get("style", "kanji")  # kanji: 大きな語を1つ / text: 文章の問題

    # series label & hook
    text_center(d, W / 2, 130, q["series"], font(FONT_BOLD, 40), (255, 255, 255, 170))
    text_center(d, W / 2, 270, q["hook"], fit_one_line(d, q["hook"], FONT_BLACK, 84, 56, W - 120), ACCENT)

    # question card (y 380-900)
    cy = 640
    if ANIM and t < 0.45:  # 冒頭：カードがドンと落ちてくる
        layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        _card(ImageDraw.Draw(layer, "RGBA"), q, style, cy)
        sc = 1 + 0.1 * (1 - pop(t, 0.0, 0.45)) if t > 0 else 1.1
        box = (int(W / 2 - 430), int(cy - 280), int(W / 2 + 430), int(cy + 280))
        part = layer.crop(box)
        nw, nh = int(part.width * sc), int(part.height * sc)
        part = part.resize((nw, nh))
        shake = int(10 * math.sin(t * 60) * max(0, 1 - t / 0.45))
        img.paste(part, (int(W / 2 - nw / 2) + shake, int(cy - nh / 2)), part)
        d = ImageDraw.Draw(img, "RGBA")
    else:
        _card(d, q, style, cy)
    _choices_and_rest(img, d, t, q, revealed, endcard, style)
    return img

def _card(d, q, style, cy):
    d.rounded_rectangle([W / 2 - 410, cy - 260, W / 2 + 410, cy + 260], 48, fill=(255, 255, 255, 245))
    if style == "kanji":
        n = len(q["question"])
        size = 300 if n <= 2 else int(640 / n)
        text_center(d, W / 2, cy - 10, q["question"], font(SERIF, size), (25, 25, 45))
    else:
        for size in range(78, 42, -4):
            f = font(FONT_BLACK, size)
            lines = wrap(d, q["question"], f, 720)
            lh = int(size * 1.4)
            if len(lines) * lh <= 440:
                break
        y = cy - len(lines) * lh / 2 + lh / 2
        for ln in lines:
            text_center(d, W / 2, y, ln, f, (25, 25, 45)); y += lh

def _elim_index(q):
    wrong = [i for i in range(len(q["choices"])) if i != q["answer_index"]]
    return q.get("eliminate_order", wrong)

def _choices_and_rest(img, d, t, q, revealed, endcard, style):
    # choices
    x0, x1 = 120, W - 120
    elim = _elim_index(q) if ANIM else []
    for i, c in enumerate(q["choices"]):
        y = 1060 + i * 170
        is_ans = i == q["answer_index"]
        dx = 0
        if ANIM:
            dx = int((1 - ease_out((t - 0.08 * i) / 0.35)) * 260) if t > 0 else 260
        gone = ANIM and i in elim and t >= T_ELIM[elim.index(i)]
        if gone:
            te = T_ELIM[elim.index(i)]
            dx += int(14 * math.sin((t - te) * 50) * max(0, 1 - (t - te) / 0.35))
        xa, xb = x0 + dx, x1 + dx
        if revealed and is_ans:
            fill, txt, lab_bg = CORRECT + (255,), WHITE, (255, 255, 255, 60)
        elif revealed:
            fill, txt, lab_bg = (60, 60, 90, 200), DIM, (255, 255, 255, 25)
        else:
            fill, txt, lab_bg = (255, 255, 255, 40), WHITE, ACCENT + (255,)
        if gone:
            fill, txt, lab_bg = (60, 60, 90, 200), DIM, (255, 255, 255, 25)
        d.rounded_rectangle([xa, y, xb, y + 140], 70, fill=fill, outline=(255, 255, 255, 120), width=3)
        d.ellipse([xa + 22, y + 22, xa + 118, y + 118], fill=lab_bg)
        text_center(d, xa + 70, y + 70, LABELS[i], font(FONT_BLACK, 52), (25, 25, 45) if not (revealed or gone) else txt)
        text_center(d, W / 2 + 10 + dx, y + 68, c, fit_one_line(d, c, FONT_BLACK, 64, 34, 560), txt)  # 右端の正解マル(x1-115〜)と重ならない幅
        if gone:  # 赤い×がポンと押される
            s3 = pop(t, T_ELIM[elim.index(i)], 0.3)
            r = 44 * s3
            cx, cyy = xb - 75, y + 70
            d.line([cx - r, cyy - r, cx + r, cyy + r], fill=WRONG + (255,), width=16)
            d.line([cx - r, cyy + r, cx + r, cyy - r], fill=WRONG + (255,), width=16)
            d.line([xa + 140, y + 70, xb - 140, y + 70], fill=WRONG + (200,), width=6)
        if revealed and is_ans:
            s3 = pop(t, T_REVEAL, 0.35) if ANIM else 1
            r = 40 * s3
            cx, cyy = xb - 75, y + 70
            d.ellipse([cx - r, cyy - r, cx + r, cyy + r], outline=WHITE, width=10)

    # 答える前にコメントを促す
    if not revealed and not endcard:
        text_center(d, W / 2, 1835, "A・B・C どれ？ コメントで答えてね！", font(FONT_BLACK, 50), ACCENT)

    # countdown ring
    if T_COUNT0 <= t < T_COUNT1 + 0.2 and not endcard:
        remain = max(0.0, T_COUNT1 - t)
        n = math.ceil(remain) if remain > 0 else 0
        cx, ccy, r = W / 2, 1640, 95
        d.ellipse([cx - r, ccy - r, cx + r, ccy + r], fill=(0, 0, 0, 90))
        frac = remain / (T_COUNT1 - T_COUNT0)
        d.arc([cx - r, ccy - r, cx + r, ccy + r], -90, -90 + 360 * frac, fill=ACCENT, width=14)
        if n > 0:
            bump = 1 + 0.25 * max(0, (n - remain) - 0.75) * 4
            text_center(d, cx, ccy - 4, str(n), font(FONT_BLACK, int(110 * bump)), WHITE)

    # reveal panel: 意味（必須）・例（任意）・由来/解説（任意）
    if revealed:
        a = ease_out((t - T_REVEAL - 0.4) / 0.4)
        if a > 0:
            example = q.get("example", "")
            extra = q.get("origin", "")
            big = q.get("origin_size") == "big"  # 実験 E5（2027-01-01〜）：由来・解説の行を大きく
            f_main, f_ex, f_extra = font(FONT_BOLD, 42), font(FONT_BOLD, 38), font(FONT_BOLD, 42 if big else 36)
            lh_x, pmax = (54, 410) if big else (46, 345)
            main_lines = wrap(d, f"{q.get('meaning_label', '意味')}：{q['meaning']}", f_main, W - 200)[:2]
            ex_lines = wrap(d, example, f_ex, W - 200)[:1] if example else []
            label = q.get("origin_label", "由来")
            extra_lines = wrap(d, f"{label}：{extra}", f_extra, W - 200) if extra else []
            room = pmax - 40 - 58 * len(main_lines) - 54 * len(ex_lines) - (30 if extra_lines else 0)
            extra_lines = extra_lines[:max(0, room // lh_x)]
            ph = 40 + 58 * len(main_lines) + 54 * len(ex_lines) + (30 + lh_x * len(extra_lines) if extra_lines else 0)
            y0 = 1555 + (1 - a) * 80
            d.rounded_rectangle([70, y0, W - 70, y0 + ph], 36, fill=(0, 0, 0, int(150 * a)))
            y = y0 + 20 + 29
            for ln in main_lines:
                text_center(d, W / 2, y, ln, f_main, (255, 255, 255, int(255 * a))); y += 58
            for ln in ex_lines:
                text_center(d, W / 2, y - 2, ln, f_ex, ACCENT + (int(255 * a),)); y += 54
            if extra_lines:
                b = ease_out((t - T_REVEAL - (0.8 if ANIM else 1.6)) / 0.4)  # 由来・解説は少し後に出す
                if b > 0:
                    d.line([140, y - 22, W - 140, y - 22], fill=(255, 255, 255, int(60 * b)), width=2)
                    y += 8
                    for ln in extra_lines:
                        text_center(d, W / 2, y, ln, f_extra, (200, 220, 255, int(255 * b))); y += lh_x
        s2 = pop(t, T_REVEAL, 0.4)
        if s2 > 0 and t < T_CTA:
            text_center(d, W / 2, 985, "正解！" if ANIM else "正解は…", font(FONT_BLACK, int((72 if ANIM else 60) * s2) or 1), CORRECT if ANIM else WHITE)

    # 消去法の途中のひとこと
    if ANIM and not revealed and t >= T_ELIM[0]:
        if t < T_DRUM:
            s2 = pop(t, T_ELIM[0], 0.35)
            text_center(d, W / 2, 985, "ちがう答えを消していくと…", font(FONT_BLACK, max(1, int(56 * s2))), WHITE)
        else:
            s2 = pop(t, T_DRUM, 0.35)
            dots = "…" * (1 + int((t - T_DRUM) * 3) % 3)
            text_center(d, W / 2, 985, "正解は" + dots, font(FONT_BLACK, max(1, int(64 * s2))), ACCENT)

    # 答えを見せない終わり方：コメントで答えてもらう
    if endcard:
        a = pop(t, T_COUNT1, 0.4)
        y0 = 1545 + (1 - min(1, a)) * 60
        d.rounded_rectangle([60, y0, W - 60, y0 + 330], 44, fill=ACCENT + (int(255 * min(1, a)),))
        text_center(d, W / 2, y0 + 80, "答えをコメントで教えて！", font(FONT_BLACK, max(1, int(70 * a))), (25, 25, 45))
        text_center(d, W / 2, y0 + 175, "A・B・C どれだと思う？", font(FONT_BLACK, max(1, int(52 * a))), (25, 25, 45))
        text_center(d, W / 2, y0 + 262, q.get("cta", ""), font(FONT_BOLD, max(1, int(42 * a))), (60, 50, 20))

    # CTA
    if q.get("reveal", True) and t >= T_CTA:
        s2 = pop(t, T_CTA, 0.4)
        d.rounded_rectangle([60, 920, W - 60, 1040], 40, fill=ACCENT + (int(255 * min(1, s2)),))
        text_center(d, W / 2, 980, q["cta"], font(FONT_BLACK, int(58 * max(s2, 0.01))), (25, 25, 45))

# ---------- audio ----------
SR = 44100
def tone(freq, dur, vol=0.3, decay=6.0):
    t = np.arange(int(SR * dur)) / SR
    return vol * np.sin(2 * np.pi * freq * t) * np.exp(-decay * t)

def make_audio(path):
    n = int(SR * T_END)
    out = np.zeros(n)
    t = np.arange(n) / SR
    # soft pad loop: Cmaj7 -> Am7 -> Fmaj7 -> G (2s each)
    chords = [[261.6, 329.6, 392.0, 493.9], [220.0, 261.6, 329.6, 392.0],
              [174.6, 220.0, 261.6, 329.6], [196.0, 246.9, 293.7, 392.0]]
    for k in range(int(T_END / 2) + 1):
        s0 = int(k * 2 * SR); s1 = min(n, s0 + 2 * SR)
        seg_t = t[s0:s1] - k * 2
        env = np.minimum(1, seg_t / 0.3) * np.minimum(1, (2 - seg_t) / 0.3)
        for f in chords[k % 4]:
            out[s0:s1] += 0.035 * np.sin(2 * np.pi * f * seg_t) * env
    # bass pulse
    for k in range(int(T_END * 2)):
        s0 = int(k * 0.5 * SR)
        b = tone(chords[(k // 4) % 4][0] / 2, 0.4, 0.12, 8)
        out[s0:s0 + len(b)] += b[: n - s0]
    def add(sec, sig):
        s0 = int(sec * SR)
        if s0 >= n: return
        out[s0:s0 + len(sig)] += sig[: n - s0]
    add(T_HOOK + 0.1, tone(880, 0.3, 0.25) + tone(1320, 0.3, 0.15))
    for i in range(int(round(T_COUNT1 - T_COUNT0))):  # countdown ticks
        add(T_COUNT0 + i, tone(1500, 0.08, 0.35, 40))
    if ANIM:
        add(0.0, tone(110, 0.35, 0.5, 9) + tone(165, 0.35, 0.3, 9))  # 冒頭のドン
        for te in T_ELIM:  # ブー
            tt = np.arange(int(SR * 0.3)) / SR
            add(te, 0.25 * np.sign(np.sin(2 * np.pi * 140 * tt)) * np.exp(-6 * tt))
        k = 0.0
        while T_DRUM + k < T_REVEAL - 0.05:  # ドラムロール（だんだん速く）
            add(T_DRUM + k, tone(220, 0.06, 0.25, 50))
            k += max(0.05, 0.16 - 0.08 * k)
    for i, f in enumerate([523.3, 659.3, 784.0, 1046.5]):  # reveal chime
        add(T_REVEAL + i * 0.08, tone(f, 0.9, 0.22, 3))
    add(T_CTA, tone(988, 0.25, 0.2) + tone(1318, 0.25, 0.15))
    fade = np.minimum(1, (T_END - t) / 0.3)
    out *= fade
    out = np.clip(out / max(1e-6, np.abs(out).max()) * 0.8, -1, 1)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR)
        w.writeframes((out * 32767).astype(np.int16).tobytes())

def set_timings(reveal, anim=False):
    global T_HOOK, T_COUNT0, T_COUNT1, T_REVEAL, T_CTA, T_LOOP, T_END
    if anim and ENDING == "loop":   # 実験 E3：フォロー誘導の帯なし・解説を読み終えたらすぐ冒頭へ
        T_HOOK, T_COUNT0, T_COUNT1, T_REVEAL, T_CTA, T_LOOP, T_END = 0.0, 0.8, 3.8, 7.3, 99.0, 10.6, 11.0
    elif anim:     # 実験 E1：3秒カウント → 不正解を1つずつ消す → ためて正解（約7.3秒）→ 解説 → ループ
        T_HOOK, T_COUNT0, T_COUNT1, T_REVEAL, T_CTA, T_LOOP, T_END = 0.0, 0.8, 3.8, 7.3, 10.3, 11.6, 12.0
    elif reveal:   # 答えを動画内で発表する（旧形式）
        T_HOOK, T_COUNT0, T_COUNT1, T_REVEAL, T_CTA, T_LOOP, T_END = 0.0, 1.2, 4.2, 4.5, 10.5, 12.9, 13.4
    else:        # 答えは見せず、コメントで答えてもらう（標準）
        T_HOOK, T_COUNT0, T_COUNT1, T_REVEAL, T_CTA, T_LOOP, T_END = 0.0, 0.8, 5.8, 99.0, 5.8, 8.3, 8.8

def make_cover(q, outpath):
    """チャンネルの一覧に出す表紙（9:16）。答えが分からない問題画面に「答えは動画で」を重ねる。"""
    global ANIM
    ANIM = False
    set_timings(True, False)
    bg = make_background()
    img = _frame(0.0, q, bg)
    img.paste(bg.crop((0, 1560, W, H)), (0, 1560))  # 下の案内文を消して大きなバッジに
    d = ImageDraw.Draw(img, "RGBA")
    d.rounded_rectangle([110, 1600, W - 110, 1760], 80, fill=ACCENT + (255,))
    text_center(d, W / 2, 1680, "答えは動画で！", font(FONT_BLACK, 84), (25, 25, 45))
    text_center(d, W / 2, 1835, "A・B・C どれ？", font(FONT_BLACK, 56), WHITE)
    img.convert("RGB").save(outpath, "JPEG", quality=88)
    print("cover", outpath)

def cover_path(outpath):
    return str(Path(outpath).with_name(Path(outpath).stem + "_cover.jpg"))

def main(qpath, outpath):
    q = json.loads(Path(qpath).read_text(encoding="utf-8"))
    global ANIM, ENDING
    ANIM = q.get("anim") == "eliminate" and q.get("reveal", True)
    ENDING = q.get("ending")
    set_timings(q.get("reveal", True), ANIM)
    wav = Path(outpath).with_suffix(".wav")
    make_audio(wav)
    bg = make_background()
    total = int(T_END * FPS)
    proc = subprocess.Popen([
        "ffmpeg", "-y", "-loglevel", "error",
        "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
        "-i", str(wav),
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "160k", "-shortest", "-movflags", "+faststart", str(outpath)],
        stdin=subprocess.PIPE)
    for i in range(total):
        proc.stdin.write(frame(i / FPS, q, bg).convert("RGB").tobytes())
    proc.stdin.close(); proc.wait()
    wav.unlink()
    print("done", outpath)
    make_cover(q, cover_path(outpath))  # 一覧用の表紙も一緒に作る（Apps Script が投稿後に設定する）

if __name__ == "__main__":
    if sys.argv[1] == "--cover":  # 表紙だけ作る：python3 make_short.py --cover quiz.json out_cover.jpg
        make_cover(json.loads(Path(sys.argv[2]).read_text(encoding="utf-8")), sys.argv[3])
    else:
        main(sys.argv[1], sys.argv[2])
