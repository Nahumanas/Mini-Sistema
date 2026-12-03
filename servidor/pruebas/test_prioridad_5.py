"""Prioridad 5 de la auditoría: las dudas que quedaban "para confirmar".

  · Tope de tamaño de lo que llega a la API (antes, un pedido de cientos de megas se leía entero).
  · Las reservas web revisan el DNI antes de trabar el gimnasio.
  · La llave del jefe dura 4 horas y "Salir" la anula (aunque alguien se haya guardado una copia).
  · La cola de facturas reparte entre comercios y espera más a las que fallan siempre.
  · El número de orden de Mercado Pago y los parámetros de Argon2 no pueden traer cualquier cosa.
  · Al dar de baja a un empleado, el Inicio del jefe le recuerda cambiar el código hasta que lo cambie.
"""

import base64
import os
import secrets
import threading
import time
from datetime import datetime, timedelta

import psycopg
import pytest

from app import cifrado, limite, llaves, mercadopago, trabajador
from app.base import como_trabajador

from .conftest import PIN_DE_PRUEBA, crear_usuario
from .test_bloqueo_y_sesiones import _con, _entra_empleado, _jefe_con_empleado, _sin_llave
from .test_facturas import _vender, afip  # noqa: F401 (afip: el ARCA de mentira)
from .test_facturas_al_cobrar import _cola_vacia, _kiosco_al_cobrar, _ya_le_toca  # noqa: F401 (_cola_vacia: fixture)
from .test_parte_3 import _sql
from .test_parte_4 import _gimnasio, _socio_al_dia
from .test_reservas_web import _prender

# ---------------------------------------------------------------- tope de tamaño


