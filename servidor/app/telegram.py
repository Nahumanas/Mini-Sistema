"""Hablar con Telegram: el bot de Mantenete le manda los avisos al jefe.

Cómo se conecta el Telegram de un jefe (sin cargar nada a mano):
  1. La página pide un enlace (POST /yo/telegram/enlace): t.me/<bot>?start=<código>.
     El código es al azar, sirve 5 minutos y UNA vez. La base guarda solo su huella (privado.telegram_enlaces).
  2. El jefe lo abre y aprieta "Iniciar": Telegram le manda al bot "/start <código>".
  3. La página pide confirmar (POST /yo/telegram/confirmar): la API lee la cola de mensajes del bot desde donde
     quedó la vez anterior (offset), anota los "/start" con códigos vigentes y, si el de este jefe llegó desde UN
     solo chat, lo guarda en su ficha. Si llegó desde dos chats distintos, no conecta ninguno.

La clave del bot (TELEGRAM_BOT_TOKEN) es secreta: nunca se muestra ni se escribe en un error.
"""

import hashlib
import html
import json
import secrets
import urllib.error
import urllib.request
from functools import lru_cache

from . import config, salida

DIRECCION = "https://api.telegram.org"
MINUTOS_CODIGO = 5  # el código del enlace sirve 5 minutos (y una sola vez)
POR_PAGINA = 100  # lo máximo que da Telegram por pedido
PAGINAS = 20  # en un confirmar se leen hasta 2.000 mensajes del bot (si hay más, el próximo sigue desde ahí)


class ErrorDeTelegram(Exception):
    def __init__(self, motivo: str, codigo: int = 0):
        super().__init__(motivo)
        self.codigo = codigo


def configurado() -> bool:
    return bool(config.TELEGRAM_BOT_TOKEN)


def llamar(metodo: str, **parametros) -> object:
    """Un pedido a Telegram. Devuelve lo que contesta, o tira ErrorDeTelegram (sin mostrar la clave del bot)."""
    if not configurado():
        raise ErrorDeTelegram("Falta TELEGRAM_BOT_TOKEN en el servidor.")
    pedido = urllib.request.Request(
        f"{DIRECCION}/bot{config.TELEGRAM_BOT_TOKEN}/{metodo}",
        data=json.dumps(parametros).encode(),
        headers={"Content-Type": "application/json"},
    )
    try:
        with salida.abrir(pedido, timeout=10) as respuesta:
            cuerpo = json.load(respuesta)
    except urllib.error.HTTPError as error:
        try:
            cuerpo = json.load(error)
        except ValueError:
            raise ErrorDeTelegram(f"Telegram contestó {error.code}", error.code) from None
    except (urllib.error.URLError, TimeoutError, ValueError):
        raise ErrorDeTelegram("No se pudo hablar con Telegram.") from None
    if not cuerpo.get("ok"):
        raise ErrorDeTelegram(str(cuerpo.get("description", "Error de Telegram")), int(cuerpo.get("error_code", 0)))
    return cuerpo["result"]


@lru_cache(maxsize=1)
def _nombre_del_bot(_clave: str) -> str:
    return str(llamar("getMe")["username"])


def nombre_del_bot() -> str:
    """El @usuario del bot (sin la @). Se pregunta una vez y queda guardado mientras no cambie la clave."""
    return _nombre_del_bot(config.TELEGRAM_BOT_TOKEN)


# ---------------------------------------------------------------- el código del enlace


def nuevo_codigo() -> str:
    """Un código al azar para el enlace (Telegram acepta letras, números, "_" y "-", hasta 64)."""
    return secrets.token_urlsafe(18)


def huella(codigo: str) -> str:
    return hashlib.sha256(codigo.encode()).hexdigest()


def bot_id() -> str:
    """El número del bot (antes de ":" en la clave): la cola se anota por bot, así cambiar de bot arranca de cero."""
    return config.TELEGRAM_BOT_TOKEN.split(":", 1)[0]


def _get_updates(**parametros) -> list[dict]:
    try:
        return list(llamar("getUpdates", timeout=0, allowed_updates=["message"], **parametros))
    except ErrorDeTelegram as error:
        if error.codigo != 409 or "webhook" not in str(error).lower():
            raise
        # El bot tenía un "webhook" de antes: se lo saca para poder leer los mensajes así
        llamar("deleteWebhook")
        return list(llamar("getUpdates", timeout=0, allowed_updates=["message"], **parametros))


def leer_cola(desde: int) -> tuple[int, list[dict]]:
    """Lee los mensajes nuevos del bot desde `desde`, página por página, y devuelve (próximo offset, inicios).
    Cada página con offset le confirma a Telegram que lo anterior ya se leyó: así la cola nunca se tranca,
    aunque alguien le mande al bot cientos de mensajes basura (antes se miraban solo los últimos 100)."""
    proximo = desde
    inicios: list[dict] = []
    for _ in range(PAGINAS):
        mensajes = _get_updates(offset=proximo, limit=POR_PAGINA) if proximo else _get_updates(limit=POR_PAGINA)
        for actualizacion in mensajes:
            proximo = max(proximo, int(actualizacion["update_id"]) + 1)
            mensaje = actualizacion.get("message") or {}
            chat = mensaje.get("chat") or {}
            partes = str(mensaje.get("text", "")).split()
            if chat.get("type") == "private" and len(partes) == 2 and partes[0] == "/start" and len(partes[1]) <= 64:
                nombre = " ".join(x for x in (chat.get("first_name"), chat.get("last_name")) if x)[:100]
                inicios.append({"huella": huella(partes[1]), "chat": int(chat["id"]), "nombre": nombre})
        if len(mensajes) < POR_PAGINA:
            break
    if proximo != desde:
        # Confirma también la última página (si no, Telegram la vuelve a mandar la próxima vez)
        _get_updates(offset=proximo, limit=1)
    return proximo, inicios


# ---------------------------------------------------------------- mandar


def texto(valor: object) -> str:
    """Un dato para poner dentro de un mensaje (Telegram usa HTML: un "<" en un nombre lo rompería)."""
    return html.escape(str(valor), quote=False)


def enviar(chat_id: int, mensaje: str) -> None:
    llamar("sendMessage", chat_id=chat_id, text=mensaje, parse_mode="HTML", disable_web_page_preview=True)
