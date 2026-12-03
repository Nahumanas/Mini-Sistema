"""Prioridad 4B de la auditoría: control nocturno de ARCA que no se frena, ajustes de la API, CUIT de un solo
cliente, enlace de Telegram de un solo uso y borrado de clientes con facturas."""

from contextlib import contextmanager

from app import arca, trabajador


class _Resultado:
    def __init__(self, filas):
        self.filas = filas

    def fetchall(self):
        return self.filas


def _numeracion(cuit: str, pv: int, chat: int) -> dict:
    return {"ambiente": arca.PRODUCCION, "hay_enviando": False, "cuit": cuit, "punto_venta": pv,
            "cbte_tipo": arca.FACTURA_C, "ultimo": 1, "chats": [chat], "comercios": f"Comercio {pv}"}


def test_si_arca_falla_con_un_comercio_el_control_sigue_con_los_demas(monkeypatch, capsys):
    """Hallazgo leve 19: antes, el primer error de ARCA cortaba el control de TODOS los comercios que venían
    después en la lista. Ahora cada punto de venta se compara por separado."""
    numeraciones = [_numeracion("20111111112", 1, 101), _numeracion("20222222223", 2, 202), _numeracion("20333333334", 3, 303)]

    @contextmanager
    def base_de_mentira():
        class Con:
            def execute(self, sql, _parametros=None):
                return _Resultado(numeraciones if "numeraciones" in sql else [])
        yield Con()

    def ultimo(_acceso, cuit, _pv, _tipo):
        if cuit == "20111111112":
            raise arca.ErrorDeArca("ARCA no dio el último número: CUIT no autorizado", "")
        if cuit == "20222222223":
            raise TimeoutError("se cortó la conexión")
        return 5  # el tercero tiene un comprobante que Mantenete no conoce

    monkeypatch.setattr(trabajador, "una_vuelta", lambda _n: None)
    monkeypatch.setattr(trabajador, "como_trabajador", base_de_mentira)
    monkeypatch.setattr(trabajador.arca, "AMBIENTES", (arca.PRODUCCION,))
    monkeypatch.setattr(trabajador.arca, "certificado_listo", lambda _a: True)
    monkeypatch.setattr(trabajador.facturacion, "ticket", lambda *_: object())
    monkeypatch.setattr(trabajador.arca, "ultimo_autorizado", ultimo)
    monkeypatch.setattr(trabajador.telegram, "configurado", lambda: False)

    avisos = trabajador.controlar()
    salida = capsys.readouterr().out

    por_chat = {chat: mensaje for chat, mensaje in avisos}
    assert "no se pudo comparar la numeración" in por_chat[101]
    assert "no se pudo comparar la numeración" in por_chat[202]
    assert "N° 5" in por_chat[303]  # el último igual se controló
    assert "20111111112 PV 1 tipo 11: no se pudo comparar con ARCA (ErrorDeArca" in salida
    assert "20222222223 PV 2 tipo 11: no se pudo comparar con ARCA (TimeoutError" in salida


def test_sin_ticket_de_un_ambiente_se_sigue_con_el_otro(monkeypatch, capsys):
    numeraciones = [_numeracion("20111111112", 1, 101), {**_numeracion("20444444445", 4, 404), "ambiente": arca.HOMOLOGACION}]

    @contextmanager
    def base_de_mentira():
        class Con:
            def execute(self, sql, _parametros=None):
                return _Resultado(numeraciones if "numeraciones" in sql else [])
        yield Con()

    def ticket(_quien, ambiente):
        if ambiente == arca.PRODUCCION:
            raise arca.ErrorDeArca("WSAA no respondió", "")
        return object()

    monkeypatch.setattr(trabajador, "una_vuelta", lambda _n: None)
    monkeypatch.setattr(trabajador, "como_trabajador", base_de_mentira)
    monkeypatch.setattr(trabajador.arca, "AMBIENTES", (arca.PRODUCCION, arca.HOMOLOGACION))
    monkeypatch.setattr(trabajador.arca, "certificado_listo", lambda _a: True)
    monkeypatch.setattr(trabajador.facturacion, "ticket", ticket)
    monkeypatch.setattr(trabajador.arca, "ultimo_autorizado", lambda *_: 9)
    monkeypatch.setattr(trabajador.telegram, "configurado", lambda: False)

    avisos = trabajador.controlar()
    assert [chat for chat, _ in avisos] == [404]
    assert "no se pudo pedir el ticket a ARCA" in capsys.readouterr().out


