"""Auditoría de seguridad, prioridad 2 (migración 20261202100000).

- Grave 4: muchos PIN equivocados a la vez ya no borran la traba (vive en la base y se anota ANTES de comprobar).
  Cada 5 fallos se traba 5, 15 y después 30 minutos; un PIN bien puesto vuelve todo a cero.
- Leve 13: las llaves de sesión (X-Llave) se cortan al instante al cambiar el PIN, recuperar con la frase,
  cambiar el código de empleados o dar de baja a un empleado.
"""

import uuid
from concurrent.futures import ThreadPoolExecutor

from app import cifrado

from .conftest import PIN_DE_PRUEBA, cargar_empleado, crear_usuario
from .test_parte_3 import _sql


def _uid(encabezados: dict) -> str:
    import jwt

    return jwt.decode(encabezados["Authorization"].split()[1], options={"verify_signature": False})["sub"]


def _con(quien: dict, llave: str) -> dict:
    return {**quien, "X-Llave": llave}


def _sin_llave(quien: dict) -> dict:
    return {k: v for k, v in quien.items() if k != "X-Llave"}


def _destrabar(clave: str) -> None:
    """Como si ya hubiera pasado el tiempo de la traba."""
    _sql(f"update privado.intentos_pin set trabado_hasta = now() - interval '1 second' where clave = '{clave}'")


# ---------------------------------------------------------------- grave 4: la traba

def test_cincuenta_pin_equivocados_a_la_vez_no_borran_la_traba(cliente):
    ana = _sin_llave(crear_usuario("ana.traba.carrera@gmail.com"))

    def probar(i: int):
        return cliente.post("/yo/pin/verificar", json={"pin": "9999"}, headers=ana)

    with ThreadPoolExecutor(max_workers=25) as hilos:
        respuestas = list(hilos.map(probar, range(50)))
    codigos = sorted(r.status_code for r in respuestas)
    # Solo 5 se pudieron probar (y fallaron); los otros 45 encontraron la traba puesta
    assert codigos.count(200) == 5 and codigos.count(429) == 45, codigos
    assert all(r.json() == {"ok": False} for r in respuestas if r.status_code == 200)
    # Trabado: ni siquiera con el PIN bueno
    r = cliente.post("/yo/pin/verificar", json={"pin": PIN_DE_PRUEBA}, headers=ana)
    assert r.status_code == 429 and "5 minutos" in r.json()["detail"]
    # La traba está en la base (sobrevive a un reinicio de Render)
    assert _sql(f"select bloqueos from privado.intentos_pin where clave = '{_uid(ana)}'") == "1"

    # Pasado el tiempo, con el PIN bueno entra y todo vuelve a cero
    _destrabar(_uid(ana))
    assert cliente.post("/yo/pin/verificar", json={"pin": PIN_DE_PRUEBA}, headers=ana).json()["ok"] is True
    assert _sql(f"select count(*) from privado.intentos_pin where clave = '{_uid(ana)}'") == "0"


def test_la_traba_crece_5_15_30_y_se_reinicia_al_acertar(cliente):
    ana = _sin_llave(crear_usuario("ana.traba.crece@gmail.com"))
    uid = _uid(ana)

    def cinco_mal():
        for _ in range(5):
            assert cliente.post("/yo/pin/verificar", json={"pin": "9999"}, headers=ana).json() == {"ok": False}
        r = cliente.post("/yo/pin/verificar", json={"pin": "9999"}, headers=ana)
        assert r.status_code == 429
        return int(_sql(f"select ceil(extract(epoch from trabado_hasta - now())) from privado.intentos_pin where clave = '{uid}'"))

    assert 290 <= cinco_mal() <= 300
    _destrabar(uid)
    assert 890 <= cinco_mal() <= 900
    _destrabar(uid)
    assert 1790 <= cinco_mal() <= 1800
    _destrabar(uid)
    assert 1790 <= cinco_mal() <= 1800  # 30 es el tope
    _destrabar(uid)
    # Un PIN bien puesto vuelve todo a cero: la próxima traba es de 5 minutos otra vez
    assert cliente.post("/yo/pin/verificar", json={"pin": PIN_DE_PRUEBA}, headers=ana).json()["ok"] is True
    assert 290 <= cinco_mal() <= 300


