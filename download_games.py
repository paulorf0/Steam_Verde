from bs4 import BeautifulSoup
import requests
import json
import re
import os
from urllib.parse import unquote, urlparse
from concurrent.futures import ThreadPoolExecutor

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                  "AppleWebKit/537.36 (KHTML, like Gecko) "
                  "Chrome/120.0.0.0 Safari/537.36"
}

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
    response = requests.get(url, headers=HEADERS, timeout=30)

    if response.status_code == 200:
        soup = BeautifulSoup(response.text, 'html.parser')
        first_div = soup.find('div', class_='su-spoiler-content su-u-clearfix su-u-trim')

        if first_div:
            next_div = first_div.find_next('div', class_='su-spoiler-content su-u-clearfix su-u-trim')
            if next_div:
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
            else:
                print("Não foi possível localizar a seção de links na página.")
                return False
        else:
            return False
    else:
        print(f"Erro ao acessar a página")
        return False

    if not capture_download_links():
        return False
    return True

def capture_download_links():
    with open('links.json', 'r', encoding='utf-8') as json_file:
        data = json.load(json_file)

    links_list = data.get('links', [])
    download_links = []

    print(f"Existem {len(links_list)} link(s) para serem capturados...\n\n")

    for index, link in enumerate(links_list):
        url = link
        try:
            response = requests.get(url, headers=HEADERS, timeout=30)
        except Exception as e:
            print(f"Erro ao capturar link da parte {index+1}: {e}")
            continue

        if response.status_code == 200:
            soup = BeautifulSoup(response.text, 'html.parser')
            html_text = soup.prettify()

            pattern = r'window\.open\("https://(.*?)"\)'
            matches = re.findall(pattern, html_text)

            download_links += ([f"https://{match}" for match in matches])
            print(f"Capturando link da parte {index+1}")
        else:
            print(f"Falha ({response.status_code}) ao capturar link da parte {index+1}")

    if not download_links:
        print("Houve um erro em capturar os links...")
        return False

    data = {"links": download_links}
    with open('links.json', 'w', encoding='utf-8') as json_file:
        json.dump(data, json_file, ensure_ascii=False, indent=4)

    if data:
        print("Todos os links foram capturados...")
        return True

    print("Houve um erro em capturar os links...")
    return False

def download_file(link, dest_folder="downloads", index=0):
    try:
        print(f"Baixando parte {index+1}")
        response = requests.get(link, stream=True, timeout=30, headers=HEADERS)

        if response.status_code != 200:
            print(f"Falha ao baixar parte {index+1} (HTTP {response.status_code}).")
            return False

        # Define o nome do arquivo: tenta o header, senão usa a URL.
        filename = _filename_from_content_disposition(
            response.headers.get('Content-Disposition'))
        if not filename:
            filename = os.path.basename(urlparse(link).path)
        if not filename:
            filename = f"parte_{index+1}.bin"
        filename = _sanitize_filename(filename)

        file_path = os.path.join(dest_folder, filename)
        expected_size = int(response.headers.get('Content-Length', 0))

        downloaded = 0
        with open(file_path, 'wb') as file:
            for chunk in response.iter_content(chunk_size=1024 * 64):
                if chunk:
                    file.write(chunk)
                    downloaded += len(chunk)

        # Verifica se o download veio completo.
        if expected_size and downloaded < expected_size:
            print(f"Parte {index+1} incompleta "
                  f"({downloaded}/{expected_size} bytes). Arquivo pode estar corrompido.")
            return False

        print(f"Download concluído, parte {index+1} -> {filename}")
        return True
    except Exception as e:
        print(f"Erro ao baixar parte {index+1}: {e}")
        return False

#Posteriormente deve chamar esse procedimento.
def download_files():
    with open('links.json', 'r', encoding='utf-8') as json_file:
        data = json.load(json_file)

    links_list = data.get('links', [])
    if not links_list:
        print("Nenhum link encontrado no arquivo JSON.")
        return False

    dest_folder = "downloads"
    os.makedirs(dest_folder, exist_ok=True)

    results = []
    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [
            executor.submit(download_file, link, dest_folder, index)
            for index, link in enumerate(links_list)
        ]
        for future in futures:
            results.append(future.result())

    successes = sum(1 for r in results if r)
    total = len(results)
    if successes == total:
        print(f"Todos os {total} arquivo(s) foram baixados com sucesso.")
        return True

    print(f"{successes}/{total} arquivo(s) baixados. "
          f"{total - successes} parte(s) falharam — use a opção de tratamento de erro para tentar novamente.")
    return False
