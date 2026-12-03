import unicodedata
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from psycopg import errors
from psycopg.types.json import Jsonb
from pydantic import BaseModel, Field

from ..autenticacion import Usuario, usuario_actual
from ..base import como_usuario
from ..cifrado import Llave
from ..formato import a_camel
from ..llaves import VOLVER_A_PONER, crear_clave_comercio, llave_opcional, llave_requerida, olvidar_versiones
from ..permisos import SIN_PERSONALIZACION, TENGO_PERSONALIZACION, Permiso, solo_jefe
from ..sobres import Cofre
from .comun import comercio_mio

router = APIRouter(tags=["Comercios"])

Rubro = Literal["kiosco", "ferreteria", "ropa", "almacen", "panaderia", "gimnasio", "otro"]
Hora = str  # "08:00"
HORA = r"^([01]\d|2[0-3]):[0-5]\d$"


class Turno(BaseModel):
    nombre: str = Field(min_length=1, max_length=40)
    desde: Hora = Field(pattern=HORA)
    hasta: Hora = Field(pattern=HORA)


class NuevoComercio(BaseModel):
    nombre: str = Field(min_length=1, max_length=100)
    rubro: Rubro
    direccion: str = Field(default="", max_length=200)
    usaTicket: bool = False


class CambiosComercio(BaseModel):
    nombre: str | None = Field(default=None, min_length=1, max_length=100)
    rubro: Rubro | None = None
    direccion: str | None = Field(default=None, max_length=200)
    usaTicket: bool | None = None
    combinarPromos: Literal["mejor", "sumar"] | None = None
    permisosEmpleado: list[Permiso] | None = Field(default=None, max_length=10)
    # El horario y los turnos los valida la página (lib/horarios.ts); acá se controla la forma.
    horaApertura: Hora | None = Field(default=None, pattern=HORA)
    horaCierre: Hora | None = Field(default=None, pattern=HORA)
    turnos: list[Turno] | None = Field(default=None, max_length=6)


_COLUMNAS = {"nombre": "nombre", "rubro": "rubro", "direccion": "direccion", "usaTicket": "usa_ticket",
             "combinarPromos": "combinar_promos", "permisosEmpleado": "permisos_empleado",
             "horaApertura": "hora_apertura", "horaCierre": "hora_cierre", "turnos": "turnos"}

# Al crear un comercio, lo que el empleado ve además de la Caja (igual que en la demo)
PERMISOS_INICIALES = {"gimnasio": ["panel_del_dia", "stock", "socios", "cuotas", "clases"]}
PERMISOS_COMUNES = ["panel_del_dia", "stock", "compras"]

# Se cobra por cantidad de comercios: la base frena el comercio de más (migración 20261117000000_tope_de_comercios.sql)
TOPE_COMERCIOS = "Ya usaste todos los comercios de tu plan. Para sumar otro comercio, hablá con Mantenete."


@router.get("/comercios")
def listar(usuario: Usuario = Depends(usuario_actual)):
    with como_usuario(usuario) as con:
        filas = con.execute("select * from public.comercios order by id").fetchall()
    return [a_camel(f) for f in filas]


@router.post("/comercios", status_code=201)
def crear(datos: NuevoComercio, usuario: Usuario = Depends(usuario_actual), llave: Llave | None = Depends(llave_opcional)):
    """Con el cifrado activado hace falta la llave del jefe: el comercio nace con su propia clave."""
    with como_usuario(usuario) as con:
        dueno = con.execute(
            "select privado.mi_dueno_id() as id, exists (select 1 from public.cifrado_duenos) as cifrado"
        ).fetchone()
        if dueno["id"] is None:
            raise HTTPException(403, "Ese Gmail todavía no tiene cuenta en Mantenete.")
        if dueno["cifrado"] and llave is None:
            raise HTTPException(423, VOLVER_A_PONER)
        if dueno["cifrado"] and llave.dueno is None:
            raise HTTPException(403, "Solo el jefe puede crear comercios.")
        try:
            fila = con.execute(
                """insert into public.comercios (dueno_id, nombre, rubro, direccion, usa_ticket, permisos_empleado)
                   values (privado.mi_dueno_id(), %s, %s, %s, %s, %s) returning *""",
                (datos.nombre.strip(), datos.rubro, datos.direccion.strip(), datos.usaTicket,
                 PERMISOS_INICIALES.get(datos.rubro, PERMISOS_COMUNES)),
            ).fetchone()
        except errors.RaiseException as error:
            if (error.diag.message_primary or "") == "TOPE_COMERCIOS":
                raise HTTPException(409, TOPE_COMERCIOS) from None
            raise
        if dueno["cifrado"]:
            crear_clave_comercio(con, llave.dueno, fila["id"])
    return a_camel(fila)


@router.patch("/comercios/{comercio_id}")
def actualizar(comercio_id: int, cambios: CambiosComercio, usuario: Usuario = Depends(usuario_actual),
               llave: Llave = Depends(llave_requerida)):
    # Solo el jefe: si no, un empleado se podría dar permisos a sí mismo (o cambiarle el nombre al comercio)
    solo_jefe(llave)
    valores = cambios.model_dump(exclude_none=True)
    if "turnos" in valores:
        valores["turnos"] = Jsonb(valores["turnos"])
    with como_usuario(usuario) as con:
        comercio = Cofre(con, llave).comercio(comercio_id)
        if not valores:
            return a_camel(comercio)
        sets = ", ".join(f"{_COLUMNAS[k]} = %s" for k in valores)
        fila = con.execute(
            f"update public.comercios set {sets} where id = %s returning *", (*valores.values(), comercio_id)
        ).fetchone()
    return a_camel(fila)


