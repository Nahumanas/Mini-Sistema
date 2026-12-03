"""Tope de tamaño para lo que llega a la API (auditoría, prioridad 5).

Sin tope, cualquiera (aun sin cuenta) podía mandar un pedido de cientos de megas: FastAPI lo lee entero y lo
convierte de JSON ANTES de fijarse quién es, y en Render hay un solo proceso con 512 MB para todos los comercios.

El tope se revisa dos veces: por el encabezado Content-Length (se corta sin leer nada) y mientras llega (por si no
lo trae o miente). Lo más grande que manda la página de verdad es importar un Excel (5.000 filas) o subir 20 ventas
hechas sin conexión: entra holgado en TOPE. Las rutas públicas (/web/..., la página de reservas del gimnasio)
solo reciben un DNI: les alcanza mucho menos.
"""

import json

from fastapi import HTTPException

TOPE = 4 * 1024 * 1024  # 4 MB
TOPE_PUBLICO = 16 * 1024  # 16 KB


def tope_de(ruta: str) -> int:
    return TOPE_PUBLICO if ruta.startswith("/web/") else TOPE


class LimiteDeTamano:
    """Middleware de ASGI: va adentro del de CORS (main.py), así el 413 sale con los encabezados de CORS y la
    página puede mostrar el mensaje."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        tope = tope_de(scope.get("path", ""))
        declarado = dict(scope.get("headers") or []).get(b"content-length")
        if declarado is not None:
            try:
                if int(declarado) > tope:
                    return await _rechazar(send, tope)
            except ValueError:
                return await _rechazar(send, tope)

        llegado = 0

        async def recibir():
            # FastAPI lee el cuerpo antes de llamar a la ruta: un HTTPException acá sale como respuesta (413)
            nonlocal llegado
            mensaje = await receive()
            if mensaje["type"] == "http.request":
                llegado += len(mensaje.get("body", b""))
                if llegado > tope:
                    raise HTTPException(413, _mensaje(tope))
            return mensaje

        await self.app(scope, recibir, send)


def _mensaje(tope: int) -> str:
    return f"El pedido es demasiado grande (máximo {tope // 1024} KB)."


async def _rechazar(send, tope: int) -> None:
    cuerpo = json.dumps({"detail": _mensaje(tope)}).encode()
    await send({"type": "http.response.start", "status": 413,
                "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(cuerpo)).encode())]})
    await send({"type": "http.response.body", "body": cuerpo})
