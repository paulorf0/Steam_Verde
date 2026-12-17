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

#Chamar essa função.
def get_fuckingfast_links(url):
    status, text = _fetch_html(url)
    if status != 200:
        print(f"Erro ao acessar a página (status {status}).")
        return False

    soup = BeautifulSoup(text, 'html.parser')
    first_div = soup.find('div', class_='su-spoiler-content su-u-clearfix su-u-trim')
    if not first_div:
        return False

    next_div = first_div.find_next('div', class_='su-spoiler-content su-u-clearfix su-u-trim')
    if not next_div:
        print("Não foi possível localizar a seção de links na página.")
        return False

    links = [link.get('href') for link in next_div.find_all('a') if link.get('href')]
    links = [
        s for s in links
        if "site_--_.part" in s or "fg-selective-brazilian" in s
    ]

    if not links:
        print("Nenhum link do FuckingFast foi encontrado na página.")
        return False

    data = {"links": links}
    with open('links.json', 'w', encoding='utf-8') as json_file:
        json.dump(data, json_file, ensure_ascii=False, indent=4)

    if not capture_download_links():
        return False
    return True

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


def capture_download_links():
    with open('links.json', 'r', encoding='utf-8') as json_file:
        data = json.load(json_file)

    links_list = data.get('links', [])
    download_links = []
    session = _get_tls_session()

    print(f"Existem {len(links_list)} link(s) para serem capturados...\n\n")

    # Visita a primeira página para estabelecer o cookie do Cloudflare na sessão.
    if links_list:
        _fetch_html(links_list[0].split('#')[0])

    for index, link in enumerate(links_list):
        real_url = _resolve_fuckingfast(session, link)
        if real_url:
            download_links.append(real_url)
            print(f"Capturando link da parte {index+1}")
        else:
            print(f"Falha ao capturar link da parte {index+1}")

    if not download_links:
        print("Houve um erro em capturar os links...")
        return False

    data = {"links": download_links}
    with open('links.json', 'w', encoding='utf-8') as json_file:
        json.dump(data, json_file, ensure_ascii=False, indent=4)

    print("Todos os links foram capturados...")
    return True

# Pedaços menores que isso não valem a pena dividir em várias conexões.
MIN_SEGMENT_SIZE = 1024 * 1024
TEMP_SUFFIX = ".baixando"


def _total_from_content_range(value):
    """'bytes 0-999/12345' -> 12345 (ou None se desconhecido)."""
    m = re.match(r"bytes\s+\d+-\d+/(\d+)", value or "")
    return int(m.group(1)) if m else None


def _download_segment(link, temp_path, start, end, config, ui, index,
                      response=None):
    """Baixa o intervalo [start, end] do arquivo para a posição certa do
    arquivo temporário. Se cair no meio, retoma de onde parou."""
    chunk = config["chunk_kb"] * 1024
    pos = start
    for attempt in range(config["tentativas"] + 1):
        try:
            if response is None:
                headers = {**HEADERS, "Range": f"bytes={pos}-{end}"}
                response = requests.get(link, stream=True, headers=headers,
                                        timeout=config["timeout"])
                if response.status_code != 206:
                    raise IOError(f"HTTP {response.status_code}")
            with open(temp_path, "r+b") as f:
                f.seek(pos)
                for data in response.iter_content(chunk_size=chunk):
                    ui.check_cancel()
                    if not data:
                        continue
                    data = data[:end - pos + 1]
                    f.write(data)
                    pos += len(data)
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


