"""Tela "Vale separar?": bilhete único ou passagens separadas, saindo de São Paulo, na conta de duas pessoas.

Lê <pasta>/trechos/resultado.json, que a coleta de trechos grava, e monta dados/TRECHOS.json. Sem esse arquivo, a tela não aparece.
Só diz "compensa" para o caso conferido à mão em referencia/trechos-conferidos.json; os outros ficam "a confirmar". Cada conferido
tem destino, dia (`em`), site (`onde`), os voos separados ("GRU-SAW 2027-01-26") e as parcelas vistas dos dois lados, para as duas
pessoas; o total é sempre a soma delas. Confirmado vale por um dia. Derrubado vale enquanto a coleta repetir os mesmos voos, até uma
conferência mais nova: o preço em cache volta igual e não pode ressuscitar o caso."""
import json
import subprocess
from datetime import date
from pathlib import Path

CONFERIDOS = Path(__file__).resolve().parent / "referencia" / "trechos-conferidos.json"
VALE = 1        # dias de uma conferência que confirmou
VELHO = 3       # dias da coleta: depois disso a tela some
NOMES = {
    "SAO": ("São Paulo", "Brasil"), "LIS": ("Lisboa", "Portugal"), "OPO": ("Porto", "Portugal"), "MAD": ("Madri", "Espanha"),
    "BCN": ("Barcelona", "Espanha"), "MIL": ("Milão", "Itália"), "ROM": ("Roma", "Itália"), "PAR": ("Paris", "França"),
    "LON": ("Londres", "Reino Unido"), "FRA": ("Frankfurt", "Alemanha"), "AMS": ("Amsterdã", "Holanda"), "BRU": ("Bruxelas", "Bélgica"),
    "ZRH": ("Zurique", "Suíça"), "VIE": ("Viena", "Áustria"), "DUB": ("Dublin", "Irlanda"), "PRG": ("Praga", "República Tcheca"),
    "BUD": ("Budapeste", "Hungria"), "CPH": ("Copenhague", "Dinamarca"), "ATH": ("Atenas", "Grécia"), "IST": ("Istambul", "Turquia"),
    "TLV": ("Tel Aviv", "Israel"), "CAI": ("Cairo", "Egito"), "RAK": ("Marrakech", "Marrocos"), "ADD": ("Adis Abeba", "Etiópia"),
    "JNB": ("Joanesburgo", "África do Sul"), "CPT": ("Cidade do Cabo", "África do Sul"), "DXB": ("Dubai", "Emirados Árabes"),
    "DOH": ("Doha", "Catar"), "DEL": ("Délhi", "Índia"), "BKK": ("Bangkok", "Tailândia"), "SIN": ("Singapura", "Singapura"),
    "DPS": ("Bali", "Indonésia"), "HKG": ("Hong Kong", "Hong Kong"), "SEL": ("Seul", "Coreia do Sul"), "TYO": ("Tóquio", "Japão"),
    "OSA": ("Osaka", "Japão"), "SYD": ("Sydney", "Austrália"), "MIA": ("Miami", "Estados Unidos"), "ORL": ("Orlando", "Estados Unidos"),
    "NYC": ("Nova York", "Estados Unidos"), "LAX": ("Los Angeles", "Estados Unidos"), "HNL": ("Honolulu", "Estados Unidos"),
    "CUN": ("Cancún", "México"), "PUJ": ("Punta Cana", "República Dominicana"), "CUR": ("Curaçao", "Curaçao"), "AUA": ("Aruba", "Aruba"),
    "PTY": ("Cidade do Panamá", "Panamá"), "SJO": ("San José", "Costa Rica"), "BOG": ("Bogotá", "Colômbia"),
    "CTG": ("Cartagena", "Colômbia"), "LIM": ("Lima", "Peru"), "CUZ": ("Cusco", "Peru"), "SCL": ("Santiago", "Chile"),
    "BUE": ("Buenos Aires", "Argentina"), "MDZ": ("Mendoza", "Argentina"), "BRC": ("Bariloche", "Argentina"), "MVD": ("Montevidéu", "Uruguai")}


def buscar(pasta):
    """No repositório privado, traz o resultado.json mais novo do branch de dados. Fora dele, ou sem rede, não faz nada:
    assim a rotina que só roda o publicar.py mantém a tela no ar sem passo extra."""
    destino = Path(pasta) / "trechos" / "resultado.json"
    raiz = Path(__file__).resolve().parent.parent
    if destino.exists() or not (raiz / ".git").exists():
        return
    try:
        git = ["git", "-C", str(raiz)]
        subprocess.run(git + ["fetch", "-q", "--depth", "1", "origin", "dados-trechos"], check=True, capture_output=True, timeout=120)
        dados = subprocess.run(git + ["show", "FETCH_HEAD:resultado.json"], check=True, capture_output=True, timeout=60).stdout
    except (OSError, subprocess.SubprocessError):
        print("Vale separar: não consegui buscar o branch dados-trechos")
        return
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_bytes(dados)


