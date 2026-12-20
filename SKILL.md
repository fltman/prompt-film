---
name: prompt-film
description: Make a narrated "how it was prompted" video (a making-of) of a project built with Claude Code or Codex. It reads the session transcripts of either agent (~/.claude/projects, ~/.codex/sessions) for the user's prompts in order, including messages sent while the agent was working, plus the screenshots the agent looked at and the images it generated along the way, the git history and the project's own images. It renders a 1080p film where each prompt is typed out on a chat card and then shrinks away to show what it produced, with an ElevenLabs narrator (Eleven v4, ideally the user's own cloned voice), a background track (Suno or the project's own music), key clicks and subtitles. Use it whenever the user wants a making-of, a "how this was built/prompted" video, a prompt timeline or recap film, or wants to show others how a project came to be with Claude or Codex. Example requests include "gör en video om hur det här promptades fram", "making of-film", "visa mina promptar i en video", "hur byggde vi det här, som film" and "prompt journey video", even if they don't say "skill" or "transcript".
---

# Prompt film

A short film that retells how a project was made, prompt by prompt. The prompts appear verbatim on screen, typos included, because that is the charm. They are typed out one at a time, and the narrator tells what happened as a result. The film shows the real intermediate states: Claude Code and Codex both store every image the agent looked at during the session (renders, browser screenshots, contact sheets) inside the transcript, and Codex keeps the images it generated in `~/.codex/generated_images`, so the film can show what the project actually looked like after each prompt, not only the finished product.

Scripts live in `scripts/` next to this file. They run with the skill's own Python, which has Pillow:

```bash
SK=~/.claude/skills/prompt-film
PY=$SK/.venv/bin/python   # if missing: python3 -m venv $SK/.venv && $SK/.venv/bin/pip install pillow
```

Also needed: `ffmpeg`/`ffprobe`, and an ElevenLabs key in `ELEVENLABS_API_KEY` or in an `export` line in a shell profile (`~/.zprofile`, `~/.zshrc`…). `voice.py` reads it there by itself and never prints it.

## Workflow

### 1. Extract the story

```bash
python3 $SK/scripts/extract.py --project <project dir> --out <work dir>
```

