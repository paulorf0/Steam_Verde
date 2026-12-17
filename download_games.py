from bs4 import BeautifulSoup
import requests
import json
import re
import os
import time
from urllib.parse import unquote, urlparse
from concurrent.futures import ThreadPoolExecutor, wait
from download_config import load_config
from download_ui import DownloadUI, DownloadCancelled
from resume_state import ResumeTracker, delete_state

# User-Agent do Chrome 159 (o navegador usado nos testes com o powhttp).
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                  "AppleWebKit/537.36 (KHTML, like Gecko) "
                  "Chrome/159.0.0.0 Safari/537.36"
}

# Perfil TLS do tls-client. O Chrome 159 não existe na lib (ela vai até o
# chrome_152); o chrome_152 é o mais próximo e também traz ECH + pós-quântico,
# então o JA4 fica praticamente igual ao do Chrome 159 real.
CLIENT_IDENTIFIER = "chrome_152"

# Cabeçalhos idênticos aos que o Chrome 159 enviou ao FuckingFast (capturados
# pelo powhttp), NA MESMA ORDEM. Sem Referer e com sec-fetch-site=none, que é
# como o Chrome faz uma navegação direta — foi essa requisição que deu 200.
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
# A ordem dos headers também faz parte do fingerprint; tls-client a respeita.
CHROME_HEADER_ORDER = list(CHROME_HEADERS.keys())

_tls_session = None


def _get_tls_session():
    """Cria (uma única vez) uma sessão tls-client que imita o TLS do Chrome,
    necessária para contornar o bloqueio anti-bot (403) do FuckingFast."""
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
    """Baixa uma página HTML via tls-client imitando o Chrome 159 (perfil TLS
    chrome_152 + headers na ordem do Chrome). Devolve (status_code, texto),
    ou (None, None) em caso de erro de conexão."""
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
    """Extrai o nome do arquivo de um header Content-Disposition."""
    if not cd:
        return None
    # formato: filename*=UTF-8''nome%20do%20arquivo.rar
    m = re.search(r"filename\*=(?:[^']*'')?([^;]+)", cd, re.IGNORECASE)
    if not m:
        # formato: filename="nome do arquivo.rar"
        m = re.search(r'filename="?([^";]+)"?', cd, re.IGNORECASE)
    if m:
        return unquote(m.group(1).strip().strip('"'))
    return None

def _sanitize_filename(filename):
    """Remove caracteres inválidos para nomes de arquivo no Windows."""
    filename = filename.strip().strip('"')
    filename = re.sub(r'[\\/:*?"<>|]', "_", filename)
    return filename or "arquivo_sem_nome"

def get_fuckingfast_links(url):
    """Lê a página do jogo na FitGirl e devolve a lista de páginas do
    FuckingFast (uma por parte), ou None em caso de falha."""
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
    """Busca um header sem diferenciar maiúsculas/minúsculas."""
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
    """Extrai o id do arquivo da URL da página do FuckingFast."""
    path = urlparse(link.split('#')[0]).path.strip('/')
    return path.split('/')[-1] if path else None


