from decimal import Decimal

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from psycopg import errors
from pydantic import BaseModel, Field

from .. import avisos, facturacion
from ..autenticacion import Usuario, usuario_actual
from ..base import como_usuario, en_viajes
from ..cifrado import Llave
from ..formato import a_camel
from ..llaves import llave_requerida
from ..permisos import solo_jefe
from ..sobres import Cofre
from .comun import (
    LEER_CLAVES,
    LEER_COMERCIO,
    LEER_EMPLEADOS,
    LEER_QUIENES_ATIENDEN,
    de_la_lista,
    existe,
    insertar_ajuste,
)
from . import devoluciones, facturas
from .ventas import con_items

router = APIRouter(tags=["Caja"])


class AbrirCaja(BaseModel):
    responsable: str = Field(min_length=1, max_length=100)
    montoInicial: float = Field(default=0, ge=0)


class CerrarCaja(BaseModel):
    efectivoContado: float = Field(ge=0)
    nota: str = Field(default="", max_length=200)


class Relevo(BaseModel):
    entra: str = Field(min_length=1, max_length=100)
    efectivoContado: float = Field(ge=0)
    nota: str = Field(default="", max_length=200)
    turno: str | None = Field(default=None, max_length=40)


@router.get("/comercios/{comercio_id}/caja")
def caja_abierta(comercio_id: int, usuario: Usuario = Depends(usuario_actual), llave: Llave = Depends(llave_requerida)):
    """La caja abierta del comercio, o null si está cerrada. En un solo viaje a la base."""
    with en_viajes(usuario) as viaje:
        comercios, claves, cajas = viaje(
            (LEER_COMERCIO, (comercio_id,)), (LEER_CLAVES, None),
            ("select * from public.cajas where comercio_id = %s and cerrada is null", (comercio_id,)), terminar=True,
        )
    cofre = Cofre(viaje.con, llave, claves)
    cofre.comercio_ya_leido(existe(comercios)["id"])
    return a_camel(cofre.abrir("cajas", cajas[0] if cajas else None))


@router.post("/comercios/{comercio_id}/caja/abrir", status_code=201)
def abrir(comercio_id: int, datos: AbrirCaja, tareas: BackgroundTasks, usuario: Usuario = Depends(usuario_actual),
          llave: Llave = Depends(llave_requerida)):
    """En dos viajes a la base: leer (comercio, claves, empleados y la ficha para el aviso) y guardar.
    Un empleado abre la caja a SU nombre, que tiene que estar en la lista que cargó el jefe (el jefe, a cualquiera)."""
    try:
        with en_viajes(usuario) as viaje:
            comercios, claves, fichas, empleados = viaje((LEER_COMERCIO, (comercio_id,)), (LEER_CLAVES, None),
                                                         (avisos.FICHA, None), (LEER_EMPLEADOS, (comercio_id,)))
            comercio = existe(comercios)
            cofre = Cofre(viaje.con, llave, claves)
            cofre.comercio_ya_leido(comercio_id)
            if llave.rol == "jefe":
                responsable = datos.responsable.strip()
            else:
                responsable = de_la_lista(datos.responsable, [e["nombre"] for e in empleados])
            sobre = cofre.cerrar("cajas", comercio_id, {"monto_inicial": datos.montoInicial, "efectivo_esperado": None,
                                                        "efectivo_contado": None, "nota": ""})
            (filas,) = viaje(("insert into public.cajas (comercio_id, responsable, sobre) values (%s, %s, %s) returning *",
                              (comercio_id, responsable, sobre)), terminar=True)
    except errors.UniqueViolation as error:
        # Otra compu del mismo local ya la abrió (la base solo deja UNA caja abierta por comercio)
        raise HTTPException(409, "La caja ya está abierta (quizás desde otra compu). Actualizá la pantalla.") from error
    caja = cofre.abrir("cajas", filas[0])
    avisos.mandar_despues(tareas, avisos.chat_de(fichas[0] if fichas else None, "apertura"),
                          lambda: avisos.apertura(comercio, caja), "apertura")
    return a_camel(caja)


