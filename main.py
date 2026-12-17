from capture_games import capture_fitgirl_games, filter_fuckingfast_games
from game_list import menu
from download_games import get_fuckingfast_links, download_files
from error_handling import handle_download_error
from download_config import configure_download
import json
import os


if not capture_fitgirl_games():
    print("Houve um erro para capturar os jogos...")
    exit(1)

filter_fuckingfast_games()

while 1:
    link = menu()
    if not link:
        option = input("Deseja sair? S/N   ")
        if option == "S":
            break
        continue

    if not get_fuckingfast_links(link):
        print("Não foi possível capturar os links de download deste jogo.")
        option = input("Deseja sair? S/N   ")
        if option == "S":
            break
        continue

    with open('links.json', 'r', encoding='utf-8') as f:
        total_parts = len(json.load(f).get('links', []))

    config = configure_download(total_parts)
    if config is None:
        print("Download cancelado.")
        os.remove('links.json')
        continue

    download_files(config)
    handle_download_error()
    if os.path.exists('links.json'):
        os.remove('links.json')

    print(f"Siga o procedimento da página: {link}")

    option = input("Deseja sair? S/N   ")
    if option == "S":
        break
