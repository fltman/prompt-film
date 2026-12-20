#!/usr/bin/env python3
"""Pull the story of a project out of its Claude Code transcripts.

Reads every session transcript Claude Code stored for a project folder and writes, to --out:
  prompts.json   the user's prompts in time order (typed prompts and messages sent mid-turn), each
                 with what happened afterwards: the tools used, the files changed, Claude's last
                 reply before the next prompt, the images Claude looked at, and the git commits made
  images/        every image found in the transcripts (screenshots, renders, contact sheets,
                 pictures the user pasted), named by order and time

Standard library only. Usage:
  extract.py [--project DIR] [--out DIR] [--since 2026-12-01] [--session ID ...]
"""
import argparse, base64, hashlib, json, os, re, subprocess, sys
from datetime import datetime, timezone
from pathlib import Path

SECRET_PATTERNS = [
    (re.compile(r'\b(sk|pk|rk|xi|sess|ghp|gho|github_pat|xox[abpr])[-_][A-Za-z0-9_\-]{16,}'), '[nyckel]'),
    (re.compile(r'\bAKIA[0-9A-Z]{16}\b'), '[nyckel]'),
    (re.compile(r'\b[A-Za-z0-9_]*(KEY|TOKEN|SECRET|PASSWORD|PASSWD)[A-Za-z0-9_]*\s*[=:]\s*\S+', re.I), '[nyckel borttagen]'),
    (re.compile(r'-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----', re.S), '[privat nyckel]'),
    (re.compile(r'\b[0-9a-f]{32,}\b'), '[nyckel]'),
]
NOISE_PREFIXES = ('<local-command-stdout>', '<local-command-stderr>', 'Caveat:', '[Request interrupted',
                  'This session is being continued', 'Base directory for this skill:', '<command-message>',
                  '[Image:', '<task-notification>', '<bash-notification>')


def redact(text):
    for rx, rep in SECRET_PATTERNS:
        text = rx.sub(rep, text)
    return text


def clean_prompt(text):
    """Strips the harness's wrappers from a typed prompt; returns '' for anything that isn't one."""
    text = re.sub(r'<system-reminder>.*?</system-reminder>', '', text, flags=re.S)
    m = re.search(r'<command-name>(.*?)</command-name>', text, re.S)
    if m:  # a slash command: keep it as "/name args"
        args = re.search(r'<command-args>(.*?)</command-args>', text, re.S)
        return (m.group(1).strip() + ' ' + (args.group(1).strip() if args else '')).strip()
    text = re.sub(r'</?pasted_content[^>]*>', '', text).strip()
    if not text or text.startswith(NOISE_PREFIXES):
        return ''
    return text


def project_dirs(project):
    root = Path.home() / '.claude' / 'projects'
    enc = re.sub(r'[^A-Za-z0-9]', '-', str(project))
    if (root / enc).is_dir():
        return [root / enc]
    found = []  # fall back to matching the cwd recorded in the transcripts
    for d in root.iterdir() if root.is_dir() else []:
        for f in list(d.glob('*.jsonl'))[:3]:
            try:
                with open(f) as fh:
                    for _, line in zip(range(40), fh):
                        if json.loads(line).get('cwd') == str(project):
                            found.append(d)
                            raise StopIteration
            except StopIteration:
                break
            except Exception:
                pass
    return found


def ts_of(s):
    try:
        return datetime.fromisoformat(s.replace('Z', '+00:00'))
    except Exception:
        return None


