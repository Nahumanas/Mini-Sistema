"""Auditoría de seguridad, prioridad 3: lo del jefe es del jefe y los montos los pone el servidor.

- Medio 7: las rutas de configuración (promos, planes, actividades, reglas, grilla, cargar ejemplo, importar socios)
  le dan 403 a un empleado aunque llame a la API a mano.
- Medio 6: el descuento de una venta lo calcula el servidor con las promos de la base (si la página manda otro, 409;
  sin conexión se guarda lo cobrado pero queda para revisar).
- Leve 15: la cuota la cobra el empleado al precio del plan con promos y con el vencimiento de las reglas; devolver
  una clase cancelada tarde es solo del jefe.
- Medio 5: el historial de ventas pide "Panel del día".
- Leve 14: /inicio no le manda al empleado las cajas cerradas ni costos que no usa.
- Leve 16: cada retiro (tirado, regalado, vencido) anota quién lo hizo, desde la base.
"""

import uuid
from datetime import UTC, datetime, timedelta

from app import gimnasio as g

from .conftest import cargar_empleado, crear_promo, crear_usuario
from .test_mercadopago import _cobro, _conectado, mp  # noqa: F401 (mp es un fixture)
from .test_parte_3 import _sql

CODIGO = "739152"


def _con_codigo(cliente, jefe: dict, rubro: str, nombre: str = "Local") -> int:
    cid = cliente.post("/comercios", json={"nombre": nombre, "rubro": rubro}, headers=jefe).json()["id"]
    r = cliente.put(f"/comercios/{cid}/codigo-empleados", json={"pin": "4826", "codigo": CODIGO}, headers=jefe)
    assert r.status_code == 200, r.text
    return cid


def _entrar(cliente, jefe: dict, cid: int, nombre: str) -> dict:
    r = cliente.post(f"/comercios/{cid}/llave-empleado", json={"codigo": CODIGO, "nombre": nombre}, headers=jefe).json()
    assert r["ok"] is True, r
    return {**jefe, "X-Llave": r["llave"]}


def _kiosco(cliente, email: str, permisos: list[str] | None = None):
    """Un kiosco con un alfajor de $ 1.500 (costo $ 900), la caja abierta y Martina como empleada."""
    jefe = crear_usuario(email)
    cid = _con_codigo(cliente, jefe, "kiosco")
    if permisos is not None:
        assert cliente.patch(f"/comercios/{cid}", json={"permisosEmpleado": permisos}, headers=jefe).status_code == 200
    alfajor = cliente.post(f"/comercios/{cid}/productos", json={"nombre": "Alfajor", "precioVenta": 1500, "costo": 900,
                                                                "stock": 50, "diasDuracion": 30}, headers=jefe).json()
    cargar_empleado(cliente, jefe, cid, "Martina")
    assert cliente.post(f"/comercios/{cid}/caja/abrir", json={"responsable": "Martina", "montoInicial": 0}, headers=jefe).status_code == 201
    return jefe, cid, alfajor, _entrar(cliente, jefe, cid, "Martina")


def _gimnasio(cliente, email: str):
    """Un gimnasio con la caja abierta, Crossfit, un plan de 8 clases a $ 28.000 y Martina en recepción."""
    jefe = crear_usuario(email)
    gid = _con_codigo(cliente, jefe, "gimnasio", "Gym")
    crossfit = cliente.post(f"/comercios/{gid}/disciplinas", json={"nombre": "Crossfit"}, headers=jefe).json()
    plan = cliente.post(f"/comercios/{gid}/planes", json={"nombre": "8 clases", "precio": 28000, "duracionMeses": 1,
                                                          "cantidadClases": 8, "actividades": []}, headers=jefe).json()
    cargar_empleado(cliente, jefe, gid, "Martina")
    assert cliente.post(f"/comercios/{gid}/caja/abrir", json={"responsable": "Martina", "montoInicial": 0}, headers=jefe).status_code == 201
    return jefe, gid, crossfit, plan, _entrar(cliente, jefe, gid, "Martina")


