"""Activar el cifrado, la frase de recuperación y el código de empleados (paso 5, etapa 5).

Cómo se usa desde la página:
  1. GET  /yo/cifrado/frase-nueva           → la frase para anotar en papel (no se guarda en ningún lado)
  2. POST /yo/cifrado/activar               → con el PIN, la frase y la casilla marcada: crea las llaves
  3. POST /yo/pin/verificar                 → (en cuenta.py) con el PIN devuelve la llave de sesión del jefe
  4. PUT  /comercios/{id}/codigo-empleados  → el jefe elige el código de 6 números de ese comercio
  5. POST /comercios/{id}/llave-empleado    → el empleado escribe su nombre y pone el código: recibe la llave de ese comercio
  6. POST /yo/pin/recuperar                 → "Me olvidé el PIN": con la frase elige uno nuevo
"""

import re
import secrets
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field

from .. import cifrado
from ..autenticacion import Usuario, usuario_actual
from ..base import como_usuario, leer
from ..cifrado import ClaveIncorrecta, Llave
from ..cuenta_suspendida import MENSAJE_EMPLEADO
from ..formato import a_camel
from ..llaves import (
    abrir_comercio_con_dueno,
    abrir_dueno_con_pin,
    crear_clave_comercio,
    ficha_del_dueno,
    llave_requerida,
    olvidar_versiones,
    renovar_huella,
    respuesta,
    sin_cambios,
)
from ..pin import (
    ANOTAR, acierto, coincide, frenar_si_trabado, huella, intento, validar_codigo_empleados, validar_pin_nuevo,
)
from .comercios import mismo_nombre
from .comun import comercio_mio

router = APIRouter(tags=["Seguridad"])


class Activacion(BaseModel):
    pin: str = Field(max_length=8)
    frase: str = Field(max_length=60)
    acepto: Literal[True]  # "Entiendo que si pierdo el PIN y la frase, pierdo los datos"


class Recuperacion(BaseModel):
    frase: str = Field(max_length=60)
    nuevo: str = Field(max_length=8)


class CodigoNuevo(BaseModel):
    pin: str = Field(max_length=8)
    codigo: str = Field(max_length=6)


class Codigo(BaseModel):
    codigo: str = Field(max_length=6)
    # Quién entra: escribe su nombre, y tiene que coincidir con uno que el jefe cargó en ESE comercio (sin importar
    # mayúsculas, tildes ni espacios). empleadoId es de cuando lo elegía de una lista (páginas sin actualizar).
    nombre: str | None = Field(default=None, max_length=100)
    empleadoId: int | None = None


@router.get("/yo/cifrado")
def estado(usuario: Usuario = Depends(usuario_actual)):
    """Si el dueño ya activó el cifrado y qué comercios tienen código de empleados."""
    with como_usuario(usuario) as con:
        ficha = ficha_del_dueno(con)
        comercios = con.execute(
            "select comercio_id, codigo_cambiado from public.claves_comercio order by comercio_id"
        ).fetchall()
    return {
        "listo": cifrado.configurado(),  # el servidor tiene la pimienta y el secreto cargados
        "activo": ficha["clave_pin"] is not None,
        "aceptadoEn": a_camel({"a": ficha["aceptado_en"]})["a"],  # en hora argentina, como las demás fechas
        "comercios": [a_camel(c) for c in comercios],
    }


@router.get("/yo/cifrado/frase-nueva")
def frase_nueva(response: Response, usuario: Usuario = Depends(usuario_actual)):
    """Una frase de recuperación al azar para mostrar en el cartel. Se guarda recién al activar."""
    cifrado.exigir_configurado()  # si el servidor no está listo, mejor no mostrar una frase
    with como_usuario(usuario) as con:
        ficha_del_dueno(con)
    response.headers["Cache-Control"] = "no-store"
    return {"frase": cifrado.nueva_frase()}


