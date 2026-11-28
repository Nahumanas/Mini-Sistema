-- Devolución de una venta: el cliente trae algo y se le devuelve la plata.
--
-- Hasta ahora había dos cosas sueltas: anular la venta entera (Cajas anteriores) o la nota de crédito parcial
-- (Facturas, que es solo el papel para ARCA). Una devolución hace todo junto, en una sola transacción:
--   - lo devuelto vuelve al stock, o se descarta (roto o vencido) y queda anotado como retiro;
--   - la plata sale de la caja abierta de HOY (se cuenta el día de la devolución: la venta de ayer y las cajas
--     cerradas no se tocan), con el medio que elija el jefe;
--   - si la venta tenía factura autorizada, sale sola la nota de crédito por lo devuelto.
--
-- El registro no se cambia ni se borra: quién, cuándo, de qué venta, cuánto, con qué medio y por qué. El monto y
-- el motivo van cifrados en el sobre (como en ajustes_caja); lo demás, a la vista. Se escribe SOLO con
-- privado.devolucion_nueva (como las facturas): ni el navegador ni la API pueden insertar a mano, y nadie puede
-- cambiar una fila (ni el dueño de la base: lo frena un disparador). Se borra solo con el cliente entero.
--
-- Sin cruces: la función traba la venta (for update). Dos devoluciones de la misma venta, o una devolución y una
-- anulación, van de a una; la segunda ve lo que hizo la primera y la base controla que, por renglón, lo devuelto
-- nunca pase lo vendido.
--
-- Además:
--   - relevos.ultima_devolucion_id: hasta qué devolución entra en cada turno (como ultima_venta_id).
--   - El historial de cambios no anota el stock que mueve una devolución (ya queda en devoluciones_items).
--   - Borrar un cliente borra también sus devoluciones (antes que sus ventas).
--
-- No borra ni cambia ningún dato.

-- ---------------------------------------------------------------- 1) las tablas
create table public.devoluciones (
  id               bigint generated always as identity primary key,
  comercio_id      bigint not null references public.comercios (id) on delete cascade,
  venta_id         bigint not null,
  caja_id          bigint not null,                    -- la caja abierta de cuando se devolvió (de ahí salió la plata)
  fecha            timestamptz not null default now(),
  medio_pago       text not null check (medio_pago in ('efectivo', 'debito', 'credito', 'transferencia', 'mercadopago')),
  hecha_por        text not null check (length(trim(hecha_por)) between 1 and 100),
  nota_credito_id  bigint,                             -- la nota de crédito que salió con la devolución (si había factura)
  sobre            text not null check (sobre ~ '^v1:[A-Za-z0-9_-]{40,}$'),  -- monto y motivo, cifrados
  unique (comercio_id, id),
  -- Sin "on delete cascade": una venta con devoluciones no se puede borrar
  foreign key (comercio_id, venta_id) references public.ventas (comercio_id, id),
  foreign key (comercio_id, caja_id) references public.cajas (comercio_id, id),
  foreign key (comercio_id, nota_credito_id) references public.facturas (comercio_id, id)
);
create index on public.devoluciones (venta_id);
create index on public.devoluciones (caja_id);
create index on public.devoluciones (comercio_id, fecha);

create table public.devoluciones_items (
  id             bigint generated always as identity primary key,
  comercio_id    bigint not null,
  devolucion_id  bigint not null,
  detalle_id     bigint not null references public.ventas_detalle (id),  -- el renglón de la venta que se devuelve
  producto_id    bigint not null,
  cantidad       numeric(14,3) not null check (cantidad > 0),
  -- stock: vuelve a la venta. roto / vencido: se descarta (queda un retiro "tirado" o "vencido")
  destino        text not null check (destino in ('stock', 'roto', 'vencido')),
  sobre          text not null check (sobre ~ '^v1:[A-Za-z0-9_-]{40,}$'),  -- nombre, categoría, precio y costo, cifrados
  foreign key (comercio_id, devolucion_id) references public.devoluciones (comercio_id, id) on delete cascade,
  foreign key (comercio_id, producto_id) references public.productos (comercio_id, id)
);
create index on public.devoluciones_items (devolucion_id);
create index on public.devoluciones_items (detalle_id);

