"""Prepara una base PostgreSQL de prueba (nunca la de Supabase) y tokens firmados con una llave propia.

Usa las mismas variables de PostgreSQL que supabase/pruebas/probar-en-local.sh (PGHOST, PGUSER...).
"""

import os
import secrets
import subprocess
import time
import uuid
from pathlib import Path

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec

BASE = "mantenete_prueba_api"
RAIZ = Path(__file__).resolve().parents[2]
SUPABASE = RAIZ / "supabase"
URL_FALSA = "https://proyecto-de-prueba.supabase.co"


def _psql(*args: str) -> None:
    subprocess.run(["psql", "-q", "-v", "ON_ERROR_STOP=1", *args], check=True, capture_output=True)


@pytest.fixture(scope="session", autouse=True)
def base_de_prueba():
    _psql("-d", "postgres", "-c", f"drop database if exists {BASE}", "-c", f"create database {BASE}")
    _psql("-d", BASE, "-f", str(SUPABASE / "pruebas" / "simular-supabase.sql"))
    for migracion in sorted((SUPABASE / "migrations").glob("*.sql")):
        _psql("-d", BASE, "-f", str(migracion))
    host = os.environ.get("PGHOST", "localhost")
    usuario = os.environ.get("PGUSER", "postgres")
    clave = os.environ.get("PGPASSWORD", "")
    puerto = os.environ.get("PGPORT", "5432")
    os.environ["DATABASE_URL"] = f"host={host} port={puerto} dbname={BASE} user={usuario}" + (f" password={clave}" if clave else "")
    os.environ["SUPABASE_URL"] = URL_FALSA
    # Los secretos del cifrado (en Render los genera Nahuel; acá unos de prueba que cambian cada vez)
    from app import config

    config.PIMIENTA_CIFRADO = secrets.token_urlsafe(32)
    config.SECRETO_SESION = secrets.token_urlsafe(32)
    yield
    from app.base import cerrar_pool

    cerrar_pool()
    _psql("-d", "postgres", "-c", f"drop database if exists {BASE}")


LLAVE = ec.generate_private_key(ec.SECP256R1())


@pytest.fixture(scope="session")
def cliente(base_de_prueba):
    from fastapi.testclient import TestClient

    from app import autenticacion, config
    from app.main import app

    config.DATABASE_URL = os.environ["DATABASE_URL"]
    config.SUPABASE_URL = URL_FALSA
    autenticacion.obtener_clave = lambda _token: LLAVE.public_key()  # en vez de bajar las llaves de Supabase
    return TestClient(app)


def token_para(usuario_id: str, email: str, llave=LLAVE, vence_en: int = 3600, **extra) -> str:
    ahora = int(time.time())
    claims = {"sub": usuario_id, "email": email, "aud": "authenticated", "role": "authenticated",
              "iss": f"{URL_FALSA}/auth/v1", "iat": ahora, "exp": ahora + vence_en, **extra}
    return jwt.encode(claims, llave, algorithm="ES256")


PIN_DE_PRUEBA = "4826"


def crear_usuario(email: str, invitado: bool = True, cifrado: bool = True, comercios_pagos: int | None = 20) -> dict:
    """Como cuando Nahuel invita un Gmail (o alguien se cuela sin invitación).

    Con cifrado (lo normal desde la parte 3), el dueño ya eligió su PIN (PIN_DE_PRUEBA), activó el cifrado
    y entró como jefe: los encabezados llevan su llave de sesión (X-Llave), como los manda la página.

    comercios_pagos: cuántos comercios puede crear (el tope de la migración 20261117000000). Las pruebas
    arrancan con muchos para que el tope no se meta en lo que prueban; None = sin ficha en privado.clientes
    (como un cliente recién invitado: tope 1)."""
    uid = str(uuid.uuid4())
    sql = f"insert into auth.users (id, email, invited_at) values ('{uid}', '{email}', {'now()' if invitado else 'null'})"
    _psql("-d", BASE, "-c", sql)
    if invitado and comercios_pagos is not None:
        dar_comercios(uid, comercios_pagos)
    encabezados = {"Authorization": f"Bearer {token_para(uid, email)}"}
    if invitado and cifrado:
        encabezados["X-Llave"] = activar_cifrado(encabezados)
    return encabezados


def dar_comercios(usuario_id: str, cantidad: int) -> None:
    """Le deja crear hasta `cantidad` comercios (como si Nahuel se lo subiera en /admin). Su plan queda en "prueba"."""
    _psql("-d", BASE, "-c",
          f"insert into privado.clientes (dueno_id, comercios_pagos) select id, {int(cantidad)} from public.duenos "
          f"where usuario_id = '{usuario_id}' on conflict (dueno_id) do update set comercios_pagos = excluded.comercios_pagos")


def crear_promo(cliente, jefe: dict, comercio_id: int, porcentaje: float, **datos) -> dict:
    """Una promo del jefe (por defecto, % en un producto: pasar productoId o categoria). Las ventas ya no aceptan
    un descuento inventado: el servidor lo calcula con las promos de la base."""
    r = cliente.post(f"/comercios/{comercio_id}/promos", json={"nombre": f"{porcentaje:g} % off", "tipo": "producto",
                                                               "porcentaje": porcentaje, **datos}, headers=jefe)
    assert r.status_code == 201, r.text
    return r.json()


def cargar_empleado(cliente, jefe: dict, comercio_id: int, nombre: str = "Martina") -> int:
    """El jefe (con su llave) anota un empleado en el comercio, como en Mis comercios. Devuelve su id."""
    r = cliente.post(f"/comercios/{comercio_id}/empleados", json={"nombre": nombre}, headers=jefe)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def activar_cifrado(encabezados: dict, pin: str = PIN_DE_PRUEBA) -> str:
    """Elige el PIN, activa el cifrado con una frase nueva y devuelve la llave de jefe."""
    from fastapi.testclient import TestClient

    from app.main import app

    cliente = TestClient(app)
    assert cliente.put("/yo/pin", json={"nuevo": pin}, headers=encabezados).status_code == 200
    frase = cliente.get("/yo/cifrado/frase-nueva", headers=encabezados).json()["frase"]
    r = cliente.post("/yo/cifrado/activar", json={"pin": pin, "frase": frase, "acepto": True}, headers=encabezados)
    assert r.status_code == 200, r.text
    return r.json()["llave"]
