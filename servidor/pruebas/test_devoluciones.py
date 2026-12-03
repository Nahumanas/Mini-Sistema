"""Devolución de una venta: stock (o descarte), la plata de la caja de hoy y la nota de crédito sola.

Como en test_facturas.py, ARCA de verdad nunca se toca: contesta el ARCA de mentira.
"""

import subprocess
from decimal import Decimal

import httpx
import pytest

from .conftest import BASE, PIN_DE_PRUEBA, cargar_empleado, crear_promo, crear_usuario
from .test_concurrencia import a_la_vez, api  # noqa: F401 (api: la API corriendo de verdad, para pedidos a la vez)
from .test_facturas import _kiosco_con_facturacion, _vender, afip  # noqa: F401
from .test_parte_3 import _sql


def _kiosco(cliente, email: str, precio=1500, costo=900, inicial=1000):
    ana = crear_usuario(email)
    cid = cliente.post("/comercios", json={"nombre": "Kiosco", "rubro": "kiosco"}, headers=ana).json()["id"]
    producto = cliente.post(f"/comercios/{cid}/productos", json={"nombre": "Alfajor", "precioVenta": precio, "costo": costo,
                                                                "stock": 50}, headers=ana).json()
    assert cliente.post(f"/comercios/{cid}/caja/abrir", json={"responsable": "Ana", "montoInicial": inicial},
                        headers=ana).status_code == 201
    return ana, cid, producto


def _devolver(cliente, quien, venta_id, *items, medio="efectivo", motivo="Vino fallado"):
    """items: (renglón de la venta, cantidad, destino)."""
    return cliente.post(f"/ventas/{venta_id}/devolucion", json={
        "items": [{"renglon": r, "cantidad": c, "destino": d} for r, c, d in items],
        "medioPago": medio, "motivo": motivo, "hechaPor": "Ana"}, headers=quien)


def _stock(producto_id: int) -> Decimal:
    return Decimal(_sql(f"select stock from public.productos where id = {producto_id}"))


def _cerrar(cliente, ana, cid, contado=0) -> dict:
    r = cliente.post(f"/comercios/{cid}/caja/cerrar", json={"efectivoContado": contado}, headers=ana)
    assert r.status_code == 200, r.text
    return r.json()


def _control(cliente, ana, cid) -> dict:
    r = cliente.get(f"/comercios/{cid}/control-de-cuentas", headers=ana)
    assert r.status_code == 200, r.text
    return r.json()


# ---------------------------------------------------------------- lo básico

def test_devolver_vuelve_al_stock_y_la_plata_sale_de_la_caja_de_hoy(cliente):
    ana, cid, producto = _kiosco(cliente, "ana.devolucion@gmail.com")
    venta = _vender(cliente, ana, cid, producto, cantidad=3)  # 3 x 1.500 = 4.500 en efectivo
    assert _stock(producto["id"]) == 47

    r = _devolver(cliente, ana, venta["id"], (0, 1, "stock"))
    assert r.status_code == 201, r.text
    d = r.json()["devolucion"]
    assert d["monto"] == 1500 and d["medioPago"] == "efectivo" and d["motivo"] == "Vino fallado" and d["hechaPor"] == "Ana"
    assert d["ventaId"] == venta["id"] and d["ventaNumero"] == venta["numero"] and d["ventaAnulada"] is False
    assert [(i["renglon"], i["cantidad"], i["destino"], i["nombre"], i["precioUnitario"]) for i in d["items"]] == [
        (0, 1, "stock", "Alfajor", 1500)]
    assert r.json()["notaCredito"] is None and r.json()["retiros"] == []
    assert [p["stock"] for p in r.json()["productos"]] == [48] and _stock(producto["id"]) == 48

    # La página la recibe al entrar (con la caja de hoy)
    inicio = cliente.get("/inicio", headers=ana).json()
    assert [x["id"] for x in inicio["devoluciones"]] == [d["id"]] and inicio["devoluciones"][0]["cajaId"] == d["cajaId"]

    # Al cerrar: 1.000 con que abrió + 4.500 cobrados - 1.500 devueltos
    caja = _cerrar(cliente, ana, cid, contado=4000)
    assert caja["efectivoEsperado"] == 4000
    assert _control(cliente, ana, cid)["cierra"]


