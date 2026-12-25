"""Tipos compartilhados."""
import re
from statistics import median
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import NamedTuple

# Brasília não tem horário de verão desde 2019; fuso fixo evita depender de tzdata no Windows.
FUSO = timezone(timedelta(hours=-3))
AUTOMATICA = "Travelpayouts"
SUMIU = 2  # na coluna `suspeito` do histórico: a opção estava na fonte e não está mais
VALIDADE_DO_ACHADO = 7  # dias: preço achado antes disso não entra
NOITES_DA_DESCOBERTA = (2, 15)  # fora disso, não é a viagem que as pessoas procuram
# Redondezas: o que ainda interessa a quem não achou nada nas próprias datas.
DIAS_VIZINHOS = 15   # ida até tantos dias antes ou depois da janela
NOITES_VIZINHAS = 3  # estadia até tantas noites a menos ou a mais


def contar_noites(partida, retorno):
    """Noites entre a ida e a volta, ou None se for só ida ou se a data estiver quebrada."""
    try:
        return (date.fromisoformat(retorno[:10]) - date.fromisoformat(partida[:10])).days
    except ValueError:
        return None


class Rota(NamedTuple):
    """Identidade de uma série do histórico: mudar qualquer campo começa outra série."""
    origem: str
    destino: str
    ida: str    # AAAA-MM, AAAA-MM-DD ou uma janela: AAAA-MM-DD..AAAA-MM-DD
    volta: str  # vazio = só ida
    noites_min: int = 0  # 0 = sem limite
    noites_max: int = 0

    @property
    def janela(self):
        """(primeiro dia, último dia) da ida, ou None se a viagem não tiver janela."""
        return ler_janela(self.ida)

    def consultas(self, hoje):
        """Pares (ida, volta) para perguntar à fonte: os meses que a janela toca, sem os dias que já passaram."""
        if not self.janela:
            return [(self.ida, self.volta)]
        inicio, fim = self.janela
        dias = [inicio + timedelta(days=d) for d in range((fim - inicio).days + 1)]
        return sorted({(f"{dia:%Y-%m}", f"{dia + timedelta(days=noites):%Y-%m}") for dia in dias if dia >= hoje
                       for noites in range(self.noites_min, self.noites_max + 1)})

    def vizinha(self):
        """A rota das redondezas. Tem outra identidade, então os preços dela nunca entram no histórico da viagem."""
        inicio, fim = self.janela
        folga = timedelta(days=DIAS_VIZINHOS)
        return rota_da_janela(self.origem, self.destino, inicio - folga, fim + folga,
                              max(min(2, self.noites_min), self.noites_min - NOITES_VIZINHAS),
                              self.noites_max + NOITES_VIZINHAS)

    def aceita_datas(self, partida, retorno):
        if self.janela:
            inicio, fim = self.janela
            noites = contar_noites(partida, retorno)
            return (noites is not None and self.noites_min <= noites <= self.noites_max
                    and inicio.isoformat() <= partida[:10] <= fim.isoformat())
        if not partida.startswith(self.ida) or (self.volta and not retorno.startswith(self.volta)):
            return False
        if not (self.noites_min or self.noites_max):
            return True
        noites = contar_noites(partida, retorno)
        return noites is not None and self.noites_min <= noites <= (self.noites_max or noites)


def ler_janela(texto):
    inicio, separador, fim = texto.partition("..")
    return (date.fromisoformat(inicio), date.fromisoformat(fim)) if separador else None


def rota_da_janela(origem, destino, ida_de, ida_ate, noites_min, noites_max):
    """A volta vai da mais cedo à mais tarde possível: sai da janela e das noites."""
    volta_de, volta_ate = ida_de + timedelta(days=noites_min), ida_ate + timedelta(days=noites_max)
    return Rota(origem, destino, f"{ida_de}..{ida_ate}", f"{volta_de}..{volta_ate}", noites_min, noites_max)


@dataclass(frozen=True)
class Oferta:
    rota: Rota
    preco: float
    partida: str
    retorno: str
    companhia: str
    escalas: int | None
    link: str
    visto_em: datetime
    fonte: str = AUTOMATICA
    manual: bool = False  # True = anotado à mão
    milhas: int | None = None
    taxas: float | None = None
    programa: str = ""
    suspeito: bool = False  # preço fora do normal: não entra em destaque, conta nem histórico

    @property
    def dia(self):
        """Dia que este preço representa no histórico."""
        return dia_do_preco(self.link, self.visto_em.date(), self.manual)