@router.post("/yo/cifrado/activar")
def activar(datos: Activacion, usuario: Usuario = Depends(usuario_actual)):
    """Crea la clave del dueño (envuelta con el PIN y con la frase) y una clave para cada comercio que ya tenga."""
    cifrado.exigir_configurado()
    with como_usuario(usuario) as con:
        ficha = ficha_del_dueno(con)
    if ficha["pin_huella"] is None:
        raise HTTPException(409, "Primero elegí tu PIN de jefe.")
    if ficha["clave_pin"] is not None:
        raise HTTPException(409, "El cifrado ya está activado.")
    intento(usuario, usuario.id)
    if not coincide(datos.pin, ficha["pin_sal"], ficha["pin_huella"]):
        raise HTTPException(403, "El PIN de jefe no es correcto.")
    acierto(usuario, usuario.id)
    renovar_huella(usuario, ficha, datos.pin)
    if not cifrado.frase_valida(datos.frase):
        raise HTTPException(422, "El código de recuperación no es válido: copialo tal cual te lo mostramos.")

    clave_dueno = cifrado.nueva_clave()
    sal_pin, clave_pin = cifrado.envolver_con_secreto(clave_dueno, datos.pin, cifrado.contexto_dueno(ficha["id"], "pin"))
    sal_frase, clave_frase = cifrado.envolver_con_secreto(
        clave_dueno, cifrado.normalizar_frase(datos.frase), cifrado.contexto_dueno(ficha["id"], "frase"), con_pimienta=False
    )
    with como_usuario(usuario) as con:
        sin_cambios(con, ficha)
        version = con.execute(
            """insert into public.cifrado_duenos (dueno_id, sal_pin, clave_pin, sal_frase, clave_frase, aceptado_en)
               values (%s, %s, %s, %s, %s, now()) returning version_llave""",
            (ficha["id"], sal_pin, clave_pin, sal_frase, clave_frase),
        ).fetchone()["version_llave"]
        sin_clave = con.execute(
            "select id from public.comercios where id not in (select comercio_id from public.claves_comercio)"
        ).fetchall()
        for comercio in sin_clave:
            crear_clave_comercio(con, clave_dueno, comercio["id"])
    olvidar_versiones()
    return {"ok": True, **respuesta(cifrado.nueva_llave(usuario.id, "jefe", dueno=clave_dueno, version=[version]))}


@router.post("/yo/pin/recuperar")
def recuperar(datos: Recuperacion, usuario: Usuario = Depends(usuario_actual)):
    """"Me olvidé el PIN": con la frase de recuperación se abre la clave del dueño y se envuelve con un PIN nuevo."""
    traba = f"{usuario.id}|frase"
    validar_pin_nuevo(datos.nuevo)
    with como_usuario(usuario) as con:
        ficha = ficha_del_dueno(con)
    if ficha["clave_frase"] is None:
        raise HTTPException(409, "Tu cuenta todavía no tiene código de recuperación. Para cambiar el PIN avisale a Nahuel.")
    frase = cifrado.normalizar_frase(datos.frase)
    intento(usuario, traba, "el código de recuperación")
    try:
        if len(frase) != cifrado.LARGO_FRASE:
            raise ClaveIncorrecta("Largo equivocado.")
        clave_dueno = cifrado.abrir_con_secreto(
            ficha["sal_frase"], ficha["clave_frase"], frase, cifrado.contexto_dueno(ficha["id"], "frase"), con_pimienta=False
        )
    except ClaveIncorrecta as error:
        raise HTTPException(403, "El código de recuperación no es correcto. Revisá que esté igual al que anotaste.") from error
    acierto(usuario, traba)

    sal_pin, clave_pin = cifrado.envolver_con_secreto(clave_dueno, datos.nuevo, cifrado.contexto_dueno(ficha["id"], "pin"))
    sal = secrets.token_hex(16)
    with como_usuario(usuario) as con:
        sin_cambios(con, ficha)
        con.execute(
            "update public.duenos set pin_sal = %s, pin_huella = %s where id = %s", (sal, huella(datos.nuevo, sal), ficha["id"])
        )
        version = con.execute(
            "update public.cifrado_duenos set sal_pin = %s, clave_pin = %s where dueno_id = %s returning version_llave",
            (sal_pin, clave_pin, ficha["id"]),
        ).fetchone()["version_llave"]  # (subió: las llaves de jefe de antes se cortan)
    olvidar_versiones()
    acierto(usuario, usuario.id)  # si el PIN estaba trabado por errores, se destraba
    return {"ok": True, **respuesta(cifrado.nueva_llave(usuario.id, "jefe", dueno=clave_dueno, version=[version]))}


