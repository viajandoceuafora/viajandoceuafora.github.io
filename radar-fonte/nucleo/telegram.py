"""Conversa com o bot do Telegram."""
import json

from nucleo import rede
from nucleo.rede import ErroRede

POR_PAGINA = 100
PAGINAS = 10


def _chamar(metodo, token, corpo, baixar):
    resposta = baixar(f"https://api.telegram.org/bot{token}/{metodo}",
                      {"Content-Type": "application/json"}, dados=json.dumps(corpo).encode())
    try:
        dados = json.loads(resposta)
        return dados if dados["ok"] is True else None
    except (ValueError, KeyError, TypeError):
        return None


def enviar(texto, token, chat_id, baixar=rede.baixar, html=False):
    corpo = {"chat_id": chat_id, "text": texto, "link_preview_options": {"is_disabled": True}}
    if html:
        corpo["parse_mode"] = "HTML"
    if _chamar("sendMessage", token, corpo, baixar) is None:
        raise ErroRede("o Telegram não aceitou a mensagem")


def atualizacoes(token, ultima, baixar=rede.baixar):
    """Mensagens que chegaram ao bot depois da `ultima`. O Telegram guarda por até 24 horas."""
    recebidas = []
    for _ in range(PAGINAS):
        corpo = {"limit": POR_PAGINA, "allowed_updates": ["message"]}
        if ultima:
            corpo["offset"] = ultima + 1
        pagina = (_chamar("getUpdates", token, corpo, baixar) or {}).get("result")
        if not isinstance(pagina, list):
            raise ErroRede("o Telegram não devolveu as mensagens do bot")
        recebidas += pagina
        if len(pagina) < POR_PAGINA:
            break
        ultima = pagina[-1]["update_id"]
    return recebidas
