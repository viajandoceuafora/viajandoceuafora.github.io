"""Monta os arquivos que o site aberto lê. Uso: python aberta/publicar.py <pasta do branch aberta> <pasta do site>

Copia aberta/site/ e grava dados/<ORIGEM>.json. Uma linha de preço é [preço, ida, volta, pousa lá, pousa em casa, sai de, chega em, volta para,
escalas, dia do achado, dias de trabalho perdidos, feriado, preço estranho,
companhia, hora do achado (Brasília, AAAA-MM-DDTHH:MM, ou vazio), 1 se o preço é a estimativa do Google (aberta/ajuste.py)].
Com o ajuste ligado, o arquivo traz também "aj": o dia da medição que deu os fatores.
"""
import json
import shutil
import sys
from datetime import date, datetime, timedelta
from functools import cache
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from aberta import ajuste, exterior, regras, trechos  # noqa: E402
from nucleo.aeroportos import cidades  # noqa: E402
from nucleo.fim_de_semana import feriados, folga  # noqa: E402
from aberta.coletar import SAIDAS, _json, _ler  # noqa: E402

LONGA = 8       # horas da decolagem ao pouso: não é oportunidade
POR_GRUPO = 9   # preços por destino, mês e tipo de viagem
PASSADAS = 150
DESTINOS_FERIADO = 12
VALE = 1        # dias: preço visto há mais tempo não vai para o site; serve só para a régua
CONFERIDOS = Path(__file__).resolve().parent.parent / "conferidos.json"  # opcional
VETO_DIAS = 3   # o veto vale no dia em que foi feito e nos dois seguintes


def _horas(de, ate):
    return (datetime.fromisoformat(ate) - datetime.fromisoformat(de)).total_seconds() / 3600 if de and ate else 0


@cache
def _anac():
    return _ler(Path(__file__).parent / "referencia" / "voos.json", {})


def _voos(saida, destino):
    """Quem voa direto e quando os aviões vão mais vazios: movimento da Anac de jan/2025 a nov/2026, nos dois sentidos.
    O mês só aparece se a diferença for de 8 pontos ou mais. Avião vazio não é prova de preço baixo: não dizer isso."""
    r = _anac().get(saida, {}).get(destino)
    if not r:
        return {}
    m = sorted((p, int(k)) for k, p in (r["m"] or {}).items())
    extremos = [m[0][1], m[0][0], m[-1][1], m[-1][0]] if m and m[-1][0] - m[0][0] >= 8 else None
    return {"a": [r["e"], round(r["v"] / 30), extremos]}


def longa(v):
    return max(_horas(v[2], v[4]), _horas(v[3], v[5])) >= LONGA


def ler_vetos(saida, hoje):
    """Ofertas que a conferência mandou tirar: {(destino, ida, volta): maior preço vetado}.
    Arquivo ausente ou quebrado não derruba a publicação; linha quebrada é ignorada."""
    vetos = {}
    try:
        if not CONFERIDOS.exists():
            return vetos
        for x in json.loads(CONFERIDOS.read_text(encoding="utf-8"))["vetos"]:
            try:
                if x["saida"] != saida or not -1 <= (hoje - date.fromisoformat(x["data"])).days < VETO_DIAS:
                    continue
                chave = x["destino"], date.fromisoformat(x["ida"]).isoformat(), date.fromisoformat(x["volta"]).isoformat()
                vetos[chave] = max(int(x["preco"]), vetos.get(chave, 0))
            except (KeyError, TypeError, ValueError, OverflowError):
                print("::warning::conferidos.json: linha ignorada")
    except (OSError, ValueError, KeyError, TypeError, RecursionError) as erro:
        print(f"::warning::conferidos.json ignorado: {type(erro).__name__}")
    return vetos


def vetada(v, vetos):
    teto = vetos.get((v[0], v[2][:10], v[3][:10]))
    da_fonte = v[14] if len(v) > 14 else None  # o veto foi medido contra o preço da fonte, não contra o ajustado
    return teto is not None and (da_fonte or v[1]) <= teto


def linha(v, saida, estranho=False):
    faltas, festa = regras.dias_de_trabalho(v, saida)
    hora, da_fonte = (v[13], v[14]) if len(v) > 14 else (None, None)
    return [v[1], v[2], v[3], v[4], v[5], v[6], v[7], v[8], v[9], v[11], faltas, festa, int(estranho), v[10], hora,
            int(da_fonte is not None)]