@router.get("/yo/llave")
def mi_llave(llave: Llave = Depends(llave_requerida), usuario: Usuario = Depends(usuario_actual)):
    """Para que la página sepa si la llave que guardó todavía sirve (y para qué comercios)."""
    (filas,) = leer(usuario, ("select comercio_id, clave_dueno from public.claves_comercio order by comercio_id", None))
    comercios = []
    for fila in filas:
        if fila["comercio_id"] in llave.comercios:
            comercios.append(fila["comercio_id"])
        elif llave.dueno is not None:
            try:
                abrir_comercio_con_dueno(llave.dueno, fila["comercio_id"], fila["clave_dueno"])
                comercios.append(fila["comercio_id"])
            except ClaveIncorrecta:
                pass
    return {"rol": llave.rol, "vence": respuesta(llave)["vence"], "comercios": comercios}


@router.put("/comercios/{comercio_id}/codigo-empleados")
def cambiar_codigo(comercio_id: int, datos: CodigoNuevo, usuario: Usuario = Depends(usuario_actual)):
    """El jefe elige (o cambia) el código de 6 números con el que entran los empleados de ese comercio.
    Pide el PIN de jefe otra vez, aunque ya esté adentro. Los empleados que ya estaban adentro con el código
    viejo quedan afuera (la versión de la llave sube sola, ver la migración 20261202100000)."""
    with como_usuario(usuario) as con:
        comercio_mio(con, comercio_id)
        ficha = ficha_del_dueno(con)
        claves = con.execute(
            "select clave_dueno from public.claves_comercio where comercio_id = %s", (comercio_id,)
        ).fetchone()
    if ficha["clave_pin"] is None:
        raise HTTPException(409, "Primero activá el cifrado de tus datos.")
    intento(usuario, usuario.id)
    if not coincide(datos.pin, ficha["pin_sal"], ficha["pin_huella"]):
        raise HTTPException(403, "El PIN de jefe no es correcto.")
    acierto(usuario, usuario.id)
    renovar_huella(usuario, ficha, datos.pin)
    validar_codigo_empleados(datos.codigo, datos.pin)

    clave_dueno = abrir_dueno_con_pin(ficha, datos.pin)
    if claves is None:  # un comercio que quedó sin clave (no debería pasar): se le crea ahora
        clave_comercio = cifrado.nueva_clave()
        clave_con_dueno = cifrado.envolver(clave_comercio, clave_dueno, cifrado.contexto_comercio(comercio_id, "dueno"))
    else:
        clave_con_dueno = claves["clave_dueno"]
        try:
            clave_comercio = abrir_comercio_con_dueno(clave_dueno, comercio_id, clave_con_dueno)
        except ClaveIncorrecta as error:
            raise HTTPException(409, "La llave de este comercio no abre. Avisale a Nahuel.") from error
    sal, envuelta = cifrado.envolver_con_secreto(clave_comercio, datos.codigo, cifrado.contexto_comercio(comercio_id, "empleado"))

    with como_usuario(usuario) as con:
        if claves is None:
            fila = con.execute(
                """insert into public.claves_comercio (comercio_id, clave_dueno, sal_empleado, clave_empleado, codigo_cambiado)
                   values (%s, %s, %s, %s, now()) on conflict (comercio_id) do nothing returning codigo_cambiado""",
                (comercio_id, clave_con_dueno, sal, envuelta),
            ).fetchone()
        else:
            # "and clave_dueno = ..." por si justo otra compu le cambió la clave al comercio
            fila = con.execute(
                """update public.claves_comercio set sal_empleado = %s, clave_empleado = %s, codigo_cambiado = now()
                   where comercio_id = %s and clave_dueno = %s returning codigo_cambiado""",
                (sal, envuelta, comercio_id, clave_con_dueno),
            ).fetchone()
    if fila is None:
        raise HTTPException(409, "Se cambió algo desde otra compu mientras tanto. Probá de nuevo.")
    olvidar_versiones()
    return {"ok": True, **a_camel(fila)}  # codigoCambiado