def _efectivo(cofre: Cofre, ventas: list[dict]) -> Decimal:
    """Lo cobrado en efectivo (antes lo sumaba la base; ahora los totales están en el sobre)."""
    return sum((v["total"] for v in cofre.abrir_todas("ventas", ventas) if v["medio_pago"] == "efectivo"), Decimal(0))


def _devuelto(cofre: Cofre, filas: list[dict]) -> Decimal:
    """Lo que salió de la caja en efectivo por devoluciones (rutas/devoluciones.py)."""
    return sum((d["monto"] for d in cofre.abrir_todas("devoluciones", filas) if d["medio_pago"] == "efectivo"), Decimal(0))


@router.post("/comercios/{comercio_id}/caja/cerrar")
def cerrar(comercio_id: int, datos: CerrarCaja, tareas: BackgroundTasks, usuario: Usuario = Depends(usuario_actual),
           llave: Llave = Depends(llave_requerida)):
    """Cierra con arqueo: esperado = con lo que abrió + lo cobrado en efectivo (sin las ventas anuladas) − lo devuelto
    en efectivo (las devoluciones de hoy salen de esta caja).
    Si el jefe tiene los avisos prendidos, le llega el arqueo con el resumen del día (por Telegram y/o por mail)."""
    with en_viajes(usuario) as viaje:
        # Primer viaje: todo lo que hace falta leer (el comercio trabado: que no se cuele una venta mientras se cuenta)
        comercios, claves, cajas, ventas, devueltas, fichas = viaje(
            (LEER_COMERCIO + " for no key update", (comercio_id,)), (LEER_CLAVES, None),
            ("select * from public.cajas where comercio_id = %s and cerrada is null for update", (comercio_id,)),
            ("""select v.comercio_id, v.medio_pago, v.sobre from public.ventas v
                join public.cajas c on c.id = v.caja_id and c.comercio_id = %s and c.cerrada is null
                where v.medio_pago = 'efectivo' and v.anulada is null""", (comercio_id,)),
            ("""select d.comercio_id, d.medio_pago, d.sobre from public.devoluciones d
                join public.cajas c on c.id = d.caja_id and c.comercio_id = %s and c.cerrada is null
                where d.medio_pago = 'efectivo'""", (comercio_id,)),
            (avisos.FICHA, None),
        )
        comercio = existe(comercios)
        cofre = Cofre(viaje.con, llave, claves)
        cofre.comercio_ya_leido(comercio_id)
        if not cajas:
            raise HTTPException(409, "La caja ya está cerrada.")
        caja = cofre.abrir("cajas", cajas[0])
        efectivo = _efectivo(cofre, ventas) - _devuelto(cofre, devueltas)
        sobre = cofre.actualizar("cajas", caja, efectivo_esperado=caja["monto_inicial"] + efectivo,
                                 efectivo_contado=datos.efectivoContado, nota=datos.nota.strip())
        ficha = fichas[0] if fichas else None
        chat = avisos.chat_de(ficha, "cierre")
        mail = avisos.mail_de(ficha, "cierre", usuario.email)
        # Segundo viaje: guardar (y cerrar la transacción, salvo que haya que armar el aviso con más datos)
        (filas,) = viaje(("update public.cajas set cerrada = now(), sobre = %s where id = %s returning *", (sobre, caja["id"])),
                         terminar=chat is None and mail is None)
        cerrada = cofre.abrir("cajas", filas[0])
        avisos.avisar_a(viaje.con, tareas, "cierre", chat, mail,
                        lambda: avisos.datos_cierre(viaje.con, cofre, comercio, cerrada),
                        por_telegram=avisos.texto_cierre, por_mail=avisos.mail_cierre)
        return a_camel(cerrada)


