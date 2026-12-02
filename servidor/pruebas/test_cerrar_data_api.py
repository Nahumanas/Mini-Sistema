"""Auditoría de seguridad, prioridad 1 (migración 20261202000000): cerrar la Data API.

- Grave 1: la huella del PIN lleva pimienta y el navegador no la puede leer.
- Graves 2 y 3: el navegador (authenticated, la sesión del dueño en la compu del local) no escribe nada directo;
  la API escribe con su propio rol (mantenete_api_backend). Lo de la base se prueba también en supabase/pruebas/rls.sql.
- Medio 9: el número de vueltas del PIN lo pone el servidor, no la huella guardada.
- Medio 10: una orden de Mercado Pago sirve para un solo cobro.
"""

import hashlib
import subprocess
import time

import pytest

from app import cifrado, config, pin

from .conftest import BASE, PIN_DE_PRUEBA, crear_usuario
from .test_mercadopago import _cobro, _conectado, mp  # noqa: F401 (mp es un fixture)
from .test_parte_3 import _sql


def _uid(encabezados: dict) -> str:
    import jwt

    return jwt.decode(encabezados["Authorization"].split()[1], options={"verify_signature": False})["sub"]


def _como_navegador(uid: str, consulta: str) -> subprocess.CompletedProcess:
    """Lo que puede hacer alguien con la sesión del dueño hablándole directo a la base (Data API)."""
    sql = f"set role authenticated; set request.jwt.claim.sub = '{uid}'; {consulta}"
    return subprocess.run(["psql", "-qAt", "-v", "ON_ERROR_STOP=1", "-d", BASE, "-c", sql], capture_output=True, text=True)


# ---------------------------------------------------------------- grave 1 y medio 9: la huella del PIN

def test_la_huella_nueva_lleva_pimienta_y_sin_la_pimienta_no_coincide(monkeypatch):
    sal = "ab" * 16
    guardada = pin.huella("4826", sal)
    assert guardada.startswith("pbkdf2_sha256_p$100000$")
    assert pin.coincide("4826", sal, guardada) and not pin.coincide("4827", sal, guardada)
    # Con otra pimienta (una copia de la base sin el secreto de Render) no se puede comprobar ningún PIN
    monkeypatch.setattr(config, "PIMIENTA_CIFRADO", "otra-pimienta-que-no-es-la-de-render-123456")
    assert not pin.coincide("4826", sal, guardada)
    # Y si falta la pimienta en Render, no se puede comprobar: la API avisa (503) en vez de decir "PIN incorrecto"
    monkeypatch.setattr(config, "PIMIENTA_CIFRADO", "")
    with pytest.raises(cifrado.FaltaConfigurar):
        pin.coincide("4826", sal, guardada)


def test_las_vueltas_las_pone_el_servidor_y_una_huella_rara_no_hace_trabajar(monkeypatch):
    def no_calcular(*_):
        raise AssertionError("no tendría que calcular nada con una huella rara")

    monkeypatch.setattr(hashlib, "pbkdf2_hmac", no_calcular)
    sal = "00" * 16
    for rara in ["pbkdf2_sha256$2147483647$" + "0" * 64, "pbkdf2_sha256$2147483648$" + "0" * 64,
                 "pbkdf2_sha256$100001$" + "0" * 64, "pbkdf2_sha256_p$99999$" + "0" * 64,
                 "md5$100000$" + "0" * 64, "pbkdf2_sha256$100000$corta", "sin-signos", "a$b$c$d"]:
        inicio = time.monotonic()
        assert not pin.coincide("1234", sal, rara), rara
        assert time.monotonic() - inicio < 0.05
    # Una sal que no es la de la API tampoco (bytes.fromhex de algo enorme o raro)
    assert not pin.coincide("1234", "zz", "pbkdf2_sha256$100000$" + "0" * 64)


def test_una_huella_vieja_sin_pimienta_sirve_y_se_cambia_al_entrar(cliente):
    ana = crear_usuario("ana.huella.vieja@gmail.com")
    uid = _uid(ana)
    sal = "cd" * 16
    vieja = "pbkdf2_sha256$100000$" + hashlib.pbkdf2_hmac("sha256", PIN_DE_PRUEBA.encode(), bytes.fromhex(sal), 100_000).hex()
    _sql(f"update public.duenos set pin_sal = '{sal}', pin_huella = '{vieja}' where usuario_id = '{uid}'")

    r = cliente.post("/yo/pin/verificar", json={"pin": PIN_DE_PRUEBA}, headers=ana)
    assert r.status_code == 200 and r.json()["ok"] and r.json()["llave"]
    nueva = _sql(f"select pin_huella from public.duenos where usuario_id = '{uid}'")
    assert nueva.startswith("pbkdf2_sha256_p$100000$") and nueva != vieja
    # Sigue entrando con el mismo PIN, y un PIN equivocado sigue sin servir
    assert cliente.post("/yo/pin/verificar", json={"pin": PIN_DE_PRUEBA}, headers=ana).json()["ok"]
    assert not cliente.post("/yo/pin/verificar", json={"pin": "9999"}, headers=ana).json()["ok"]