def git_commits(project):
    try:
        out = subprocess.run(['git', '-C', str(project), 'log', '--reverse', '--format=%H%x09%aI%x09%s', '--shortstat'],
                             capture_output=True, text=True, check=True).stdout
    except Exception:
        return []
    commits, cur = [], None
    for line in out.splitlines():
        if '\t' in line:
            h, t, s = line.split('\t', 2)
            cur = {'hash': h[:7], 'time': t, 'subject': s, 'stat': ''}
            commits.append(cur)
        elif line.strip() and cur:
            cur['stat'] = line.strip()
    return commits


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--project', default=os.getcwd())
    ap.add_argument('--out', default=None)
    ap.add_argument('--since', default=None, help='ISO date; skip anything earlier')
    ap.add_argument('--session', action='append', default=[], help='only these session ids')
    ap.add_argument('--min-image', type=int, default=160, help='skip images smaller than this (px, both sides)')
    a = ap.parse_args()
    project = Path(a.project).resolve()
    out = Path(a.out or project / 'prompt-film').resolve()
    (out / 'images').mkdir(parents=True, exist_ok=True)
    since = ts_of(a.since + ('T00:00:00+00:00' if len(a.since) == 10 else '')) if a.since else None

    dirs = project_dirs(project)
    files = sorted(f for d in dirs for f in d.glob('*.jsonl'))
    if a.session:
        files = [f for f in files if f.stem in a.session]
    if not files:
        sys.exit(f'Inga transkript hittades för {project} under ~/.claude/projects')

    events, seen_uuid = [], set()  # (time, kind, payload)
    tool_names = {}  # tool_use id -> (name, input)
    for f in files:
        with open(f) as fh:
            for line in fh:
                try:
                    d = json.loads(line)
                except Exception:
                    continue
                if d.get('isSidechain'):
                    continue
                uid = d.get('uuid')
                if uid:
                    if uid in seen_uuid:
                        continue  # resumed sessions repeat history
                    seen_uuid.add(uid)
                t = ts_of(d.get('timestamp') or '')
                if not t or (since and t < since):
                    continue
                typ = d.get('type')
                if typ == 'attachment':
                    att = d.get('attachment') or {}
                    if att.get('type') == 'queued_command' and isinstance(att.get('prompt'), str):
                        p = clean_prompt(att['prompt'])
                        if p:
                            events.append((t, 'prompt', {'text': p, 'midTurn': True, 'session': f.stem}))
                    continue
                msg = d.get('message') or {}
                content = msg.get('content')
                if typ == 'user':
                    if d.get('isMeta') or d.get('isCompactSummary') or d.get('isVisibleInTranscriptOnly'):
                        blocks = content if isinstance(content, list) else []
                    elif isinstance(content, str):
                        p = clean_prompt(content)
                        if p:
                            events.append((t, 'prompt', {'text': p, 'midTurn': False, 'session': f.stem}))
                        continue
                    else:
                        blocks = content or []
                        texts = [b.get('text', '') for b in blocks if isinstance(b, dict) and b.get('type') == 'text']
                        if texts and not any(isinstance(b, dict) and b.get('type') == 'tool_result' for b in blocks):
                            p = clean_prompt('\n'.join(texts))
                            if p:
                                events.append((t, 'prompt', {'text': p, 'midTurn': False, 'session': f.stem}))
                    for b in blocks:
                        if not isinstance(b, dict):
                            continue
                        if b.get('type') == 'image':
                            events.append((t, 'image', {'block': b, 'via': 'användaren'}))
                        elif b.get('type') == 'tool_result' and isinstance(b.get('content'), list):
                            name, inp = tool_names.get(b.get('tool_use_id'), ('?', {}))
                            via = inp.get('file_path') or inp.get('action') or name
                            for x in b['content']:
                                if isinstance(x, dict) and x.get('type') == 'image':
                                    events.append((t, 'image', {'block': x, 'via': f'{name}: {via}'}))
                elif typ == 'assistant' and isinstance(content, list):
                    for b in content:
                        if b.get('type') == 'text' and b.get('text', '').strip():
                            events.append((t, 'reply', {'text': b['text'].strip()}))
                        elif b.get('type') == 'tool_use':
                            inp = b.get('input') or {}
                            tool_names[b.get('id')] = (b.get('name', '?'), inp)
                            events.append((t, 'tool', {'name': b.get('name', '?'), 'file': inp.get('file_path') or inp.get('path')}))

    events.sort(key=lambda e: e[0])
    prompts, img_hashes, n_img = [], set(), 0
    for t, kind, p in events:
        if kind == 'prompt':
            if prompts and prompts[-1]['text'] == redact(p['text']) and (t - ts_of(prompts[-1]['time'])).total_seconds() < 180:
                continue  # the same message recorded twice (queued, then delivered)
            prompts.append({'n': len(prompts) + 1, 'time': t.isoformat(), 'text': redact(p['text']), 'midTurn': p['midTurn'],
                            'session': p['session'], 'tools': {}, 'files': [], 'images': [], 'replies': [], 'commits': []})
            continue
        cur = prompts[-1] if prompts else None
        if kind == 'tool' and cur is not None:
            cur['tools'][p['name']] = cur['tools'].get(p['name'], 0) + 1
            f = p.get('file')
            if f and isinstance(f, str) and f not in cur['files']:
                cur['files'].append(f)
        elif kind == 'reply' and cur is not None:
            cur['replies'].append(redact(p['text']))
        elif kind == 'image':
            src = p['block'].get('source') or {}
            if src.get('type') != 'base64':
                continue
            raw = base64.b64decode(src.get('data', ''))
            h = hashlib.sha1(raw).hexdigest()
            if h in img_hashes:
                continue
            w, hgt = image_size(raw)
            if w and (w < a.min_image or hgt < a.min_image):
                continue
            img_hashes.add(h)
            n_img += 1
            ext = {'image/jpeg': 'jpg', 'image/webp': 'webp', 'image/gif': 'gif'}.get(src.get('media_type'), 'png')
            name = f'{n_img:03d}_{t.astimezone().strftime("%H%M%S")}.{ext}'
            (out / 'images' / name).write_bytes(raw)
            info = {'file': f'images/{name}', 'time': t.isoformat(), 'via': str(p['via'])[:160], 'size': [w, hgt]}
            if cur is not None:
                cur['images'].append(info)

    # Keep the last two replies of each turn (the report to the user), trimmed.
    for pr in prompts:
        pr['reply'] = '\n\n'.join(r[:1500] for r in pr['replies'][-2:])
        pr['replyCount'] = len(pr.pop('replies'))
        pr['files'] = [os.path.relpath(f, project) if f.startswith(str(project)) else f for f in pr['files']][:25]

    commits = git_commits(project)
    for c in commits:
        ct = ts_of(c['time'])
        owner = None
        for pr in prompts:
            if ts_of(pr['time']) <= ct:
                owner = pr
        if owner:
            owner['commits'].append(c)

    first, last = (ts_of(prompts[0]['time']), ts_of(prompts[-1]['time'])) if prompts else (None, None)
    summary = {
        'project': str(project), 'name': project.name, 'sessions': len(files), 'prompts': len(prompts),
        'midTurn': sum(p['midTurn'] for p in prompts), 'images': n_img, 'commits': len(commits),
        'first': first.isoformat() if first else None, 'last': last.isoformat() if last else None,
        'hours': round((last - first).total_seconds() / 3600, 1) if prompts else 0,
        'toolCalls': sum(sum(p['tools'].values()) for p in prompts),
        'filesTouched': len({f for p in prompts for f in p['files']}),
    }
    (out / 'prompts.json').write_text(json.dumps({'summary': summary, 'prompts': prompts}, ensure_ascii=False, indent=1))
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    for pr in prompts:
        local = ts_of(pr['time']).astimezone().strftime('%d/%m %H:%M')
        flags = ('↪ ' if pr['midTurn'] else '') + (f"[{len(pr['images'])} bild] " if pr['images'] else '')
        print(f"#{pr['n']:<3} {local}  {flags}{pr['text'][:100]!r}  ({sum(pr['tools'].values())} verktyg)")
    print(f'\nSkrev {out}/prompts.json och {n_img} bilder i {out}/images/')