def _resolve_fuckingfast(session, link):
    """Dada a página do FuckingFast, devolve a URL real do arquivo.

    O botão de download é um htmx POST em /f/{id}/go; a resposta traz a URL
    final (em dl.fuckingfast.co) no header 'Hx-Redirect'. Devolve essa URL,
    ou None em caso de falha.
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
            # Sem cookie do Cloudflare ainda: visita a página e tenta de novo.
            session.get(page, headers=CHROME_HEADERS,
                        header_order=CHROME_HEADER_ORDER, timeout_seconds=30)
            resp = post_go()
            redirect = _header_ci(resp.headers, "hx-redirect")
        return redirect
    except Exception as e:
        print(f"Erro ao resolver {page}: {e}")
        return None


def resolve_download_links(page_links, skip=()):
    """Resolve as páginas do FuckingFast nas URLs reais de download e grava
    em links.json, na mesma ordem das partes (None = não resolvida / pulada).
    Devolve True se há algo para baixar ou se tudo já foi concluído."""
    session = _get_tls_session()
    pending = [i for i in range(len(page_links)) if i not in skip]
    print(f"Capturando {len(pending)} link(s) de download...\n")

    # Visita a primeira página para estabelecer o cookie do Cloudflare na sessão.
    if pending:
        _fetch_html(page_links[pending[0]].split('#')[0])

    download_links = [None] * len(page_links)
    for index in pending:
        real_url = _resolve_fuckingfast(session, page_links[index])
        if real_url:
            download_links[index] = real_url
            print(f"Capturando link da parte {index+1}")
        else:
            print(f"Falha ao capturar link da parte {index+1}")

    with open('links.json', 'w', encoding='utf-8') as json_file:
        json.dump({"links": download_links}, json_file, ensure_ascii=False, indent=4)

    if pending and not any(download_links):
        print("Houve um erro em capturar os links...")
        return False
    return True


# Pedaços menores que isso não valem a pena dividir em várias conexões.
MIN_SEGMENT_SIZE = 1024 * 1024
TEMP_SUFFIX = ".baixando"


def _total_from_content_range(value):
    """'bytes 0-999/12345' -> 12345 (ou None se desconhecido)."""
    m = re.match(r"bytes\s+\d+-\d+/(\d+)", value or "")
    return int(m.group(1)) if m else None


class _NoTracker:
    """Usado quando não há estado salvo: não guarda nada."""
    dest_folder = None
    def initial_progress(self): return {}, {}
    def completed_file(self, index): return None
    def resumable_segments(self, *args): return None
    def begin_part(self, *args): pass
    def update_segment(self, *args): pass
    def complete(self, *args): pass
    def all_done(self): return False
    def save(self, force=False): pass


def _write_all(f, data):
    """Escreve tudo num arquivo sem buffer (write pode ser parcial)."""
    view = memoryview(data)
    while view:
        written = f.write(view)
        view = view[written:]


def _download_segment(link, temp_path, seg_index, segment, config, ui, index,
                      tracker, response=None):
    """Baixa o pedaço [start, end] a partir de 'pos' para a posição certa do
    arquivo temporário. Se cair no meio, retoma de onde parou, e a posição
    vai sendo salva para poder retomar mesmo depois de fechar o programa."""
    start, end, pos = segment
    chunk = config["chunk_kb"] * 1024
    for attempt in range(config["tentativas"] + 1):
        if pos > end:
            return True
        try:
            if response is None:
                headers = {**HEADERS, "Range": f"bytes={pos}-{end}"}
                response = requests.get(link, stream=True, headers=headers,
                                        timeout=config["timeout"])
                if response.status_code != 206:
                    raise IOError(f"HTTP {response.status_code}")
            # Sem buffer: o que foi contado como baixado já está no disco.
            with open(temp_path, "r+b", buffering=0) as f:
                f.seek(pos)
                for data in response.iter_content(chunk_size=chunk):
                    ui.check_cancel()
                    if not data:
                        continue
                    data = data[:end - pos + 1]
                    _write_all(f, data)
                    pos += len(data)
                    tracker.update_segment(index, seg_index, pos)
                    ui.advance(index, len(data))
                    if pos > end:
                        break
        except DownloadCancelled:
            raise
        except Exception as e:
            if attempt < config["tentativas"]:
                ui.set_status(index, f"[yellow]reconectando pedaço "
                                     f"({attempt + 1}/{config['tentativas']})")
            else:
                ui.log(f"[red]  Parte {index + 1:02d}: pedaço {start}-{end} falhou: {e}")
        finally:
            if response is not None:
                response.close()
                response = None
        if pos > end:
            return True
        if attempt < config["tentativas"] and ui.cancel.wait(min(2 ** (attempt + 1), 10)):
            raise DownloadCancelled()
    return False


def _download_once(link, dest_folder, index, config, ui, tracker):
    """Uma tentativa de baixar a parte. Devolve (ok, mensagem); ok None
    significa que a parte já estava baixada (mensagem = nome do arquivo)."""
    # Pede com Range para descobrir se o servidor aceita downloads divididos.
    response = requests.get(link, stream=True, timeout=config["timeout"],
                            headers={**HEADERS, "Range": "bytes=0-"})
    if response.status_code not in (200, 206):
        response.close()
        return False, f"HTTP {response.status_code}"

    # Define o nome do arquivo: tenta o header, senão usa a URL.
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

    if (config["pular_existentes"] and total and os.path.exists(file_path)
            and os.path.getsize(file_path) == total):
        response.close()
        tracker.complete(index, filename, total)
        return None, filename

    began = time.time()
    segments = tracker.resumable_segments(index, filename, total, temp_path) \
        if ranged and total else None

    if segments:
        # Retomando: o arquivo temporário e as posições salvas ainda valem.
        response.close()
        response = None
        done = sum(pos - start for start, _end, pos in segments)
        active = sum(1 for _s, end, pos in segments if pos <= end)
        ui.start_part(index, filename, total, f"{active}x · retomando", done)
    elif ranged and total:
        conns = max(1, min(config["conexoes_por_arquivo"], total // MIN_SEGMENT_SIZE))
        seg = total // conns
        segments = [[i * seg, total - 1 if i == conns - 1 else (i + 1) * seg - 1, i * seg]
                    for i in range(conns)]
        with open(temp_path, "wb") as f:
            f.truncate(total)
        tracker.begin_part(index, filename, total, segments)
        ui.start_part(index, filename, total, f"{conns}x", 0)
    else:
        segments = None  # servidor não aceita Range: uma conexão, sem retomar.
        tracker.begin_part(index, filename, total, [])
        ui.start_part(index, filename, total, "1x", 0)

    if segments is None:
        downloaded = 0
        try:
            with open(temp_path, "wb") as f:
                for data in response.iter_content(chunk_size=config["chunk_kb"] * 1024):
                    ui.check_cancel()
                    if data:
                        f.write(data)
                        downloaded += len(data)
                        ui.advance(index, len(data))
        finally:
            response.close()
        if total and downloaded < total:
            return False, f"incompleta ({downloaded}/{total} bytes)"
    else:
        with ThreadPoolExecutor(max_workers=len(segments)) as executor:
            # Num download novo, a resposta já aberta (bytes=0-) serve o
            # primeiro pedaço.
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
    return True, f"{filename} [dim]({size_mb:.1f} MB em {elapsed:.0f}s)[/]"


def _download_part(link, dest_folder, index, config, ui, tracker):
    """Baixa uma parte com novas tentativas, reportando tudo na tela."""
    already = tracker.completed_file(index)
    if already:
        ui.skip_part(index, *already)
        return True
    if not link:
        ui.finish_part(index, False, "[red]falhou:[/] link de download não capturado")
        return False

    message = "erro desconhecido"
    for attempt in range(config["tentativas"] + 1):
        if attempt:
            ui.set_status(index, f"[yellow]tentativa {attempt + 1}/"
                                 f"{config['tentativas'] + 1} ({message})")
            if ui.cancel.wait(min(2 ** attempt, 30)):
                raise DownloadCancelled()
        try:
            ok, message = _download_once(link, dest_folder, index, config, ui, tracker)
        except DownloadCancelled:
            raise
        except Exception as e:
            ok, message = False, str(e)
        if ok is None:
            ui.skip_part(index, message, os.path.getsize(
                os.path.join(dest_folder, message)))
            return True
        if ok:
            ui.finish_part(index, True, message)
            return True
    ui.finish_part(index, False, f"[red]falhou:[/] {message}")
    return False


def _run_parts(jobs, config):
    """Executa as partes (lista de (índice, link)) com a tela ao vivo.
    Devolve (resultados, tracker); resultados é None se foi cancelado."""
    tracker = ResumeTracker.load() or _NoTracker()
    if tracker.dest_folder:
        # Ao retomar, os arquivos parciais estão na pasta do download original.
        config = {**config, "pasta_destino": tracker.dest_folder}
    dest_folder = config["pasta_destino"]
    os.makedirs(dest_folder, exist_ok=True)

    done, sizes = tracker.initial_progress()
    wanted = {index for index, _ in jobs}
    done = {i: b for i, b in done.items() if i in wanted}
    sizes = {i: b for i, b in sizes.items() if i in wanted}

    with DownloadUI(len(jobs), config, done, sizes) as ui:
        executor = ThreadPoolExecutor(max_workers=config["arquivos_simultaneos"])
        futures = [executor.submit(_download_part, link, dest_folder, index,
                                   config, ui, tracker)
                   for index, link in jobs]
        try:
            # Espera em fatias curtas para o Ctrl+C funcionar no Windows.
            while not all(f.done() for f in futures):
                wait(futures, timeout=0.3)
        except KeyboardInterrupt:
            ui.cancel.set()
            ui.log("[yellow]Cancelando... aguardando as conexões fecharem.")
        executor.shutdown(wait=True, cancel_futures=True)
        tracker.save(force=True)

    if tracker.all_done():
        delete_state()
    if ui.cancel.is_set():
        return None, tracker
    return [f.result() for f in futures], tracker


def download_file(link, dest_folder=None, index=0, config=None):
    config = dict(config or load_config())
    if dest_folder:
        config["pasta_destino"] = dest_folder
    results, _ = _run_parts([(index, link)], config)
    return bool(results and results[0])


def download_files(config=None):
    """Baixa todas as partes de links.json. Devolve True se todas terminaram."""
    config = config or load_config()
    with open('links.json', 'r', encoding='utf-8') as json_file:
        data = json.load(json_file)

    links_list = data.get('links', [])
    if not links_list:
        print("Nenhum link encontrado no arquivo JSON.")
        return False

    results, tracker = _run_parts(list(enumerate(links_list)), config)
    resumable = not isinstance(tracker, _NoTracker)
    if results is None:
        if resumable:
            print("Download pausado. Abra o programa de novo e escolha "
                  "retomar para continuar de onde parou.")
        else:
            print("Os arquivos já baixados foram mantidos; as partes "
                  f"incompletas ficaram como '*{TEMP_SUFFIX}'.")
        return False

    successes = sum(1 for r in results if r)
    total = len(results)
    if successes == total:
        return True

    print(f"{total - successes} parte(s) falharam — use a opção de "
          "tratamento de erro para tentar novamente"
          + (", ou retome o download depois." if resumable else "."))
    return False
