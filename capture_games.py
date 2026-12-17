import json
from bs4 import BeautifulSoup
import requests
import os

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                  "AppleWebKit/537.36 (KHTML, like Gecko) "
                  "Chrome/120.0.0.0 Safari/537.36"
}

games = []

def capture_fitgirl_games():
    if os.path.exists("TodosOsJogos.json"):
        print("O link para download dos jogos já foram salvo.")
        return True

    for page_number in range(1, 102):
        url = f"https://fitgirl-repacks.site/all-my-repacks-a-z/?lcp_page0={page_number}#lcp_instance_0"
        try:
            response = requests.get(url, headers=HEADERS, timeout=30)
        except Exception as e:
            print(f"Erro de conexão na página {page_number}: {e}")
            continue

        if response.status_code == 200:
            soup = BeautifulSoup(response.text, 'html.parser')
            div = soup.find("ul", class_={"lcp_catlist"})

            if not div:
                print(f"Página {page_number}: lista de jogos não encontrada.")
                continue

            links = div.find_all("a")
            hrefs = [a['href'] for a in links]
            names = [a.text.strip() for a in links]
            print(f"Página {page_number}: {len(hrefs)} jogo(s) capturado(s).")
            for name, href in zip(names, hrefs):
                games.append({"nome": name, "link": href})
        else:
            print(f"Erro ({response.status_code}) ao pegar a página {page_number}")

    if games:
        with open("TodosOsJogos.json", "w", encoding="utf-8") as f:
            json.dump(games, f, indent=4, ensure_ascii=False)
        return True

    print("Nenhum jogo foi capturado.")
    return False

def filter_fuckingfast_games():

    if not os.path.exists("TodosOsJogos.json"):
        return False

    if os.path.exists("JogosFuckingFast.json"):
        return True

    with open("TodosOsJogos.json", "r", encoding="utf-8") as f:
        all_games = json.load(f)

    fuckingfast_games = []
    checkpoint = 30
    count = 0

    for game in all_games:
        try:
            response = requests.get(game['link'], headers=HEADERS, timeout=30)

            if response.status_code == 200:
                soup = BeautifulSoup(response.text, 'html.parser')
                anchors = soup.find_all('a')
                found = any("Filehoster: FuckingFast" in a.get_text() for a in anchors)
                if found:
                    fuckingfast_games.append(game)
                    print(f"Jogo adicionado: {game}")
                    count += 1
        except:
            print(f"Erro de conexão no link: {game['link']}")

        if count >= checkpoint:
            with open("JogosFuckingFast.json", "w", encoding="utf-8") as f:
                json.dump(fuckingfast_games, f, indent=4, ensure_ascii=False)
            print(f"Checkpoint: {count} jogos salvos até agora.")
            count = 0

    if count > 0:
        with open("JogosFuckingFast.json", "w", encoding="utf-8") as f:
            json.dump(fuckingfast_games, f, indent=4, ensure_ascii=False)
        print("Processamento finalizado. Todos os jogos salvos.")

    return True
