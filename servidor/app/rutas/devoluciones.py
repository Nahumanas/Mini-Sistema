"""Devolución de una venta: el cliente trae algo y se le devuelve la plata (ver la migración 20261128000000).

Solo el jefe (con su PIN). Todo en UNA transacción, o no pasa nada:
  - lo devuelto vuelve al stock, o se descarta (roto o vencido) y queda un retiro, como lo que se tira;
  - la plata sale de la caja abierta de HOY, con el medio que elija el jefe (por defecto, el de la venta).
    Se cuenta el día de la devolución: la venta de otro día y las cajas cerradas quedan como estaban.
    Con Mercado Pago (o transferencia, o tarjeta) la plata se devuelve desde esa app: Mantenete solo lo anota;
  - si la venta tenía factura autorizada por ARCA, sale sola la nota de crédito por lo devuelto (si la factura
    todavía no tiene respuesta de ARCA, hay que esperar: no se puede hacer la nota de crédito de algo sin CAE).

La plata: lo devuelto a precio de lista, con el mismo descuento que tuvo la venta (en proporción), igual que la nota
de crédito parcial. Si con esta se devuelve todo lo que queda de la venta, va justo lo que queda (así los centavos de
cada redondeo no dejan un resto suelto).

Sin cruces: primero se traba el comercio (como una venta, un relevo o un cierre: la caja no se cierra en el medio) y
después la venta (otra devolución o una anulación de la misma venta espera, y después ve lo que hizo esta).
"""

import json
from collections import defaultdict
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from psycopg import Connection, errors
from pydantic import BaseModel, Field

from .. import arca, facturacion
from ..autenticacion import Usuario, usuario_actual
from ..base import como_usuario
from ..cifrado import Llave
from ..formato import a_camel
from ..llaves import llave_requerida
from ..permisos import solo_jefe
from ..sobres import Cofre
from . import facturas
from .comun import HOY_ARGENTINA

router = APIRouter(tags=["Devoluciones"])

Medio = Literal["efectivo", "debito", "credito", "transferencia", "mercadopago"]
DESTINOS = ("stock", "roto", "vencido")
# Lo descartado queda como un retiro (como lo que se tira o se vence en Vencimientos)
MOTIVO_RETIRO = {"roto": "tirado", "vencido": "vencido"}

DE_MAS = ("Eso pasa lo que queda por devolver de la venta (puede que otra devolución se haya hecho recién). "
          "Recargá la pantalla y probá de nuevo.")

# Las devoluciones con lo que se devolvió. renglon: qué renglón de la venta (0 = el primero, en el orden de la venta),
# como los items de la venta en la página. La condición ({}) la pone cada uno (no viene de lo que escribió alguien).
LEER = """select dv.*, v.numero as venta_numero, v.anulada is not null as venta_anulada
          from public.devoluciones dv join public.ventas v on v.id = dv.venta_id
          where {} order by dv.fecha, dv.id"""
LEER_ITEMS = """select i.*, (select count(*) from public.ventas_detalle d
                             where d.venta_id = dv.venta_id and d.id < i.detalle_id)::int as renglon
                from public.devoluciones_items i join public.devoluciones dv on dv.id = i.devolucion_id
                where i.devolucion_id in (select dv.id from public.devoluciones dv where {}) order by i.id"""


def armar(cofre: Cofre, devoluciones: list[dict], items: list[dict]) -> list[dict]:
    """Las devoluciones (sin abrir) con sus renglones, como las usa la página."""
    por_devolucion: dict[int, list[dict]] = defaultdict(list)
    for i in cofre.abrir_todas("devoluciones_items", items):
        por_devolucion[i["devolucion_id"]].append(a_camel({
            "renglon": i["renglon"], "producto_id": i["producto_id"], "nombre": i["nombre"], "categoria": i["categoria"],
            "cantidad": i["cantidad"], "precio_unitario": i["precio_unitario"], "costo_unitario": i["costo_unitario"],
            "destino": i["destino"],
        }))
    return [{**a_camel(d), "items": por_devolucion[d["id"]]} for d in cofre.abrir_todas("devoluciones", devoluciones)]


def de_la_venta(con: Connection, cofre: Cofre, venta: dict) -> tuple[list[dict], Decimal]:
    """Los renglones de una venta (abiertos, en orden) con cuánto queda por devolver de cada uno ("queda"), y la
    plata que queda por devolver (el total menos lo que ya se devolvió). La venta tiene que venir abierta."""
    detalle = cofre.abrir_todas("ventas_detalle", con.execute(
        "select * from public.ventas_detalle where venta_id = %s order by id", (venta["id"],)).fetchall())
    devuelto = {f["detalle_id"]: f["cantidad"] for f in con.execute(
        """select i.detalle_id, sum(i.cantidad) as cantidad from public.devoluciones_items i
           join public.devoluciones dv on dv.id = i.devolucion_id
           where dv.venta_id = %s group by i.detalle_id""", (venta["id"],)).fetchall()}
    for d in detalle:
        d["queda"] = max(Decimal(str(d["cantidad"])) - Decimal(str(devuelto.get(d["id"], 0))), Decimal(0))
    previas = cofre.abrir_todas("devoluciones", con.execute(
        "select comercio_id, sobre from public.devoluciones where venta_id = %s", (venta["id"],)).fetchall())
    plata = arca.plata(venta["total"]) - sum((arca.plata(p["monto"]) for p in previas), Decimal(0))
    return detalle, max(plata, Decimal(0))


