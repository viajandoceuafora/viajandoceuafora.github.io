"""Bilhete único ou passagens separadas? O motor testa os caminhos e decide.

Não fala com a internet: recebe os bilhetes vistos e devolve, por destino, um de três estados e, à parte, se há "duas cidades
numa viagem". O = saída, H = cidade do meio, D = destino. Jeitos de comprar:
  unico     um ida e volta O-D
  duas      só ida O-D e só ida D-O, sem cidade do meio
  cadeia    passa por uma cidade do meio na ida, na volta ou nas duas (podem ser diferentes), com qualquer mistura de só ida
            e de ida e volta: O-H + H-D + D-H' + H'-O; ida e volta O-H + ida e volta H-D; ida e volta O-H + dois só ida; etc.
Datas são sempre as locais. Bilhete sem hora de pouso conhecida não entra em cadeia: sem ela não dá para garantir a noite.
A conta é a do grupo todo (padrão: duas pessoas); o preço do bilhete é por pessoa.
"""
import re
from collections import defaultdict
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta, timezone
from math import asin, ceil, cos, inf, radians, sin, sqrt
from typing import NamedTuple

from nucleo.modelos import achado_em

# SUPOSIÇÃO: tarifa básica só com item pessoal. A fonte não informa bagagem; a lista serve até haver o dado real.
SO_ITEM_PESSOAL = frozenset("FR RK W6 W4 W9 U2 EC DS VY TO HV V7 F9 NK JA H2 DM FO WJ".split())
# Tarifa básica só com item pessoal em voo dentro da Europa e arredores (KLM, Air France e Lufthansa vistas assim na Booking, 25/12/2026)
BASICA_NA_EUROPA = frozenset("AF KL LH LX OS SN EW".split())
EUROPA = frozenset("LIS OPO MAD BCN MIL ROM PAR LON FRA AMS BRU ZRH VIE DUB PRG BUD CPH ATH IST TLV CAI RAK".split())


@dataclass(frozen=True)
class Premissas:
    """Os valores em reais daqui são SUPOSIÇÕES; os que valem na rotina vêm de premissas-trechos.json, com a fonte de cada um."""
    pessoas: int = 2
    quarto: float = 350        # por noite na cidade do meio, um quarto para cada duas pessoas
    comida: float = 120        # por pessoa e por noite na cidade do meio
    transporte: float = 50     # por pessoa e por noite na cidade do meio
    aeroporto: float = 0       # por pessoa e por parada: ir ao centro e voltar
    mala_mao: float = 200      # por pessoa, bilhete e sentido, só onde a tarifa não deve incluir
    despachar: bool = False    # mala despachada é opcional
    mala_despachada: float = 300  # por pessoa, bilhete e sentido, se `despachar`
    traslado: float = 100      # por pessoa, quando a parada pousa num aeroporto e decola de outro
    traslado_horas: float = 4  # a mais em `horas_min`, no mesmo caso
    parada: tuple = (1, 4)     # noites na cidade do meio; nunca zero, que seria conexão no mesmo dia
    horas_min: float = 12      # além da noite: pousar 23h50 e decolar 6h não protege de atraso
    noites: tuple = (5, 30)    # no destino, para todos os jeitos de comprar
    dias_fora: int = 16        # do dia em que sai de casa ao dia em que pousa de volta, para todos os jeitos
    folga: float = 0.10        # economia mínima, em fração do bilhete único comparado
    folga_reais: float = 300   # e em reais por pessoa; valem as duas
    idade: int = 3             # dias: preço mais velho não entra no que o motor recomenda
    idade_referencia: int = 7  # o bilhete único aceita mais velho: na dúvida, o motor erra para "não compensa"
    idade_regua: int = 45      # preço guardado no histórico: só completa a amostra e diz o que é típico, nunca é oferta
    amostra: int = 5           # datas de bilhete único no destino; com menos, um preço ruim isolado viraria "economia"
    amostra_perto: int = 3     # e entre as comparáveis com o plano
    epoca: int = 15            # comparável: sai até tantos dias antes ou depois
    noites_perto: int = 3      # e fica no destino até tantas noites a mais ou a menos
    cidades: dict = field(default_factory=dict)  # cidade do meio -> {quarto, comida, transporte, aeroporto}, onde houver valor próprio
    malas: dict = field(default_factory=dict)    # companhia -> valor da mala de mão; 0 = a tarifa inclui. Manda na suposição por companhia

    @property
    def quartos(self):
        return ceil(self.pessoas / 2)

    def custo_parada(self, noites, cidade=""):
        """Do grupo."""
        c = {k: getattr(self, k) for k in ("quarto", "comida", "transporte", "aeroporto")} | self.cidades.get(cidade, {})
        return noites * (self.quartos * c["quarto"] + self.pessoas * (c["comida"] + c["transporte"])) + self.pessoas * c["aeroporto"]

    def custo_mala(self, b):
        """Por pessoa e por sentido."""
        return (self.malas.get(b.companhia, 0 if b.tem_mala_de_mao else self.mala_mao)
                + (self.mala_despachada if self.despachar else 0))


