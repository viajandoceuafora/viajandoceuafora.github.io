"""Coleta da versão aberta: preço em dinheiro, ida e volta, de várias cidades de saída para o Brasil inteiro.

Uso: python aberta/coletar.py <pasta>
Grava, por cidade de saída: agora/ (o que a fonte tem neste momento, com a régua da rota), historico/ (o menor preço de
cada dia de achado, por destino e mês de ida) e oportunidades/ (as vivas e as que passaram; regras em aberta/regras.py).
Quem transforma isso nos arquivos do site é o aberta/publicar.py.
"""
import json
import os
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from aberta import ajuste, exterior, promocoes, regras  # noqa: E402
from nucleo import alvo, rede  # noqa: E402
from nucleo.aeroportos import cidade_de  # noqa: E402
from nucleo.arquivo import escrever  # noqa: E402
from nucleo.brasil import _paginas  # noqa: E402
from nucleo.coletor import POR_PAGINA, perguntar  # noqa: E402
from nucleo.descoberta import proximos_meses  # noqa: E402
from nucleo.fim_de_semana import horas_uteis  # noqa: E402
from nucleo.modelos import (FUSO, achado_em, chegadas_do_link, companhia_do_link, contar_noites,  # noqa: E402
                            trajeto_do_link, visto_em)

# saída -> (como perguntar à fonte, aeroportos de partida que valem)
SAIDAS = {"SAO": (("GRU", "CGH"), {"GRU", "CGH"}), "VCP": (("VCP",), {"VCP"}), "RIO": (("RIO",), {"GIG", "SDU"}),
          "BHZ": (("BHZ",), {"CNF", "PLU"}), "BSB": (("BSB",), {"BSB"}), "CWB": (("CWB",), {"CWB"}),
          "POA": (("POA",), {"POA"}), "FLN": (("FLN",), {"FLN"}), "GYN": (("GYN",), {"GYN"}), "SSA": (("SSA",), {"SSA"}),
          "REC": (("REC",), {"REC"}), "FOR": (("FOR",), {"FOR"})}
DESTINOS = "SAO RIO FLN NVT IGU POA SSA BPS MCZ REC NAT FOR CWB BHZ BSB GYN VIX JPA AJU SLZ BEL CGR IOS JJD MAO CGB".split()
MESES, NOITES, IDADE = 8, (1, 21), 7
HORAS_LA = 14         # entre 8h e 22h no destino: menos que isso não é viagem
POR_MES = 14          # opções guardadas por destino e mês, das mais baratas; os fins de semana vêm das mesmas
DIAS_DE_HISTORICO = 200
SP = {"SAO", "VCP"}