def _importe(renglon: dict, cantidad: Decimal) -> Decimal:
    return arca.plata(cantidad * Decimal(str(renglon["precio_unitario"])))


def cuanto(venta: dict, detalle: list[dict], queda: Decimal, elegidos: list[tuple[dict, Decimal]]) -> Decimal:
    """La plata de una devolución (ver arriba): lo devuelto a precio de lista con el descuento de la venta, en
    proporción; si devuelve todo lo que queda, justo lo que queda. Nunca más de lo que queda."""
    por_renglon: dict[int, Decimal] = defaultdict(Decimal)
    for r, c in elegidos:
        por_renglon[r["id"]] += c
    con_algo = [d for d in detalle if d["queda"] > 0]
    if con_algo and all(por_renglon.get(d["id"], Decimal(0)) == d["queda"] for d in con_algo):
        return queda
    bruto = sum((_importe(r, c) for r, c in elegidos), Decimal(0))
    subtotal = sum((_importe(d, Decimal(str(d["cantidad"]))) for d in detalle), Decimal(0))
    if subtotal <= 0:
        return Decimal(0)
    return min(arca.plata(bruto * arca.plata(venta["total"]) / subtotal), queda)


class RenglonDevuelto(BaseModel):
    renglon: int = Field(ge=0, le=499)  # el renglón de la venta: 0 = el primero (el orden de los items de la venta)
    cantidad: Decimal = Field(gt=0, max_digits=14, decimal_places=3)
    destino: Literal["stock", "roto", "vencido"] = "stock"  # roto o vencido: se descarta (no vuelve al stock)


class Devolver(BaseModel):
    items: list[RenglonDevuelto] = Field(min_length=1, max_length=500)
    medioPago: Medio
    motivo: str = Field(max_length=200)
    hechaPor: str = Field(default="Jefe", max_length=100)


def _error_de_la_base(error: errors.Error) -> HTTPException:
    texto = str(error)
    if "CAJA_CERRADA" in texto:
        return HTTPException(409, "La caja se cerró recién. Abrila de nuevo para hacer la devolución.")
    if "VENTA_ANULADA" in texto:
        return HTTPException(409, "Esa venta se anuló recién: ya no tiene nada para devolver.")
    if "RENGLON_INVALIDO" in texto:
        return HTTPException(422, "Ese renglón no es un producto de esta venta.")
    return HTTPException(409, DE_MAS)


