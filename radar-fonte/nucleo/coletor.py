"""Busca preços em dinheiro na API de dados da Travelpayouts/Aviasales."""
import json
import math
import re
import time
from dataclasses import dataclass, field
from urllib.parse import urlencode

from nucleo import rede
from nucleo.fim_de_semana import serve
from nucleo.modelos import VALIDADE_DO_ACHADO, Oferta, achado_em, chegadas_do_link, contar_noites
from nucleo.numeros import reais
from nucleo.rede import ErroRede

ENDERECO = "https://api.travelpayouts.com/aviasales/v3/prices_for_dates"
SITE = "https://www.aviasales.com"
TENTATIVAS = 3
TETO_VIAGENS = 150    # chamadas por rodada com as viagens, contando repetições, páginas e redondezas
POR_PAGINA = 1000     # máximo que a documentação aceita; com ele, um mês costuma caber em uma página
CURTA = 100           # para a descoberta: em ordem de preço, os primeiros 100 bastam
PAGINAS = 5           # por consulta
FALHAS_SEGUIDAS = 3  # depois disso, a fonte parece fora do ar e não adianta insistir


@dataclass
class Resumo:
    ok: int = 0
    vazias: int = 0
    falhas: int = 0
    motivo: str = ""  # a última falha, em português
    sem_resposta: set = field(default_factory=set)  # rotas que falharam: delas não se sabe se há preço

    @property
    def vazio(self):
        """Nada foi tentado: não há viagem para buscar."""
        return not (self.ok or self.vazias or self.falhas)

    @property
    def falhou(self):
        """Nenhuma busca funcionou. Voltar sem preço não é falha."""
        return bool(self.falhas) and not (self.ok or self.vazias)


def _em_reais(dados):
    return str(dados.get("currency") or "brl").lower() == "brl"


def _serve(item, rota, hoje, noites):
    if not isinstance(item, dict) or not _em_reais(item):
        return False
    preco = item.get("price")
    if isinstance(preco, bool) or not isinstance(preco, (int, float)) or not math.isfinite(preco) or preco <= 0:
        return False
    partida, retorno = str(item.get("departure_at") or ""), str(item.get("return_at") or "")
    if noites and not noites[0] <= (contar_noites(partida, retorno) or 0) <= noites[1]:
        return False
    achado = achado_em(_link(item.get("link")))
    if achado and (hoje - achado).days > VALIDADE_DO_ACHADO:
        return False
    return (rota.origem in (item.get("origin_airport"), item.get("origin"))
            and rota.destino in (item.get("destination_airport"), item.get("destination"))
            and rota.aceita_datas(partida, retorno)
            and item.get("trip_class") in (None, 0))  # 0 = econômica, quando a API informa


def _link(caminho):
    seguro = isinstance(caminho, str) and re.fullmatch(r"/(?!/)[^\s\\]*", caminho)
    return SITE + (caminho if seguro else "/")


def _baixar_com_repeticao(url, token, baixar, dormir):
    for tentativa in range(1, TENTATIVAS + 1):
        try:
            return baixar(url, {"X-Access-Token": token})
        except ErroRede as erro:
            if not erro.vale_repetir or tentativa == TENTATIVAS:
                raise
            dormir(2 ** tentativa)


def _pagina(rota, ida, volta, limite, pagina, token, baixar, dormir):
    filtros = {"origin": rota.origem, "destination": rota.destino, "departure_at": ida,
               "one_way": "false" if volta else "true", "direct": "false", "sorting": "price",
               "currency": "brl", "limit": limite, "page": pagina}
    if volta:
        filtros["return_at"] = volta
    return perguntar(filtros, token, baixar, dormir)


def perguntar(filtros, token, baixar, dormir):
    """Uma chamada à fonte. Devolve a lista de itens, já conferida a moeda."""
    corpo = _baixar_com_repeticao(f"{ENDERECO}?{urlencode(filtros)}", token, baixar, dormir)
    try:
        dados = json.loads(corpo)
    except ValueError:
        dados = None
    if not isinstance(dados, dict) or dados.get("success") is not True or not isinstance(dados.get("data"), list):
        raise ErroRede("a API respondeu algo que o radar não entende")
    if not _em_reais(dados):
        raise ErroRede("a API não respondeu em reais; preço ignorado")
    return dados["data"]


def _ler(rota, token, agora, baixar, dormir, noites, curta, por_pagina):
    """Lê as páginas necessárias. Devolve os itens que servem e tudo o que veio."""
    itens, tudo = [], []
    for ida, volta in rota.consultas(agora.date()):
        limite = por_pagina
        for pagina in range(1, PAGINAS + 1):
            brutos = _pagina(rota, ida, volta, limite, pagina, token, baixar, dormir)
            servem = [i for i in brutos if _serve(i, rota, agora.date(), noites)]
            itens += servem
            tudo += brutos
            if pagina == 1 and len(brutos) == CURTA:
                limite = CURTA  # se a fonte cortar em 100 apesar do pedido, segue de 100 em 100
            if len(brutos) < limite or (curta and servem):
                break
    return itens, tudo


