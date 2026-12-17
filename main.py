from capture_games import capture_fitgirl_games, filter_fuckingfast_games
from game_list import menu
from download_games import get_fuckingfast_links, download_files, TEMP_SUFFIX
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


def run_download(game_link, config):
    indices = None
    while True:
        status, failed = download_files(config, indices)
        if status == "paused":
            print("Download pausado. Para continuar, abra o programa de novo "
                  "e escolha retomar.")
            return
        if status == "done":
            print("Todas as partes foram baixadas e conferidas.\n"
                  f"Siga o procedimento da página para instalar: {game_link}")
            return

        numbers = ", ".join(str(i + 1) for i in failed)
        answer = input(f"\n{len(failed)} parte(s) não foram baixadas: {numbers}.\n"
                       "[T] tentar de novo agora · Enter = deixar para depois > ")
        if answer.strip().upper() != "T":
            print("Essas partes ficaram pendentes. Ao abrir o programa de novo, "
                  "escolha retomar para baixá-las.")
            return
        indices = failed


def discard_pending(state):
    folder = state["dest_folder"]
    temps = [os.path.join(folder, p["file"] + TEMP_SUFFIX)
             for p in state["parts"] if p["file"] and not p["done"]]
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
    state = load_state()
    if not state:
        return

    finished, total, downloaded, known = summarize(state)
    print("\n" + "=" * 56)
    print("  DOWNLOAD PENDENTE")
    print("=" * 56)
    print(f"  Jogo:    {state['name']}")
    print(f"  Início:  {state.get('started_at', '?')}")
    print(f"  Partes:  {finished}/{total} concluída(s)")
    print(f"  Baixado: {fmt_size(downloaded)}" + (f" de ~{fmt_size(known)} conhecidos" if known else ""))
    print(f"  Pasta:   {state['dest_folder']}")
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
    if config["dest_folder"] != state["dest_folder"]:
        print(f"A pasta de destino continua '{state['dest_folder']}', "
              "onde estão os arquivos já baixados.")
    config["dest_folder"] = state["dest_folder"]

    run_download(state["game_link"], config)


def start_new_download(link):
    page_links = get_fuckingfast_links(link)
    if not page_links:
        print("Não foi possível capturar os links de download deste jogo.")
        return

    pending = load_state()
    if pending:
        answer = input(f"Existe um download pendente de '{pending['name']}'. "
                       "Começar este vai substituí-lo. Continuar? S/N   ").strip().upper()
        if answer != "S":
            return

    config = configure_download(len(page_links))
    if config is None:
        print("Download cancelado.")
        return

    create_state(link, game_name(link), page_links, config["dest_folder"])
    run_download(link, config)


def main():
    offer_resume()

    if not capture_fitgirl_games():
        print("Houve um erro para capturar os jogos...")
        return

    filter_fuckingfast_games()

    while True:
        link = menu()
        if not link:
            break
        start_new_download(link)


try:
    main()
except (KeyboardInterrupt, EOFError):
    print("\nSaindo.")