def _venta(alfajor: dict, cantidad=2, **extra) -> dict:
    return {"items": [{"productoId": alfajor["id"], "cantidad": cantidad}], "medioPago": "efectivo", "vendidoPor": "Martina",
            **extra}


# ---------------------------------------------------------------- medio 7: rutas del jefe

def test_la_configuracion_de_promos_y_del_gimnasio_es_solo_del_jefe(cliente):
    jefe, cid, alfajor, ella = _kiosco(cliente, "ana.p3.promos@gmail.com")
    promo = {"nombre": "Todo gratis", "tipo": "medio_pago", "medioPago": "efectivo", "porcentaje": 100}
    r = cliente.post(f"/comercios/{cid}/promos", json=promo, headers=ella)
    assert r.status_code == 403 and "solo el jefe" in r.json()["detail"]
    hecha = crear_promo(cliente, jefe, cid, 10, productoId=alfajor["id"])
    assert cliente.put(f"/promos/{hecha['id']}", json={**promo}, headers=ella).status_code == 403
    assert cliente.delete(f"/promos/{hecha['id']}", headers=ella).status_code == 403
    assert _sql(f"select count(*) from public.promos where comercio_id = {cid}") == "1"
    assert _sql(f"select tipo from public.promos where id = {hecha['id']}") == "producto"

    jefe, gid, crossfit, plan, ella = _gimnasio(cliente, "ana.p3.gym@gmail.com")
    clase = cliente.post(f"/comercios/{gid}/clases", json={"disciplinaId": crossfit["id"], "diaSemana": 1, "horaInicio": "19:00",
                                                           "duracionMinutos": 60, "cupoMaximo": 10}, headers=jefe).json()["clase"]
    datos_plan = {"nombre": "Barato", "precio": 1, "duracionMeses": 1, "cantidadClases": 8, "actividades": []}
    datos_clase = {"disciplinaId": crossfit["id"], "diaSemana": 2, "horaInicio": "20:00", "duracionMinutos": 60, "cupoMaximo": 1}
    reglas = {"horasCancelacion": 0, "clasesSobrantes": "se_acumulan", "vencimiento": "dias_plan", "diasAviso": 3}
    ejemplo = {"disciplinas": [{"id": -1, "nombre": "Yoga"}], "planes": [], "clases": []}
    importar = {"filas": [{"nombre": "Juan", "dni": "30111222", "planId": plan["id"], "vence": "2099-12-31"}]}
    for metodo, ruta, cuerpo in [
        ("post", f"/comercios/{gid}/disciplinas", {"nombre": "Yoga"}),
        ("patch", f"/disciplinas/{crossfit['id']}", {"nombre": "Otra", "activa": False}),
        ("post", f"/comercios/{gid}/planes", datos_plan),
        ("put", f"/planes/{plan['id']}", {**datos_plan, "nombre": "8 clases"}),
        ("put", f"/comercios/{gid}/reglas-gimnasio", reglas),
        ("post", f"/comercios/{gid}/gimnasio/ejemplo", ejemplo),
        ("post", f"/comercios/{gid}/socios/importar", importar),
        ("post", f"/comercios/{gid}/clases", datos_clase),
        ("put", f"/clases/{clase['id']}", datos_clase),
        ("post", f"/clases/{clase['id']}/desactivar", {"hechaPor": "Martina"}),
    ]:
        r = cliente.request(metodo, ruta, json=cuerpo, headers=ella)
        assert r.status_code == 403, (ruta, r.status_code, r.text)
    # Nada cambió: el precio del plan, la grilla, los socios, las actividades
    assert _sql(f"select count(*) from public.socios where comercio_id = {gid}") == "0"
    assert _sql(f"select count(*) from public.clases where comercio_id = {gid} and activa") == "1"
    assert _sql(f"select count(*) from public.disciplinas where comercio_id = {gid} and activa") == "1"
    planes = cliente.get("/inicio", headers=jefe).json()["planes"]
    assert [p["precio"] for p in planes] == [28000]
    # El jefe sí
    assert cliente.put(f"/comercios/{gid}/reglas-gimnasio", json=reglas, headers=jefe).status_code == 200
    assert cliente.post(f"/comercios/{gid}/socios/importar", json=importar, headers=jefe).status_code == 200


