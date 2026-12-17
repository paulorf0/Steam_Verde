import json

CONFIG_FILE = "config.json"

# key: (label, default, min, max, description)
NUMERIC_OPTIONS = {
    "parallel_parts": ("Partes baixadas ao mesmo tempo", 2, 1, 16,
                       "quantos arquivos .rar são baixados em paralelo"),
    "connections_per_part": ("Threads (conexões) por parte", 4, 1, 16,
                             "divide cada parte em pedaços baixados em paralelo"),
    "retries": ("Tentativas em caso de falha", 3, 0, 10,
                "quantas vezes tentar de novo uma parte/pedaço que falhou"),
    "timeout": ("Timeout de conexão (s)", 30, 5, 300,
                "tempo máximo esperando resposta do servidor"),
    "chunk_kb": ("Tamanho do bloco de leitura (KB)", 64, 16, 4096,
                 "quanto é lido da rede por vez antes de gravar no disco"),
    "speed_limit_mb": ("Limite de velocidade (MB/s, 0 = sem)", 0, 0, 1000,
                       "velocidade máxima total; no modo automático é o teto"),
}

DEFAULTS = {key: opt[1] for key, opt in NUMERIC_OPTIONS.items()}
DEFAULTS["dest_folder"] = "downloads"
DEFAULTS["skip_existing"] = True
DEFAULTS["auto_speed"] = True


def load_config():
    """Reads config.json, falling back to defaults for missing or invalid values."""
    config = dict(DEFAULTS)
    try:
        with open(CONFIG_FILE, "r", encoding="utf-8") as f:
            saved = json.load(f)
        if isinstance(saved, dict):
            config.update({k: v for k, v in saved.items() if k in DEFAULTS})
    except (OSError, ValueError):
        pass

    for key, (_, default, lo, hi, _) in NUMERIC_OPTIONS.items():
        if not isinstance(config[key], int) or not lo <= config[key] <= hi:
            config[key] = default
    if not isinstance(config["dest_folder"], str) or not config["dest_folder"].strip():
        config["dest_folder"] = DEFAULTS["dest_folder"]
    config["skip_existing"] = bool(config["skip_existing"])
    config["auto_speed"] = bool(config["auto_speed"])
    return config


def save_config(config):
    with open(CONFIG_FILE, "w", encoding="utf-8") as f:
        json.dump(config, f, ensure_ascii=False, indent=4)


def _show(config, total_parts):
    print("\n" + "=" * 56)
    print("  CONFIGURAÇÃO DO DOWNLOAD")
    if total_parts:
        print(f"  {total_parts} parte(s) para baixar")
    print("=" * 56)
    items = list(NUMERIC_OPTIONS.items())
    for i, (key, (label, *_)) in enumerate(items, start=1):
        print(f"  {i}. {label:<36} {config[key]}")
    n = len(items)
    print(f"  {n + 1}. {'Pasta de destino':<36} {config['dest_folder']}")
    skip = "Sim" if config["skip_existing"] else "Não"
    print(f"  {n + 2}. {'Pular partes já baixadas':<36} {skip}")
    auto = "Sim" if config["auto_speed"] else "Não"
    print(f"  {n + 3}. {'Velocidade automática (pelo disco)':<36} {auto}")
    print("-" * 56)
    print("  Enter = iniciar download · r = restaurar padrões · c = cancelar")


def _edit_numeric(config, key):
    label, _, lo, hi, desc = NUMERIC_OPTIONS[key]
    print(f"\n{label}: {desc}.")
    value = input(f"Novo valor ({lo}-{hi}, atual {config[key]}): ").strip()
    if not value:
        return
    if not value.isdigit() or not lo <= int(value) <= hi:
        print(f"Valor inválido. Use um número entre {lo} e {hi}.")
        return
    config[key] = int(value)


def configure_download(total_parts=None):
    """Shows the settings screen. Returns the saved config, or None if cancelled."""
    config = load_config()
    keys = list(NUMERIC_OPTIONS.keys())

    while True:
        _show(config, total_parts)
        choice = input("Opção > ").strip().lower()

        if choice == "":
            save_config(config)
            return config
        if choice == "c":
            return None
        if choice == "r":
            config = dict(DEFAULTS)
            print("Configurações restauradas para o padrão.")
            continue
        if not choice.isdigit():
            print("Entrada inválida.")
            continue

        num = int(choice)
        if 1 <= num <= len(keys):
            _edit_numeric(config, keys[num - 1])
        elif num == len(keys) + 1:
            folder = input(f"Nova pasta (atual {config['dest_folder']}): ").strip().strip('"')
            if folder:
                config["dest_folder"] = folder
        elif num == len(keys) + 2:
            config["skip_existing"] = not config["skip_existing"]
        elif num == len(keys) + 3:
            config["auto_speed"] = not config["auto_speed"]
        else:
            print("Opção fora do intervalo.")
