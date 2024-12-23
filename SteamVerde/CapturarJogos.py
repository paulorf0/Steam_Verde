import json
from bs4 import BeautifulSoup
import requests
import os

jogos = []

def FitGirl():
    if os.path.exists("TodosOsJogos.json"):
        print("O link para download dos jogos já foram salvo.")
        return True
    
    for number_page in range(1, 102):
        url = f"https://fitgirl-repacks.site/all-my-repacks-a-z/?lcp_page0={number_page}#lcp_instance_0"
        response = requests.get(url)

        if response.status_code == 200:
            soup = BeautifulSoup(response.text, 'html.parser')
            print(soup)
            div = soup.find("ul", class_={"lcp_catlist"})
            
            if not div:
                return False
            
            links = div.find_all("a")
            hrefs = [a['href'] for a in links]
            textos = [a.text.strip() for a in links]
            print(f"link: {hrefs} nome: {textos}")
            for texto, href in zip(textos, hrefs):
                jogos.append({"nome": texto, "link": href})
        else:
            print("Erro em pegar a página")

    if jogos:
        with open("TodosOsJogos.json", "w", encoding="utf-8") as f:
            json.dump(jogos, f, indent=4, ensure_ascii=False)

def FitGirlsFuckingFast():

    if not os.path.exists("TodosOsJogos.json"):
        return False
    
    if os.path.exists("JogosFuckingFast.json"):
        return True

    with open("TodosOsJogos.json", "r", encoding="utf-8") as f:
        jogos = json.load(f)

    fuckingFastGames = []
    checkpoint = 30
    count = 0

    for jogo in jogos:    
        try:
            response = requests.get(jogo['link'])

            if response.status_code == 200:
                soup = BeautifulSoup(response.text, 'html.parser')
                ancoras = soup.find_all('a')
                encontrou = any("Filehoster: FuckingFast" in a.get_text() for a in ancoras)
                if encontrou:
                    fuckingFastGames.append(jogo)
                    print(f"Jogo adicionado: {jogo}")
                    count += 1
        except:
            print(f"Erro de conexão no link: {jogo['link']}")

        if count >= checkpoint:
            with open("JogosFuckingFast.json", "w", encoding="utf-8") as f:
                json.dump(fuckingFastGames, f, indent=4, ensure_ascii=False)
            print(f"Checkpoint: {count} jogos salvos até agora.")
            count = 0  

    if count > 0:
        with open("JogosFuckingFast.json", "w", encoding="utf-8") as f:
            json.dump(fuckingFastGames, f, indent=4, ensure_ascii=False)
        print("Processamento finalizado. Todos os jogos salvos.")

    return True