def _download_once(link, dest_folder, index, config, ui):
    """Uma tentativa de baixar a parte. Devolve (ok, mensagem)."""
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

    if response.status_code == 206:
        total = _total_from_content_range(response.headers.get("Content-Range"))
    else:
        total = int(response.headers.get("Content-Length", 0)) or None

    if (config["pular_existentes"] and total and os.path.exists(file_path)
            and os.path.getsize(file_path) == total):
        response.close()
        return None, filename  # None = pulada

    conns = config["conexoes_por_arquivo"]
    if total and response.status_code == 206:
        conns = max(1, min(conns, total // MIN_SEGMENT_SIZE))
    else:
        conns = 1  # servidor não aceita Range: uma conexão só.

    began = time.time()
    ui.start_part(index, filename, total, conns)

    if conns == 1:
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
        with open(temp_path, "wb") as f:
            f.truncate(total)
        seg = total // conns
        ranges = [(i * seg, total - 1 if i == conns - 1 else (i + 1) * seg - 1)
                  for i in range(conns)]
        with ThreadPoolExecutor(max_workers=conns) as executor:
            # A resposta já aberta (bytes=0-) serve o primeiro pedaço.
            futures = [executor.submit(_download_segment, link, temp_path,
                                       start, end, config, ui, index,
                                       response if i == 0 else None)
                       for i, (start, end) in enumerate(ranges)]
            results = [f.result() for f in futures]
        if not all(results):
            return False, "incompleta: algum pedaço falhou"

    os.replace(temp_path, file_path)
    elapsed = max(time.time() - began, 0.001)
    size_mb = os.path.getsize(file_path) / (1024 * 1024)
    return True, (f"{filename} [dim]({size_mb:.1f} MB em {elapsed:.0f}s, "
                  f"{size_mb / elapsed:.2f} MB/s)[/]")


def _download_part(link, dest_folder, index, config, ui):
    """Baixa uma parte com novas tentativas, reportando tudo na tela."""
    message = "erro desconhecido"
    for attempt in range(config["tentativas"] + 1):
        if attempt:
            ui.reset_part(index, f"[yellow]tentativa {attempt + 1}/"
                                 f"{config['tentativas'] + 1} ({message})")
            if ui.cancel.wait(min(2 ** attempt, 30)):
                raise DownloadCancelled()
        try:
            ok, message = _download_once(link, dest_folder, index, config, ui)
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
    Devolve a lista de resultados (True/False), ou None se cancelado."""
    dest_folder = config["pasta_destino"]
    os.makedirs(dest_folder, exist_ok=True)

    with DownloadUI(len(jobs), config) as ui:
        executor = ThreadPoolExecutor(max_workers=config["arquivos_simultaneos"])
        futures = [executor.submit(_download_part, link, dest_folder, index,
                                   config, ui)
                   for index, link in jobs]
        try:
            # Espera em fatias curtas para o Ctrl+C funcionar no Windows.
            while not all(f.done() for f in futures):
                wait(futures, timeout=0.3)
        except KeyboardInterrupt:
            ui.cancel.set()
            ui.log("[yellow]Cancelando... aguardando as conexões fecharem.")
        executor.shutdown(wait=True, cancel_futures=True)

    if ui.cancel.is_set():
        return None
    return [f.result() for f in futures]


def download_file(link, dest_folder=None, index=0, config=None):
    config = dict(config or load_config())
    if dest_folder:
        config["pasta_destino"] = dest_folder
    results = _run_parts([(index, link)], config)
    return bool(results and results[0])


#Posteriormente deve chamar esse procedimento.
def download_files(config=None):
    config = config or load_config()
    with open('links.json', 'r', encoding='utf-8') as json_file:
        data = json.load(json_file)

    links_list = data.get('links', [])
    if not links_list:
        print("Nenhum link encontrado no arquivo JSON.")
        return False

    results = _run_parts(list(enumerate(links_list)), config)
    if results is None:
        print("Os arquivos já baixados foram mantidos; as partes "
              f"incompletas ficaram como '*{TEMP_SUFFIX}'.")
        return False

    successes = sum(1 for r in results if r)
    total = len(results)
    if successes == total:
        return True

    print(f"{total - successes} parte(s) falharam — use a opção de "
          "tratamento de erro para tentar novamente.")
    return False
