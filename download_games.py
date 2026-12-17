from bs4 import BeautifulSoup
import requests
import json
import re
import os
import threading
import time
from urllib.parse import unquote, urlparse
from concurrent.futures import ThreadPoolExecutor, wait
from download_config import load_config
from download_ui import DownloadUI, DownloadCancelled
from resume_state import ResumeTracker, delete_state
from download_log import log, monitor, setup_logging

# Chrome 159 User-Agent (the browser used for the powhttp captures).
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                  "AppleWebKit/537.36 (KHTML, like Gecko) "
                  "Chrome/159.0.0.0 Safari/537.36"
}

# tls-client has no Chrome 159 profile (it stops at chrome_152); chrome_152
# also has ECH + post-quantum, so the JA4 is nearly identical.
CLIENT_IDENTIFIER = "chrome_152"

# Same headers, in the same order, that Chrome 159 sent to FuckingFast.
# No Referer and sec-fetch-site=none (a direct navigation): that request got 200.
CHROME_HEADERS = {
    "sec-ch-ua": '"Google Chrome";v="159", "Not/A)Brand";v="8", "Chromium";v="159"',
    "sec-ch-ua-mobile": "?0",
    "sec-ch-ua-platform": '"Windows"',
    "upgrade-insecure-requests": "1",
    "user-agent": HEADERS["User-Agent"],
    "accept": "text/html,application/xhtml+xml,application/xml;q=0.9,"
              "image/jxl,image/avif,image/webp,image/apng,*/*;q=0.8,"
              "application/signed-exchange;v=b3;q=0.7",
    "sec-fetch-site": "none",
    "sec-fetch-mode": "navigate",
    "sec-fetch-user": "?1",
    "sec-fetch-dest": "document",
    "accept-encoding": "gzip, deflate, br, zstd",
    "accept-language": "pt-BR,pt;q=0.9,en-US;q=0.8,en;q=0.7",
    "priority": "u=0, i",
}
# Header order is part of the fingerprint; tls-client keeps it.
CHROME_HEADER_ORDER = list(CHROME_HEADERS.keys())

_tls_session = None


def _get_tls_session():
    """Lazily creates a tls-client session mimicking Chrome's TLS, needed to
    get past FuckingFast's anti-bot 403."""
    global _tls_session
    if _tls_session is None:
        try:
            import tls_client
        except ImportError:
            raise RuntimeError(
                "O pacote 'tls-client' não está instalado. "
                "Rode: python -m pip install tls-client"
            )
        _tls_session = tls_client.Session(
            client_identifier=CLIENT_IDENTIFIER,
            random_tls_extension_order=True,
        )
    return _tls_session


def _fetch_html(url):
    """Returns (status_code, text), or (None, None) on connection errors."""
    try:
        session = _get_tls_session()
        response = session.get(
            url,
            headers=CHROME_HEADERS,
            header_order=CHROME_HEADER_ORDER,
            timeout_seconds=30,
        )
        return response.status_code, response.text
    except Exception as e:
        print(f"Erro de conexão ao acessar {url}: {e}")
        return None, None

def _filename_from_content_disposition(cd):
    if not cd:
        return None
    # filename*=UTF-8''file%20name.rar
    m = re.search(r"filename\*=(?:[^']*'')?([^;]+)", cd, re.IGNORECASE)
    if not m:
        # filename="file name.rar"
        m = re.search(r'filename="?([^";]+)"?', cd, re.IGNORECASE)
    if m:
        return unquote(m.group(1).strip().strip('"'))
    return None

def _sanitize_filename(filename):
    """Removes characters that are invalid in Windows filenames."""
    filename = filename.strip().strip('"')
    filename = re.sub(r'[\\/:*?"<>|]', "_", filename)
    return filename or "arquivo_sem_nome"

def get_fuckingfast_links(url):
    """Returns the FuckingFast page of each part from a FitGirl game page,
    or None on failure."""
    status, text = _fetch_html(url)
    if status != 200:
        print(f"Erro ao acessar a página (status {status}).")
        return None

    soup = BeautifulSoup(text, 'html.parser')
    first_div = soup.find('div', class_='su-spoiler-content su-u-clearfix su-u-trim')
    if not first_div:
        return None

    next_div = first_div.find_next('div', class_='su-spoiler-content su-u-clearfix su-u-trim')
    if not next_div:
        print("Não foi possível localizar a seção de links na página.")
        return None

    links = [link.get('href') for link in next_div.find_all('a') if link.get('href')]
    links = [
        s for s in links
        if "site_--_.part" in s or "fg-selective-brazilian" in s
    ]

    if not links:
        print("Nenhum link do FuckingFast foi encontrado na página.")
        return None
    return links