def test_un_pedido_demasiado_grande_se_corta_antes_de_leerlo(cliente):
    ana = crear_usuario("ana.tope@gmail.com")
    grande = b'{"nombre": "' + b"a" * (limite.TOPE + 10) + b'", "rubro": "kiosco"}'
    r = cliente.post("/comercios", content=grande, headers={**ana, "Content-Type": "application/json"})
    assert r.status_code == 413 and "demasiado grande" in r.json()["detail"]
    # Aunque no diga cuánto mide (llega por partes): se cuenta mientras llega
    partes = (b"a" * 65536 for _ in range(limite.TOPE // 65536 + 2))
    r = cliente.post("/comercios", content=partes, headers={**ana, "Content-Type": "application/json"})
    assert r.status_code == 413
    # Lo normal sigue andando
    assert cliente.post("/comercios", json={"nombre": "Kiosco", "rubro": "kiosco"}, headers=ana).status_code == 201


def test_las_rutas_publicas_aceptan_mucho_menos(cliente):
    r = cliente.post("/web/cualquiera/entrar", content=b'{"dni": "' + b"1" * limite.TOPE_PUBLICO + b'"}',
                     headers={"Content-Type": "application/json"})
    assert r.status_code == 413


# ---------------------------------------------------------------- reservas web: el DNI antes de trabar


def test_un_dni_equivocado_no_espera_al_gimnasio_trabado(cliente):
    """Antes, cada pedido de reserva (aun con un DNI inventado) trababa el gimnasio, que es lo que usan las ventas,
    la caja y la recepción. Ahora el DNI se revisa primero: con el gimnasio trabado, el DNI equivocado contesta ya."""
    ana = crear_usuario("ana.web.traba@gmail.com")
    gid, _crossfit, plan = _gimnasio(cliente, ana, "Gym Traba")
    _socio_al_dia(cliente, ana, gid, plan, "30111222", "Juan")
    codigo = _prender(cliente, ana, gid)
    manana = (datetime.now() + timedelta(days=1)).date().isoformat()

    resultado = {}
    with psycopg.connect(os.environ["DATABASE_URL"]) as otra:
        otra.execute("select 1 from public.comercios where id = %s for update", (gid,))  # como una venta larga

        def pedir():
            resultado["r"] = cliente.post(f"/web/{codigo}/reservar", json={"dni": "99888777", "claseId": 1, "fecha": manana})

        hilo = threading.Thread(target=pedir)
        hilo.start()
        hilo.join(10)
        trabado = hilo.is_alive()
        otra.rollback()
    hilo.join(10)
    assert not trabado, "el DNI equivocado esperó a que se destrabe el gimnasio"
    assert resultado["r"].status_code == 404


# ---------------------------------------------------------------- la llave del jefe


def test_la_llave_del_jefe_dura_4_horas_y_la_del_empleado_12(cliente):
    ana, tienda, martina = _jefe_con_empleado(cliente, "ana.llave.4h@gmail.com")
    r = cliente.post("/yo/pin/verificar", json={"pin": PIN_DE_PRUEBA}, headers=_sin_llave(ana)).json()
    horas = (datetime.fromisoformat(r["vence"]).timestamp() - time.time()) / 3600
    assert 3.9 < horas <= 4
    empleado = cliente.post(f"/comercios/{tienda}/llave-empleado", json={"codigo": "739152", "empleadoId": martina},
                            headers=_sin_llave(ana)).json()
    horas = (datetime.fromisoformat(empleado["vence"]).timestamp() - time.time()) / 3600
    assert 11.9 < horas <= 12


def test_salir_anula_la_llave_aunque_alguien_se_haya_guardado_una_copia(cliente):
    ana = crear_usuario("ana.salir@gmail.com")
    otra_compu = cliente.post("/yo/pin/verificar", json={"pin": PIN_DE_PRUEBA}, headers=_sin_llave(ana)).json()["llave"]
    assert cliente.get("/yo/llave", headers=ana).status_code == 200
    assert cliente.post("/yo/salir", headers=ana).status_code == 200
    assert cliente.get("/yo/llave", headers=ana).status_code == 423  # la copia ya no sirve
    assert cliente.get("/yo/llave", headers=_con(ana, otra_compu)).status_code == 200  # la de la otra compu, sí

    # También después de reiniciar el servidor (o en el otro servidor, durante un deploy): queda en la base
    llaves._propias.clear()
    llaves._anuladas["hasta"] = 0
    assert cliente.get("/yo/llave", headers=ana).status_code == 423
    # Salir con una llave que ya no sirve no es un error
    assert cliente.post("/yo/salir", headers=ana).status_code == 200


def test_el_navegador_no_puede_anular_ni_leer_las_llaves_anuladas(cliente):
    for tabla in ("privado.llaves_anuladas",):
        r = _sql(f"select has_table_privilege('authenticated', '{tabla}', 'select')::text")
        assert r == "false"
    assert _sql("select has_function_privilege('authenticated', 'privado.llave_anular(text, timestamptz)', 'execute')::text") == "false"


# ---------------------------------------------------------------- la cola de facturas


def test_la_cola_reparte_entre_comercios(cliente, afip):  # noqa: F811
    """Un comercio con mucha cola no deja esperando a los demás: cada vuelta toma hasta 4 de cada uno."""
    ana, mucho, alfajor, _ = _kiosco_al_cobrar(cliente, "ana.cola.mucha@gmail.com")
    bea, poco, chicle, _ = _kiosco_al_cobrar(cliente, "bea.cola.poca@gmail.com")
    for _ in range(7):
        _vender(cliente, ana, mucho, alfajor, cantidad=1)
    _vender(cliente, bea, poco, chicle, cantidad=1)
    _ya_le_toca()
    with como_trabajador() as con:
        tomadas = [f["comercio_id"] for f in con.execute("select comercio_id from privado.trabajador_tomar(20)").fetchall()]
    assert tomadas.count(mucho) == 4 and tomadas.count(poco) == 1


def test_una_factura_que_falla_siempre_espera_cada_2_horas():
    assert trabajador.espera(1) == timedelta(minutes=1)
    assert trabajador.espera(trabajador.INTENTOS_LARGOS - 1) == timedelta(minutes=30)
    assert trabajador.espera(trabajador.INTENTOS_LARGOS) == timedelta(hours=2)


# ---------------------------------------------------------------- Mercado Pago y Argon2


@pytest.mark.parametrize("orden", ["../payments/1/refunds", "ORD1/cancel", "ORD1?x=1", "", "a" * 65])
def test_un_numero_de_orden_raro_no_sale_hacia_mercado_pago(orden):
    with pytest.raises(mercadopago.ErrorDeMercadoPago):
        mercadopago.ver_orden("token", orden)
    with pytest.raises(mercadopago.ErrorDeMercadoPago):
        mercadopago.cancelar_orden("token", orden)


def test_la_base_tampoco_acepta_un_numero_de_orden_raro(cliente):
    assert _sql("select count(*) from pg_constraint where conname = 'cobros_mp_orden_mp_formato'") == "1"


@pytest.mark.parametrize("parametros", ["m=262144,t=1,p=1", "m=47104,t=10,p=1", "m=47104,t=1,p=8", "m=512,t=1,p=1"])
def test_una_sal_tocada_no_puede_pedir_mas_memoria_o_hilos(parametros):
    sal = f"argon2id${parametros}${base64.urlsafe_b64encode(secrets.token_bytes(16)).decode().rstrip('=')}"
    with pytest.raises(cifrado.ClaveIncorrecta):
        cifrado.derivar("4826", sal, con_pimienta=False)


def test_las_sales_de_siempre_siguen_andando():
    assert len(cifrado.derivar("4826", cifrado.nueva_sal(), con_pimienta=False)) == cifrado.LARGO_CLAVE


# ---------------------------------------------------------------- dar de baja a un empleado


def test_al_dar_de_baja_queda_el_recordatorio_hasta_cambiar_el_codigo(cliente):
    ana, tienda, martina = _jefe_con_empleado(cliente, "ana.baja.codigo@gmail.com")
    lucia = cliente.post(f"/comercios/{tienda}/empleados", json={"nombre": "Lucía"}, headers=ana).json()["id"]
    assert cliente.get("/inicio", headers=ana).json()["bajasSinCambiarCodigo"] == []

    assert cliente.delete(f"/empleados/{martina}", headers=ana).status_code == 200
    bajas = cliente.get("/inicio", headers=ana).json()["bajasSinCambiarCodigo"]
    assert [(b["comercioId"], b["nombre"]) for b in bajas] == [(tienda, "Martina")]

    # A los empleados no les llega (es cosa del jefe)
    llave = _entra_empleado(cliente, ana, tienda, lucia)
    assert cliente.get("/inicio", headers=_con(ana, llave)).json()["bajasSinCambiarCodigo"] == []

    # Con el código nuevo, el que sabía Martina ya no sirve: se va el recordatorio
    r = cliente.put(f"/comercios/{tienda}/codigo-empleados", json={"pin": PIN_DE_PRUEBA, "codigo": "418273"}, headers=ana)
    assert r.status_code == 200, r.text
    assert cliente.get("/inicio", headers=ana).json()["bajasSinCambiarCodigo"] == []