def test_la_huella_de_un_pin_mal_puesto_no_se_toca(cliente):
    ana = crear_usuario("ana.huella.mal@gmail.com")
    uid = _uid(ana)
    sal = "ef" * 16
    vieja = "pbkdf2_sha256$100000$" + hashlib.pbkdf2_hmac("sha256", PIN_DE_PRUEBA.encode(), bytes.fromhex(sal), 100_000).hex()
    _sql(f"update public.duenos set pin_sal = '{sal}', pin_huella = '{vieja}' where usuario_id = '{uid}'")
    assert not cliente.post("/yo/pin/verificar", json={"pin": "9999"}, headers=ana).json()["ok"]
    assert _sql(f"select pin_huella from public.duenos where usuario_id = '{uid}'") == vieja


# ---------------------------------------------------------------- graves 1, 2 y 3: el navegador no toca nada

def test_con_la_sesion_del_dueno_el_navegador_solo_lee_su_nombre_y_mail(cliente):
    ana = crear_usuario("ana.sesion.local@gmail.com")
    uid = _uid(ana)
    r = cliente.post("/comercios", json={"nombre": "Kiosco Navegador", "rubro": "kiosco"}, headers=ana)
    assert r.status_code == 201, r.text

    leido = _como_navegador(uid, "select nombre, email from public.duenos")
    assert leido.returncode == 0 and "ana.sesion.local@gmail.com" in leido.stdout

    for consulta in [
        "select pin_sal, pin_huella from public.duenos",
        "update public.duenos set pin_huella = 'pbkdf2_sha256$2147483647$00'",
        "update public.duenos set telegram_chat_id = 999, avisos = '{}'",
        "update public.comercios set permisos_empleado = '{}'",
        "update public.cifrado_duenos set clave_frase = 'v1:falsa'",
        "update public.claves_comercio set clave_empleado = null",
        "delete from public.ventas",
        "select * from public.comercios",
    ]:
        salida = _como_navegador(uid, consulta)
        assert salida.returncode != 0 and "permission denied" in salida.stderr, (consulta, salida.stderr)

    # La API, con su propio rol, sigue pudiendo todo lo de siempre
    assert cliente.get("/yo", headers=ana).status_code == 200
    assert cliente.get("/comercios", headers=ana).status_code == 200


# ---------------------------------------------------------------- medio 10: un pago, una venta

def test_una_orden_de_mercado_pago_no_se_puede_reusar(cliente, mp):  # noqa: F811
    ana, cid, alfajor = _conectado(cliente, mp, "ana.mp.reusar@gmail.com")
    a = cliente.post(f"/comercios/{cid}/mercadopago/cobros", json=_cobro(alfajor["id"]), headers=ana).json()
    b = cliente.post(f"/comercios/{cid}/mercadopago/cobros", json=_cobro(alfajor["id"]), headers=ana).json()
    orden_a, orden_b = _sql(f"select orden_mp from public.cobros_mp where id in ({a['id']}, {b['id']}) order by id").split()

    # A se paga de verdad
    mp.pagar(orden_a)
    assert cliente.get(f"/comercios/{cid}/mercadopago/cobros/{a['id']}", headers=ana).json()["estado"] == "pagado"

    # Ni el administrador de la base puede pasarle a B la orden de A, ni volver A a "esperando"
    for consulta in [f"update public.cobros_mp set orden_mp = '{orden_a}' where id = {b['id']}",
                     f"update public.cobros_mp set estado = 'esperando', venta_id = null where id = {a['id']}"]:
        salida = subprocess.run(["psql", "-qAt", "-v", "ON_ERROR_STOP=1", "-d", BASE, "-c", consulta],
                                capture_output=True, text=True)
        assert salida.returncode != 0, consulta
    with pytest.raises(subprocess.CalledProcessError):
        _sql(f"""insert into public.cobros_mp (comercio_id, caja_id, orden_mp, referencia, vence, vendido_por, detalle, sobre)
                 select comercio_id, caja_id, '{orden_a}', gen_random_uuid(), now(), 'X', detalle, sobre
                 from public.cobros_mp where id = {b['id']}""")

    # Si Mercado Pago devolviera otra orden pagada para B (no la de B), no se guarda nada
    mp.ordenes[orden_b] = {**mp.ordenes[orden_a], "external_reference": mp.ordenes[orden_b]["external_reference"]}
    r = cliente.get(f"/comercios/{cid}/mercadopago/cobros/{b['id']}", headers=ana)
    assert r.status_code == 409
    assert _sql(f"select count(*) from public.ventas where comercio_id = {cid}") == "1"


def test_la_pimienta_del_pin_es_otra_clave_que_la_del_cifrado():
    assert cifrado.pimienta_pin() != cifrado.pimienta() and len(cifrado.pimienta_pin()) == 32
