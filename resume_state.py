"""Estado de um download em andamento, salvo em disco para poder retomar.

O arquivo guarda, para cada parte do jogo, a página do FuckingFast (os links
reais de download expiram, então são resolvidos de novo ao retomar), o nome
e tamanho do arquivo e, para downloads divididos, até onde cada pedaço já
foi gravado no arquivo temporário.
"""
import json
import os
import threading
import time
from datetime import datetime

STATE_FILE = "download_pendente.json"
SAVE_INTERVAL = 1.0  # segundos entre gravações durante o download


def load_state():
    try:
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            state = json.load(f)
        if isinstance(state, dict) and state.get("partes"):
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
    os.replace(tmp, STATE_FILE)  # troca atômica: nunca fica pela metade


def create_state(game_link, game_name, page_links, dest_folder):
    """Começa um download novo (substitui qualquer pendente)."""
    state = {
        "jogo": game_link,
        "nome": game_name or game_link,
        "pasta_destino": dest_folder,
        "iniciado_em": datetime.now().strftime("%d/%m/%Y %H:%M"),
        "partes": [
            {"pagina": page, "arquivo": None, "tamanho": None,
             "concluida": False, "segmentos": []}
            for page in page_links
        ],
    }
    _write_state(state)
    return state


def part_bytes_done(part):
    if part["concluida"]:
        return part["tamanho"] or 0
    return sum(pos - start for start, _end, pos in part["segmentos"])


def summarize(state):
    """(partes concluídas, total de partes, bytes baixados, bytes conhecidos)"""
    parts = state["partes"]
    done = sum(1 for p in parts if p["concluida"])
    got = sum(part_bytes_done(p) for p in parts)
    known = sum(p["tamanho"] or 0 for p in parts)
    return done, len(parts), got, known


class ResumeTracker:
    """Acesso ao estado durante o download. Seguro para várias threads."""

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
        return self.state["pasta_destino"]

    def _part(self, index):
        parts = self.state["partes"]
        return parts[index] if 0 <= index < len(parts) else None

    def initial_progress(self):
        """{índice: bytes já baixados} e {índice: tamanho} das partes."""
        with self._lock:
            done = {i: part_bytes_done(p) for i, p in enumerate(self.state["partes"])}
            sizes = {i: p["tamanho"] for i, p in enumerate(self.state["partes"])
                     if p["tamanho"]}
        return done, sizes

    def completed_file(self, index):
        """Se a parte já foi concluída e o arquivo continua lá, devolve
        (nome, tamanho); senão None."""
        part = self._part(index)
        if not part or not part["concluida"] or not part["arquivo"]:
            return None
        path = os.path.join(self.dest_folder, part["arquivo"])
        if os.path.exists(path) and os.path.getsize(path) == part["tamanho"]:
            return part["arquivo"], part["tamanho"]
        return None

    def resumable_segments(self, index, filename, total, temp_path):
        """Pedaços salvos da parte, se o arquivo temporário ainda bate com
        eles (mesmo nome e tamanho). Senão None — começa do zero."""
        part = self._part(index)
        if (not part or part["concluida"] or not part["segmentos"]
                or part["arquivo"] != filename or part["tamanho"] != total):
            return None
        if not os.path.exists(temp_path) or os.path.getsize(temp_path) != total:
            return None
        return [list(seg) for seg in part["segmentos"]]

    def begin_part(self, index, filename, total, segments):
        part = self._part(index)
        if not part:
            return
        with self._lock:
            part.update(arquivo=filename, tamanho=total, concluida=False,
                        segmentos=[list(s) for s in segments])
        self.save(force=True)

    def update_segment(self, index, seg_index, pos):
        part = self._part(index)
        if not part:
            return
        with self._lock:
            part["segmentos"][seg_index][2] = pos
        self.save()

    def complete(self, index, filename, size):
        part = self._part(index)
        if not part:
            return
        with self._lock:
            part.update(arquivo=filename, tamanho=size, concluida=True,
                        segmentos=[])
        self.save(force=True)

    def all_done(self):
        with self._lock:
            return all(p["concluida"] for p in self.state["partes"])

    def save(self, force=False):
        now = time.time()
        with self._lock:
            if not force and now - self._last_save < SAVE_INTERVAL:
                return
            self._last_save = now
            _write_state(self.state)