-- ---------------------------------------------------------------- 2) reglas: se leen, no se escriben a mano
revoke all on public.devoluciones, public.devoluciones_items from anon, authenticated;
grant select on public.devoluciones, public.devoluciones_items to authenticated;  -- escribir: solo con privado.devolucion_nueva

alter table public.devoluciones enable row level security;
create policy "solo mis comercios" on public.devoluciones for select to authenticated
  using (comercio_id in (select privado.mis_comercios()));

alter table public.devoluciones_items enable row level security;
create policy "solo mis comercios" on public.devoluciones_items for select to authenticated
  using (comercio_id in (select privado.mis_comercios()));

-- Cuenta suspendida = solo lectura, como en todas las tablas (ver 20261106000000_super_admin.sql)
create trigger frenar_si_suspendido before insert or update or delete on public.devoluciones
  for each statement execute function privado.frenar_si_suspendido();
create trigger frenar_si_suspendido before insert or update or delete on public.devoluciones_items
  for each statement execute function privado.frenar_si_suspendido();

-- Una devolución no se corrige: ni siquiera el dueño de la base puede cambiar una fila (sí borrarla con su cliente)
create or replace function privado.devolucion_no_se_cambia()
returns trigger
language plpgsql
set search_path = ''
as $$
begin
  raise exception 'Una devolución no se modifica.';
end;
$$;
revoke all on function privado.devolucion_no_se_cambia() from public;
create trigger devolucion_no_se_cambia before update on public.devoluciones
  for each row execute function privado.devolucion_no_se_cambia();
create trigger devolucion_no_se_cambia before update on public.devoluciones_items
  for each row execute function privado.devolucion_no_se_cambia();

-- ---------------------------------------------------------------- 3) lo que escribe la API
-- p_devolucion: {comercio_id, venta_id, caja_id, medio_pago, hecha_por, nota_credito_id, sobre}
-- p_items: [{detalle_id, cantidad, destino, sobre}]
-- La API ya hizo las cuentas (los montos están cifrados: la base no los ve). La base controla lo que sí ve:
-- que todo sea del mismo comercio del usuario, que la venta no esté anulada, que la caja esté abierta y que no se
-- devuelva más de lo vendido.
create or replace function privado.devolucion_nueva(p_devolucion jsonb, p_items jsonb)
returns setof public.devoluciones
language plpgsql security definer set search_path = ''
as $$
declare
  v_comercio bigint := (p_devolucion ->> 'comercio_id')::bigint;
  v_nota     bigint := (p_devolucion ->> 'nota_credito_id')::bigint;
  v_venta    public.ventas;
  v_caja     public.cajas;
  v_detalle  public.ventas_detalle;
  v_item     jsonb;
  v_id       bigint;