@router.post("/comercios/{comercio_id}/caja/relevo", status_code=201)
def relevo(comercio_id: int, datos: Relevo, tareas: BackgroundTasks, usuario: Usuario = Depends(usuario_actual),
           llave: Llave = Depends(llave_requerida)):
    """Relevo de turno (como registrarRelevo de la página): el que se va cuenta el efectivo y se compara
    con lo de SU turno (con lo que arrancó + lo cobrado en efectivo desde el último relevo − lo devuelto en efectivo).
    La caja sigue abierta y queda a nombre del que entra: un empleado de la lista que cargó el jefe, o el jefe."""
    with como_usuario(usuario) as con:
        cofre = Cofre(con, llave)
        comercio = cofre.comercio(comercio_id, bloquear=True)  # que no se cuele una venta en el medio
        caja = cofre.abrir("cajas", con.execute(
            "select * from public.cajas where comercio_id = %s and cerrada is null for update", (comercio_id,)
        ).fetchone())
        if caja is None:
            raise HTTPException(409, "La caja ya está cerrada. Abrí una nueva para seguir cobrando.")
        if not datos.entra.strip():
            raise HTTPException(422, "Elegí quién recibe la caja.")
        atienden = con.execute(LEER_QUIENES_ATIENDEN, (comercio_id,)).fetchone()
        quien = de_la_lista(datos.entra, [*atienden["empleados"], atienden["jefe"]])
        if quien.lower() == caja["responsable"].lower():
            raise HTTPException(422, f"{caja['responsable']} ya está atendiendo: el relevo es para cuando entra otra persona.")

        ultimo = cofre.abrir("relevos", con.execute(
            "select * from public.relevos where caja_id = %s order by fecha desc, id desc limit 1", (caja["id"],)
        ).fetchone())
        inicial = ultimo["contado"] if ultimo else caja["monto_inicial"]
        desde_venta = (ultimo["ultima_venta_id"] or 0) if ultimo else 0
        # Las ventas tienen números de id que solo crecen: las del turno son las posteriores al último relevo.
        tramo = con.execute(
            "select id, comercio_id, medio_pago, sobre from public.ventas where caja_id = %s and id > %s",
            (caja["id"], desde_venta),
        ).fetchall()
        # Las devoluciones del turno, igual: las posteriores a la última que contó el relevo anterior
        desde_devolucion = (ultimo["ultima_devolucion_id"] or 0) if ultimo else 0
        devueltas = con.execute(
            "select id, comercio_id, medio_pago, sobre from public.devoluciones where caja_id = %s and id > %s",
            (caja["id"], desde_devolucion),
        ).fetchall()
        esperado = inicial + _efectivo(cofre, tramo) - _devuelto(cofre, devueltas)
        contado = Decimal(str(datos.efectivoContado))
        sobre = cofre.cerrar("relevos", comercio_id, {"esperado": esperado, "contado": contado,
                                                      "diferencia": contado - esperado, "nota": datos.nota.strip()})
        fila = con.execute(
            """insert into public.relevos (comercio_id, caja_id, sale, entra, ultima_venta_id, ultima_devolucion_id, turno, sobre)
               values (%s, %s, %s, %s, %s, %s, %s, %s) returning *""",
            (comercio_id, caja["id"], caja["responsable"], quien, max((v["id"] for v in tramo), default=desde_venta),
             max((d["id"] for d in devueltas), default=desde_devolucion), datos.turno, sobre),
        ).fetchone()
        caja = con.execute(
            "update public.cajas set responsable = %s where id = %s returning *", (quien, caja["id"])
        ).fetchone()
        fila = cofre.abrir("relevos", fila)
        avisos.avisar(con, tareas, "relevo", lambda: avisos.relevo(comercio, fila))
        return {"relevo": a_camel(fila), "caja": a_camel(cofre.abrir("cajas", caja))}


# -----------------------------------------------------------------------------
# Ajustes de una caja cerrada (solo el jefe, desde Cajas anteriores). La caja no se toca:
# el ajuste queda anotado con la fecha, quién y por qué.
# -----------------------------------------------------------------------------


class AnularVenta(BaseModel):
    ventaId: int
    hechoPor: str = Field(min_length=1, max_length=100)
    motivo: str = Field(min_length=1, max_length=200)


