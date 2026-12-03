"""Las llaves del cifrado del lado de la API: leerlas de la base, abrirlas y la llave de sesión de cada pedido."""

import secrets
import time
from datetime import UTC, datetime

from fastapi import Depends, Header, HTTPException
from psycopg import Connection

from . import cifrado, pin
from .autenticacion import Usuario, usuario_actual
from .base import como_usuario, leer
from .cifrado import ClaveIncorrecta, Llave
from .cuenta_suspendida import frenar_empleado
from .permisos import solo_jefe

SIN_CUENTA = "Ese Gmail todavía no tiene cuenta en Mantenete."
VOLVER_A_PONER = "Por seguridad, volvé a poner tu PIN de jefe (o el código de empleados)."
NO_ABRE = (
    "Tu PIN es correcto pero no abre tus datos cifrados. Entrá con tu código de recuperación "
    "(\"Me olvidé el PIN\") y elegí un PIN nuevo."
)


# Lo que la página necesita saber de la cuenta (plan, vencimiento, si está suspendida y si es el administrador)
CUENTA = """privado.soy_admin() as admin,
            coalesce((select suspendido from privado.mi_cuenta()), false) as suspendido,
            (select plan from privado.mi_cuenta()) as plan, (select vence from privado.mi_cuenta()) as vence,
            privado.tengo_permisos_por_empleado() as permisos_por_empleado,
            privado.tengo_facturacion() as facturacion"""

FICHA = """select d.id, d.pin_sal, d.pin_huella, c.sal_pin, c.clave_pin, c.sal_frase, c.clave_frase, c.aceptado_en,
                  c.version_llave
           from public.duenos d left join public.cifrado_duenos c on c.dueno_id = d.id"""


def ficha_del_dueno(con: Connection) -> dict:
    """La ficha del dueño conectado con su PIN y sus llaves (si ya activó el cifrado). El RLS deja ver solo la suya."""
    return ficha_de(con.execute(FICHA).fetchall())


def ficha_de(filas: list[dict]) -> dict:
    """La ficha, de lo que trajo la consulta FICHA (leída junto con otras cosas en un viaje)."""
    if not filas:
        raise HTTPException(403, SIN_CUENTA)
    return filas[0]


def sin_cambios(con: Connection, ficha: dict) -> None:
    """Traba la ficha y se fija que nadie haya cambiado el PIN o las llaves desde que se leyeron
    (por ejemplo, desde otra compu al mismo tiempo). Así nunca queda un PIN que no abre las llaves."""
    ahora = con.execute(
        """select d.pin_huella, c.clave_pin from public.duenos d
           left join public.cifrado_duenos c on c.dueno_id = d.id
           where d.id = %s for update of d""",
        (ficha["id"],),
    ).fetchone()
    if ahora is None or ahora["pin_huella"] != ficha["pin_huella"] or ahora["clave_pin"] != ficha["clave_pin"]:
        raise HTTPException(409, "Se cambió el PIN desde otra compu mientras tanto. Probá de nuevo.")


def renovar_huella(usuario: Usuario, ficha: dict, pin_correcto: str) -> None:
    """Si la huella del PIN es vieja (sin pimienta), la cambia por una nueva con pimienta. Se llama justo después
    de comprobar el PIN, que es el único momento en que la API lo tiene. Si otra compu cambió el PIN mientras
    tanto, no pisa nada (el where pide la huella vieja). La clave cifrada del dueño no se toca."""
    if not pin.hay_que_renovar(ficha["pin_huella"]):
        return
    sal = secrets.token_hex(16)
    nueva = pin.huella(pin_correcto, sal)
    with como_usuario(usuario) as con:
        con.execute(
            "update public.duenos set pin_sal = %s, pin_huella = %s where id = %s and pin_huella = %s",
            (sal, nueva, ficha["id"], ficha["pin_huella"]),
        )
    ficha["pin_sal"], ficha["pin_huella"] = sal, nueva


def abrir_dueno_con_pin(ficha: dict, pin: str) -> bytes:
    """La clave del dueño, abierta con su PIN (que ya se comprobó con la huella)."""
    try:
        return cifrado.abrir_con_secreto(ficha["sal_pin"], ficha["clave_pin"], pin, cifrado.contexto_dueno(ficha["id"], "pin"))
    except ClaveIncorrecta as error:
        raise HTTPException(409, NO_ABRE) from error


def crear_clave_comercio(con: Connection, clave_dueno: bytes, comercio_id: int) -> None:
    """Una clave nueva para un comercio, envuelta con la del dueño."""
    envuelta = cifrado.envolver(cifrado.nueva_clave(), clave_dueno, cifrado.contexto_comercio(comercio_id, "dueno"))
    con.execute(
        "insert into public.claves_comercio (comercio_id, clave_dueno) values (%s, %s) on conflict (comercio_id) do nothing",
        (comercio_id, envuelta),
    )


def abrir_comercio_con_dueno(clave_dueno: bytes, comercio_id: int, envuelta: str) -> bytes:
    return cifrado.desenvolver(envuelta, clave_dueno, cifrado.contexto_comercio(comercio_id, "dueno"))


def respuesta(llave: Llave) -> dict:
    """Lo que recibe la página: la llave cerrada (no la puede leer) y cuándo vence.
    De paso se recuerda su versión (recién leída de la base): el próximo pedido no tiene que volver a preguntarla."""
    if llave.version is not None:
        _versiones[_clave_version(llave)] = (list(llave.version), time.monotonic() + _VERSIONES_SEGUNDOS)
    return {"llave": cifrado.cerrar_llave(llave), "vence": datetime.fromtimestamp(llave.vence, UTC).isoformat()}


