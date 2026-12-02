"""La cuenta de las promos del lado del servidor: la misma que hace la Caja (src/lib/promos.ts).

Antes el descuento lo calculaba SOLO la página y la API lo guardaba tal cual llegaba. Alguien que sabe un poco
podía mandar a mano "descuento 900 por una Promo 2x1 inventada" y la venta quedaba cuadrada con la caja,
el stock y la factura (hallazgo medio de la auditoría). Ahora la API vuelve a hacer la cuenta con los precios
y las promos de la base, y lo que guarda es SU cuenta, nunca la de la página.

Las reglas (si se cambia algo acá, cambiarlo también en lib/promos.ts):
1) A cada producto se le aplican sus promos (2x1, % en el producto o en su categoría).
   "mejor": se queda con la que más descuenta. "sumar": se suman (sin pasar el precio).
2) Después, la promo por medio de pago (ej.: 10 % en efectivo) va sobre lo que queda: la de mayor %.
3) El total se redondea a pesos enteros.
"""

from dataclasses import dataclass, field
from decimal import ROUND_FLOOR, ROUND_HALF_UP, Decimal

from fastapi import HTTPException

# La Caja hace la cuenta con números de JavaScript (con coma flotante) y el servidor con Decimal:
# pueden diferir en centavos. Como el total se redondea a pesos, se acepta hasta $1 de diferencia.
TOLERANCIA = Decimal(1)
PESOS = Decimal(1)
CENTAVOS = Decimal("0.01")
CIEN = Decimal(100)

PROMOS_CAMBIARON = ("Las promos de este comercio cambiaron mientras tenías la Caja abierta y el total no coincide. "
                    "Recargá la página para ver las promos de ahora y volvé a cobrar.")

# Las promos que valen hoy, para leerlas en el mismo viaje que la venta
LEER_PROMOS = "select * from public.promos where comercio_id = %s and activa order by id"


@dataclass
class Cuenta:
    subtotal: Decimal
    descuento: Decimal
    total: Decimal
    aplicadas: list[dict] = field(default_factory=list)  # [{nombre, monto}] como las guarda la venta


def _d(valor) -> Decimal:
    return valor if isinstance(valor, Decimal) else Decimal(str(valor))


def _aplica_a(promo: dict, item: dict) -> bool:
    if promo.get("producto_id"):
        return promo["producto_id"] == item["producto_id"]
    return promo.get("categoria") == item.get("categoria")


def _descuento_de(promo: dict, item: dict) -> Decimal:
    porcentaje = _d(promo["porcentaje"]) / CIEN
    if promo["tipo"] == "combo":
        grupos = (_d(item["cantidad"]) / (promo.get("cada") or 2)).to_integral_value(rounding=ROUND_FLOOR)
        return grupos * _d(item["precio_unitario"]) * porcentaje
    return _d(item["cantidad"]) * _d(item["precio_unitario"]) * porcentaje


def calcular(promos: list[dict], items: list[dict], medio: str, combinar: str) -> Cuenta:
    """promos: las filas de public.promos ya abiertas (nombre, porcentaje y categoría salen del sobre).
    items: [{producto_id, categoria, cantidad, precio_unitario}] con los precios de la base.
    No toca la base: es pura cuenta (así se prueba fácil)."""
    activas = [p for p in promos if p.get("activa", True)]
    aplicadas: dict[str, Decimal] = {}

    total = Decimal(0)
    subtotal = Decimal(0)
    for item in items:
        bruto = _d(item["cantidad"]) * _d(item["precio_unitario"])
        subtotal += bruto
        candidatas = [(p, _descuento_de(p, item)) for p in activas if p["tipo"] != "medio_pago" and _aplica_a(p, item)]
        candidatas = sorted([c for c in candidatas if c[1] > 0], key=lambda c: c[1], reverse=True)  # estable, como en JS
        usadas = candidatas[:1] if combinar == "mejor" else candidatas
        descuento = Decimal(0)
        for promo, monto in usadas:
            parte = min(monto, bruto - descuento)
            descuento += parte
            aplicadas[promo["nombre"]] = aplicadas.get(promo["nombre"], Decimal(0)) + parte
        total += bruto - descuento

    por_medio = sorted([p for p in activas if p["tipo"] == "medio_pago" and p.get("medio_pago") == medio],
                       key=lambda p: _d(p["porcentaje"]), reverse=True)
    if por_medio and total > 0:
        monto = total * _d(por_medio[0]["porcentaje"]) / CIEN
        aplicadas[por_medio[0]["nombre"]] = aplicadas.get(por_medio[0]["nombre"], Decimal(0)) + monto
        total -= monto

    if aplicadas:
        # Con promos, el total se redondea a pesos (como la Caja), sin pasarse nunca de lo que valía sin promos
        total = min(total.quantize(PESOS, rounding=ROUND_HALF_UP), subtotal)
    else:
        total = subtotal.quantize(CENTAVOS, rounding=ROUND_HALF_UP)  # sin promos: el precio justo, con centavos si tiene
    return Cuenta(
        subtotal=subtotal,
        descuento=subtotal - total,
        total=total,
        aplicadas=[{"nombre": n, "monto": float(m.quantize(PESOS, rounding=ROUND_HALF_UP))}
                   for n, m in aplicadas.items() if m.quantize(PESOS, rounding=ROUND_HALF_UP) > 0],
    )


def coincide(descuento_de_la_pagina, cuenta: Cuenta) -> bool:
    return abs(_d(descuento_de_la_pagina) - cuenta.descuento) <= TOLERANCIA


def exigir_que_coincida(descuento_de_la_pagina, cuenta: Cuenta) -> None:
    """Para las ventas en línea: si lo que mostró la Caja no es lo que dicen las promos de la base, no se cobra
    (409). Casi siempre es que el jefe cambió una promo con la Caja abierta; si se cobrara igual, el cliente
    pagaría un número distinto del que vio en la pantalla."""
    if not coincide(descuento_de_la_pagina, cuenta):
        raise HTTPException(409, PROMOS_CAMBIARON)