# ---------------------------------------------------------------- medio 6: el descuento lo pone el servidor

def test_el_descuento_lo_calcula_el_servidor_con_las_promos_de_la_base(cliente):
    jefe, cid, alfajor, ella = _kiosco(cliente, "ana.p3.descuento@gmail.com")
    # Sin promos, un descuento inventado (con una promo inventada) no pasa
    r = cliente.post(f"/comercios/{cid}/ventas", json=_venta(alfajor, descuento=2900,
                     promos=[{"nombre": "Promo 2x1 (inventada)", "monto": 2900}]), headers=ella)
    assert r.status_code == 409 and "promos" in r.json()["detail"]
    assert _sql(f"select count(*) from public.ventas where comercio_id = {cid}") == "0"

    # Con la promo del jefe (10 % en el alfajor) y 5 % pagando en efectivo, encima
    crear_promo(cliente, jefe, cid, 10, nombre="Alfajor 10 %", productoId=alfajor["id"])
    crear_promo(cliente, jefe, cid, 5, nombre="Efectivo 5 %", tipo="medio_pago", medioPago="efectivo")
    # 2 x 1.500 = 3.000; -10 % = 2.700; -5 % = 2.565 → descuento 435
    r = cliente.post(f"/comercios/{cid}/ventas", json=_venta(alfajor, descuento=435, promos=[{"nombre": "Lo que sea", "monto": 1}]),
                     headers=ella)
    assert r.status_code == 201, r.text
    venta = r.json()
    assert venta["subtotal"] == 3000 and venta["descuento"] == 435 and venta["total"] == 2565
    # Los nombres de las promos son los de la base, no los que mandó la página
    assert venta["promos"] == [{"nombre": "Alfajor 10 %", "monto": 300}, {"nombre": "Efectivo 5 %", "monto": 135}]
    # La Caja redondea con coma flotante: hasta $ 1 de diferencia se acepta (y se guarda la cuenta del servidor)
    r = cliente.post(f"/comercios/{cid}/ventas", json=_venta(alfajor, descuento=435.6), headers=ella)
    assert r.status_code == 201 and r.json()["descuento"] == 435
    # Si la página no vio la promo (la tenía vieja), tampoco se cobra: el cliente pagaría otro número
    assert cliente.post(f"/comercios/{cid}/ventas", json=_venta(alfajor), headers=ella).status_code == 409
    # El jefe tampoco puede inventar un descuento en la Caja (no existe el descuento a mano en la venta)
    assert cliente.post(f"/comercios/{cid}/ventas", json=_venta(alfajor, descuento=3000), headers=jefe).status_code == 409


def test_combinar_mejor_o_sumar_y_el_2x1(cliente):
    jefe, cid, alfajor, ella = _kiosco(cliente, "ana.p3.combinar@gmail.com")
    crear_promo(cliente, jefe, cid, 100, nombre="2x1", tipo="combo", cada=2, productoId=alfajor["id"])
    crear_promo(cliente, jefe, cid, 50, nombre="Bebidas 50 %", categoria="Bebidas")  # es de otra categoría: no aplica
    crear_promo(cliente, jefe, cid, 20, nombre="Alfajor 20 %", productoId=alfajor["id"])
    # "mejor" (como viene): 3 alfajores = 4.500; el 2x1 descuenta 1.500 y el 20 % 900 → se queda con el 2x1
    r = cliente.post(f"/comercios/{cid}/ventas", json=_venta(alfajor, cantidad=3, descuento=1500), headers=ella)
    assert r.status_code == 201, r.text
    assert r.json()["promos"] == [{"nombre": "2x1", "monto": 1500}]
    # "sumar": 1.500 + 900 = 2.400
    assert cliente.patch(f"/comercios/{cid}", json={"combinarPromos": "sumar"}, headers=jefe).status_code == 200
    r = cliente.post(f"/comercios/{cid}/ventas", json=_venta(alfajor, cantidad=3, descuento=2400), headers=ella)
    assert r.status_code == 201, r.text
    assert r.json()["total"] == 2100