def test_lo_roto_o_vencido_no_vuelve_al_stock_y_queda_como_retiro(cliente):
    ana, cid, producto = _kiosco(cliente, "ana.descarte@gmail.com")
    venta = _vender(cliente, ana, cid, producto, cantidad=3)
    r = _devolver(cliente, ana, venta["id"], (0, 1, "roto"), (0, 1, "vencido"), (0, 1, "stock"))
    assert r.status_code == 201, r.text
    assert r.json()["devolucion"]["monto"] == 4500  # todo lo que queda: justo el total
    assert _stock(producto["id"]) == 48  # solo volvió 1
    retiros = sorted((x["motivo"], x["cantidad"], x["costo"], x["nombre"]) for x in r.json()["retiros"])
    assert retiros == [("tirado", 1, 900, "Alfajor"), ("vencido", 1, 900, "Alfajor")]
    # Lo descartado entra (con la devolución) y sale (como retiro): el stock cierra
    assert _control(cliente, ana, cid)["cierra"]


def test_solo_el_jefe_con_motivo_y_sin_pasarse(cliente):
    ana, cid, producto = _kiosco(cliente, "ana.devjefe@gmail.com")
    venta = _vender(cliente, ana, cid, producto, cantidad=2)
    cargar_empleado(cliente, ana, cid, "Martina")
    cliente.put(f"/comercios/{cid}/codigo-empleados", json={"pin": PIN_DE_PRUEBA, "codigo": "739152"}, headers=ana)
    llave = cliente.post(f"/comercios/{cid}/llave-empleado", json={"codigo": "739152", "nombre": "Martina"}, headers=ana).json()
    martina = {**ana, "X-Llave": llave["llave"]}
    assert _devolver(cliente, martina, venta["id"], (0, 1, "stock")).status_code == 403
    # La empleada tampoco puede anular ni recontar desde la API (la pantalla ya era solo del jefe)
    assert cliente.post("/cajas/1/recontar", json={"efectivo": 0, "hechoPor": "M", "motivo": "x"}, headers=martina).status_code == 403
    assert _devolver(cliente, ana, venta["id"], (0, 1, "stock"), motivo="   ").status_code == 422
    r = _devolver(cliente, ana, venta["id"], (0, 3, "stock"))
    assert r.status_code == 422 and "quedan 2" in r.json()["detail"]
    assert _devolver(cliente, ana, venta["id"], (1, 1, "stock")).status_code == 422  # no hay segundo renglón
    assert _devolver(cliente, ana, venta["id"], (0, 2, "stock")).status_code == 201
    r = _devolver(cliente, ana, venta["id"], (0, 1, "stock"))
    assert r.status_code == 422 and "entero" in r.json()["detail"]
    beto = crear_usuario("beto.devolucion@gmail.com")
    assert _devolver(cliente, beto, venta["id"], (0, 1, "stock")).status_code == 404
    assert _stock(producto["id"]) == 50


def test_la_plata_lleva_el_descuento_de_la_venta_y_la_ultima_va_justa(cliente):
    """3 x $ 33,33 = $ 99,99 con 11 % de promo = $ 88,99 → $ 89 (la promo redondea a pesos): de a una dan
    $ 29,67, $ 29,67 y la última lo que queda ($ 29,66)."""
    ana, cid, producto = _kiosco(cliente, "ana.devcentavos@gmail.com", precio=33.33)
    crear_promo(cliente, ana, cid, 11, productoId=producto["id"])
    venta = _vender(cliente, ana, cid, producto, cantidad=3, descuento=10.99)
    assert venta["total"] == 89
    montos = [_devolver(cliente, ana, venta["id"], (0, 1, "stock")).json()["devolucion"]["monto"] for _ in range(3)]
    assert montos == [29.67, 29.67, 29.66]


