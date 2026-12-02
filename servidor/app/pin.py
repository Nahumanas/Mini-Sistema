"""El PIN de jefe (y el código de empleados): reglas, huella y traba por intentos fallidos.

En la nube la "huella" del PIN no sale nunca de la base: la página manda el PIN y la API dice si es
correcto. La huella es PBKDF2 (miles de vueltas de SHA-256 con sal), más lenta de adivinar que la de la demo.

Con pimienta (desde la migración 20261202000000): antes de PBKDF2 el PIN se mezcla (HMAC) con una clave que
sale de PIMIENTA_CIFRADO, que vive solo en Render. Sin ella, con una copia de la base o leyendo la huella,
no se puede probar PIN por PIN en otra compu: un PIN de 4 números ya no sale en segundos.
Las huellas viejas (sin pimienta) se siguen aceptando y se cambian por una nueva la próxima vez que el
jefe pone bien su PIN (ver llaves.renovar_huella). Nadie tiene que hacer nada.

El número de vueltas lo decide SIEMPRE el servidor (VUELTAS). El que viene escrito en la huella guardada no se
usa para calcular: si no es exactamente VUELTAS, la huella no vale. Así nadie puede guardar una huella con
2.000 millones de vueltas y trabar la API (auditoría, medio 9).
"""

import hashlib
import hmac
import re
import time

from fastapi import HTTPException

from . import cifrado
from .autenticacion import Usuario
from .base import leer

VUELTAS = 100_000  # fijo en el código: si se cambiara, ningún PIN guardado coincidiría más
SIN_PIMIENTA = "pbkdf2_sha256"  # huellas viejas
CON_PIMIENTA = "pbkdf2_sha256_p"
_SAL = re.compile(r"[0-9a-f]{32}")
_CALCULO = re.compile(r"[0-9a-f]{64}")
INTENTOS_MAXIMOS = 5  # PIN (o código o frase) mal escrito 5 veces seguidas → se traba 5, 15 o 30 minutos (en la base)
# La traba en memoria queda solo para el DNI de las reservas web (sin cuenta ni PIN): ver revisar_traba más abajo.
ESPERA_SEGUNDOS = 60
_fallos: dict[str, tuple[int, float]] = {}  # "web|..." → (fallos seguidos, trabado hasta)


def _calcular(pin: str, sal: str, esquema: str) -> str:
    secreto = pin.encode()
    if esquema == CON_PIMIENTA:
        secreto = hmac.new(cifrado.pimienta_pin(), secreto, hashlib.sha256).digest()
    return hashlib.pbkdf2_hmac("sha256", secreto, bytes.fromhex(sal), VUELTAS).hex()


def huella(pin: str, sal: str) -> str:
    """La huella para guardar. Con la pimienta cargada (Render), siempre con pimienta."""
    esquema = CON_PIMIENTA if cifrado.configurado() else SIN_PIMIENTA
    return f"{esquema}${VUELTAS}${_calcular(pin, sal, esquema)}"


def coincide(pin: str, sal: str | None, guardada: str | None) -> bool:
    """¿Es ese el PIN? Solo acepta huellas con el formato exacto de la API; cualquier otra cosa, no coincide
    (sin calcular nada: una huella rara no puede hacer trabajar al servidor)."""
    if not sal or not guardada or not _SAL.fullmatch(sal):
        return False
    partes = guardada.split("$")
    if len(partes) != 3:
        return False
    esquema, vueltas, calculo = partes
    if esquema not in (SIN_PIMIENTA, CON_PIMIENTA) or vueltas != str(VUELTAS) or not _CALCULO.fullmatch(calculo):
        return False
    if esquema == CON_PIMIENTA:
        cifrado.exigir_configurado()  # sin la pimienta en Render no se puede comprobar: la API contesta 503 (avisar a Nahuel)
    # compare_digest tarda lo mismo acierte o no: no da pistas de cuántos caracteres coincidieron
    return hmac.compare_digest(_calcular(pin, sal, esquema), calculo)


def hay_que_renovar(guardada: str | None) -> bool:
    """¿Es una huella vieja (sin pimienta) que conviene cambiar ahora que el PIN se comprobó?"""
    return bool(guardada) and guardada.split("$")[0] == SIN_PIMIENTA and cifrado.configurado()


# PIN muy usados que no son seguidos ni repetidos: columnas y diagonales del teclado, pares e impares (igual que lib/pin.ts)
PIN_COMUNES = {"2580", "0852", "1470", "0741", "3690", "0963", "1590", "0951", "3570", "0753", "1357", "7531", "2468", "8642",
               "13579", "97531", "24680", "08642", "147258", "258369", "369258", "159753", "147852", "123321", "321123", "112233"}