class Recontar(BaseModel):
    efectivo: float = Field(ge=0)
    hechoPor: str = Field(min_length=1, max_length=100)
    motivo: str = Field(min_length=1, max_length=200)


def _caja_cerrada(con, cofre: Cofre, caja_id: int) -> dict:
    caja = cofre.abrir("cajas", con.execute("select * from public.cajas where id = %s for update", (caja_id,)).fetchone())
    if caja is None:
        raise HTTPException(404, "No existe esa caja.")
    if caja["cerrada"] is None:
        raise HTTPException(409, "La caja sigue abierta: los ajustes son para cajas cerradas.")
    return caja


def _motivo(texto: str) -> str:
    motivo = texto.strip()
    if not motivo:
        raise HTTPException(422, "Escribí el motivo: es lo que explica el ajuste más adelante.")
    return motivo


@router.post("/cajas/{caja_id}/anular-venta", status_code=201)
def anular_venta(caja_id: int, datos: AnularVenta, usuario: Usuario = Depends(usuario_actual),
                 llave: Llave = Depends(llave_requerida)):
    """La venta no se borra: queda marcada como anulada y la mercadería vuelve al stock.
    Si era la cuota de un socio, la cuota queda anulada y el socio vuelve a como estaba.
    Si ya tuvo devoluciones, se anula lo que queda: vuelve al stock lo que no se devolvió, y el ajuste es por la plata
    que no se devolvió (lo devuelto ya salió de la caja del día de la devolución). Solo el jefe."""
    solo_jefe(llave)
    motivo = _motivo(datos.motivo)
    with como_usuario(usuario, llave, "anulacion") as con:
        cofre = Cofre(con, llave)
        caja = _caja_cerrada(con, cofre, caja_id)
        venta = con.execute(
            "select * from public.ventas where id = %s and caja_id = %s for update", (datos.ventaId, caja_id)
        ).fetchone()
        if venta is None or venta["anulada"] is not None:
            raise HTTPException(409, "Esa venta no está en la caja o ya se anuló.")
        detalle, queda = devoluciones.de_la_venta(con, cofre, cofre.abrir("ventas", venta))
        tuvo_devoluciones = any(d["queda"] < d["cantidad"] for d in detalle)
        if tuvo_devoluciones and queda <= 0 and all(d["queda"] <= 0 for d in detalle if d["producto_id"] is not None):
            raise HTTPException(409, "Esa venta ya se devolvió entera: no queda nada para anular.")
        nota = _nota_de_credito_si_hace_falta(con, cofre, venta["id"], datos.hechoPor.strip())
        venta = cofre.abrir("ventas", con.execute(
            "update public.ventas set anulada = now() where id = %s returning *", (venta["id"],)
        ).fetchone())
        ajuste = insertar_ajuste(con, cofre, caja, datos.hechoPor, "anular_venta", venta["id"], queda, motivo)
        # Vuelve lo que no se devolvió antes (lo devuelto ya volvió, o se descartó, con su devolución)
        vuelve: dict[int, Decimal] = {}
        for d in detalle:
            if d["producto_id"] is not None and d["queda"] > 0:
                vuelve[d["producto_id"]] = vuelve.get(d["producto_id"], Decimal(0)) + d["queda"]
        productos = []
        if vuelve:
            ids = sorted(vuelve)
            con.execute("select id from public.productos where id = any(%s) order by id for update", (ids,))  # en orden
            productos = con.execute(
                """update public.productos p set stock = p.stock + v.cantidad
                   from unnest(%s::bigint[], %s::numeric[]) as v(id, cantidad)
                   where p.id = v.id returning p.*""",
                (ids, [str(vuelve[i]) for i in ids]),
            ).fetchall()

        socio = None
        cuota = con.execute(
            "update public.cuotas set anulada = now() where venta_id = %s and anulada is null returning *", (venta["id"],)
        ).fetchone()
        if cuota is not None:
            # Si fue la última cuota que pagó, vuelve al vencimiento de antes; si después pagó otra, manda la nueva
            socio = con.execute(
                """update public.socios
                   set clases_restantes = greatest(clases_restantes - coalesce(%s, 0), 0),
                       vence = case when vence = %s then %s else vence end
                   where id = %s returning *""",
                (cuota["clases_cargadas"], cuota["vence_nuevo"], cuota["vence_antes"], cuota["socio_id"]),
            ).fetchone()

        resultado = {
            "ajuste": a_camel(ajuste),
            "venta": con_items(con, cofre, [venta])[0],
            "productos": [a_camel(p) for p in cofre.abrir_todas("productos", productos)],
            "cuota": a_camel(cofre.abrir("cuotas", cuota)),
            "socio": a_camel(cofre.abrir("socios", socio)),
            "notaCredito": None,
        }
    if nota is not None:
        # La venta ya quedó anulada. La nota de crédito sale ahora; si ARCA no contesta, queda pendiente
        # (o "enviando") y se reintenta desde Facturas, sin que se pueda emitir dos veces.
        try:
            facturacion.emitir(facturacion.ComoUsuario(usuario, llave), nota)
        except HTTPException:
            pass
        resultado["notaCredito"] = facturas.devolver(usuario, llave, nota["id"])
    return resultado