def test_otro_medio_y_la_caja_tiene_que_ser_la_de_hoy(cliente):
    ana, cid, producto = _kiosco(cliente, "ana.devmedio@gmail.com")
    venta = _vender(cliente, ana, cid, producto, cantidad=2)
    # Con Mercado Pago (se devuelve desde la app de MP): no sale efectivo de la caja
    assert _devolver(cliente, ana, venta["id"], (0, 1, "stock"), medio="mercadopago").status_code == 201
    assert _devolver(cliente, ana, venta["id"], (0, 1, "stock"), medio="cheque").status_code == 422
    caja = _cerrar(cliente, ana, cid)
    assert caja["efectivoEsperado"] == 1000 + 3000

    otra = _vender_con_caja_nueva(cliente, ana, cid, producto)
    _cerrar(cliente, ana, cid)
    r = _devolver(cliente, ana, otra["id"], (0, 1, "stock"))
    assert r.status_code == 409 and "cerrada" in r.json()["detail"]
    # Una caja que quedó abierta de ayer: primero se cierra
    caja = cliente.post(f"/comercios/{cid}/caja/abrir", json={"responsable": "Ana"}, headers=ana).json()
    _sql(f"update public.cajas set abierta = abierta - interval '1 day' where id = {caja['id']}")
    r = _devolver(cliente, ana, otra["id"], (0, 1, "stock"))
    assert r.status_code == 409 and "abrí la de hoy" in r.json()["detail"]


def _vender_con_caja_nueva(cliente, ana, cid, producto) -> dict:
    assert cliente.post(f"/comercios/{cid}/caja/abrir", json={"responsable": "Ana"}, headers=ana).status_code == 201
    return _vender(cliente, ana, cid, producto, cantidad=2)


def test_una_venta_de_otra_caja_no_toca_esa_caja(cliente):
    ana, cid, producto = _kiosco(cliente, "ana.devayer@gmail.com")
    venta = _vender(cliente, ana, cid, producto, cantidad=2)
    ayer = _cerrar(cliente, ana, cid, contado=4000)
    assert ayer["efectivoEsperado"] == 4000
    hoy = cliente.post(f"/comercios/{cid}/caja/abrir", json={"responsable": "Ana", "montoInicial": 2000}, headers=ana).json()
    d = _devolver(cliente, ana, venta["id"], (0, 1, "stock")).json()["devolucion"]
    assert d["cajaId"] == hoy["id"]
    # La caja de ayer queda como estaba; la de hoy da 2.000 - 1.500
    assert _sql(f"select count(*) from public.ajustes_caja where caja_id = {ayer['id']}") == "0"
    assert _cerrar(cliente, ana, cid, contado=500)["efectivoEsperado"] == 500


def test_el_relevo_cuenta_las_devoluciones_de_su_turno(cliente):
    ana, cid, producto = _kiosco(cliente, "ana.devrelevo@gmail.com", inicial=0)
    cargar_empleado(cliente, ana, cid, "Martina")
    cargar_empleado(cliente, ana, cid, "Lucía")
    venta = _vender(cliente, ana, cid, producto, cantidad=4)  # 6.000
    _devolver(cliente, ana, venta["id"], (0, 1, "stock"))  # - 1.500 en el turno de Ana
    r = cliente.post(f"/comercios/{cid}/caja/relevo", json={"entra": "Martina", "efectivoContado": 4500}, headers=ana)
    assert r.status_code == 201, r.text
    relevo = r.json()["relevo"]
    assert relevo["esperado"] == 4500 and relevo["diferencia"] == 0 and relevo["ultimaDevolucionId"] is not None
    _devolver(cliente, ana, venta["id"], (0, 1, "stock"))  # - 1.500 en el turno de Martina
    r = cliente.post(f"/comercios/{cid}/caja/relevo", json={"entra": "Lucía", "efectivoContado": 3000}, headers=ana)
    assert r.status_code == 201, r.text
    assert r.json()["relevo"]["esperado"] == 3000


# ---------------------------------------------------------------- anular después

def test_anular_despues_de_una_devolucion_anula_solo_lo_que_queda(cliente):
    ana, cid, producto = _kiosco(cliente, "ana.devanular@gmail.com", inicial=0)
    venta = _vender(cliente, ana, cid, producto, cantidad=3)  # 4.500
    _devolver(cliente, ana, venta["id"], (0, 1, "stock"), (0, 1, "roto"))  # 3.000 devueltos, 1 vuelve y 1 se tira
    assert _stock(producto["id"]) == 48
    caja = _cerrar(cliente, ana, cid, contado=1500)
    assert caja["efectivoEsperado"] == 1500
    r = cliente.post(f"/cajas/{caja['id']}/anular-venta", json={"ventaId": venta["id"], "hechoPor": "Ana", "motivo": "se cobró mal"},
                     headers=ana)
    assert r.status_code == 201, r.text
    assert r.json()["ajuste"]["monto"] == 1500  # lo que no se había devuelto
    assert _stock(producto["id"]) == 49  # vuelve solo el que quedaba (el roto no)
    # Ni la venta ni su devolución cuentan más; el roto sigue como retiro
    assert cliente.get("/inicio", headers=ana).json()["devoluciones"][0]["ventaAnulada"] is True
    assert _control(cliente, ana, cid)["cierra"]
    # Y una venta anulada no se devuelve
    assert _devolver(cliente, ana, venta["id"], (0, 1, "stock")).status_code == 409


