# prompt-film

A [Claude Code](https://claude.com/claude-code) skill that makes a narrated **making-of film** of a project: how it
was prompted into existence, prompt by prompt.

![Frames from a prompt film](docs/example.jpg)

Claude Code and [Codex](https://github.com/openai/codex) both keep a transcript of every session: what you
typed, what the agent did, and every image it looked at along the way (renders, browser screenshots, contact
sheets), plus, for Codex, the images it generated. This skill reads either or both (a project built with
both agents gets one merged story) and turns that into a 1–3 minute film:

- each prompt is **typed out verbatim** on a chat card, typos and all, with its number and time, and a
  note when it was sent while the agent was still working;
- the card shrinks to a chip in the corner and **what the prompt produced** fills the screen, often the
  actual intermediate state from the transcript, not just the finished product;
- an **ElevenLabs narrator** (Eleven v4, ideally your own cloned voice) tells what happened;
- a **background track** (generated with Suno, or the project's own music) is ducked under the voice,
  with soft key clicks while typing; loudness −14 LUFS, plus an `.srt` subtitle file.

Claude does the storytelling: it picks which prompts get their own scene, groups the small ones, chooses
the images and writes the narration. The scripts do the rest.

## Install

```bash
git clone https://github.com/fltman/prompt-film ~/.claude/skills/prompt-film
cd ~/.claude/skills/prompt-film
python3 -m venv .venv && .venv/bin/pip install pillow
```

Needs `ffmpeg`, an ElevenLabs API key in `ELEVENLABS_API_KEY` (or an `export` line in your shell profile),
and optionally the Suno MCP tools for the music. Choose a default narrator once:

```bash
.venv/bin/python scripts/voice.py --list            # your voices, cloned ones first
.venv/bin/python scripts/voice.py --set-voice <id>  # saved in ~/.config/prompt-film/config.json
```

## Use

In a project you built with Claude Code or Codex, ask for it in your own words, for example *"make a film of how
this was prompted"* or *"gör en video om hur det här promptades fram"*. Claude follows `SKILL.md`:

1. `scripts/extract.py`: prompts, mid-turn messages, tools used, files changed, git commits and all
   transcript images, into a work folder (keep it out of git; transcripts are private material)
2. `scripts/sheet.py`: a contact sheet of the images to choose from
3. Claude writes `storyboard.json` (format in `references/storyboard.md`)
4. `scripts/voice.py --check`: narration per scene, verified with speech-to-text
5. music: Suno or your own file
6. `scripts/render.py --preview`, then the full 1920×1080 render, with a contact sheet of every scene
   for checking

Obvious secrets in prompts (API keys, tokens) are redacted automatically. Read the prompts before you
publish a film anyway.

Card labels exist in Swedish and English; other languages can override them in the storyboard.

## License

MIT
