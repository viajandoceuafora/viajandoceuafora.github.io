"""As regras da versão aberta: o que é barato, o que é oportunidade e quando ela passou.

Uma régua só, para qualquer cidade de saída:
- comum: o menor preço de um mês típico na rota (a mediana dos menores de cada mês de viagem). A mediana de todos os
  preços não serve: São Paulo a Brasília a R$ 550 parecia 36% abaixo dela, e quase todo mês sai por isso.
  Meses com poucos preços ficam de fora: um só, caro, puxava o comum de Goiânia de 543 para 857.
  Com menos de MINIMO pares de datas ou MESES_MINIMOS meses, não há régua.
- barato até: o maior entre o alvo do projeto (nucleo/alvo.py) e 20% abaixo do comum, sem passar de 5% abaixo dele.
- por fim, as promoções de verdade corrigem o "barato até" (aberta/promocoes.py).
- oportunidade: preço até o "barato até", visto há no máximo FRESCO dias.
A fonte só mostra preços que alguém buscou. Por isso, nunca dizer "esgotou": ou o preço subiu nas mesmas datas, ou não
houve mais notícia dele, ou a data da viagem passou.
"""
from collections import defaultdict
from datetime import date, timedelta
from statistics import median

from nucleo import alvo
from nucleo.fim_de_semana import SAIDA_DEPOIS, _volta_cedo, feriados

MINIMO, MESES_MINIMOS, FRESCO = 15, 3, 3
NO_MES, ANTECEDENCIA = 3, 21  # mês com menos de 3 pares de datas, ou viagem em menos de 21 dias, não diz o costume
ABAIXO, NO_MAXIMO = 0.80, 0.95
JANELA = 21           # dias em que o menor preço de um mês ainda conta para o comum
SUBIU = 1.10          # mesmas datas, mais de 10% acima: acabou
ESTRANHO = 0.75       # abaixo disto do décimo mais barato, pode ser erro da fonte
GUARDAR = 400         # dias de histórico de oportunidades
SO_SP = {(1, 25): {"SAO"}, (7, 9): {"SAO", "VCP"}}  # feriados que não são nacionais


def _feriado(dia, saida):
    nome = feriados(dia.year).get(dia)
    onde = SO_SP.get((dia.month, dia.day))
    return None if onde and saida not in onde else nome


def dias_de_trabalho(v, saida):
    """(dias úteis que a viagem toma, feriado aproveitado). Sair depois das 19h ou pousar até 8h30 não toma o dia."""
    ida, fim = date.fromisoformat(v[2][:10]), date.fromisoformat((v[5] or v[3])[:10])
    dias = [ida + timedelta(days=n) for n in range((fim - ida).days + 1)]
    livres = {ida} if v[2][11:16] >= SAIDA_DEPOIS else set()
    if _volta_cedo(v[3], v[5]):
        livres.add(fim)
    faltas = [d.isoformat() for d in dias if d.weekday() < 5 and d not in livres and not _feriado(d, saida)]
    festas = dict.fromkeys(n for d in dias if d.weekday() < 5 and (n := _feriado(d, saida)))
    return faltas, " e ".join(festas) or None


def _regua(comum, bom):
    return {"comum": comum, "barato": min(max(bom or 0, round(comum * ABAIXO)), round(comum * NO_MAXIMO))}


