#!/usr/bin/env python3
"""Pull the story of a project out of its agent transcripts (Claude Code and Codex).

Reads every session transcript Claude Code (~/.claude/projects) and Codex (~/.codex/sessions) stored for a
project folder and writes, to --out:
  prompts.json   the user's prompts in time order (typed prompts and messages sent mid-turn), each
                 with what happened afterwards: the tools used, the files changed, the agent's last
                 reply before the next prompt, the images the agent looked at, and the git commits made
  images/        every image found in the transcripts (screenshots, renders, contact sheets,
                 pictures the user pasted, images Codex generated), named by order and time

Standard library only. Usage:
  extract.py [--project DIR] [--out DIR] [--since 2026-12-01] [--session ID ...] [--source auto|claude|codex]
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
# Text blocks Codex puts in user messages that the user didn't type.
CODEX_WRAPPERS = ('<environment_context>', '<image name=', '</image>', '<user_instructions>', '<turn_aborted>',
                  '# AGENTS.md', '<permissions', '<collaboration_mode', '<skill', '<user_shell_command>')
IMAGE_EXT = {'image/jpeg': 'jpg', 'image/webp': 'webp', 'image/gif': 'gif'}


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


def ts_of(s):
    try:
        return datetime.fromisoformat(s.replace('Z', '+00:00'))
    except Exception:
        return None


def data_url_block(url):
    """An image as a data: URL -> the base64 block shape Claude transcripts use."""
    m = re.match(r'data:(image/[\w.+-]+);base64,(.*)', url or '', re.S)
    return {'source': {'type': 'base64', 'media_type': m.group(1), 'data': m.group(2)}} if m else None


def file_block(path):
    p = Path(path)
    mt = {'.jpg': 'image/jpeg', '.jpeg': 'image/jpeg', '.webp': 'image/webp', '.gif': 'image/gif'}.get(p.suffix.lower(), 'image/png')
    return {'source': {'type': 'base64', 'media_type': mt, 'data': base64.b64encode(p.read_bytes()).decode()}}


# ---------------------------------------------------------------- Claude Code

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


def claude_events(project, since, sessions):
    files = sorted(f for d in project_dirs(project) for f in d.glob('*.jsonl'))
    if sessions:
        files = [f for f in files if f.stem in sessions]
    events, seen_uuid = [], set()  # (time, kind, payload)
    tool_names = {}  # tool_use id -> (name, input)
    for f in files:
        prompt = lambda t, text, mid: events.append((t, 'prompt', {'text': text, 'midTurn': mid, 'session': f.stem, 'agent': 'claude'}))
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
                            prompt(t, p, True)
                    continue
                msg = d.get('message') or {}
                content = msg.get('content')
                if typ == 'user':
                    if d.get('isMeta') or d.get('isCompactSummary') or d.get('isVisibleInTranscriptOnly'):
                        blocks = content if isinstance(content, list) else []
                    elif isinstance(content, str):
                        p = clean_prompt(content)
                        if p:
                            prompt(t, p, False)
                        continue
                    else:
                        blocks = content or []
                        texts = [b.get('text', '') for b in blocks if isinstance(b, dict) and b.get('type') == 'text']
                        if texts and not any(isinstance(b, dict) and b.get('type') == 'tool_result' for b in blocks):
                            p = clean_prompt('\n'.join(texts))
                            if p:
                                prompt(t, p, False)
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
                            events.append((t, 'tool', {'name': b.get('name', '?'), 'files': [inp.get('file_path') or inp.get('path')]}))
    return events, len(files)


# ---------------------------------------------------------------- Codex

def codex_meta(f):
    """The session_meta payload of a Codex rollout file, or None."""
    try:
        with open(f) as fh:
            for _, line in zip(range(20), fh):
                d = json.loads(line)
                if d.get('type') == 'session_meta':
                    return d.get('payload') or {}
    except Exception:
        pass
    return None


def codex_imported_ids():
    """Codex threads that Codex Desktop copied from other agents' transcripts (e.g. Claude Code sessions).
    They are skipped: the originals are read directly, so a copy would only repeat their prompts."""
    try:
        d = json.loads((Path.home() / '.codex' / 'external_agent_session_imports.json').read_text())
        return {r.get('imported_thread_id') for r in d.get('records') or [] if isinstance(r, dict)}
    except Exception:
        return set()


def codex_files(project, since, sessions):
    root = Path.home() / '.codex' / 'sessions'
    found, imported = [], codex_imported_ids()
    for f in sorted(root.rglob('rollout-*.jsonl')) if root.is_dir() else []:
        if since and datetime.fromtimestamp(f.stat().st_mtime, timezone.utc) < since:
            continue  # last written before --since
        meta = codex_meta(f)
        if not meta:
            continue
        cwd = meta.get('cwd') or ''
        if cwd != str(project) and not cwd.startswith(str(project) + os.sep):
            continue
        # Guardian reviewers and spawned sub-agents are side threads, like Claude Code's sidechains.
        if isinstance(meta.get('source'), dict) or meta.get('thread_source', 'user') != 'user':
            continue
        sid = meta.get('id') or f.stem
        if sid in imported:
            continue
        if sessions and sid not in sessions and f.stem not in sessions:
            continue
        found.append((f, sid))
    return found


def codex_answers(text):
    """The user's picks from a <send_user_message_question_reply> block (answers to the agent's questions)."""
    m = re.search(r'(\[.*\])', text, re.S)
    try:
        items = json.loads(m.group(1)) if m else []
    except Exception:
        return ''
    return ' / '.join(str(i.get('answer', '')).strip() for i in items if isinstance(i, dict) and i.get('answer'))


def codex_events(project, since, sessions):
    files = codex_files(project, since, sessions)
    events = []
    for f, sid in files:
        call_names = {}  # call_id -> tool name
        running = starting = False
        with open(f) as fh:
            for line in fh:
                try:
                    d = json.loads(line)
                except Exception:
                    continue
                typ, p = d.get('type'), d.get('payload') or {}
                if typ == 'event_msg':  # turn boundaries: a prompt while a turn runs was sent mid-turn
                    if p.get('type') == 'task_started':
                        running, starting = True, True
                    elif p.get('type') in ('task_complete', 'turn_aborted'):
                        running = False
                    continue
                if typ != 'response_item':
                    continue
                t = ts_of(d.get('timestamp') or '')
                if not t or (since and t < since):
                    continue
                pt = p.get('type')
                if pt == 'message' and p.get('role') == 'user':
                    texts, answer = [], False
                    for b in p.get('content') or []:
                        if b.get('type') == 'input_text':
                            x = b.get('text', '')
                            if x.lstrip().startswith('<send_user_message_question_reply>'):
                                a = codex_answers(x)
                                if a:
                                    texts.append(a)
                                    answer = True
                            elif not x.lstrip().startswith(CODEX_WRAPPERS):
                                texts.append(x)
                        elif b.get('type') == 'input_image':
                            blk = data_url_block(b.get('image_url'))
                            if blk:
                                events.append((t, 'image', {'block': blk, 'via': 'användaren'}))
                    text = clean_prompt('\n'.join(texts))
                    if text:
                        events.append((t, 'prompt', {'text': text, 'midTurn': running and not starting, 'session': sid,
                                                     'agent': 'codex', 'answer': answer}))
                        starting = False
                elif pt == 'message' and p.get('role') == 'assistant':
                    text = '\n'.join(b.get('text', '') for b in p.get('content') or [] if b.get('type') == 'output_text').strip()
                    if text:
                        events.append((t, 'reply', {'text': text}))
                elif pt in ('function_call', 'custom_tool_call'):
                    name = p.get('name', '?')
                    body = p.get('input') if pt == 'custom_tool_call' else p.get('arguments')
                    body = body if isinstance(body, str) else json.dumps(body or {})
                    call_names[p.get('call_id')] = name
                    inner = re.findall(r'\btools\.(\w+)\(', body)  # the exec tool runs JS that calls other tools
                    files_changed = [x.strip() for x in re.findall(r'\*\*\* (?:Add|Update|Delete) File: (.+)', body)]
                    for i, n in enumerate(inner or [name]):
                        events.append((t, 'tool', {'name': n, 'files': files_changed if i == 0 else []}))
                elif pt in ('function_call_output', 'custom_tool_call_output'):
                    via = call_names.get(p.get('call_id'), '?')
                    out = p.get('output')
                    blocks = out if isinstance(out, list) else [{'type': 'input_text', 'text': str(out or '')}]
                    for b in blocks:
                        if b.get('type') == 'input_image':
                            blk = data_url_block(b.get('image_url'))
                            if blk:
                                events.append((t, 'image', {'block': blk, 'via': via}))
                        elif b.get('type') == 'input_text':  # images Codex generated, saved on disk
                            for path in re.findall(r'(/\S+/generated_images/\S+?\.(?:png|jpe?g|webp))', b.get('text', '')):
                                if Path(path).is_file():
                                    events.append((t, 'image', {'block': file_block(path), 'via': 'bildgenerering'}))
        # Generated images the transcript didn't name, placed at the time they were written.
        gen = Path.home() / '.codex' / 'generated_images' / sid
        for img in sorted(gen.glob('*')) if gen.is_dir() else []:
            if img.suffix.lower() in ('.png', '.jpg', '.jpeg', '.webp'):
                t = datetime.fromtimestamp(img.stat().st_mtime, timezone.utc)
                if not since or t >= since:
                    events.append((t, 'image', {'block': file_block(img), 'via': 'bildgenerering'}))
    return events, len(files)


# ---------------------------------------------------------------- shared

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
    ap.add_argument('--session', action='append', default=[], help='only these session ids (Claude Code or Codex)')
    ap.add_argument('--source', choices=('auto', 'claude', 'codex'), default='auto',
                    help='which agent transcripts to read; auto reads both')
    ap.add_argument('--min-image', type=int, default=160, help='skip images smaller than this (px, both sides)')
    a = ap.parse_args()
    project = Path(a.project).resolve()
    out = Path(a.out or project / 'prompt-film').resolve()
    (out / 'images').mkdir(parents=True, exist_ok=True)
    since = ts_of(a.since + ('T00:00:00+00:00' if len(a.since) == 10 else '')) if a.since else None

    events, n_files = [], {}
    if a.source in ('auto', 'claude'):
        e, n_files['claude'] = claude_events(project, since, a.session)
        events += e
    if a.source in ('auto', 'codex'):
        e, n_files['codex'] = codex_events(project, since, a.session)
        events += e
    if not sum(n_files.values()):
        sys.exit(f'Inga transkript hittades för {project} under ~/.claude/projects eller ~/.codex/sessions')

    events.sort(key=lambda e: e[0])
    prompts, img_hashes, n_img = [], set(), 0
    for t, kind, p in events:
        if kind == 'prompt':
            if prompts and prompts[-1]['text'] == redact(p['text']) and (t - ts_of(prompts[-1]['time'])).total_seconds() < 180:
                continue  # the same message recorded twice (queued, then delivered)
            pr = {'n': len(prompts) + 1, 'time': t.isoformat(), 'text': redact(p['text']), 'midTurn': p['midTurn'],
                  'agent': p['agent'], 'session': p['session'], 'tools': {}, 'files': [], 'images': [], 'replies': [], 'commits': []}
            if p.get('answer'):
                pr['answer'] = True  # the user's pick when the agent asked a question
            prompts.append(pr)
            continue
        cur = prompts[-1] if prompts else None
        if kind == 'tool' and cur is not None:
            cur['tools'][p['name']] = cur['tools'].get(p['name'], 0) + 1
            for f in p.get('files') or []:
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
            ext = IMAGE_EXT.get(src.get('media_type'), 'png')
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

    by_agent = {}
    for pr in prompts:
        by_agent[pr['agent']] = by_agent.get(pr['agent'], 0) + 1
    main_agent = max(by_agent, key=by_agent.get) if by_agent else 'claude'
    first, last = (ts_of(prompts[0]['time']), ts_of(prompts[-1]['time'])) if prompts else (None, None)
    summary = {
        'project': str(project), 'name': project.name,
        'agent': {'claude': 'Claude', 'codex': 'Codex'}[main_agent],  # for the storyboard's "agent"
        'promptsByAgent': by_agent, 'sessions': sum(n_files.values()), 'sessionsByAgent': n_files,
        'prompts': len(prompts), 'midTurn': sum(p['midTurn'] for p in prompts),
        'answers': sum(bool(p.get('answer')) for p in prompts), 'images': n_img, 'commits': len(commits),
        'first': first.isoformat() if first else None, 'last': last.isoformat() if last else None,
        'hours': round((last - first).total_seconds() / 3600, 1) if prompts else 0,
        'toolCalls': sum(sum(p['tools'].values()) for p in prompts),
        'filesTouched': len({f for p in prompts for f in p['files']}),
    }
    (out / 'prompts.json').write_text(json.dumps({'summary': summary, 'prompts': prompts}, ensure_ascii=False, indent=1))
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    mixed = len(by_agent) > 1
    for pr in prompts:
        local = ts_of(pr['time']).astimezone().strftime('%d/%m %H:%M')
        flags = (f"[{pr['agent']}] " if mixed else '') + ('↪ ' if pr['midTurn'] else '') + ('svar: ' if pr.get('answer') else '') \
            + (f"[{len(pr['images'])} bild] " if pr['images'] else '')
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
