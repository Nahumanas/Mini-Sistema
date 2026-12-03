"""Conectar el Telegram del jefe y elegir qué avisos le llegan (Configuración → Avisos al celular).

Todo esto es solo para el jefe: pide la llave de jefe (la que da el PIN), no la del código de empleados.
"""

from fastapi import APIRouter, Depends, HTTPException
from psycopg.types.json import Jsonb
from pydantic import BaseModel

from .. import telegram
from ..autenticacion import Usuario, usuario_actual
from ..avisos import TIPOS
from ..base import como_usuario
from ..cifrado import Llave
from ..llaves import SIN_CUENTA, llave_requerida
from ..telegram import ErrorDeTelegram, texto

router = APIRouter(tags=["Avisos por Telegram"])

SIN_BOT = "Los avisos por Telegram todavía no están listos en el servidor. Avisale a Nahuel."
SIN_TELEGRAM = "No se pudo hablar con Telegram. Probá de nuevo en un rato."


def jefe(llave: Llave = Depends(llave_requerida)) -> Llave:
    if llave.rol != "jefe":
        raise HTTPException(403, "Esto lo puede hacer solo el jefe (con su PIN).")
    return llave


def _ficha(usuario: Usuario) -> dict:
    with como_usuario(usuario) as con:
        ficha = con.execute("select id, telegram_chat_id, telegram_nombre, avisos from public.duenos").fetchone()
    if ficha is None:
        raise HTTPException(403, SIN_CUENTA)
    return ficha


def _estado(ficha: dict) -> dict:
    return {
        "listo": telegram.configurado(),
        "conectado": ficha["telegram_chat_id"] is not None,
        "nombre": ficha["telegram_nombre"],
        "avisos": [t for t in TIPOS if t in ficha["avisos"]],
    }


def _sin_bot() -> None:
    if not telegram.configurado():
        raise HTTPException(503, SIN_BOT)


@router.get("/yo/telegram")
def estado(usuario: Usuario = Depends(usuario_actual), _jefe: Llave = Depends(jefe)):
    """¿Está conectado el Telegram del jefe? ¿Qué avisos tiene prendidos?"""
    return _estado(_ficha(usuario))


@router.post("/yo/telegram/enlace")
def enlace(usuario: Usuario = Depends(usuario_actual), _jefe: Llave = Depends(jefe)):
    """El enlace que abre el bot en Telegram con un código nuevo de este jefe (sirve 5 minutos y una sola vez)."""
    _sin_bot()
    try:
        bot = telegram.nombre_del_bot()
    except ErrorDeTelegram as error:
        print(f"Telegram (getMe): {error}", flush=True)
        raise HTTPException(502, SIN_TELEGRAM) from None
    codigo = telegram.nuevo_codigo()
    with como_usuario(usuario) as con:
        con.execute("select privado.telegram_nuevo_enlace(%s, %s)", (telegram.huella(codigo), telegram.MINUTOS_CODIGO))
    return {"enlace": f"https://t.me/{bot}?start={codigo}", "bot": bot}