def regua(linhas, saida, historico=None, hoje=None):
    """{destino: {n, comum, barato, decimo}}; sem comum quando há poucos preços.

    O menor preço de cada mês de viagem vale por JANELA dias (`historico`): sem isso, bastava uma busca não trazer os
    baratos de sempre para o comum subir e tudo parecer oportunidade."""
    corte = (hoje - timedelta(days=JANELA)).isoformat() if hoje else ""
    pares = defaultdict(dict)
    for v in linhas:
        chave = v[2][:10], v[3][:10]
        pares[v[0]][chave] = min(v[1], pares[v[0]].get(chave, v[1]))
    saida_, regua_ = "SAO" if saida == "VCP" else saida, {}
    for destino, precos in pares.items():
        p, bom = sorted(precos.values()), alvo.em_reais(saida_, destino)
        r = {"n": len(p), "comum": None, "barato": None, "decimo": None}
        cheios, todos = {}, {}
        for (ida, _), preco in precos.items():
            if not hoje or (date.fromisoformat(ida) - hoje).days >= ANTECEDENCIA:
                todos.setdefault(ida[:7], []).append(preco)
        for mes, lista in todos.items():
            recentes = [q for dia, q in (historico or {}).get(destino, {}).get(mes, {}).items() if dia >= corte]
            todos[mes] = min([*lista, *recentes])
            if len(lista) >= NO_MES:
                cheios[mes] = todos[mes]
        if len(p) >= MINIMO:
            r["decimo"] = p[len(p) // 10]
            meses = cheios if len(cheios) >= MESES_MINIMOS else todos if len(todos) > MESES_MINIMOS else {}
            if meses:
                r |= _regua(round(median(meses.values())), bom) | ({} if meses is cheios else {"fina": True})
        regua_[destino] = r
    return regua_


def emprestar(regua_, saida, reguas):
    """Rota sem régua usa a do sentido contrário, se houver: Recife a São Paulo custa parecido com São Paulo a Recife.
    Fica marcada com "contrario", porque é comparação, não o que se viu na rota."""
    aqui = "SAO" if saida == "VCP" else saida
    for destino, r in regua_.items():
        outra = reguas.get(destino, {}).get(aqui, {})
        if outra.get("comum") and not outra.get("contrario") and (
                not r["comum"] or r.get("fina") and outra["comum"] < r["comum"]):
            regua_[destino] = r | {c: outra[c] for c in ("comum", "barato")} | {"contrario": True}
    return regua_


def piso(r):
    """Abaixo disto, barato demais para confiar: bem abaixo do décimo mais barato da rota ou, sem ele, de metade do comum.
    Preço que já saiu em promoção não é estranho: São Paulo a Brasília sai por R$ 248."""
    limite = r["decimo"] * ESTRANHO if r.get("decimo") else (r.get("comum") or 0) * 0.5
    menor = r["promo"][0] * 0.9 if r.get("promo") else 0
    return min(limite, menor) if limite and menor else limite or menor


def estranho(preco, r):
    return preco < piso(r)


def _chave(v):
    return v[0], v[2][:10], v[3][:10]


def atualizar(antes, linhas, regua_, hoje):
    """Lista de oportunidades, vivas e passadas. Cada uma: v (a linha do menor preço), comum, barato, primeiro, ultimo,
    agora ([preço, dia] mais recente nas mesmas datas), estranho."""
    atuais = {}
    for v in linhas:
        if _chave(v) not in atuais or (v[11], -v[1]) > (atuais[_chave(v)][11], -atuais[_chave(v)][1]):
            atuais[_chave(v)] = v
    guardadas = {_chave(o["v"]): o for o in antes if (hoje - date.fromisoformat(o["ultimo"])).days <= GUARDAR}
    for chave, v in atuais.items():
        r, o = regua_[v[0]], guardadas.get(chave)
        bom = r["barato"] and v[1] <= r["barato"]
        if o is None:
            if bom:
                guardadas[chave] = {"v": v, "comum": r["comum"], "barato": r["barato"], "primeiro": v[11], "ultimo": v[11],
                                    "agora": [v[1], v[11]], "estranho": estranho(v[1], r)}
            continue
        if v[11] >= o["agora"][1]:
            o["agora"] = [v[1], v[11]]
        if v[1] <= o["v"][1] * SUBIU:
            o["ultimo"] = max(o["ultimo"], v[11])
            if v[1] < o["v"][1]:
                o |= {"v": v, "comum": r["comum"] or o["comum"], "barato": r["barato"] or o["barato"]}
    return sorted(guardadas.values(), key=lambda o: (o["ultimo"], o["primeiro"]), reverse=True)


def situacao(o, hoje):
    """viva, subiu, sem_noticia ou data_passou."""
    if o["v"][2][:10] <= hoje.isoformat():
        return "data_passou"
    if o["agora"][0] > o["v"][1] * SUBIU:
        return "subiu"
    return "viva" if (hoje - date.fromisoformat(o["ultimo"])).days <= FRESCO else "sem_noticia"