def pin_facil(pin: str) -> str | None:
    """Por qué ese PIN es muy fácil de adivinar, o None si está bien (las mismas reglas que pinFacil de lib/pin.ts)."""
    if len(set(pin)) < 3:
        return "Ese PIN es muy fácil de adivinar: usá por lo menos 3 números distintos (no 1111, 1212 ni 1122)."
    pasos = {(int(b) - int(a)) % 10 for a, b in zip(pin, pin[1:])}
    if len(pasos) == 1 and pasos & {1, 9}:
        return "Ese PIN es muy fácil de adivinar: tiene los números seguidos (como 1234 o 45678)."
    if re.fullmatch(r"(\d{2,4})\1+", pin):
        return "Ese PIN es muy fácil de adivinar: repite el mismo pedazo (como 123123)."
    if re.fullmatch(r"(19|20)\d\d", pin):
        return "Ese PIN parece un año (como 1990 o 2026): es lo primero que se prueba. Elegí otro."
    if pin in PIN_COMUNES:
        return "Ese PIN es de los más usados (sigue una línea del teclado o pares/impares). Elegí otro."
    return None


def validar_pin_nuevo(nuevo: str) -> None:
    """Las mismas reglas que la página (lib/pin.ts): de 4 a 8 números y que no sea muy fácil."""
    if not re.fullmatch(r"\d{4,8}", nuevo):
        raise HTTPException(422, "El PIN tiene que tener de 4 a 8 números (sin letras ni espacios).")
    facil = pin_facil(nuevo)
    if facil:
        raise HTTPException(422, facil)


def validar_codigo_empleados(codigo: str, pin_jefe: str) -> None:
    """El código de empleados: 6 números, no muy fácil y distinto del PIN del jefe."""
    if not re.fullmatch(r"\d{6}", codigo):
        raise HTTPException(422, "El código de empleados tiene que tener 6 números (sin letras ni espacios).")
    facil = pin_facil(codigo)
    if facil:
        raise HTTPException(422, facil.replace("Ese PIN", "Ese código"))
    if codigo == pin_jefe:
        raise HTTPException(422, "El código de empleados no puede ser igual a tu PIN de jefe.")


# ---------------------------------------------------------------- traba del PIN, el código y la frase (en la base)
# Migración 20261202100000. El intento se anota ANTES de comprobarlo, en la base y trabando la fila: aunque
# lleguen 50 intentos a la vez, pasan de a uno, y del sexto en adelante ya encuentran la traba puesta.
# (Antes vivía en la memoria de la API: se anotaba DESPUÉS de comprobar, y varios a la vez se pisaban.)

def _minutos(segundos: int) -> str:
    minutos = max(1, -(-segundos // 60))
    return "un minuto" if minutos == 1 else f"{minutos} minutos"


# Para mandarlo en el mismo viaje que otras consultas (leer): después, frenar_si_trabado(filas[0]["espera"]).
ANOTAR = "select privado.intento_pin_anotar(%s) as espera"


def intento(usuario: Usuario, clave: str, que: str = "el PIN") -> None:
    """Anota un intento (de PIN, código o frase) justo antes de comprobarlo. 429 si está trabado.
    clave: usuario.id para el PIN de jefe, f"{usuario.id}|frase", f"{usuario.id}|empleados={comercio}"."""
    ((fila,),) = leer(usuario, (ANOTAR, (clave,)))  # (leer: un solo viaje a la base)
    frenar_si_trabado(fila["espera"], que)


def frenar_si_trabado(espera: int, que: str = "el PIN") -> None:
    if espera:
        raise HTTPException(429, f"Escribiste mal {que} {INTENTOS_MAXIMOS} veces seguidas. "
                                 f"Por seguridad, esperá {_minutos(espera)} y probá de nuevo.")


def acierto(usuario: Usuario, clave: str) -> None:
    """Estaba bien: la cuenta de intentos (y la traba, si el último intento la había puesto) vuelve a cero."""
    leer(usuario, ("select privado.intento_pin_correcto(%s)", (clave,)))


# ---------------------------------------------------------------- traba en memoria (solo el DNI de reservas web)

def revisar_traba(clave: str, que: str = "el PIN") -> None:
    _, hasta = _fallos.get(clave, (0, 0.0))
    if hasta > time.monotonic():
        raise HTTPException(429, f"Escribiste mal {que} {INTENTOS_MAXIMOS} veces. Esperá un minuto y probá de nuevo.")


def anotar_intento(clave: str, correcto: bool) -> None:
    if correcto:
        _fallos.pop(clave, None)
        return
    fallos = _fallos.get(clave, (0, 0.0))[0] + 1
    if fallos >= INTENTOS_MAXIMOS:
        _fallos[clave] = (0, time.monotonic() + ESPERA_SEGUNDOS)
    else:
        _fallos[clave] = (fallos, 0.0)
