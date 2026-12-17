from download_games import download_files
from resume_state import load_state


def handle_download_error():
    option = input("Houve erro no donwload? S/N   ")
    if option == "N":
        return

    option = input("A tentativa de download ocorreu de qual site? \n 1. FitGirl \n Digite: ")

    if option == "1":
        handle_fitgirl_download_error()

    handle_download_error()

def handle_fitgirl_download_error():
    state = load_state()
    if not state:
        print("Não há partes pendentes: todas já foram baixadas.")
        return

    index = input("Deseja baixar todos os arquivos ou uma parte especifica? \n\n Digite 0 para baixar todos os arquivos novamente ou digite o número da parte especifica que deseja baixar: ")
    if index == "0":
        download_files()
    elif index.isdigit() and 1 <= int(index) <= len(state["parts"]):
        download_files(indices=[int(index) - 1])
    else:
        print("Parte inválida.")
