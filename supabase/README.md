# Base de datos en Supabase (paso 5)

Acá viven las tablas de Mantenete en la nube y las reglas que cuidan que **cada dueño vea solo lo suyo**.

| Carpeta | Qué hay |
|---|---|
| `migrations/` | Los cambios de la base, en orden. Cada archivo se corre una sola vez. |
| `pruebas/` | La prueba de aislamiento: dos dueños (Ana y Beto) y Beto intenta ver, cambiar y borrar lo de Ana. |

## Cómo se cuida que un dueño no vea lo de otro

1. Nahuel invita al dueño por su Gmail (el registro abierto está apagado). Al aceptar, se crea su **ficha de dueño** sola.
2. Cada comercio tiene su dueño, y cada venta, producto, gasto, socio, etc. tiene su comercio.
3. **RLS** (Row Level Security): en todas las tablas, la base solo deja leer y escribir filas de **tus** comercios. Lo decide la base con el token del usuario, no la página ni la API, así que aunque alguien cambie un número en la página, no ve nada ajeno.
4. Lo de adentro de una venta (o de una compra, una reserva...) tiene que ser del **mismo comercio**: no se puede vender un producto de otro.
5. Un visitante que no ingresó no ve ninguna tabla.
6. Una sola caja abierta por comercio, aunque haya varias compus.

## Jefe y empleado: el navegador solo entra, todo lo demás pasa por la API

El empleado trabaja en la compu donde el dueño ya entró con Google, así que tiene la sesión de Supabase del
dueño (rol `authenticated`). Por eso, desde la migración `20261202000000_cerrar_data_api.sql`:

- **`authenticated` (el navegador) no puede escribir ninguna tabla** ni leer nada salvo el nombre y el mail de
  su ficha (`duenos.nombre`, `duenos.email`). Tampoco puede entrar al esquema `privado`.
- **La API escribe con su propio rol, `mantenete_api_backend`** (sin login: la API se conecta igual que siempre y
  en cada pedido se "pone el traje" de este rol con el token del usuario, así el RLS separa a los dueños).
  La Data API no puede usar este rol.
- **Tabla nueva:** los permisos se le dan a `mantenete_api_backend`, nunca a `authenticated`. La prueba
  `pruebas/rls.sql` corta si `authenticated` tiene algún permiso de más.

> La **clave secreta** de Supabase (`sb_secret_...`) se saltea todas estas reglas: solo va en las variables del servidor (Render) y nunca se usa para lo que pide un usuario.

## Migraciones: se aplican solas al mergear

Desde noviembre de 2026 las migraciones **ya no se pegan a mano**: al mergear un PR con una migración nueva, el
workflow *Migraciones* la aplica con la CLI de Supabase. Cómo funciona, el paso de la primera vez y las reglas:
[`cli/LEEME.md`](cli/LEEME.md). Lo que sigue más abajo ("pegar en el SQL Editor") es como se hizo hasta entonces.

## Cómo pasar las tablas a Supabase (una sola vez)

1. En Supabase: **SQL Editor** → **New query**.
2. Pegá todo el contenido de `migrations/20261031000000_tablas_y_rls.sql` y tocá **Run**.
3. Debería decir *Success. No rows returned*. En **Table Editor** vas a ver las tablas, todas con el candado de RLS.

## Cómo correr la prueba

GitHub la corre sola en cada PR (trabajo `base-y-rls` de las Pruebas). En una compu con PostgreSQL:

```bash
bash supabase/pruebas/probar-en-local.sh
```

Crea una base de prueba, imita lo mínimo de Supabase, carga las tablas, corre la prueba y la borra. **Nunca se corre contra la base real.**

## Ingreso con Gmail (etapa 3)

- La web usa solo dos variables (en Vercel → Settings → Environment Variables): `NEXT_PUBLIC_SUPABASE_URL` y `NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY`. Si faltan, la web queda en modo demo como antes.
- El dueño entra con Google **una vez** en cada compu o celular del local. Adentro, cada turno sigue igual: empleado con su nombre o jefe con su PIN.
- Si alguien entra con un Gmail que no fue invitado, Supabase lo rechaza (registro abierto apagado) y la página le explica que tiene que contratar.
- Para dar de alta un dueño: Supabase → **Authentication → Users → Invite user** con su Gmail (siempre *Invite*, nunca *Create new user*). Se le crea la ficha de dueño sola.
- **Dos candados** contra los que no fueron invitados: el interruptor *Allow new users to sign up* apagado y, por si quedara prendido, la base no le da ficha de dueño a nadie sin invitación (`20261031200000_solo_invitados.sql`): la página lo saca y le dice que no tiene cuenta.
- Las vistas previas de cada PR (`https://mantenete-*-nahuel-900e.vercel.app/**`) tienen que estar en **Authentication → URL Configuration → Redirect URLs**, si no Google no puede volver a la vista previa.

## Datos de la nube (etapa 4)

