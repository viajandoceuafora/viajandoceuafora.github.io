"""Histórico em arquivos de texto, para guardar no branch `dados`. O SQLite é remontado a partir deles."""
import csv
import io
import os
from collections import defaultdict
from datetime import date, timedelta
from pathlib import Path

from nucleo.modelos import SUMIU, achado_em, dia_do_preco

SUBPASTA = "historico"
NULO = r"\N"  # distingue "sem valor" de texto vazio
TABELAS = ("precos", "avisos", "avisos_milhas", "noticias", "descobertas", "fins_de_semana")
PERIODO = {"precos": 7, "descobertas": 7, "fins_de_semana": 7}  # letras da data que dão nome ao arquivo: AAAA-MM
DIAS_COMPLETOS = 60  # depois disso, o preço automático vira um por dia de achado: o menor


def escrever(caminho, texto):
    """Troca o arquivo de uma vez só: uma queda no meio não deixa metade gravada."""
    caminho.parent.mkdir(parents=True, exist_ok=True)
    parcial = caminho.with_name(caminho.name + ".parcial")
    parcial.write_text(texto, encoding="utf-8", newline="")
    os.replace(parcial, caminho)


def _colunas(banco, tabela):
    """(nome, tipo, valor padrão)"""
    return [(linha[1], linha[2], linha[4]) for linha in banco.con.execute(f"PRAGMA table_info({tabela})")]


def _so_a_data(link):
    """O link antigo já não abre a mesma oferta, mas ainda diz em que dia o preço foi achado."""
    dia = achado_em(link)
    return f"?search_date={dia:%d%m%Y}" if dia else ""


def _enxugar(linhas, nomes, hoje):
    corte = (hoje - timedelta(days=DIAS_COMPLETOS)).isoformat()
    chave = [nomes.index(c) for c in ("origem", "destino", "ida", "volta", "noites_min", "noites_max")]
    preco, link, visto_em, manual = (nomes.index(c) for c in ("preco", "link", "visto_em", "manual"))
    ficam, menores = [], {}
    for linha in linhas:
        if linha[manual] or linha[visto_em][:10] >= corte:
            ficam.append(linha)
            continue
        serie = (*(linha[i] for i in chave), dia_do_preco(linha[link], date.fromisoformat(linha[visto_em][:10])))
        if serie not in menores or linha[preco] < menores[serie][preco]:
            menores[serie] = (*linha[:link], _so_a_data(linha[link]), *linha[link + 1:])
    return sorted(ficam + list(menores.values()), key=lambda linha: linha[visto_em])


def _enxugar_descobertas(linhas, nomes):
    """Mantém inteiro o último dia de varredura. Antes dele, encurta o link e guarda cada achado uma vez só.

    O achado repetido (mesmo destino, preço, datas e dia em que foi achado) não muda nenhuma conta: ver
    `_por_dia_do_achado`, no banco.py. A exceção é o menor do dia de cada destino, que fica: sem ele, outro mês, mais
    caro, passaria por melhor preço daquela leitura.
    """
    link, visto_em = nomes.index("link"), nomes.index("visto_em")
    categoria, ultimos = nomes.index("categoria"), {}  # por categoria: a ronda só olha o Brasil
    for linha in linhas:
        ultimos[linha[categoria]] = max(linha[visto_em][:10], ultimos.get(linha[categoria], ""))
    preco, trecho = nomes.index("preco"), slice(nomes.index("origem"), nomes.index("destino") + 1)
    suspeito, menores = nomes.index("suspeito"), {}
    for linha in (linha for linha in linhas if not linha[suspeito]):
        leitura = (*linha[trecho], linha[visto_em][:10])
        menores[leitura] = min(linha[preco], menores.get(leitura, linha[preco]))
    ficam, vistos = [], set()
    for linha in sorted(linhas, key=lambda linha: linha[visto_em]):
        if linha[visto_em][:10] < ultimos[linha[categoria]]:
            if linha[suspeito] == SUMIU:
                continue
            curto = _so_a_data(linha[link])
            linha = (*linha[:link], curto, *linha[link + 1:])
            achado = (*linha[:visto_em], None if curto else linha[visto_em])
            menor_do_dia = linha[preco] == menores.get((*linha[trecho], linha[visto_em][:10]))
            if linha in vistos or (achado in vistos and not menor_do_dia):
                continue
            vistos.add(linha)
            vistos.add(achado)
        ficam.append(linha)
    return ficam


