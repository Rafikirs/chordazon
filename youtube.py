"""
Downloads the audio track of a YouTube video (with yt-dlp) so it can be analyzed.

YouTube often refuses downloads coming from cloud servers, so every failure is turned into a
simple message that asks the user to upload the audio file instead.
"""
import glob
import os
import urllib.parse

import yt_dlp

MAX_DURATION = 15 * 60                   # seconds: longer videos are refused
MAX_FILE_SIZE = 60 * 1024 * 1024         # bytes: safety limit while downloading
ALLOWED_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com", "youtu.be"}


class DownloadError(ValueError):
    """The message of this error is shown to the user as it is."""


def clean_url(url):
    """Returns the URL if it points to YouTube, otherwise None (protects the server from other sites)."""
    url = (url or "").strip()
    if len(url) > 300:
        return None
    parts = urllib.parse.urlparse(url)
    if parts.scheme not in ("http", "https") or (parts.hostname or "").lower() not in ALLOWED_HOSTS:
        return None
    return url


def download_audio(url, folder):
    """Downloads the audio of the video into the folder and returns the path of the mp3 file."""
    options = {
        "format": "bestaudio/best",
        "outtmpl": os.path.join(folder, "audio.%(ext)s"),
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "socket_timeout": 15,
        "retries": 2,
        "max_filesize": MAX_FILE_SIZE,
        "postprocessors": [{"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "128"}],
    }
    try:
        with yt_dlp.YoutubeDL(options) as ydl:
            info = ydl.extract_info(url, download=False)
            if info.get("is_live") or (info.get("duration") or 0) > MAX_DURATION:
                raise DownloadError(
                    f"This video is too long or live. Videos must be shorter than {MAX_DURATION // 60} minutes.")
            ydl.process_ie_result(info, download=True)
    except DownloadError:
        raise
    except yt_dlp.utils.DownloadError as e:
        print("YouTube download failed:", str(e)[:300], flush=True)
        if "confirm you" in str(e) and "bot" in str(e):
            raise DownloadError("YouTube is blocking downloads from this server right now. "
                                "Please upload the audio file instead.")
        raise DownloadError("Could not download this video. Please upload the audio file instead.")
    except Exception as e:                              # noqa: BLE001 - we show a simple message
        print("YouTube download error:", repr(e)[:300], flush=True)
        raise DownloadError("Could not download this video. Please upload the audio file instead.")
    files = glob.glob(os.path.join(folder, "audio.mp3"))
    if not files:
        raise DownloadError("Could not download this video. Please upload the audio file instead.")
    return files[0]
