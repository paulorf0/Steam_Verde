from download_games import download_files, download_file

import json

def handle_download_error():
    option = input("Houve erro no donwload? S/N   ")
    if option == "N":
        return

    option = input("A tentativa de download ocorreu de qual site? \n 1. FitGirl \n Digite: ")

    if option == "1":
        handle_fitgirl_download_error()

    handle_download_error()

def handle_fitgirl_download_error():
    index = input("Deseja baixar todos os arquivos ou uma parte especifica? \n\n Digite 0 para baixar todos os arquivos novamente ou digite o número da parte especifica que deseja baixar: ")
    if index == "0":
        download_files()
    else:
        with open('links.json', 'r', encoding='utf-8') as json_file:
            data = json.load(json_file)

        links_list = data.get('links', [])
        link = links_list[int(index)-1]

        download_file(link, index=int(index)-1)