def sem_conexao_suspeita(opcoes):
    """Onde há voo direto, tira a conexão que aparece mais barata que ele.

    Em 25/12/2026 um R$ 201 com conexão (direto a partir de R$ 322) não existia no Google Voos.
    """
    direto = {}
    for v in opcoes:
        if not v[9]:
            direto[v[0]] = min(v[1], direto.get(v[0], v[1]))
    return [v for v in opcoes if not v[9] or v[0] not in direto or v[1] >= direto[v[0]]]


def suspeitas(opcoes):
    """(o que o histórico e os "já passaram" não podem repetir): {destino: menor direto} e {(destino, mês) com conexão suspeita}.

    O histórico guarda só o menor preço do dia, sem dizer se era direto: nesses meses, o que fica mais de 10% abaixo do
    direto de hoje não é mostrado como "já vimos mais barato".
    """
    direto = {}
    for v in opcoes:
        if not v[9]:
            direto[v[0]] = min(v[1], direto.get(v[0], v[1]))
    boas = sem_conexao_suspeita(opcoes)
    return direto, {(v[0], v[2][:7]) for v in opcoes if v not in boas}


def datas_de_feriado(saida, hoje):
    """Os feriados até o fim do ano que vem, com os dias livres que cada um dá. Os de São Paulo só valem para quem sai de lá."""
    ano = (hoje + timedelta(days=200)).year
    dias = {d: n for a in range(hoje.year, ano + 1) for d, n in feriados(a).items() if hoje < d <= date(ano, 12, 31)}
    saida_de = {"aniversário de São Paulo (só na capital)": ("SAO",), "9 de Julho (só no estado de SP)": ("SAO", "VCP")}
    lista = []
    for d, nome in sorted(dias.items()):
        if saida not in saida_de.get(nome, (saida,)):
            continue
        nome = nome.split(" (")[0]
        if lista and lista[-1]["n"] == nome:  # os dois dias do Carnaval
            lista[-1]["dias"].append(d)
            continue
        lista.append({"n": nome, "dias": [d], "fac": "facultativo" in dias[d]})
    for f in lista:
        d = f["dias"][0]
        sabado = d + timedelta(days={0: -2, 1: -3, 3: 2, 4: 1, 5: 0, 6: -1}.get(d.weekday(), 0))
        livre = folga(sabado) if d.weekday() not in (2, 5, 6) else None
        f["i"], f["f"] = (livre.inicio, livre.fim) if livre else (d, d)
    return lista


def nos_feriados(opcoes, saida, hoje, regua):
    """O menor preço por destino em cada feriado, tirado de todos os preços frescos (antes do corte por mês)."""
    um = timedelta(days=1)
    frescas = [v for v in opcoes if v[2][:10] > hoje.isoformat() and (hoje - date.fromisoformat(v[11])).days <= VALE
               and not longa(v) and not regras.estranho(v[1], regua.get(v[0], {}))]
    saem = []
    for f in datas_de_feriado(saida, hoje):
        melhor = {}
        for v in frescas:
            ida, volta = date.fromisoformat(v[2][:10]), date.fromisoformat(v[3][:10])
            if not (ida <= f["dias"][-1] and volta >= f["dias"][0]):
                continue
            if f["i"] != f["f"]:  # folga esticada: no máximo um dia para cada lado
                if ida < f["i"] - um or volta > f["f"] + um:
                    continue
            elif (volta - ida).days > 4:
                continue
            chave = (len(regras.dias_de_trabalho(v, saida)[0]) > 1, v[1])
            if v[0] not in melhor or chave < melhor[v[0]][0]:
                melhor[v[0]] = chave, v
        escolhidas = [v for _, v in sorted(melhor.values(), key=lambda x: x[0])][:DESTINOS_FERIADO]
        saem.append(({"n": f["n"], "d": f["dias"][0].isoformat(), "i": f["i"].isoformat(), "f": f["f"].isoformat(), "fac": int(f["fac"])} | ({"d2": f["dias"][-1].isoformat()} if len(f["dias"]) > 1 else {}), escolhidas))
    return saem


def por_dia_fora(fora, pasta):
    """Exterior: junta o menor preço (e o menor direto) de cada dia de ida, para o calendário e o filtro."""
    dados = _ler(Path(pasta) / "exterior" / "SAO.json", {"d": {}})
    hoje = date.fromisoformat(fora["em"][:10])
    for destino, x in fora["d"].items():
        vistos, mais = set(), []
        for v in sorted(dados["d"].get(destino, {}).get("op", [])):
            if v[1][:10] <= hoje.isoformat() or (hoje - date.fromisoformat(v[6])).days > exterior.VALE:
                continue
            chaves = {(v[1][:10], False)} | ({(v[1][:10], True)} if v[3] == 0 else set())
            if chaves - vistos:
                mais.append(v)
            vistos |= chaves
        x["op"] = sorted(x["op"] + [v for v in mais if v not in x["op"]])


