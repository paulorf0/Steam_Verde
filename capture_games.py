import json
from bs4 import BeautifulSoup
import requests
import os

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                  "AppleWebKit/537.36 (KHTML, like Gecko) "
                  "Chrome/120.0.0.0 Safari/537.36"
}

GAMES_FILE = "jogos.json"

games = []

def capture_fitgirl_games():
    if os.path.exists(GAMES_FILE):
        print("O link para download dos jogos já foi salvo.")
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
                games.append({"nome": name, "link": href, "fuckingfast": False})
        else:
            print(f"Erro ({response.status_code}) ao pegar a página {page_number}")

    if games:
        with open(GAMES_FILE, "w", encoding="utf-8") as f:
            json.dump(games, f, ensure_ascii=False)
        return True

    print("Nenhum jogo foi capturado.")
    return False

def filter_fuckingfast_games():

    if not os.path.exists(GAMES_FILE):
        return False

    with open(GAMES_FILE, "r", encoding="utf-8") as f:
        all_games = json.load(f)

    # Se algum jogo já está marcado, a filtragem já foi feita antes.
    if any(game.get("fuckingfast") for game in all_games):
        return True

    def save():
        with open(GAMES_FILE, "w", encoding="utf-8") as f:
            json.dump(all_games, f, ensure_ascii=False)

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
                    game["fuckingfast"] = True
                    print(f"Jogo marcado: {game['nome']}")
                    count += 1
        except:
            print(f"Erro de conexão no link: {game['link']}")

        if count >= checkpoint:
            save()
            print(f"Checkpoint: progresso salvo.")
            count = 0

    save()
    print("Processamento finalizado. Todos os jogos salvos.")

    return True
