# Chordazón

Search for a song, drop its audio file, get the lyrics with the chords above them, as a web page and a PDF.

## How it works

1. `static/` is the web page (HTML, CSS, JavaScript). It asks the server for song suggestions, uploads the audio file, then polls the job until the result is ready.
2. `server.py` is the web server (FastAPI). It suggests songs and fetches synced lyrics from [LRCLIB](https://lrclib.net), runs one analysis at a time in a background worker, and serves the PDF and text downloads.
3. `engine.py` is the engine. It detects the chords with `lv-chordia`, estimates the key, aligns the chords with the timed lyrics, and draws the PDF with `fpdf2`.

## Files

| File or folder     | Role                                               |
| ------------------ | -------------------------------------------------- |
| `server.py`        | HTTP API and background job queue                  |
| `engine.py`        | chord detection, alignment, PDF creation           |
| `youtube.py`       | downloads the audio of a YouTube video (yt-dlp)    |
| `static/`          | web page, images and favicons                      |
| `fonts/`           | fonts used in the PDF                              |
| `Dockerfile`       | recipe of the container image (used by Cloud Run)  |
| `requirements.txt` | Python dependencies                                |

## API

| Route                          | Purpose                                              |
| ------------------------------ | ---------------------------------------------------- |
| `GET /api/search?q=...`        | song suggestions that have synced lyrics             |
| `POST /api/jobs`               | form fields `track_id` and either `file` or `youtube_url`; returns a job id |
| `GET /api/jobs/{id}`           | job state: `queued`, `downloading`, `analyzing`, `lyrics`, `pdf`, `done`, `error` |
| `GET /api/jobs/{id}/pdf`       | the chord sheet as a PDF                             |
| `GET /api/jobs/{id}/txt`       | the chord sheet as plain text                        |

## Environment variables

| Variable      | Default               | Meaning                                                  |
| ------------- | --------------------- | -------------------------------------------------------- |
| `NUM_CORES`   | `1`                   | number of CPUs given to the service                      |
| `NUM_MODELS`  | `5`                   | number of chord models in the ensemble (fewer = faster)  |
| `LRCLIB_BASE` | `https://lrclib.net`  | lyrics service address (useful for tests)                |
| `FAKE_CHORDS` | unset                 | if set, skips the real analysis (test mode only)         |
| `PORT`        | `8080`                | port used inside the container                           |

## Run it locally

```
pip install -r requirements.txt
python -m uvicorn server:app --port 8000
```

Then open http://localhost:8000.

See `DEPLOY.md` to put it online.