def _linha(i, saidas, hoje, ultimo_mes, tabela=None):
    """[destino, preço, ida, volta, pousa lá, pousa em casa, sai de, chega em, volta para, escalas, companhia, achado,
    vendedor, hora do achado, preço da fonte]

    O vendedor é a agência que deu o preço à fonte. A hora do achado é a de Brasília, quando o link a traz. Com a tabela
    de ajuste ligada (aberta/ajuste.py), o preço é o esperado no Google e o da fonte vai no fim; desligada, o último
    campo fica vazio. Bilhete em que a fonte diz uma companhia e o link outra não entra: em 25/12/2026 eram os preços
    mais distantes do Google (3 de 4 fora da régua)."""
    if not isinstance(i, dict) or i.get("trip_class") not in (None, 0) or i.get("origin_airport") not in saidas:
        return None
    preco, link = i.get("price"), "https://x" + str(i.get("link") or "")
    ida, volta = str(i.get("departure_at") or "")[:16], str(i.get("return_at") or "")[:16]
    cidade, achado = cidade_de(i.get("destination_airport"), i.get("destination")), achado_em(link)
    noites = contar_noites(ida, volta)
    if (isinstance(preco, bool) or not isinstance(preco, (int, float)) or preco < 120 or not cidade or not achado
            or (hoje - achado).days > IDADE or noites is None or not NOITES[0] <= noites <= NOITES[1]
            or ida[:10] <= hoje.isoformat() or ida[:7] > ultimo_mes):
        return None
    bom = alvo.em_reais(next(iter(saidas)), cidade.codigo)
    if cidade == cidade_de(next(iter(saidas))) or (bom and preco > 12 * bom):
        return None
    _, chega, volta_para = trajeto_do_link(link)
    la, casa = chegadas_do_link(link)
    uteis = horas_uteis(ida, volta, la)
    if uteis is not None and uteis < HORAS_LA:
        return None
    escalas = [t for t in (i.get("transfers"), i.get("return_transfers")) if isinstance(t, int)]
    # "direto" (0) só com ida e volta informadas como zero; um trecho só, sem conexão, é "não sabemos"
    cia, do_bilhete = str(i.get("airline") or ""), companhia_do_link(link)
    if do_bilhete and cia and ajuste.companhia(do_bilhete) != ajuste.companhia(cia):
        return None
    vendedor, hora = str(i.get("gate") or ""), visto_em(link)
    no_site, ajustado = ajuste.esperado(preco, do_bilhete or cia, vendedor, ajuste.tabela() if tabela is None else tabela)
    return [cidade.codigo, no_site, ida, volta, la, casa, i["origin_airport"], chega, volta_para,
            max(escalas) if len(escalas) == 2 or any(escalas) else None, cia, achado.isoformat(), vendedor,
            hora.astimezone(FUSO).isoformat(timespec="minutes")[:16] if hora else None, round(preco) if ajustado else None]


def _ordem(v):
    """O achado mais novo manda (pela hora, quando a fonte a traz); empatou, o mais barato."""
    return v[11], (v[13] if len(v) > 13 else None) or "", -v[1]


def coletar(saida, token, agora, baixar, dormir, dizer):
    """(linhas, falhas) de uma cidade de saída."""
    codigos, aeroportos = SAIDAS[saida]
    meses, hoje = proximos_meses(agora.date(), MESES), agora.date()
    eu = "SAO" if saida in SP else saida
    perguntas = [(c, None, m) for c in codigos for m in ("", *meses)] + [
        (c, d, "") for c in codigos for d in DESTINOS if d != eu]

    def responder(p):
        origem, destino, mes = p
        try:
            if destino is None:
                return _paginas(origem, mes, mes, token, baixar, dormir)
            return perguntar({"origin": origem, "destination": destino, "one_way": "false", "direct": "false",
                              "sorting": "price", "currency": "brl", "market": "br", "limit": POR_PAGINA, "page": 1},
                             token, baixar, dormir)
        except rede.ErroRede as erro:
            return erro
    with ThreadPoolExecutor(6) as fila:
        respostas = list(fila.map(responder, perguntas))
    erros = [r for r in respostas if isinstance(r, Exception)]
    vistas = {}
    for i in (i for r in respostas if not isinstance(r, Exception) for i in r):
        linha = _linha(i, aeroportos, hoje, meses[-1])
        if linha:
            chave = (linha[0], *linha[2:4], linha[6])  # mesmo destino, mesmos horários, mesmo aeroporto
            if chave not in vistas or _ordem(linha) > _ordem(vistas[chave]):
                vistas[chave] = linha
    dizer(f"{saida}: {len(vistas)} opções para {len({v[0] for v in vistas.values()})} cidades, {len(erros)} falhas"
          + (f" ({erros[0]})" if erros else ""))
    return sorted(vistas.values(), key=lambda v: (v[0], v[2], v[1])), len(erros), len(perguntas)


def _enxugar(linhas):
    """As mais baratas de cada destino e mês, com as de fim de semana (qui a seg, até 4 noites) contadas à parte."""
    grupos = {}
    for v in sorted(linhas, key=lambda v: v[1]):
        ida, volta = datetime.fromisoformat(v[2]), datetime.fromisoformat(v[3])
        curto = (volta.date() - ida.date()).days <= 4 and ida.weekday() in (3, 4, 5) and volta.weekday() in (6, 0, 1)
        grupos.setdefault((v[0], v[2][:7], curto), []).append(v)
    return sorted((v for g in grupos.values() for v in g[:POR_MES]), key=lambda v: (v[0], v[2], v[1]))


