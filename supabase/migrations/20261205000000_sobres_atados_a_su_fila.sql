-- =============================================================================
-- Mantenete · Cada sobre cifrado queda atado a SU fila (auditoría, hallazgo medio 12; prioridad 4A)
-- =============================================================================
--
-- Antes, un sobre (los montos y nombres cifrados de una fila) estaba atado solo a su tabla y a su comercio. Alguien
-- que pudiera escribir en la base podía copiar el sobre de una fila a otra del mismo comercio: por ejemplo, el
-- arqueo de un día tranquilo sobre el de hoy, o el total de una venta chica sobre una grande. Abría bien y no
-- quedaba ningún rastro.
--
-- Ahora la API cierra cada sobre nuevo como "v2:<número de fila>:<cifrado>". El número de fila es al azar, va
-- dentro de lo autenticado del cifrado (si se lo cambia, no abre) y la base cuida tres cosas:
--   1) Dos filas de una misma tabla no pueden tener el mismo número de fila (índice único): copiar un sobre a
--      otra fila choca.
--   2) Al modificar una fila, el sobre nuevo tiene que tener el MISMO número de fila que el que tenía: así no se
--      pueden intercambiar los sobres de dos filas.
--   3) No se puede escribir un sobre v1 (ni al crear ni al modificar). Los v1 que ya están se siguen leyendo, pero
--      quedan quietos en su fila; y cada vez que la API modifica una de esas filas, el sobre pasa a v2 solo.
--      No hace falta (ni se puede) un re-cifrado de todo de una: la base y el servidor no tienen las claves de los
--      comercios (las abre el PIN del jefe), y es a propósito.
--
-- Por qué un número al azar y no el "id" de la fila: el sobre se cierra ANTES de insertar (y el id lo pone la base
-- al insertar). El número viaja dentro del sobre, así que no hace falta una columna nueva ni cambiar las funciones
-- de la base que ya guardan sobres.
--
-- No borra ni cambia ningún dato. No hay variables nuevas.

-- ---------------------------------------------------------------- las reglas 2) y 3)

/** Antes de guardar una fila con sobre. TG_ARGV[0]: la columna del sobre ("sobre", o "receptor" en facturas).
    En facturas, una nota de crédito lleva el MISMO comprador que la factura que anula (lo copia la base, en
    privado.factura_nueva): por eso ahí se acepta repetir el sobre (y uno v1, si la factura es de antes). */
create or replace function privado.sobre_atado()
returns trigger
language plpgsql set search_path = ''
as $$
declare
  v_nuevo text := to_jsonb(new) ->> tg_argv[0];
  v_viejo text;
begin
  if tg_op = 'UPDATE' then
    v_viejo := to_jsonb(old) ->> tg_argv[0];
    if v_nuevo is not distinct from v_viejo then
      return new;  -- no tocó el sobre (por ejemplo, cambió el stock o "revisar")
    end if;
  end if;
  if v_nuevo is null then
    return new;  -- (facturas.receptor puede estar vacío)
  end if;
  if tg_table_name = 'facturas' and tg_op = 'INSERT' and to_jsonb(new) ->> 'asociada_id' is not null then
    if v_nuevo is distinct from (select f.receptor from public.facturas f
                                  where f.id = (to_jsonb(new) ->> 'asociada_id')::bigint) then
      raise exception 'SOBRE_SIN_FILA' using detail = 'facturas: el comprador de una nota de crédito es el de su factura';
    end if;
    return new;
  end if;
  if v_nuevo ~ '^v1:' then  -- (lo que no es ni v1 ni v2, como un dato a la vista, lo frena el "check" de la columna)
    raise exception 'SOBRE_SIN_FILA' using detail = tg_table_name,
      hint = 'Los sobres nuevos van atados a su fila (v2): ver la migración 20261205000000.';
  end if;
  if tg_op = 'UPDATE' and v_viejo ~ '^v2:' and split_part(v_nuevo, ':', 2) <> split_part(v_viejo, ':', 2) then
    raise exception 'SOBRE_DE_OTRA_FILA' using detail = tg_table_name;
  end if;
  return new;
end;
$$;
revoke all on function privado.sobre_atado() from public;

-- ---------------------------------------------------------------- cada tabla con sobre

do $$
declare
  v_tabla text;
begin
  foreach v_tabla in array array[
    'productos', 'ventas', 'ventas_detalle', 'cajas', 'relevos', 'ajustes_caja', 'proveedores', 'compras',
    'compras_detalle', 'gastos', 'retiros', 'promos', 'planes', 'socios', 'cuotas', 'asistencias', 'cobros_mp',
    'facturas_items', 'devoluciones', 'devoluciones_items'
  ] loop
    -- El formato: el de antes (v1) o el nuevo, con el número de fila (v2)
    execute (select string_agg(format('alter table public.%I drop constraint %I', v_tabla, c.conname), '; ')
               from pg_constraint c
              where c.conrelid = format('public.%I', v_tabla)::regclass and c.contype = 'c'
                and pg_get_constraintdef(c.oid) like '%sobre ~%v1:%');
    execute format($f$alter table public.%I add constraint %I check (
      sobre ~ '^v1:[A-Za-z0-9_-]{40,}$' or sobre ~ '^v2:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}:[A-Za-z0-9_-]{40,}$')$f$,
      v_tabla, v_tabla || '_sobre_cifrado');
    -- 1) un número de fila, una fila
    execute format($f$create unique index if not exists %I on public.%I (split_part(sobre, ':', 2)) where sobre like 'v2:%%'$f$,
      v_tabla || '_sobre_una_fila', v_tabla);
    -- 2) y 3)
    execute format('drop trigger if exists sobre_atado on public.%I', v_tabla);
    execute format('create trigger sobre_atado before insert or update on public.%I for each row execute function privado.sobre_atado(%L)',
      v_tabla, 'sobre');
  end loop;
end;
$$;

-- El comprador de una factura (facturas.receptor): lo mismo, en su columna
alter table public.facturas drop constraint if exists facturas_receptor_check;
alter table public.facturas add constraint facturas_receptor_check check (
  receptor is null or receptor ~ '^v1:[A-Za-z0-9_-]{40,}$'
  or receptor ~ '^v2:[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}:[A-Za-z0-9_-]{40,}$');
create unique index if not exists facturas_receptor_una_fila on public.facturas (split_part(receptor, ':', 2))
  where receptor like 'v2:%' and asociada_id is null;  -- (las notas de crédito repiten el de su factura: ver arriba)
drop trigger if exists sobre_atado on public.facturas;
create trigger sobre_atado before insert or update on public.facturas
  for each row execute function privado.sobre_atado('receptor');
