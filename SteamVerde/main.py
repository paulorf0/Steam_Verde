from CapturarJogos import FitGirl, FitGirlsFuckingFast
from ListaDeJogos import Menu 
from DownloadJogos import FuckingFast, BaixarArquivos
from TratamentoErro import TratamentoErro
import os


if not FitGirl():
    print("Houve um erro para capturar os jogos...")
    exit(1)

FitGirlsFuckingFast()

while 1:
    link = Menu()
    FuckingFast(link)
    BaixarArquivos()
    TratamentoErro()
    os.remove('links.json')
    
    print(f"Siga o procedimento da página: {link}")
    
    op = input("Deseja sair? S/N   ")
    if op == "S":
        break