# ---------------------------------------------------------------- ajustes de la API

def test_en_render_no_se_publica_la_documentacion_ni_se_acepta_localhost():
    """En Render (RENDER=true, lo pone Render solo) no hay /docs ni /openapi.json, y la página de tu compu no entra."""
    import os
    import subprocess
    import sys

    programa = ("from app.main import app; from app import config; "
                "print(app.docs_url, app.redoc_url, app.openapi_url, 'http://localhost:3000' in config.ORIGENES_PERMITIDOS)")
    for render, esperado in (("true", "None None None False"), ("", "/docs /redoc /openapi.json True")):
        entorno = {**os.environ, "RENDER": render}
        salida = subprocess.run([sys.executable, "-c", programa], capture_output=True, text=True, env=entorno, check=True)
        assert salida.stdout.strip().splitlines()[-1] == esperado, salida.stderr


def test_las_vistas_previas_de_vercel_son_solo_las_de_mantenete():
    import re

    from app import config

    def entra(direccion):
        return re.fullmatch(config.ORIGENES_VISTA_PREVIA, direccion) is not None

    assert entra("https://mantenete-git-ventas-para-revisar-nahuel-900e.vercel.app")
    assert entra("https://mantenete-app-ab12cd34e-nahuel-900e.vercel.app")
    assert not entra("https://mantenete-trucho-de-otro-nahuel-900e.vercel.app")
    assert not entra("https://mantenete-git-x-nahuel-900e.vercel.app.otro.com")


def test_salud_no_usa_la_base(cliente, monkeypatch):
    """Cualquiera puede llamar a /salud: si tomara una conexión de la base, muchas llamadas dejarían sin lugar a las ventas."""
    from app import base

    def sin_base():
        raise AssertionError("/salud no tiene que tocar la base")

    monkeypatch.setattr(base, "pool", sin_base)
    assert cliente.get("/salud").json() == {"ok": True}


def test_los_pedidos_a_otros_servicios_no_siguen_redirecciones():
    """Si un servicio redirigiera a otro sitio, urllib le reenviaría la clave (Authorization). Ahora no se sigue."""
    import threading
    import urllib.error
    import urllib.request
    from http.server import BaseHTTPRequestHandler, HTTPServer

    import pytest

    from app import salida

    recibidos: list[str | None] = []

    class Ajeno(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            recibidos.append(self.headers.get("Authorization"))
            self.send_response(200)
            self.end_headers()

        def log_message(self, *_):
            pass

    ajeno = HTTPServer(("127.0.0.1", 0), Ajeno)

    class Redirige(BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            self.send_response(302)
            self.send_header("Location", f"http://127.0.0.1:{ajeno.server_port}/robar")
            self.end_headers()

        def log_message(self, *_):
            pass

    servicio = HTTPServer(("127.0.0.1", 0), Redirige)
    for s in (ajeno, servicio):
        threading.Thread(target=s.serve_forever, daemon=True).start()
    try:
        pedido = urllib.request.Request(f"http://127.0.0.1:{servicio.server_port}/api", headers={"Authorization": "Bearer SECRETO"})
        with pytest.raises(urllib.error.HTTPError) as error:
            salida.abrir(pedido, timeout=5)
        assert error.value.code == 302
        assert recibidos == []  # al sitio ajeno no le llegó nada
    finally:
        for s in (ajeno, servicio):
            s.shutdown()


def test_el_mail_de_cada_dueno_es_unico():
    from .test_parte_3 import _sql

    assert _sql("select indexdef from pg_indexes where indexname = 'duenos_email_unico'").startswith("CREATE UNIQUE INDEX")
