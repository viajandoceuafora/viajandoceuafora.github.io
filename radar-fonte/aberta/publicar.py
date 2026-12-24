"""Monta os arquivos que o site aberto lê. Uso: python aberta/publicar.py <pasta do branch aberta> <pasta do site>

Copia aberta/site/ e grava dados/<ORIGEM>.json. Uma linha de preço é [preço, ida, volta, pousa lá, pousa em casa, sai de, chega em, volta para,
escalas, dia do achado, dias de trabalho perdidos, feriado, preço estranho,
companhia].
"""
import json
import shutil
import sys
from datetime import date, datetime
from functools import cache
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from aberta import exterior, regras  # noqa: E402
from nucleo.aeroportos import cidades  # noqa: E402
from aberta.coletar import SAIDAS, _json, _ler  # noqa: E402

LONGA = 8       # horas da decolagem ao pouso: não é oportunidade
POR_GRUPO = 9   # preços por destino, mês e tipo de viagem
PASSADAS = 150
VALE = 1        # dias: preço visto há mais tempo não vai para o site; serve só para a régua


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


def linha(v, saida, estranho=False):
    faltas, festa = regras.dias_de_trabalho(v, saida)
    return [v[1], v[2], v[3], v[4], v[5], v[6], v[7], v[8], v[9], v[11], faltas, festa, int(estranho), v[10]]


def montar(pasta, saida, hoje):
    agora = _ler(pasta / "agora" / f"{saida}.json", None)
    if not agora:
        return None
    historico = _ler(pasta / "historico" / f"{saida}.json", {})
    destinos, grupos = {}, {}
    for v in sorted(agora["opcoes"], key=lambda v: v[1]):
        if v[2][:10] <= hoje.isoformat() or (hoje - date.fromisoformat(v[11])).days > VALE:
            continue
        noites = (date.fromisoformat(v[3][:10]) - date.fromisoformat(v[2][:10])).days
        grupo = v[0], v[2][:7], 0 if noites <= 4 else 1 if noites <= 6 else 2
        grupos[grupo] = grupos.get(grupo, 0) + 1
        if grupos[grupo] > POR_GRUPO:
            continue
        destinos.setdefault(v[0], {"op": []})["op"].append(linha(v, saida, regras.estranho(v[1], agora["regua"].get(v[0], {}))))
    for codigo, d in destinos.items():
        r, dias = agora["regua"].get(codigo, {}), {}
        minimo = regras.piso(r)  # preço estranho não vira "já esteve melhor"
        for meses in historico.get(codigo, {}).values():
            for dia, preco in meses.items():
                if preco < minimo:
                    continue
                dias[dia] = min(preco, dias.get(dia, preco))
        d |= {"n": r.get("n", 0), "c": r.get("comum"), "b": r.get("barato"), "h": sorted(dias.items())} | ({"x": 1} if r.get("contrario") else {}) | ({"m": r["promo"]} if r.get("promo") else {}) | _voos(saida, codigo)
    na_fonte = {regras._chave(v) for v in agora["opcoes"]}
    vivas, foi = [], []
    for o in _ler(pasta / "oportunidades" / f"{saida}.json", []):
        if longa(o["v"]):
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
    dias = [dia for d in historico.values() for m in d.values() for dia in m]
    return {"em": agora["em"], "desde": min(dias, default=None), "d": destinos, "vivas": vivas, "foi": foi[:PASSADAS]}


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
        (Path(site) / "dados" / "EXT.json").write_text(_json(fora), encoding="utf-8")
        print("Exterior:", ", ".join(f"{d} {x['op'][0][0]}" for d, x in fora["d"].items()))
    aqui = Path(__file__).resolve().parent / "site"
    if not aqui.exists():  # na cópia pública a página já está no ar: só os preços mudam
        return 0 if feitas else 1
    nomes = {c.codigo: [c.nome, c.uf] for c in cidades().values()}
    pagina = (aqui / "index.html").read_text(encoding="utf-8").replace("__CIDADES__", json.dumps(nomes, ensure_ascii=False, separators=(",", ":")))
    (Path(site) / "index.html").write_text(pagina, encoding="utf-8")
    shutil.copytree(aqui, site, dirs_exist_ok=True, ignore=shutil.ignore_patterns("index.html"))
    if not (Path(site) / "promocoes.json").exists():
        (Path(site) / "promocoes.json").write_text('{"promocoes":[]}', encoding="utf-8")
    return 0 if feitas else 1


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:3]))
