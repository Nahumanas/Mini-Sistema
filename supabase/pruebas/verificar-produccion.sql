-- =============================================================================
-- Mantenete · Revisión de la base de producción (auditoría, prioridad 5)
-- =============================================================================
--
-- SOLO LEE: no cambia nada. Cada fila es un control con "bien" = true o false y qué mira.
-- Se puede correr cuando se quiera (por ejemplo, después de cada migración): con el conector de Supabase,
-- o pegándolo en el SQL Editor (es una consulta, no una migración).
--
-- Lo que NO se puede ver desde SQL (está en los paneles; ver la guía de ajustes):
--   · Supabase → Authentication: que el registro abierto esté apagado y cuánto dura la sesión.
--   · Supabase → Data API: qué esquemas están expuestos (igual, sin el permiso USAGE no se puede leer nada).
--   · GitHub: la protección de la rama main y el ambiente "produccion".

with controles (control, bien, detalle) as (
  -- El navegador (anon y authenticated) no entra al esquema privado
  select 'privado cerrado al navegador',
         not has_schema_privilege('anon', 'privado', 'usage') and not has_schema_privilege('authenticated', 'privado', 'usage'),
         'anon y authenticated sin USAGE en privado'
  union all
  -- El navegador no escribe ninguna tabla (desde la migración 20261202000000 todo pasa por la API)
  select 'el navegador no escribe tablas',
         not exists (select 1 from information_schema.role_table_grants
                     where grantee in ('anon', 'authenticated') and table_schema in ('public', 'privado')
                       and privilege_type in ('INSERT', 'UPDATE', 'DELETE', 'TRUNCATE')),
         coalesce((select string_agg(distinct table_schema || '.' || table_name || ':' || privilege_type, ', ')
                   from information_schema.role_table_grants
                   where grantee in ('anon', 'authenticated') and table_schema in ('public', 'privado')
                     and privilege_type in ('INSERT', 'UPDATE', 'DELETE', 'TRUNCATE')), 'ninguna')
  union all
  -- Toda tabla de public tiene RLS prendido
  select 'RLS en todas las tablas de public',
         not exists (select 1 from pg_class c join pg_namespace n on n.oid = c.relnamespace
                     where n.nspname = 'public' and c.relkind = 'r' and not c.relrowsecurity),
         coalesce((select string_agg(c.relname, ', ') from pg_class c join pg_namespace n on n.oid = c.relnamespace
                   where n.nspname = 'public' and c.relkind = 'r' and not c.relrowsecurity), 'todas con RLS')
  union all
  -- Nadie entró sin invitación (el registro abierto tiene que estar apagado en Authentication)
  select 'usuarios sin invitación',
         not exists (select 1 from auth.users where invited_at is null),
         (select count(*) from auth.users where invited_at is null) || ' de ' || (select count(*) from auth.users)
  union all
  -- Mails repetidos entre dueños (hay un índice único desde la migración 20261204000000)
  select 'mails de dueños sin repetir',
         not exists (select lower(email) from public.duenos where email <> '' group by 1 having count(*) > 1),
         'duenos_email_unico'
  union all
  -- Facturas trabadas: pendientes con muchos intentos (más de 20 = más de ~9 horas sin salir)
  select 'facturas sin salir hace mucho',
         not exists (select 1 from public.facturas where estado in ('pendiente', 'enviando') and intentos > 20),
         (select count(*) from public.facturas where estado in ('pendiente', 'enviando')) || ' en la cola, '
           || (select count(*) from public.facturas where estado in ('pendiente', 'enviando') and intentos > 20)
           || ' con más de 20 intentos'
  union all
  -- Números de orden de Mercado Pago con caracteres que cambiarían la dirección
  select 'órdenes de Mercado Pago limpias',
         not exists (select 1 from public.cobros_mp where orden_mp is not null and orden_mp !~ '^[A-Za-z0-9_-]{1,64}$'),
         'solo letras, números, - y _'
  union all
  -- Sales de Argon2 con los parámetros de siempre (46 MiB, 1 vuelta, 1 hilo)
  select 'sales de Argon2 normales',
         not exists (select 1 from (
           select sal_pin s from public.cifrado_duenos union all select sal_frase from public.cifrado_duenos
           union all select sal_empleado from public.claves_comercio where sal_empleado is not null) x
           where split_part(s, '$', 2) <> 'm=47104,t=1,p=1'),
         'm=47104,t=1,p=1'
  union all
  -- Sobres cifrados viejos (v1) que quedan: pasan a v2 solos al modificarse (informativo, no es un error)
  select 'sobres viejos (v1), informativo',
         true,
         (select count(*) from public.ventas where sobre like 'v1:%') || ' ventas, '
           || (select count(*) from public.productos where sobre like 'v1:%') || ' productos'
)
select control, bien, detalle from controles order by bien, control;