def montar(pasta, saida, hoje):
    agora = _ler(pasta / "agora" / f"{saida}.json", None)
    if not agora:
        return None
    tabela = ajuste.tabela()
    guardado = _ler(pasta / "historico" / f"{saida}.json", {})
    historico = ajuste.na_escala(guardado, tabela)  # o de antes do ajuste é outra escala
    vetos = ler_vetos(saida, hoje)
    # o veto vem depois: a conexão suspeita se mede contra todo voo direto, mesmo o vetado
    meses_suspeitos = suspeitas(agora["opcoes"])[1]
    direto = suspeitas([v for v in agora["opcoes"] if not vetada(v, vetos)])[0]  # o direto vetado não serve de medida
    boas = sem_conexao_suspeita(agora["opcoes"])
    escondidos = {(v[0], v[2][:7], v[1]) for v in agora["opcoes"] if v not in boas}  # o que não é oferta não vira "já vimos"
    baixo = lambda destino, preco: destino in direto and preco < 0.9 * direto[destino]
    agora["opcoes"] = [v for v in sem_conexao_suspeita(agora["opcoes"]) if not vetada(v, vetos)]
    no_historico = escondidos | {(destino, ida[:7], preco) for (destino, ida, _), preco in vetos.items()}
    destinos, grupos, com_preco = {}, {}, set()
    for v in sorted(agora["opcoes"], key=lambda v: v[1]):
        if v[2][:10] <= hoje.isoformat() or (hoje - date.fromisoformat(v[11])).days > VALE:
            continue
        noites = (date.fromisoformat(v[3][:10]) - date.fromisoformat(v[2][:10])).days
        grupo = v[0], v[2][:7], 0 if noites <= 4 else 1 if noites <= 6 else 2
        grupos[grupo] = grupos.get(grupo, 0) + 1
        estranho = regras.estranho(v[1], agora["regua"].get(v[0], {}))
        # além dos mais baratos, vai o menor de cada dia de ida (e o menor direto): o calendário e os filtros precisam dele
        curta = grupo[2] == 0 and len(regras.dias_de_trabalho(v, saida)[0]) <= 1
        dia = v[0], v[2][:10], grupo[2], curta, estranho
        chaves = {(dia, False)} | ({(dia, True)} if v[9] == 0 else set())
        novas = chaves - com_preco
        com_preco |= chaves
        if grupos[grupo] > POR_GRUPO and not novas:
            continue
        destinos.setdefault(v[0], {"op": []})["op"].append(linha(v, saida, estranho))
    fer = []
    diretos = {f["d"]: e for f, e in nos_feriados([v for v in agora["opcoes"] if v[9] == 0], saida, hoje, agora["regua"])}

    def no_feriado(escolhidas):
        linhas = []
        for v in escolhidas:
            nova = linha(v, saida)
            op = destinos.setdefault(v[0], {"op": []})["op"]
            if nova not in op:  # a tela do destino precisa achar estas datas
                op.append(nova)
            linhas.append([v[0], nova])
        return linhas

    for f, escolhidas in nos_feriados(agora["opcoes"], saida, hoje, agora["regua"]):
        fer.append(f | {"op": no_feriado(escolhidas), "od": no_feriado(diretos.get(f["d"], []))})
    for codigo, d in destinos.items():
        r, dias = agora["regua"].get(codigo, {}), {}
        minimo = regras.piso(r)  # preço estranho não vira "já esteve melhor"
        for mes, meses in historico.get(codigo, {}).items():
            for dia, preco in meses.items():
                if preco < minimo or (codigo, mes, preco) in no_historico or (codigo, mes) in meses_suspeitos and baixo(codigo, preco):
                    continue
                dias[dia] = min(preco, dias.get(dia, preco))
        d |= {"n": r.get("n", 0), "c": r.get("comum"), "b": r.get("barato"), "h": sorted(dias.items())} | ({"x": 1} if r.get("contrario") else {}) | ({"m": r["promo"]} if r.get("promo") else {}) | _voos(saida, codigo)
    na_fonte = {regras._chave(v) for v in agora["opcoes"]}
    vivas, foi = [], []
    for o in _ler(pasta / "oportunidades" / f"{saida}.json", []):
        if not ajuste.na_escala_de(o["ultimo"], tabela):  # o mesmo corte do coletor: antes do ajuste é outra escala
            continue
        if longa(o["v"]) or vetada(o["v"], vetos):
            continue
        if o["v"][9] and baixo(o["v"][0], o["v"][1]):  # conexão bem abaixo do direto: não é, nem foi, oportunidade
            continue
        s = regras.situacao(o, hoje)
        if s == "viva" and regras._chave(o["v"]) not in na_fonte:  # a fonte já não traz estas datas
            s = "sem_noticia"
        limite = agora["regua"].get(o["v"][0], {}).get("barato")
        if not limite or o["v"][1] > limite:  # não passa mais na régua: não é, nem foi, oportunidade
            continue
        item = {"d": o["v"][0], "v": linha(o["v"], saida, regras.estranho(o["v"][1], agora["regua"][o["v"][0]])), "c": o["comum"], "b": o["barato"], "s": s, "p": o["primeiro"],
                "u": o["ultimo"], "a": o["agora"]}
        if s == "viva":  # o que se mostra ao lado do preço é a régua de hoje, não a do dia do achado
            item |= {"c": agora["regua"][o["v"][0]].get("comum"), "b": limite}
        (vivas if s == "viva" else foi).append(item)
    dias = [dia for d in guardado.values() for m in d.values() for dia in m]  # desde quando o radar olha, mesmo o que saiu da régua
    return ({"em": agora["em"], "desde": min(dias, default=agora["em"][:10]), "d": destinos, "vivas": vivas, "foi": foi[:PASSADAS], "fer": fer}
            | ({"aj": tabela.get("medido_em")} if ajuste.ativa(tabela) else {}))


