"""Avisa no canal público do Telegram quando aparece uma oportunidade. Uso: python aberta/canal.py <pasta do branch aberta>

Desligado até existir a variável TELEGRAM_CANAL (o @ do canal, com o bot do radar como administrador): sem ela, só mostra o
que mandaria. Não guarda nada de quem segue o canal.
"""
import html
import os
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from aberta import regras  # noqa: E402
from aberta.coletar import SAIDAS, _json, _ler  # noqa: E402
from aberta.publicar import ler_vetos, longa, vetada  # noqa: E402
from nucleo import rede, telegram  # noqa: E402
from nucleo.aeroportos import cidades  # noqa: E402
from nucleo.modelos import FUSO  # noqa: E402

SITE = "https://viajandoceuafora.com.br/radar/"
POR_DIA, DE_NOVO, CAIU = 4, 7, 0.9   # avisos por dia; dias até repetir uma rota; ou antes, se cair 10%
HORAS = range(8, 22)
MESES = "jan fev mar abr mai jun jul ago set out nov dez".split()
SEMANA = "seg ter qua qui sex sáb dom".split()


def _nome(codigo):
    return "Campinas" if codigo == "VCP" else next((c.nome for c in cidades().values() if c.codigo == codigo), codigo)


def _dia(texto):
    d = date.fromisoformat(texto[:10])
    return f"{SEMANA[d.weekday()]}, {d.day} {MESES[d.month - 1]}"


def texto(saida, o):
    v, faltas = o["v"], regras.dias_de_trabalho(o["v"], saida)[0]
    preco = f"R$ {v[1]:,}".replace(",", ".")
    trabalho = f"Precisa faltar {len(faltas)} {'dia' if len(faltas) == 1 else 'dias'} no trabalho" if faltas else "Sem faltar no trabalho"
    linhas = [f"✈️ <b>{html.escape(_nome(saida))} a {html.escape(_nome(v[0]))} por {preco}</b>", "Estimativa nossa do preço no Google, ida e volta, por pessoa" if len(v) > 14 and v[14] else "Ida e volta, por pessoa", "",
              f"{_dia(v[2])} a {_dia(v[3])}", trabalho,
              (f"O menor preço de um mês típico é R$ {o['comum']:,}" if o["comum"] else f"Preço de promoção nesta rota: até R$ {o['barato']:,}").replace(",", ".")]
    if v[7] == "VCP" and v[0] == "SAO":
        linhas.append("Atenção: chega em Viracopos, em Campinas")
    return "\n".join([*linhas, "", f'<a href="{SITE}?de={saida}#d-{v[0]}">Ver no radar e conferir</a>', "Preço muda rápido: vale o da hora da compra."])


def escolher(pasta, estado, agora):
    """[(saida, oportunidade)]: uma por rota, das que mais fogem do costume, sem repetir o que já saiu."""
    hoje, candidatas = agora.date(), {}
    for saida in SAIDAS:
        atual = _ler(pasta / "agora" / f"{saida}.json", {})
        vetos = ler_vetos(saida, hoje)
        na_fonte = {(*regras._chave(v), v[1]) for v in atual.get("opcoes", [])}
        for o in _ler(pasta / "oportunidades" / f"{saida}.json", []):
            v, r = o["v"], atual.get("regua", {}).get(o["v"][0], {})
            faltas = regras.dias_de_trabalho(v, saida)[0]
            if (not r.get("barato") or v[1] > r["barato"] or regras.estranho(v[1], r) or o["estranho"] or longa(v) or vetada(v, vetos) or len(faltas) > 5
                    or (*regras._chave(v), v[1]) not in na_fonte or (hoje - date.fromisoformat(o["ultimo"])).days > 1):
                continue
            antes = estado.get(f"{saida}-{v[0]}")
            if antes and (hoje - date.fromisoformat(antes["dia"])).days < DE_NOVO and v[1] > antes["preco"] * CAIU:
                continue
            nota = v[1] / (r["comum"] or r["barato"] / regras.ABAIXO) + len(faltas) * 0.02
            o = o | {"comum": r["comum"], "barato": r["barato"]}
            if (saida, v[0]) not in candidatas or nota < candidatas[saida, v[0]][0]:
                candidatas[saida, v[0]] = nota, saida, o
    resta = POR_DIA - sum(x["dia"] == hoje.isoformat() for x in estado.values())
    return [(s, o) for _, s, o in sorted(candidatas.values(), key=lambda c: c[0])[:max(0, resta)]]


def main(pasta, ambiente=os.environ, agora=None, baixar=rede.baixar, dizer=print):
    pasta, agora = Path(pasta), agora or datetime.now(FUSO)
    canal, token = ambiente.get("TELEGRAM_CANAL", "").strip(), ambiente.get("TELEGRAM_BOT_TOKEN", "").strip()
    arquivo, erros = pasta / "canal.json", 0
    estado = {k: x for k, x in _ler(arquivo, {}).items() if agora.date() - date.fromisoformat(x["dia"]) < timedelta(days=30)}
    if agora.hour not in HORAS:
        dizer("Canal: fora do horário, das 8h às 21h.")
        return 0
    for saida, o in escolher(pasta, estado, agora):
        if not (canal and token):
            dizer(f"Canal desligado. Mandaria:\n{texto(saida, o)}\n")
            continue
        try:
            telegram.enviar(texto(saida, o), token, canal, baixar, html=True)
        except rede.ErroRede as erro:
            dizer(f"::warning::Canal: não enviei, {erro}")
            erros += 1
            break
        estado[f"{saida}-{o['v'][0]}"] = {"dia": agora.date().isoformat(), "preco": o["v"][1]}
        arquivo.write_text(_json(estado), encoding="utf-8")
        dizer(f"Canal: avisei {saida} a {o['v'][0]}.")
    return 1 if erros else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