It reads both Claude Code sessions (`~/.claude/projects`) and Codex sessions (`~/.codex/sessions`, matched on the session's working folder) and merges them in time order, so a project built with both agents gets one story. Codex's automatic guardian reviews and other sub-agent threads are skipped, like Claude Code's sidechains. So are Claude Code sessions that Codex Desktop imported into its own store (listed in `~/.codex/external_agent_session_imports.json`), since the originals are read directly.

Use a work folder git ignores, such as `<project>/dist/prompt-film` if `dist/` is ignored, so private transcript material is never committed. Check with `git check-ignore`; if nothing fits, add the folder to `.git/info/exclude`, which stays local. The script prints the prompt list and writes:

- `prompts.json`. For every prompt it holds the time, whether it was sent mid-turn, the tools used, the files changed, the git commits made, the images the agent looked at, the agent's closing reply, and which agent it went to (`agent`: `claude` or `codex`). The reply is the best source for what the prompt led to. `answer: true` marks the user's pick when Codex asked a question with options; these are usually best grouped with the prompt before them or left out. `summary.agent` names the agent most prompts went to.
- `images/`. All transcript images, named `NNN_HHMMSS`.

Options: `--since 2026-12-01` and `--session <id>` (a Claude Code session id or a Codex thread id) narrow it down when the project folder holds many unrelated sessions. `--source claude` or `--source codex` reads only one agent's transcripts.

Obvious secrets such as keys and tokens are redacted automatically. Still read the prompts: drop or shorten any with personal data about other people, passwords, addresses and the like. Prompts that only point at where a secret lives are fine.

### 2. Look at the material

```bash
$PY $SK/scripts/sheet.py <work>/images --out <work>/sheet.png --cols 8
```

Look at the sheet with Read. Pick the images that show progress, such as the first rough version, the before and after of a piece of feedback, and the finished thing. Skip duplicates, system dialogs and debugging views. Also use the project's own screenshots, assets, icons and frames from any demo video (`ffmpeg -ss <t> -i video.mp4 -frames:v 1 x.png`). Late scenes often look better with the polished project images than with the transcript's rough ones.

### 3. Write the storyboard

Write `<work>/storyboard.json`. Read `references/storyboard.md` for the format and an example. Guidelines:

- **Length**: about 1.5–3 minutes. Each prompt scene runs about 4–8 s. With more than about 20 prompts, group the small ones, such as "ja", "okej kör" or a follow-up sent seconds later, into one card with several messages, and leave out pure housekeeping prompts. Keep the original prompt numbers, so the gaps stay honest.
- **Story arc**: the opening idea, then the first playable or working version, then the feedback loops (show the before and after, and keep the detours that didn't work, which are the best part), then polish, then shipping. End with the finished product and a few stats from `summary`.
- **Narration**: in the user's language, past tense, warm and a little dry. Write 1–2 short sentences per scene, and never more than about 25 words, since the viewer is also reading the prompt. Don't read the prompt aloud, because it is on screen. Say what came of it ("A half hour later there was a lobby…"). Name the agent that did the work ("Claude", "Codex", from the prompt's `agent`) or use the passive voice, and don't claim things the transcript doesn't support.
- **Prompt text**: verbatim. Shorten only long prompts, with "…", using `display` or the message `text`. For an audience that doesn't read the prompts' language, add `translation` (the prompts stay verbatim, the translation appears in small italics under them).
- **Images**: 1–3 per prompt scene, each with an optional short `caption`. A scene with nothing to show gets a `result` line, for example "→ 60 % of the speed".
- Set `pixelArt: true` for pixel-art projects, so upscaling stays crisp.
- Set `agent` to `summary.agent` (`"Claude"` or `"Codex"`). It names the agent on mid-turn cards ("SENT WHILE CODEX WAS WORKING").

### 4. Voice

```bash
$PY $SK/scripts/voice.py <work>/storyboard.json --check
```

The narration uses `eleven_v4` and the user's default voice from `~/.config/prompt-film/config.json` (or `PROMPT_FILM_VOICE_ID`). If none is set yet, run `voice.py --list`. Cloned voices are listed first, and a clone of the user's own voice suits a making-of best. Ask the user which voice to use, then save it with `voice.py --set-voice <id>`. One storyboard can use another voice with `"voice": {"id": …}`. `--check` runs every clip through speech-to-text. Where the heard text differs in more than punctuation or the spelling of a name, respell the word in `say` (phonetically if needed) and run it again. Only changed lines are regenerated.

### 5. Music

The film needs a background track that sits under the voice. Use the project's own music if it fits. Otherwise, if the Suno tools are connected, generate one instrumental (`mcp__suno__audio-create`, `instrumental: true`, `duration` a bit longer than the film), styled to the project but calm. Something like "warm lo-fi electronica, soft synth arpeggios, mellow keys, gentle drums, uplifting, spacious mix, background bed for narration", plus a flavour from the project (chiptune, orchestral, acoustic…). Downloading costs a Suno download credit, so ask the user before `confirm: true`. Save it as `<work>/music.mp3` and set `"music": {"file": "music.mp3", "volume": 0.3}`. The renderer ducks it under the voice.

### 6. Render and check

```bash
$PY $SK/scripts/render.py <work>/storyboard.json --preview   # half size, 15 fps, fast
$PY $SK/scripts/render.py <work>/storyboard.json             # 1920×1080, 30 fps
```

Each render writes `<name>-sheet.jpg`, with one frame of every typed card and every result. Look at it with Read before showing the user anything. Check for:
- cut-off text
- an image that doesn't match its line
- a card that covers what the image is about. Use `crop` or `focus` on the image, or pick another.

Check the audio with `ffmpeg -i film.mp4 -af ebur128 -f null -`; integrated loudness should be about −14 LUFS.

### 7. Deliver

Open the film (`open film.mp4`). Tell the user:
- the path to the film and the `.srt` subtitles
- the length
- the voice and music used
- which prompts were grouped or left out, and why

Offer to change the narration, the image choices or the music.
