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


# What archive.org says about a film (stored in films.archive_status). Anything but "ok" means the player will not show it.
#   ok           the item exists and lists a video file
#   missing      archive.org has no such item (removed, or the identifier is wrong)
#   dark         the item is hidden ("dark") on archive.org
#   restricted   only signed-in or borrowing users may watch it
#   no_video     the item exists but lists no video file
#   unreachable  archive.org could not be asked (not a verdict on the film: check again later)
ARCHIVE_PROBLEMS = {
    "missing": "archive.org says this film is not there any more (it may have been removed, or the link in the spreadsheet may be wrong).",
    "dark": "archive.org has hidden this film (it may be under review or taken down), so it cannot be played here.",
    "restricted": "archive.org only lets signed-in or borrowing visitors watch this film, so it cannot be played here.",
    "no_video": "archive.org lists no video file for this film, so there is nothing to play.",
}


def classify_item(metadata) -> str:
    """The verdict (see ARCHIVE_PROBLEMS) for what archive.org's metadata API returned for one item."""
    if not isinstance(metadata, dict) or not metadata:
        return "missing"                                   # an unknown item comes back as an empty answer
    if metadata.get("is_dark"):
        return "dark"
    meta = metadata.get("metadata") if isinstance(metadata.get("metadata"), dict) else {}
    if str(meta.get("access-restricted-item", "")).lower() in ("true", "1", "yes"):
        return "restricted"
    files = [f for f in (metadata.get("files") or []) if isinstance(f, dict)]
    if not any(str(f.get("name") or "").lower().endswith(VIDEO_EXTENSIONS) for f in files):
        return "no_video"
    return "ok"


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

    def check_item(self, identifier: str) -> str:
        """Ask archive.org whether the film can be played: one of `ok`, `missing`, `dark`, `restricted`, `no_video`, or
        `unreachable` when archive.org could not be asked (so it says nothing about the film)."""
        try:
            r = requests.get(f"https://archive.org/metadata/{identifier}", timeout=20)
            if r.status_code == 404:
                return "missing"
            r.raise_for_status()
            return classify_item(r.json())
        except Exception as e:
            logger.warning("check_item failed for %s: %s", identifier, e)
            return "unreachable"

    def check_items(
        self,
        identifiers: list[str],
        workers: int = 10,
        progress: Optional[Callable[[str, int, Optional[int]], None]] = None,
    ) -> dict[str, str]:
        """Check many films concurrently: {identifier: verdict}."""
        from concurrent.futures import ThreadPoolExecutor, as_completed
        verdicts: dict[str, str] = {}
        total = len(identifiers)
        if progress:
            progress("check", 0, total)
        with ThreadPoolExecutor(max_workers=workers) as executor:
            futures = {executor.submit(self.check_item, ident): ident for ident in identifiers}
            for done, future in enumerate(as_completed(futures), 1):
                verdicts[futures[future]] = future.result()
                if progress:
                    progress("check", done, total)
        return verdicts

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
