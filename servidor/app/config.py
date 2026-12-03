"""Configuración de la API. Todo sale de variables de entorno (en Render: pestaña Environment)."""

import os

# Conexión a la base de Supabase (Project Settings → Database → Connection string, modo "Transaction pooler").
# Lleva la contraseña de la base: es SECRETA, solo va en Render.
DATABASE_URL = os.environ.get("DATABASE_URL", "")
# Cuántas conexiones a la base a la vez, como máximo (ver base.py). No es secreta.
POOL_MAXIMO = int(os.environ.get("POOL_MAXIMO", "20"))

# La dirección del proyecto de Supabase (no es secreta). Con ella se bajan las llaves públicas
# que firman los tokens de los usuarios, para comprobar que un token es de verdad.
SUPABASE_URL = os.environ.get("SUPABASE_URL", "").rstrip("/")

# Solo para proyectos viejos de Supabase que firman con un secreto compartido (HS256). Si tu proyecto
# usa "JWT Signing Keys" (lo normal desde 2025), dejala vacía. Si se usa, es SECRETA.
SUPABASE_JWT_SECRET = os.environ.get("SUPABASE_JWT_SECRET", "")

# Cifrado (etapa 5). Las dos son SECRETAS y van solo en Render (botón "Generate": 32 caracteres o más).
# PIMIENTA_CIFRADO: se mezcla con los PIN y códigos. NO SE CAMBIA NUNCA: si se pierde o se cambia, los PIN
#   dejan de abrir los datos y cada dueño tiene que entrar con su frase de recuperación. Guardá una copia en papel.
# SECRETO_SESION: cierra las "llaves de sesión" que la página guarda mientras alguien está adentro. Si se cambia,
#   no se pierde nada: todos vuelven a poner su PIN o código.
PIMIENTA_CIFRADO = os.environ.get("PIMIENTA_CIFRADO", "")
SECRETO_SESION = os.environ.get("SECRETO_SESION", "")

# ¿Corre en Render (producción)? Render pone RENDER=true en todos sus servicios: no hace falta una variable nueva.
EN_RENDER = os.environ.get("RENDER", "").strip().lower() == "true"

# Desde qué páginas se puede llamar a la API (las de Mantenete y las vistas previas de Vercel).
# La página en tu compu (localhost) solo se acepta cuando la API también corre en tu compu, no en Render.
ORIGENES_PERMITIDOS = [
    "https://mantenete-app.vercel.app",
    "https://mantenete.vercel.app",
    "https://app.mantenete.com.ar",
] + ([] if EN_RENDER else ["http://localhost:3000"])
# Las vistas previas de Vercel de ESTE equipo: "mantenete[-app]-git-<rama>-nahuel-900e" o "mantenete[-app]-<código de 9>-nahuel-900e".
# Antes aceptaba cualquier "mantenete-<algo>-nahuel-900e"; ahora solo esas dos formas (menos nombres posibles para un
# proyecto ajeno). Igual no es una puerta: la API no usa cookies, cada pedido trae su propia sesión.
ORIGENES_VISTA_PREVIA = r"https://mantenete(-app)?-(git-[a-z0-9-]+|[a-z0-9]{9})-nahuel-900e\.vercel\.app"

# Avisos al celular del jefe (etapa 6). La clave del bot de Telegram (la da @BotFather) es SECRETA:
# solo va en Render. Sin ella la API anda igual, solo que no manda avisos.
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()

# Pantalla de administrador (solo Nahuel): para INVITAR clientes desde la pantalla hace falta la clave
# "secret" (o "service_role") de Supabase (Project Settings → API Keys). Es MUY SECRETA: saltea todas las
# reglas RLS. Va solo en Render; la API la usa para una sola cosa: mandar la invitación por mail.
# Sin ella, la pantalla anda igual, pero el botón "Invitar" avisa que falta.
SUPABASE_SECRET_KEY = os.environ.get("SUPABASE_SECRET_KEY", "").strip()
# A dónde lleva el link del mail de invitación.
URL_SISTEMA = os.environ.get("URL_SISTEMA", "https://mantenete-app.vercel.app").rstrip("/")

# Avisos por mail (stock bajo y cierre de caja). Ver correo.py.
# Opción 1 (anda en Render gratis): la clave de la API de Brevo (SECRETA) y el mail que figura como remitente
# (tiene que estar verificado en Brevo → Senders).
BREVO_API_KEY = os.environ.get("BREVO_API_KEY", "").strip()
# Opción 2 (Render pago o en tu compu): SMTP, por ejemplo Gmail con contraseña de aplicación (SMTP_CLAVE es SECRETA).
SMTP_HOST = os.environ.get("SMTP_HOST", "").strip()
SMTP_PUERTO = int(os.environ.get("SMTP_PUERTO", "587"))
SMTP_USUARIO = os.environ.get("SMTP_USUARIO", "").strip()
SMTP_CLAVE = os.environ.get("SMTP_CLAVE", "").strip()
# Quién figura como remitente (no son secretos)
CORREO_REMITENTE = os.environ.get("CORREO_REMITENTE", "").strip()
CORREO_NOMBRE = os.environ.get("CORREO_NOMBRE", "Mantenete").strip()

# Factura electrónica de ARCA. Ver arca.py. Cada ambiente tiene SU certificado y SU clave privada, en formato PEM
# (el texto que empieza con "-----BEGIN"). Las claves privadas son SECRETAS: van solo en Render y nunca en GitHub.
# Si Render guarda los saltos de línea como "\n", igual se aceptan. Sin el par de un ambiente, ese ambiente no factura.
#   · Homologación (prueba): el certificado que Nahuel saca en WSASS.
ARCA_CERTIFICADO = os.environ.get("ARCA_CERTIFICADO", "").strip()
ARCA_CLAVE_PRIVADA = os.environ.get("ARCA_CLAVE_PRIVADA", "").strip()
#   · Producción (facturas con validez fiscal): el de "Administración de Certificados Digitales" (con clave fiscal).
#     Cada comercio autoriza al CUIT de ESTE certificado a facturar por él (Administrador de Relaciones).
ARCA_CERTIFICADO_PRODUCCION = os.environ.get("ARCA_CERTIFICADO_PRODUCCION", "").strip()
ARCA_CLAVE_PRIVADA_PRODUCCION = os.environ.get("ARCA_CLAVE_PRIVADA_PRODUCCION", "").strip()
