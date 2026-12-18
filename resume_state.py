"""Download state persisted to disk so an interrupted download can be resumed.

Stores the FuckingFast page of each part, its last resolved download URL
(re-resolved when it expires) and which byte ranges of the temp file are
already written.
"""
import json
import os
import threading
import time
from datetime import datetime

from download_log import log

STATE_FILE = "pending_download.json"
SAVE_INTERVAL = 1.0  # seconds


def load_state():
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            state = json.load(f)
        if isinstance(state, dict) and state.get("parts"):
            return state
    except (OSError, ValueError):
        pass
    return None


def delete_state():
    if os.path.exists(STATE_FILE):
        os.remove(STATE_FILE)


def _write_state(state):
    tmp = STATE_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)
    os.replace(tmp, STATE_FILE)  # atomic, never left half-written


def create_state(game_link, game_name, page_links, dest_folder):
    """Starts a new download, replacing any pending one."""
    state = {
        "game_link": game_link,
        "name": game_name or game_link,
        "dest_folder": dest_folder,
        "started_at": datetime.now().strftime("%d/%m/%Y %H:%M"),
        "parts": [
            {"page": page, "url": None, "file": None, "size": None,
             "done": False, "have": []}
            for page in page_links
        ],
    }
    _write_state(state)
    return state


def _ranges(part):
    """Written [start, end) ranges; older versions saved [start, end, pos] segments."""
    if "have" in part:
        return [list(r) for r in part["have"]]
    return [[start, pos] for start, _end, pos in part.get("segments", []) if pos > start]


def _add_range(ranges, start, end):
    merged = []
    for s, e in sorted(ranges + [[start, end]]):
        if merged and s <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], e)
        else:
            merged.append([s, e])
    return merged


def part_bytes_done(part):
    if part["done"]:
        return part["size"] or 0
    return sum(end - start for start, end in _ranges(part))


def summarize(state):
    """Returns (finished parts, total parts, bytes downloaded, known total bytes)."""
    parts = state["parts"]
    finished = sum(1 for p in parts if p["done"])
    downloaded = sum(part_bytes_done(p) for p in parts)
    known = sum(p["size"] or 0 for p in parts)
    return finished, len(parts), downloaded, known


class ResumeTracker:
    """Thread-safe access to the state while downloading."""

    def __init__(self, state):
        self.state = state
        self._lock = threading.Lock()
        self._last_save = 0.0

    @classmethod
    def load(cls):
        state = load_state()
        return cls(state) if state else None

    @property
    def dest_folder(self):
        return self.state["dest_folder"]

    def _part(self, index):
        parts = self.state["parts"]
        return parts[index] if 0 <= index < len(parts) else None

    def part_count(self):
        return len(self.state["parts"])

    def page(self, index):
        return self.state["parts"][index]["page"]

    def saved_url(self, index):
        return self.state["parts"][index].get("url")

    def set_url(self, index, url):
        with self._lock:
            self.state["parts"][index]["url"] = url
        self.save(force=True)

    def initial_progress(self):
        """Returns ({index: bytes done}, {index: size}) for all parts."""
        with self._lock:
            done = {i: part_bytes_done(p) for i, p in enumerate(self.state["parts"])}
            sizes = {i: p["size"] for i, p in enumerate(self.state["parts"]) if p["size"]}
        return done, sizes

    def completed_file(self, index):
        """(filename, size) if the part is finished and still on disk, else None."""
        part = self._part(index)
        if not part or not part["done"] or not part["file"]:
            return None
        path = os.path.join(self.dest_folder, part["file"])
        if os.path.exists(path) and os.path.getsize(path) == part["size"]:
            return part["file"], part["size"]
        return None

    def resumable_ranges(self, index, filename, total, temp_path):
        """Written ranges, if the temp file still holds them; else None."""
        part = self._part(index)
        if not part or part["done"] or part["file"] != filename or part["size"] != total:
            return None
        ranges = _ranges(part)
        if not ranges or not os.path.exists(temp_path):
            return None
        size = os.path.getsize(temp_path)
        if size > total or size < max(end for _start, end in ranges):
            return None
        return ranges

    def begin_part(self, index, filename, total, have):
        part = self._part(index)
        if not part:
            return
        with self._lock:
            part.pop("segments", None)
            part.update(file=filename, size=total, done=False,
                        have=[list(r) for r in have])
        self.save(force=True)

    def mark_written(self, index, start, end):
        part = self._part(index)
        if not part:
            return
        with self._lock:
            part["have"] = _add_range(part["have"], start, end)
        self.save()

    def complete(self, index, filename, size):
        part = self._part(index)
        if not part:
            return
        with self._lock:
            part.pop("segments", None)
            part.update(file=filename, size=size, done=True, have=[])
        self.save(force=True)

    def verify(self):
        """Marks finished parts whose file is missing or has the wrong size as
        not done. Returns their indices."""
        broken = []
        for i, part in enumerate(self.state["parts"]):
            if part["done"] and not self.completed_file(i):
                with self._lock:
                    part.pop("segments", None)
                    part.update(done=False, have=[])
                broken.append(i)
        if broken:
            self.save(force=True)
        return broken

    def all_done(self):
        with self._lock:
            return all(p["done"] for p in self.state["parts"])

    def save(self, force=False):
        now = time.time()
        with self._lock:
            if not force and now - self._last_save < SAVE_INTERVAL:
                return
            self._last_save = now
            try:
                _write_state(self.state)
            except OSError as e:
                # Another program (antivirus, sync) may hold the file; try next time.
                log.warning("falha ao salvar o estado: %r", e)
                return
        elapsed = time.time() - now
        if elapsed > 0.5:
            log.warning("salvar o estado levou %.2fs", elapsed)
