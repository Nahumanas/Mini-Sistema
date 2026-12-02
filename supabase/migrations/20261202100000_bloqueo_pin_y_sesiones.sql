-- =============================================================================
-- Mantenete · Bloqueo del PIN en la base y sesiones que se cortan al instante
-- (auditoría de seguridad, prioridad 2: grave 4 y leve 13)
-- =============================================================================
--
-- 1) La traba por PIN mal puesto vivía en la memoria de la API, y varios intentos a la vez la pisaban:
--    mandando 50 PIN equivocados juntos, el bloqueo nunca llegaba (condición de carrera). Además se borraba
--    con cada reinicio de Render. Ahora vive acá, en privado.intentos_pin, y cada intento se ANOTA ANTES de
--    comprobar el PIN, trabando la fila (for update): aunque lleguen 50 a la vez, pasan de a uno, y del
--    sexto en adelante ya encuentran la traba puesta.
--    Cuánto se traba (lo eligió Nahuel, 2026-12-02): cada 5 fallos seguidos, 5 minutos; la segunda vez,
--    15; de la tercera en adelante, 30. Al poner bien el PIN vuelve todo a cero. Si pasa un día sin trabarse,
--    también.
--    Sirve para el PIN de jefe, el código de empleados de cada comercio y el código de recuperación.
--
-- 2) La "llave de sesión" (X-Llave) duraba 12 horas aunque el jefe cambiara el PIN, cambiara el código de
--    empleados o diera de baja a un empleado. Ahora cada llave lleva un número de versión y la API lo compara
--    con el de acá; si no coincide, pide el PIN o el código otra vez. El número sube solo:
--      - cifrado_duenos.version_llave: al cambiar el PIN de jefe o la frase (llaves de jefe);
--      - claves_comercio.version_empleados: al cambiar el código de empleados de ese comercio (todos sus empleados);
--      - empleados.version_llave: al dar de baja (o reactivar) a ese empleado o cambiarle el nombre.
--    (Los permisos por empleado no hace falta: la API los lee de la base en cada pedido.)
--
-- No borra ni cambia ningún dato. No hay variables nuevas. Las llaves que ya estaban abiertas no traen
-- versión: después del despliegue, cada uno pone su PIN o su código una vez más.

-- ---------------------------------------------------------------- 1) intentos de PIN
create table if not exists privado.intentos_pin (
  clave         text primary key,                 -- de quién y de qué: "<usuario>", "<usuario>|frase", "<usuario>|empleados=<comercio>"
  fallos        integer not null default 0,       -- intentos anotados desde la última traba
  bloqueos      integer not null default 0,       -- cuántas veces se trabó seguido (5, 15, 30 minutos)
  trabado_hasta timestamptz,
  actualizado   timestamptz not null default now()
);
revoke all on privado.intentos_pin from public, anon, authenticated;

/** Anota un intento ANTES de comprobarlo. Devuelve 0 si se puede probar, o cuántos segundos falta para que
    se destrabe (y entonces no se anota nada). El quinto intento se deja probar, pero ya deja puesta la traba:
    si era el correcto, privado.intento_pin_correcto la saca. */
create or replace function privado.intento_pin_anotar(p_clave text)
returns integer
language plpgsql security definer set search_path = ''
as $$
declare
  v privado.intentos_pin;
begin
  if p_clave is null or length(p_clave) > 200 then
    raise exception 'Clave de intento inválida';
  end if;
  insert into privado.intentos_pin (clave) values (p_clave) on conflict (clave) do nothing;
  select * into v from privado.intentos_pin where clave = p_clave for update;  -- de a uno, aunque lleguen juntos
  if v.trabado_hasta > now() then
    return ceil(extract(epoch from v.trabado_hasta - now()))::integer;
  end if;
  if v.trabado_hasta < now() - interval '1 day' then
    v.bloqueos := 0;  -- hace un día que no se traba: vuelve a empezar por 5 minutos
  end if;
  v.fallos := v.fallos + 1;
  if v.fallos >= 5 then
    v.bloqueos := v.bloqueos + 1;
    v.fallos := 0;
    v.trabado_hasta := now() + case v.bloqueos when 1 then interval '5 minutes' when 2 then interval '15 minutes'
                                               else interval '30 minutes' end;
  end if;
  update privado.intentos_pin
     set fallos = v.fallos, bloqueos = v.bloqueos, trabado_hasta = v.trabado_hasta, actualizado = now()
   where clave = p_clave;
  return 0;
end;
$$;

/** PIN (o código) correcto: vuelve todo a cero. */
create or replace function privado.intento_pin_correcto(p_clave text)
returns void
language sql security definer set search_path = ''
as $$
  delete from privado.intentos_pin where clave = p_clave;
$$;

revoke all on function privado.intento_pin_anotar(text), privado.intento_pin_correcto(text) from public, anon, authenticated;
grant execute on function privado.intento_pin_anotar(text), privado.intento_pin_correcto(text) to mantenete_api_backend;

-- ---------------------------------------------------------------- 2) versión de las llaves
alter table public.cifrado_duenos add column if not exists version_llave integer not null default 1;
alter table public.claves_comercio add column if not exists version_empleados integer not null default 1;
alter table public.empleados add column if not exists version_llave integer not null default 1;

-- Las suben SOLO los disparadores de abajo: si alguien manda otro número en un UPDATE, el disparador lo pisa
-- con el de antes (o el de antes + 1). Así ni la API por error puede "revivir" una llave vieja.
create or replace function privado.subir_version_llave()
returns trigger
language plpgsql set search_path = ''
as $$
begin
  if tg_table_name = 'cifrado_duenos' then
    if new.clave_pin is distinct from old.clave_pin or new.clave_frase is distinct from old.clave_frase then
      new.version_llave := old.version_llave + 1;
    else
      new.version_llave := old.version_llave;
    end if;
  elsif tg_table_name = 'claves_comercio' then
    if new.clave_empleado is distinct from old.clave_empleado then
      new.version_empleados := old.version_empleados + 1;
    else
      new.version_empleados := old.version_empleados;
    end if;
  elsif tg_table_name = 'empleados' then
    if new.activo is distinct from old.activo or new.nombre is distinct from old.nombre
       or new.comercio_id is distinct from old.comercio_id then
      new.version_llave := old.version_llave + 1;
    else
      new.version_llave := old.version_llave;
    end if;
  end if;
  return new;
end;
$$;
revoke all on function privado.subir_version_llave() from public;

drop trigger if exists subir_version_llave on public.cifrado_duenos;
create trigger subir_version_llave before update on public.cifrado_duenos
  for each row execute function privado.subir_version_llave();
drop trigger if exists subir_version_llave on public.claves_comercio;
create trigger subir_version_llave before update on public.claves_comercio
  for each row execute function privado.subir_version_llave();
drop trigger if exists subir_version_llave on public.empleados;
create trigger subir_version_llave before update on public.empleados
  for each row execute function privado.subir_version_llave();