def fora_do_normal(preco, outros, minimo):
    """Abaixo do mínimo plausível, ou 40% ou mais abaixo da mediana dos outros meses do destino (pelo menos dois)."""
    return preco < minimo or (len(outros) >= 2 and preco <= 0.6 * median(outros))


def link_curto(link):
    """Só a rota e as datas: abre uma busca nova, em vez do resultado antigo."""
    achado = re.match(r"https://www\.aviasales\.com/search/[A-Z0-9]+", link or "")
    return achado.group() if achado else ""


def trajeto_do_link(link):
    """(de onde sai, aonde chega, aonde volta), em código de aeroporto, lidos do link da fonte; None no que ele não disser."""
    guardado = re.search(r"[?&]por=([A-Z]{3})(?:-([A-Z]{3}))?-([A-Z]{3})(?![A-Z-])", link or "")
    if guardado:
        return guardado.groups()
    t = re.search(r"[?&]t=[A-Z0-9]{2}([^&_]*)", link or "")
    trechos = re.findall(r"[A-Z]{6,}", t[1]) if t else []
    return (trechos[0][:3], trechos[0][-3:], trechos[-1][-3:]) if len(trechos) > 1 else (None, None, None)


def chegadas_do_link(link):
    """(quando pousa no destino, quando pousa em casa), hora local, AAAA-MM-DDTHH:MM; None no que o link não disser.

    Vem do link porque a duração que a fonte informa não conta a espera nas conexões.
    """
    guardado = re.search(r"[?&]chega=(\d{12})-(\d{12})(?!\d)", link or "")
    if guardado:
        return tuple(datetime.strptime(g, "%Y%m%d%H%M").isoformat()[:16] for g in guardado.groups())
    t = re.search(r"[?&]t=[A-Z0-9]{2}([^&_]*)", link or "")
    pousos = re.findall(r"\d{10}(\d{10})\d{6}[A-Z]{6,}", t[1]) if t else []
    if len(pousos) != 2:
        return None, None
    return tuple(datetime.fromtimestamp(int(p), timezone.utc).isoformat()[:16] for p in pousos)


def aeroportos_do_link(link):
    """(de onde sai, aonde volta)."""
    sai, _, volta = trajeto_do_link(link)
    return sai, volta


def dia_do_preco(link, visto, manual=False):
    """O dia em que o preço foi achado; se a fonte não disser, ou se for anotado à mão, o dia em que foi visto."""
    return (None if manual else achado_em(link)) or visto


def achado_em(link):
    """Dia em que o preço foi encontrado por quem buscou, lido do link da fonte; None se ele não disser."""
    achado = re.search(r"[?&]search_date=(\d{2})(\d{2})(\d{4})(?!\d)", link or "")
    try:
        return date(*(int(parte) for parte in reversed(achado.groups()))) if achado else None
    except ValueError:
        return None


def visto_em(link):
    """Hora exata (UTC) em que o preço foi achado, lida do código do preço no link da fonte; None se ele não disser.

    O código começa pelo relógio em milissegundos (conferido em 25/12/2026 contra o `found_at` da própria fonte, em 30
    de 30 preços). Se ele discordar do dia do achado em mais de um dia, não é relógio: devolve None."""
    codigo = re.search(r"[?&]expected_price_uuid=([0-9a-f]{8})-([0-9a-f]{4})-", link or "")
    if not codigo:
        return None
    try:
        hora = datetime.fromtimestamp(int(codigo[1] + codigo[2], 16) / 1000, timezone.utc)
    except (OverflowError, OSError, ValueError):
        return None
    dia = achado_em(link)
    return hora if dia and abs((hora.date() - dia).days) <= 1 else None


def companhia_do_link(link):
    """Companhia do primeiro voo do bilhete, lida do link da fonte; None se ele não disser. O campo `airline` da fonte
    às vezes traz outra: em 25/12/2026 isso aconteceu em 3 de 30 preços, e eram os três mais errados."""
    t = re.search(r"[?&]t=([A-Z0-9]{2})\d{10}", link or "")
    return t[1] if t else None
