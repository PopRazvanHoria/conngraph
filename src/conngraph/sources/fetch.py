"""A polite, caching HTTP fetcher.

Every response is kept under raw/<source>/ with a small metadata file, so:
- a page is downloaded once and later runs reuse it (no load on the source),
- extractors can be rerun on old documents when new edge types are added (SPEC.md, section 5).
"""

from __future__ import annotations

import hashlib
import json
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

USER_AGENT = "conngraph/0.2 (open-source research tool)"


def _ssl_context() -> ssl.SSLContext:
    """Verify certificates with the operating system's trust store when possible.

    Some Romanian public sites use roots (e.g. certSIGN) that are in the Windows/macOS store
    but not in Python's own list. Verification stays on either way.
    """
    try:
        import truststore
        return truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    except ImportError:
        return ssl.create_default_context()


@dataclass
class Document:
    id: str
    url: str
    path: Path
    sha256: str
    retrieved_at: str
    from_cache: bool

    def text(self) -> str:
        return self.path.read_bytes().decode("utf-8", errors="replace")


class Fetcher:
    def __init__(self, cache_dir: str | Path, delay: float = 1.0, refresh: bool = False,
                 retries: int = 3, timeout: float = 60.0):
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.delay = delay
        self.refresh = refresh
        self.retries = retries
        self.timeout = timeout
        self._last_request = 0.0
        self._context = _ssl_context()
        self.downloaded = 0
        self.cached = 0

    @staticmethod
    def document_id(url: str, data: dict[str, str] | None = None) -> str:
        key = url if not data else url + "?" + urllib.parse.urlencode(sorted(data.items()))
        return hashlib.sha256(key.encode("utf-8")).hexdigest()[:24]

    def get(self, url: str, data: dict[str, str] | None = None, suffix: str = ".html") -> Document:
        """GET the url (or POST ``data`` as a form). Served from the cache when possible."""
        doc_id = self.document_id(url, data)
        body_path = self.cache_dir / f"{doc_id}{suffix}"
        meta_path = self.cache_dir / f"{doc_id}.meta.json"
        if body_path.exists() and meta_path.exists() and not self.refresh:
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            self.cached += 1
            return Document(doc_id, meta["url"], body_path, meta["sha256"], meta["retrieved_at"], True)

        body = self._download(url, data)
        sha = hashlib.sha256(body).hexdigest()
        retrieved_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        body_path.write_bytes(body)
        meta_path.write_text(json.dumps(
            {"url": url, "form": data, "sha256": sha, "retrieved_at": retrieved_at, "bytes": len(body)},
            ensure_ascii=False, indent=1), encoding="utf-8")
        self.downloaded += 1
        return Document(doc_id, url, body_path, sha, retrieved_at, False)

    def _download(self, url: str, data: dict[str, str] | None) -> bytes:
        payload = urllib.parse.urlencode(data).encode("utf-8") if data else None
        last_error: Exception | None = None
        for attempt in range(self.retries):
            wait = self.delay - (time.monotonic() - self._last_request)
            if wait > 0:
                time.sleep(wait)
            self._last_request = time.monotonic()
            request = urllib.request.Request(url, data=payload, headers={"User-Agent": USER_AGENT})
            try:
                with urllib.request.urlopen(request, timeout=self.timeout, context=self._context) as response:
                    return response.read()
            except (urllib.error.URLError, TimeoutError) as exc:
                last_error = exc
                if isinstance(exc, urllib.error.HTTPError) and exc.code in (403, 404, 410):
                    break
                pause = self.delay * 2 ** (attempt + 1)
                if isinstance(exc, urllib.error.HTTPError) and exc.code == 429:
                    # Too many requests: wait as long as the server asks (Retry-After), at least a minute.
                    retry_after = exc.headers.get("Retry-After", "") if exc.headers else ""
                    pause = max(60.0, float(retry_after) if retry_after.isdigit() else 0.0)
                time.sleep(pause)
        raise OSError(f"could not fetch {url}: {last_error}")
