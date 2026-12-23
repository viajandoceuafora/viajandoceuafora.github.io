"""Viagem de fim de semana, para quem não vai tirar férias: quando dá para ir e voltar.

Regra: ninguém falta ao trabalho. Ida na sexta depois das 19h ou no sábado até 12h; volta no domingo, ou na segunda bem
cedo (pousando até 8h30; sem a hora do pouso, decolando até 6h); de 1 a 3 noites. Feriado colado no fim de semana, ou a um dia dele (com a emenda), estica a folga e permite 4 noites.
"""
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from functools import cache

from nucleo.modelos import chegadas_do_link

UM_DIA, UMA_HORA = timedelta(days=1), timedelta(hours=1)
# Sair sexta às 23h e voltar domingo às 5h são duas noites, mas só um dia lá: não conta como viagem.
UTEIS_MINIMAS = 18                 # horas entre 8h e 22h no destino
ACORDADO = (8, 22)
CHEGAR, SAIR = 3, 2                # horas entre decolar e estar na rua; e entre sair para o aeroporto e decolar
NOITES, NOITES_FERIADO = 3, 4
SAIDA_DEPOIS, ATE_MEIO_DIA, VOLTA_CEDO = "19:00", "12:00", "06:00"
LONGA = 8                          # horas até chegar
EM_CASA = "08:30"                  # pousar até esta hora ainda dá para trabalhar no dia