@router.post("/yo/telegram/confirmar")
def confirmar(usuario: Usuario = Depends(usuario_actual), _jefe: Llave = Depends(jefe)):
    """Lee los mensajes nuevos del bot y, si el "Iniciar" de este jefe llegó desde un solo chat, lo guarda."""
    _sin_bot()
    try:
        with como_usuario(usuario) as con:
            # Mientras se lee la cola, la fila queda trabada: otro confirmar espera y sigue desde donde quedó este
            desde = con.execute("select privado.telegram_cola_tomar(%s) as n", (telegram.bot_id(),)).fetchone()["n"]
            proximo, inicios = telegram.leer_cola(desde)
            con.execute("select privado.telegram_cola_anotar(%s, %s, %s)", (telegram.bot_id(), proximo, Jsonb(inicios)))
    except ErrorDeTelegram as error:
        print(f"Telegram (getUpdates): {error}", flush=True)
        raise HTTPException(502, SIN_TELEGRAM) from None
    with como_usuario(usuario) as con:
        r = con.execute("select * from privado.telegram_confirmar()").fetchone()
    if r["estado"] == "VENCIDO":
        raise HTTPException(410, "El enlace venció (sirve 5 minutos). Tocá \"Conectar Telegram\" otra vez para pedir uno nuevo.")
    if r["estado"] == "ESPERANDO":
        raise HTTPException(
            404, "Todavía no llegó tu mensaje al bot. En Telegram apretá \"Iniciar\" y después volvé a tocar \"Ya apreté Iniciar\"."
        )
    if r["estado"] == "VARIOS":
        raise HTTPException(
            409, "Ese enlace se abrió desde dos Telegram distintos, así que no conectamos ninguno. Pedí un enlace nuevo "
                 "y abrilo solo en tu celular (no lo compartas ni lo dejes a la vista)."
        )
    chat = int(r["chat_id"])
    anterior = r["chat_anterior"]
    if anterior is not None and int(anterior) != chat:
        # El aviso va al chat VIEJO: si quien conectó el nuevo no es el jefe, el jefe se entera por donde ya lo leía
        try:
            telegram.enviar(int(anterior), "⚠️ <b>Tus avisos de Mantenete ahora van a otro Telegram</b>"
                            f" ({texto(r['nombre'] or 'sin nombre')}). Si no fuiste vos, entrá a Mantenete con tu PIN, "
                            "desconectá Telegram en Configuración y avisale a Nahuel.")
        except ErrorDeTelegram as error:
            print(f"Telegram (aviso al chat anterior): {error}", flush=True)
    try:
        telegram.enviar(chat, "✅ <b>¡Listo!</b> Desde ahora te llegan acá los avisos de Mantenete.")
    except ErrorDeTelegram as error:
        print(f"Telegram (bienvenida): {error}", flush=True)
    return _estado(_ficha(usuario))


class Avisos(BaseModel):
    avisos: list[str]


@router.put("/yo/telegram/avisos")
def elegir_avisos(datos: Avisos, usuario: Usuario = Depends(usuario_actual), _jefe: Llave = Depends(jefe)):
    """Qué avisos quiere recibir (los que no estén en la lista quedan apagados)."""
    if any(a not in TIPOS for a in datos.avisos):
        raise HTTPException(422, "Algún aviso no existe.")
    with como_usuario(usuario) as con:
        ficha = con.execute(
            "update public.duenos set avisos = %s where usuario_id = %s returning id, telegram_chat_id, telegram_nombre, avisos",
            ([t for t in TIPOS if t in datos.avisos], usuario.id),
        ).fetchone()
    if ficha is None:
        raise HTTPException(403, SIN_CUENTA)
    return _estado(ficha)


@router.post("/yo/telegram/prueba")
def prueba(usuario: Usuario = Depends(usuario_actual), _jefe: Llave = Depends(jefe)):
    """Un mensaje de prueba, para ver que llega."""
    _sin_bot()
    ficha = _ficha(usuario)
    if ficha["telegram_chat_id"] is None:
        raise HTTPException(409, "Primero conectá tu Telegram.")
    try:
        telegram.enviar(ficha["telegram_chat_id"], f"👋 Hola {texto(ficha['telegram_nombre'] or 'jefe')}, este es un aviso de prueba de Mantenete.")
    except ErrorDeTelegram as error:
        print(f"Telegram (prueba): {error}", flush=True)
        if error.codigo == 403:
            raise HTTPException(409, "Telegram no deja mandarte mensajes: ¿bloqueaste o borraste el bot? Desconectalo y conectalo de nuevo.") from None
        raise HTTPException(502, SIN_TELEGRAM) from None
    return {"ok": True}


@router.delete("/yo/telegram")
def desconectar(usuario: Usuario = Depends(usuario_actual), _jefe: Llave = Depends(jefe)):
    """Deja de mandarle avisos (para cambiar de celular, o si ya no los quiere)."""
    with como_usuario(usuario) as con:
        ficha = con.execute(
            """update public.duenos set telegram_chat_id = null, telegram_nombre = '' where usuario_id = %s
               returning id, telegram_chat_id, telegram_nombre, avisos""",
            (usuario.id,),
        ).fetchone()
    if ficha is None:
        raise HTTPException(403, SIN_CUENTA)
    return _estado(ficha)
