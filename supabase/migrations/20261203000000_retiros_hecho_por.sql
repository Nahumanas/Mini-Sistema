-- =============================================================================
-- Mantenete · Quién tiró, regaló o retiró mercadería (auditoría de seguridad, prioridad 3: leve 16)
-- =============================================================================
--
-- Lo que se tira, se regala o vence baja el stock y queda en public.retiros, pero no decía QUIÉN lo hizo
-- (y el historial de cambios saltea esos movimientos porque "ya están en retiros"). Un empleado podía
-- esconder faltantes de mercadería sin que quedara su nombre.
--
-- Ahora cada retiro anota quién lo hizo. Lo pone la BASE con un disparador, a partir de mantenete.quien
-- (que la API arma en cada pedido con la llave ya comprobada: "jefe" o "empleado:12"), nunca de un dato
-- que mande el navegador. Además se guarda el nombre del empleado de ese momento, así se lee aunque después
-- lo den de baja o le cambien el nombre.
--   hecho_por        "jefe", "empleado:12", o "base:<usuario>" si alguien lo cargó directo en la base
--   hecho_por_nombre "Jefe", el nombre del empleado, o null si no se sabe
-- Al insertar se pisa lo que venga; al modificar se deja lo de antes (no se puede cambiar después).
-- Los retiros de antes de este cambio quedan sin dato (null).
--
-- No borra ni cambia ningún dato. No hay variables nuevas.

alter table public.retiros add column if not exists hecho_por text;
alter table public.retiros add column if not exists hecho_por_nombre text;

create or replace function privado.retiro_hecho_por()
returns trigger
language plpgsql set search_path = ''
as $$
declare
  v_quien text := nullif(current_setting('mantenete.quien', true), '');
  v_empleado bigint;
begin
  if tg_op = 'UPDATE' then
    new.hecho_por := old.hecho_por;
    new.hecho_por_nombre := old.hecho_por_nombre;
    return new;
  end if;
  new.hecho_por := coalesce(v_quien, 'base:' || session_user);
  new.hecho_por_nombre := null;
  if v_quien = 'jefe' then
    new.hecho_por_nombre := 'Jefe';
  elsif v_quien ~ '^empleado:[0-9]{1,18}$' then
    v_empleado := substring(v_quien from 10)::bigint;
    select e.nombre into new.hecho_por_nombre
      from public.empleados e where e.id = v_empleado and e.comercio_id = new.comercio_id;
  end if;
  return new;
end;
$$;
revoke all on function privado.retiro_hecho_por() from public;

drop trigger if exists retiro_hecho_por on public.retiros;
create trigger retiro_hecho_por before insert or update on public.retiros
  for each row execute function privado.retiro_hecho_por();