def pascoa(ano):
    """Domingo de Páscoa no calendário gregoriano (algoritmo anônimo, de Meeus)."""
    a, b, c = ano % 19, ano // 100, ano % 100
    d, e = b // 4, b % 4
    g = (b - (b + 8) // 25 + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    m = (32 + 2 * e + 2 * i - h - k) % 7
    n = (a + 11 * h + 22 * m) // 451
    mes, dia = divmod(h + m - 7 * n + 114, 31)
    return date(ano, mes, dia + 1)


@cache
def feriados(ano):
    """Feriados nacionais, mais Carnaval e Corpus Christi, que são ponto facultativo."""
    p = pascoa(ano)
    return {date(ano, 1, 1): "Ano-Novo", p - 48 * UM_DIA: "Carnaval (facultativo)",
            p - 47 * UM_DIA: "Carnaval (facultativo)", p - 2 * UM_DIA: "Sexta-feira Santa",
            date(ano, 4, 21): "Tiradentes", date(ano, 5, 1): "Dia do Trabalho",
            p + 60 * UM_DIA: "Corpus Christi (facultativo)", date(ano, 9, 7): "Independência",
            date(ano, 10, 12): "Nossa Senhora Aparecida", date(ano, 11, 2): "Finados",
            date(ano, 11, 15): "Proclamação da República", date(ano, 11, 20): "Consciência Negra",
            date(ano, 12, 25): "Natal",
            # só para quem trabalha em São Paulo
            date(ano, 1, 25): "aniversário de São Paulo (só na capital)",
            date(ano, 7, 9): "9 de Julho (só no estado de SP)"}


@dataclass(frozen=True)
class Folga:
    inicio: date
    fim: date
    feriado: str | None  # só quando ele estica o fim de semana


def folga(sabado):
    """Os dias livres em volta de um sábado, já com feriado e emenda."""
    def nome(dia):
        return feriados(dia.year).get(dia)
    inicio, fim = sabado, sabado + UM_DIA
    quinta, sexta, segunda, terca = (sabado + n * UM_DIA for n in (-2, -1, 2, 3))
    if nome(quinta):
        inicio = quinta
    elif nome(sexta):
        inicio = sexta
    if nome(terca):
        fim = terca
    elif nome(segunda):
        fim = segunda
    nomes = dict.fromkeys(nome(d) for d in (quinta, sexta, segunda, terca) if nome(d))
    return Folga(inicio, fim, " e ".join(nomes) or None)


def horas_uteis(partida, retorno, pousa=None):
    """Horas de passeio no destino, entre 8h e 22h; None sem os dois horários."""
    try:
        chega = datetime.fromisoformat(pousa) + UMA_HORA if pousa else datetime.fromisoformat(partida[:16]) + timedelta(hours=CHEGAR)
        sai = datetime.fromisoformat(retorno[:16]) - timedelta(hours=SAIR)
    except (ValueError, TypeError):
        return None
    if len(partida) < 16 or len(retorno) < 16:
        return None
    total, dia = 0, datetime(chega.year, chega.month, chega.day)
    while dia <= sai:
        abre, fecha = (dia + timedelta(hours=h) for h in ACORDADO)
        total += max(0, (min(fecha, sai) - max(abre, chega)).total_seconds() / 3600)
        dia += UM_DIA
    return round(total, 1)


def _volta_cedo(retorno, em_casa):
    """Dá para trabalhar no dia da volta? Vale a hora do pouso; sem ela, a da decolagem."""
    return em_casa[11:16] <= EM_CASA if em_casa else bool(retorno[11:16]) and retorno[11:16] <= VOLTA_CEDO


def cabe(partida, retorno, pousa=None, em_casa=None):
    """A viagem cabe em um fim de semana? As horas valem quando existem; sem elas, vale o dia."""
    try:
        ida, volta = date.fromisoformat(partida[:10]), date.fromisoformat(retorno[:10])
    except (ValueError, TypeError):
        return False
    hora_ida, fim = partida[11:16], date.fromisoformat((em_casa or retorno)[:10])
    sabado = ida + (5 - ida.weekday()) % 7 * UM_DIA
    livre = folga(sabado)
    noites = (volta - ida).days
    if not 1 <= noites <= (NOITES_FERIADO if livre.feriado else NOITES) or volta <= sabado:
        return False
    if ida == sabado:
        foi = not hora_ida or hora_ida <= ATE_MEIO_DIA
    elif ida >= livre.inicio:  # dia de feriado
        foi = True
    else:  # véspera da folga: só depois do trabalho
        foi = ida == livre.inicio - UM_DIA and (not hora_ida or hora_ida >= SAIDA_DEPOIS)
    voltou = fim <= livre.fim or (fim == livre.fim + UM_DIA and (len(retorno) < 16 or _volta_cedo(retorno, em_casa)))
    uteis = horas_uteis(partida, retorno, pousa)
    return foi and voltou and (uteis is None or uteis >= UTEIS_MINIMAS)


def feriado_da_viagem(partida, retorno):
    """O feriado que cai dentro da viagem, em dia de semana; None se ela não aproveitar nenhum."""
    ida, volta = date.fromisoformat(partida[:10]), date.fromisoformat(retorno[:10])
    dias = [ida + n * UM_DIA for n in range((volta - ida).days + 1)]
    return " e ".join(dict.fromkeys(feriados(d.year)[d] for d in dias if d.weekday() < 5 and d in feriados(d.year))) or None


def dias_de_folga(partida, retorno, em_casa=None):
    """Dias úteis de que a viagem toma o expediente: a emenda e a saída antes de o trabalho acabar."""
    ida, volta = date.fromisoformat(partida[:10]), date.fromisoformat((em_casa or retorno)[:10])
    saiu_depois = int(not partida[11:16] or partida[11:16] >= SAIDA_DEPOIS)
    dias = (ida + n * UM_DIA for n in range(saiu_depois, (volta - ida).days + 1))
    voltou_cedo = _volta_cedo(retorno, em_casa)
    return [d for d in dias if d.weekday() < 5 and d not in feriados(d.year) and not (d == volta and voltou_cedo)]


def pede_folga(partida, retorno):
    """Pede dia de trabalho? Só pelas horas de saída: separa a barata com folga da que não pede, nas mesmas datas."""
    return bool(dias_de_folga(partida, retorno))


def serve(partida, retorno, pousa=None, em_casa=None):
    """Fim de semana que cabe na folga, ou que pede um único dia de trabalho. Quem mostra diz qual é o dia."""
    if cabe(partida, retorno, pousa, em_casa):
        return True
    try:
        ida, volta = date.fromisoformat(partida[:10]), date.fromisoformat(retorno[:10])
    except (ValueError, TypeError):
        return False
    noites, uteis = (volta - ida).days, horas_uteis(partida, retorno, pousa)
    sabado = ida + (5 - ida.weekday()) % 7 * UM_DIA
    return (1 <= noites <= NOITES_FERIADO and sabado < volta and (uteis is None or uteis >= UTEIS_MINIMAS)
            and len(dias_de_folga(partida, retorno, em_casa)) <= 1)


def viagem_longa(o):
    """Um dia inteiro em conexões: 8 horas ou mais da decolagem ao pouso, na ida ou na volta. Não é oportunidade."""
    pousos = chegadas_do_link(o.link)
    return any(saida[11:16] and pouso and datetime.fromisoformat(pouso) - datetime.fromisoformat(saida[:16]) >= timedelta(hours=LONGA)
               for saida, pouso in zip((o.partida, o.retorno or ""), pousos))


def folga_da_oferta(o):
    """Dias úteis que a oferta toma, contando a hora em que se pousa em casa."""
    return dias_de_folga(o.partida, o.retorno, chegadas_do_link(o.link)[1])


class FimDeSemana:
    """Faz as vezes de uma rota onde só interessa saber se as datas servem."""

    @staticmethod
    def aceita_datas(partida, retorno):
        return cabe(partida, retorno)