class Bilhete(NamedTuple):
    de: str
    para: str
    preco: float        # por pessoa
    sai: str            # AAAA-MM-DDTHH:MM
    pousa: str          # vazio se a fonte não disser
    volta: str          # vazio = só ida
    pousa_volta: str
    achado: str         # AAAA-MM-DD
    escalas: int | None
    companhia: str
    aero_de: str
    aero_para: str
    aero_volta_de: str = ""    # a volta pode sair de outro aeroporto da mesma cidade
    aero_volta_para: str = ""
    duracao: int = 0           # minutos da decolagem ao pouso final; 0 se a fonte não disser
    via: str = ""              # todos os aeroportos do sentido, em ordem: "GRUBOGSAW"
    duracao_volta: int = 0
    via_volta: str = ""

    @property
    def sentidos(self):
        return 2 if self.volta else 1

    @property
    def tem_mala_de_mao(self):
        """Suposição, pela companhia."""
        return not (self.companhia in SO_ITEM_PESSOAL
                    or self.companhia in BASICA_NA_EUROPA and self.de in EUROPA and self.para in EUROPA)


class Voo(NamedTuple):
    """Um sentido de um bilhete."""
    bilhete: Bilhete
    sai: str
    pousa: str
    aero_de: str
    aero_para: str


def voo_de_ida(b):
    return Voo(b, b.sai, b.pousa, b.aero_de, b.aero_para)


def voo_de_volta(b):
    return Voo(b, b.volta, b.pousa_volta, b.aero_volta_de or b.aero_para, b.aero_volta_para or b.aero_de)


class Parada(NamedTuple):
    cidade: str
    noites: int
    troca: str  # "BGY>MXP" se pousa num aeroporto e decola de outro; vazio se não


class Plano(NamedTuple):
    jeito: str
    passagens: float    # do grupo todo, como os outros valores
    malas: float
    estadia: float      # quarto, comida e transporte nas paradas
    traslado: float     # troca de aeroporto
    bilhetes: tuple
    paradas: tuple
    noites: int         # no destino
    sai: str
    chega: str

    @property
    def total(self):
        return self.passagens + self.malas + self.estadia + self.traslado

    @property
    def sem_estadia(self):
        return self.total - self.estadia


def voos_do_link(link):
    """(pouso final em hora local, aeroporto de saída, de chegada, minutos, todos os aeroportos) de cada sentido, lidos do link."""
    t = re.search(r"[?&]t=[A-Z0-9]{2}([^&_]*)", link or "")
    achados = re.findall(r"\d{10}(\d{10})(\d{6})([A-Z]{6,})", t[1]) if t else []
    return [(datetime.fromtimestamp(int(p), timezone.utc).isoformat()[:16], a[:3], a[-3:], int(m), a) for p, m, a in achados]


