import json

def menu():
    with open("jogos.json", "r", encoding="utf-8") as f:
        all_games = json.load(f)

    option = input("Buscar apenas por jogos que tem opção fuckingFast? S/N    ")
    if option == "S":
        game_list = [game for game in all_games if game.get("fuckingfast")]
    else:
        game_list = all_games

    print("Lista de Jogos Disponíveis para download. Selecione o número do jogo que deseja: ")
    index = 0
    while index < len(game_list):
        for i in range(index, min(index + 10, len(game_list))):
            print(f"{i+1}. {game_list[i]['nome']}")
        key = input("Digite 's' para sair e tecle qualquer tecla para continuar: ")
        if key == "s":
            break
        index += 10

    option = input("\n 1. Buscar por número \n 2. Buscar por nome \n Digite: ")
    game_link = ""
    if option == "1":
        try:
            index = int(input("Digite o numero: "))
            game_link = game_list[index-1]["link"]
        except (ValueError, IndexError):
            print("Número inválido.")
            return False
    elif option == "2":
        name = input("Digite o nome: ")
        game_link = search_by_name(game_list, name)
    else:
        print("Opção inválida.")
        return False

    return game_link

def search_by_name(game_list, name):
    while True:
        matching_games = []
        for game in game_list:
            if name.lower() in game["nome"].lower():
                matching_games.append(game)

        if len(matching_games) == 0:
            print(f'Nenhum jogo encontrado com "{name}". Tente novamente.')
            name = input("Digite o nome: ")
            continue

        if len(matching_games) == 1:
            return matching_games[0]["link"]

        for index, game in enumerate(matching_games):
            print(f"{index+1}. {game['nome']}")

        while True:
            try:
                choice = int(input("Digite o número do jogo: "))
                if 1 <= choice <= len(matching_games):
                    return matching_games[choice-1]["link"]
                print("Número fora do intervalo. Tente novamente.")
            except ValueError:
                print("Entrada inválida. Digite um número.")
