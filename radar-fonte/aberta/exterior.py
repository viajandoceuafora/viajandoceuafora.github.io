"""Exterior, saindo de São Paulo: o menor preço que alguém encontrou, sem dizer se é barato.

Falta histórico para uma régua: por isso só guardamos o que foi visto, a mediana das datas e o menor preço de cada dia de
achado, que um dia vira régua. Grava <pasta>/exterior/SAO.json. Uma opção é [preço, ida, volta, conexões, companhia, sai de,
dia do achado]."""
import json
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
from statistics import median

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from nucleo import rede  # noqa: E402
from nucleo.arquivo import escrever  # noqa: E402
from nucleo.coletor import POR_PAGINA, perguntar  # noqa: E402
from nucleo.descoberta import proximos_meses  # noqa: E402
from nucleo.modelos import achado_em, contar_noites  # noqa: E402

DESTINOS = "SCL BUE MVD LIM CUZ CUN PUJ LIS MAD PAR ROM ORL".split()
SAIDAS = {"GRU": "Guarulhos", "VCP": "Viracopos", "CGH": "Congonhas"}
MESES, NOITES, IDADE, PISO = 10, (3, 35), 7, 500
MINIMO = 5        # datas diferentes: menos que isso não vai para o site
NO_SITE = 14
VALE = 1          # dias: preço mais velho entra na mediana, mas não aparece


def linha(i, hoje):
    if not isinstance(i, dict) or i.get("trip_class") not in (None, 0) or i.get("origin_airport") not in SAIDAS:
        return None
    preco, ida, volta = i.get("price"), str(i.get("departure_at") or "")[:16], str(i.get("return_at") or "")[:16]
    achado, noites = achado_em("https://x" + str(i.get("link") or "")), contar_noites(ida, volta)
    if (isinstance(preco, bool) or not isinstance(preco, (int, float)) or preco < PISO or not achado
            or (hoje - achado).days > IDADE or noites is None or not NOITES[0] <= noites <= NOITES[1] or ida[:10] <= hoje.isoformat()):
        return None
    conexoes = [t for t in (i.get("transfers"), i.get("return_transfers")) if isinstance(t, int)]
    # "direto" (0) só com ida e volta informadas como zero; um trecho só, sem conexão, é "não sabemos"
    return [round(preco), ida, volta, max(conexoes) if len(conexoes) == 2 or any(conexoes) else None, str(i.get("airline") or ""), i["origin_airport"], achado.isoformat()]


def coletar(pasta, token, agora, baixar, dormir, dizer):
    hoje, arquivo = agora.date(), Path(pasta) / "exterior" / "SAO.json"
    antes = json.loads(arquivo.read_text(encoding="utf-8"))["d"] if arquivo.exists() else {}

    def responder(p):
        destino, mes = p
        try:
            return perguntar({"origin": "SAO", "destination": destino, "one_way": "false", "direct": "false", "sorting": "price",
                              "currency": "brl", "market": "br", "limit": POR_PAGINA, "page": 1} | ({"departure_at": mes} if mes else {}),
                             token, baixar, dormir)
        except rede.ErroRede as erro:
            return erro
    perguntas = [(d, m) for d in DESTINOS for m in ("", *proximos_meses(hoje, MESES))]
    with ThreadPoolExecutor(6) as fila:
        respostas = list(fila.map(responder, perguntas))
    falhas = sum(isinstance(r, Exception) for r in respostas)
    if falhas > len(perguntas) / 4:
        dizer(f"::warning::Exterior: {falhas} falhas; fiquei com os dados anteriores.")
        return False
    novo = {}
    for d in DESTINOS:
        vistas = {}
        for (destino, _), r in zip(perguntas, respostas):
            if destino == d and not isinstance(r, Exception):
                for v in filter(None, (linha(i, hoje) for i in r)):
                    chave = (v[1][:10], v[2][:10])
                    if chave not in vistas or v[0] < vistas[chave][0]:
                        vistas[chave] = v
        dias = dict(antes.get(d, {}).get("h", {}))
        for v in vistas.values():
            dias[v[6]] = min(v[0], dias.get(v[6], v[0]))
        novo[d] = {"op": sorted(vistas.values()), "h": dict(sorted(dias.items())[-200:])}
    escrever(arquivo, json.dumps({"em": agora.isoformat(timespec="minutes"), "d": novo}, separators=(",", ":")) + "\n")
    dizer("Exterior: " + ", ".join(f"{d} {len(x['op'])}" for d, x in novo.items()))
    return True


def montar(pasta):
    """O que o site lê; None se ainda não houver coleta."""
    arquivo = Path(pasta) / "exterior" / "SAO.json"
    if not arquivo.exists():
        return None
    dados = json.loads(arquivo.read_text(encoding="utf-8"))
    hoje, d = date.fromisoformat(dados["em"][:10]), {}
    for destino, x in dados["d"].items():
        todas = [v for v in x["op"] if v[1][:10] > hoje.isoformat()]
        op = [v for v in todas if (hoje - date.fromisoformat(v[6])).days <= VALE]
        if len(todas) < MINIMO or not op:
            continue
        meses = {}
        for v in op:
            meses.setdefault(v[1][:7], v)  # já vêm do menor para o maior
        # vão as mais baratas e a melhor de cada mês: a barra do mês precisa abrir uma data
        vao = op[:NO_SITE] + [v for v in meses.values() if v not in op[:NO_SITE]]
        d[destino] = {"op": sorted(vao), "md": round(median(v[0] for v in todas)), "n": len(todas), "mm": [(m, v[0]) for m, v in sorted(meses.items())]}
    return {"em": dados["em"], "d": d}
