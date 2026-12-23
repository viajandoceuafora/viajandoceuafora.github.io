"""As promoções de verdade como prova real da régua.

referencia/promocoes.csv: preços de ida e volta publicados em posts de promoção (Melhores Destinos e Passageiro de
Primeira, jan/2024 a out/2026), cada linha com o endereço do post. De cada post vale o menor preço da rota, nos dois
sentidos. Férias, Corpus Christi e voo fretado ficam de fora: são outro preço. Com menos de POSTS posts, não diz nada.
FOLGA: a tarifa média de jan a out/2026 ficou 8% acima da de 2025 (ANAC), e a maioria das tabelas é de 2024 e 2025.
"""
import csv
import json
from collections import defaultdict
from functools import cache
from pathlib import Path
from statistics import median

from nucleo import alvo

POSTS, FOLGA = 2, 1.10
FORA = ("fretado", "ferias", "corpus christi")


@cache
def tabela():
    """{(origem, destino) em ordem alfabética: [menor, mediana, quantos posts]}."""
    resumo = Path(__file__).parent / "referencia" / "promocoes.json"  # na cópia pública só vai o resumo por rota
    if resumo.exists():
        return {tuple(k.split("-")): v for k, v in json.loads(resumo.read_text(encoding="utf-8")).items()}
    posts = defaultdict(dict)
    with open(Path(__file__).parent / "referencia" / "promocoes.csv", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if any(x in r["periodo_da_viagem"].lower() for x in FORA):
                continue
            rota, preco = tuple(sorted((r["origem"], r["destino"]))), round(float(r["preco_ida_volta"]))
            posts[rota][r["url"]] = min(preco, posts[rota].get(r["url"], preco))
    return {k: [min(p.values()), round(median(p.values())), len(p)] for k, p in posts.items() if len(p) >= POSTS}


def da_rota(origem, destino):
    return tabela().get(tuple(sorted((origem, destino))))


def conferir(regua, saida):
    """Põe em cada rota o que as promoções mostraram ("promo") e corrige a régua com isso:
    - o "barato até" não passa do preço de promoção, com folga: Rio a Recife não é barato por R$ 980 se sai por R$ 600;
    - rota sem régua ganha uma, só para o barato, e mais dura: o meio entre a melhor promoção e a
      mediana delas. O comum continua desconhecido."""
    for destino, r in regua.items():
        p = da_rota(saida, destino)
        if not p:
            continue
        teto = max(round(p[1] * FOLGA), alvo.em_reais("SAO" if saida == "VCP" else saida, destino) or 0)
        regua[destino] = r | {"promo": p, "barato": min(r["barato"], teto) if r["barato"] else (p[0] + p[1]) // 2}
    return regua
