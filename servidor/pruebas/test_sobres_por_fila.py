"""Prioridad 4A de la auditoría: cada sobre cifrado queda atado a su fila (hallazgo medio 12).

Antes, el sobre de una fila (montos, nombres) estaba atado solo a su tabla y su comercio: copiarlo a otra fila del
mismo comercio abría bien y no dejaba rastro. Ahora lleva su número de fila adentro de lo autenticado, y la base
no deja repetirlo, cambiarlo ni escribir sobres viejos (v1).
"""

import pytest
from psycopg import errors

from app.base import como_usuario

from .conftest import crear_usuario
from .test_api import _kiosco
from .test_mercadopago import _cobro, _conectado, mp  # noqa: F401  (mp es un fixture)
from .test_parte_2 import _venta
from .test_parte_3 import _sql
from .test_facturas_produccion import _usuario


def _dos_ventas(cliente, email: str):
    ana = crear_usuario(email)
    comercio, alfajor = _kiosco(cliente, ana)
    cid = comercio["id"]
    cliente.post(f"/comercios/{cid}/caja/abrir", json={"responsable": "Ana", "montoInicial": 0}, headers=ana)
    chica = cliente.post(f"/comercios/{cid}/ventas", json=_venta(alfajor["id"], cantidad=1), headers=ana).json()
    grande = cliente.post(f"/comercios/{cid}/ventas", json=_venta(alfajor["id"], cantidad=5), headers=ana).json()
    return ana, cid, chica, grande


def test_los_sobres_nuevos_llevan_su_numero_de_fila(cliente):
    ana, cid, chica, grande = _dos_ventas(cliente, "ana.sobresv2@gmail.com")
    sobres = _sql(f"select string_agg(sobre, ' ' order by id) from public.ventas where comercio_id = {cid}").split()
    assert all(s.startswith("v2:") for s in sobres)
    assert len({s.split(":")[1] for s in sobres}) == 2  # cada fila, su número


def test_copiar_el_sobre_de_una_venta_a_otra_no_se_puede(cliente):
    """El caso de la auditoría: el total de la venta chica sobre la grande (o el arqueo de otro día sobre el de hoy)."""
    ana, cid, chica, grande = _dos_ventas(cliente, "ana.copiarsobre@gmail.com")
    with pytest.raises(errors.RaiseException, match="SOBRE_DE_OTRA_FILA"), como_usuario(_usuario(ana)) as con:
        con.execute("update public.ventas set sobre = (select sobre from public.ventas where id = %s) where id = %s",
                    (chica["id"], grande["id"]))
    # Ni en una fila nueva (dos filas con el mismo número)
    with pytest.raises(errors.UniqueViolation), como_usuario(_usuario(ana)) as con:
        con.execute("insert into public.productos (comercio_id, sobre) select comercio_id, sobre from public.productos "
                    "where comercio_id = %s limit 1", (cid,))


def test_intercambiar_los_sobres_de_dos_filas_no_se_puede(cliente):
    ana, cid, chica, grande = _dos_ventas(cliente, "ana.cambiarsobres@gmail.com")
    with pytest.raises(errors.RaiseException, match="SOBRE_DE_OTRA_FILA"), como_usuario(_usuario(ana)) as con:
        con.execute("""update public.ventas v set sobre = o.sobre from public.ventas o
                       where v.comercio_id = %s and o.comercio_id = v.comercio_id and o.id <> v.id""", (cid,))


def test_no_se_puede_escribir_un_sobre_viejo(cliente):
    ana, cid, chica, grande = _dos_ventas(cliente, "ana.sobreviejo@gmail.com")
    with pytest.raises(errors.RaiseException, match="SOBRE_SIN_FILA"), como_usuario(_usuario(ana)) as con:
        con.execute("update public.ventas set sobre = 'v1:' || repeat('A', 60) where id = %s", (chica["id"],))


def test_cambiarle_el_numero_de_fila_al_sobre_no_abre(cliente):
    """Aunque alguien saltee la base (por ejemplo, con acceso de administrador a Supabase) y le cambie el número de
    fila a un sobre, ese número va dentro de lo autenticado del cifrado: la API no lo abre y avisa."""
    ana, cid, chica, grande = _dos_ventas(cliente, "ana.otronumero@gmail.com")
    _sql("set session_replication_role = replica; "
         "update public.ventas set sobre = 'v2:00000000-0000-4000-8000-000000000000:' || split_part(sobre, ':', 3) "
         f"where id = {chica['id']}")
    r = cliente.get(f"/comercios/{cid}/ventas", headers=ana)
    assert r.status_code == 409 and "no se puede abrir" in r.json()["detail"]


