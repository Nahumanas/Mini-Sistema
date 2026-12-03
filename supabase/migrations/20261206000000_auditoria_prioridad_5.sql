-- =============================================================================
-- Mantenete · Auditoría, prioridad 5: las dudas que quedaban "para confirmar"
-- =============================================================================
--
-- 1) Cuándo se dio de baja cada empleado (empleados.dado_de_baja). Al quitar a un empleado, ya no puede entrar
--    con su nombre, pero sabe el código del comercio y podría escribir el nombre de un compañero. Con esta fecha
--    la API sabe si el código se cambió DESPUÉS de la baja; si no, el Inicio del jefe le recuerda cambiarlo.
-- 2) Llaves anuladas (privado.llaves_anuladas). Al tocar "Salir", la página le pide a la API que anule la llave
--    de ese turno: aunque alguien se haya guardado una copia, deja de servir en el momento (antes duraba hasta
--    que vencía). Se guarda solo el número al azar de cada llave (no la llave) y se borra cuando habría vencido.
-- 3) La cola de facturas reparte entre comercios (privado.trabajador_tomar). Antes tomaba las 20 más viejas de
--    todos juntos: un comercio con muchas facturas que fallan siempre podía demorar las de los demás. Ahora cada
--    comercio entra con 4 como mucho por vuelta.
-- 4) cobros_mp.orden_mp solo con letras, números, "-" y "_": ese número va dentro de la dirección que se le pide a
--    Mercado Pago, y una barra o un "?" la podrían cambiar por otra.
--
-- No borra ni cambia ningún dato. No hay variables nuevas.

-- ---------------------------------------------------------------- 1) cuándo se dio de baja cada empleado
alter table public.empleados add column if not exists dado_de_baja timestamptz;

-- ---------------------------------------------------------------- 2) llaves anuladas al "Salir"
create table if not exists privado.llaves_anuladas (
  id     text primary key check (id ~ '^[A-Za-z0-9_-]{16,64}$'),
  vence  timestamptz not null
);
revoke all on privado.llaves_anuladas from public, anon, authenticated;

/** Anula una llave (la que mandó la página al salir). De paso borra las que ya habrían vencido solas. */
create or replace function privado.llave_anular(p_id text, p_vence timestamptz)
returns void
language plpgsql security definer set search_path = ''
as $$
begin
  if privado.mi_dueno_id() is null then
    raise exception 'SIN_FICHA' using errcode = 'P0002';
  end if;
  delete from privado.llaves_anuladas where vence < now();
  insert into privado.llaves_anuladas (id, vence) values (p_id, least(p_vence, now() + interval '1 day'))
  on conflict (id) do nothing;
end;
$$;

/** Las llaves anuladas que todavía no vencieron (la API las recuerda unos segundos para no preguntar en cada pedido). */
create or replace function privado.llaves_anuladas_vigentes()
returns setof text
language sql stable security definer set search_path = ''
as $$
  select a.id from privado.llaves_anuladas a where a.vence > now();
$$;

revoke all on function privado.llave_anular(text, timestamptz), privado.llaves_anuladas_vigentes() from public, anon, authenticated;
grant execute on function privado.llave_anular(text, timestamptz), privado.llaves_anuladas_vigentes() to mantenete_api_backend;

-- ---------------------------------------------------------------- 3) la cola de facturas reparte entre comercios
create or replace function privado.trabajador_tomar(p_limite integer)
returns setof public.facturas
language plpgsql security definer set search_path = ''
as $$
begin
  return query
  with candidatas as (
    -- Las que ya pueden salir, numeradas dentro de cada comercio (de la más vieja a la más nueva)
    select f.id, f.proximo_intento,
           row_number() over (partition by f.comercio_id order by f.proximo_intento, f.id) as turno
    from public.facturas f
    where f.estado in ('pendiente', 'enviando') and f.proximo_intento <= now()
      and privado.trabajador_puede(f.comercio_id)
      and not (f.estado = 'pendiente' and f.tipo = 'factura_c'
               and exists (select 1 from public.ventas v where v.id = f.venta_id and v.anulada is not null))
  ),
  elegidas as (
    -- Hasta 4 por comercio en cada vuelta: un comercio con mucha cola no deja esperando a los demás
    select f.id from public.facturas f
    where f.id in (select c.id from candidatas c where c.turno <= 4
                   order by c.turno, c.proximo_intento, c.id
                   limit least(greatest(p_limite, 1), 50))
    order by f.proximo_intento, f.id
    for update of f skip locked
  )
  update public.facturas f set proximo_intento = now() + interval '3 minutes'
  from elegidas e where f.id = e.id
  returning f.*;
end;
$$;
revoke all on function privado.trabajador_tomar(integer) from public;
grant execute on function privado.trabajador_tomar(integer) to mantenete_trabajador;

-- ---------------------------------------------------------------- 4) el número de orden de Mercado Pago
alter table public.cobros_mp drop constraint if exists cobros_mp_orden_mp_formato;
alter table public.cobros_mp add constraint cobros_mp_orden_mp_formato
  check (orden_mp is null or orden_mp ~ '^[A-Za-z0-9_-]{1,64}$');
