from bs4 import BeautifulSoup
import requests
import json
import heapq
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


EXPIRED_STATUS = (401, 403, 404, 410)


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


TEMP_SUFFIX = ".baixando"
BLOCK_SIZE = 8 * 1024 * 1024
HEAD_STALL = 15.0   # seconds before the block holding back the writes is fetched again
ADAPT_EVERY = 3.0   # seconds between connection count checks
MIN_GAIN = 0.10     # speed gain needed to keep opening connections
WRITER = -2

# Connection count that worked on the previous part of this session.
_learned_connections = None


class _RateLimiter:
    def __init__(self, mb_per_s):
        self.rate = mb_per_s * 1024 * 1024
        self._lock = threading.Lock()
        self._next = time.monotonic()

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


def _total_from_content_range(value):
    """'bytes 0-999/12345' -> 12345"""
    m = re.match(r"bytes\s+\d+-\d+/(\d+)", value or "")
    return int(m.group(1)) if m else None


def _write_all(f, data):
    """Unbuffered writes may be partial."""
    view = memoryview(data)
    while view:
        written = f.write(view)
        view = view[written:]


def _open_write_through(path):
    """Each write returns only once it reached the disk, so a slow disk makes
    the connections wait instead of piling gigabytes in the Windows cache,
    whose later flush freezes the whole system for a minute."""
    if os.name != "nt":
        return open(path, "r+b", buffering=0)
    import ctypes
    import msvcrt
    from ctypes import wintypes
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateFileW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
        wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    kernel32.CreateFileW.restype = wintypes.HANDLE
    GENERIC_READ, GENERIC_WRITE = 0x80000000, 0x40000000
    FILE_SHARE_READ, OPEN_EXISTING = 0x1, 3
    FILE_ATTRIBUTE_NORMAL, FILE_FLAG_WRITE_THROUGH = 0x80, 0x80000000
    handle = kernel32.CreateFileW(os.path.abspath(path), GENERIC_READ | GENERIC_WRITE,
                                  FILE_SHARE_READ, None, OPEN_EXISTING,
                                  FILE_ATTRIBUTE_NORMAL | FILE_FLAG_WRITE_THROUGH, None)
    if handle == wintypes.HANDLE(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    fd = msvcrt.open_osfhandle(handle, os.O_RDWR | os.O_BINARY)
    return os.fdopen(fd, "r+b", buffering=0)


def _missing_blocks(have, total):
    """Splits the bytes not in 'have' into [start, end) blocks, in file order."""
    blocks, pos = [], 0
    for start, end in sorted(have) + [[total, total]]:
        while pos < start:
            blocks.append((pos, min(start, pos + BLOCK_SIZE)))
            pos = blocks[-1][1]
        pos = max(pos, end)
    return blocks


class _BlockDownload:
    """Fetches the blocks of a part over several connections and writes them
    strictly in file order from a single thread, like Steam does: the file
    only grows at its end, so NTFS never zero-fills gaps and the SSD gets one
    long sequential write. Connections are added while they raise the speed."""

    def __init__(self, link, blocks, index, config, ui, tracker, connections):
        self.link, self.blocks, self.index = link, blocks, index
        self.config, self.ui, self.tracker = config, ui, tracker
        self.initial = connections
        self.cond = threading.Condition()
        self.pending = list(range(len(blocks)))  # sorted, so already a heap
        self.inflight = {}  # block -> (connections fetching it, since)
        self.ready = {}
        self.attempts = {}
        self.next_write = 0
        self.workers = []
        self.error = None
        self.expired = False
        self.finished = False
        self.net_bytes = 0
        self.window_waits = 0
        self.baseline = None
        self.frozen = False

    # --- connections ---

    def _stopped(self):
        return self.finished or self.error or self.expired or self.ui.cancel.is_set()

    def _take(self, key):
        with self.cond:
            while not self._stopped():
                # Blocks wait in memory until written, so stay close to the writer.
                window = self.next_write + 2 * len(self.workers) + 4
                if self.pending and self.pending[0] < window:
                    block = heapq.heappop(self.pending)
                    break
                head = self.next_write
                count, since = self.inflight.get(head, (0, 0))
                if count == 1 and time.monotonic() - since > HEAD_STALL:
                    log.warning("parte %d: bloco %d demorando, baixando de novo em paralelo",
                                self.index + 1, head)
                    block = head
                    break
                if not self.pending and not self.inflight:
                    return None
                if self.pending:
                    self.window_waits += 1
                    monitor.set_state(key, "aguardando gravação")
                else:
                    monitor.set_state(key, "ocioso")
                self.cond.wait(1)
            else:
                return None
            count, since = self.inflight.get(block, (0, time.monotonic()))
            self.inflight[block] = (count + 1, since)
            return block

    def _release(self, block):
        count, since = self.inflight.pop(block, (1, 0))
        if count > 1:
            self.inflight[block] = (count - 1, since)

    def _fetch(self, session, key, block):
        start, end = self.blocks[block]
        size = end - start
        monitor.set_state(key, "conectando")
        response = session.get(self.link, stream=True, timeout=self.config["timeout"],
                               headers={**HEADERS, "Range": f"bytes={start}-{end - 1}"})
        with response:
            if response.status_code in EXPIRED_STATUS:
                raise LinkExpired()
            if response.status_code != 206:
                raise IOError(f"HTTP {response.status_code}")
            data = bytearray()
            chunks = response.iter_content(chunk_size=self.config["chunk_kb"] * 1024)
            try:
                while len(data) < size:
                    monitor.set_state(key, "rede")
                    piece = next(chunks, None)
                    if piece is None:
                        break
                    self.ui.check_cancel()
                    piece = piece[:size - len(data)]
                    data += piece
                    monitor.record_net(len(piece))
                    self.ui.advance(self.index, len(piece))
                    with self.cond:
                        self.net_bytes += len(piece)
                    monitor.set_state(key, "limite")
                    _limiter.consume(len(piece), self.ui.cancel)
                if len(data) < size:
                    raise IOError(f"conexão terminou antes do fim ({len(data)}/{size} bytes)")
            except BaseException:
                self.ui.advance(self.index, -len(data))
                raise
        return data

    def _failed(self, block, error):
        with self.cond:
            self._release(block)
            tries = self.attempts[block] = self.attempts.get(block, 0) + 1
            log.warning("parte %d: bloco %d falhou (tentativa %d): %r",
                        self.index + 1, block, tries, error)
            if tries > self.config["retries"]:
                self.error = f"bloco {block} falhou: {error}"
            elif (block >= self.next_write and block not in self.ready
                    and block not in self.inflight):
                heapq.heappush(self.pending, block)
            self.cond.notify_all()

    def _deliver(self, block, data):
        with self.cond:
            self._release(block)
            fresh = block >= self.next_write and block not in self.ready
            if fresh:
                self.ready[block] = data
            self.cond.notify_all()
        if not fresh:
            self.ui.advance(self.index, -len(data))

    def _worker(self, wid):
        key = (self.index, wid)
        session = requests.Session()
        try:
            while True:
                block = self._take(key)
                if block is None:
                    return
                try:
                    data = self._fetch(session, key, block)
                except DownloadCancelled:
                    return
                except LinkExpired:
                    with self.cond:
                        self.expired = True
                        self.cond.notify_all()
                    return
                except Exception as e:
                    self._failed(block, e)
                    if self.ui.cancel.wait(min(2 ** self.attempts.get(block, 1), 10)):
                        return
                    continue
                self._deliver(block, data)
        finally:
            session.close()
            monitor.set_state(key, None)

    def _spawn(self):
        with self.cond:
            wid = len(self.workers)
            thread = threading.Thread(target=self._worker, args=(wid,), daemon=True,
                                      name=f"p{self.index + 1}.{wid}")
            self.workers.append(thread)
        thread.start()

    def _adapt(self, elapsed):
        """Opens one more connection while the last one raised the speed by
        MIN_GAIN, the same rule Steam uses to add download connections."""
        with self.cond:
            nbytes, self.net_bytes = self.net_bytes, 0
            disk_bound, self.window_waits = self.window_waits > 0, 0
            remaining = len(self.pending)
        speed = nbytes / elapsed
        limited = _limiter.rate and speed >= _limiter.rate * 0.85
        count = len(self.workers)
        if (self.frozen or disk_bound or limited or remaining < count
                or count >= self.config["max_connections"]):
            return
        if self.baseline is not None and speed < self.baseline * (1 + MIN_GAIN):
            self.frozen = True
            log.info("parte %d: %d conexões não aumentaram a velocidade (%.1f MB/s), mantendo",
                     self.index + 1, count, speed / 1048576)
            return
        self.baseline = speed
        self._spawn()
        log.info("parte %d: %.1f MB/s, abrindo a conexão %d",
                 self.index + 1, speed / 1048576, count + 1)
        self.ui.set_status(self.index, f"{count + 1} conexões")

    def useful_connections(self):
        return len(self.workers) - 1 if self.frozen else len(self.workers)

    # --- writer ---

    def _write_next(self, f, data):
        start, end = self.blocks[self.next_write]
        key = (self.index, WRITER)
        monitor.set_state(key, "disco")
        began = time.monotonic()
        f.seek(start)
        _write_all(f, data)
        monitor.record_write(len(data), time.monotonic() - began, self.index)
        monitor.set_state(key, None)
        with self.cond:
            self.next_write += 1
            self.cond.notify_all()
        self.tracker.mark_written(self.index, start, end)

    def run(self, f):
        """Returns True when every block is written, False on failure."""
        for _ in range(min(self.initial, len(self.blocks))):
            self._spawn()
        adapt_at = time.monotonic()
        try:
            while self.next_write < len(self.blocks):
                with self.cond:
                    if self.next_write not in self.ready and not self._stopped():
                        self.cond.wait(0.5)
                    data = self.ready.pop(self.next_write, None)
                    if (data is None and not self._stopped()
                            and not any(t.is_alive() for t in self.workers)):
                        self.error = "todas as conexões encerraram"
                self.ui.check_cancel()
                if self.expired:
                    raise LinkExpired()
                if self.error:
                    return False
                if data is not None:
                    self._write_next(f, data)
                now = time.monotonic()
                if now - adapt_at >= ADAPT_EVERY:
                    self._adapt(now - adapt_at)
                    adapt_at = now
            return True
        finally:
            with self.cond:
                self.finished = True
                self.cond.notify_all()
            for thread in self.workers:
                thread.join(timeout=2)


def _adopt_partial_file(file_path, temp_path, total):
    """Older versions wrote parts sequentially under their final name, so a
    file shorter than expected is a valid prefix that can be continued."""
    if os.path.exists(temp_path) or not os.path.exists(file_path):
        return None
    have = os.path.getsize(file_path)
    if not 0 < have < total:
        return None
    os.replace(file_path, temp_path)
    log.info("%s: arquivo parcial da versão antiga reaproveitado (%.1f MB)",
             os.path.basename(file_path), have / 1048576)
    return [[0, have]]


def _download_stream(response, temp_path, total, index, config, ui):
    """Servers without Range support: one connection, not resumable."""
    downloaded = 0
    with response, open(temp_path, "wb") as f:
        for data in response.iter_content(chunk_size=config["chunk_kb"] * 1024):
            ui.check_cancel()
            if data:
                monitor.record_net(len(data))
                began = time.monotonic()
                f.write(data)
                monitor.record_write(len(data), time.monotonic() - began, index)
                downloaded += len(data)
                _limiter.consume(len(data), ui.cancel)
                ui.advance(index, len(data))
    return not total or downloaded >= total


def _download_once(link, dest_folder, index, config, ui, tracker):
    """One attempt at a part. Returns (ok, message); ok is None when the part
    already exists (message is then the filename)."""
    global _learned_connections
    _starting(index, ui, "conectando")
    # A Range request tells whether the server supports segmented downloads.
    response = requests.get(link, stream=True, timeout=config["timeout"],
                            headers={**HEADERS, "Range": "bytes=0-"})
    if response.status_code in EXPIRED_STATUS or \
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
    if not (ranged and total):
        tracker.begin_part(index, filename, total, [])
        monitor.set_state((index, -1), None)
        ui.start_part(index, filename, total, "1 conexão", 0)
        log.info("parte %d: iniciando %s sem suporte a Range (HTTP %d)", index + 1,
                 filename, response.status_code)
        if not _download_stream(response, temp_path, total, index, config, ui):
            return False, "incompleta"
    else:
        response.close()
        _starting(index, ui, "abrindo arquivo")
        have = tracker.resumable_ranges(index, filename, total, temp_path)
        if have is None:
            have = _adopt_partial_file(file_path, temp_path, total)
        if have is None:
            have = []
            open(temp_path, "wb").close()
        tracker.begin_part(index, filename, total, have)
        blocks = _missing_blocks(have, total)
        done = sum(end - start for start, end in have)
        conns = max(1, min(_learned_connections or config["connections_per_part"],
                           config["max_connections"]))
        monitor.set_state((index, -1), None)
        ui.start_part(index, filename, total,
                      f"{conns} conexões" + (" · retomando" if done else ""), done)
        log.info("parte %d: %s %s (%.1f/%.1f MB, %d blocos, %d conexões)", index + 1,
                 "retomando" if done else "iniciando", filename, done / 1048576,
                 total / 1048576, len(blocks), conns)
        job = _BlockDownload(link, blocks, index, config, ui, tracker, conns)
        with _open_write_through(temp_path) as f:
            ok = job.run(f)
        _learned_connections = job.useful_connections()
        if not ok:
            return False, job.error
        if os.path.getsize(temp_path) != total:
            return False, "tamanho final diferente do esperado"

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
    setup_logging()
    log.info("=== download iniciado: %d parte(s) · config %s", len(indices), config)
    with DownloadUI(len(indices), config, done, sizes) as ui:
        monitor.on_stall = ui.set_warning
        monitor.start()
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
