#!/usr/bin/env python3
"""Render a prompt film from a storyboard (see references/storyboard.md).

  render.py storyboard.json [--out film.mp4] [--preview]

Each prompt is typed out on a chat card over a blurred glimpse of the project; then the card shrinks
to a chip in the corner and what the prompt produced fills the screen. Narration from voice.py
(vo/manifest.json next to the storyboard), optional music ducked under it, soft key clicks while
typing, loudness -14 LUFS. Also writes <out>.srt (the narration as subtitles) and <out>-sheet.jpg
(one frame from every scene, for checking the film without watching it).
"""
import argparse, json, math, random, struct, subprocess, sys, wave
from array import array
from pathlib import Path
from PIL import Image, ImageDraw, ImageFilter, ImageFont

FONT_DIRS = ['/System/Library/Fonts', '/Library/Fonts', '/usr/share/fonts/truetype/dejavu']
LABELS = {
    'sv': {'prompt': 'PROMPT {n} AV {total}', 'prompts': 'PROMPT {a}–{b} AV {total}', 'mid': 'SKICKAD MEDAN {agent} ARBETADE'},
    'en': {'prompt': 'PROMPT {n} OF {total}', 'prompts': 'PROMPTS {a}–{b} OF {total}', 'mid': 'SENT WHILE {agent} WAS WORKING'},
}


def hexrgb(h):
    h = h.lstrip('#')
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def ease(t):
    t = max(0.0, min(1.0, t))
    return 1 - (1 - t) ** 3


class Fonts:
    def __init__(self):
        self.cache = {}

    def get(self, kind, size, weight='Regular'):
        key = (kind, size, weight)
        if key in self.cache:
            return self.cache[key]
        names = {'sans': ['SFNS.ttf', 'HelveticaNeue.ttc', 'Helvetica.ttc', 'DejaVuSans.ttf'],
                 'mono': ['SFNSMono.ttf', 'Menlo.ttc', 'DejaVuSansMono.ttf'],
                 'italic': ['SFNSItalic.ttf', 'DejaVuSans-Oblique.ttf', 'SFNS.ttf', 'DejaVuSans.ttf']}[kind]
        font = None
        for n in names:
            for d in FONT_DIRS:
                p = Path(d) / n
                if p.exists():
                    try:
                        font = ImageFont.truetype(str(p), size)
                        try:
                            font.set_variation_by_name(weight)
                        except Exception:
                            pass
                        break
                    except OSError:
                        continue
            if font:
                break
        self.cache[key] = font or ImageFont.load_default()
        return self.cache[key]


def wrap(text, font, width):
    lines = []
    for para in text.split('\n'):
        words, cur = para.split(' '), ''
        for w in words:
            cand = (cur + ' ' + w) if cur else w
            if font.getlength(cand) <= width:
                cur = cand
                continue
            if cur:
                lines.append(cur)
            while font.getlength(w) > width:  # a word longer than the line
                k = max(1, int(len(w) * width / font.getlength(w)))
                lines.append(w[:k])
                w = w[k:]
            cur = w
        lines.append(cur)
    return lines


