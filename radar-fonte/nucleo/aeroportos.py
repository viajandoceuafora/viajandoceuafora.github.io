"""Aeroportos do Brasil com voo regular, de aeroportos.csv: código, cidade, UF e posição aproximada."""
import csv
from functools import cache
from math import asin, cos, radians, sin, sqrt
from pathlib import Path
from typing import NamedTuple

ARQUIVO = Path(__file__).resolve().parent.parent / "aeroportos.csv"


class Cidade(NamedTuple):
    codigo: str  # o da cidade, que junta os aeroportos dela: RIO, SAO, BHZ
    nome: str
    uf: str
    lat: float
    lon: float

    @property
    def rotulo(self):
        return f"{self.nome} ({self.uf})"


@cache
def cidades():
    """Código do aeroporto ou da cidade -> Cidade. Com mais de um aeroporto, a posição é a do primeiro."""
    tabela = {}
    with ARQUIVO.open(encoding="utf-8", newline="") as arquivo:
        for linha in csv.DictReader(arquivo):
            codigo = linha["cidade_codigo"]
            cidade = tabela.setdefault(codigo, Cidade(codigo, linha["cidade"], linha["uf"], float(linha["lat"]),
                                                      float(linha["lon"])))
            tabela[linha["aeroporto"]] = cidade
    return tabela


def cidade_de(*codigos):
    """A cidade do primeiro código conhecido; None se nenhum for do Brasil."""
    return next((cidades()[c] for c in codigos if c in cidades()), None)


def distancia(origem, destino):
    """Quilômetros em linha reta entre duas cidades; None se faltar alguma na tabela."""
    a, b = cidade_de(origem), cidade_de(destino)
    if not (a and b):
        return None
    lat1, lon1, lat2, lon2 = map(radians, (a.lat, a.lon, b.lat, b.lon))
    corda = sin((lat2 - lat1) / 2) ** 2 + cos(lat1) * cos(lat2) * sin((lon2 - lon1) / 2) ** 2
    return 12742 * asin(sqrt(corda))
