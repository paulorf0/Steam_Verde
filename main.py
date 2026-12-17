from capture_games import capture_fitgirl_games, filter_fuckingfast_games
from game_list import menu
from download_games import get_fuckingfast_links, download_files
from error_handling import handle_download_error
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

    download_files()
    handle_download_error()
    if os.path.exists('links.json'):
        os.remove('links.json')

    print(f"Siga o procedimento da página: {link}")

    option = input("Deseja sair? S/N   ")
    if option == "S":
        break
