"""Único ponto que fala com a internet. Os erros nunca mostram a URL nem os cabeçalhos."""
import time
import urllib.error
import urllib.request
from collections import deque
from threading import Lock
from urllib.parse import urlsplit

LIMITE_BYTES = 5_000_000


class ErroRede(Exception):
    def __init__(self, mensagem, vale_repetir=False, codigo=None):
        super().__init__(mensagem)
        self.vale_repetir = vale_repetir
        self.codigo = codigo  # código HTTP, quando o site respondeu


class LimiteAtingido(ErroRede):
    """O radar parou por conta própria: acabaram as chamadas ou o tempo da rodada."""


class Teto:
    """Envolve `baixar` e recusa o que passar do número de chamadas, contando as repetições."""

    def __init__(self, baixar, maximo):
        self.baixar, self.maximo, self.feitas, self.vez = baixar, maximo, 0, Lock()

    def __call__(self, *args, **extra):
        with self.vez:  # a varredura do Brasil faz chamadas em paralelo
            if self.feitas >= self.maximo:
                raise LimiteAtingido("teto de chamadas atingido")
            self.feitas += 1
        return self.baixar(*args, **extra)


class Ritmo:
    """Envolve `baixar`: no máximo POR_MINUTO chamadas em qualquer intervalo de 60 segundos, e nenhuma após o prazo."""
    POR_MINUTO = 300  # metade do que a fonte aceita
    PRAZO = 225       # segundos; com a última chamada e o Telegram, a rodada fica abaixo de 5 minutos

    def __init__(self, baixar, dormir, relogio=time.monotonic, prazo=PRAZO):
        self.baixar, self.dormir, self.relogio, self.prazo, self.vez = baixar, dormir, relogio, prazo, Lock()
        self.inicio, self.horas = relogio(), deque(maxlen=self.POR_MINUTO)

    def __call__(self, *args, **extra):
        with self.vez:
            if len(self.horas) == self.POR_MINUTO:
                espera = self.horas[0] + 60 - self.relogio()
                if espera > 0:
                    self.dormir(espera)
            agora = self.relogio()
            if agora - self.inicio > self.prazo:
                raise LimiteAtingido("o tempo da rodada acabou")
            self.horas.append(agora)
        return self.baixar(*args, **extra)


class _SemRedirecionar(urllib.request.HTTPRedirectHandler):
    """Seguir redirecionamento levaria o token para outro endereço."""

    def redirect_request(self, *args, **kwargs):
        return None


class _MesmoSite(urllib.request.HTTPRedirectHandler):
    """Para páginas públicas, sem token: segue só dentro do mesmo site e em https."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        de, para = urlsplit(req.full_url), urlsplit(newurl)
        if para.scheme != "https" or para.hostname is None or (
                para.hostname.removeprefix("www.") != de.hostname.removeprefix("www.")):
            return None
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def baixar(url, cabecalhos=None, dados=None, timeout=15, recebidos=None):
    """`recebidos`, um dicionário, só para páginas públicas: recebe os cabeçalhos da resposta (nomes em minúsculas)."""
    erro = None
    try:
        abridor = urllib.request.build_opener(_SemRedirecionar if recebidos is None else _MesmoSite)
        pedido = urllib.request.Request(url, data=dados, headers={"User-Agent": "radar-passagens"} | (cabecalhos or {}))
        with abridor.open(pedido, timeout=timeout) as resposta:
            corpo = resposta.read(LIMITE_BYTES + 1)
            if recebidos is not None:
                recebidos.update({nome.lower(): valor for nome, valor in resposta.headers.items()})
        if len(corpo) > LIMITE_BYTES:
            erro = ErroRede("resposta grande demais")
    except urllib.error.HTTPError as e:
        erro = ErroRede(f"o site respondeu com erro {e.code}", e.code == 429 or e.code >= 500, e.code)
        e.close()
    except OSError as e:  # inclui URLError e timeout
        erro = ErroRede(f"sem conexão ou demorou demais ({type(e).__name__})", True)
    except Exception as e:  # URL ou cabeçalho malformado: a mensagem original pode conter o token
        erro = ErroRede(f"pedido inválido ({type(e).__name__}); confira token e endereço")
    if erro:
        raise erro  # fora do except, para o erro original não aparecer junto
    return corpo
