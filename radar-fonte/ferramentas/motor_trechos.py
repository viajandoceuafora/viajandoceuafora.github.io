"""Roda o motor de nucleo/trechos.py com preços de verdade: bilhete único ou passagens separadas, saindo de São Paulo.

Primeiro pergunta os preços entre São Paulo e todas as cidades; com eles, escolhe por destino as cidades do meio que ainda podem
vencer e gasta o resto das chamadas nelas: Tóquio com todas, depois uma por destino de cada vez, e no fim os destinos em que a
fonte tem poucos bilhetes únicos, que não podem ter veredito. Não grava no radar nem manda nada.
Uso: python ferramentas/motor_trechos.py <arquivo.json> [--rever] [--historico <pasta>]
  <arquivo.json>  onde guardar os bilhetes desta coleta; com --rever, decide de novo com os que já estão nele, sem chamada nenhuma
  --historico     pasta do branch dados-trechos: usa os preços já vistos como régua e grava neles o que esta coleta trouxe de novo
                  (nucleo/historico_trechos.py) e, em resultado.json, o que o site mostra
Os custos de estadia, mala e traslado vêm de premissas-trechos.json, na raiz."""
import argparse
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, replace
from datetime import date, datetime
from pathlib import Path
from statistics import median

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from nucleo import historico_trechos, rede  # noqa: E402
from nucleo.arquivo import escrever  # noqa: E402
from nucleo.coletor import perguntar  # noqa: E402
from nucleo.modelos import FUSO  # noqa: E402
from nucleo.trechos import Bilhete, Premissas, Vistos, datas, decidir, guardados, ler_bilhete, ordenar_meios, unicos  # noqa: E402

O = "SAO"
PREMISSAS = Path(__file__).resolve().parent.parent / "premissas-trechos.json"
CHAMADAS = 700  # o mesmo teto da sonda
# Posição aproximada: só serve para descartar cidade do meio fora do caminho e ordenar as perguntas.
ONDE = {"SAO": (-23.4, -46.5), "LIS": (38.8, -9.1), "OPO": (41.2, -8.7), "MAD": (40.5, -3.6), "BCN": (41.3, 2.1), "MIL": (45.6, 8.7),
        "ROM": (41.8, 12.3), "PAR": (49, 2.5), "LON": (51.5, -.5), "FRA": (50, 8.6), "AMS": (52.3, 4.8), "BRU": (50.9, 4.5),
        "ZRH": (47.5, 8.5), "VIE": (48.1, 16.6), "DUB": (53.4, -6.3), "PRG": (50.1, 14.3), "BUD": (47.4, 19.3), "CPH": (55.6, 12.6),
        "ATH": (37.9, 23.9), "IST": (41.3, 28.7), "TLV": (32, 34.9), "CAI": (30.1, 31.4), "RAK": (31.6, -8), "ADD": (9, 38.8),
        "JNB": (-26.1, 28.2), "CPT": (-34, 18.6), "DXB": (25.3, 55.4), "DOH": (25.3, 51.6), "DEL": (28.6, 77.1), "BKK": (13.7, 100.7),
        "SIN": (1.4, 104), "DPS": (-8.7, 115.2), "HKG": (22.3, 113.9), "SEL": (37.5, 126.5), "TYO": (35.6, 140), "OSA": (34.4, 135.2),
        "SYD": (-33.9, 151.2), "MIA": (25.8, -80.3), "ORL": (28.4, -81.3), "NYC": (40.6, -73.8), "LAX": (33.9, -118.4),
        "HNL": (21.3, -157.9), "CUN": (21, -86.9), "PUJ": (18.6, -68.4), "CUR": (12.2, -69), "AUA": (12.5, -70), "PTY": (9.1, -79.4),
        "SJO": (10, -84.2), "BOG": (4.7, -74.1), "CTG": (10.4, -75.5), "LIM": (-12, -77.1), "CUZ": (-13.5, -71.9), "SCL": (-33.4, -70.8),
        "BUE": (-34.8, -58.5), "MDZ": (-32.8, -68.8), "BRC": (-41.2, -71.2), "MVD": (-34.8, -56)}