# -----------------------------------------------------------------------------
# Empleados: el jefe los anota en Mis comercios (no tienen cuenta propia: entran con su nombre).
# -----------------------------------------------------------------------------

class NuevoEmpleado(BaseModel):
    nombre: str = Field(min_length=1, max_length=100)


@router.post("/comercios/{comercio_id}/empleados", status_code=201, tags=["Empleados"])
def agregar_empleado(comercio_id: int, datos: NuevoEmpleado, usuario: Usuario = Depends(usuario_actual),
                     llave: Llave = Depends(llave_requerida)):
    solo_jefe(llave)
    if not datos.nombre.strip():
        raise HTTPException(422, "Escribí el nombre del empleado.")
    nombre = " ".join(datos.nombre.split())  # sin espacios de más: "  Juan   Pérez " → "Juan Pérez"
    with como_usuario(usuario) as con:
        Cofre(con, llave).comercio(comercio_id)
        # Traba el comercio hasta el final: si dos compus agregan "Juan" justo a la vez, la segunda espera
        # a la primera y ya lo ve (sin la traba, las dos miran, no lo encuentran y lo anotan dos veces).
        comercio_mio(con, comercio_id, bloquear=True)
        activos = con.execute(
            "select nombre from public.empleados where comercio_id = %s and activo", (comercio_id,)
        ).fetchall()
        if any(mismo_nombre(nombre, fila["nombre"]) for fila in activos):
            raise HTTPException(409, f"El nombre {nombre} ya está registrado en este comercio. "
                                     "Por favor agregá un apellido o inicial para diferenciarlo.")
        fila = con.execute(
            "insert into public.empleados (comercio_id, nombre) values (%s, %s) returning *",
            (comercio_id, nombre),
        ).fetchone()
    return a_camel(fila)


def nombre_comparable(nombre: str) -> str:
    """El nombre como se compara: sin mayúsculas, sin tildes y sin espacios de más ("  JOSÉ " = "jose").
    Igual que nombreComparable de src/lib/empleados.ts."""
    # Se separa cada letra de su tilde y se tira la tilde, menos la de la ñ (Peña y Pena son personas distintas)
    letras = unicodedata.normalize("NFD", nombre.casefold())
    sin_tildes = "".join(c for c in letras if unicodedata.category(c) != "Mn" or c == "\u0303")
    return " ".join(unicodedata.normalize("NFC", sin_tildes).split())


def mismo_nombre(a: str, b: str) -> bool:
    return nombre_comparable(a) == nombre_comparable(b)


@router.delete("/empleados/{empleado_id}", tags=["Empleados"])
def quitar_empleado(empleado_id: int, usuario: Usuario = Depends(usuario_actual), llave: Llave = Depends(llave_requerida)):
    """No se borra: queda inactivo (su nombre sigue en las ventas y cajas que hizo)."""
    solo_jefe(llave)
    with como_usuario(usuario) as con:
        empleado = con.execute("select comercio_id from public.empleados where id = %s", (empleado_id,)).fetchone()
        if empleado is None:
            raise HTTPException(404, "No existe ese empleado.")
        Cofre(con, llave).comercio(empleado["comercio_id"])  # la llave tiene que abrir ese comercio
        fila = con.execute(
            # dado_de_baja: si el código de empleados no se cambia después, el Inicio del jefe se lo recuerda
            "update public.empleados set activo = false, dado_de_baja = now() where id = %s returning *", (empleado_id,)
        ).fetchone()
    if fila is None:
        raise HTTPException(404, "No existe ese empleado.")
    olvidar_versiones()  # si estaba adentro, queda afuera ya (su versión subió sola en la base)
    return a_camel(fila)


class PermisosEmpleado(BaseModel):
    # null = "igual que todos": vuelve a usar lo que dice el comercio (Qué ven los empleados)
    permisos: list[Permiso] | None = Field(default=None, max_length=10)


@router.put("/empleados/{empleado_id}/permisos", tags=["Empleados"])
def cambiar_permisos(empleado_id: int, datos: PermisosEmpleado, usuario: Usuario = Depends(usuario_actual),
                     llave: Llave = Depends(llave_requerida)):
    """El jefe elige qué secciones ve ESTE empleado (además de la Caja). Solo el jefe: si no, un empleado
    se podría habilitar a sí mismo lo que el jefe le sacó."""
    solo_jefe(llave)
    permisos = None if datos.permisos is None else sorted(set(datos.permisos))
    with como_usuario(usuario) as con:
        if not con.execute(TENGO_PERSONALIZACION).fetchone()["activa"]:
            raise HTTPException(403, SIN_PERSONALIZACION)
        empleado = con.execute("select comercio_id from public.empleados where id = %s and activo", (empleado_id,)).fetchone()
        if empleado is None:
            raise HTTPException(404, "No existe ese empleado (o ya lo diste de baja).")
        Cofre(con, llave).comercio(empleado["comercio_id"])  # la llave tiene que abrir ese comercio
        fila = con.execute(
            "update public.empleados set permisos = %s where id = %s returning *", (permisos, empleado_id)
        ).fetchone()
    return a_camel(fila)
