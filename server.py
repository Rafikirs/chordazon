"""
Server of the Chordazón website.

It does three things:
  1. /api/search : suggests songs while the user types (data from LRCLIB);
  2. /api/jobs   : receives an audio file (or a YouTube link) + the chosen song, computes the chords in the
                   background, fetches the lyrics and builds the PDF;
  3. serves the web page (the "static" folder).

Run it with: python -m uvicorn server:app --port 8000
"""
import glob
import json
import os
import queue
import shutil
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

import engine
import youtube

# ----------------------------------------------------------------------
# Settings
# ----------------------------------------------------------------------
LRCLIB = os.environ.get("LRCLIB_BASE", "https://lrclib.net")
USER_AGENT = "ChordazonWeb/0.1 (free personal project)"
MAX_UPLOAD_SIZE = 30 * 1024 * 1024       # 30 MB per audio file
EXTENSIONS = {".mp3", ".wav", ".m4a", ".ogg", ".flac"}
MAX_QUEUE_SIZE = 5                       # maximum number of waiting requests
RESULT_LIFETIME = 3600                   # results are deleted after 1 hour
DURATION_TOLERANCE = 10                  # seconds of difference allowed between audio and lyrics

WORK_DIR = tempfile.mkdtemp(prefix="chords_")
STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")

app = FastAPI(title="Chordazon")


# ----------------------------------------------------------------------
# Talking to LRCLIB
# ----------------------------------------------------------------------
def lrclib(path, params=None):
    url = LRCLIB + path
    if params:
        url += "?" + urllib.parse.urlencode(params)
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(request, timeout=15) as response:
        return json.load(response)


_search_cache = {}           # text -> (time, results), to spare LRCLIB
_calls_by_ip = {}            # ip -> list of call times


def too_many_calls(ip, limit=40, window=60):
    now = time.time()
    calls = [t for t in _calls_by_ip.get(ip, []) if now - t < window]
    calls.append(now)
    _calls_by_ip[ip] = calls
    return len(calls) > limit


@app.get("/api/search")
def search(q: str, request: Request):
    q = q.strip()[:100]
    if len(q) < 2:
        return []
    ip = request.client.host if request.client else "?"
    if too_many_calls(ip):
        raise HTTPException(429, "Too many searches, please wait a moment.")
    cache_key = q.lower()
    cached = _search_cache.get(cache_key)
    if cached and time.time() - cached[0] < 300:
        return cached[1]
    try:
        results = lrclib("/api/search", {"q": q})
    except (urllib.error.URLError, TimeoutError, ValueError):
        raise HTTPException(502, "The lyrics service is not responding.")
    suggestions, seen = [], set()
    for r in results:
        if not r.get("syncedLyrics"):          # only suggest songs we can place on the chords
            continue
        duplicate_key = (r["trackName"].lower(), r["artistName"].lower(), round(r.get("duration") or 0))
        if duplicate_key in seen:
            continue
        seen.add(duplicate_key)
        suggestions.append({
            "id": r["id"], "title": r["trackName"], "artist": r["artistName"],
            "album": r.get("albumName") or "", "duration": round(r.get("duration") or 0),
        })
        if len(suggestions) == 8:
            break
    _search_cache[cache_key] = (time.time(), suggestions)
    return suggestions


# ----------------------------------------------------------------------
# Background jobs
# ----------------------------------------------------------------------
JOBS = {}
JOB_QUEUE = queue.Queue()


def minutes_seconds(seconds):
    m, s = divmod(int(seconds), 60)
    return f"{m}:{s:02d}"


def process(job):
    folder = job["folder"]
    start = time.time()
    if job["youtube_url"]:
        job["state"] = "downloading"
        job["audio"] = youtube.download_audio(job["youtube_url"], folder)
        print(f"DOWNLOAD finished in {time.time() - start:.1f}s", flush=True)
    job["state"] = "analyzing"
    t_analysis = time.time()
    chords = engine.find_chords(job["audio"])
    chords_time = time.time() - t_analysis
    audio_duration = max((c["end_time"] for c in chords), default=0)

    job["state"] = "lyrics"
    t1 = time.time()
    track = lrclib(f"/api/get/{job['track_id']}")
    lyrics = engine.parse_lrc(track.get("syncedLyrics"))
    if not lyrics:
        raise ValueError("This song has no synced lyrics.")

    lyrics_time = time.time() - t1
    job["state"] = "pdf"
    t2 = time.time()
    key = engine.find_key(chords)
    lines = engine.align_chords_to_lyrics(chords, lyrics)
    title, artist = track["trackName"], track["artistName"]
    engine.create_pdf(os.path.join(folder, "chords.pdf"), engine.STYLES["songbook"], title, artist, key, lines)
    with open(os.path.join(folder, "chords.txt"), "w", encoding="utf-8") as f:
        f.write(engine.to_plain_text(title, artist, key, lines))

    print(f"TIMING chords={chords_time:.1f}s lyrics={lyrics_time:.1f}s pdf={time.time() - t2:.1f}s "
          f"total={time.time() - start:.1f}s (queue wait={start - job['created']:.1f}s)", flush=True)
    warnings = []
    lyrics_duration = track.get("duration") or 0
    if lyrics_duration and abs(audio_duration - lyrics_duration) > DURATION_TOLERANCE:
        warnings.append(
            f"Your file is {minutes_seconds(audio_duration)} long but the lyrics are {minutes_seconds(lyrics_duration)}: "
            "the chords may be out of sync. Check that it is the same version of the song.")
    job["result"] = {
        "title": title, "artist": artist, "key": key,
        "blocks": engine.blocks_for_web(lines), "warnings": warnings,
    }
    job["state"] = "done"