def test_una_venta_devuelta_entera_no_se_anula(cliente):
    ana, cid, producto = _kiosco(cliente, "ana.devtoda@gmail.com")
    venta = _vender(cliente, ana, cid, producto, cantidad=2)
    _devolver(cliente, ana, venta["id"], (0, 2, "stock"))
    caja = _cerrar(cliente, ana, cid)
    r = cliente.post(f"/cajas/{caja['id']}/anular-venta", json={"ventaId": venta["id"], "hechoPor": "Ana", "motivo": "x"}, headers=ana)
    assert r.status_code == 409 and "entera" in r.json()["detail"]


# ---------------------------------------------------------------- con factura de ARCA

def test_con_factura_autorizada_sale_sola_la_nota_de_credito(cliente, afip):
    ana, cid, producto, pv = _kiosco_con_facturacion(cliente, "ana.devfactura@gmail.com")
    crear_promo(cliente, ana, cid, 10, productoId=producto["id"])
    venta = _vender(cliente, ana, cid, producto, cantidad=3, descuento=450)  # 4.050
    factura = cliente.post(f"/ventas/{venta['id']}/facturar", json={}, headers=ana).json()
    assert factura["estado"] == "autorizada"
    r = _devolver(cliente, ana, venta["id"], (0, 1, "stock"))
    assert r.status_code == 201, r.text
    nota = r.json()["notaCredito"]
    assert r.json()["devolucion"]["monto"] == 1350 and r.json()["devolucion"]["notaCreditoId"] == nota["id"]
    assert nota["estado"] == "autorizada" and nota["impTotal"] == 1350 and nota["asociadaId"] == factura["id"]
    assert afip.comprobantes[(pv, 13, 1)]["ImpTotal"] == "1350.00"


def test_lo_que_ya_tenia_nota_de_credito_no_se_repite(cliente, afip):
    ana, cid, producto, pv = _kiosco_con_facturacion(cliente, "ana.devyanc@gmail.com")
    venta = _vender(cliente, ana, cid, producto, cantidad=3)
    factura = cliente.post(f"/ventas/{venta['id']}/facturar", json={}, headers=ana).json()
    # Desde Facturas ya se hizo la NC de 1 (solo el papel)
    r = cliente.post(f"/facturas/{factura['id']}/nota-credito", json={"items": [{"itemId": factura["items"][0]["id"], "cantidad": 1}]},
                     headers=ana)
    assert r.status_code == 201
    # Ahora el cliente devuelve 2: la plata es por 2, la nota de crédito solo por la que faltaba
    r = _devolver(cliente, ana, venta["id"], (0, 2, "stock"))
    assert r.json()["devolucion"]["monto"] == 3000 and r.json()["notaCredito"]["impTotal"] == 1500
    # La última: lleva la suya (la de Facturas ya cubría una de las devueltas antes)
    r = _devolver(cliente, ana, venta["id"], (0, 1, "stock"))
    assert r.status_code == 201 and r.json()["notaCredito"]["impTotal"] == 1500
    assert _sql(f"select sum(imp_total) from public.facturas where asociada_id = {factura['id']}") == "4500.00"


def test_una_factura_sin_respuesta_de_arca_frena_la_devolucion(cliente, afip):
    ana, cid, producto, pv = _kiosco_con_facturacion(cliente, "ana.devpendiente@gmail.com")
    venta = _vender(cliente, ana, cid, producto, cantidad=2)
    afip.cortar_antes = 1  # se corta antes de llegar a ARCA: queda "enviando", sin CAE
    assert cliente.post(f"/ventas/{venta['id']}/facturar", json={}, headers=ana).json()["estado"] == "enviando"
    r = _devolver(cliente, ana, venta["id"], (0, 1, "stock"))
    assert r.status_code == 409 and "ARCA" in r.json()["detail"]
    assert _stock(producto["id"]) == 48  # no se tocó nada