begin
  if v_comercio is null or v_comercio not in (select privado.mis_comercios()) then
    raise exception 'NO_ES_TUYO' using errcode = '42501';
  end if;
  -- Trabada: otra devolución (o una anulación) de esta venta espera a que esta termine, y después la ve
  select * into v_venta from public.ventas v
   where v.id = (p_devolucion ->> 'venta_id')::bigint and v.comercio_id = v_comercio for update;
  if not found then
    raise exception 'SIN_VENTA' using errcode = 'P0002';
  end if;
  if v_venta.anulada is not null then
    raise exception 'VENTA_ANULADA' using errcode = '23514';
  end if;
  select * into v_caja from public.cajas c where c.id = (p_devolucion ->> 'caja_id')::bigint and c.comercio_id = v_comercio;
  if not found or v_caja.cerrada is not null then
    raise exception 'CAJA_CERRADA' using errcode = '23514';
  end if;
  if jsonb_typeof(p_items) is distinct from 'array' or jsonb_array_length(p_items) = 0 then
    raise exception 'SIN_ITEMS' using errcode = '23514';
  end if;
  if v_nota is not null and not exists (select from public.facturas f where f.id = v_nota and f.comercio_id = v_comercio
                                         and f.venta_id = v_venta.id and f.tipo = 'nota_credito_c') then
    raise exception 'NC_DE_OTRA_VENTA' using errcode = '23514';
  end if;

  insert into public.devoluciones (comercio_id, venta_id, caja_id, medio_pago, hecha_por, nota_credito_id, sobre)
  values (v_comercio, v_venta.id, v_caja.id, p_devolucion ->> 'medio_pago', trim(p_devolucion ->> 'hecha_por'), v_nota,
          p_devolucion ->> 'sobre')
  returning id into v_id;

  for v_item in select * from jsonb_array_elements(p_items) loop
    select * into v_detalle from public.ventas_detalle d
     where d.id = (v_item ->> 'detalle_id')::bigint and d.venta_id = v_venta.id;
    -- Solo productos (una cuota del gimnasio no tiene producto: se anula desde Cajas anteriores)
    if not found or v_detalle.producto_id is null then
      raise exception 'RENGLON_INVALIDO' using errcode = '23514';
    end if;
    insert into public.devoluciones_items (comercio_id, devolucion_id, detalle_id, producto_id, cantidad, destino, sobre)
    values (v_comercio, v_id, v_detalle.id, v_detalle.producto_id, (v_item ->> 'cantidad')::numeric, v_item ->> 'destino',
            v_item ->> 'sobre');
  end loop;

  -- Por renglón, lo devuelto (con esta y las de antes) no pasa lo vendido
  if exists (select from public.devoluciones_items i
               join public.devoluciones dv on dv.id = i.devolucion_id
               join public.ventas_detalle d on d.id = i.detalle_id
              where dv.venta_id = v_venta.id
              group by d.id, d.cantidad
             having sum(i.cantidad) > d.cantidad) then
    raise exception 'DEVOLUCION_DE_MAS' using errcode = '23514';
  end if;

  return query select * from public.devoluciones where id = v_id;
end;
$$;
revoke all on function privado.devolucion_nueva(jsonb, jsonb) from public;
grant execute on function privado.devolucion_nueva(jsonb, jsonb) to authenticated;

-- ---------------------------------------------------------------- 4) el relevo sabe hasta qué devolución es su turno
alter table public.relevos add column ultima_devolucion_id bigint;

-- ---------------------------------------------------------------- 5) historial: el stock de una devolución no se anota
-- Igual que antes, sumando 'devolucion' a lo que ya tiene su propio registro (acá, devoluciones_items).
create or replace function privado.anotar_cambio()
returns trigger
language plpgsql security definer set search_path = ''
as $$
declare
  ignorar   text[] := tg_argv;
  antes     jsonb := case when tg_op in ('UPDATE', 'DELETE') then to_jsonb(old) end;
  despues   jsonb := case when tg_op in ('INSERT', 'UPDATE') then to_jsonb(new) end;
  comercio  bigint := coalesce((despues ->> 'comercio_id')::bigint, (antes ->> 'comercio_id')::bigint);
  motivo    text := nullif(current_setting('mantenete.motivo', true), '');
  claims    text := nullif(current_setting('request.jwt.claims', true), '');
