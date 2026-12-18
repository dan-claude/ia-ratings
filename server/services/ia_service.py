import logging
import requests
from typing import Callable, Optional

logger = logging.getLogger(__name__)


VIDEO_EXTENSIONS = (".mp4", ".m4v", ".mov", ".mkv", ".avi", ".webm", ".ogv", ".mpg", ".mpeg", ".mpeg4", ".wmv", ".flv")


def parse_length(value) -> Optional[int]:
    """A running time as archive.org writes it ("123.4" seconds, "2:03", "1:02:03") in whole seconds, or None."""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        seconds = float(value)
    else:
        text = str(value).strip()
        if not text:
            return None
        try:
            if ":" in text:
                seconds = 0.0
                for part in text.split(":"):
                    seconds = seconds * 60 + float(part)
            else:
                seconds = float(text)
        except ValueError:
            return None
    seconds = int(round(seconds))
    return seconds if seconds > 0 else None


def longest_video_length(metadata: dict) -> Optional[int]:
    """The longest running time among an item's video files (its `files` list), else the item's own `runtime`."""
    best = None
    for f in metadata.get("files") or []:
        if not isinstance(f, dict):
            continue
        name = str(f.get("name") or "").lower()
        if not name.endswith(VIDEO_EXTENSIONS):
            continue
        n = parse_length(f.get("length"))
        if n and (best is None or n > best):
            best = n
    if best is None:
        meta = metadata.get("metadata") or {}
        runtime = meta.get("runtime") if isinstance(meta, dict) else None
        if isinstance(runtime, list):
            runtime = runtime[0] if runtime else None
        best = parse_length(runtime)
    return best


class InternetArchiveService:
    """Reads film titles and running times from archive.org (the spreadsheet has neither)."""

    def fetch_title(self, identifier: str) -> Optional[str]:
        """Fetch an item's title from the metadata API. Returns None on failure/absence."""
        url = f"https://archive.org/metadata/{identifier}/metadata/title"
        try:
            r = requests.get(url, timeout=15)
            r.raise_for_status()
            result = r.json().get("result")
            if isinstance(result, list):
                result = result[0] if result else None
            if isinstance(result, str) and result.strip():
                return result.strip()
            return None
        except Exception as e:
            logger.warning("fetch_title failed for %s: %s", identifier, e)
            return None

    def fetch_titles(
        self,
        identifiers: list[str],
        workers: int = 10,
        progress: Optional[Callable[[str, int, Optional[int]], None]] = None,
    ) -> dict[str, str]:
        """Look up titles for many items concurrently. Items without a title are omitted."""
        from concurrent.futures import ThreadPoolExecutor, as_completed
        titles: dict[str, str] = {}
        total = len(identifiers)
        if progress:
            progress("titles", 0, total)
        with ThreadPoolExecutor(max_workers=workers) as executor:
            futures = {executor.submit(self.fetch_title, ident): ident for ident in identifiers}
            for done, future in enumerate(as_completed(futures), 1):
                title = future.result()
                if title:
                    titles[futures[future]] = title
                if progress:
                    progress("titles", done, total)
        return titles

    def fetch_length(self, identifier: str) -> Optional[int]:
        """An item's running time in seconds (its longest video file), or None if archive.org lists none."""
        try:
            r = requests.get(f"https://archive.org/metadata/{identifier}", timeout=20)
            r.raise_for_status()
            data = r.json()
            return longest_video_length(data) if isinstance(data, dict) else None
        except Exception as e:
            logger.warning("fetch_length failed for %s: %s", identifier, e)
            return None

    def fetch_lengths(
        self,
        identifiers: list[str],
        workers: int = 10,
        progress: Optional[Callable[[str, int, Optional[int]], None]] = None,
    ) -> dict[str, int]:
        """Look up running times for many items concurrently. Items with no known length are omitted."""
        from concurrent.futures import ThreadPoolExecutor, as_completed
        lengths: dict[str, int] = {}
        total = len(identifiers)
        if progress:
            progress("lengths", 0, total)
        with ThreadPoolExecutor(max_workers=workers) as executor:
            futures = {executor.submit(self.fetch_length, ident): ident for ident in identifiers}
            for done, future in enumerate(as_completed(futures), 1):
                seconds = future.result()
                if seconds:
                    lengths[futures[future]] = seconds
                if progress:
                    progress("lengths", done, total)
        return lengths