def test_el_quinto_intento_si_es_el_bueno_entra(cliente):
    ana = _sin_llave(crear_usuario("ana.traba.quinto@gmail.com"))
    for _ in range(4):
        assert cliente.post("/yo/pin/verificar", json={"pin": "9999"}, headers=ana).json() == {"ok": False}
    assert cliente.post("/yo/pin/verificar", json={"pin": PIN_DE_PRUEBA}, headers=ana).json()["ok"] is True
    assert cliente.post("/yo/pin/verificar", json={"pin": PIN_DE_PRUEBA}, headers=ana).json()["ok"] is True


def test_errores_que_no_son_del_pin_no_cuentan(cliente):
    ana = _sin_llave(crear_usuario("ana.traba.otros@gmail.com"))
    for _ in range(8):  # PIN nuevo inválido: ni se llega a comprobar el actual
        assert cliente.put("/yo/pin", json={"actual": PIN_DE_PRUEBA, "nuevo": "1111"}, headers=ana).status_code == 422
    assert cliente.post("/yo/pin/verificar", json={"pin": PIN_DE_PRUEBA}, headers=ana).json()["ok"] is True


def test_el_navegador_no_puede_tocar_la_traba(cliente):
    ana = crear_usuario("ana.traba.navegador@gmail.com")
    uid = _uid(ana)
    import subprocess

    from .conftest import BASE
    for consulta in [f"select privado.intento_pin_correcto('{uid}')", "select * from privado.intentos_pin"]:
        r = subprocess.run(["psql", "-qAt", "-v", "ON_ERROR_STOP=1", "-d", BASE, "-c",
                            f"set role authenticated; set request.jwt.claim.sub = '{uid}'; {consulta}"],
                           capture_output=True, text=True)
        assert r.returncode != 0 and "permission denied" in r.stderr, r.stderr


# ---------------------------------------------------------------- leve 13: las llaves se cortan al instante

def _jefe_con_empleado(cliente, email: str):
    ana = crear_usuario(email)
    tienda = cliente.post("/comercios", json={"nombre": "Tienda", "rubro": "ropa"}, headers=ana).json()["id"]
    r = cliente.put(f"/comercios/{tienda}/codigo-empleados", json={"pin": PIN_DE_PRUEBA, "codigo": "739152"}, headers=ana)
    assert r.status_code == 200, r.text
    martina = cargar_empleado(cliente, ana, tienda)
    return ana, tienda, martina


def _entra_empleado(cliente, jefe: dict, tienda: int, empleado: int, codigo: str = "739152") -> str:
    r = cliente.post(f"/comercios/{tienda}/llave-empleado", json={"codigo": codigo, "empleadoId": empleado},
                     headers=_sin_llave(jefe))
    assert r.status_code == 200 and r.json()["ok"], r.text
    return r.json()["llave"]


def test_cambiar_el_pin_corta_las_llaves_de_jefe(cliente):
    ana = crear_usuario("ana.llave.pin@gmail.com")
    assert cliente.get("/yo/llave", headers=ana).status_code == 200
    r = cliente.put("/yo/pin", json={"actual": PIN_DE_PRUEBA, "nuevo": "6184"}, headers=ana)
    assert r.status_code == 200, r.text
    assert cliente.get("/yo/llave", headers=ana).status_code == 423  # la del PIN viejo ya no sirve
    nueva = cliente.post("/yo/pin/verificar", json={"pin": "6184"}, headers=_sin_llave(ana)).json()["llave"]
    assert cliente.get("/yo/llave", headers=_con(ana, nueva)).status_code == 200


def test_recuperar_con_la_frase_corta_las_llaves_de_jefe(cliente):
    ana = crear_usuario("ana.llave.frase@gmail.com", cifrado=False)
    cliente.put("/yo/pin", json={"nuevo": "4826"}, headers=ana)
    frase = cliente.get("/yo/cifrado/frase-nueva", headers=ana).json()["frase"]
    vieja = cliente.post("/yo/cifrado/activar", json={"pin": "4826", "frase": frase, "acepto": True}, headers=ana).json()["llave"]
    assert cliente.get("/yo/llave", headers=_con(ana, vieja)).status_code == 200
    r = cliente.post("/yo/pin/recuperar", json={"frase": frase, "nuevo": "6184"}, headers=ana)
    assert r.status_code == 200, r.text
    assert cliente.get("/yo/llave", headers=_con(ana, vieja)).status_code == 423
    assert cliente.get("/yo/llave", headers=_con(ana, r.json()["llave"])).status_code == 200


