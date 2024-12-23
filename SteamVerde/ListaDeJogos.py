import json

def Menu():
    with open("TodosOsJogos.json", "r", encoding="utf-8") as f:
        todosJogos = json.load(f)
    with open("JogosFuckingFast.json", "r", encoding="utf-8") as f:
        jogosFucking = json.load(f)

    lista = []
    op = input("Buscar apenas por jogos que tem opção fuckingFast? S/N    ")
    if op == "S":
        lista = jogosFucking
    else:
        lista = todosJogos

    print("Lista de Jogos Disponíveis para download. Selecione o número do jogo que deseja: ")
    index = 0
    while index < len(lista):
        for i in range(index, index+10):
            print(f"{i+1}. {lista[i]['nome']}")
        v = input("Digite 's' para sair e tecle qualquer tecla para continuar: ")
        if v == "s":
            break
        index += 10
    
    op = input("\n 1. Buscar por número \n 2. Buscar por nome \n Digite: ")
    link_jogo = ""
    if op == "1":
        index = int(input("Digite o numero: "))
        link_jogo = lista[index-1]["link"]
    elif op == "2":
        nome = input("Digite o nome: ")
        link_jogo = BuscarPorNome(lista, nome)
    else:
        print("Opção inválida.")
        return False
    
    return link_jogo

def BuscarPorNome(lista, nome):
    Jogos_Nome_Igual = []
    for jogo in lista:
            if nome.lower() in jogo["nome"].lower():
                Jogos_Nome_Igual.append(jogo)
    
    if len(Jogos_Nome_Igual) > 1:
        for index, jogo in enumerate(Jogos_Nome_Igual):
            print(f"{index+1}. {jogo['nome']}")

        index = int(input("Digite o número do jogo."))
        return Jogos_Nome_Igual[index-1]["link"]
    else:
        return Jogos_Nome_Igual[0]["link"]
    