def main(pasta, site):
    pasta, hoje, feitas = Path(pasta), None, 0
    for saida in SAIDAS:
        bruto = _ler(pasta / "agora" / f"{saida}.json", None)
        if not bruto:
            continue
        hoje = date.fromisoformat(bruto["em"][:10])
        dados = montar(pasta, saida, hoje)
        texto = _json(dados)
        for proibido in ("seats.aero", "aviasales", "smiles", "http"):
            if proibido in texto.lower():
                raise SystemExit(f"{saida}: não era para aparecer {proibido}")
        destino = Path(site) / "dados" / f"{saida}.json"
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_text(texto, encoding="utf-8")
        feitas += 1
        print(f"{saida}: {len(texto) // 1024} KB, {len(dados['d'])} destinos, {len(dados['vivas'])} vivas, {len(dados['foi'])} passadas")
    fora = exterior.montar(pasta)
    if fora:
        por_dia_fora(fora, pasta)
        (Path(site) / "dados" / "EXT.json").write_text(_json(fora), encoding="utf-8")
        print("Exterior:", ", ".join(f"{d} {x['op'][0][0]}" for d, x in fora["d"].items()))
    trechos.buscar(pasta)
    separar, tela = trechos.montar(pasta), Path(site) / "dados" / "TRECHOS.json"
    if separar:
        tela.write_text(_json(separar), encoding="utf-8")
        print("Vale separar:", ", ".join(f"{e} {sum(x['s'] == e for x in separar['d'].values())}" for e in ("compensa", "confirmar", "nao_compensa", "sem_dados")))
    else:
        tela.unlink(missing_ok=True)  # sem coleta recente, a tela sai do ar
    aqui = Path(__file__).resolve().parent / "site"
    if not aqui.exists():  # na cópia pública a página já está no ar: só os preços mudam
        return 0 if feitas else 1
    nomes = {c.codigo: [c.nome, c.uf] for c in cidades().values()}
    pagina = (aqui / "index.html").read_text(encoding="utf-8").replace("__CIDADES__", json.dumps(nomes, ensure_ascii=False, separators=(",", ":")))
    (Path(site) / "index.html").write_text(pagina, encoding="utf-8")
    shutil.copytree(aqui, site, dirs_exist_ok=True, ignore=shutil.ignore_patterns("index.html"))
    from ferramentas import fotos_faltando  # aqui dentro: a cópia pública não tem a pasta ferramentas
    faltam = fotos_faltando.sem_foto(fotos_faltando.publicados(Path(site) / "dados"))
    if faltam:  # não trava a publicação: a página põe o desenho com o nome
        print(f"::warning::{len(faltam)} destinos sem foto: {' '.join(faltam)}")
    if not (Path(site) / "promocoes.json").exists():
        (Path(site) / "promocoes.json").write_text('{"promocoes":[]}', encoding="utf-8")
    return 0 if feitas else 1


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:3]))
