"""Tela de download ao vivo: barras de progresso, velocidade e tempo restante."""
import threading
import time

from rich.console import Console
from rich.panel import Panel
from rich.progress import (BarColumn, DownloadColumn, Progress, TextColumn,
                           TimeRemainingColumn, TransferSpeedColumn)


class DownloadCancelled(Exception):
    """Levantada nas threads de download quando o usuário cancela (Ctrl+C)."""


def _fmt_size(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.2f} TB"


class DownloadUI:
    """Mostra uma barra geral e uma barra por parte em andamento.
    Partes concluídas saem da área das barras e viram uma linha de log acima.
    Todos os métodos podem ser chamados de qualquer thread."""

    def __init__(self, total_parts, config):
        self.total_parts = total_parts
        self.config = config
        self.cancel = threading.Event()
        self.console = Console()
        self._lock = threading.Lock()
        self._tasks = {}      # índice da parte -> id da barra
        self._done = {}       # índice -> bytes já baixados da parte
        self._sizes = {}      # índice -> tamanho total da parte
        self._finished = 0
        self._failed = 0
        self._skipped_bytes = 0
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
            "[bold cyan]Total", total=None, status="")
        self._refresh_overall()

    # ---------- ciclo de vida ----------
    def __enter__(self):
        c = self.config
        self.console.print(Panel.fit(
            f"[bold]{self.total_parts}[/] parte(s) · "
            f"[bold]{c['arquivos_simultaneos']}[/] ao mesmo tempo · "
            f"[bold]{c['conexoes_por_arquivo']}[/] conexão(ões) por parte\n"
            f"Destino: [bold]{c['pasta_destino']}[/]\n"
            "[dim]Ctrl+C cancela o download[/]",
            title="Download", border_style="cyan"))
        self._started_at = time.time()
        self.progress.start()
        return self

    def __exit__(self, *exc):
        self.progress.stop()
        self._print_summary()
        return False

    # ---------- chamadas das threads ----------
    def check_cancel(self):
        if self.cancel.is_set():
            raise DownloadCancelled()

    def log(self, message):
        self.progress.console.print(message)

    def start_part(self, index, filename, size, conns):
        short = filename if len(filename) <= 22 else "…" + filename[-21:]
        with self._lock:
            if index in self._tasks:
                self.progress.remove_task(self._tasks[index])
            self._tasks[index] = self.progress.add_task(
                f"Parte {index + 1:02d} [white]{short}", total=size,
                status=f"{conns}x")
            self._done[index] = 0
            if size:
                self._sizes[index] = size
            self._refresh_overall()

    def advance(self, index, nbytes):
        with self._lock:
            self._done[index] = self._done.get(index, 0) + nbytes
            task = self._tasks.get(index)
        if task is not None:
            self.progress.advance(task, nbytes)
        self.progress.advance(self._overall, nbytes)

    def set_status(self, index, text):
        task = self._tasks.get(index)
        if task is not None:
            self.progress.update(task, status=text)

    def reset_part(self, index, status):
        """Zera a parte para uma nova tentativa completa."""
        with self._lock:
            lost = self._done.get(index, 0)
            self._done[index] = 0
            task = self._tasks.get(index)
        if task is not None:
            self.progress.reset(task, status=status)
        if lost:
            self.progress.advance(self._overall, -lost)

    def skip_part(self, index, filename, size):
        with self._lock:
            self._sizes[index] = size
            self._skipped_bytes += size
            self._finished += 1
            self._refresh_overall()
        self.progress.advance(self._overall, size)
        self.log(f"[yellow]↷[/] Parte {index + 1:02d} já baixada, pulando "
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

    # ---------- interno ----------
    def _refresh_overall(self):
        """Atualiza o total geral. Como o tamanho de cada parte só é conhecido
        quando ela começa, estima as que faltam pela média das conhecidas."""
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
        self.progress.update(self._overall, total=total, description=desc,
                             status=status.strip())

    def _print_summary(self):
        elapsed = max(time.time() - (self._started_at or time.time()), 0.001)
        downloaded = sum(self._done.values())
        speed = downloaded / elapsed
        if self.cancel.is_set():
            head = "[yellow]Download cancelado.[/]"
        elif self._failed:
            head = f"[red]{self._failed} parte(s) falharam.[/]"
        else:
            head = "[green]Download concluído![/]"
        mins, secs = divmod(int(elapsed), 60)
        self.console.print(
            f"\n{head} {self._finished}/{self.total_parts} parte(s) · "
            f"{_fmt_size(downloaded)} baixados em {mins}m{secs:02d}s · "
            f"média {_fmt_size(speed)}/s\n")