- Con `NEXT_PUBLIC_API_URL` cargada en Vercel, el dueño que entra con Gmail trabaja con sus datos de la base (por la API de `servidor/`). Sin ella, sigue viendo la demo.
- La primera vez, la página le pide **crear su primer comercio** y **elegir su PIN de jefe** (en la nube no existe el 1234 de la demo).
- **Si un dueño se olvida el PIN** (y todavía no activó el cifrado): en el SQL Editor, `update public.duenos set pin_sal = null, pin_huella = null where email = 'su@gmail.com';`. La próxima vez que entre como jefe elige uno nuevo. Con el cifrado activado eso ya no alcanza: elige el PIN nuevo con su código de recuperación.

## Cifrado: las llaves (etapa 5, parte 1)

- `20261101000000_cifrado_llaves.sql` agrega dos tablas: `cifrado_duenos` (la clave de cada dueño, envuelta con su PIN y con su frase) y `claves_comercio` (la clave de cada comercio, envuelta con la del dueño y con el código de empleados).
- Ahí **no hay ninguna clave que sirva sola**: para abrirlas falta la pimienta, que vive solo en Render (`PIMIENTA_CIFRADO`).
- Tienen RLS como todas: cada dueño ve y cambia solo las suyas, y no se pueden borrar desde la web.
- **Las copias de la base tienen que incluir estas dos tablas.** Sin ellas, los datos cifrados no se abren ni con la frase.
- Para pasarla a Supabase: después del merge, SQL Editor → New query → pegar el archivo → Run.

## Cifrado: las pantallas (etapa 5, parte 2)

- **La primera vez que el jefe entra** (con su PIN) aparece *Protegé tus datos*: la frase de recuperación en letra grande (se puede imprimir), después hay que escribirla de nuevo sin verla y marcar la casilla "si pierdo el PIN y la frase, pierdo los datos".
- **Código de empleados**: en *Mis comercios*, cada comercio tiene el suyo (6 números, con el PIN del jefe). Con el cifrado activado, el empleado entra con su nombre **y** ese código; si el comercio todavía no tiene código, no puede entrar.
- **Me olvidé el PIN**: con la frase se elige un PIN nuevo y se entra. Los datos siguen todos.
- Al entrar, la página guarda la **llave del turno** (vence a las 12 horas, se borra al cerrar sesión). Si falta o venció, vuelve a pedir el PIN o el código.
- La demo no cambia: no tiene cifrado.
- En pantalla, a la frase se le dice **código de recuperación** ("Anotá tu código de recuperación único"), como pidió Nahuel.

## Cifrado: los datos (etapa 5, parte 3)

- `20261101120000_cifrado_datos.sql` saca de las tablas las columnas con datos del negocio (precios, montos, nombres de
  productos, datos de los socios...) y pone en su lugar una columna **`sobre`** cifrada por la API. El código de los productos
  y el DNI de los socios quedan como **huella** (sirve para que no se repitan, pero no se puede leer).
- **Borra los datos de prueba** que había en la nube (productos, ventas, cajas, compras, gastos, socios, planes, clases...).
  Quedan la cuenta, los comercios, los empleados y las llaves del cifrado. La demo de la página no cambia.
- La base no acepta un dato a la vista donde va el sobre (`check`): solo lo que cifró la API.
- Para pasarla a Supabase: después del merge, SQL Editor → New query → pegar el archivo (botón *Copy raw file* en GitHub) → Run.


## Historial de cambios (auditoría)

- `20261111000000_historial_de_cambios.sql` agrega `public.auditoria_cambios`: un disparador anota solo cada alta,
  cambio o baja de **productos** (incluye precio, costo, stock a mano y desactivar), **gastos** (cambios y borrados)
  y **socios** (vencimiento, plan, alta y baja). Guarda la fila de antes y la de después **tal cual está en la base**:
  los datos del negocio siguen dentro del sobre cifrado.
- Quién: el Gmail de la cuenta, y si fue el jefe o qué empleado (`rol` = `jefe` o `empleado:<id>`), que lo avisa la API.
  Por qué: `motivo` (`a mano`, `importar`, `alta`, `compra`, `cuota`, `anulacion`...). Desde el SQL Editor queda `base:postgres`.
- Para no llenar la base, el stock que mueven las ventas, compras, retiros y anulaciones no se anota acá (ya tiene
  su registro en su tabla), ni las clases que mueve cada reserva. Las tandas de producción sí (no tienen otro registro fijo).
- Cada dueño lo puede leer (RLS); nadie lo puede escribir ni cambiar desde afuera. Se borra solo con su comercio.

## El mail del dueño sigue al de su cuenta

- `20261111100000_sincronizar_mail_del_dueno.sql`: cuando cambia `auth.users.email` (corregido en Supabase →
  Authentication, o un cambio que el dueño confirmó), un disparador lo copia a `duenos.email`. Importa porque
  `/admin` busca a los clientes por ese mail.
- Es `security definer` porque el que cambia `auth.users` es Supabase Auth, que no tiene permiso sobre `public.duenos`.
- Si la copia fallara, no frena el cambio de la cuenta: deja un aviso en los registros de la base.