class Film:
    def __init__(self, sb, root, preview):
        self.sb, self.root = sb, root
        self.S = 0.5 if preview else 1.0
        self.W, self.H = int(1920 * self.S), int(1080 * self.S)
        self.fps = 15 if preview else int(sb.get('fps', 30))
        self.accent = hexrgb(sb.get('accent', '#d97757'))
        self.pixel = bool(sb.get('pixelArt', False))
        self.lang = sb.get('lang', 'sv')
        self.labels = {**LABELS.get(self.lang, LABELS['en']), **sb.get('labels', {})}
        self.agent = str(sb.get('agent', 'Claude'))  # who was working; a scene or message can say otherwise
        self.f = Fonts()
        self.img_cache, self.layer_cache = {}, {}
        man = root / 'vo' / 'manifest.json'
        self.vo = json.loads(man.read_text()) if man.exists() else {}
        if not self.vo:
            print('Obs: ingen vo/manifest.json, filmen blir utan speaker (kör voice.py först).', file=sys.stderr)
        self.cps = float(sb.get('typingSpeed', 30))
        self.xfade = 0.4
        self.base = self.gradient()
        self.plan()

    def px(self, v):
        return int(round(v * self.S))

    # ---- assets ---------------------------------------------------------------------------------

    def load(self, src):
        if src not in self.img_cache:
            p = Path(src)
            p = p if p.is_absolute() else self.root / p
            self.img_cache[src] = Image.open(p).convert('RGB')
        return self.img_cache[src]

    def source(self, spec):
        im = self.load(spec['src'])
        c = spec.get('crop')
        if c:
            x, y, w, h = c
            if max(c) <= 1.0:  # fractions of the image
                x, y, w, h = x * im.width, y * im.height, w * im.width, h * im.height
            im = im.crop((int(x), int(y), int(x + w), int(y + h)))
        return im

    def resample(self, spec, factor):
        pix = spec.get('pixel', self.pixel)
        return Image.NEAREST if (pix and factor >= 1.5) else Image.LANCZOS

    def gradient(self):
        top, bot = (20, 19, 26), (34, 30, 40)
        g = Image.new('RGB', (1, 256))
        for y in range(256):
            t = y / 255
            g.putpixel((0, y), tuple(int(top[i] + (bot[i] - top[i]) * t) for i in range(3)))
        return g.resize((self.W, self.H), Image.BILINEAR)

    def blurred(self, spec, dim=0.38):
        key = ('blur', json.dumps(spec, sort_keys=True), dim)
        if key not in self.layer_cache:
            im = self.source(spec)
            r = max(self.W / im.width, self.H / im.height)
            w, h = int(im.width * r), int(im.height * r)
            im = im.resize((max(1, w // 10), max(1, h // 10)), Image.BILINEAR)
            im = im.crop(((im.width - self.W // 10) // 2, (im.height - self.H // 10) // 2,
                          (im.width - self.W // 10) // 2 + self.W // 10, (im.height - self.H // 10) // 2 + self.H // 10))
            im = im.filter(ImageFilter.GaussianBlur(3)).resize((self.W, self.H), Image.BILINEAR)
            self.layer_cache[key] = Image.blend(Image.new('RGB', im.size, (10, 10, 14)), im, dim)
        return self.layer_cache[key]

    def picture(self, spec):
        """Returns (mode, image): 'cover' = a 16:9-ish image enlarged to fill the frame with room to zoom;
        'contain' = any other shape, scaled to fit, with rounded corners and a shadow."""
        key = ('pic', json.dumps(spec, sort_keys=True))
        if key in self.layer_cache:
            return self.layer_cache[key]
        im = self.source(spec)
        aspect = im.width / im.height
        fit = spec.get('fit') or ('cover' if abs(aspect - 16 / 9) < 0.12 else 'contain')
        Z = 1.08
        if fit == 'cover':
            r = max(self.W / im.width, self.H / im.height) * Z
            out = im.resize((int(im.width * r + 0.5), int(im.height * r + 0.5)), self.resample(spec, r))
            res = ('cover', out)
        else:
            m = self.px(70)
            r = min((self.W - 2 * m) / im.width, (self.H - 2 * m - self.px(30)) / im.height) * 1.04
            w, h = int(im.width * r), int(im.height * r)
            fg = im.resize((w, h), self.resample(spec, r)).convert('RGBA')
            mask = Image.new('L', (w, h), 0)
            ImageDraw.Draw(mask).rounded_rectangle((0, 0, w - 1, h - 1), self.px(18), fill=255)
            fg.putalpha(mask)
            pad = self.px(40)
            sh = Image.new('RGBA', (w + 2 * pad, h + 2 * pad), (0, 0, 0, 0))
            ImageDraw.Draw(sh).rounded_rectangle((pad, pad + self.px(10), pad + w, pad + h + self.px(10)), self.px(18), fill=(0, 0, 0, 170))
            sh = sh.filter(ImageFilter.GaussianBlur(self.px(18)))
            sh.alpha_composite(fg, (pad, pad))
            res = ('contain', sh)
        self.layer_cache[key] = res
        return res

    # ---- timeline -------------------------------------------------------------------------------

    def plan(self):
        t, last_visual = 0.0, None
        self.items = []
        prompt_scenes = [i for i, s in enumerate(self.sb['scenes']) if s.get('type') == 'prompt']
        self.prompt_index = {i: k for k, i in enumerate(prompt_scenes)}
        self.total_prompts = self.sb.get('totalPrompts') or len(prompt_scenes)
        for i, sc in enumerate(self.sb['scenes']):
            vo = self.vo.get(str(i))
            vd = vo['duration'] if vo else 0.0
            typ = sc.get('type', 'prompt')
            imgs = sc.get('images') or ([{'src': sc['image']}] if sc.get('image') and typ in ('prompt', 'images') else [])
            it = {'i': i, 'sc': sc, 'type': typ, 'imgs': imgs, 'vo': vo}
            if typ == 'prompt':
                msgs = sc['prompt'] if isinstance(sc['prompt'], list) else [{'n': sc.get('n'), 'when': sc.get('when'), 'text': sc.get('display') or sc['prompt'], 'midTurn': sc.get('midTurn'), 'agent': sc.get('agent'), 'translation': sc.get('translation')}]
                it['msgs'] = msgs
                chars = sum(len(m['text']) for m in msgs)
                typing = min(4.5 if len(msgs) > 1 else 3.2, max(0.7, chars / self.cps))
                it['typing'] = typing
                it['card_end'] = 0.35 + typing + float(sc.get('hold', 0.9)) + (0.7 if sc.get('result') else 0)
                say_at = sc.get('sayAt', 0.5)
                it['say_at'] = it['card_end'] - 0.2 if say_at == 'result' else float(say_at)
                img_min = 2.4 * len(imgs)
                dur = max(it['card_end'] + img_min, it['say_at'] + vd + 0.6, float(sc.get('min', 0)), it['card_end'] + 0.8)
                it['bg'] = imgs[0] if imgs else last_visual
                self.layout_card(it)
            else:
                it['say_at'] = float(sc.get('sayAt', 0.6))
                it['card_end'] = 0.0
                base = 5.0 if typ in ('title', 'end') else 2.6 * max(1, len(imgs))
                dur = max(base, it['say_at'] + vd + (1.4 if typ == 'end' else 0.6), float(sc.get('min', 0)))
                it['bg'] = sc.get('image') and {'src': sc['image']} or last_visual
            if imgs:
                last_visual = imgs[-1]
            it['start'], it['dur'] = t, dur
            t += dur - self.xfade
            self.items.append(it)
        self.duration = t + self.xfade

    # ---- the chat card --------------------------------------------------------------------------

    def layout_card(self, it):
        chars = sum(len(m['text']) for m in it['msgs'])
        size = 66 if chars <= 50 else 56 if chars <= 110 else 46 if chars <= 220 else 38 if chars <= 420 else 32
        it['font'] = self.f.get('mono', self.px(size), 'Medium')
        cw = self.px(1440)
        inner = cw - self.px(64 * 2 + 50)
        lines = []  # (message index, line text, start char offset in the typing stream)
        off = 0
        for k, m in enumerate(it['msgs']):
            for ln in wrap(m['text'], it['font'], inner):
                lines.append((k, ln, off))
                off += len(ln) + 1
        it['lines'], it['chars'] = lines, off
        lh = int(self.px(size) * 1.32)
        extra = (len(it['msgs']) - 1) * self.px(46) if len(it['msgs']) > 1 else 0
        # Optional translation under each message, for viewers who don't read the prompt's language.
        tsize = max(30, int(size * 0.8))
        it['tr_font'] = self.f.get('italic', self.px(tsize), 'Medium')
        it['tr_lh'] = int(self.px(tsize) * 1.3)
        it['tr'] = {k: wrap(m['translation'], it['tr_font'], inner) for k, m in enumerate(it['msgs']) if m.get('translation')}
        it['msg_end'] = {k: max(o + len(ln) for kk, ln, o in lines if kk == k) for k in range(len(it['msgs']))}
        extra += sum(self.px(12) + it['tr_lh'] * len(v) for v in it['tr'].values())
        it['lh'] = lh
        it['card_size'] = (cw, self.px(64 + 56) + lh * len(lines) + extra + self.px(48))

    def draw_card(self, it, shown, cursor):
        cw, ch = it['card_size']
        pad = self.px(46)
        img = Image.new('RGBA', (cw + 2 * pad, ch + 2 * pad), (0, 0, 0, 0))
        if 'shadow' not in it:
            sh = Image.new('RGBA', img.size, (0, 0, 0, 0))
            ImageDraw.Draw(sh).rounded_rectangle((pad, pad + self.px(14), pad + cw, pad + ch + self.px(14)), self.px(30), fill=(0, 0, 0, 190))
            it['shadow'] = sh.filter(ImageFilter.GaussianBlur(self.px(22)))
        img.alpha_composite(it['shadow'])
        d = ImageDraw.Draw(img)
        d.rounded_rectangle((pad, pad, pad + cw, pad + ch), self.px(30), fill=(31, 30, 36, 246), outline=(70, 68, 80, 255), width=max(1, self.px(2)))
        small = self.f.get('mono', self.px(26), 'Medium')
        msgs = it['msgs']
        ns = [m.get('n') for m in msgs if m.get('n')]
        total = self.total_prompts
        label = (self.labels['prompts'].format(a=ns[0], b=ns[-1], total=total) if len(ns) > 1 and ns[0] != ns[-1]
                 else self.labels['prompt'].format(n=ns[0], total=total) if ns else '')
        if it['sc'].get('label'):  # a scene's own label, e.g. a message from another session
            label = it['sc']['label'].format(n=ns[0] if ns else '', total=total)
        x0, y0 = pad + self.px(64), pad + self.px(44)
        d.ellipse((x0, y0 + self.px(6), x0 + self.px(18), y0 + self.px(24)), fill=self.accent)
        d.text((x0 + self.px(32), y0), label, font=small, fill=(186, 182, 196))
        right = msgs[0].get('when') or ''
        if any(m.get('midTurn') for m in msgs) and len(msgs) == 1:
            mid = self.labels['mid'].replace('{agent}', str(msgs[0].get('agent') or self.agent).upper())
            right = (right + '  ·  ' if right else '') + mid
        if right:
            d.text((pad + cw - self.px(64) - small.getlength(right), y0), right, font=small, fill=(140, 136, 150))
        y = y0 + self.px(76)
        font, lh = it['font'], it['lh']
        last_k, cur_xy = -1, None
        for k, ln, off in it['lines']:
            if k != last_k and k > 0:
                y += self.px(46)
                m = msgs[k]
                if m.get('when') or m.get('n'):
                    meta = '  '.join(x for x in (f"#{m['n']}" if m.get('n') else '', m.get('when') or '') if x)
                    if shown > off:
                        d.text((x0 + self.px(50), y - self.px(40)), meta, font=small, fill=(120, 116, 132))
            if k != last_k:
                if shown > off or (k == 0):
                    d.text((x0, y), '›', font=font, fill=self.accent)
                last_k = k
            vis = max(0, min(len(ln), shown - off))
            if vis > 0:
                d.text((x0 + self.px(50), y), ln[:vis], font=font, fill=(240, 238, 244))
            if 0 <= shown - off <= len(ln):
                cur_xy = (x0 + self.px(50) + font.getlength(ln[:vis]), y)
            y += lh
            if off + len(ln) == it['msg_end'][k] and k in it['tr']:  # last line of the message
                y += self.px(12)
                for tl in it['tr'][k]:
                    if shown >= it['msg_end'][k]:
                        d.text((x0 + self.px(50), y), tl, font=it['tr_font'], fill=(206, 202, 216))
                    y += it['tr_lh']
        if cursor and cur_xy:
            cx, cy = cur_xy
            d.rectangle((cx + self.px(4), cy + self.px(4), cx + self.px(4) + int(lh * 0.42), cy + int(lh * 0.86)), fill=self.accent)
        return img

    # ---- frames ---------------------------------------------------------------------------------

    def draw_picture(self, frame, spec, t, dur, k):
        mode, im = self.picture(spec)
        z0, z1 = (1.0, 1.06) if (spec.get('zoom') or ('in' if k % 2 == 0 else 'out')) == 'in' else (1.06, 1.0)
        if spec.get('zoom') == 'none':
            z0 = z1 = 1.0
        z = z0 + (z1 - z0) * (t / max(dur, 0.01))
        if mode == 'cover':
            Z = 1.08
            bw, bh = im.width / Z / z, im.height / Z / z
            fx, fy = spec.get('focus', [0.5, 0.5])
            cx, cy = im.width * fx, im.height * fy
            x0 = min(max(0, cx - bw / 2), im.width - bw)
            y0 = min(max(0, cy - bh / 2), im.height - bh)
            frame.paste(im.resize((self.W, self.H), Image.BILINEAR, box=(x0, y0, x0 + bw, y0 + bh)))
        else:
            frame.paste(self.blurred(spec, 0.42))
            s = z / 1.04
            w, h = int(im.width * s), int(im.height * s)
            sc = im.resize((w, h), Image.BILINEAR)
            frame.paste(sc, ((self.W - w) // 2, (self.H - h) // 2 - self.px(10)), sc)

    def caption(self, frame, text, alpha):
        if not text or alpha <= 0:
            return
        f = self.f.get('sans', self.px(44), 'Semibold')
        w = int(f.getlength(text)) + self.px(64)
        h = self.px(84)
        x, y = self.px(64), self.H - self.px(64) - h - self.px(26)
        layer = Image.new('RGBA', (w, h), (0, 0, 0, 0))
        d = ImageDraw.Draw(layer)
        d.rounded_rectangle((0, 0, w - 1, h - 1), self.px(16), fill=(14, 14, 18, int(205 * alpha)))
        d.rectangle((0, self.px(16), self.px(8), h - self.px(16)), fill=self.accent + (int(255 * alpha),))
        d.text((self.px(34), (h - self.px(52)) // 2), text, font=f, fill=(255, 255, 255, int(255 * alpha)))
        frame.paste(layer, (x, y), layer)

    def progress(self, frame, it):
        k = self.prompt_index.get(it['i'])
        n = len(self.prompt_index)
        if k is None or n < 2:
            return
        d = ImageDraw.Draw(frame)
        span = min(self.px(1500), n * self.px(36))
        x0, y = (self.W - span) // 2, self.H - self.px(30)
        step = span / max(1, n - 1)
        d.line((x0, y, x0 + span, y), fill=(70, 68, 80), width=max(1, self.px(2)))
        for j in range(n):
            x = x0 + j * step
            r = self.px(7) if j == k else self.px(4)
            col = self.accent if j == k else (200, 198, 206) if j < k else (90, 88, 100)
            d.ellipse((x - r, y - r, x + r, y + r), fill=col)

    def scene_frame(self, it, t):
        sc = it['sc']
        frame = None
        if it['type'] == 'prompt':
            ce = it['card_end']
            imgs = it['imgs']
            if t < ce or not imgs:
                frame = (self.blurred(it['bg']) if it['bg'] else self.base).copy()
            else:
                rest = it['dur'] - ce
                per = rest / len(imgs)
                k = min(len(imgs) - 1, int((t - ce) / per))
                lt = t - ce - k * per
                frame = Image.new('RGB', (self.W, self.H))
                self.draw_picture(frame, imgs[k], lt + (0.35 if k else 0), per, k)
                if lt < 0.35 and k > 0:
                    prev = Image.new('RGB', (self.W, self.H))
                    self.draw_picture(prev, imgs[k - 1], per, per, k - 1)
                    frame = Image.blend(prev, frame, ease(lt / 0.35))
                elif k == 0 and t - ce < 0.45:
                    under = self.blurred(it['bg']) if it['bg'] else self.base
                    frame = Image.blend(under, frame, ease((t - ce) / 0.45))
                self.caption(frame, imgs[k].get('caption'), ease((lt - 0.35) / 0.4))
            # the card: types in the middle, then shrinks to a chip in the top-left corner
            ttyp = t - 0.35
            shown = it['chars'] if ttyp >= it['typing'] else int(it['chars'] * max(0, ttyp) / it['typing'])
            cursor = (t % 1.0) < 0.6 if ttyp >= it['typing'] else True
            if t >= ce + 0.6 and imgs:
                if 'chip' not in it:
                    it['chip_src'] = self.draw_card(it, it['chars'], False)
                card = it['chip_src']
                cursor = False
            else:
                card = self.draw_card(it, shown, cursor and t < ce)
            cw, ch = card.size
            cx, cy, s, a = self.W / 2, self.H / 2 - self.px(20), 1.0, ease(t / 0.35)
            if t < 0.35:
                cy += self.px(40) * (1 - ease(t / 0.35))
            if imgs and t >= ce:
                p = ease((t - ce) / 0.6)
                s1 = min(0.5, self.px(800) / cw, (self.H * 0.38) / ch)
                tx, ty = self.px(30) + cw * s1 / 2, self.px(26) + ch * s1 / 2
                cx, cy, s = cx + (tx - cx) * p, cy + (ty - cy) * p, 1 + (s1 - 1) * p
            if s != 1.0:
                card = card.resize((max(1, int(cw * s)), max(1, int(ch * s))), Image.BILINEAR)
            if a < 1:
                card = card.copy()
                card.putalpha(card.getchannel('A').point(lambda v: int(v * a)))
            frame.paste(card, (int(cx - card.width / 2), int(cy - card.height / 2)), card)
            if sc.get('result') and (not imgs or t < ce):
                ra = ease((t - 0.35 - it['typing'] - 0.3) / 0.4)
                if ra > 0:
                    f = self.f.get('sans', self.px(46), 'Semibold')
                    txt = '→  ' + sc['result']
                    tw = f.getlength(txt)
                    layer = Image.new('RGBA', (int(tw) + 4, self.px(60)), (0, 0, 0, 0))
                    ImageDraw.Draw(layer).text((0, 0), txt, font=f, fill=self.accent + (int(255 * ra),))
                    frame.paste(layer, (int((self.W - tw) / 2), int(cy + card.height / 2 - self.px(10))), layer)
            self.progress(frame, it)
        elif it['type'] == 'images':
            imgs = it['imgs']
            per = it['dur'] / len(imgs)
            k = min(len(imgs) - 1, int(t / per))
            lt = t - k * per
            frame = Image.new('RGB', (self.W, self.H))
            self.draw_picture(frame, imgs[k], lt, per, k)
            if lt < 0.35 and k > 0:
                prev = Image.new('RGB', (self.W, self.H))
                self.draw_picture(prev, imgs[k - 1], per, per, k - 1)
                frame = Image.blend(prev, frame, ease(lt / 0.35))
            self.caption(frame, imgs[k].get('caption') or (sc.get('title') if k == 0 else None), ease((lt - 0.3) / 0.4))
        else:  # title / end
            frame = (self.blurred({'src': sc['image']}, 0.3) if sc.get('image') else self.base).copy()
            y = self.px(sc.get('top', 150))
            if sc.get('hero'):
                spec = {'src': sc['hero'], 'pixel': sc.get('pixel', self.pixel), **({'crop': sc['heroCrop']} if sc.get('heroCrop') else {})}
                im = self.source(spec)
                bw, bh = self.px(1200), self.px(sc.get('heroHeight', 420))
                r = min(bw / im.width, bh / im.height)
                hero = im.resize((int(im.width * r), int(im.height * r)), self.resample(spec, r)).convert('RGBA')
                a = ease(t / 0.6)
                hero.putalpha(int(255 * a))
                frame.paste(hero, ((self.W - hero.width) // 2, y + int(self.px(30) * (1 - a))), hero)
                y += hero.height + self.px(50)
            d = ImageDraw.Draw(frame, 'RGBA')
            rows = []
            if sc.get('title'):
                rows.append((sc['title'], self.f.get('sans', self.px(sc.get('titleSize', 132)), 'Heavy'), (255, 255, 255), 0.2))
            if sc.get('subtitle'):
                rows.append((sc['subtitle'], self.f.get('sans', self.px(54), 'Semibold'), self.accent, 0.6))
            for k, line in enumerate(sc.get('lines', [])):
                rows.append((line, self.f.get('mono', self.px(36), 'Medium'), (200, 198, 210), 1.0 + 0.25 * k))
            for text, f, col, at in rows:
                a = ease((t - at) / 0.5)
                if a > 0:
                    bb = d.textbbox((0, 0), text, font=f)
                    d.text(((self.W - (bb[2] - bb[0])) / 2, y + self.px(16) * (1 - a)), text, font=f, fill=col + (int(255 * a),))
                y += int((bb[3] - bb[1]) * 1.25) + self.px(26) if a > 0 else int(f.size * 1.25) + self.px(26)
        return frame

    def frame_at(self, T):
        cur = [it for it in self.items if it['start'] <= T < it['start'] + it['dur']]
        if not cur:
            cur = [self.items[-1]]
        if len(cur) >= 2:
            a, b = cur[-2], cur[-1]
            fa = self.scene_frame(a, T - a['start'])
            fb = self.scene_frame(b, T - b['start'])
            return Image.blend(fa, fb, ease((T - b['start']) / self.xfade))
        it = cur[-1]
        f = self.scene_frame(it, min(T - it['start'], it['dur']))
        if T > self.duration - 0.8:  # fade to black at the very end
            f = Image.blend(Image.new('RGB', f.size), f, max(0, (self.duration - T) / 0.8))
        return f

    # ---- output ---------------------------------------------------------------------------------

    def render(self, out):
        tmp = out.with_suffix('.video.mp4')
        n = int(self.duration * self.fps)
        crf = '26' if self.S < 1 else '18'
        p = subprocess.Popen(['ffmpeg', '-y', '-v', 'error', '-f', 'rawvideo', '-pix_fmt', 'rgb24', '-s', f'{self.W}x{self.H}',
                              '-r', str(self.fps), '-i', '-', '-c:v', 'libx264', '-preset', 'medium', '-crf', crf,
                              '-pix_fmt', 'yuv420p', str(tmp)], stdin=subprocess.PIPE)
        marks = {}
        for it in self.items:  # one frame per scene for the contact sheet: the typed card, then the result
            marks[int((it['start'] + max(it['card_end'] - 0.3, 0.3)) * self.fps)] = it['i']
            if it['imgs'] and it['type'] == 'prompt':
                marks[int((it['start'] + it['card_end'] + (it['dur'] - it['card_end']) * 0.5) * self.fps)] = it['i']
        thumbs = []
        for k in range(n):
            f = self.frame_at(k / self.fps)
            if k in marks:
                thumbs.append(f.resize((480, 270), Image.BILINEAR))
            p.stdin.write(f.tobytes())
            if k % (self.fps * 10) == 0:
                print(f'  {k / self.fps:5.0f} / {self.duration:.0f} s', flush=True)
        p.stdin.close()
        if p.wait():
            sys.exit('ffmpeg misslyckades med bilden')
        self.sheet(thumbs, out.with_name(out.stem + '-sheet.jpg'))
        audio = self.mix(out)
        cmd = ['ffmpeg', '-y', '-v', 'error', '-i', str(tmp)]
        cmd += (['-i', str(audio), '-c:a', 'aac', '-b:a', '192k', '-shortest'] if audio else [])
        cmd += ['-c:v', 'copy', '-movflags', '+faststart', str(out)]
        subprocess.run(cmd, check=True)
        tmp.unlink()
        if audio:
            audio.unlink()
        self.srt(out.with_suffix('.srt'))

    def sheet(self, thumbs, path):
        cols = 4
        rows = (len(thumbs) + cols - 1) // cols
        sh = Image.new('RGB', (cols * 484, rows * 274), (0, 0, 0))
        for k, t in enumerate(thumbs):
            sh.paste(t, ((k % cols) * 484 + 2, (k // cols) * 274 + 2))
        sh.save(path, quality=88)

    def clicks(self, path):
        rate = 48000
        buf = array('h', bytes(2 * int(rate * (self.duration + 1))))
        rnd = random.Random(7)
        for it in self.items:
            if it['type'] != 'prompt':
                continue
            text = ''.join(ln + ' ' for _, ln, _ in it['lines'])
            step = it['typing'] / max(1, it['chars'])
            for c, ch in enumerate(text):
                if ch == ' ' and rnd.random() < 0.5:
                    continue
                at = it['start'] + 0.35 + c * step + rnd.uniform(-0.01, 0.01)
                amp = rnd.uniform(0.07, 0.13) * (0.6 if ch == ' ' else 1)
                tone = rnd.uniform(0.25, 0.45)
                s0 = int(at * rate)
                last = 0.0
                for k in range(int(0.018 * rate)):
                    noise = rnd.uniform(-1, 1)
                    last = last + tone * (noise - last)  # a little low-pass: a soft tick, not a hiss
                    v = int(32767 * amp * last * math.exp(-k / (0.0035 * rate)))
                    j = s0 + k
                    if 0 <= j < len(buf):
                        buf[j] = max(-32767, min(32767, buf[j] + v))
        with wave.open(str(path), 'wb') as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(rate)
            w.writeframes(buf.tobytes())

    def mix(self, out):
        D = self.duration
        inputs, parts, vo_labels = [], [], []
        click = out.with_suffix('.clicks.wav')
        self.clicks(click)
        inputs += ['-i', str(click)]
        parts.append(f'[0]volume={self.sb.get("clickVolume", 1.0)},aresample=48000,aformat=channel_layouts=stereo[clk]')
        idx = 1
        for it in self.items:
            if not it['vo']:
                continue
            ms = int((it['start'] + it['say_at']) * 1000)
            inputs += ['-i', str(self.root / it['vo']['file'])]
            parts.append(f'[{idx}]adelay={ms}:all=1[v{idx}]')
            vo_labels.append(f'[v{idx}]')
            idx += 1
        mus = self.sb.get('music')
        mfile = (mus.get('file') if isinstance(mus, dict) else mus) if mus else None
        mix_in = ['[clk]']
        if vo_labels:
            parts.append(f'{"".join(vo_labels)}amix=inputs={len(vo_labels)}:normalize=0:duration=longest,apad=whole_dur={D:.2f}[voall]')
            parts.append('[voall]asplit=2[vo][key]')
            mix_in.append('[vo]')
        if mfile:
            mp = Path(mfile)
            mp = mp if mp.is_absolute() else self.root / mp
            vol = (mus.get('volume') if isinstance(mus, dict) else None) or 0.28
            inputs += ['-stream_loop', '-1', '-i', str(mp)]
            chain = (f'[{idx}]aresample=48000,aformat=channel_layouts=stereo,atrim=0:{D:.2f},'
                     f'afade=t=in:d=1.5,afade=t=out:st={max(0, D - 3):.2f}:d=3,volume={vol}')
            if vo_labels:
                parts.append(chain + '[m]')
                parts.append('[m][key]sidechaincompress=threshold=0.02:ratio=12:attack=20:release=450:makeup=1[md]')
            else:
                parts.append(chain + '[md]')
            mix_in.append('[md]')
        elif vo_labels:
            parts.append('[key]anullsink')
        parts.append(f'{"".join(mix_in)}amix=inputs={len(mix_in)}:normalize=0:duration=longest,'
                     f'atrim=0:{D:.2f},loudnorm=I=-14:TP=-1.5:LRA=11[out]')
        audio = out.with_suffix('.audio.wav')
        subprocess.run(['ffmpeg', '-y', '-v', 'error', *inputs, '-filter_complex', ';'.join(parts), '-map', '[out]',
                        '-ar', '48000', str(audio)], check=True)
        click.unlink()
        return audio

    def srt(self, path):
        def ts(s):
            h, m = int(s // 3600), int(s % 3600 // 60)
            return f'{h:02d}:{m:02d}:{s % 60:06.3f}'.replace('.', ',')
        rows = []
        for it in self.items:
            if it['vo']:
                a = it['start'] + it['say_at']
                rows.append(f"{len(rows) + 1}\n{ts(a)} --> {ts(a + it['vo']['duration'])}\n{it['vo']['text']}\n")
        path.write_text('\n'.join(rows))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('storyboard')
    ap.add_argument('--out')
    ap.add_argument('--preview', action='store_true', help='half size, 15 fps: quick check')
    a = ap.parse_args()
    sbp = Path(a.storyboard).resolve()
    sb = json.loads(sbp.read_text())
    film = Film(sb, sbp.parent, a.preview)
    out = Path(a.out).resolve() if a.out else sbp.parent / ('preview.mp4' if a.preview else (sb.get('output') or 'film.mp4'))
    print(f'{len(film.items)} scener, {film.duration:.1f} s, {film.W}x{film.H} {film.fps} fps')
    film.render(out)
    print(f'Klar: {out} ({film.duration:.1f} s)\n  {out.with_suffix(".srt")}\n  {out.with_name(out.stem + "-sheet.jpg")}')


if __name__ == '__main__':
    main()