def historiar(antes, linhas, hoje):
    """{destino: {mês de ida: {dia do achado: menor preço}}}"""
    corte = (hoje - timedelta(days=DIAS_DE_HISTORICO)).isoformat()
    novo = {d: {m: {dia: p for dia, p in dias.items() if dia >= corte} for m, dias in meses.items()} for d, meses in antes.items()}
    for v in linhas:
        dias = novo.setdefault(v[0], {}).setdefault(v[2][:7], {})
        dias[v[11]] = min(v[1], dias.get(v[11], v[1]))
    return {d: {m: dict(sorted(dias.items())) for m, dias in sorted(meses.items()) if dias} for d, meses in sorted(novo.items())}


def _ler(caminho, padrao):
    try:
        return json.loads(caminho.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return padrao


def _json(dados):
    return json.dumps(dados, ensure_ascii=False, separators=(",", ":")) + "\n"


def main(pasta, saidas=None, baixar=rede.baixar, dormir=time.sleep, dizer=print):
    pasta, agora = Path(pasta), datetime.now(FUSO)
    token = os.environ.get("TRAVELPAYOUTS_TOKEN", "").strip()
    if not token:
        dizer("::error::falta o segredo TRAVELPAYOUTS_TOKEN no GitHub")
        return 1
    baixar, boas = rede.Teto(rede.Ritmo(baixar, dormir, prazo=420), 900), 0
    tabela = ajuste.tabela()
    if ajuste.ativa(tabela) and ajuste.vencida(tabela, agora.date()):
        dizer(f"::warning::A tabela de ajuste do preço tem mais de {ajuste.VALIDADE} dias: medir de novo (ferramentas/calibrar.py).")
    reguas = {}  # São Paulo vem primeiro na lista: é quem empresta a régua às cidades com poucos preços
    for saida in saidas or SAIDAS:
        linhas, falhas, feitas = coletar(saida, token, agora, baixar, dormir, dizer)
        if falhas > feitas / 4 or not linhas:
            dizer(f"::warning::{saida}: fiquei com os dados da rodada anterior.")
            reguas[saida] = _ler(pasta / "agora" / f"{saida}.json", {}).get("regua", {})
            continue
        boas += 1
        historico = pasta / "historico" / f"{saida}.json"
        vistos = historiar(_ler(historico, {}), linhas, agora.date())
        escrever(historico, _json(vistos))
        # com o ajuste ligado, os dias de antes estão em outra escala: não entram na régua
        regua = reguas[saida] = regras.emprestar(
            regras.regua(linhas, saida, ajuste.na_escala(vistos, tabela), agora.date()), saida, reguas)
        promocoes.conferir(regua, saida)
        escrever(pasta / "agora" / f"{saida}.json", _json({"em": agora.isoformat(timespec="minutes"), "regua": regua,
                                                           "opcoes": _enxugar(linhas)}))
        oportunidades = pasta / "oportunidades" / f"{saida}.json"
        antigas = [o for o in _ler(oportunidades, []) if ajuste.na_escala_de(o["ultimo"], tabela)]
        novas = regras.atualizar(antigas, linhas, regua, agora.date())
        escrever(oportunidades, _json(novas))
        vivas = sum(regras.situacao(o, agora.date()) == "viva" for o in novas)
        dizer(f"{saida}: {vivas} oportunidades vivas, {len(novas) - vivas} passadas.")
    if not saidas:
        try:
            exterior.coletar(pasta, token, agora, baixar, dormir, dizer)
        except Exception as erro:  # o exterior é extra: não derruba o Brasil
            dizer(f"::warning::Exterior: {type(erro).__name__}")
    dizer(f"{boas} saídas atualizadas, {baixar.feitas} chamadas.")
    return 0 if boas else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2:]))