def test_cambiar_el_codigo_corta_a_los_empleados_de_ese_comercio(cliente):
    ana, tienda, martina = _jefe_con_empleado(cliente, "ana.llave.codigo@gmail.com")
    otra = cliente.post("/comercios", json={"nombre": "Otra", "rubro": "kiosco"}, headers=ana).json()["id"]
    cliente.put(f"/comercios/{otra}/codigo-empleados", json={"pin": PIN_DE_PRUEBA, "codigo": "582913"}, headers=ana)
    pedro = cargar_empleado(cliente, ana, otra, "Pedro")
    de_martina = _entra_empleado(cliente, ana, tienda, martina)
    de_pedro = _entra_empleado(cliente, ana, otra, pedro, "582913")
    assert cliente.get("/yo/llave", headers=_con(ana, de_martina)).status_code == 200

    r = cliente.put(f"/comercios/{tienda}/codigo-empleados", json={"pin": PIN_DE_PRUEBA, "codigo": "418273"}, headers=ana)
    assert r.status_code == 200, r.text
    assert cliente.get("/yo/llave", headers=_con(ana, de_martina)).status_code == 423
    assert cliente.get("/yo/llave", headers=_con(ana, de_pedro)).status_code == 200  # el otro comercio no se toca
    assert cliente.get("/yo/llave", headers=ana).status_code == 200  # ni el jefe
    nueva = _entra_empleado(cliente, ana, tienda, martina, "418273")
    assert cliente.get("/yo/llave", headers=_con(ana, nueva)).status_code == 200


def test_dar_de_baja_corta_al_empleado_al_instante(cliente):
    ana, tienda, martina = _jefe_con_empleado(cliente, "ana.llave.baja@gmail.com")
    lucia = cargar_empleado(cliente, ana, tienda, "Lucía")
    de_martina = _entra_empleado(cliente, ana, tienda, martina)
    de_lucia = _entra_empleado(cliente, ana, tienda, lucia)
    assert cliente.get(f"/comercios/{tienda}/productos", headers=_con(ana, de_martina)).status_code == 200

    assert cliente.delete(f"/empleados/{martina}", headers=ana).status_code == 200
    assert cliente.get(f"/comercios/{tienda}/productos", headers=_con(ana, de_martina)).status_code == 423
    assert cliente.get(f"/comercios/{tienda}/productos", headers=_con(ana, de_lucia)).status_code == 200


def test_una_llave_sin_version_o_con_otra_version_no_sirve(cliente):
    ana = crear_usuario("ana.llave.vieja@gmail.com")
    uid = _uid(ana)
    llave = cifrado.abrir_llave(ana["X-Llave"], uid)
    for version in (None, [llave.version[0] + 1]):
        trucha = cifrado.cerrar_llave(cifrado.Llave(uid, "jefe", llave.dueno, {}, llave.vence, None, version))
        assert cliente.get("/yo/llave", headers=_con(ana, trucha)).status_code == 423


def test_la_version_no_se_puede_bajar_a_mano(cliente):
    ana, tienda, martina = _jefe_con_empleado(cliente, "ana.llave.mano@gmail.com")
    cliente.delete(f"/empleados/{martina}", headers=ana)
    antes = _sql(f"select version_llave from public.empleados where id = {martina}")
    _sql(f"update public.empleados set version_llave = 1, nombre = nombre where id = {martina}")
    assert _sql(f"select version_llave from public.empleados where id = {martina}") == antes != "1"


def test_un_empleado_nuevo_entra_normal(cliente):
    ana, tienda, martina = _jefe_con_empleado(cliente, f"ana.llave.{uuid.uuid4().hex[:6]}@gmail.com")
    llave = _entra_empleado(cliente, ana, tienda, martina)
    assert cliente.get(f"/comercios/{tienda}/productos", headers=_con(ana, llave)).status_code == 200
