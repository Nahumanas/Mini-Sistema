-- =============================================================================
-- Mantenete · Cerrar la Data API (auditoría de seguridad, prioridad 1)
-- =============================================================================
--
-- El problema: el empleado trabaja en el navegador donde el dueño ya entró con Google, así que tiene en la
-- mano la sesión de Supabase del dueño (rol "authenticated"). Hasta ahora ese rol podía leer y ESCRIBIR casi
-- todas las tablas directo, por la Data API, sin pasar por la API (que es la que pide el PIN de jefe y
-- revisa los permisos de cada empleado). El RLS solo separa dueños entre sí, no jefe de empleado.
-- Con eso un empleado con un poco de conocimiento técnico podía:
--   - leer la huella del PIN del jefe y adivinarlo en su compu (grave 1);
--   - darse permisos, cambiar a dónde llegan los avisos o borrar ventas (grave 2);
--   - pisar las llaves del cifrado y dejar al dueño sin sus datos (grave 3);
--   - pisar la huella del PIN con un número de vueltas enorme y trabar la API (medio 9);
--   - reusar un pago de Mercado Pago para otra venta reescribiendo cobros_mp (medio 10).
--
-- El arreglo:
-- 1) Un rol propio de la API, mantenete_api_backend (sin login, como mantenete_trabajador). La API se sigue
--    conectando igual (mismo DATABASE_URL de Render) y en cada pedido se "pone el traje" de ESTE rol en vez
--    del de authenticated, con el token del usuario como siempre: el RLS separa a los dueños igual que antes.
--    La Data API (PostgREST) NO puede usar este rol: solo puede cambiar a los roles que tiene "authenticator"
--    (anon y authenticated), y a este no se le da.
-- 2) La API pasa a tener TODOS los permisos que tenía authenticated (los mismos, columna por columna:
--    facturas solo lectura, token de Mercado Pago escondido, etc.).
-- 3) A authenticated (el navegador) se le saca todo. Lo único que el navegador lee directo es su nombre y su
--    mail (src/store/cuenta.ts): eso queda. Todo lo demás ya pasaba por la API.
-- 4) Tampoco puede entrar al esquema privado (las funciones internas): defensa por si algún día se publica.
-- 5) cobros_mp: una orden de Mercado Pago sirve para UN solo cobro (único), y un cobro resuelto ya no se
--    puede volver a "esperando" ni cambiar de orden (ni siquiera desde la API).
--
-- Tablas nuevas de acá en adelante: darle los permisos a mantenete_api_backend, NO a authenticated
-- (supabase/pruebas/rls.sql lo controla solo).
-- No borra ni cambia ningún dato. No hay que cargar ninguna variable nueva.

-- ---------------------------------------------------------------- 1) el rol de la API
do $$
begin
  if not exists (select from pg_roles where rolname = 'mantenete_api_backend') then
    create role mantenete_api_backend nologin inherit;
  end if;
end;
$$;
-- Hereda de authenticated lo que es de Supabase y no se puede dar a mano: auth.uid() y las reglas RLS
-- ("to authenticated" vale también para quien es miembro de authenticated).
grant authenticated to mantenete_api_backend;
-- La API se conecta con el mismo usuario que corre las migraciones (postgres): así se puede poner este traje.
grant mantenete_api_backend to current_user;
grant usage on schema public, privado to mantenete_api_backend;

-- ---------------------------------------------------------------- 2) los permisos de authenticated, a la API
-- Se copian tal cual estaban (tabla por tabla y columna por columna), así la API puede hacer exactamente lo
-- mismo que antes y nada más.
do $$
declare
  r record;
begin
  -- Permisos de tabla entera (y de secuencias)
  for r in
    select c.oid::regclass as tabla, c.relkind, a.privilege_type
    from pg_class c
    cross join lateral aclexplode(c.relacl) a
    where c.relnamespace = 'public'::regnamespace
      and c.relkind in ('r', 'p', 'v', 'm', 'f', 'S')
      and a.grantee = 'authenticated'::regrole
  loop
    if r.relkind = 'S' then
      execute format('grant %s on sequence %s to mantenete_api_backend', r.privilege_type, r.tabla);
    else
      execute format('grant %s on table %s to mantenete_api_backend', r.privilege_type, r.tabla);
    end if;
  end loop;
  -- Permisos por columna (duenos, datos_fiscales, mercadopago_cuentas...)
  for r in
    select c.oid::regclass as tabla, at.attname, a.privilege_type
    from pg_class c
    join pg_attribute at on at.attrelid = c.oid and at.attnum > 0 and not at.attisdropped
    cross join lateral aclexplode(at.attacl) a
    where c.relnamespace = 'public'::regnamespace
      and a.grantee = 'authenticated'::regrole
  loop
    execute format('grant %s (%I) on table %s to mantenete_api_backend', r.privilege_type, r.attname, r.tabla);
  end loop;
end;
$$;

-- ---------------------------------------------------------------- 3) el navegador: solo su nombre y su mail
-- Sacar el permiso de la tabla entera también saca los de cada columna (en PostgreSQL sacar solo una columna
-- no alcanza cuando el permiso se dio para toda la tabla: por eso se saca todo y se vuelve a dar lo justo).
revoke all on all tables in schema public from authenticated;
revoke all on all sequences in schema public from authenticated;
grant select (nombre, email) on public.duenos to authenticated;

-- ---------------------------------------------------------------- 4) el esquema privado, solo para la API
-- Las funciones de privado siguen "dadas" a authenticated (así las migraciones viejas y la API andan igual,
-- porque la API lo hereda), pero sin poder entrar al esquema el navegador no puede llamar a ninguna.
revoke usage on schema privado from authenticated;

-- ---------------------------------------------------------------- 5) cobros_mp: una orden, un cobro
-- (Se revisó en producción antes de escribir esto: no hay órdenes repetidas.)
alter table public.cobros_mp drop constraint if exists cobros_mp_orden_mp_unica;
alter table public.cobros_mp add constraint cobros_mp_orden_mp_unica unique (orden_mp);

-- Un cobro solo se mueve de "esperando" a pagado, cancelado o vencido, una vez, y su orden no se cambia.
-- Así, aunque alguien llegara a escribir la tabla, no puede "reciclar" un pago ya usado.
create or replace function privado.cobro_mp_no_se_recicla()
returns trigger
language plpgsql set search_path = ''
as $$
begin
  if old.estado <> 'esperando' then
    raise exception 'Ese cobro de Mercado Pago ya está resuelto (%): no se puede cambiar.', old.estado
      using errcode = 'check_violation';
  end if;
  if new.orden_mp is distinct from old.orden_mp or new.referencia is distinct from old.referencia
     or new.comercio_id is distinct from old.comercio_id or new.detalle is distinct from old.detalle
     or new.sobre is distinct from old.sobre then
    raise exception 'La orden, el comercio y el detalle de un cobro de Mercado Pago no se cambian.'
      using errcode = 'check_violation';
  end if;
  return new;
end;
$$;
revoke all on function privado.cobro_mp_no_se_recicla() from public;

drop trigger if exists cobro_mp_no_se_recicla on public.cobros_mp;
create trigger cobro_mp_no_se_recicla before update on public.cobros_mp
  for each row execute function privado.cobro_mp_no_se_recicla();