def test_el_qr_de_mercado_pago_tampoco_acepta_un_descuento_inventado(cliente, mp):  # noqa: F811
    ana, cid, alfajor = _conectado(cliente, mp, "ana.p3.qr@gmail.com")
    r = cliente.post(f"/comercios/{cid}/mercadopago/cobros", json=_cobro(alfajor["id"], descuento=2000), headers=ana)
    assert r.status_code == 409 and "promos" in r.json()["detail"]
    assert not [ruta for _, ruta, _, _ in mp.pedidos if ruta == "/v1/orders"]  # ni se le pidió el QR a Mercado Pago


def test_sin_conexion_se_guarda_lo_cobrado_pero_queda_para_revisar(cliente):
    jefe, cid, alfajor, ella = _kiosco(cliente, "ana.p3.sinconexion@gmail.com")
    caja = _sql(f"select id from public.cajas where comercio_id = {cid} and cerrada is null")

    def sin_conexion(**cambios):
        return {"idCliente": str(uuid.uuid4()), "cajaId": int(caja), "cobradaEn": datetime.now(UTC).isoformat(),
                "dispositivo": "K7QD", "medioPago": "efectivo", "vendidoPor": "Martina",
                "items": [{"productoId": alfajor["id"], "cantidad": 2, "precioCobrado": 1500, "nombre": "Alfajor"}], **cambios}

    crear_promo(cliente, jefe, cid, 10, nombre="Alfajor 10 %", productoId=alfajor["id"])
    bien, mal = sin_conexion(descuento=300), sin_conexion(descuento=2900, promos=[{"nombre": "Inventada", "monto": 2900}])
    r = cliente.post(f"/comercios/{cid}/ventas/sin-conexion", json={"ventas": [bien, mal]}, headers=ella)
    assert r.status_code == 200, r.text
    bien_r, mal_r = r.json()["resultados"]
    # La que coincide: normal, con la promo de la base
    assert bien_r["estado"] == "guardada" and bien_r["venta"]["promos"] == [{"nombre": "Alfajor 10 %", "monto": 300}]
    assert _sql(f"select revisar from public.ventas where id = {bien_r['venta']['id']}") == "f"
    # La que no: la plata ya se cobró (se guarda lo cobrado), pero queda marcada y sin el nombre inventado
    assert mal_r["estado"] == "guardada" and mal_r["venta"]["total"] == 100
    assert mal_r["venta"]["promos"] == [{"nombre": "Descuento que no coincide con las promos", "monto": 2900}]
    assert _sql(f"select revisar from public.ventas where id = {mal_r['venta']['id']}") == "t"


# ---------------------------------------------------------------- leve 15: cuota y clase

