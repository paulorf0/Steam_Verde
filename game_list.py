import json

from capture_games import update_games

PAGE_SIZE = 10
GAMES_FILE = "jogos.json"

# Sentinelas para as ações de navegação (não são links).
_RESEARCH = object()
_QUIT = object()


def menu():
    with open(GAMES_FILE, "r", encoding="utf-8") as f:
        all_games = json.load(f)

    while True:
        query = input(
            "\nBuscar (Enter = todos · :ff = só FuckingFast · :att = atualizar · q = sair): "
        ).strip()

        if query.lower() == "q":
            return False

        if query.lower() in (":att", ":atualizar"):
            update_games()
            with open(GAMES_FILE, "r", encoding="utf-8") as f:
                all_games = json.load(f)
            continue

        only_ff = False
        low = query.lower()
        if low == ":ff" or low.startswith(":ff "):
            only_ff = True
            query = query[3:].strip()

        term = query.lower()
        results = [
            game for game in all_games
            if (not only_ff or game.get("fuckingfast"))
            and term in game["nome"].lower()
        ]

        if not results:
            print(f'Nenhum jogo encontrado para "{query}". Tente de novo.')
            continue

        result = _browse(results)
        if result is _RESEARCH:
            continue
        if result is _QUIT:
            return False
        return result  # link do jogo escolhido


def _browse(results):
    """Mostra os resultados paginados e devolve o link escolhido,
    ou _RESEARCH / _QUIT conforme a ação do usuário."""
    total = len(results)
    pages = (total + PAGE_SIZE - 1) // PAGE_SIZE
    page = 0

    while True:
        start = page * PAGE_SIZE
        end = min(start + PAGE_SIZE, total)

        print(f"\n{total} resultado(s) · página {page + 1}/{pages}")
        for i in range(start, end):
            tag = "[FF]" if results[i].get("fuckingfast") else "    "
            print(f"  {i + 1:>4}. {tag} {results[i]['nome']}")

        nav = []
        if page + 1 < pages:
            nav.append("[n] próxima")
        if page > 0:
            nav.append("[p] anterior")
        nav += ["[/] nova busca", "[q] sair"]
        choice = input("nº p/ baixar · " + " · ".join(nav) + " > ").strip().lower()

        if choice == "q":
            return _QUIT
        if choice == "/":
            return _RESEARCH
        if choice == "n":
            if page + 1 < pages:
                page += 1
            else:
                print("Já está na última página.")
            continue
        if choice == "p":
            if page > 0:
                page -= 1
            else:
                print("Já está na primeira página.")
            continue
        if choice.isdigit():
            num = int(choice)
            if 1 <= num <= total:
                return results[num - 1]["link"]
            print("Número fora do intervalo.")
            continue
        print("Entrada inválida.")
