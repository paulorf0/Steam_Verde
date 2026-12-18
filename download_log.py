"""Download diagnostics: event log in logs/ and a watchdog that detects stalls
and records whether each connection was waiting on the network or the disk."""
import logging
import os
import threading
import time
from datetime import datetime

LOG_DIR = "logs"
STATS_INTERVAL = 10  # seconds between periodic stats lines
STALL_AFTER = 3      # seconds without data before reporting a stall
SLOW_WRITE = 0.5     # seconds

log = logging.getLogger("steamverde")


def setup_logging():
    if log.handlers:
        return
    os.makedirs(LOG_DIR, exist_ok=True)
    path = os.path.join(LOG_DIR, f"download_{datetime.now():%Y-%m-%d}.log")
    handler = logging.FileHandler(path, encoding="utf-8")
    handler.setFormatter(logging.Formatter(
        "%(asctime)s.%(msecs)03d [%(threadName)s] %(levelname)s %(message)s",
        "%H:%M:%S"))
    log.addHandler(handler)
    log.setLevel(logging.DEBUG)
    log.propagate = False


def _mb(n):
    return n / (1024 * 1024)


class Monitor:
    """Tracks what each connection is doing. Connections call set_state()
    before blocking on the network or the disk, so a stall report shows
    where every one of them is stuck."""

    def __init__(self):
        self._lock = threading.Lock()
        self._states = {}  # (part, connection) -> (state, since)
        self._net_bytes = 0
        self._write_time = 0.0
        self._write_max = 0.0
        self._writes = 0
        self._stop = threading.Event()
        self._thread = None
        self.on_stall = None  # callback(text or None) for the UI

    def start(self):
        self._stop.clear()
        self._thread = threading.Thread(target=self._run, name="monitor", daemon=True)
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2)

    def set_state(self, key, state):
        with self._lock:
            if state is None:
                self._states.pop(key, None)
            else:
                self._states[key] = (state, time.monotonic())

    def record_net(self, nbytes):
        with self._lock:
            self._net_bytes += nbytes

    def record_write(self, nbytes, seconds, part):
        with self._lock:
            self._write_time += seconds
            self._write_max = max(self._write_max, seconds)
            self._writes += 1
        if seconds >= SLOW_WRITE:
            log.warning("escrita lenta: parte %d levou %.2fs para gravar %.1f MB",
                        part + 1, seconds, _mb(nbytes))

    def _snapshot(self):
        now = time.monotonic()
        with self._lock:
            states = {k: (s, now - t) for k, (s, t) in self._states.items()}
        return states

    def _describe(self, states):
        def name(key):
            suffix = {-1: "", -2: ".gravação"}.get(key[1], f".{key[1]}")
            return f"p{key[0] + 1}{suffix}"
        return ", ".join(f"{name(k)}={s} há {age:.1f}s"
                         for k, (s, age) in sorted(states.items())) or "nenhuma conexão ativa"

    def _run(self):
        last_bytes, last_change = 0, time.monotonic()
        stalled = False
        window_start, window_bytes = time.monotonic(), 0
        while not self._stop.wait(1):
            with self._lock:
                total = self._net_bytes
            now = time.monotonic()
            if total != last_bytes:
                if stalled:
                    log.warning("voltou a receber dados após %.1fs parado", now - last_change)
                    if self.on_stall:
                        self.on_stall(None)
                stalled = False
                last_bytes, last_change = total, now
            elif not self._snapshot():
                # Between parts (resolving links, opening files): not a stall.
                last_change = now
            elif not stalled and now - last_change >= STALL_AFTER:
                stalled = True
                states = self._snapshot()
                counts = {}
                for s, _age in states.values():
                    counts[s] = counts.get(s, 0) + 1
                log.warning("TRAVADO: nenhum dado há %.0fs. Conexões: %s",
                            now - last_change, self._describe(states))
                if self.on_stall:
                    main = max(counts, key=counts.get) if counts else "?"
                    self.on_stall(f"travado ({main})")

            if now - window_start >= STATS_INTERVAL:
                with self._lock:
                    writes, wtime, wmax = self._writes, self._write_time, self._write_max
                    self._writes, self._write_time, self._write_max = 0, 0.0, 0.0
                speed = _mb(total - window_bytes) / (now - window_start)
                avg = wtime / writes * 1000 if writes else 0
                log.info("stats: %.1f MB/s · %d escritas, média %.1f ms, máx %.0f ms, "
                         "%.1fs gravando · %s", speed, writes, avg, wmax * 1000, wtime,
                         self._describe(self._snapshot()))
                window_start, window_bytes = now, total


monitor = Monitor()
