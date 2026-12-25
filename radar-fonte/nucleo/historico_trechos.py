"""Preços de trechos já vistos, um arquivo por dia de coleta: <pasta>/vistos/AAAA-MM-DD.csv.

Cada arquivo traz só o que aquele dia trouxe de novo e nunca é reescrito depois, para o branch de dados crescer pouco. É régua:
diz quanto uma rota costuma custar. Nenhum preço daqui pode ser mostrado como oferta."""
import csv
import io
from datetime import date, timedelta
from pathlib import Path

from nucleo.arquivo import escrever
from nucleo.trechos import Bilhete

COLUNAS = "de para preco sai pousa volta pousa_volta achado companhia".split()
GUARDAR = 180  # dias; depois disso o arquivo sai da pasta


def _chave(b):
    return b.de, b.para, b.sai[:10], b.volta[:10]


def _arquivos(pasta):
    r = {}
    for caminho in sorted((Path(pasta) / "vistos").glob("*.csv")):
        r[date.fromisoformat(caminho.stem)] = caminho
    return r


def _abrir(caminho):
    with caminho.open(encoding="utf-8", newline="") as arquivo:
        linhas = list(csv.reader(arquivo, strict=True))
    if not linhas or linhas[0] != COLUNAS:
        raise ValueError(f"o arquivo {caminho.name} do histórico está estragado")
    r = []
    for linha in linhas[1:]:
        v = dict(zip(COLUNAS, linha, strict=True))
        r.append(Bilhete(v["de"], v["para"], float(v["preco"]), v["sai"], v["pousa"], v["volta"], v["pousa_volta"], v["achado"],
                         None, v["companhia"], v["de"], v["para"]))
    return r


def ler(pasta, hoje, dias):
    """Os bilhetes das coletas dos últimos `dias`."""
    return [b for dia, caminho in _arquivos(pasta).items() if 0 <= (hoje - dia).days <= dias for b in _abrir(caminho)]


def guardar(pasta, bilhetes, hoje):
    """Grava o que há de novo e devolve quantos. Novo é o mais barato de cada rota e par de datas que ainda não estava, com o
    mesmo preço e dia de achado, nas coletas recentes (a fonte repete o mesmo achado por uma semana)."""
    antes = {(*_chave(b), round(b.preco), b.achado) for b in ler(pasta, hoje, 10)}
    menores = {}
    for b in bilhetes:
        k = (*_chave(b), b.achado)
        if k not in menores or b.preco < menores[k].preco:
            menores[k] = b
    novos = [b for k, b in menores.items() if (*_chave(b), round(b.preco), b.achado) not in antes]
    arquivos = _arquivos(pasta)
    if novos:
        hoje_mesmo = _abrir(arquivos[hoje]) if hoje in arquivos else []  # segunda coleta no mesmo dia: junta
        saida = io.StringIO()
        escritor = csv.writer(saida, lineterminator="\n")
        escritor.writerow(COLUNAS)
        escritor.writerows(sorted([b.de, b.para, round(b.preco), b.sai, b.pousa, b.volta, b.pousa_volta, b.achado, b.companhia]
                                  for b in hoje_mesmo + novos))
        escrever(Path(pasta) / "vistos" / f"{hoje.isoformat()}.csv", saida.getvalue())
    for dia, caminho in arquivos.items():
        if hoje - dia > timedelta(days=GUARDAR):
            caminho.unlink()
    return len(novos)