def ler_bilhete(i, de, para, so_ida):
    """Item da fonte -> Bilhete, ou None se não for econômica, estiver quebrado ou sem dia de achado."""
    if not isinstance(i, dict) or i.get("trip_class") not in (None, 0):
        return None
    preco, link = i.get("price"), "https://x" + str(i.get("link") or "")
    sai, volta = str(i.get("departure_at") or "")[:16], "" if so_ida else str(i.get("return_at") or "")[:16]
    achado, voos = achado_em(link), voos_do_link(link)
    try:
        datetime.fromisoformat(sai)
        if not so_ida and datetime.fromisoformat(volta) <= datetime.fromisoformat(sai):
            return None
    except ValueError:
        return None
    if isinstance(preco, bool) or not isinstance(preco, (int, float)) or not 0 < preco < inf or not achado:
        return None
    padrao = str(i.get("origin_airport") or de), str(i.get("destination_airport") or para)
    if len(voos) != (1 if so_ida else 2):
        voos = [("", *padrao, 0, ""), ("", *padrao[::-1], 0, "")]
    ida, casa = voos[0], ("", "", "", 0, "") if so_ida else voos[1]
    escalas = [t for t in (i.get("transfers"), None if so_ida else i.get("return_transfers")) if isinstance(t, int)]
    return Bilhete(de, para, preco, sai, ida[0], volta, casa[0], achado.isoformat(), max(escalas) if escalas else None,
                   str(i.get("airline") or ""), ida[1], ida[2], casa[1], casa[2], *ida[3:], *casa[3:])


def dia(iso):
    return date.fromisoformat(iso[:10])


def _noites(de, ate):
    return (dia(ate) - dia(de)).days


def parar(chegada, partida, cidade, p):
    """A Parada entre dois voos, ou None se não servir."""
    n = _noites(chegada.pousa, partida.sai)
    troca = "" if chegada.aero_para == partida.aero_de else f"{chegada.aero_para}>{partida.aero_de}"
    horas = (datetime.fromisoformat(partida.sai) - datetime.fromisoformat(chegada.pousa)).total_seconds() / 3600
    if n < 1 or not p.parada[0] <= n <= p.parada[1] or horas < p.horas_min + (p.traslado_horas if troca else 0):
        return None
    return Parada(cidade, n, troca)


class Vistos:
    """Os bilhetes por par de cidades, já filtrados pela idade."""

    def __init__(self, bilhetes, hoje, idade, com_pouso=True):
        self.ida, self.idavolta = defaultdict(list), defaultdict(list)
        for b in bilhetes:
            if not 0 <= (hoje - dia(b.achado)).days <= idade or dia(b.sai) <= hoje or (
                    com_pouso and not (b.pousa and (b.pousa_volta or not b.volta))):
                continue
            (self.idavolta if b.volta else self.ida)[b.de, b.para].append(b)


def _partes(bilhetes, paradas, p):
    """(passagens, malas, estadia, traslado) do grupo."""
    n = p.pessoas
    return (n * sum(b.preco for b in bilhetes),
            n * sum(b.sentidos * p.custo_mala(b) for b in bilhetes),
            sum(p.custo_parada(x.noites, x.cidade) for x in paradas), n * p.traslado * sum(bool(x.troca) for x in paradas))


def montar(jeito, bilhetes, paradas, noites, sai, chega, p):
    return Plano(jeito, *_partes(bilhetes, paradas, p), tuple(bilhetes), tuple(paradas), noites, sai, chega)


def _por_dia(voos, campo):
    r = defaultdict(list)
    for v in voos:
        r[dia(getattr(v, campo))].append(v)
    return r


def _depois(chegada, por_dia, h, p):
    """(voo, parada) que decolam depois de uma parada válida."""
    for n in range(max(1, p.parada[0]), p.parada[1] + 1):
        for v in por_dia.get(dia(chegada.pousa) + timedelta(days=n), ()):
            x = parar(chegada, v, h, p)
            if x:
                yield v, x


