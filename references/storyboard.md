# Storyboard format

`storyboard.json` sits in the work folder. Relative paths (images, music) are resolved from that folder.

## Top level

| key | meaning |
|---|---|
| `lang` | narration language code for ElevenLabs and the card labels (`sv`, `en`; others fall back to English labels) |
| `voice` | optional `{"id": "...", "model": "eleven_v4", "settings": {...}}`; defaults to the voice saved with `voice.py --set-voice`, on Eleven v4 |
| `music` | `{"file": "music.mp3", "volume": 0.3}`, looped or trimmed to the film, faded and ducked under the voice |
| `accent` | hex colour for the prompt marker, cursor, chips and progress dots; pick one from the project |
| `agent` | the agent's name on mid-turn cards, `Claude` (default) or `Codex`; use `summary.agent` from prompts.json. A prompt scene or a single message can set its own `agent` when the project used both |
| `pixelArt` | `true`: upscale images with nearest-neighbour (crisp pixels) |
| `totalPrompts` | the "of N" on the cards; use `summary.prompts` from prompts.json |
| `typingSpeed` | characters per second, default 30 (long prompts are capped at about 3 s of typing) |
| `labels` | override card texts: `prompt` ("PROMPT {n} AV {total}"), `prompts` ("PROMPT {a}–{b} AV {total}"), `mid` ("SKICKAD MEDAN {agent} ARBETADE") |
| `clickVolume` | key-click level, default 1.0; 0 turns the clicks off |
| `output` | file name of the film, default `film.mp4` |

## Scenes

Every scene can have `say` (narration), `sayAt` (seconds after the scene starts; for prompts also `"result"` = when the card has finished typing), and `min` (minimum seconds). A scene lasts long enough for its narration, plus a little air.

**`title`** and **`end`**: `title`, `titleSize`, `subtitle`, `lines` (small mono lines, such as stats or the URL), `hero` (an image shown above the text, such as a logo), `heroCrop` (`[x, y, w, h]`, as for images), `heroHeight`, `image` (a blurred background), `top` (y of the first element).

**`prompt`**: one prompt, or several sent close together.
```json
{"type": "prompt", "n": 19, "when": "19:32", "midTurn": true,
 "prompt": "mnja pixkligheten blev inte bättre mer rundad, jag tänker mig lite mer högupplöst",
 "display": "(optional shortened text)",
 "images": [{"src": "images/025_193931.png", "caption": "Four times the pixels"}],
 "result": "(optional line shown under the card when there are no images)",
 "say": "A smoothing filter made it rounder, not better. So the whole game was redrawn at four times the resolution."}
```
`translation` (on the scene, or on each message below) shows a translation in small italics under the verbatim prompt once it has been typed; use it when the film's audience doesn't read the prompts' language.

`label` on a prompt scene replaces the card's "PROMPT n AV N" heading, e.g. `"label": "MEDDELANDE {n} AV {total} · FRÅN KOORDINATORN"` for a message another agent session sent.

Several messages on one card: `"prompt": [{"n": 5, "when": "15:28", "text": "...", "midTurn": false}, {...}]`.
The card types over a blurred glimpse of the scene's first image (or the last one shown). Then it shrinks to a chip in the top-left corner while the images play, each for an equal share of the remaining time.

**`images`**: images with no card, for a montage or the final product. Takes `images` and an optional `title` (shown as the first caption).

## Image options

| key | meaning |
|---|---|
| `src` | path |
| `caption` | short lower-third text |
| `crop` | `[x, y, w, h]` in pixels, or as fractions if every value is ≤ 1 |
| `fit` | `cover` (fill the frame, the default for 16:9-ish images) or `contain` (whole image over its own blurred copy, the default for other shapes) |
| `focus` | `[fx, fy]` centre of the zoom for `cover` images, default `[0.5, 0.5]` |
| `zoom` | `in`, `out` or `none` (default: alternating) |
| `pixel` | override `pixelArt` for this image |

## Example (short)

```json
{
  "lang": "en", "accent": "#d97757", "totalPrompts": 12,
  "music": {"file": "music.mp3", "volume": 0.3},
  "scenes": [
    {"type": "title", "hero": "images/logo.png", "title": "How it was prompted", "subtitle": "A weather app in an evening",
     "lines": ["12 prompts · 3 hours"], "say": "This is the story of an app made in one evening, with twelve prompts."},
    {"type": "prompt", "n": 1, "when": "18:02", "prompt": "make me a weather app for the pi on my wall",
     "images": [{"src": "images/004_181530.png", "caption": "First version"}],
     "say": "It began with one sentence. Fifteen minutes later the forecast was on the wall."},
    {"type": "prompt", "prompt": [{"n": 2, "when": "18:20", "text": "bigger text"}, {"n": 3, "when": "18:21", "text": "and dark mode"}],
     "result": "Readable from the sofa", "say": "Then came the small things that make it usable."},
    {"type": "end", "hero": "images/logo.png", "lines": ["github.com/me/weather"], "say": "Twelve prompts. One evening."}
  ]
}
```