def _header_ci(headers, name):
    """Case-insensitive header lookup."""
    name = name.lower()
    try:
        items = headers.items()
    except AttributeError:
        return None
    for key, value in items:
        if key.lower() == name:
            return value
    return None


def _file_id_from_link(link):
    path = urlparse(link.split('#')[0]).path.strip('/')
    return path.split('/')[-1] if path else None


def _resolve_fuckingfast(session, link):
    """Returns the real file URL for a FuckingFast page, or None.

    The download button is an htmx POST to /f/{id}/go whose response carries
    the dl.fuckingfast.co URL in the 'Hx-Redirect' header.
    """
    page = link.split('#')[0]
    file_id = _file_id_from_link(page)
    if not file_id:
        return None
    go_url = f"https://fuckingfast.co/f/{file_id}/go"

    post_headers = {
        "sec-ch-ua": CHROME_HEADERS["sec-ch-ua"],
        "sec-ch-ua-mobile": "?0",
        "sec-ch-ua-platform": '"Windows"',
        "hx-request": "true",
        "hx-current-url": page,
        "user-agent": CHROME_HEADERS["user-agent"],
        "accept": "*/*",
        "origin": "https://fuckingfast.co",
        "sec-fetch-site": "same-origin",
        "sec-fetch-mode": "cors",
        "sec-fetch-dest": "empty",
        "referer": page,
        "accept-encoding": "gzip, deflate, br, zstd",
        "accept-language": "pt-BR,pt;q=0.9,en-US;q=0.8,en;q=0.7",
    }

    def post_go():
        return session.post(
            go_url,
            headers=post_headers,
            header_order=list(post_headers.keys()),
            timeout_seconds=30,
        )

    try:
        resp = post_go()
        redirect = _header_ci(resp.headers, "hx-redirect")
        if not redirect:
            # No Cloudflare cookie yet: visit the page and retry.
            session.get(page, headers=CHROME_HEADERS,
                        header_order=CHROME_HEADER_ORDER, timeout_seconds=30)
            resp = post_go()
            redirect = _header_ci(resp.headers, "hx-redirect")
        return redirect
    except Exception as e:
        print(f"Erro ao resolver {page}: {e}")
        return None


_resolve_lock = threading.Lock()


class LinkExpired(Exception):
    pass


class _AutoSpeed:
    """Raises the speed limit while the disk keeps up and cuts it as soon as
    writes start to queue up (AIMD, like TCP congestion control)."""
    INTERVAL = 2.0
    START, MIN, STEP = 20.0, 3.0, 3.0
    SLOW_SYNC, FAST_SYNC, SLOW_WRITE, MAX_WAIT = 4.0, 1.5, 1.0, 2.0
    COOLDOWN = 10.0

    def __init__(self, limiter, cap, ui):
        self.limiter, self.ui = limiter, ui
        self.cap = cap or 1000.0
        self.rate = min(self.START, self.cap)
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="auto-speed", daemon=True)

    def start(self):
        self._apply()
        self._thread.start()

    def stop(self):
        self._stop.set()
        self._thread.join(timeout=3)

    def _apply(self):
        self.limiter.set_rate(self.rate)
        self.ui.set_rate_note(f"auto {self.rate:.0f} MB/s")

    def _run(self):
        hold_until = 0.0
        monitor.take_control_stats()
        while not self._stop.wait(self.INTERVAL):
            nbytes, write_max, sync_max, waiting = monitor.take_control_stats()
            speed = nbytes / self.INTERVAL / 1048576
            now = time.monotonic()
            if (sync_max > self.SLOW_SYNC or write_max > self.SLOW_WRITE
                    or waiting > self.MAX_WAIT):
                new = max(self.MIN, self.rate * 0.6)
                if new < self.rate:
                    log.info("velocidade automática: disco sobrecarregado (confirmação %.1fs, "
                             "escrita %.1fs, esperando %.1fs) -> %.0f MB/s",
                             sync_max, write_max, waiting, new)
                self.rate, hold_until = new, now + self.COOLDOWN
            elif (now >= hold_until and sync_max < self.FAST_SYNC
                    and speed >= self.rate * 0.85 and self.rate < self.cap):
                # Only grow while the limit is what holds the download back.
                self.rate = min(self.cap, self.rate + self.STEP)
            self._apply()