def _antes(partida, por_dia, h, p):
    """(voo, parada) que pousam antes de uma parada válida."""
    for n in range(max(1, p.parada[0]), p.parada[1] + 1):
        for v in por_dia.get(dia(partida.sai) - timedelta(days=n), ()):
            x = parar(v, partida, h, p)
            if x:
                yield v, x


def planos(o, d, meios, vistos, p):
    """O mais barato de cada (jeito, dia da saída, noites no destino): a comparação com o único depende só desses três, então
    a poda não perde o melhor. Pedaços de só ida são guardados também pelo dia da outra ponta, por causa do teto de dias fora."""
    ow, rt = vistos.ida, vistos.idavolta
    achados, idas, voltas = {}, {}, defaultdict(dict)

    def custo(bs, ps):
        return sum(_partes(bs, ps, p))

    def guardar(tabela, chave, c, *resto):
        if chave not in tabela or c < tabela[chave][0]:
            tabela[chave] = (c, *resto)

    def fechar(jeito, c, bs, ps, noites, sai, chega):
        if p.noites[0] <= noites <= p.noites[1] and _noites(sai, chega) <= p.dias_fora:
            guardar(achados, (jeito, sai[:10], noites), c, bs, ps, sai, chega)
    for b in ow.get((o, d), ()):
        guardar(idas, (False, dia(b.sai), dia(b.pousa)), custo((b,), ()), (b,), (), b.sai)
    for b in ow.get((d, o), ()):
        guardar(voltas[dia(b.sai)], (False, dia(b.pousa)), custo((b,), ()), (b,), (), b.pousa)
    for h in meios:
        if h in (o, d):
            continue
        hd, ho = ([voo_de_ida(b) for b in ow.get((h, x), ())] for x in (d, o))
        oh, dh = ([voo_de_ida(b) for b in ow.get((x, h), ())] for x in (o, d))
        hd_sai, ho_sai, oh_pousa, dh_pousa = _por_dia(hd, "sai"), _por_dia(ho, "sai"), _por_dia(oh, "pousa"), _por_dia(dh, "pousa")
        for a in oh:
            for v, x in _depois(a, hd_sai, h, p):
                bs = a.bilhete, v.bilhete
                guardar(idas, (True, dia(a.sai), dia(v.pousa)), custo(bs, (x,)), bs, (x,), a.sai)
        for a in dh:
            for v, x in _depois(a, ho_sai, h, p):
                bs = a.bilhete, v.bilhete
                guardar(voltas[dia(a.sai)], (True, dia(v.pousa)), custo(bs, (x,)), bs, (x,), v.pousa)
        dentro = rt.get((h, d), ())
        dentro_sai = _por_dia([voo_de_ida(b) for b in dentro], "sai")
        for f in rt.get((o, h), ()):  # ida e volta por fora
            if _noites(f.sai, f.pousa_volta) > p.dias_fora:
                continue
            chegada, partida = voo_de_ida(f), voo_de_volta(f)
            for v, x in _depois(chegada, dentro_sai, h, p):  # ida e volta por dentro
                b = v.bilhete
                y = parar(voo_de_volta(b), partida, h, p)
                if y:
                    fechar("cadeia", custo((f, b), (x, y)), (f, b), (x, y), _noites(b.pousa, b.volta), f.sai, f.pousa_volta)
            saidas = list(_antes(partida, dh_pousa, h, p))
            for v, x in _depois(chegada, hd_sai, h, p) if saidas else ():  # dois só ida por dentro
                for w, y in saidas:
                    bs = f, v.bilhete, w.bilhete
                    fechar("cadeia", custo(bs, (x, y)), bs, (x, y), _noites(v.pousa, w.sai), f.sai, f.pousa_volta)
        for b in dentro:  # ida e volta por dentro, dois só ida por fora
            if not p.noites[0] <= _noites(b.pousa, b.volta) <= p.noites[1]:
                continue
            fins = list(_depois(voo_de_volta(b), ho_sai, h, p))
            for a, x in _antes(voo_de_ida(b), oh_pousa, h, p) if fins else ():
                for c, y in fins:
                    bs = a.bilhete, b, c.bilhete
                    fechar("cadeia", custo(bs, (x, y)), bs, (x, y), _noites(b.pousa, b.volta), a.sai, c.pousa)
    for (meio, _, pousa), (c, bs, ps, sai) in idas.items():
        for n in range(p.noites[0], min(p.noites[1], p.dias_fora) + 1):
            for (meio2, _), (c2, bs2, ps2, chega) in voltas.get(pousa + timedelta(days=n), {}).items():
                fechar("cadeia" if meio or meio2 else "duas", c + c2, bs + bs2, ps + ps2, n, sai, chega)
    return [montar(jeito, bs, ps, n, sai, chega, p) for (jeito, _, n), (_, bs, ps, sai, chega) in achados.items()]


