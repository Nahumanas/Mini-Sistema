"""La API de Mantenete: la página (Vercel) le pide los datos y ella los guarda en Supabase.

Para correrla en tu compu:  uvicorn app.main:app --reload   (desde la carpeta servidor/)
Documentación automática:   http://localhost:8000/docs   (solo en tu compu: en Render está apagada)
"""

from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from psycopg import errors

from . import config, cuenta_suspendida, trabajador
from .limite import LimiteDeTamano
from .base import cerrar_pool
from .cifrado import FaltaConfigurar
from .rutas import (admin, avisos_mail, caja, clases, comercios, compras, control, cuenta, devoluciones, exportar, facturas, inicio, mercadopago, productos, promos, reservas_web,
                    seguridad, socios,
                    telegram, vencimientos, ventas)


@asynccontextmanager
async def ciclo(_app: FastAPI):
    # El trabajador de fondo que manda las facturas a ARCA (ver trabajador.py)
    trabajador.arrancar()
    yield
    trabajador.parar()
    cerrar_pool()


# En Render no se publica la lista de rutas (/docs, /redoc, /openapi.json): a quien busca por dónde entrar le
# ahorra el trabajo. En tu compu siguen andando para probar.
_sin_documentacion = {"docs_url": None, "redoc_url": None, "openapi_url": None} if config.EN_RENDER else {}
app = FastAPI(title="Mantenete API", version="0.1.0", lifespan=ciclo, **_sin_documentacion)

# Tope de tamaño de lo que llega (limite.py). Va antes que CORS en esta lista, o sea ADENTRO de CORS: así la
# respuesta 413 también lleva los encabezados de CORS y la página puede mostrar el mensaje.
app.add_middleware(LimiteDeTamano)
app.add_middleware(
    CORSMiddleware,
    allow_origins=config.ORIGENES_PERMITIDOS,
    allow_origin_regex=config.ORIGENES_VISTA_PREVIA,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    allow_headers=["Authorization", "Content-Type", "X-Llave"],
)


@app.exception_handler(FaltaConfigurar)
def cifrado_sin_configurar(_pedido: Request, error: FaltaConfigurar):
    """Faltan PIMIENTA_CIFRADO o SECRETO_SESION en Render: lo demás de la API sigue andando."""
    print(f"Cifrado sin configurar: {error}", flush=True)
    return JSONResponse(status_code=503, content={"detail": "El cifrado todavía no está listo en el servidor. Avisale a Nahuel."})


# Cuenta suspendida (solo lectura): la base frena el cambio y acá se convierte en un mensaje claro (403).
app.add_exception_handler(errors.RaiseException, cuenta_suspendida.manejar)


@app.get("/salud", tags=["Salud"])
def salud():
    """Render la consulta para saber si la API está viva. No toca la base: la puede llamar cualquiera, y si
    cada llamada tomara una de las 20 conexiones, muchas llamadas seguidas dejarían sin conexión a las ventas.
    Si la base no anda, lo dicen los pedidos de verdad (y el aviso de Supabase)."""
    return {"ok": True}


for modulo in (admin, inicio, cuenta, seguridad, telegram, avisos_mail, comercios, productos, caja, ventas, devoluciones, facturas, mercadopago, compras, vencimientos, promos,
               socios, clases, reservas_web, control, exportar):
    app.include_router(modulo.router)
