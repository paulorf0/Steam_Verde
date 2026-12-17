from capture_games import capture_fitgirl_games, filter_fuckingfast_games
from game_list import menu
from download_games import (get_fuckingfast_links, resolve_download_links,
                            download_files, TEMP_SUFFIX)
from error_handling import handle_download_error
from download_config import configure_download
from resume_state import load_state, create_state, delete_state, summarize
import json
import os


def game_name(link):
    try:
        with open("jogos.json", "r", encoding="utf-8") as f:
            for game in json.load(f):
                if game.get("link") == link:
                    return game.get("nome")
    except (OSError, ValueError):
        pass
    return None


def fmt_size(n):
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024:
            return f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.2f} TB"


def run_download(game_link, page_links, skip, config):
    """Resolve os links das partes que faltam e baixa."""
    try:
        if not resolve_download_links(page_links, skip):
            print("Não foi possível capturar os links de download. "
                  "O download continua pendente; tente retomar mais tarde.")
            return
    except KeyboardInterrupt:
        print("\nInterrompido. O download continua pendente para retomar depois.")
        return

    download_files(config)
    handle_download_error()
    if os.path.exists('links.json'):
        os.remove('links.json')

    print(f"Siga o procedimento da página: {game_link}")


def discard_pending(state):
    folder = state["pasta_destino"]
    temps = [os.path.join(folder, p["arquivo"] + TEMP_SUFFIX)
             for p in state["partes"] if p["arquivo"] and not p["concluida"]]
    temps = [t for t in temps if os.path.exists(t)]
    if temps:
        answer = input(f"Apagar também {len(temps)} arquivo(s) parcial(is) "
                       f"(*{TEMP_SUFFIX})? S/N   ").strip().upper()
        if answer == "S":
            for t in temps:
                os.remove(t)
    delete_state()
    print("Download pendente descartado.")


def offer_resume():
    """Se há um download interrompido, oferece retomar, descartar ou
    deixar para depois (o pendente continua salvo)."""
    state = load_state()
    if not state:
        return

    done, total, got, known = summarize(state)
    print("\n" + "=" * 56)
    print("  DOWNLOAD PENDENTE")
    print("=" * 56)
    print(f"  Jogo:    {state['nome']}")
    print(f"  Início:  {state.get('iniciado_em', '?')}")
    print(f"  Partes:  {done}/{total} concluída(s)")
    print(f"  Baixado: {fmt_size(got)}" + (f" de ~{fmt_size(known)} conhecidos" if known else ""))
    print(f"  Pasta:   {state['pasta_destino']}")
    print("-" * 56)

    while True:
        choice = input("[R] retomar · [D] descartar · Enter = decidir depois > ").strip().upper()
        if choice == "":
            return
        if choice == "D":
            discard_pending(state)
            return
        if choice == "R":
            break
        print("Entrada inválida.")

    config = configure_download(total)
    if config is None:
        print("Retomada cancelada. O download continua pendente.")
        return
    if config["pasta_destino"] != state["pasta_destino"]:
        print(f"A pasta de destino continua '{state['pasta_destino']}', "
              "onde estão os arquivos já baixados.")
    config["pasta_destino"] = state["pasta_destino"]

    skip = {i for i, p in enumerate(state["partes"]) if p["concluida"]}
    run_download(state["jogo"], [p["pagina"] for p in state["partes"]], skip, config)


def start_new_download(link):
    page_links = get_fuckingfast_links(link)
    if not page_links:
        print("Não foi possível capturar os links de download deste jogo.")
        return

    pending = load_state()
    if pending:
        answer = input(f"Existe um download pendente de '{pending['nome']}'. "
                       "Começar este vai substituí-lo. Continuar? S/N   ").strip().upper()
        if answer != "S":
            return

    config = configure_download(len(page_links))
    if config is None:
        print("Download cancelado.")
        return

    create_state(link, game_name(link), page_links, config["pasta_destino"])
    run_download(link, page_links, set(), config)


offer_resume()

if not capture_fitgirl_games():
    print("Houve um erro para capturar os jogos...")
    exit(1)

filter_fuckingfast_games()

while 1:
    link = menu()
    if link:
        start_new_download(link)

    option = input("Deseja sair? S/N   ")
    if option.strip().upper() == "S":
        break