def test_la_cuota_del_empleado_va_al_precio_del_plan_y_con_el_vencimiento_de_las_reglas(cliente):
    jefe, gid, _, plan, ella = _gimnasio(cliente, "ana.p3.cuota@gmail.com")
    socio = cliente.post(f"/comercios/{gid}/socios", json={"nombre": "Juan", "dni": "30111222"}, headers=ella).json()
    regla = str(g.sumar_meses(g.hoy(), 1) - timedelta(days=1))  # plan de 1 mes, reglas de siempre
    cuota = {"socioId": socio["id"], "planId": plan["id"], "medioPago": "efectivo", "monto": 28000, "vence": "2099-12-31",
             "cobradaPor": "Martina"}

    # Un monto a mano (gratis) no pasa
    assert cliente.post(f"/comercios/{gid}/cuotas", json={**cuota, "monto": 0}, headers=ella).status_code == 409
    # El precio del plan sí, pero el vencimiento lo ponen las reglas (no 2099)
    r = cliente.post(f"/comercios/{gid}/cuotas", json=cuota, headers=ella)
    assert r.status_code == 201, r.text
    assert r.json()["socio"]["vence"] == regla and r.json()["cuota"]["venceNuevo"] == regla
    assert r.json()["venta"]["total"] == 28000

    # Con una promo de cuotas (10 %), el empleado cobra con la promo y queda anotada
    crear_promo(cliente, jefe, gid, 10, nombre="Cuotas 10 %", categoria="Cuotas")
    otro = cliente.post(f"/comercios/{gid}/socios", json={"nombre": "Pedro", "dni": "30111333"}, headers=ella).json()
    r = cliente.post(f"/comercios/{gid}/cuotas", json={**cuota, "socioId": otro["id"], "monto": 25200}, headers=ella)
    assert r.status_code == 201, r.text
    assert r.json()["venta"]["promos"] == [{"nombre": "Cuotas 10 %", "monto": 2800}]

    # El jefe puede hacer un descuento a mano y cambiar el vencimiento
    tercero = cliente.post(f"/comercios/{gid}/socios", json={"nombre": "Lía", "dni": "30111444"}, headers=jefe).json()
    r = cliente.post(f"/comercios/{gid}/cuotas", json={**cuota, "socioId": tercero["id"], "monto": 20000}, headers=jefe)
    assert r.status_code == 201, r.text
    assert r.json()["socio"]["vence"] == "2099-12-31" and r.json()["venta"]["total"] == 20000


def test_devolver_una_clase_cancelada_tarde_es_solo_del_jefe(cliente):
    jefe, gid, crossfit, plan, ella = _gimnasio(cliente, "ana.p3.clase@gmail.com")
    # Cancelar con menos de una semana de aviso es "tarde"
    reglas = {"horasCancelacion": 168, "clasesSobrantes": "vencen", "vencimiento": "dias_plan", "diasAviso": 3}
    assert cliente.put(f"/comercios/{gid}/reglas-gimnasio", json=reglas, headers=jefe).status_code == 200
    fecha = g.hoy() + timedelta(days=1)
    clase = cliente.post(f"/comercios/{gid}/clases", json={"disciplinaId": crossfit["id"], "diaSemana": fecha.weekday(),
                                                           "horaInicio": "23:00", "duracionMinutos": 60, "cupoMaximo": 5},
                         headers=jefe).json()["clase"]

    def socio_con_reserva(dni: str) -> tuple[int, int]:
        socio = cliente.post(f"/comercios/{gid}/socios", json={"nombre": f"Socio {dni}", "dni": dni}, headers=jefe).json()
        assert cliente.post(f"/comercios/{gid}/cuotas", json={"socioId": socio["id"], "planId": plan["id"], "medioPago": "efectivo",
                                                              "monto": 28000, "vence": str(g.hoy() + timedelta(days=30))},
                            headers=jefe).status_code == 201
        r = cliente.post(f"/comercios/{gid}/reservas", json={"claseId": clase["id"], "socioId": socio["id"], "fecha": str(fecha),
                                                             "hechaPor": "Martina"}, headers=ella)
        assert r.status_code == 201, r.text
        return socio["id"], r.json()["reserva"]["id"]

    socio, reserva = socio_con_reserva("30111222")
    r = cliente.post(f"/reservas/{reserva}/cancelar", json={"hechaPor": "Martina", "devolver": True}, headers=ella).json()
    assert r["aTiempo"] is False and r["devuelta"] is False
    assert _sql(f"select clases_restantes from public.socios where id = {socio}") == "7"

    socio, reserva = socio_con_reserva("30111333")
    r = cliente.post(f"/reservas/{reserva}/cancelar", json={"hechaPor": "Jefe", "devolver": True}, headers=jefe).json()
    assert r["devuelta"] is True
    assert _sql(f"select clases_restantes from public.socios where id = {socio}") == "8"


