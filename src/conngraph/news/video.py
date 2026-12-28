"""Speech to text for Parliament videos, with Whisper on the local GPU (faster-whisper).

cdep.ro offers every plenary sitting as a video to download ("descarcă", /u02/plen/<year>/<date>….mp4).
Most sittings also have a written stenogram (steno.py), which is better than any transcription, so
only the videos without one are transcribed: the newest sittings (the stenogram comes out days later)
and joint sittings of both chambers. A transcript is split into blocks of about five minutes, each a
document linked to its place in the video (…mp4#t=<seconds>). It is a machine transcription: tier 2,
and marked so. The video is deleted after transcription unless ``keep`` is set; the transcript stays in
raw/video/<name>.json.

Needs the optional dependency: pip install "conngraph[video]" (faster-whisper; CUDA 12 + cuDNN 9 for GPU).
"""

from __future__ import annotations

import json
import re
import time
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from bs4 import BeautifulSoup

from ..sources.fetch import USER_AGENT, Fetcher, _ssl_context
from .index import NewsIndex

BASE = "https://www.cdep.ro"
LIST = BASE + "/ords/pls/steno/steno2015.video?sursa=1&an={year}&idl=1"
_VIDEO = re.compile(r"/u02/plen/(\d{4})/((\d{4})(\d{2})(\d{2})([a-z]*))\.mp4$", re.I)
BLOCK_SECONDS = 300


@dataclass
class Video:
    url: str
    name: str
    day: str          # yyyy-mm-dd
    joint: bool       # no "dep" in the name: a joint sitting of both chambers


def list_videos(body: bytes) -> list[Video]:
    soup = BeautifulSoup(body, "html.parser")
    found: dict[str, Video] = {}
    for tag in soup.find_all(["a", "source", "video"]):
        href = tag.get("href") or tag.get("src") or ""
        m = _VIDEO.search(href)
        if m:
            _, name, y, mo, d, suffix = m.groups()
            found[name] = Video(BASE + m.group(0), name, f"{y}-{mo}-{d}", "dep" not in suffix.lower())
    return sorted(found.values(), key=lambda v: v.name, reverse=True)


def blocks(segments: list[dict], seconds: int = BLOCK_SECONDS) -> list[dict]:
    """Group Whisper segments into blocks of about ``seconds``."""
    out: list[dict] = []
    for seg in segments:
        if not out or seg["start"] - out[-1]["start"] >= seconds:
            out.append({"start": seg["start"], "end": seg["end"], "text": []})
        out[-1]["text"].append(seg["text"].strip())
        out[-1]["end"] = seg["end"]
    return [{"start": b["start"], "end": b["end"], "text": " ".join(t for t in b["text"] if t)} for b in out]


def clock(seconds: float) -> str:
    s = int(seconds)
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}"


def download(url: str, path: Path, log: Callable[[str], None]) -> None:
    """Stream a large file to disk (resumes a partial download)."""
    have = path.stat().st_size if path.exists() else 0
    headers = {"User-Agent": USER_AGENT}
    if have:
        headers["Range"] = f"bytes={have}-"
    request = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(request, timeout=120, context=_ssl_context()) as response, \
            open(path, "ab" if have and response.status == 206 else "wb") as out:
        total = int(response.headers.get("Content-Length") or 0) + (have if response.status == 206 else 0)
        log(f"video: downloading {url} ({total / 1e9:.1f} GB)")
        while chunk := response.read(1 << 20):
            out.write(chunk)


def transcribe(path: Path, model_name: str = "large-v3-turbo", log: Callable[[str], None] = print) -> list[dict]:
    from faster_whisper import WhisperModel
    try:
        model = WhisperModel(model_name, device="cuda", compute_type="int8_float16")
    except Exception as exc:  # noqa: BLE001 - no GPU: the CPU works too, slowly
        log(f"video: GPU not usable ({exc}); using the CPU")
        model = WhisperModel(model_name, device="cpu", compute_type="int8")
    started = time.monotonic()
    segments, info = model.transcribe(str(path), language="ro", vad_filter=True, beam_size=5)
    out = [{"start": s.start, "end": s.end, "text": s.text} for s in segments]
    log(f"video: {clock(info.duration)} of audio transcribed in {clock(time.monotonic() - started)}")
    return out


def crawl_videos(index: NewsIndex, years: list[int], raw_dir: str | Path = "raw", max_videos: int = 2,
                 model_name: str = "large-v3-turbo", keep: bool = False, only_gaps: bool = True,
                 log: Callable[[str], None] = print) -> dict[str, int]:
    folder = Path(raw_dir) / "video"
    folder.mkdir(parents=True, exist_ok=True)
    fetcher = Fetcher(folder, delay=2.0, retries=2)
    run_id = index.start_run("video", "cdep.ro")
    totals = {"videos": 0, "blocks": 0, "seconds": 0}
    with index.lock:
        written = {r[0] for r in index.db.execute(
            "SELECT DISTINCT published FROM documents WHERE source = 'cdep-steno'")}
    try:
        todo: list[Video] = []
        for year in sorted(years, reverse=True):
            fetcher.refresh = True
            todo += list_videos(fetcher.get(LIST.format(year=year)).path.read_bytes())
            fetcher.refresh = False
        if only_gaps:
            todo = [v for v in todo if v.joint or v.day not in written]
        todo = [v for v in todo if not index.has(f"{v.url}#t=0")]
        log(f"video: {len(todo)} sittings with video and no transcript yet; doing {min(len(todo), max_videos)}")
        for video in todo[:max_videos]:
            transcript = folder / f"{video.name}.json"
            if transcript.exists():
                segments = json.loads(transcript.read_text(encoding="utf-8"))
            else:
                media = folder / f"{video.name}.mp4"
                download(video.url, media, log)
                segments = transcribe(media, model_name, log)
                transcript.write_text(json.dumps(segments, ensure_ascii=False), encoding="utf-8")
                if not keep:
                    media.unlink(missing_ok=True)
            what = "ședință comună" if video.joint else "Camera Deputaților"
            for n, block in enumerate(blocks(segments)):
                start = int(block["start"])
                index.add(url=f"{video.url}#t={start if n else 0}",  # the first block marks the video as done
                          source="cdep-video", crawler="video", kind="official", tier=2,
                          title=f"Video transcript: {what}, {video.day} ({clock(start)})", published=video.day,
                          text=block["text"],
                          extra={"video": video.url, "start": block["start"], "end": block["end"],
                                 "note": f"machine transcription (Whisper {model_name}); may contain errors"})
                totals["blocks"] += 1
            totals["videos"] += 1
            totals["seconds"] += int(segments[-1]["end"]) if segments else 0
        index.finish_run(run_id, "ok", len(todo), totals["blocks"],
                         f"{totals['videos']} videos, {clock(totals['seconds'])} of speech transcribed")
    except Exception as exc:  # noqa: BLE001
        index.finish_run(run_id, "failed", totals["videos"], totals["blocks"], f"{type(exc).__name__}: {exc}")
        raise
    return totals