def test_modificar_una_fila_conserva_su_numero_y_las_viejas_pasan_a_v2(cliente):
    ana = crear_usuario("ana.conservanumero@gmail.com")
    comercio, alfajor = _kiosco(cliente, ana)
    pid = alfajor["id"]
    antes = _sql(f"select split_part(sobre, ':', 2) from public.productos where id = {pid}")
    assert cliente.patch(f"/productos/{pid}", json={"precioVenta": 1700}, headers=ana).status_code == 200
    assert _sql(f"select split_part(sobre, ':', 2) from public.productos where id = {pid}") == antes

    # Una fila de antes (v1): se sigue leyendo y, al modificarla, pasa sola a v2
    from app import cifrado
    from app.sobres import Cofre

    uid = _sql(f"select d.usuario_id from public.duenos d join public.comercios c on c.dueno_id = d.id where c.id = {comercio['id']}")
    clave = _sql(f"select clave_dueno from public.claves_comercio where comercio_id = {comercio['id']}")
    cofre = Cofre(None, cifrado.abrir_llave(ana["X-Llave"], uid), [{"comercio_id": comercio["id"], "clave_dueno": clave}])
    import json
    import secrets

    from app.cifrado import b64

    nonce = secrets.token_bytes(12)
    texto = json.dumps({"codigo": "", "nombre": "Alfajor", "categoria": "", "precio_venta": "1800.00", "costo": "900.00"}).encode()
    crudo = cofre._comercio(comercio["id"]).sobres.encrypt(nonce, texto, Cofre._contexto("productos", comercio["id"]))
    _sql(f"set session_replication_role = replica; update public.productos set sobre = 'v1:{b64(nonce + crudo)}' where id = {pid}")
    leido = next(p for p in cliente.get(f"/comercios/{comercio['id']}/productos", headers=ana).json() if p["id"] == pid)
    assert float(leido["precioVenta"]) == 1800
    assert cliente.patch(f"/productos/{pid}", json={"precioVenta": 1900}, headers=ana).status_code == 200
    assert _sql(f"select sobre like 'v2:%' from public.productos where id = {pid}") == "t"


def test_mercado_pago_no_guarda_la_venta_si_cobro_otro_monto(cliente, mp):  # noqa: F811
    """Si el sobre del cobro se cambió en la base mientras el cliente pagaba (o Mercado Pago cobró otra cosa), la venta
    no queda "pagada" por un monto que no entró."""
    ana, cid, alfajor = _conectado(cliente, mp, "ana.mp.otromonto@gmail.com")
    cobro = cliente.post(f"/comercios/{cid}/mercadopago/cobros", json=_cobro(alfajor["id"]), headers=ana).json()
    assert _sql(f"select sobre like 'v2:%' from public.cobros_mp where id = {cobro['id']}") == "t"
    mp.pagar(next(iter(mp.ordenes)), monto="1.00")
    r = cliente.get(f"/comercios/{cid}/mercadopago/cobros/{cobro['id']}", headers=ana)
    assert r.status_code == 409 and "no coincide" in r.json()["detail"]
    assert _sql(f"select count(*) from public.ventas where comercio_id = {cid}") == "0"
    assert _sql(f"select estado from public.cobros_mp where id = {cobro['id']}") == "esperando"


def test_mercado_pago_cierra_sobres_nuevos_para_la_venta(cliente, mp):  # noqa: F811
    """El sobre del cobro no se copia a la venta: se abre y se vuelve a cerrar (cada fila, su número)."""
    ana, cid, alfajor = _conectado(cliente, mp, "ana.mp.sobresnuevos@gmail.com")
    cobro = cliente.post(f"/comercios/{cid}/mercadopago/cobros", json=_cobro(alfajor["id"]), headers=ana).json()
    mp.pagar(next(iter(mp.ordenes)))
    pagado = cliente.get(f"/comercios/{cid}/mercadopago/cobros/{cobro['id']}", headers=ana).json()
    assert pagado["estado"] == "pagado" and float(pagado["venta"]["total"]) == 3000
    del_cobro = _sql(f"select split_part(sobre, ':', 2) from public.cobros_mp where id = {cobro['id']}")
    de_la_venta = _sql(f"select split_part(sobre, ':', 2) from public.ventas where comercio_id = {cid}")
    assert del_cobro != de_la_venta