# ---------------------------------------------------------------- medio 5 y leve 14: lo que ve el empleado

def test_el_historial_de_ventas_pide_panel_del_dia(cliente):
    jefe, cid, alfajor, ella = _kiosco(cliente, "ana.p3.historial@gmail.com", permisos=["stock"])
    assert cliente.post(f"/comercios/{cid}/ventas", json=_venta(alfajor), headers=ella).status_code == 201
    r = cliente.get(f"/comercios/{cid}/ventas", headers=ella)
    assert r.status_code == 403 and "Panel del día" in r.json()["detail"]
    assert len(cliente.get(f"/comercios/{cid}/ventas", headers=jefe).json()) == 1
    # Con el permiso, sí
    assert cliente.patch(f"/comercios/{cid}", json={"permisosEmpleado": ["stock", "panel_del_dia"]}, headers=jefe).status_code == 200
    assert len(cliente.get(f"/comercios/{cid}/ventas", headers=ella).json()) == 1


def test_al_empleado_no_le_llegan_las_cajas_cerradas_ni_los_costos(cliente):
    jefe, cid, alfajor, ella = _kiosco(cliente, "ana.p3.recorte@gmail.com", permisos=["stock"])
    assert cliente.post(f"/comercios/{cid}/ventas", json=_venta(alfajor), headers=ella).status_code == 201
    cerrada = cliente.post(f"/comercios/{cid}/caja/cerrar", json={"efectivoContado": 2000, "nota": "faltante"}, headers=jefe)
    assert cerrada.status_code == 200, cerrada.text
    assert cliente.post(f"/comercios/{cid}/caja/abrir", json={"responsable": "Martina", "montoInicial": 0}, headers=ella).status_code == 201
    assert cliente.post(f"/comercios/{cid}/ventas", json=_venta(alfajor), headers=ella).status_code == 201

    de_ella = cliente.get("/inicio", headers=ella).json()
    assert [c["cerrada"] for c in de_ella["cajas"]] == [None]  # solo la abierta: sin el arqueo de la cerrada
    assert de_ella["ajustes"] == [] and de_ella["retiros"] == []
    assert de_ella["productos"][0]["costo"] == 0
    assert [i["costoUnitario"] for v in de_ella["ventas"] for i in v["items"]] == [0]
    assert cliente.get(f"/comercios/{cid}/productos", headers=ella).json()[0]["costo"] == 0
    # El jefe ve todo
    del_jefe = cliente.get("/inicio", headers=jefe).json()
    assert len(del_jefe["cajas"]) == 2 and del_jefe["productos"][0]["costo"] == 900
    assert cliente.get(f"/comercios/{cid}/productos", headers=jefe).json()[0]["costo"] == 900
    # Con Compras, el costo de los productos sí le llega (lo usa esa pantalla)
    assert cliente.patch(f"/comercios/{cid}", json={"permisosEmpleado": ["stock", "compras"]}, headers=jefe).status_code == 200
    assert cliente.get("/inicio", headers=ella).json()["productos"][0]["costo"] == 900


# ---------------------------------------------------------------- leve 16: quién hizo cada retiro