# cidade do meio -> mercado em que se pergunta o trecho dela, onde há mais buscas dessa rota
MEIOS = {"LIS": "pt", "MAD": "es", "BCN": "es", "MIL": "it", "ROM": "it", "PAR": "fr", "LON": "gb", "FRA": "de", "AMS": "nl", "IST": "tr",
         "DXB": "ae", "DOH": "qa", "ADD": "et", "JNB": "za", "MIA": "us", "NYC": "us", "LAX": "us", "SCL": "cl", "BUE": "ar", "LIM": "pe",
         "BOG": "co", "PTY": "pa", "SEL": "kr", "BKK": "th", "HKG": "hk", "SIN": "sg"}
PRIORIDADE = ("TYO",)  # testa todas as cidades do meio que ainda podem vencer
DESTINOS = [*PRIORIDADE, *(c for c in ONDE if c not in (O, *PRIORIDADE))]


def ler_premissas(caminho=PREMISSAS):
    """(Premissas, dados do arquivo). Nome errado ou valor que não é número para tudo: conta errada é pior que conta nenhuma."""
    dados = json.loads(Path(caminho).read_text(encoding="utf-8"))
    valores, cidades, malas = (dados.get(k, {}) for k in ("valores", "cidades", "malas"))
    pode = {"quarto", "comida", "transporte", "aeroporto", "mala_mao", "mala_despachada", "traslado"}
    da_cidade = {c: {k: v for k, v in x.items() if k in ("quarto", "comida", "transporte", "aeroporto")} for c, x in cidades.items()}
    todos = [*valores.values(), *malas.values(), *(v for x in da_cidade.values() for v in x.values())]
    if set(valores) - pode or set(cidades) - set(ONDE) or any(isinstance(v, bool) or not isinstance(v, (int, float)) or v < 0 for v in todos):
        raise ValueError("premissas-trechos.json tem nome ou valor que o motor não conhece")
    return Premissas(**valores, cidades=da_cidade, malas=malas), dados


def coletar(token, baixar, dormir, hoje, p, dizer, historico=()):
    """(bilhetes, {destino: [cidades do meio testadas]}, {destino: [as que ficaram sem testar]}, erros)"""
    feitas, erros = {}, []

    def buscar(q):
        de, para, so_ida, mercado = q
        try:
            itens = perguntar({"origin": de, "destination": para, "one_way": "true" if so_ida else "false", "direct": "false",
                               "sorting": "price", "currency": "brl", "market": mercado, "limit": 1000, "page": 1}, token, baixar, dormir)
        except rede.ErroRede as erro:
            return erro
        lidos = [ler_bilhete(i, de, para, so_ida) for i in itens]
        return [b for b in lidos if b], len(itens)

    def lote(perguntas):
        novas = [q for q in dict.fromkeys(perguntas) if q not in feitas]
        with ThreadPoolExecutor(6) as fila:
            for q, r in zip(novas, fila.map(buscar, novas)):
                if isinstance(r, Exception):
                    erros.append(f"{q}: {r}")
                feitas[q] = ([], 0) if isinstance(r, Exception) else r

    def todos():
        return [b for bs, _ in feitas.values() for b in bs]
    cidades = list(dict.fromkeys([*DESTINOS, *MEIOS]))
    lote([q for c in cidades for q in ((O, c, False, "br"), (O, c, True, "br"), (c, O, True, "br"))])
    primeira, filas = todos(), {}
    for d in DESTINOS:
        precos = [b.preco for b in feitas[O, d, False, "br"][0]]
        filas[d] = ordenar_meios(O, d, list(MEIOS), ONDE, primeira, p, median(precos) if precos else None)
    testadas = {d: [] for d in DESTINOS}
    vistos = Vistos(primeira, hoje, p.idade_referencia, com_pouso=False)
    com_amostra = []
    for d in DESTINOS:
        ref = unicos(O, d, vistos, p)
        if datas(ref + guardados(O, d, ref, historico, hoje, p)) >= p.amostra:
            com_amostra.append(d)
    ordem = [(d, h) for d in PRIORIDADE for h in filas[d]]
    for grupo in (com_amostra, [d for d in DESTINOS if d not in com_amostra]):
        ordem += [(d, filas[d][vez]) for vez in range(len(MEIOS)) for d in grupo if d not in PRIORIDADE and vez < len(filas[d])]
    while ordem:
        leva, ordem = ordem[:10], ordem[10:]
        perguntas = [q for d, h in leva for q in ((h, d, True, MEIOS[h]), (d, h, True, MEIOS[h]), (h, d, False, MEIOS[h]))]
        if baixar.feitas + len(perguntas) > CHAMADAS - 10:  # sobra para repetições
            break
        lote(perguntas)
        for d, h in leva:
            testadas[d].append(h)
    faltaram = {d: [h for h in filas[d] if h not in testadas[d]] for d in DESTINOS}
    brutos = sum(n for _, n in feitas.values())
    dizer(f"chamadas {baixar.feitas}, itens da fonte {brutos}, aproveitados {len(todos())}, sem hora de pouso "
          f"{sum(not b.pousa for b in todos())}, erros {len(erros)} {erros[:2]}")
    return todos(), testadas, faltaram, erros