def _download_url(tracker, index, refresh=False):
    """Saved download URL of a part, resolving a new one when missing or expired."""
    url = None if refresh else tracker.saved_url(index)
    if url:
        return url
    # The tls-client session is shared, so resolve one part at a time.
    with _resolve_lock:
        began = time.monotonic()
        url = _resolve_fuckingfast(_get_tls_session(), tracker.page(index))
    log.info("parte %d: link %s em %.1fs (%s)", index + 1,
             "resolvido" if url else "NÃO resolvido", time.monotonic() - began,
             "expirado" if refresh else "novo")
    if url:
        tracker.set_url(index, url)
    return url


MIN_SEGMENT_SIZE = 1024 * 1024
TEMP_SUFFIX = ".baixando"
# Waiting for the disk every few MB keeps Windows from piling up a write
# backlog bigger than the disk can absorb, which freezes the whole system.
SYNC_EVERY = 32 * 1024 * 1024


class _RateLimiter:
    def __init__(self, mb_per_s):
        self.rate = mb_per_s * 1024 * 1024
        self._lock = threading.Lock()
        self._next = time.monotonic()

    def set_rate(self, mb_per_s):
        with self._lock:
            self.rate = mb_per_s * 1024 * 1024

    def consume(self, nbytes, cancel):
        if not self.rate:
            return
        with self._lock:
            now = time.monotonic()
            start = max(self._next, now)
            self._next = start + nbytes / self.rate
        if start > now and cancel.wait(start - now):
            raise DownloadCancelled()


_limiter = _RateLimiter(0)


def _sync(f, key):
    monitor.set_state(key, "sincronizando")
    began = time.monotonic()
    f.flush()
    os.fsync(f.fileno())
    elapsed = time.monotonic() - began
    monitor.record_sync(elapsed)
    if elapsed > 2:
        log.warning("parte %d pedaço %d: disco levou %.1fs para confirmar a gravação",
                    key[0] + 1, key[1], elapsed)


def _total_from_content_range(value):
    """'bytes 0-999/12345' -> 12345"""
    m = re.match(r"bytes\s+\d+-\d+/(\d+)", value or "")
    return int(m.group(1)) if m else None


def _make_sparse(f):
    """Without this, writing far into a preallocated file makes NTFS fill
    everything before it with zeros, stalling the download for seconds."""
    if os.name != "nt":
        return True
    import ctypes
    import msvcrt
    from ctypes import wintypes
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.DeviceIoControl.argtypes = [
        wintypes.HANDLE, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
        wintypes.LPVOID, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD), wintypes.LPVOID]
    kernel32.DeviceIoControl.restype = wintypes.BOOL
    FSCTL_SET_SPARSE = 0x900C4
    returned = wintypes.DWORD()
    ok = kernel32.DeviceIoControl(msvcrt.get_osfhandle(f.fileno()), FSCTL_SET_SPARSE,
                                  None, 0, None, 0, ctypes.byref(returned), None)
    if not ok:
        log.warning("não foi possível marcar %s como sparse (erro %d)",
                    f.name, ctypes.get_last_error())
    return bool(ok)


def _preallocate(path, total, mode):
    with open(path, mode) as f:
        sparse = _make_sparse(f)
        # truncate() fills the new space with zeros on Windows (95s for 2 GB);
        # writing the last byte of a sparse file is instant.
        f.seek(total - 1)
        f.write(b"\0")
    return sparse


def _write_all(f, data):
    """Unbuffered writes may be partial."""
    view = memoryview(data)
    while view:
        written = f.write(view)
        view = view[written:]