@router.post("/ventas/{venta_id}/devolucion", status_code=201)
def devolver(venta_id: int, datos: Devolver, usuario: Usuario = Depends(usuario_actual),
             llave: Llave = Depends(llave_requerida)):
    """La devolución de una venta (ver arriba). Contesta la devolución, los productos que cambiaron de stock, los
    retiros de lo descartado y la nota de crédito (si salió una)."""
    solo_jefe(llave)
    motivo = datos.motivo.strip()
    if not motivo:
        raise HTTPException(422, "Escribí el motivo: es lo que explica la devolución más adelante.")
    hecha_por = datos.hechaPor.strip() or "Jefe"
    try:
        with como_usuario(usuario, llave, "devolucion") as con:
            cofre = Cofre(con, llave)
            fila = con.execute("select comercio_id from public.ventas where id = %s", (venta_id,)).fetchone()
            if fila is None:
                raise HTTPException(404, "No existe esa venta.")
            comercio_id = fila["comercio_id"]
            cofre.comercio(comercio_id, bloquear=True)  # trabado: que no se cierre la caja (ni haya un relevo) en el medio
            caja = con.execute(
                f"""select id, comercio_id, (abierta at time zone 'America/Argentina/Buenos_Aires')::date = {HOY_ARGENTINA} as de_hoy,
                           to_char(abierta at time zone 'America/Argentina/Buenos_Aires', 'DD/MM') as dia
                    from public.cajas where comercio_id = %s and cerrada is null""", (comercio_id,)).fetchone()
            if caja is None:
                raise HTTPException(409, "La caja está cerrada. Abrila para hacer la devolución: la plata sale de la caja de hoy.")
            if not caja["de_hoy"]:
                raise HTTPException(409, f"La caja abierta es del {caja['dia']}. Cerrala y abrí la de hoy para hacer la "
                                         "devolución (se cuenta el día que se devuelve).")
            venta = con.execute("select * from public.ventas where id = %s for update", (venta_id,)).fetchone()
            if venta["anulada"] is not None:
                raise HTTPException(409, "Esa venta está anulada: no tiene nada para devolver.")
            if con.execute("select 1 from public.cuotas where venta_id = %s", (venta_id,)).fetchone():
                raise HTTPException(409, "Esa venta es la cuota de un socio: las cuotas no se devuelven acá. Si hubo un "
                                         "error, anulala desde Cajas anteriores.")
            venta = cofre.abrir("ventas", venta)
            detalle, queda = de_la_venta(con, cofre, venta)

            # Lo que se devuelve, por renglón (el mismo renglón puede venir dos veces: una parte vuelve y otra se tira)
            pedido: dict[tuple[int, str], Decimal] = defaultdict(Decimal)
            for r in datos.items:
                pedido[(r.renglon, r.destino)] += r.cantidad
            por_renglon: dict[int, Decimal] = defaultdict(Decimal)
            for (i, _destino), c in pedido.items():
                if i >= len(detalle) or detalle[i]["producto_id"] is None:
                    raise HTTPException(422, "Ese renglón no es un producto de esta venta.")
                por_renglon[i] += c
            for i, c in por_renglon.items():
                d = detalle[i]
                if c > d["queda"]:
                    raise HTTPException(422, f"De {d['nombre']} queda{'' if d['queda'] == 1 else 'n'} "
                                             f"{d['queda'].normalize():f} para devolver." if d["queda"] > 0
                                        else f"{d['nombre']} ya se devolvió entero.")
            monto = cuanto(venta, detalle, queda, [(detalle[i], c) for i, c in por_renglon.items()])

            nota = _nota_de_credito(con, cofre, venta, detalle, por_renglon, hecha_por)

            # El registro (la base vuelve a controlar que no se devuelva de más, con la venta trabada)
            sobre = cofre.cerrar("devoluciones", comercio_id, {"monto": monto, "motivo": motivo})
            items = [{"detalle_id": detalle[i]["id"], "cantidad": str(c), "destino": destino,
                      "sobre": cofre.cerrar("devoluciones_items", comercio_id, {
                          "nombre": detalle[i]["nombre"], "categoria": detalle[i]["categoria"],
                          "precio_unitario": detalle[i]["precio_unitario"], "costo_unitario": detalle[i]["costo_unitario"]})}
                     for (i, destino), c in sorted(pedido.items())]
            devolucion = con.execute("select * from privado.devolucion_nueva(%s::jsonb, %s::jsonb)", (json.dumps({
                "comercio_id": comercio_id, "venta_id": venta_id, "caja_id": caja["id"], "medio_pago": datos.medioPago,
                "hecha_por": hecha_por, "nota_credito_id": nota["id"] if nota else None, "sobre": sobre,
            }), json.dumps(items))).fetchone()

            # El stock: lo que vuelve, de una (los productos trabados en orden, como en una venta: sin cruces)
            vuelve: dict[int, Decimal] = defaultdict(Decimal)
            for (i, destino), c in pedido.items():
                if destino == "stock":
                    vuelve[detalle[i]["producto_id"]] += c
            productos = []
            if vuelve:
                ids = sorted(vuelve)
                con.execute("select id from public.productos where id = any(%s) order by id for update", (ids,))
                productos = con.execute(
                    """update public.productos p set stock = p.stock + v.cantidad
                       from unnest(%s::bigint[], %s::numeric[]) as v(id, cantidad)
                       where p.id = v.id and p.comercio_id = %s returning p.*""",
                    (ids, [str(vuelve[i]) for i in ids], comercio_id)).fetchall()
            # Lo descartado: un retiro a costo (lo que costó cuando se vendió), como lo que se tira en Vencimientos
            retiros = []
            for (i, destino), c in sorted(pedido.items()):
                if destino == "stock":
                    continue
                d = detalle[i]
                costo = arca.plata(c * Decimal(str(d["costo_unitario"] or 0)))
                retiros.append(con.execute(
                    """insert into public.retiros (comercio_id, producto_id, cantidad, motivo, sobre)
                       values (%s, %s, %s, %s, %s) returning *""",
                    (comercio_id, d["producto_id"], c, MOTIVO_RETIRO[destino],
                     cofre.cerrar("retiros", comercio_id, {"nombre": d["nombre"], "costo": costo}))).fetchone())

            cond = "dv.id = %s"
            filas = con.execute(LEER.format(cond), (devolucion["id"],)).fetchall()
            renglones = con.execute(LEER_ITEMS.format(cond), (devolucion["id"],)).fetchall()
            resultado = {
                "devolucion": armar(cofre, filas, renglones)[0],
                "productos": [a_camel(p) for p in cofre.abrir_todas("productos", productos)],
                "retiros": [a_camel(r) for r in cofre.abrir_todas("retiros", retiros)],
                "notaCredito": None,
            }
    except (errors.CheckViolation, errors.NoDataFound) as error:
        raise _error_de_la_base(error) from None
    except errors.InsufficientPrivilege as error:
        raise facturacion.sin_permiso(error) from None
    if nota is not None:
        # La devolución ya quedó guardada. La nota de crédito sale ahora; si ARCA no contesta, queda pendiente
        # (o "enviando") y se reintenta desde Facturas, sin que se pueda emitir dos veces.
        try:
            facturacion.emitir(facturacion.ComoUsuario(usuario, llave), nota)
        except HTTPException:
            pass
        resultado["notaCredito"] = facturas.devolver(usuario, llave, nota["id"])
    return resultado


