#!/usr/bin/env python3
"""Narration for a storyboard: one ElevenLabs clip per scene line, cached and level-matched.

  voice.py storyboard.json [--check] [--force]
  voice.py --list                      the voices in the account (cloned ones first)
  voice.py --set-voice VOICE_ID        save the default voice in ~/.config/prompt-film/config.json

Writes <storyboard dir>/vo/<hash>.wav (loudness -16 LUFS) and vo/manifest.json, which render.py reads.
--check transcribes every clip with ElevenLabs Scribe and prints it next to the script, so words the
voice says wrong (names, made-up words, English terms) can be respelled before rendering.

The key comes from ELEVENLABS_API_KEY, or from an `export ELEVENLABS_API_KEY=...` line in ~/.zprofile,
~/.zshrc or ~/.bash_profile. It is never printed.
"""
import argparse, hashlib, json, os, re, subprocess, sys, urllib.request, uuid
from pathlib import Path

DEFAULT_MODEL = 'eleven_v4'
CONFIG = Path.home() / '.config' / 'prompt-film' / 'config.json'


def config():
    try:
        return json.loads(CONFIG.read_text())
    except Exception:
        return {}


def default_voice():
    return os.environ.get('PROMPT_FILM_VOICE_ID') or config().get('voice')


def list_voices(key):
    req = urllib.request.Request('https://api.elevenlabs.io/v2/voices?page_size=100', headers={'xi-api-key': key})
    with urllib.request.urlopen(req, timeout=60) as r:
        voices = json.loads(r.read()).get('voices', [])
    voices.sort(key=lambda v: (v.get('category') != 'cloned', v.get('name', '').lower()))
    for v in voices:
        lang = (v.get('labels') or {}).get('language', '')
        print(f"{v['voice_id']}  {v.get('category', ''):<12} {lang:<3} {v.get('name', '')}  {(v.get('description') or '')[:50]}")


def api_key():
    k = os.environ.get('ELEVENLABS_API_KEY')
    if k:
        return k
    for rc in ('.zprofile', '.zshrc', '.bash_profile', '.profile'):
        p = Path.home() / rc
        if p.exists():
            for line in p.read_text(errors='ignore').splitlines()[::-1]:
                m = re.match(r'\s*(?:export\s+)?ELEVENLABS_API_KEY=["\']?([^"\'\s]+)', line)
                if m:
                    return m.group(1)
    sys.exit('ELEVENLABS_API_KEY saknas (miljövariabel eller export-rad i ~/.zprofile / ~/.zshrc)')


def tts(text, voice, model, lang, key, settings):
    body = {'text': text, 'model_id': model}
    if lang:
        body['language_code'] = lang
    if settings:
        body['voice_settings'] = settings
    req = urllib.request.Request(f'https://api.elevenlabs.io/v1/text-to-speech/{voice}?output_format=mp3_44100_128',
                                 data=json.dumps(body).encode(), method='POST',
                                 headers={'xi-api-key': key, 'content-type': 'application/json'})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return r.read()
    except urllib.error.HTTPError as e:
        sys.exit(f'ElevenLabs svarade {e.code}: {e.read()[:300].decode(errors="ignore")}')


def transcribe(path, lang, key):
    boundary = uuid.uuid4().hex
    parts = []
    for name, val in (('model_id', 'scribe_v1'), ('language_code', lang or ''), ('tag_audio_events', 'false')):
        if val:
            parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{val}\r\n'.encode())
    parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="a.wav"\r\n'
                 f'Content-Type: audio/wav\r\n\r\n'.encode() + Path(path).read_bytes() + b'\r\n')
    parts.append(f'--{boundary}--\r\n'.encode())
    req = urllib.request.Request('https://api.elevenlabs.io/v1/speech-to-text', data=b''.join(parts), method='POST',
                                 headers={'xi-api-key': key, 'content-type': f'multipart/form-data; boundary={boundary}'})
    with urllib.request.urlopen(req, timeout=120) as r:
        return json.loads(r.read()).get('text', '').strip()


def duration(path):
    out = subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', str(path)],
                         capture_output=True, text=True).stdout
    return float(out.strip() or 0)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('storyboard', nargs='?')
    ap.add_argument('--check', action='store_true')
    ap.add_argument('--force', action='store_true')
    ap.add_argument('--list', action='store_true')
    ap.add_argument('--set-voice')
    a = ap.parse_args()
    if a.list:
        return list_voices(api_key())
    if a.set_voice:
        CONFIG.parent.mkdir(parents=True, exist_ok=True)
        CONFIG.write_text(json.dumps({**config(), 'voice': a.set_voice}, indent=1))
        return print(f'Standardröst sparad i {CONFIG}')
    if not a.storyboard:
        ap.error('storyboard.json saknas')
    sb_path = Path(a.storyboard).resolve()
    sb = json.loads(sb_path.read_text())
    v = sb.get('voice', {})
    voice, model, lang = v.get('id') or default_voice(), v.get('model', DEFAULT_MODEL), sb.get('lang', 'sv')
    if not voice:
        sys.exit('Ingen röst vald: kör voice.py --list och sedan --set-voice <id>, eller ange "voice": {"id": ...}')
    settings = v.get('settings')
    vo = sb_path.parent / 'vo'
    vo.mkdir(exist_ok=True)
    key = api_key()
    manifest = {}
    for i, sc in enumerate(sb['scenes']):
        text = (sc.get('say') or '').strip()
        if not text:
            continue
        h = hashlib.sha1(f'{voice}|{model}|{lang}|{json.dumps(settings)}|{text}'.encode()).hexdigest()[:12]
        mp3, wav = vo / f'{h}.mp3', vo / f'{h}.wav'
        if a.force or not mp3.exists():
            mp3.write_bytes(tts(text, voice, model, lang, key, settings))
            print(f'  röst {i:>2}: {text[:70]}')
        if a.force or not wav.exists():
            subprocess.run(['ffmpeg', '-y', '-v', 'error', '-i', str(mp3), '-af',
                            'silenceremove=start_periods=1:start_threshold=-50dB,areverse,'
                            'silenceremove=start_periods=1:start_threshold=-50dB,areverse,'
                            'loudnorm=I=-16:TP=-1.5:LRA=7', '-ar', '48000', '-ac', '2', str(wav)], check=True)
        manifest[str(i)] = {'file': f'vo/{wav.name}', 'duration': round(duration(wav), 3), 'text': text}
        if a.check:
            heard = transcribe(wav, lang, key)
            mark = '  ' if re.sub(r'\W', '', heard.lower()) == re.sub(r'\W', '', text.lower()) else '≠ '
            print(f'{mark}{i:>2} skript: {text}\n     hört:   {heard}')
    (vo / 'manifest.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=1))
    total = sum(m['duration'] for m in manifest.values())
    print(f'{len(manifest)} repliker, {total:.1f} s tal. Skrev {vo}/manifest.json')


if __name__ == '__main__':
    main()