# ---------------------------------------------------------------- que no se cambie ni se cruce

def _como_jefe(email: str, sql: str) -> subprocess.CompletedProcess:
    """Una consulta directa a la base con el rol de la API (mantenete_api_backend) y la sesión del jefe: lo que frena la
    base aunque la API se equivoque. (El navegador, authenticated, ya no puede ni eso: ver test_cerrar_data_api.py.)"""
    uid = _sql(f"select usuario_id from public.duenos where email = '{email}'")
    return subprocess.run(["psql", "-qAt", "-v", "ON_ERROR_STOP=1", "-d", BASE, "-c",
                           f"set request.jwt.claim.sub = '{uid}'; set role mantenete_api_backend; {sql}"], capture_output=True, text=True)


def test_el_registro_no_se_cambia_ni_se_borra(cliente):
    ana, cid, producto = _kiosco(cliente, "ana.devfija@gmail.com")
    venta = _vender(cliente, ana, cid, producto, cantidad=2)
    d = _devolver(cliente, ana, venta["id"], (0, 1, "stock")).json()["devolucion"]
    for sql in (f"update public.devoluciones set medio_pago = 'debito' where id = {d['id']}",
                f"delete from public.devoluciones where id = {d['id']}",
                f"insert into public.devoluciones_items (comercio_id, devolucion_id, detalle_id, producto_id, cantidad, destino, sobre) "
                f"select comercio_id, devolucion_id, detalle_id, producto_id, 5, destino, sobre from public.devoluciones_items "
                f"where devolucion_id = {d['id']}"):
        assert _como_jefe("ana.devfija@gmail.com", sql).returncode != 0, sql
    # Ni el dueño de la base la cambia
    r = subprocess.run(["psql", "-qAt", "-d", BASE, "-c", f"update public.devoluciones set hecha_por = 'X' where id = {d['id']}"],
                       capture_output=True, text=True)
    assert r.returncode != 0 and "no se modifica" in r.stderr
    # Y la venta con devoluciones no se puede borrar
    # (la ve: el RLS no es lo que frena)
    assert _como_jefe("ana.devfija@gmail.com", f"select count(*) from public.devoluciones where id = {d['id']}").stdout.strip() == "1"
    assert _como_jefe("ana.devfija@gmail.com", f"delete from public.ventas where id = {venta['id']}").returncode != 0
    assert _sql(f"select count(*) from public.devoluciones where id = {d['id']}") == "1"


# El mismo sobre con otro número de fila (la base no deja repetir el número de otro sobre)
_OTRA_FILA = "'v2:' || gen_random_uuid() || ':' || split_part(sobre, ':', 3)"


def test_la_base_no_deja_devolver_de_mas_aunque_la_api_se_equivoque(cliente):
    """La red de seguridad: llamando a la función directo (como lo haría una API con un error), con la venta trabada."""
    ana, cid, producto = _kiosco(cliente, "ana.devbase@gmail.com")
    venta = _vender(cliente, ana, cid, producto, cantidad=1)
    d = _devolver(cliente, ana, venta["id"], (0, 1, "stock")).json()["devolucion"]
    # Los mismos datos de la que ya se hizo, otra vez
    datos = _sql(f"select jsonb_build_object('comercio_id', comercio_id, 'venta_id', venta_id, 'caja_id', caja_id, "
                 f"'medio_pago', 'efectivo', 'hecha_por', 'X', 'sobre', {_OTRA_FILA}) from public.devoluciones where id = {d['id']}")
    items = _sql(f"select jsonb_agg(jsonb_build_object('detalle_id', detalle_id, 'cantidad', 1, 'destino', 'stock', 'sobre', {_OTRA_FILA})) "
                 f"from public.devoluciones_items where devolucion_id = {d['id']}")
    otra = f"select privado.devolucion_nueva('{datos}'::jsonb, '{items}'::jsonb)"
    r = _como_jefe("ana.devbase@gmail.com", otra)
    assert r.returncode != 0 and "DEVOLUCION_DE_MAS" in r.stderr, r.stderr
    # Y otro dueño, ni eso
    crear_usuario("beto.devbase@gmail.com")
    r = _como_jefe("beto.devbase@gmail.com", otra)
    assert r.returncode != 0 and "NO_ES_TUYO" in r.stderr, r.stderr