def _nota_de_credito(con: Connection, cofre: Cofre, venta: dict, detalle: list[dict], por_renglon: dict[int, Decimal],
                     hecha_por: str) -> dict | None:
    """Si la venta tiene factura autorizada: la nota de crédito (pendiente) por lo devuelto, que sale después de
    guardar. Sin factura (o rechazada), nada. Una factura sin respuesta de ARCA todavía frena la devolución: no se
    puede hacer la nota de crédito de algo sin CAE, y la plata no se devuelve sin su papel.

    Lo que ya tenía nota de crédito no se repite. Por renglón: lo devuelto (con las devoluciones de antes y esta)
    menos lo que ya tiene nota de crédito (por ejemplo, una parcial hecha a mano desde Facturas). Si la de Facturas
    era por otra cosa, falta papel, y se completa con otra parcial desde Facturas; al revés (dos notas de crédito por
    lo mismo) no se podría arreglar, porque una nota de crédito autorizada no se borra."""
    factura = con.execute(
        "select * from public.facturas where venta_id = %s and tipo = 'factura_c' and estado <> 'rechazada'", (venta["id"],)
    ).fetchone()
    if factura is None:
        return None
    tiene = con.execute("select privado.tengo_facturacion() as si").fetchone()["si"]
    if not tiene:
        raise HTTPException(409, "Esta venta tiene factura y la facturación está apagada en tu cuenta: no se puede hacer "
                                 "la nota de crédito de la devolución. Hablá con Mantenete.")
    # Trabada hasta el final: ninguna otra nota de crédito de esta factura (ni el trabajador de fondo) se cruza
    factura = con.execute("select * from privado.factura_trabar(%s)", (factura["id"],)).fetchone()
    if factura is None:
        return None
    if factura["estado"] != "autorizada":
        raise HTTPException(409, "La factura de esta venta todavía no tiene respuesta de ARCA. Esperá a que salga (o "
                                 "reintentala desde Facturas) y después hacé la devolución.")
    renglones, plata = facturas.lo_que_queda(con, cofre, factura)
    if plata <= 0:
        return None
    por_id = {r["id"]: r for r in renglones}
    parcial = {}
    for item_id, (devuelto_antes, este) in _por_renglon_de_factura(detalle, renglones, por_renglon).items():
        r = por_id[item_id]
        acreditado = Decimal(str(r["cantidad"])) - r["queda"]
        falta = min(max(devuelto_antes + este - acreditado, Decimal(0)), este, r["queda"])
        if falta > 0:
            parcial[item_id] = falta
    if not parcial:
        return None  # todo lo devuelto ya tenía su nota de crédito
    return facturas.nueva_nota_credito(con, cofre, factura, hecha_por, parcial)


def _por_renglon_de_factura(detalle: list[dict], renglones: list[dict], por_renglon: dict[int, Decimal]
                            ) -> dict[int, tuple[Decimal, Decimal]]:
    """Cada renglón de la venta con el suyo de la factura (salen en el mismo orden y con el mismo producto; si no
    coinciden, el primero del mismo producto). Por renglón de la factura (su id): (lo devuelto antes, lo de ahora)."""
    mismos = len(renglones) == len(detalle) and all(r["producto_id"] == d["producto_id"] for r, d in zip(renglones, detalle))
    resultado: dict[int, tuple[Decimal, Decimal]] = {}
    for i, d in enumerate(detalle):
        if d["producto_id"] is None:
            continue
        r = renglones[i] if mismos else next((x for x in renglones if x["producto_id"] == d["producto_id"]), None)
        if r is None:
            continue
        antes, ahora = resultado.get(r["id"], (Decimal(0), Decimal(0)))
        resultado[r["id"]] = (antes + Decimal(str(d["cantidad"])) - d["queda"], ahora + por_renglon.get(i, Decimal(0)))
    return {k: v for k, v in resultado.items() if v[1] > 0}