def _download_segment(link, temp_path, seg_index, segment, config, ui, index,
                      tracker, response=None):
    """Downloads bytes pos..end of a segment into the temp file, retrying
    from where it stopped and persisting the position for later resumes."""
    start, end, pos = segment
    chunk = config["chunk_kb"] * 1024
    key = (index, seg_index)
    try:
        for attempt in range(config["retries"] + 1):
            if pos > end:
                return True
            try:
                if response is None:
                    monitor.set_state(key, "conectando")
                    headers = {**HEADERS, "Range": f"bytes={pos}-{end}"}
                    response = requests.get(link, stream=True, headers=headers,
                                            timeout=config["timeout"])
                    if response.status_code != 206:
                        raise IOError(f"HTTP {response.status_code}")
                # Unbuffered, so the saved position never runs ahead of the disk.
                with open(temp_path, "r+b", buffering=0) as f:
                    f.seek(pos)
                    chunks = response.iter_content(chunk_size=chunk)
                    unsynced = 0
                    while pos <= end:
                        monitor.set_state(key, "rede")
                        data = next(chunks, None)
                        if data is None:
                            break
                        ui.check_cancel()
                        if not data:
                            continue
                        data = data[:end - pos + 1]
                        monitor.set_state(key, "disco")
                        began = time.monotonic()
                        _write_all(f, data)
                        monitor.record_write(len(data), time.monotonic() - began, key)
                        unsynced += len(data)
                        if unsynced >= SYNC_EVERY:
                            _sync(f, key)
                            unsynced = 0
                        pos += len(data)
                        monitor.set_state(key, "limite")
                        _limiter.consume(len(data), ui.cancel)
                        monitor.set_state(key, "estado")
                        tracker.update_segment(index, seg_index, pos)
                        ui.advance(index, len(data))
                if pos <= end:
                    log.warning("parte %d pedaço %d: conexão terminou antes do fim "
                                "(faltam %.1f MB)", index + 1, seg_index,
                                (end - pos + 1) / 1048576)
            except DownloadCancelled:
                raise
            except Exception as e:
                log.warning("parte %d pedaço %d: erro na tentativa %d: %r",
                            index + 1, seg_index, attempt + 1, e)
                if attempt < config["retries"]:
                    ui.set_status(index, f"[yellow]reconectando pedaço "
                                         f"({attempt + 1}/{config['retries']})")
                else:
                    ui.log(f"[red]  Parte {index + 1:02d}: pedaço {start}-{end} falhou: {e}")
            finally:
                if response is not None:
                    response.close()
                    response = None
            if pos > end:
                return True
            if attempt < config["retries"] and ui.cancel.wait(min(2 ** (attempt + 1), 10)):
                raise DownloadCancelled()
        return False
    finally:
        monitor.set_state(key, None)