def assinatura(b):
    return " ".join(filter(None, (f"{b['aero_de']}-{b['aero_para']}", b["sai"][:10], b["volta"][:10])))


def _somado(x):
    """O lado de uma conferência, com o total fechando com as parcelas."""
    return x | {"total": x["passagens"] + x["malas"] + x["estadia"] + x["traslado"], "bilhetes": []}


def conferido(r, lista, hoje, p):
    """(estado, {em, onde, obs, sep, un}) da conferência mais nova destes voos, ou None. A folga é medida nos preços conferidos."""
    voos = [assinatura(b) for b in r["plano"]["bilhetes"]]
    destes = [c for c in lista if c["destino"] == r["destino"] and c["bilhetes"] == voos and date.fromisoformat(c["em"]) <= hoje]
    if not destes:
        return None
    c = max(destes, key=lambda c: c["em"])
    sep, un = _somado(c["separado"]), _somado(c["unico"])
    economia = un["total"] - sep["total"]
    folga = economia >= p["folga_reais"] * p["pessoas"] and economia >= p["folga"] * un["total"]
    if folga and (hoje - date.fromisoformat(c["em"])).days > VALE:
        return None
    return ("compensa" if folga else "nao_compensa"), {"em": c["em"], "onde": c["onde"], "obs": c.get("obs", ""), "sep": _lado(sep), "un": _lado(un)}


def _bilhete(b):
    """[de, para, preço por pessoa, ida, volta, aeroporto de saída, de chegada, a volta sai de, a volta chega em, achado,
    leva mala de mão, chega, a volta chega, minutos, aeroportos do caminho, minutos da volta, aeroportos da volta]"""
    return [b["de"], b["para"], round(b["preco"]), b["sai"], b["volta"], b["aero_de"], b["aero_para"],
            b["aero_volta_de"], b["aero_volta_para"], b["achado"], int(b["mala_de_mao"]), b["pousa"], b["pousa_volta"],
            b.get("duracao", 0), b.get("via", ""), b.get("duracao_volta", 0), b.get("via_volta", "")]


def _lado(x):
    dias = (date.fromisoformat(x["chega"][:10]) - date.fromisoformat(x["sai"][:10])).days
    return {"t": x["total"], "p": x["passagens"], "m": x["malas"], "e": x["estadia"], "a": x["traslado"], "i": x["sai"][:10], "f": x["chega"][:10],
            "dias": dias, "n": x["noites"], "par": [y[:3] for y in x["paradas"]], "b": [_bilhete(b) for b in x["bilhetes"]]}


def montar(pasta, hoje=None, conferidos=None):
    arquivo = Path(pasta) / "trechos" / "resultado.json"
    if not arquivo.exists():
        return None
    r = json.loads(arquivo.read_text(encoding="utf-8"))
    hoje = hoje or date.fromisoformat(r["em"][:10])
    if (hoje - date.fromisoformat(r["em"][:10])).days > VELHO:
        return None
    if conferidos is None:
        conferidos = json.loads(CONFERIDOS.read_text(encoding="utf-8")) if CONFERIDOS.exists() else []
    p, casos, usadas = r["premissas"], {}, set()
    for x in r["destinos"]:
        caso = {"s": x["estado"], "n": x["perto"], "am": x["amostra"]}
        if x["plano"]:
            caso |= {"sep": _lado(x["plano"]), "un": _lado(x["referencia"])}
            if x["regua"]:
                caso["rg"] = 1
            c = conferido(x, conferidos, hoje, p)
            if x["estado"] == "compensa" or c and c[0] == "nao_compensa":  # a conferência só confirma ou derruba, nunca promove
                caso |= {"s": c[0], "cf": c[1]} if c else {"s": "confirmar"}
            if x["unico"] and assinatura(x["unico"]["bilhetes"][0]) != assinatura(x["referencia"]["bilhetes"][0]):  # o mais barato em outra data
                caso["men"] = _lado(x["unico"])
        else:
            caso["pq"] = "amostra" if x["amostra"] < p["amostra"] else "sem_hoje" if "preço típico" in x["motivo"] else "datas"
        if x["duas_cidades"]:
            caso["dc"] = {"sep": _lado(x["duas_cidades"]["plano"]), "un": _lado(x["duas_cidades"]["referencia"])}
        casos[x["destino"]] = caso
        usadas |= {x["destino"]} | {c for lado in (caso.get("sep"), caso.get("dc", {}).get("sep"), caso.get("cf", {}).get("sep")) if lado for c, *_ in lado["par"]}
    return {"em": r["em"], "pr": p, "nm": {c: NOMES[c] for c in sorted(usadas | {r["origem"]})}, "d": casos}