def _apagar_sobras(pasta, gravados):
    """Tira os arquivos por período que esta gravação não usou: o conteúdo deles já está nos novos."""
    for tabela in PERIODO:
        for caminho in pasta.glob(f"{tabela}-*.csv"):
            if caminho.stem not in gravados:
                caminho.unlink()


def exportar(banco, pasta, enxugar_em=None):
    """Grava todas as tabelas em CSV. Com `enxugar_em` (a data de hoje), resume o que é antigo ou repetido."""
    gravados = set()
    for tabela in TABELAS:
        nomes = [nome for nome, *_ in _colunas(banco, tabela)]
        linhas = banco.con.execute(f"SELECT * FROM {tabela} ORDER BY rowid").fetchall()
        if tabela == "precos" and enxugar_em:
            linhas = _enxugar(linhas, nomes, enxugar_em)
        if tabela in ("descobertas", "fins_de_semana") and enxugar_em:
            linhas = _enxugar_descobertas(linhas, nomes)
        arquivos = defaultdict(list)
        for linha in linhas:
            letras = PERIODO.get(tabela)
            arquivos[f"{tabela}-{linha[nomes.index('visto_em')][:letras]}" if letras else tabela].append(linha)
        for nome, conteudo in arquivos.items():
            saida = io.StringIO()
            escritor = csv.writer(saida, lineterminator="\n")
            escritor.writerow(nomes)
            escritor.writerows([NULO if v is None else v for v in linha] for linha in conteudo)
            escrever(Path(pasta) / SUBPASTA / f"{nome}.csv", saida.getvalue())
            gravados.add(nome)
    if enxugar_em:
        _apagar_sobras(Path(pasta) / SUBPASTA, gravados)


def _converter(valor, tipo):
    if valor == NULO:
        return None
    return {"INTEGER": int, "REAL": float}.get(tipo, str)(valor)


def _ler(caminho, colunas):
    with caminho.open(encoding="utf-8", newline="") as arquivo:
        linhas = list(csv.reader(arquivo, strict=True))
    lidas = len(linhas[0]) if linhas else 0
    novas = colunas[lidas:]  # arquivo gravado antes de a coluna existir: vale o padrão dela
    if not lidas or linhas[0] != [nome for nome, *_ in colunas[:lidas]] or any(p is None for *_, p in novas):
        raise ValueError("cabeçalho diferente do esperado")
    tipos = [tipo for _, tipo, _ in colunas[:lidas]]
    padroes = tuple(_converter(padrao, tipo) for _, tipo, padrao in novas)
    convertidas = [tuple(_converter(v, t) for v, t in zip(linha, tipos, strict=True)) + padroes for linha in linhas[1:]]
    if "visto_em" in linhas[0]:
        for linha in convertidas:
            date.fromisoformat(linha[linhas[0].index("visto_em")][:10])
    return convertidas


def importar(banco, pasta):
    """Junta os CSVs ao banco, sem repetir linhas que já estão nele. Se algum estiver estragado, não grava nada."""
    novas = []
    for tabela in TABELAS:
        colunas = _colunas(banco, tabela)
        vistas = set(banco.con.execute(f"SELECT * FROM {tabela}"))
        for caminho in sorted((Path(pasta) / SUBPASTA).glob(f"{tabela}*.csv")):
            if caminho.stem != tabela and not caminho.stem.startswith(f"{tabela}-"):
                continue  # avisos_milhas.csv não é avisos.csv
            try:
                lidas = _ler(caminho, colunas)
            except (ValueError, TypeError, csv.Error) as erro:
                raise ValueError(f"o arquivo {caminho.name} do histórico está estragado ({erro}); "
                                 "nada foi alterado") from None
            for linha in lidas:
                if linha not in vistas:
                    vistas.add(linha)
                    novas.append((tabela, linha))
    with banco.con:
        for tabela, linha in novas:
            banco.con.execute(f"INSERT INTO {tabela} VALUES ({','.join('?' * len(linha))})", linha)
