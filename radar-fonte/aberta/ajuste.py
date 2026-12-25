"""O preço esperado no Google Voos, a partir do preço que a fonte guarda.

A fonte (cache da Aviasales) traz o menor preço entre agências que quase nunca são as do Google. Medido em 25/12/2026,
em 58 preços: o erro não depende da idade do achado nem da antecedência; depende da companhia e do vendedor. LATAM na
agência Tickets sai 5% abaixo do Google, GOL na Trip.com 5%, Azul 15% em qualquer agência; GOL na Kiwi bate.

A tabela (aberta/referencia/ajuste-preco.json) guarda o fator mediano de cada companhia e vendedor e é refeita por
ferramentas/calibrar.py a cada medição. Ela só traz fatores (números como 1.05): nenhum preço do Google sai daqui.
Com "ativo": false, nada muda: o preço do site é o da fonte.
"""
import json
from datetime import date
from functools import cache
from pathlib import Path

ARQUIVO = Path(__file__).resolve().parent / "referencia" / "ajuste-preco.json"
VALIDADE = 21          # dias: depois disso, a tabela pede medição nova (o coletor avisa no log)
TETO = (0.90, 1.30)    # fator fora disto é erro de medição, não ajuste
MESMA = {"JJ": "LA"}   # códigos que são a mesma companhia


def companhia(codigo):
    return MESMA.get(codigo, codigo) or ""


@cache
def _ler(caminho):
    try:
        tabela = json.loads(Path(caminho).read_text(encoding="utf-8"))
        return tabela if isinstance(tabela.get("fatores"), dict) else {}
    except (OSError, ValueError, AttributeError):
        return {}


def tabela(caminho=ARQUIVO):
    return _ler(str(caminho))


def ativa(t):
    return bool(t and t.get("ativo") is True and t.get("fatores"))


def vencida(t, hoje):
    try:
        return (hoje - date.fromisoformat(t["medido_em"])).days > VALIDADE
    except (KeyError, TypeError, ValueError):
        return True


def fator(t, cia, vendedor):
    """O fator da companhia nesse vendedor; sem medida dele, o da companhia ("*"); sem nenhum, None."""
    da_cia = (t.get("fatores") or {}).get(companhia(cia)) or {}
    f = da_cia.get(vendedor or "", da_cia.get("*"))
    return f if isinstance(f, (int, float)) and not isinstance(f, bool) and TETO[0] <= f <= TETO[1] else None


def esperado(preco, cia, vendedor, t):
    """(preço esperado no Google, se foi ajustado). Tabela desligada ou companhia sem medida: o preço da fonte."""
    f = fator(t, cia, vendedor) if ativa(t) else None
    return (round(preco * f), True) if f else (round(preco), False)


def na_escala_de(dia, t):
    """O dia (AAAA-MM-DD) já está na escala do ajuste? Sem ajuste ligado, todo dia está."""
    return not ativa(t) or not t.get("ativo_desde") or dia >= t["ativo_desde"]


def na_escala(historico, t):
    """O histórico {destino: {mês: {dia: preço}}} sem os dias anteriores ao ajuste, que estão na escala da fonte."""
    if not ativa(t) or not t.get("ativo_desde"):
        return historico
    return {d: {m: {dia: p for dia, p in dias.items() if dia >= t["ativo_desde"]} for m, dias in meses.items()}
            for d, meses in historico.items()}
