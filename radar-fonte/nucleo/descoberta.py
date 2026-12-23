"""Modo descoberta: procura os menores preços para uma lista de destinos populares."""
import time

from nucleo import rede
from nucleo.coletor import (FALHAS_SEGUIDAS, Resumo, consultar, consultar_com_fim_de_semana,
                            motivo_da_falha)
from nucleo.modelos import NOITES_DA_DESCOBERTA, Rota
from nucleo.rede import ErroRede, LimiteAtingido, Teto


def proximos_meses(hoje, quantos):
    """Meses AAAA-MM a partir do mês que vem."""
    base = hoje.year * 12 + hoje.month
    return [f"{(base + i) // 12}-{(base + i) % 12 + 1:02d}" for i in range(quantos)]


def combinacoes(descoberta, hoje):
    """Pares (destino, mês), primeiro os do Brasil. O mês de partida muda a cada dia, para um corte não pegar sempre
    os mesmos."""
    meses = proximos_meses(hoje, descoberta.meses)
    giro = hoje.toordinal() % len(meses)
    pares = [(destino, mes) for mes in meses[giro:] + meses[:giro] for destino in descoberta.destinos
             if destino[0] == "nacional" or mes in meses[:descoberta.meses_fora]]
    if len(pares) <= descoberta.teto_chamadas:
        return sorted(pares, key=lambda par: par[0][0] != "nacional")
    inicio = hoje.toordinal() * descoberta.teto_chamadas % len(pares)
    pares = [(destino, mes) for mes in meses for destino in descoberta.destinos
             if destino[0] == "nacional" or mes in meses[:descoberta.meses_fora]]
    return pares[inicio:] + pares[:inicio]


TETO_COM_MILHAS = 60  # chamadas da rodada da tarde


def pares_com_milhas(descoberta, premios, hoje):
    """Pares (destino do Brasil, mês) em que há resgate com data: os que podem virar oportunidade durante o dia."""
    com_milhas = {(p.destino, p.partida[:7]) for p in premios if p.partida}
    return [(destino, mes) for destino, mes in combinacoes(descoberta, hoje)
            if destino[0] == "nacional" and (destino[1], mes) in com_milhas]


def varrer(descoberta, token, agora, dizer, baixar=rede.baixar, dormir=time.sleep, pares=None, resumo=None, fins=None):
    """Devolve trios (categoria, nome, oferta): o menor preço de cada destino em cada mês de ida.

    Com `pares`, olha só esses, com o teto da tarde. `resumo` recebe a contagem, para saber se tudo falhou, e `fins`,
    os trios dos fins de semana no Brasil, tirados das mesmas respostas.
    """
    baixar = Teto(baixar, descoberta.teto_chamadas if pares is None else TETO_COM_MILHAS)
    pares = combinacoes(descoberta, agora.date()) if pares is None else pares
    resumo, fins = Resumo() if resumo is None else resumo, [] if fins is None else fins
    achados, seguidas = [], 0
    for feitas, ((categoria, codigo, nome), mes) in enumerate(pares):
        rota, fim_de_semana = Rota(descoberta.origem, codigo, mes, mes), None
        try:
            if categoria == "nacional":
                oferta, fim_de_semana = consultar_com_fim_de_semana(rota, token, agora, baixar, dormir,
                                                                    NOITES_DA_DESCOBERTA)
            else:
                oferta = consultar(rota, token, agora, baixar, dormir, noites=NOITES_DA_DESCOBERTA, curta=True)
        except LimiteAtingido as erro:
            dizer(f"Descoberta: {len(pares) - feitas} buscas ficaram para a próxima vez: {erro}.")
            if resumo.vazio:
                resumo.falhas, resumo.motivo = 1, str(erro)
            break
        except ErroRede as erro:
            resumo.falhas, seguidas, resumo.motivo = resumo.falhas + 1, seguidas + 1, motivo_da_falha(erro)
            if erro.codigo in (401, 403) or seguidas == FALHAS_SEGUIDAS:
                dizer(f"Descoberta: parei, {erro}")
                break
            continue
        seguidas = 0
        if oferta or fim_de_semana:
            resumo.ok += 1
        else:
            resumo.vazias += 1
        if oferta:
            achados.append((categoria, nome, oferta))
        if fim_de_semana:
            fins.append((categoria, nome, fim_de_semana))
    dizer(f"Descoberta: {len(achados)} de {len(pares)} combinações de destino e mês com preço, {len(fins)} com fim de "
          f"semana, {resumo.falhas} falhas, {baixar.feitas} chamadas.")
    return achados