def unicos(o, d, vistos, p):
    """Do mais barato ao mais caro. Sem hora de pouso, conta as noites desde a saída e supõe chegar em casa no dia seguinte."""
    r = []
    for b in vistos.idavolta.get((o, d), ()):
        n, chega = _noites(b.pousa or b.sai, b.volta), b.pousa_volta or (dia(b.volta) + timedelta(days=1)).isoformat()
        if p.noites[0] <= n <= p.noites[1] and _noites(b.sai, chega) <= p.dias_fora:
            r.append(montar("unico", (b,), (), n, b.sai, chega, p))
    return sorted(r, key=lambda x: x.total)


def datas(planos_unicos):
    return len({(x.sai[:10], x.bilhetes[0].volta[:10]) for x in planos_unicos})


def comparaveis(plano, ref, p):
    """Os bilhetes únicos de datas e duração próximas, do mais barato ao mais caro."""
    return [u for u in ref if abs(_noites(u.sai, plano.sai)) <= p.epoca and abs(u.noites - plano.noites) <= p.noites_perto]


def tem_folga(economia, referencia, p):
    return economia >= p.folga_reais * p.pessoas and economia >= p.folga * referencia.total


def decidir(o, d, meios, bilhetes, hoje, p=Premissas(), historico=()):
    """`historico`: bilhetes de coletas anteriores. Entram só como régua, no lado do bilhete único; nunca num plano.

    Devolve um dicionário com:
    estado        compensa | nao_compensa | sem_dados
    motivo        em português, por que deu esse estado
    plano         o separado recomendado (o mais barato entre os que têm folga) ou, se não compensa, o que chegou mais perto
    referencia    o único mais barato de datas e duração próximas às do plano; `perto`, quantas datas havia
    regua         True se a referência é o preço típico do histórico: não é oferta, e com ela nunca dá "compensa"
    economia      referencia - plano, do grupo; negativa = quanto separar custa a mais
    firme         só em "compensa": continua valendo sem nenhum dos bilhetes do plano
    duas_cidades  None ou {plano, referencia, perto, economia, estadia}: nenhuma cadeia compensa como passagem, mas uma teria
                  folga para quem já quer a parada. `economia` não conta `estadia`, que é o que a parada custa
    unico, amostra  o único mais barato da coleta de hoje e quantas datas há, das quais `guardadas` só no histórico. O estado
                  vale para as datas do plano: se `unico` custar menos que ele, o motivo avisa
    """
    bilhetes = list(dict.fromkeys(bilhetes))
    r = _decidir(o, d, meios, bilhetes, hoje, p, historico)
    if r["estado"] == "compensa":
        fora = set(r["plano"].bilhetes)
        r["firme"] = _decidir(o, d, meios, [b for b in bilhetes if b not in fora], hoje, p, historico)["estado"] == "compensa"
    return r


def _periodo(b):
    return b.sai[:10], b.volta[:10]