def _mais_barata(itens, rota, agora):
    if not itens:
        return None
    melhor = min(itens, key=lambda i: i["price"])
    trechos = [melhor.get("transfers")] + ([melhor.get("return_transfers")] if rota.volta else [])
    escalas = max(trechos) if all(isinstance(t, int) for t in trechos) else None  # o pior trecho
    return Oferta(rota, melhor["price"], melhor["departure_at"], melhor["return_at"] if rota.volta else "",
                  str(melhor.get("airline") or ""), escalas,
                  _link(melhor.get("link")), agora)


def consultar(rota, token, agora, baixar=rede.baixar, dormir=time.sleep, noites=None, curta=False):
    """Devolve a oferta mais barata da rota, ou None se a API não tiver nenhuma que sirva.

    `noites` é um filtro a mais (mínimo, máximo) que não muda a identidade da rota. Com `curta`, para na primeira
    página que tiver algo: só vale entre cidades, em que a fonte garante a ordem de preço. Sem ela, lê o mês todo.
    """
    itens, _ = _ler(rota, token, agora, baixar, dormir, noites, curta, CURTA if curta else POR_PAGINA)
    return _mais_barata(itens, rota, agora)


def consultar_com_fim_de_semana(rota, token, agora, baixar, dormir, noites):
    """Da mesma resposta, a oferta mais barata do mês e a mais barata de fim de semana. Cada uma pode ser None.

    Pede a página grande: entre os 100 mais baratos do mês pode não haver nenhum fim de semana.
    """
    itens, tudo = _ler(rota, token, agora, baixar, dormir, noites, True, POR_PAGINA)
    de_fim_de_semana = [i for i in tudo if _serve(i, rota, agora.date(), None) and serve(i["departure_at"], i["return_at"], *chegadas_do_link(i.get("link")))]
    return _mais_barata(itens, rota, agora), _mais_barata(de_fim_de_semana, rota, agora)


def motivo_da_falha(erro):
    if erro.codigo in (401, 403):
        return f"a fonte recusou o acesso (erro {erro.codigo}): confira o TRAVELPAYOUTS_TOKEN"
    return str(erro)


def _dia_e_mes(iso):
    return f"{iso[8:10]}/{iso[5:7]}"


def _ver_redondezas(rota, banco, token, agora, baixar, dormir):
    """Guarda, em série separada, o menor preço perto das datas. Devolve a frase para o log."""
    try:
        perto = consultar(rota.vizinha(), token, agora, baixar, dormir)
    except ErroRede as erro:
        return f"não consegui olhar as redondezas, {erro}"
    if perto is None:
        return "nada nas redondezas"
    banco.guardar_preco(perto)
    return f"nas redondezas: {reais(perto.preco)}, de {_dia_e_mes(perto.partida)} a {_dia_e_mes(perto.retorno)}"


def coletar(config, banco, token, agora, dizer, baixar=rede.baixar, dormir=time.sleep):
    baixar = rede.Teto(baixar, TETO_VIAGENS)
    resumo = Resumo()
    seguidas = 0
    parou = False
    for viagem in config.viagens:
        if viagem.ja_passou(agora.date()):
            dizer(f"{viagem.nome}: a data já passou, pulei.")
            continue
        for origem in viagem.origens:
            rota = viagem.rota(origem)
            if parou:
                resumo.falhas += 1
                resumo.sem_resposta.add(rota)
                continue
            inicio = f"{viagem.nome} ({origem} > {viagem.destino}): "
            try:
                oferta = consultar(rota, token, agora, baixar, dormir)
            except ErroRede as erro:
                resumo.falhas += 1
                resumo.sem_resposta.add(rota)
                resumo.motivo = motivo_da_falha(erro)
                dizer(f"{inicio}falhou, {erro}")
                seguidas += 1
                if erro.codigo in (401, 403):
                    parou = True
                elif seguidas == FALHAS_SEGUIDAS:
                    parou = True
                if parou:
                    dizer("Parei a busca aqui para não insistir à toa.")
                continue
            seguidas = 0
            if oferta is None:
                resumo.vazias += 1
                dizer(inicio + ("nenhum preço disponível na fonte" if not rota.janela else
                                f"sem preço nas suas datas; {_ver_redondezas(rota, banco, token, agora, baixar, dormir)}"))
            else:
                resumo.ok += 1
                banco.guardar_preco(oferta)
                dizer(f"{inicio}{reais(oferta.preco)}")
    return resumo