def llave_opcional(usuario: Usuario = Depends(usuario_actual), x_llave: str | None = Header(default=None)) -> Llave | None:
    """La llave de sesión que manda la página en el encabezado X-Llave (si la manda)."""
    if not x_llave:
        return None
    try:
        llave = cifrado.abrir_llave(x_llave, usuario.id)
    except ClaveIncorrecta as error:
        # 423 = "bajo llave": la página vuelve a pedir el PIN o el código (no cierra la cuenta de Gmail).
        raise HTTPException(423, VOLVER_A_PONER) from error
    if llave.rol == "empleado":
        frenar_empleado(usuario)  # cuenta suspendida: el empleado queda afuera (el dueño puede mirar)
    if llave.version is None or llave.version != version_actual(usuario, llave):
        # Cambió el PIN, el código de empleados o dieron de baja al empleado (o es una llave de antes de las versiones)
        raise HTTPException(423, VOLVER_A_PONER)
    if llave.id and anulada(usuario, llave.id):
        # Alguien tocó "Salir" con esta llave: aunque se haya guardado una copia, ya no sirve
        raise HTTPException(423, VOLVER_A_PONER)
    return llave


# ---------------------------------------------------------------- llaves anuladas al "Salir" (prioridad 5)
# Al salir, la página pide anular la llave del turno (anular). Queda en la base (privado.llaves_anuladas) hasta la
# hora en que habría vencido sola. Para no preguntarle a la base en cada pedido, la lista se recuerda unos
# segundos; las que anula este mismo servidor se cortan al instante (y las de otro, en esos segundos como mucho).
_ANULADAS_SEGUNDOS = 30
_anuladas: dict[str, object] = {"ids": frozenset(), "hasta": 0.0}
_propias: dict[str, int] = {}  # las que anuló este servidor → cuándo habrían vencido (segundos desde 1970)


def anulada(usuario: Usuario, llave_id: str) -> bool:
    if llave_id in _propias:
        return True
    if _anuladas["hasta"] <= time.monotonic():
        (filas,) = leer(usuario, ("select id from privado.llaves_anuladas_vigentes() as id", None))
        _anuladas["ids"] = frozenset(f["id"] for f in filas)
        _anuladas["hasta"] = time.monotonic() + _ANULADAS_SEGUNDOS
    return llave_id in _anuladas["ids"]


def anular(usuario: Usuario, llave: Llave) -> None:
    """Esta llave deja de servir ya (la de otras compus o pestañas del mismo jefe, no)."""
    if not llave.id:
        return
    with como_usuario(usuario) as con:
        con.execute("select privado.llave_anular(%s, to_timestamp(%s))", (llave.id, llave.vence))
    ahora = time.time()
    for vieja in [i for i, vence in _propias.items() if vence <= ahora]:
        _propias.pop(vieja, None)
    _propias[llave.id] = llave.vence


# ---------------------------------------------------------------- versión de las llaves (migración 20261202100000)
# Cada llave lleva la versión de las credenciales con las que se abrió. Si en la base cambió, ya no sirve.
# Para no preguntarle a la base en cada pedido, la versión se recuerda 5 minutos por llave (al entregarla ya se
# sabe: ver respuesta). Cuando la propia API cambia algo (PIN, código, baja de un empleado) se olvida todo al
# instante (olvidar_versiones), así que el corte es inmediato: el navegador ya no puede escribir la base, así que
# esos cambios pasan siempre por acá. Solo uno hecho a mano en Supabase puede tardar hasta 5 minutos.
_VERSIONES_SEGUNDOS = 300
_versiones: dict[tuple, tuple[list[int] | None, float]] = {}


def version_actual(usuario: Usuario, llave: Llave) -> list[int] | None:
    """La versión que tiene hoy en la base lo que abrió esa llave (None si ya no existe o el empleado está de baja)."""
    clave = _clave_version(llave)
    ahora = time.monotonic()
    guardada = _versiones.get(clave)
    if guardada and guardada[1] > ahora:
        return guardada[0]
    version = None
    if llave.rol == "jefe":
        (filas,) = leer(usuario, ("select version_llave from public.cifrado_duenos", None))
        version = [filas[0]["version_llave"]] if filas else None
    elif llave.empleado is not None and len(llave.comercios) == 1:
        (filas,) = leer(usuario, (
            """select k.version_empleados, e.version_llave from public.empleados e
               join public.claves_comercio k on k.comercio_id = e.comercio_id
               where e.id = %s and e.comercio_id = %s and e.activo""",
            (llave.empleado, next(iter(llave.comercios))),
        ))
        version = [filas[0]["version_empleados"], filas[0]["version_llave"]] if filas else None
    _versiones[clave] = (version, ahora + _VERSIONES_SEGUNDOS)
    return version


def _clave_version(llave: Llave) -> tuple:
    return (llave.usuario, llave.rol, llave.empleado, tuple(sorted(llave.comercios)))


def olvidar_versiones() -> None:
    """Después de cambiar un PIN, un código o dar de baja a un empleado: las llaves viejas se cortan ya."""
    _versiones.clear()


def llave_requerida(llave: Llave | None = Depends(llave_opcional)) -> Llave:
    if llave is None:
        raise HTTPException(423, VOLVER_A_PONER)
    return llave


def llave_de_jefe(llave: Llave = Depends(llave_requerida)) -> Llave:
    """Para las rutas que son solo del jefe (configurar promos, planes, la grilla...). Va en la firma de la ruta,
    así se ve de un vistazo y no se puede olvidar en el medio del código: un empleado recibe 403 antes de tocar
    la base. (La página ya le esconde esas pantallas, pero alguien que sabe podría llamar a la API a mano.)"""
    solo_jefe(llave)
    return llave