def links(b):
    """Busca pronta do trecho, no formato conferido em docs/afiliacao-e-links.md. Usa o aeroporto do preço."""
    ida, volta = b.sai[:10], b.volta[:10]
    a, v = ida[2:].replace("-", ""), volta[2:].replace("-", "")
    return {"skyscanner": f"https://www.skyscanner.com.br/transporte/passagens-aereas/{b.aero_de.lower()}/{b.aero_para.lower()}/{a}/"
                          + (f"{v}/" if v else "") + f"?adultsv2=1&cabinclass=economy&rtn={int(bool(v))}&currency=BRL&locale=pt-BR&market=BR",
            "booking": f"https://flights.booking.com/flights/{b.aero_de}.AIRPORT-{b.aero_para}.AIRPORT/?type={'ROUNDTRIP' if v else 'ONEWAY'}"
                       f"&adults=1&cabinClass=ECONOMY&children=&from={b.aero_de}.AIRPORT&to={b.aero_para}.AIRPORT&depart={ida}"
                       + (f"&return={volta}" if v else "") + "&sort=CHEAPEST&locale=pt-br&lang=pt-br&selected_currency=BRL"}


def contar(x, vistos):
    if x is None:
        return None
    return {"jeito": x.jeito, "total": round(x.total), "passagens": round(x.passagens), "malas": round(x.malas), "estadia": round(x.estadia),
            "traslado": round(x.traslado), "noites": x.noites, "paradas": x.paradas, "sai": x.sai, "chega": x.chega,
            "bilhetes": [b._asdict() | {"mala_de_mao": b.tem_mala_de_mao, "links": links(b), "datas_vistas": len({
                (o.sai[:10], o.volta[:10]) for o in (vistos.idavolta if b.volta else vistos.ida)[b.de, b.para]})} for b in x.bilhetes]}


def resumo(x):
    if x is None:
        return "-"
    por = " por " + ", ".join(f"{y.cidade} {y.noites}n{' ' + y.troca if y.troca else ''}" for y in x.paradas) if x.paradas else ""
    return f"{x.jeito} {round(x.total)}{por}, {x.sai[:10]} a {x.chega[:10]}, {x.noites}n no destino"


def para_o_site(rs, g, p, fonte):
    """O que aberta/trechos.py lê: sem link, com a conta inteira e as premissas usadas."""
    def limpo(x):
        if x is None:
            return None
        c = contar(x, Vistos((), date.min, 0))
        for b in c["bilhetes"]:
            b["mala_de_mao"] = p.malas.get(b["companhia"], 0 if b["mala_de_mao"] else 1) == 0
            del b["links"], b["datas_vistas"]
        return c
    return {"em": g["em"], "origem": O, "premissas": {k: v for k, v in asdict(p).items() if k not in ("cidades", "malas")}
            | {"pesquisadas": sorted(c for c, x in fonte.get("cidades", {}).items() if x.get("confirmado", True)), "em": fonte.get("em", "")},
            "destinos": [{k: r[k] for k in ("destino", "estado", "motivo", "firme", "regua", "perto", "amostra", "guardadas")}
                         | {k: limpo(r[k]) for k in ("plano", "referencia", "unico")}
                         | {"duas_cidades": r["duas_cidades"] and {k: limpo(r["duas_cidades"][k]) for k in ("plano", "referencia")}} for r in rs]}


