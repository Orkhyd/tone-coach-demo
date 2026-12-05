# Tone Coach

A Mandarin tone coach. Record a word or a pair of syllables and it draws your pitch on the five Chao levels, against native reference curves, so you can see which tone you actually produced. Live demo: https://tone-coach-demo.orkhyd.com

## What it does

- Tracks your pitch with a Praat-style analysis (Python, Parselmouth) and normalises it to your own range on the five Chao levels.
- Overlays the reference contour of a native voice on your own.
- Scores each syllable and flags the tone you were closest to, including tone sandhi.
- Practises single syllables, tone pairs, sandhi cases and tone duels, and keeps mastery, streak and blind spots locally.

## How the demo works

The demo runs entirely in your browser. The Python engine runs under Pyodide in a Web Worker, with a numpy port of Praat's pitch tracker standing in for Parselmouth. The demo covers words and tone pairs. There is no account and nothing is uploaded: recordings and progress stay on your device, and the Reset button in the banner wipes them.

Reference voices are pre-rendered with an open-licensed text-to-speech model. See `demo/voices/NOTICE.txt` for the model, its license and the voice attribution.

## Run locally

Needs [uv](https://docs.astral.sh/uv/) and ffmpeg.

```
uv sync
uv run uvicorn tone_coach.server:app --port 8000
```

The full app uses online text-to-speech for server-side references. To build the static demo (standard library only):

```
python demo/build.py     # static site in dist-demo/
```

Serve `dist-demo/` with any static server.

## License

MIT, see `LICENSE`. The reference voices and the fonts keep the licenses given in their notices.
