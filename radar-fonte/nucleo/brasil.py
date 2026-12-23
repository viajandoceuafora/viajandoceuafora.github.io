"""Olha o Brasil inteiro de uma vez: todo destino que a fonte tiver, sem lista.

Só este arquivo sabe como a pergunta é feita. A fonte aceita destination=BR quando a origem é uma cidade.
"""
import re
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import timedelta
from threading import Lock

from nucleo import alvo, rede
from nucleo.aeroportos import cidade_de
from nucleo.coletor import CURTA, FALHAS_SEGUIDAS, POR_PAGINA, Resumo, _mais_barata, _serve, motivo_da_falha, perguntar
from nucleo.fim_de_semana import NOITES_FERIADO, pede_folga, serve
from nucleo.modelos import NOITES_DA_DESCOBERTA, Rota, achado_em, chegadas_do_link, trajeto_do_link, link_curto
from nucleo.rede import ErroRede, LimiteAtingido

PAIS = "BR"
TETO = 380         # chamadas por rodada, contando as repetições
TETO_DE_FINS = 340
PAGINAS_DO_MES = 3
AO_MESMO_TEMPO = 4
ANTECEDENCIA = 5   # dias: antes disso, o preço é de última hora e não representa o mês


@dataclass
class Varredura:
    """Trios (categoria, nome, oferta)."""
    meses: list = field(default_factory=list)     # o menor de cada destino em cada mês de ida
    fins: list = field(default_factory=list)      # o menor de cada destino em cada par de datas de fim de semana
    urgentes: list = field(default_factory=list)  # saída em poucos dias: não entram no histórico do mês
    datas: set = field(default_factory=set)       # pares (ida, volta) que a fonte respondeu
    resumo: Resumo = field(default_factory=Resumo)
    chamadas: int = 0


def pares_de_fim_de_semana(hoje, ultimo_mes):
    """Todos os pares (ida, volta) que cabem em um fim de semana, com feriado e emenda, até o fim de `ultimo_mes`."""
    pares, dia = [], hoje
    while f"{dia:%Y-%m}" <= ultimo_mes and len(pares) < TETO_DE_FINS:
        pares += [(ida, volta) for ida, volta in ((dia.isoformat(), (dia + timedelta(days=n)).isoformat())
                                                  for n in range(1, NOITES_FERIADO + 1)) if serve(ida, volta)]
        dia += timedelta(days=1)
    return pares[:TETO_DE_FINS]


def _absurdo(origem, destino, preco):
    """Mais de 12 vezes o alvo é erro da fonte (já veio Belo Horizonte a R$ 16 mil), não preço caro."""
    bom = alvo.em_reais(origem, destino)
    return bool(bom and isinstance(preco, (int, float)) and preco > 12 * bom)


def _paginas(origem, ida, volta, token, baixar, dormir):
    """Os itens de uma pergunta. Se a fonte cortar em 100, apesar do pedido, segue de 100 em 100."""
    filtros = {"origin": origem, "destination": PAIS, "one_way": "false", "direct": "false", "sorting": "price",
               "currency": "brl", "market": "br"} | ({"departure_at": ida, "return_at": volta} if ida else {})
    tudo, vistos, limite = [], set(), POR_PAGINA
    for pagina in range(1, PAGINAS_DO_MES + 1):
        brutos = [i for i in perguntar(filtros | {"limit": limite, "page": pagina}, token, baixar, dormir)
                  if isinstance(i, dict)]
        novos = [i for i in brutos if i.get("link") not in vistos]
        vistos |= {i.get("link") for i in novos}
        tudo += novos
        if pagina == 1 and len(brutos) == CURTA:
            limite = CURTA
        if len(brutos) < limite or not novos:
            break
    return tudo


def enxuta(oferta):
    """O link inteiro abre um resultado antigo e pesa no histórico: ficam a busca e o dia do achado."""
    curto, dia = link_curto(oferta.link), achado_em(oferta.link)
    sai, chega, volta = trajeto_do_link(oferta.link)
    por = f"&por={sai}-{chega}-{volta}" if sai and volta else ""  # o nome da busca só diz SAO; quem viaja precisa do aeroporto
    pousos = chegadas_do_link(oferta.link)
    chega_as = "&chega=" + "-".join(re.sub(r"\D", "", p) for p in pousos) if all(pousos) else ""
    return replace(oferta, link=f"{curto}?search_date={dia:%d%m%Y}{por}{chega_as}") if curto and dia else oferta


