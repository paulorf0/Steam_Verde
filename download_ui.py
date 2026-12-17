"""Live download view: progress bars, speed and ETA."""
import threading
import time

from rich.console import Console
from rich.panel import Panel
from rich.progress import (BarColumn, DownloadColumn, Progress, TextColumn,
                           TimeRemainingColumn, TransferSpeedColumn)


class DownloadCancelled(Exception):
    """Raised in download threads when the user presses Ctrl+C."""


def _fmt_size(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.2f} TB"


class DownloadUI:
    """One overall bar plus one bar per active part; finished parts become a
    log line above the bars. Thread-safe."""

    def __init__(self, total_parts, config, initial_done=None, sizes=None):
        """initial_done/sizes: {index: bytes} already on disk and known part sizes."""
        self.total_parts = total_parts
        self.config = config
        self.cancel = threading.Event()
        self.console = Console()
        self._lock = threading.Lock()
        self._tasks = {}
        self._part_done = dict(initial_done or {})  # includes previous sessions
        self._sizes = dict(sizes or {})
        self._session_bytes = 0
        self._finished = 0
        self._failed = 0
        self._warning = None
        self._rate_note = None
        self._started_at = None

        self.progress = Progress(
            TextColumn("{task.description}", justify="left"),
            BarColumn(bar_width=15),
            TextColumn("[progress.percentage]{task.percentage:>5.1f}%"),
            DownloadColumn(),
            TransferSpeedColumn(),
            TimeRemainingColumn(),
            TextColumn("[dim]{task.fields[status]}"),
            console=self.console,
            speed_estimate_period=5,
            transient=False,
        )
        self._overall = self.progress.add_task(
            "[bold cyan]Total", total=None, status="",
            completed=sum(self._part_done.values()))
        self._refresh_overall()

    def __enter__(self):
        c = self.config
        self.console.print(Panel.fit(
            f"[bold]{self.total_parts}[/] parte(s) · "
            f"[bold]{c['parallel_parts']}[/] ao mesmo tempo · "
            f"[bold]{c['connections_per_part']}[/] conexão(ões) por parte"
            + (" · velocidade [bold]automática[/]" if c.get("auto_speed") else "")
            + (f" · limite [bold]{c['speed_limit_mb']} MB/s[/]" if c.get("speed_limit_mb") else "")
            + "\n"
            f"Destino: [bold]{c['dest_folder']}[/]\n"
            "[dim]Ctrl+C pausa o download (dá para retomar depois)[/]",
            title="Download", border_style="cyan"))
        self._started_at = time.time()
        self.progress.start()
        return self

    def __exit__(self, *exc):
        self.progress.stop()
        self._print_summary()
        return False

    def check_cancel(self):
        if self.cancel.is_set():
            raise DownloadCancelled()

    def log(self, message):
        self.progress.console.print(message)

    def _move_overall(self, index, now_done):
        """Moves the overall bar when a part jumps to 'now_done' bytes
        (resumed or restarted). Call with the lock held."""
        delta = now_done - self._part_done.get(index, 0)
        self._part_done[index] = now_done
        if delta:
            self.progress.advance(self._overall, delta)

    def start_part(self, index, filename, size, status, done=0):
        short = filename if len(filename) <= 22 else "…" + filename[-21:]
        with self._lock:
            if index in self._tasks:
                self.progress.remove_task(self._tasks[index])
            self._tasks[index] = self.progress.add_task(
                f"Parte {index + 1:02d} [white]{short}", total=size,
                completed=done, status=status)
            self._move_overall(index, done)
            if size:
                self._sizes[index] = size
            self._refresh_overall()

    def prepare_part(self, index, status):
        """Shows a part that is still starting (no file name or size yet)."""
        with self._lock:
            if index not in self._tasks:
                self._tasks[index] = self.progress.add_task(
                    f"Parte {index + 1:02d} [dim]preparando…", total=None, status=status)
                self._refresh_overall()
            else:
                self.progress.update(self._tasks[index], status=status)

    def advance(self, index, nbytes):
        with self._lock:
            self._part_done[index] = self._part_done.get(index, 0) + nbytes
            self._session_bytes += nbytes
            task = self._tasks.get(index)
        if task is not None:
            self.progress.advance(task, nbytes)
        self.progress.advance(self._overall, nbytes)

    def set_status(self, index, text):
        task = self._tasks.get(index)
        if task is not None:
            self.progress.update(task, status=text)

    def set_rate_note(self, text):
        with self._lock:
            self._rate_note = text
            self._refresh_overall()

    def set_warning(self, text):
        with self._lock:
            self._warning = text
            self._refresh_overall()

    def skip_part(self, index, filename, size):
        with self._lock:
            task = self._tasks.pop(index, None)
            if task is not None:
                self.progress.remove_task(task)
            self._sizes[index] = size
            self._move_overall(index, size)
            self._finished += 1
            self._refresh_overall()
        self.log(f"[yellow]↷[/] Parte {index + 1:02d} já baixada "
                 f"[dim]({filename})[/]")

    def finish_part(self, index, ok, message):
        with self._lock:
            task = self._tasks.pop(index, None)
            if ok:
                self._finished += 1
            else:
                self._failed += 1
            self._refresh_overall()
        if task is not None:
            self.progress.remove_task(task)
        mark = "[green]✔[/]" if ok else "[red]✖[/]"
        self.log(f"{mark} Parte {index + 1:02d} {message}")

    def _refresh_overall(self):
        """Part sizes are only known once a part starts, so unknown ones are
        estimated from the average of the known ones."""
        known = self._sizes
        if known:
            avg = sum(known.values()) / len(known)
            total = sum(known.values()) + avg * (self.total_parts - len(known))
        else:
            total = None
        active = len(self._tasks)
        desc = f"[bold cyan]Total[/] {self._finished}/{self.total_parts}"
        status = f"{active} baixando" if active else ""
        if self._failed:
            status += f" [red]{self._failed} falha(s)[/]"
        if self._rate_note:
            status += f" [cyan]{self._rate_note}[/]"
        if self._warning:
            status += f" [bold yellow]⚠ {self._warning}[/]"
        self.progress.update(self._overall, total=total, description=desc,
                             status=status.strip())

    def _print_summary(self):
        elapsed = max(time.time() - (self._started_at or time.time()), 0.001)
        downloaded = self._session_bytes
        speed = downloaded / elapsed
        if self.cancel.is_set():
            head = "[yellow]Download pausado.[/]"
        elif self._failed:
            head = f"[red]{self._failed} parte(s) falharam.[/]"
        else:
            head = "[green]Download concluído![/]"
        mins, secs = divmod(int(elapsed), 60)
        self.console.print(
            f"\n{head} {self._finished}/{self.total_parts} parte(s) · "
            f"{_fmt_size(downloaded)} baixados em {mins}m{secs:02d}s · "
            f"média {_fmt_size(speed)}/s\n")