def image_size(raw):
    """Width and height from a PNG/JPEG/GIF/WebP header, without decoding."""
    try:
        if raw[:8] == b'\x89PNG\r\n\x1a\n':
            return int.from_bytes(raw[16:20], 'big'), int.from_bytes(raw[20:24], 'big')
        if raw[:6] in (b'GIF87a', b'GIF89a'):
            return int.from_bytes(raw[6:8], 'little'), int.from_bytes(raw[8:10], 'little')
        if raw[:4] == b'RIFF' and raw[8:12] == b'WEBP' and raw[12:16] == b'VP8 ':
            return int.from_bytes(raw[26:28], 'little') & 0x3fff, int.from_bytes(raw[28:30], 'little') & 0x3fff
        if raw[:2] == b'\xff\xd8':
            i = 2
            while i < len(raw) - 9:
                if raw[i] != 0xFF:
                    i += 1
                    continue
                marker, ln = raw[i + 1], int.from_bytes(raw[i + 2:i + 4], 'big')
                if marker in (0xC0, 0xC1, 0xC2):
                    return int.from_bytes(raw[i + 7:i + 9], 'big'), int.from_bytes(raw[i + 5:i + 7], 'big')
                i += 2 + ln
    except Exception:
        pass
    return 0, 0


if __name__ == '__main__':
    main()