def descobrir_brasil(origem, meses, token, agora, dizer, baixar=rede.baixar, dormir=time.sleep, nomes=None, completa=True):
    """Varre o Brasil a partir de uma cidade. `meses` são os AAAA-MM que interessam, em ordem; `nomes`, código -> nome.

    Completa: cada par de datas de fim de semana, tudo sem data e cada mês. Senão, só a pergunta sem data (1 chamada).
    """
    v, baixar, hoje = Varredura(), rede.Teto(baixar, TETO), agora.date()
    fins = pares_de_fim_de_semana(hoje, meses[-1]) if completa else []
    perguntas = [("", ""), *((mes, mes) for mes in meses if completa), *fins]
    trava, estado = Lock(), {"seguidas": 0, "parou": False}

    def responder(datas):
        if estado["parou"]:
            return None
        try:
            itens = _paginas(origem, *datas, token, baixar, dormir)
        except ErroRede as erro:
            with trava:
                v.resumo.falhas += 1
                v.resumo.motivo = motivo_da_falha(erro)
                estado["seguidas"] += 1
                if not estado["parou"] and (isinstance(erro, LimiteAtingido) or erro.codigo in (401, 403)
                                            or estado["seguidas"] >= FALHAS_SEGUIDAS):
                    estado["parou"] = True
                    dizer(f"Brasil: parei, {erro}")
            return None
        with trava:
            estado["seguidas"] = 0
        return itens

    with ThreadPoolExecutor(AO_MESMO_TEMPO) as fila:
        respostas = list(fila.map(responder, perguntas))

    por_mes, por_datas, desconhecidos = {}, {}, set()
    perto = (hoje + timedelta(days=ANTECEDENCIA)).isoformat()
    for datas, itens in zip(perguntas, respostas):
        if itens is None:
            continue
        v.resumo.ok, v.resumo.vazias = v.resumo.ok + bool(itens), v.resumo.vazias + (not itens)
        if datas in fins:
            v.datas.add(datas)
        for item in itens:
            cidade = cidade_de(item.get("destination_airport"), item.get("destination"))
            if cidade is None:
                desconhecidos.add(str(item.get("destination"))[:3])
                continue
            partida, retorno = str(item.get("departure_at") or ""), str(item.get("return_at") or "")
            rota = Rota(origem, cidade.codigo, partida[:7], retorno[:7])
            if (cidade == cidade_de(origem) or partida <= agora.isoformat() or partida[:7] > meses[-1]
                    or not _serve(item | {"destination": cidade.codigo}, rota, hoje, None)):
                continue
            if _absurdo(origem, cidade.codigo, item.get("price")):
                continue
            if serve(partida, retorno, *chegadas_do_link(item.get("link"))):
                por_datas.setdefault((cidade.codigo, partida[:10], retorno[:10], pede_folga(partida, retorno)), []).append((rota, item))
            if rota.ida == rota.volta and _serve(item | {"destination": cidade.codigo}, rota, hoje, NOITES_DA_DESCOBERTA):
                por_mes.setdefault((cidade.codigo, rota.ida, partida[:10] < perto), []).append((rota, item))

    def trios(grupos):
        for (codigo, *_), pares in sorted(grupos.items()):
            oferta = enxuta(_mais_barata([item for _, item in pares], pares[0][0], agora))
            yield "nacional", (nomes or {}).get(codigo) or cidade_de(codigo).rotulo, oferta

    v.fins = list(trios(por_datas))
    v.meses = list(trios({chave: g for chave, g in por_mes.items() if not chave[2]}))
    v.urgentes = list(trios({chave: g for chave, g in por_mes.items() if chave[2]}))
    v.chamadas = baixar.feitas
    if desconhecidos:
        dizer(f"::warning::Aeroportos fora do aeroportos.csv, pulados: {', '.join(sorted(desconhecidos))}")
    destinos = {o.rota.destino for _, _, o in (*v.meses, *v.fins)}
    dizer(f"Brasil a partir de {origem}: {len(destinos)} cidades, {len(v.meses)} menores do mês, {len(v.fins)} fins de "
          f"semana, {v.resumo.falhas} falhas, {v.chamadas} chamadas.")
    return v