@pytest.mark.parametrize("veces", [3])
def test_dos_devoluciones_a_la_vez_no_devuelven_de_mas(api, veces):  # noqa: F811
    jefe = crear_usuario("ana.devalavez@gmail.com")
    c = httpx.Client(base_url=api, headers=jefe, timeout=30)
    cid = c.post("/comercios", json={"nombre": "Kiosco", "rubro": "kiosco"}).json()["id"]
    producto = c.post(f"/comercios/{cid}/productos", json={"nombre": "Alfajor", "precioVenta": 1000, "stock": 10}).json()
    c.post(f"/comercios/{cid}/caja/abrir", json={"responsable": "Ana", "montoInicial": 0})
    venta = c.post(f"/comercios/{cid}/ventas", json={"items": [{"productoId": producto["id"], "cantidad": 1}],
                                                    "medioPago": "efectivo", "vendidoPor": "Ana"}).json()
    pedido = {"items": [{"renglon": 0, "cantidad": 1, "destino": "stock"}], "medioPago": "efectivo", "motivo": "x"}
    respuestas = a_la_vez([lambda: httpx.post(f"{api}/ventas/{venta['id']}/devolucion", json=pedido, headers=jefe, timeout=30)
                           for _ in range(veces)])
    assert sorted(r.status_code for r in respuestas) == [201] + [422] * (veces - 1), [r.text for r in respuestas]
    assert _stock(producto["id"]) == 10
    assert _sql(f"select count(*) from public.devoluciones where venta_id = {venta['id']}") == "1"


def test_una_devolucion_y_el_cierre_a_la_vez_dan_la_cuenta_justa(api):  # noqa: F811
    jefe = crear_usuario("ana.devcierre@gmail.com")
    c = httpx.Client(base_url=api, headers=jefe, timeout=30)
    cid = c.post("/comercios", json={"nombre": "Kiosco", "rubro": "kiosco"}).json()["id"]
    producto = c.post(f"/comercios/{cid}/productos", json={"nombre": "Alfajor", "precioVenta": 1000, "stock": 10}).json()
    c.post(f"/comercios/{cid}/caja/abrir", json={"responsable": "Ana", "montoInicial": 0})
    venta = c.post(f"/comercios/{cid}/ventas", json={"items": [{"productoId": producto["id"], "cantidad": 2}],
                                                    "medioPago": "efectivo", "vendidoPor": "Ana"}).json()
    pedido = {"items": [{"renglon": 0, "cantidad": 1, "destino": "stock"}], "medioPago": "efectivo", "motivo": "x"}
    devolucion, cierre = a_la_vez([
        lambda: httpx.post(f"{api}/ventas/{venta['id']}/devolucion", json=pedido, headers=jefe, timeout=30),
        lambda: httpx.post(f"{api}/comercios/{cid}/caja/cerrar", json={"efectivoContado": 0}, headers=jefe, timeout=30),
    ])
    assert cierre.status_code == 200
    # O la devolución entró antes del cierre (y el cierre la restó), o llegó con la caja cerrada (y no pasó nada)
    if devolucion.status_code == 201:
        assert cierre.json()["efectivoEsperado"] == 1000 and _stock(producto["id"]) == 9
    else:
        assert devolucion.status_code == 409 and cierre.json()["efectivoEsperado"] == 2000 and _stock(producto["id"]) == 8


def test_la_copia_del_mes_trae_las_devoluciones(cliente):
    ana, cid, producto = _kiosco(cliente, "ana.devcopia@gmail.com")
    venta = _vender(cliente, ana, cid, producto, cantidad=2)
    d = _devolver(cliente, ana, venta["id"], (0, 1, "roto")).json()["devolucion"]
    mes = _sql("select to_char(now() at time zone 'America/Argentina/Buenos_Aires', 'YYYY-MM')")
    copia = cliente.get(f"/exportar/{mes}", headers=ana).json()
    assert [(x["id"], x["monto"], x["items"][0]["destino"]) for x in copia["devoluciones"]] == [(d["id"], 1500, "roto")]
