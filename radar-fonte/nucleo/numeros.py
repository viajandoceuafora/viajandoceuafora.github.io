"""Números no formato brasileiro."""
import math
import re


def ler_numero(texto):
    """Aceita 1.234,56, 10.000 (dez mil), 17,5 e 17.5."""
    t = str(texto).replace("R$", "").strip()
    if "," in t or re.fullmatch(r"\d{1,3}(\.\d{3})+", t):
        t = t.replace(".", "").replace(",", ".")
    try:
        valor = float(t)
    except ValueError:
        valor = math.nan
    if not math.isfinite(valor):
        raise ValueError(f"não entendi o número: {texto!r}")
    return valor


def reais_curto(valor):
    """Sem os centavos quando eles são zero: R$ 438 em vez de R$ 438,00."""
    return reais(valor).removesuffix(",00")


def reais(valor):
    texto = f"{abs(valor):,.2f}".translate(str.maketrans(",.", ".,"))
    return ("-" if valor < 0 else "") + "R$ " + texto