def worker():
    """One computation at a time: the free server is small."""
    start = time.time()
    try:                                    # warm-up: the first real song will be faster
        engine.warm_up()
        print(f"WARM-UP finished in {time.time() - start:.1f}s", flush=True)
    except Exception as e:                  # noqa: BLE001 - not blocking
        print("Warm-up failed:", repr(e), flush=True)
    while True:
        job_id = JOB_QUEUE.get()
        job = JOBS.get(job_id)
        if not job:
            continue
        try:
            process(job)
        except urllib.error.URLError:
            job["state"], job["error"] = "error", "The lyrics service is not responding. Please try again in a moment."
        except ValueError as e:
            job["state"], job["error"] = "error", str(e)
        except Exception as e:                          # noqa: BLE001 - we show a simple message
            print("Error while processing:", repr(e))
            job["state"], job["error"] = "error", "Could not analyze this audio file."
        finally:
            for path in glob.glob(os.path.join(job["folder"], "audio.*")):
                try:
                    os.remove(path)                      # the audio is never kept
                except OSError:
                    pass


def cleaner():
    while True:
        time.sleep(300)
        limit = time.time() - RESULT_LIFETIME
        for job_id, job in list(JOBS.items()):
            if job["created"] < limit and job["state"] in ("done", "error"):
                shutil.rmtree(job["folder"], ignore_errors=True)
                JOBS.pop(job_id, None)


threading.Thread(target=worker, daemon=True).start()
threading.Thread(target=cleaner, daemon=True).start()


@app.post("/api/jobs")
async def create_job(track_id: int = Form(...), file: UploadFile | None = File(None), youtube_url: str = Form("")):
    youtube_url = youtube_url.strip()
    if bool(file and file.filename) == bool(youtube_url):
        raise HTTPException(400, "Please provide either an audio file or a YouTube link.")
    if youtube_url:
        youtube_url = youtube.clean_url(youtube_url)
        if not youtube_url:
            raise HTTPException(400, "This does not look like a YouTube link.")
    else:
        extension = os.path.splitext(file.filename or "")[1].lower()
        if extension not in EXTENSIONS:
            raise HTTPException(400, "Unsupported format. Please use an mp3, wav, m4a, ogg or flac file.")
    if JOB_QUEUE.qsize() >= MAX_QUEUE_SIZE:
        raise HTTPException(429, "The site is very busy right now, please try again in a few minutes.")
    job_id = uuid.uuid4().hex
    folder = os.path.join(WORK_DIR, job_id)
    os.makedirs(folder)
    audio_path = None
    if not youtube_url:
        audio_path = os.path.join(folder, "audio" + extension)
        size = 0
        with open(audio_path, "wb") as out:
            while True:
                chunk = await file.read(1024 * 1024)
                if not chunk:
                    break
                size += len(chunk)
                if size > MAX_UPLOAD_SIZE:
                    out.close()
                    shutil.rmtree(folder, ignore_errors=True)
                    raise HTTPException(413, "File too large (30 MB maximum).")
                out.write(chunk)
    JOBS[job_id] = {"state": "queued", "track_id": track_id, "audio": audio_path, "youtube_url": youtube_url,
                    "folder": folder, "created": time.time()}
    JOB_QUEUE.put(job_id)
    return {"id": job_id}


@app.get("/api/jobs/{job_id}")
def job_status(job_id: str):
    job = JOBS.get(job_id)
    if not job:
        raise HTTPException(404, "Request not found or expired.")
    response = {"state": job["state"]}
    if job["state"] == "queued":
        response["position"] = list(JOB_QUEUE.queue).index(job_id) + 1 if job_id in JOB_QUEUE.queue else 1
    if job["state"] == "error":
        response["error"] = job["error"]
    if job["state"] == "done":
        response["result"] = job["result"]
    return response


def download_name(job, extension):
    r = job["result"]
    clean = "".join(c for c in f"{r['title']} - {r['artist']}" if c.isalnum() or c in " -_'").strip()
    return (clean or "chords") + extension


@app.get("/api/jobs/{job_id}/pdf")
def download_pdf(job_id: str):
    job = JOBS.get(job_id)
    if not job or job["state"] != "done":
        raise HTTPException(404, "Result not found or expired.")
    return FileResponse(os.path.join(job["folder"], "chords.pdf"), media_type="application/pdf",
                        filename=download_name(job, ".pdf"))


@app.get("/api/jobs/{job_id}/txt")
def download_txt(job_id: str):
    job = JOBS.get(job_id)
    if not job or job["state"] != "done":
        raise HTTPException(404, "Result not found or expired.")
    return FileResponse(os.path.join(job["folder"], "chords.txt"), media_type="text/plain; charset=utf-8",
                        filename=download_name(job, ".txt"))


# The web page (always last, so it does not hide /api)
app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