def _nota_de_credito_si_hace_falta(con, cofre: Cofre, venta_id: int, hecha_por: str) -> dict | None:
    """Si la venta tenía factura: autorizada → se crea la nota de crédito por lo que queda de ella (sale después de
    guardar; si notas de crédito parciales ya devolvieron todo, no hace falta otra); sin salir todavía → se descarta;
    saliendo para ARCA → hay que esperar (409)."""
    factura = con.execute(
        # La venta ya está trabada (for update): facturar la misma venta espera a que esto termine
        "select * from public.facturas where venta_id = %s and tipo = 'factura_c' and estado <> 'rechazada'", (venta_id,)
    ).fetchone()
    if factura is None:
        return None
    tiene = con.execute("select privado.tengo_facturacion() as si").fetchone()["si"]
    if tiene:
        # Trabada hasta el final: si el trabajador de fondo la está tomando justo ahora, se espera a que la marque
        # "enviando" (y se avisa abajo); si no, el trabajador espera, y la encuentra descartada.
        factura = con.execute("select * from privado.factura_trabar(%s)", (factura["id"],)).fetchone()
        if factura is None:
            return None
    if factura["estado"] == "enviando":
        raise HTTPException(409, "La factura de esta venta se está mandando a ARCA (o ARCA no contestó). "
                                 "Reintentala desde Facturas y después anulá la venta.")
    if factura["estado"] == "pendiente":
        if tiene and not con.execute("select privado.factura_descartar(%s) as si", (factura["id"],)).fetchone()["si"]:
            raise HTTPException(409, "La factura de esta venta justo salió para ARCA. Probá de nuevo en unos segundos.")
        return None
    # autorizada
    if not tiene:
        raise HTTPException(409, "Esta venta tiene factura y la facturación está apagada en tu cuenta: "
                                 "no se puede hacer la nota de crédito. Hablá con Mantenete.")
    # La factura está trabada (factura_trabar, arriba): ninguna nota de crédito parcial se cruza con esta
    return facturas.nueva_nota_credito(con, cofre, factura, hecha_por)


@router.post("/cajas/{caja_id}/recontar", status_code=201)
def recontar(caja_id: int, datos: Recontar, usuario: Usuario = Depends(usuario_actual), llave: Llave = Depends(llave_requerida)):
    """Corrige el efectivo contado. El conteo original queda guardado; vale el último. Solo el jefe."""
    solo_jefe(llave)
    motivo = _motivo(datos.motivo)
    with como_usuario(usuario) as con:
        cofre = Cofre(con, llave)
        caja = _caja_cerrada(con, cofre, caja_id)
        return a_camel(insertar_ajuste(con, cofre, caja, datos.hechoPor, "recontar", None, datos.efectivo, motivo))