begin
  if tg_op = 'UPDATE' then
    -- Nada que valga la pena anotar (por ejemplo, solo se movieron las clases de un socio)
    if (antes - ignorar) = (despues - ignorar) then
      return null;
    end if;
    -- El stock que movió una venta, compra, retiro, anulación o devolución ya tiene su registro en otra tabla
    if tg_table_name = 'productos' and motivo in ('venta', 'compra', 'retiro', 'anulacion', 'devolucion')
       and (antes - ignorar - 'stock') = (despues - ignorar - 'stock') then
      return null;
    end if;
  end if;
  -- Si se está borrando el comercio entero, sus filas se van sin anotar (y su historial también se borra)
  if tg_op = 'DELETE' and not exists (select from public.comercios c where c.id = comercio) then
    return null;
  end if;
  insert into public.auditoria_cambios
    (comercio_id, tabla_afectada, registro_id, accion, datos_anteriores, datos_nuevos, realizado_por, rol, motivo)
  values (
    comercio, tg_table_name, coalesce((despues ->> 'id')::bigint, (antes ->> 'id')::bigint), tg_op, antes, despues,
    coalesce(claims::jsonb ->> 'email', 'base:' || session_user),
    nullif(current_setting('mantenete.quien', true), ''),
    motivo
  );
  return null;
end;
$$;
revoke all on function privado.anotar_cambio() from public;

-- ---------------------------------------------------------------- 6) borrar un cliente: primero sus devoluciones
-- La misma función de 20261107000000_borrar_cliente.sql, con una línea más: las devoluciones apuntan a las ventas
-- (y a su detalle) sin cascada, así que se borran antes.
create or replace function privado.admin_borrar_cliente(p_dueno_id bigint, p_confirmar_email text)
returns text
language plpgsql security definer set search_path = ''
as $$
declare
  v_usuario    uuid;
  v_email      text;
  v_ingreso    timestamptz;
  v_suspendido boolean;
  v_sin_usar   boolean;
  v_comercios  bigint[];
begin
  perform privado.solo_admin();
  select d.usuario_id, d.email, u.last_sign_in_at, coalesce(c.suspendido, false)
    into v_usuario, v_email, v_ingreso, v_suspendido
  from public.duenos d
  join auth.users u on u.id = d.usuario_id
  left join privado.clientes c on c.dueno_id = d.id
  where d.id = p_dueno_id;
  if v_usuario is null then
    raise exception 'SIN_FICHA' using errcode = 'P0002';
  end if;
  if exists (select 1 from privado.administradores a where a.usuario_id = v_usuario) then
    raise exception 'ES_ADMIN' using errcode = 'P0001';
  end if;
  v_sin_usar := v_ingreso is null and not exists (select 1 from public.comercios k where k.dueno_id = p_dueno_id);
  if not v_sin_usar then
    if not v_suspendido then
      raise exception 'NO_SUSPENDIDO' using errcode = 'P0001';
    end if;
    if lower(trim(coalesce(p_confirmar_email, ''))) <> lower(v_email) then
      raise exception 'CONFIRMAR_MAIL' using errcode = 'P0001';
    end if;
  end if;
  -- Algunas tablas no se borran en cascada a propósito (por ejemplo, un producto con ventas no se puede
  -- borrar suelto). Acá sí se borra todo, así que primero van las filas que apuntan a otras, en orden.
  v_comercios := array(select k.id from public.comercios k where k.dueno_id = p_dueno_id);
  delete from public.asistencias where comercio_id = any (v_comercios);
  delete from public.cuotas where comercio_id = any (v_comercios);
  delete from public.ajustes_caja where comercio_id = any (v_comercios);
  delete from public.devoluciones where comercio_id = any (v_comercios);  -- y en cascada sus renglones
  delete from public.ventas_detalle where comercio_id = any (v_comercios);
  delete from public.compras_detalle where comercio_id = any (v_comercios);
  delete from public.ventas where comercio_id = any (v_comercios);
  delete from public.compras where comercio_id = any (v_comercios);
  delete from public.socios where comercio_id = any (v_comercios);
  delete from public.comercios where id = any (v_comercios);  -- y en cascada el resto de cada comercio
  delete from auth.users where id = v_usuario;                 -- y en cascada su ficha y su plan
  return v_email;
end;
$$;

revoke all on function privado.admin_borrar_cliente(bigint, text) from public;
grant execute on function privado.admin_borrar_cliente(bigint, text) to authenticated;
