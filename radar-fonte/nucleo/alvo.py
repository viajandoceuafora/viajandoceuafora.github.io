"""O preço que merece interromper alguém. "Menos caro que o resto" não é oportunidade.

Alvos de ida e volta, por pessoa, com taxas, saindo de uma capital. Vieram de compras reais. Conferido com a promoção de 12/12/2026 no Melhores Destinos, saindo de São
Paulo: Florianópolis R$ 313, Porto Alegre R$ 334. As outras distâncias são interpolação: ajuste aqui quando houver mais compras.
"""
from nucleo.aeroportos import distancia

# (até quantos km, reais, milhas Smiles ou Azul)
ALVOS = ((600, 320, 10_000), (1_000, 360, 14_000), (1_500, 500, 24_000), (2_200, 600, 28_000), (9_999, 700, 30_000))
# Mil milhas LATAM Pass valem mais (cerca de R$ 26, contra R$ 13 a R$ 16 de Smiles e Azul): o alvo é menor.
PESO = {"LATAM Pass": 0.75}


def _alvo(origem, destino):
    km = distancia(origem, destino)
    return None if km is None else next(a for a in ALVOS if km <= a[0])


def em_reais(origem, destino):
    a = _alvo(origem, destino)
    return a and a[1]


def em_milhas(origem, destino, programa):
    a = _alvo(origem, destino)
    return a and int(a[2] * PESO.get(programa, 1))
