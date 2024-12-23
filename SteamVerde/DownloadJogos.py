from bs4 import BeautifulSoup
import requests
import json
import re
import os
from concurrent.futures import ThreadPoolExecutor

#Chamar essa função.
def FuckingFast(url):
    response = requests.get(url)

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


                data = {"links": links}
                with open('links.json', 'w', encoding='utf-8') as json_file:
                    json.dump(data, json_file, ensure_ascii=False, indent=4)
        else:
            return False
    else:
        print(f"Erro ao acessar a página")
        return False
    
    if not capturarLinkDownload():
        return False
    return True
    
def capturarLinkDownload():
    with open('links.json', 'r', encoding='utf-8') as json_file:
        data = json.load(json_file)

    links_list = data.get('links', [])  
    links_download = []

    print(f"Existem {len(links_list)} link(s) para serem capturados...\n\n")

    for index,link in enumerate(links_list):
        url = link
        response = requests.get(url)

        if response.status_code == 200:
            soup = BeautifulSoup(response.text, 'html.parser')
            html_text = soup.prettify()

            pattern = r'window\.open\("https://(.*?)"\)'
            matches = re.findall(pattern, html_text)
            
            links_download += ([f"https://{match}" for match in matches])
            print(f"Capturando link da parte {index+1}")

    data = {"links": links_download}
    with open('links.json', 'w', encoding='utf-8') as json_file:
        json.dump(data, json_file, ensure_ascii=False, indent=4)

    if data:
        print("Todos os links foram capturados...")
        return True
    
    print("Houve um erro em capturar os links...")
    return False

def baixar_arquivo(link, pasta_destino = "downloads", index = 0):
    try:
        print(f"Baixando parte {index+1}")
        resposta = requests.get(link, stream=True, timeout=30)
        
        if resposta.status_code == 200:
            nome_arquivo = (
                resposta.headers.get('Content-Disposition')
                .split("''"))[-1]

            caminho_arquivo = os.path.join(pasta_destino, nome_arquivo)
            with open(caminho_arquivo, 'wb') as arquivo:
                for chunk in resposta.iter_content(chunk_size=2048):
                    arquivo.write(chunk)
            print(f"Download concluído, parte {index+1}")
        else:
            print(f"Falha ao baixar parte {index+1}.")
    except Exception as e:
        print(f"Erro ao baixar parte {index+1}")

#Posteriormente deve chamar esse procedimento.
def BaixarArquivos():
    with open('links.json', 'r', encoding='utf-8') as json_file:
        data = json.load(json_file)

    links_list = data.get('links', [])
    if not links_list:
        print("Nenhum link encontrado no arquivo JSON.")
        return False

    pasta_destino = "downloads"
    os.makedirs(pasta_destino, exist_ok=True)
    # baixar_arquivo(links_list[0], pasta_destino, 1)
    with ThreadPoolExecutor(max_workers=2) as executor:
        for index, link in enumerate(links_list):
            executor.submit(baixar_arquivo, link, pasta_destino, index)

    print("Todos os arquivos foram baixados...")
    return True