def _split_range(start, end, config):
    """Splits [start, end] into [seg_start, seg_end, pos] segments."""
    size = end - start + 1
    conns = max(1, min(config["connections_per_part"], size // MIN_SEGMENT_SIZE))
    seg = size // conns
    return [[start + i * seg, end if i == conns - 1 else start + (i + 1) * seg - 1,
             start + i * seg] for i in range(conns)]


def _rebalance(segments, config):
    """Splits the biggest unfinished segments until the configured number of
    connections is busy, so a resumed part isn't stuck with fewer of them."""
    segments = [list(s) for s in segments]
    while True:
        active = [s for s in segments if s[2] <= s[1]]
        if len(active) >= config["connections_per_part"]:
            return segments
        biggest = max(active, key=lambda s: s[1] - s[2] + 1, default=None)
        if not biggest or biggest[1] - biggest[2] + 1 < 2 * MIN_SEGMENT_SIZE:
            return segments
        middle = biggest[2] + (biggest[1] - biggest[2] + 1) // 2
        segments.append([middle, biggest[1], middle])
        biggest[1] = middle - 1


def _adopt_partial_file(file_path, temp_path, total, config):
    """Older versions wrote parts sequentially under their final name, so a
    file shorter than expected is a valid prefix that can be continued."""
    if os.path.exists(temp_path) or not os.path.exists(file_path):
        return None
    have = os.path.getsize(file_path)
    if not 0 < have < total:
        return None
    os.replace(file_path, temp_path)
    _preallocate(temp_path, total, "r+b")
    log.info("%s: arquivo parcial da versão antiga reaproveitado (%.1f MB)",
             os.path.basename(file_path), have / 1048576)
    return [[0, have - 1, have]] + _split_range(have, total - 1, config)


def _download_once(link, dest_folder, index, config, ui, tracker):
    """One attempt at a part. Returns (ok, message); ok is None when the part
    already exists (message is then the filename)."""
    _starting(index, ui, "conectando")
    # A Range request tells whether the server supports segmented downloads.
    response = requests.get(link, stream=True, timeout=config["timeout"],
                            headers={**HEADERS, "Range": "bytes=0-"})
    if response.status_code in (401, 403, 404, 410) or \
            response.headers.get("Content-Type", "").startswith("text/html"):
        response.close()
        raise LinkExpired()
    if response.status_code not in (200, 206):
        response.close()
        return False, f"HTTP {response.status_code}"

    filename = _filename_from_content_disposition(
        response.headers.get('Content-Disposition'))
    if not filename:
        filename = os.path.basename(urlparse(link).path)
    if not filename:
        filename = f"parte_{index+1}.bin"
    filename = _sanitize_filename(filename)
    file_path = os.path.join(dest_folder, filename)
    temp_path = file_path + TEMP_SUFFIX

    ranged = response.status_code == 206
    if ranged:
        total = _total_from_content_range(response.headers.get("Content-Range"))
    else:
        total = int(response.headers.get("Content-Length", 0)) or None

    if (config["skip_existing"] and total and os.path.exists(file_path)
            and os.path.getsize(file_path) == total):
        response.close()
        tracker.complete(index, filename, total)
        return None, filename

    began = time.time()
    _starting(index, ui, "criando arquivo")
    segments = None
    if ranged and total:
        segments = tracker.resumable_segments(index, filename, total, temp_path)
        if segments is None:
            segments = _adopt_partial_file(file_path, temp_path, total, config)
            if segments:
                tracker.begin_part(index, filename, total, segments)

    if segments:
        response.close()
        response = None
        rebalanced = _rebalance(segments, config)
        if len(rebalanced) != len(segments):
            segments = rebalanced
            tracker.begin_part(index, filename, total, segments)
        done = sum(pos - start for start, _end, pos in segments)
        active = sum(1 for _s, end, pos in segments if pos <= end)
        monitor.set_state((index, -1), None)
        ui.start_part(index, filename, total, f"{active}x · retomando", done)
        log.info("parte %d: retomando %s (%.1f/%.1f MB, %d conexões)", index + 1,
                 filename, done / 1048576, total / 1048576, active)
    elif ranged and total:
        segments = _split_range(0, total - 1, config)
        sparse = _preallocate(temp_path, total, "wb")
        tracker.begin_part(index, filename, total, segments)
        monitor.set_state((index, -1), None)
        ui.start_part(index, filename, total, f"{len(segments)}x", 0)
        log.info("parte %d: iniciando %s (%.1f MB, %d conexões, sparse=%s)", index + 1,
                 filename, total / 1048576, len(segments), sparse)
    else:
        segments = None  # no Range support: single connection, not resumable
        tracker.begin_part(index, filename, total, [])
        monitor.set_state((index, -1), None)
        ui.start_part(index, filename, total, "1x", 0)
        log.info("parte %d: iniciando %s sem suporte a Range (HTTP %d)", index + 1,
                 filename, response.status_code)

    if segments is None:
        downloaded = 0
        try:
            with open(temp_path, "wb") as f:
                for data in response.iter_content(chunk_size=config["chunk_kb"] * 1024):
                    ui.check_cancel()
                    if data:
                        began_write = time.monotonic()
                        f.write(data)
                        monitor.record_write(len(data), time.monotonic() - began_write,
                                             (index, 0))
                        downloaded += len(data)
                        if downloaded % SYNC_EVERY < len(data):
                            _sync(f, (index, 0))
                        _limiter.consume(len(data), ui.cancel)
                        ui.advance(index, len(data))
        finally:
            response.close()
        if total and downloaded < total:
            return False, f"incompleta ({downloaded}/{total} bytes)"
    else:
        with ThreadPoolExecutor(max_workers=len(segments)) as executor:
            # On a fresh download the open bytes=0- response feeds segment 0.
            futures = [executor.submit(_download_segment, link, temp_path, i,
                                       seg, config, ui, index, tracker,
                                       response if i == 0 else None)
                       for i, seg in enumerate(segments)]
            results = [f.result() for f in futures]
        if not all(results):
            return False, "incompleta: algum pedaço falhou"

    os.replace(temp_path, file_path)
    tracker.complete(index, filename, os.path.getsize(file_path))
    elapsed = max(time.time() - began, 0.001)
    size_mb = os.path.getsize(file_path) / (1024 * 1024)
    log.info("parte %d: concluída em %.0fs (%.1f MB/s)", index + 1, elapsed, size_mb / elapsed)
    return True, f"{filename} [dim]({size_mb:.1f} MB em {elapsed:.0f}s)[/]"


def _starting(index, ui, status):
    """Startup steps also block on the disk, so show and track them."""
    ui.prepare_part(index, status)
    monitor.set_state((index, -1), status)


def _attempt(index, dest_folder, config, ui, tracker):
    """One try at a part, getting a fresh link if the saved one expired."""
    for refresh in (False, True):
        _starting(index, ui, "obtendo link")
        link = _download_url(tracker, index, refresh)
        if not link:
            return False, "não foi possível capturar o link"
        try:
            return _download_once(link, dest_folder, index, config, ui, tracker)
        except LinkExpired:
            pass
        finally:
            monitor.set_state((index, -1), None)
    return False, "link recusado pelo servidor"


def _download_part(index, dest_folder, config, ui, tracker):
    already = tracker.completed_file(index)
    if already:
        ui.skip_part(index, *already)
        return True

    message = "erro desconhecido"
    for attempt in range(config["retries"] + 1):
        if attempt:
            ui.set_status(index, f"[yellow]tentativa {attempt + 1}/"
                                 f"{config['retries'] + 1} ({message})")
            if ui.cancel.wait(min(2 ** attempt, 30)):
                raise DownloadCancelled()
        ui.check_cancel()
        try:
            ok, message = _attempt(index, dest_folder, config, ui, tracker)
        except DownloadCancelled:
            raise
        except Exception as e:
            log.exception("parte %d: erro inesperado", index + 1)
            ok, message = False, str(e)
        if ok is False:
            log.warning("parte %d: tentativa %d falhou: %s", index + 1, attempt + 1, message)
        if ok is None:
            ui.skip_part(index, message, os.path.getsize(
                os.path.join(dest_folder, message)))
            return True
        if ok:
            ui.finish_part(index, True, message)
            return True
    ui.finish_part(index, False, f"[red]falhou:[/] {message}")
    return False


def download_files(config=None, indices=None):
    """Downloads the pending download's parts (all, or only 'indices').
    Returns (status, failed indices) with status "done", "paused" or "failed"."""
    tracker = ResumeTracker.load()
    if not tracker:
        return "done", []
    config = {**(config or load_config()), "dest_folder": tracker.dest_folder}
    dest_folder = config["dest_folder"]
    os.makedirs(dest_folder, exist_ok=True)

    if indices is None:
        indices = range(tracker.part_count())
    indices = list(indices)
    done, sizes = tracker.initial_progress()
    done = {i: b for i, b in done.items() if i in indices}
    sizes = {i: b for i, b in sizes.items() if i in indices}

    global _limiter
    _limiter = _RateLimiter(config.get("speed_limit_mb", 0))
    auto = None
    setup_logging()
    log.info("=== download iniciado: %d parte(s) · config %s", len(indices), config)
    with DownloadUI(len(indices), config, done, sizes) as ui:
        monitor.on_stall = ui.set_warning
        monitor.start()
        if config.get("auto_speed"):
            auto = _AutoSpeed(_limiter, config.get("speed_limit_mb", 0), ui)
            auto.start()
        executor = ThreadPoolExecutor(max_workers=config["parallel_parts"])
        futures = [executor.submit(_download_part, index, dest_folder, config,
                                   ui, tracker)
                   for index in indices]
        try:
            # Short waits so Ctrl+C works on Windows.
            while not all(f.done() for f in futures):
                wait(futures, timeout=0.3)
        except KeyboardInterrupt:
            ui.cancel.set()
            log.info("Ctrl+C: pausando")
            ui.log("[yellow]Cancelando... aguardando as conexões fecharem.")
        executor.shutdown(wait=True, cancel_futures=True)
        if auto:
            auto.stop()
        monitor.stop()
        tracker.save(force=True)

    if ui.cancel.is_set():
        return "paused", []

    failed = [i for i, f in zip(indices, futures) if f.result() is False]
    broken = tracker.verify()
    for i in broken:
        log.warning("parte %d: arquivo ausente ou com tamanho errado na verificação", i + 1)
    failed = sorted(set(failed) | set(broken))
    log.info("=== download terminado: %d ok, %d falha(s)", len(indices) - len(failed), len(failed))
    if failed:
        return "failed", failed
    if tracker.all_done():
        delete_state()
    return "done", []