@router.post("/comercios/{comercio_id}/llave-empleado")
def llave_de_empleado(comercio_id: int, datos: Codigo, usuario: Usuario = Depends(usuario_actual)):
    """El empleado escribe su nombre y pone el código del comercio: recibe la llave de ESE comercio
    (no la de los otros). Doble control: primero el código y después que el nombre sea el de un empleado
    cargado en ese comercio y no dado de baja. Si no, no entra aunque sepa el código.
    El código se revisa ANTES que el nombre: sin el código no se puede averiguar qué nombres existen."""
    nombre = (datos.nombre or "").strip()
    if not nombre and datos.empleadoId is None:
        raise HTTPException(422, "Escribí tu nombre.")
    traba = f"{usuario.id}|empleados={comercio_id}"
    anotado, comercio, filas, activos = leer(
        usuario,
        (ANOTAR, (traba,)),  # el intento se anota ANTES de comprobar (traba en la base, ver pin.py)
        # De paso (en el mismo viaje): si la cuenta está suspendida, los empleados no entran
        ("select id, privado.estoy_suspendido() as suspendida from public.comercios where id = %s", (comercio_id,)),
        ("select sal_empleado, clave_empleado, version_empleados from public.claves_comercio where comercio_id = %s",
         (comercio_id,)),
        ("select id, nombre, version_llave from public.empleados where comercio_id = %s and activo", (comercio_id,)),
    )
    if not comercio:
        raise HTTPException(404, "No existe ese comercio.")
    if comercio[0]["suspendida"]:
        raise HTTPException(403, MENSAJE_EMPLEADO)
    claves = filas[0] if filas else None
    if claves is None or claves["clave_empleado"] is None:
        raise HTTPException(409, "El jefe todavía no eligió el código de empleados de este comercio.")
    frenar_si_trabado(anotado[0]["espera"], "el código")
    try:
        if not re.fullmatch(r"\d{6}", datos.codigo):
            raise ClaveIncorrecta("No son 6 números.")
        clave = cifrado.abrir_con_secreto(
            claves["sal_empleado"], claves["clave_empleado"], datos.codigo, cifrado.contexto_comercio(comercio_id, "empleado")
        )
    except ClaveIncorrecta:
        return {"ok": False}
    acierto(usuario, traba)
    if nombre:
        empleado = [e for e in activos if mismo_nombre(e["nombre"], nombre)]
    else:
        empleado = [e for e in activos if e["id"] == datos.empleadoId]
    if not empleado:
        raise HTTPException(403, f"No hay ningún empleado llamado {nombre or 'así'} en este comercio (o el jefe lo dio de baja). "
                                 "Revisá cómo lo escribiste o pedile al jefe que te agregue en Mis comercios.")
    # La llave dice QUÉ empleado es: con eso la API sabe qué secciones le dio el jefe (permisos.py)
    llave = cifrado.nueva_llave(usuario.id, "empleado", comercios={comercio_id: clave}, empleado=empleado[0]["id"],
                                version=[claves["version_empleados"], empleado[0]["version_llave"]])
    # Devuelve el nombre como lo cargó el jefe ("juan perez" → "Juan Pérez"): así queda en la caja y las ventas
    return {"ok": True, "empleado": a_camel({"id": empleado[0]["id"], "nombre": empleado[0]["nombre"]}), **respuesta(llave)}
