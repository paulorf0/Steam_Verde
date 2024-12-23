from DownloadJogos import BaixarArquivos, baixar_arquivo

import json

def TratamentoErro():
    op = input("Houve erro no donwload? S/N   ")
    if op == "N":
        return 
    
    op = input("A tentativa de download ocorreu de qual site? \n 1. FitGirl \n Digite: ")

    if op == "1":
        ErroDownloadFitGirl()
    
    TratamentoErro()

def ErroDownloadFitGirl():
    index = input("Deseja baixar todos os arquivos ou uma parte especifica? \n\n Digite 0 para baixar todos os arquivos novamente ou digite o número da parte especifica que deseja baixar: ")
    if index == "0":
        BaixarArquivos()
    else:
        with open('links.json', 'r', encoding='utf-8') as json_file:
            data = json.load(json_file)

        links_list = data.get('links', [])
        link = links_list[int(index)-1]
        
        baixar_arquivo(link, index=int(index)-1)