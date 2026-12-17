import json
import os
import re
import html
from email.utils import parsedate_to_datetime
from bs4 import BeautifulSoup
import requests

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                  "AppleWebKit/537.36 (KHTML, like Gecko) "
                  "Chrome/120.0.0.0 Safari/537.36"
}

GAMES_FILE = "jogos.json"
STATE_FILE = "estado.json"
FEED_URL = "https://fitgirl-repacks.site/feed/"
GAME_CATEGORY = "Lossless Repack"  # categoria que distingue jogo de digest/upcoming

games = []


def _has_fuckingfast(link):
    """True se a página do jogo oferece o filehoster FuckingFast."""
    try:
        response = requests.get(link, headers=HEADERS, timeout=30)
    except Exception:
        return False
    if response.status_code != 200:
        return False
    soup = BeautifulSoup(response.text, 'html.parser')
    return any("Filehoster: FuckingFast" in a.get_text() for a in soup.find_all('a'))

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
        if _has_fuckingfast(game['link']):
            game["fuckingfast"] = True
            print(f"Jogo marcado: {game['nome']}")
            count += 1

        if count >= checkpoint:
            save()
            print(f"Checkpoint: progresso salvo.")
            count = 0

    save()
    print("Processamento finalizado. Todos os jogos salvos.")

    return True


def _clean(text):
    """Remove wrapper CDATA e decodifica entidades HTML de um campo do feed."""
    text = text.strip()
    m = re.match(r"<!\[CDATA\[(.*?)\]\]>$", text, re.S)
    if m:
        text = m.group(1)
    return html.unescape(text).strip()


def _parse_feed_page(paged):
    """Lê uma página do feed RSS e devolve os itens (nome, link, data, categorias)."""
    url = FEED_URL if paged == 1 else f"{FEED_URL}?paged={paged}"
    try:
        response = requests.get(url, headers=HEADERS, timeout=30)
    except Exception as e:
        print(f"Erro ao ler o feed (página {paged}): {e}")
        return []
    if response.status_code != 200:
        return []

    items = []
    for block in re.findall(r"<item>(.*?)</item>", response.text, re.S):
        title = re.search(r"<title>(.*?)</title>", block, re.S)
        link = re.search(r"<link>(.*?)</link>", block, re.S)
        pub = re.search(r"<pubDate>(.*?)</pubDate>", block, re.S)
        cats = re.findall(r"<category><!\[CDATA\[(.*?)\]\]></category>", block)
        if not cats:
            cats = re.findall(r"<category>(.*?)</category>", block, re.S)
        items.append({
            "nome": _clean(title.group(1)) if title else "",
            "link": link.group(1).strip() if link else "",
            "pub": pub.group(1).strip() if pub else None,
            "cats": [c.strip() for c in cats],
        })
    return items


def _load_watermark():
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE, "r", encoding="utf-8") as f:
                ts = json.load(f).get("ultima_atualizacao")
            if ts:
                from datetime import datetime
                return datetime.fromisoformat(ts)
        except Exception:
            pass
    return None


def _save_watermark(dt):
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump({"ultima_atualizacao": dt.isoformat()}, f, ensure_ascii=False)


def update_games():
    """Atualização incremental via feed RSS (cronológico, mais novo primeiro).

    Para assim que alcança a marca d'água da última atualização; na primeira
    vez (sem marca), para após algumas páginas sem jogos novos. Só adiciona
    jogos — remoções exigem rebuild completo (apagar o jogos.json).
    """
    if not os.path.exists(GAMES_FILE):
        print("O catálogo ainda não existe. Rode a captura inicial primeiro.")
        return 0

    with open(GAMES_FILE, "r", encoding="utf-8") as f:
        all_games = json.load(f)

    known = {g["link"].rstrip("/") for g in all_games}
    watermark = _load_watermark()

    new_items = []
    newest_seen = None
    empty_pages = 0
    paged = 1
    MAX_PAGES = 60  # trava de segurança

    print("Procurando jogos novos no feed...")
    stop = False
    while not stop and paged <= MAX_PAGES:
        items = _parse_feed_page(paged)
        if not items:
            break

        new_this_page = 0
        for item in items:
            pub = parsedate_to_datetime(item["pub"]) if item["pub"] else None
            if pub and (newest_seen is None or pub > newest_seen):
                newest_seen = pub

            # Feed é decrescente por data: ao passar da marca, o resto já é conhecido.
            if watermark and pub and pub <= watermark:
                stop = True
                break

            if GAME_CATEGORY not in item["cats"]:
                continue  # digest, upcoming, etc.
            if item["link"].rstrip("/") in known:
                continue  # já temos (jogo atualizado reaparece no feed)

            known.add(item["link"].rstrip("/"))
            new_items.append(item)
            new_this_page += 1

        # Sem marca d'água (1ª vez): para após 3 páginas seguidas sem novidade.
        if not watermark:
            empty_pages = empty_pages + 1 if new_this_page == 0 else 0
            if empty_pages >= 3:
                break

        paged += 1

    if not new_items:
        if newest_seen:
            _save_watermark(newest_seen)
        print("Nenhum jogo novo encontrado.")
        return 0

    print(f"{len(new_items)} jogo(s) novo(s). Verificando FuckingFast...")
    for item in new_items:
        ff = _has_fuckingfast(item["link"])
        all_games.append({"nome": item["nome"], "link": item["link"], "fuckingfast": ff})
        print(f"  + {'[FF] ' if ff else ''}{item['nome']}")

    all_games.sort(key=lambda g: g["nome"].lower())  # mantém a lista em ordem A-Z
    with open(GAMES_FILE, "w", encoding="utf-8") as f:
        json.dump(all_games, f, ensure_ascii=False)

    if newest_seen:
        _save_watermark(newest_seen)
    print(f"Catálogo atualizado: {len(new_items)} jogo(s) adicionado(s).")
    return len(new_items)