def guardados(o, d, ref, historico, hoje, p):
    """Os únicos do histórico, um por par de datas (o achado mais novo), sem os pares que a coleta de hoje já tem."""
    tem, novo = {_periodo(u.bilhetes[0]) for u in ref}, {}
    for b in historico:
        if (b.de, b.para) == (o, d) and b.volta and _periodo(b) not in tem:
            k = _periodo(b)
            if k not in novo or (b.achado, -b.preco) > (novo[k].achado, -novo[k].preco):
                novo[k] = b
    return unicos(o, d, Vistos(novo.values(), hoje, p.idade_regua, com_pouso=False), p)


def _comparar(lista, ref, velhos, p):
    """[(plano, único, quantas datas, é régua?)] dos que têm com o que comparar.

    Com datas de hoje suficientes, o histórico não muda nada. Se elas faltam, ele completa, e vale o menor entre o único mais
    barato de hoje e o preço típico guardado: um bilhete isolado e caro não pode fazer o separado parecer economia."""
    r = []
    for x in lista:
        perto = comparaveis(x, ref, p)
        if datas(perto) >= p.amostra_perto:
            r.append((x, perto[0], datas(perto), False))
            continue
        antes = comparaveis(x, velhos, p)
        n = datas(perto + antes)
        if antes and n >= p.amostra_perto:
            tipico = antes[(len(antes) - 1) // 2]
            regua = not perto or tipico.total < perto[0].total
            r.append((x, tipico if regua else perto[0], n, regua))
    return r


def _decidir(o, d, meios, bilhetes, hoje, p, historico):
    ref = unicos(o, d, Vistos(bilhetes, hoje, p.idade_referencia, com_pouso=False), p)
    velhos = guardados(o, d, ref, historico, hoje, p)
    r = {"destino": d, "estado": "sem_dados", "motivo": "", "plano": None, "referencia": None, "regua": False, "perto": 0,
         "economia": None, "firme": None, "duas_cidades": None, "unico": ref[0] if ref else None,
         "amostra": datas(ref + velhos), "guardadas": datas(velhos)}
    if r["amostra"] < p.amostra:
        r["motivo"] = f"a fonte tem {r['amostra']} datas de bilhete único de até {p.dias_fora} dias fora; o mínimo é {p.amostra}"
        return r
    vistos = Vistos(bilhetes, hoje, p.idade)
    todos = planos(o, d, meios, vistos, p)
    casos = _comparar(todos, ref, velhos, p)
    if not casos:
        r["motivo"] = ("nenhum caminho separado com preço recente cabe nas regras" if not todos else
                       f"há caminho separado, mas menos de {p.amostra_perto} bilhetes únicos em datas e duração próximas")
        return r
    casos = [c for c in casos if not c[3]] or casos  # a régua só decide quando não há comparação com preço de hoje
    bons = [c for c in casos if tem_folga(c[1].total - c[0].total, c[1], p)]
    if bons and bons[0][3]:
        x, u, *_ = max(bons, key=lambda c: c[1].total - c[0].total)
        r["motivo"] = (f"há caminho separado {_reais(u.total - x.total)} abaixo do preço típico do bilhete único, mas ninguém achou "
                       "bilhete único nessas datas nos últimos dias para confirmar")
        return r
    if bons:
        x, u, n, regua = min(bons, key=lambda c: (c[0].total, c[0].total - c[1].total))
    else:
        x, u, n, regua = max(casos, key=lambda c: c[1].total - c[0].total)
    r |= {"estado": "compensa" if bons else "nao_compensa", "plano": x, "referencia": u, "regua": regua, "perto": n,
          "economia": u.total - x.total}
    r["motivo"] = explicar(x, u, bool(bons), p) + ("; o bilhete único é o preço típico das últimas semanas" if regua else "")
    if bons and ref[0].total <= x.total:  # vence nas datas dele, mas quem pode mudar de data gasta menos com o único
        r["motivo"] += f"; em outras datas ou duração há único por {_reais(ref[0].total)}, saindo {ref[0].sai[:10]}"
    if not any(c[0].jeito == "cadeia" for c in bons):  # nem uma cadeia vale como passagem; e para quem quer a parada?
        sem = replace(p, quarto=0, comida=0, transporte=0, aeroporto=0, cidades={})
        parando = [(montar("cadeia", x.bilhetes, x.paradas, x.noites, x.sai, x.chega, p), u, n)
                   for x, u, n, regua in _comparar([x for x in planos(o, d, meios, vistos, sem) if x.jeito == "cadeia"], ref, velhos, p)
                   if not regua and tem_folga(u.total - x.total, u, p)]
        if parando:
            x, u, n = max(parando, key=lambda c: c[1].total - c[0].sem_estadia)
            r["duas_cidades"] = {"plano": x, "referencia": u, "perto": n, "economia": u.total - x.sem_estadia, "estadia": x.estadia}
    return r


def _reais(v):
    return f"R$ {abs(round(v)):,}".replace(",", ".")


def explicar(x, u, compensa, p):
    """Quanto a mais ou a menos, e de onde vem a diferença."""
    economia = u.total - x.total
    partes = [f"{nome} {'+' if v > 0 else '-'}{_reais(v)}" for nome, v in (
        ("passagens", x.passagens - u.passagens), ("malas", x.malas - u.malas), ("estadia na parada", x.estadia), ("troca de aeroporto", x.traslado)) if round(v)]
    if economia < 0:
        frase = f"separar custa {_reais(economia)} a mais"
    else:
        frase = f"separar custa {_reais(economia)} a menos" + (
            "" if compensa else f", abaixo da folga de {_reais(max(p.folga_reais * p.pessoas, p.folga * u.total))}")
    return frase + (f" ({', '.join(partes)})" if partes else "")


# --- que caminhos vale a pena perguntar à fonte ---

def km(a, b):
    lat1, lon1, lat2, lon2 = map(radians, (*a, *b))
    return 12742 * asin(sqrt(sin((lat2 - lat1) / 2) ** 2 + cos(lat1) * cos(lat2) * sin((lon2 - lon1) / 2) ** 2))


REAIS_POR_KM = 0.2  # só ordena as perguntas; nunca entra em preço


def ordenar_meios(o, d, meios, onde, bilhetes, p, referencia=None):
    """Cidades do meio que ainda podem vencer, da mais promissora para a menos.

    Sai quem fica mais longe do destino que a saída, quem faz desvio acima de 50%, e quem já perde só com o trecho O-H: esse
    corte usa o menor preço visto e supõe grátis o que falta. `referencia` é o preço típico do bilhete único, não o menor, para
    não descartar caminho que só compensa em algumas épocas.
    """
    direto = km(onde[o], onde[d])
    meios = [h for h in meios if h not in (o, d) and km(onde[h], onde[d]) < direto
             and km(onde[o], onde[h]) + km(onde[h], onde[d]) <= 1.5 * direto]
    ida, volta, junto = defaultdict(lambda: inf), defaultdict(lambda: inf), defaultdict(lambda: inf)
    for b in bilhetes:
        if b.de == o and b.volta:
            junto[b.para] = min(junto[b.para], b.preco)
        elif b.de == o:
            ida[b.para] = min(ida[b.para], b.preco)
        elif b.para == o:
            volta[b.de] = min(volta[b.de], b.preco)
    # a ponta mais barata para voltar (ou ir) por qualquer caminho, contando voltar direto do destino
    volta_min = min([volta[h] for h in (*meios, d)], default=inf)
    ida_min = min([ida[h] for h in (*meios, d)], default=inf)
    limite = inf if referencia is None else referencia - max(p.folga_reais, p.folga * referencia)
    fila = []
    for h in meios:
        # sem mala nem estadia: "duas cidades numa viagem" não conta a estadia, e a mala pode vir incluída
        if min(ida[h] + volta_min, ida_min + volta[h], junto[h]) < limite:
            fila.append((min(junto[h], ida[h] + volta[h]) + 2 * REAIS_POR_KM * km(onde[h], onde[d]), h))
    return [h for _, h in sorted(fila)]