def test_cada_retiro_anota_quien_lo_hizo(cliente):
    jefe, cid, alfajor, ella = _kiosco(cliente, "ana.p3.retiro@gmail.com", permisos=["vencimientos"])
    martina = int(_sql(f"select id from public.empleados where comercio_id = {cid}"))
    lote = cliente.post(f"/comercios/{cid}/lotes", json={"productoId": alfajor["id"], "cantidad": 10}, headers=jefe).json()["lote"]

    r = cliente.post(f"/lotes/{lote['id']}/sacar", json={"cantidad": 2, "motivo": "regalado"}, headers=ella)
    assert r.status_code == 200, r.text
    assert r.json()["retiro"]["hechoPor"] == f"empleado:{martina}" and r.json()["retiro"]["hechoPorNombre"] == "Martina"
    r = cliente.post(f"/lotes/{lote['id']}/sacar", json={"cantidad": 1, "motivo": "tirado"}, headers=jefe).json()
    assert r["retiro"]["hechoPor"] == "jefe" and r["retiro"]["hechoPorNombre"] == "Jefe"

    # Queda aunque después la den de baja, y no se puede cambiar después (ni desde la base)
    assert cliente.delete(f"/empleados/{martina}", headers=jefe).status_code == 200
    _sql(f"update public.retiros set hecho_por = 'jefe', hecho_por_nombre = 'Jefe' where comercio_id = {cid}")
    assert _sql(f"select string_agg(hecho_por_nombre, ',' order by id) from public.retiros where comercio_id = {cid}") == "Martina,Jefe"
    # Uno cargado directo en la base (sin pasar por la API) dice quién fue en la base
    from .sobres_a_mano import sobre_a_mano

    sobre = sobre_a_mano(cid, jefe, "retiros", {"nombre": "Alfajor", "costo": 0})
    _sql(f"""insert into public.retiros (comercio_id, producto_id, cantidad, motivo, sobre, hecho_por, hecho_por_nombre)
             select comercio_id, producto_id, 1, 'tirado', '{sobre}', 'jefe', 'Jefe' from public.retiros
             where comercio_id = {cid} order by id limit 1""")
    assert _sql(f"select hecho_por from public.retiros where comercio_id = {cid} order by id desc limit 1").startswith("base:")
    # Y el jefe lo ve en /inicio
    assert {r["hechoPorNombre"] for r in cliente.get("/inicio", headers=jefe).json()["retiros"]} == {"Martina", "Jefe", None}


# ---------------------------------------------------------------- el aviso de las ventas para revisar

def test_el_jefe_marca_como_revisada_una_venta_sin_conexion(cliente):
    jefe, cid, alfajor, ella = _kiosco(cliente, "ana.p3.revisada@gmail.com")
    caja = int(_sql(f"select id from public.cajas where comercio_id = {cid} and cerrada is null"))
    venta = {"idCliente": str(uuid.uuid4()), "cajaId": caja, "cobradaEn": datetime.now(UTC).isoformat(), "dispositivo": "K7QD",
             "medioPago": "efectivo", "vendidoPor": "Martina", "descuento": 500,
             "items": [{"productoId": alfajor["id"], "cantidad": 2, "precioCobrado": 1400, "nombre": "Alfajor"}]}
    r = cliente.post(f"/comercios/{cid}/ventas/sin-conexion", json={"ventas": [venta]}, headers=ella).json()["resultados"][0]
    vid = r["venta"]["id"]
    # Al jefe le llega para revisar, con los motivos (otro precio y otro descuento)
    (leida,) = [v for v in cliente.get("/inicio", headers=jefe).json()["ventas"] if v["id"] == vid]
    assert leida["revisar"] is True and leida["dispositivo"] == "K7QD"
    assert {"productoId": alfajor["id"], "cobrado": "1400.00", "precioActual": "1500.00"} in leida["diferencias"]
    assert any("segunPromos" in d for d in leida["diferencias"])
    # El empleado no la puede dar por revisada; el jefe sí (y no cambia la plata)
    assert cliente.post(f"/ventas/{vid}/revisada", headers=ella).status_code == 403
    assert cliente.post(f"/ventas/{vid}/revisada", headers=crear_usuario("beto.p3.revisada@gmail.com")).status_code == 404
    assert cliente.post(f"/ventas/{vid}/revisada", headers=jefe).json() == {"ok": True}
    (leida,) = [v for v in cliente.get("/inicio", headers=jefe).json()["ventas"] if v["id"] == vid]
    assert leida["revisar"] is False and leida["total"] == 2300
    assert cliente.post("/ventas/999999/revisada", headers=jefe).status_code == 404