def main(arquivo, rever=False, historico=None):
    arquivo, (p, fonte) = Path(arquivo), ler_premissas()
    if rever:
        g = json.loads(arquivo.read_text(encoding="utf-8"))
        bilhetes = [Bilhete(*b) for b in g["bilhetes"]]
        velhos = historico_trechos.ler(historico, date.fromisoformat(g["em"][:10]), p.idade_regua) if historico else []
    else:
        token = os.environ.get("TRAVELPAYOUTS_TOKEN", "").strip()
        if not token:
            print("::error::falta o segredo TRAVELPAYOUTS_TOKEN")
            return 1
        agora = datetime.now(FUSO)
        velhos = historico_trechos.ler(historico, agora.date(), p.idade_regua) if historico else []
        baixar = rede.Teto(rede.Ritmo(rede.baixar, time.sleep, prazo=600), CHAMADAS)
        bilhetes, testadas, faltaram, erros = coletar(token, baixar, time.sleep, agora.date(), p, print, velhos)
        g = {"em": agora.isoformat(timespec="minutes"), "chamadas": baixar.feitas, "bilhetes": bilhetes, "testadas": testadas, "faltaram": faltaram}
        escrever(arquivo, json.dumps(g, separators=(",", ":")) + "\n")
        if len(erros) > baixar.feitas / 4:
            print("::error::a fonte falhou em mais de um quarto das perguntas; sem veredito")
            return 1
    hoje = date.fromisoformat(g["em"][:10])
    vistos = Vistos(bilhetes, hoje, p.idade_referencia)
    print("premissas", asdict(p), "fonte:", fonte.get("fonte"), "| uma noite na parada, do grupo:", p.custo_parada(1))
    for nome, q in (("mala de mão", p), ("com mala despachada", replace(p, despachar=True))):
        rs = [decidir(O, d, g["testadas"][d], bilhetes, hoje, q, velhos) for d in DESTINOS]
        print(f"=== {nome}: " + ", ".join(f"{e} {sum(r['estado'] == e for r in rs)}" for e in ("compensa", "nao_compensa", "sem_dados"))
              + f", duas cidades {sum(bool(r['duas_cidades']) for r in rs)}")
        for r in sorted(rs, key=lambda r: (r["estado"], -(r["economia"] or 0))):
            d, c = r["destino"], r["duas_cidades"]
            print(f"{d} | {r['estado']}{' firme' if r['firme'] else ''} | {r['motivo']} | separado: {resumo(r['plano'])} | "
                  f"{'preço típico' if r['regua'] else 'único'}: {resumo(r['referencia'])} ({r['perto']} de {r['amostra']} datas, "
                  f"{r['guardadas']} do histórico) | testadas {len(g['testadas'][d])}, sem testar {len(g['faltaram'][d])}")
            if c:
                print(f"    duas cidades: {resumo(c['plano'])}; sem a estadia {round(c['economia'])} a menos que {resumo(c['referencia'])} "
                      f"({c['perto']} datas); a estadia custa {round(c['estadia'])}")
            if nome == "mala de mão":
                print("JSON", json.dumps({k: r[k] for k in ("destino", "estado", "firme", "regua", "motivo", "economia", "perto", "amostra", "guardadas")}
                                         | {k: contar(r[k], vistos) for k in ("unico", "plano", "referencia")}
                                         | {"testadas": len(g["testadas"][d]), "sem_testar": len(g["faltaram"][d])}
                                         | {"duas_cidades": c and {k: contar(v, vistos) if k in ("plano", "referencia") else v for k, v in c.items()}},
                                         ensure_ascii=False))
        if historico and nome == "mala de mão":
            escrever(Path(historico) / "resultado.json", json.dumps(para_o_site(rs, g, p, fonte), ensure_ascii=False, separators=(",", ":")) + "\n")
    if historico and not rever:
        print(f"histórico: {len(velhos)} preços guardados antes, {historico_trechos.guardar(historico, bilhetes, hoje)} novos hoje")
    return 0


if __name__ == "__main__":
    a = argparse.ArgumentParser()
    a.add_argument("arquivo")
    a.add_argument("--rever", action="store_true")
    a.add_argument("--historico")
    sys.exit(main(**vars(a.parse_args())))
