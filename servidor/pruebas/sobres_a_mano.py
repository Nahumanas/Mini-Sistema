"""Para las pruebas: armar un sobre "a mano" con la clave de un comercio (como lo haría alguien que la tiene)."""

from app import cifrado
from app.sobres import CAMPOS, Cofre

from .test_parte_3 import _sql


def cofre_de(comercio_id: int, jefe: dict) -> Cofre:
    """El cofre del jefe de ese comercio, sin pasar por la API (sus encabezados de prueba traen la llave)."""
    usuario = _sql(f"select d.usuario_id from public.duenos d join public.comercios c on c.dueno_id = d.id where c.id = {comercio_id}")
    clave = _sql(f"select clave_dueno from public.claves_comercio where comercio_id = {comercio_id}")
    return Cofre(None, cifrado.abrir_llave(jefe["X-Llave"], usuario), [{"comercio_id": comercio_id, "clave_dueno": clave}])


def sobre_a_mano(comercio_id: int, jefe: dict, tabla: str, valores: dict, fila: str | None = None) -> str:
    """Un sobre v2 de esa tabla. fila: el número de fila (para "reemplazar" el de una fila que ya existe)."""
    cofre = cofre_de(comercio_id, jefe)
    if fila is not None:
        cofre.recordar(tabla, {"id": -1, "sobre": f"v2:{fila}:x"})
    return cofre.cerrar(tabla, comercio_id, {k: valores.get(k) for k in CAMPOS[tabla]}, -1 if fila else None)
