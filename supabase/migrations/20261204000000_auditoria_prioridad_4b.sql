-- =============================================================================
-- Mantenete · Auditoría de seguridad, prioridad 4B
-- =============================================================================
--
-- 1) Un CUIT es de UN cliente, para siempre (hallazgo medio 8).
--    Antes, admin_ambiente solo miraba si OTRO cliente tenía ese CUIT en producción AHORA. Dos huecos:
--    - El primero que llegaba se lo quedaba: un tramposo que cargaba el CUIT ajeno y pasaba a producción antes
--      que el dueño real, lo dejaba afuera.
--    - Si el dueño real se daba de baja (o lo volvías a prueba), su CUIT quedaba libre para cualquiera.
--    Ahora privado.cuits_de_clientes anota de quién es cada CUIT y sobrevive al borrado del cliente (queda
--    "de un cliente borrado"). Al pasar a producción:
--    - CUIT asignado a este cliente: sigue.
--    - Asignado a otro, o a uno borrado: CUIT_DE_OTRO_CLIENTE.
--    - Sin asignar y nadie más lo cargó: se le asigna a este cliente.
--    - Sin asignar y OTRO cliente también lo cargó (aunque sea en prueba): CUIT_EN_DISPUTA para los dos, hasta
--      que el administrador mire en ARCA de quién es y lo asigne (privado.admin_asignar_cuit).
--    Un mismo cliente sigue pudiendo usar su CUIT en varios comercios (sucursales): por eso NO es un
--    "unique (cuit)" en datos_fiscales.
--
-- 2) Enlace de Telegram de un solo uso (hallazgos leves 17 y 18).
--    Antes el código salía de la cuenta y de la hora (servía hasta 20 minutos, todas las veces que se quisiera)
--    y la API "espiaba" los últimos 100 mensajes del bot: con 100 mensajes basura adelante, el del jefe no se veía.
--    Ahora:
--    - privado.telegram_enlaces: el código es al azar, se guarda solo su huella (sha256), vence a los 5 minutos
--      y se borra al usarse o al pedir otro.
--    - privado.telegram_cola: hasta qué mensaje del bot ya se leyó (offset), para leer la cola entera en orden.
--    - privado.telegram_inicios: los "/start <código>" que llegaron con un código vigente.
--    Si dos chats distintos mandaron el mismo código, no se conecta ninguno (VARIOS).
--
-- 3) Borrar un cliente con facturas de producción (con CAE) pide confirmar que ya tiene sus facturas, y antes
--    de borrar se guarda un registro mínimo de cada una (privado.facturas_archivadas): número, CAE, fecha, total.
--
-- 4) El mail de cada dueño es único (sin importar mayúsculas). Se revisó en producción antes: no hay repetidos.
--
-- No borra ni cambia ningún dato. No hay variables nuevas.

-- ---------------------------------------------------------------- 1) un CUIT, un cliente

create table if not exists privado.cuits_de_clientes (
  cuit        text primary key check (cuit ~ '^[0-9]{11}$'),
  dueno_id    bigint references public.duenos (id) on delete set null,  -- null: el cliente se borró
  cliente     text not null default '',                                  -- su mail cuando se asignó (para leerlo después)
  asignado    timestamptz not null default now(),
  asignado_por text not null default ''                                  -- "automático" o el mail del administrador
);
revoke all on privado.cuits_de_clientes from public, anon, authenticated;

-- Los CUIT que ya están en producción quedan asignados a su cliente (hoy no hay ninguno, pero por las dudas).
-- Si un CUIT estuviera en producción en dos clientes, no se asigna: queda en disputa hasta que el admin decida.
insert into privado.cuits_de_clientes (cuit, dueno_id, cliente, asignado_por)
select d.cuit, min(k.dueno_id), coalesce(min(du.email), ''), 'automático (ya estaba en producción)'
  from public.datos_fiscales d
  join public.comercios k on k.id = d.comercio_id
  join public.duenos du on du.id = k.dueno_id
 where d.ambiente = 'produccion'
 group by d.cuit
having count(distinct k.dueno_id) = 1
on conflict (cuit) do nothing;

create or replace function privado.admin_ambiente(p_comercio bigint, p_ambiente text, p_cuit text, p_pv integer,
                                                  p_hecho_por text)
returns setof public.datos_fiscales
language plpgsql security definer set search_path = ''
as $$
declare
  v_datos public.datos_fiscales;
  v_por_salir bigint;
  v_dueno bigint;
  v_asignado privado.cuits_de_clientes;
  v_otros text;
begin
  perform privado.solo_admin();
  if p_ambiente is null or p_ambiente not in ('homologacion', 'produccion') then
    raise exception 'AMBIENTE_INVALIDO';
  end if;
  -- Trabados para escribir: las facturas que se están creando terminan primero (y se cuentan abajo)
  select * into v_datos from public.datos_fiscales d where d.comercio_id = p_comercio for update;
  if not found then
    raise exception 'SIN_DATOS';
  end if;
  if v_datos.ambiente = p_ambiente then
    return query select * from public.datos_fiscales where comercio_id = p_comercio;
    return;
  end if;
  if p_ambiente = 'produccion' then
    if not coalesce((select c.facturacion and not c.suspendido from public.comercios k
                     join privado.clientes c on c.dueno_id = k.dueno_id where k.id = p_comercio), false) then
      raise exception 'SIN_FACTURACION';
    end if;
    if v_datos.cuit is distinct from p_cuit or v_datos.punto_venta is distinct from p_pv then
      raise exception 'DATOS_CAMBIARON';
    end if;
    select k.dueno_id into v_dueno from public.comercios k where k.id = p_comercio;
    -- De a uno por CUIT: el segundo espera y ve lo que hizo el primero.
    perform pg_advisory_xact_lock(hashtextextended('facturacion-cuit:' || v_datos.cuit, 0));
    select * into v_asignado from privado.cuits_de_clientes a where a.cuit = v_datos.cuit;
    if found then
      if v_asignado.dueno_id is distinct from v_dueno then
        raise exception 'CUIT_DE_OTRO_CLIENTE' using detail = case
          when v_asignado.dueno_id is null then 'un cliente que se dio de baja (' || v_asignado.cliente || ')'
          else coalesce((select string_agg(k.nombre, ', ' order by k.id) from public.comercios k
                          where k.dueno_id = v_asignado.dueno_id), v_asignado.cliente) end;
      end if;
    else
      -- Nadie lo tiene asignado. Si otro cliente también lo cargó (en cualquier ambiente), no decide quién llegó
      -- primero: lo decide el administrador mirando en ARCA.
      select string_agg(distinct k.nombre, ', ') into v_otros
        from public.datos_fiscales d
        join public.comercios k on k.id = d.comercio_id
       where d.cuit = v_datos.cuit and k.dueno_id <> v_dueno;
      if v_otros is not null then
        raise exception 'CUIT_EN_DISPUTA' using detail = v_otros;
      end if;
      insert into privado.cuits_de_clientes (cuit, dueno_id, cliente, asignado_por)
      values (v_datos.cuit, v_dueno, coalesce((select du.email from public.duenos du where du.id = v_dueno), ''), 'automático');
    end if;
  end if;
  v_por_salir := privado.facturas_por_salir(p_comercio);
  if v_por_salir > 0 then
    raise exception 'HAY_POR_SALIR' using detail = v_por_salir::text;
  end if;
  update public.datos_fiscales set ambiente = p_ambiente, actualizado = now() where comercio_id = p_comercio;
  insert into privado.facturacion_ambientes (comercio_id, ambiente, cuit, punto_venta, hecho_por)
  values (p_comercio, p_ambiente, v_datos.cuit, v_datos.punto_venta, coalesce(p_hecho_por, ''));
  return query select * from public.datos_fiscales where comercio_id = p_comercio;
end;
$$;
revoke all on function privado.admin_ambiente(bigint, text, text, integer, text) from public;
grant execute on function privado.admin_ambiente(bigint, text, text, integer, text) to mantenete_api_backend;

/** El administrador asigna un CUIT a un cliente (después de mirar en ARCA de quién es), o lo libera (p_dueno null).
    Liberarlo no saca de producción a nadie: solo deja que el próximo paso a producción vuelva a decidir. */
create or replace function privado.admin_asignar_cuit(p_cuit text, p_dueno_id bigint, p_hecho_por text)
returns void
language plpgsql security definer set search_path = ''
as $$
begin
  perform privado.solo_admin();
  if p_cuit is null or p_cuit !~ '^[0-9]{11}$' then
    raise exception 'CUIT_INVALIDO';
  end if;
  perform pg_advisory_xact_lock(hashtextextended('facturacion-cuit:' || p_cuit, 0));
  if p_dueno_id is null then
    delete from privado.cuits_de_clientes where cuit = p_cuit;
    return;
  end if;
  if not exists (select 1 from public.duenos d where d.id = p_dueno_id) then
    raise exception 'SIN_FICHA' using errcode = 'P0002';
  end if;
  insert into privado.cuits_de_clientes (cuit, dueno_id, cliente, asignado_por)
  values (p_cuit, p_dueno_id, coalesce((select d.email from public.duenos d where d.id = p_dueno_id), ''), coalesce(p_hecho_por, ''))
  on conflict (cuit) do update
    set dueno_id = excluded.dueno_id, cliente = excluded.cliente, asignado = now(), asignado_por = excluded.asignado_por;
end;
$$;
revoke all on function privado.admin_asignar_cuit(text, bigint, text) from public, anon, authenticated;
grant execute on function privado.admin_asignar_cuit(text, bigint, text) to mantenete_api_backend;

-- ---------------------------------------------------------------- 2) Telegram

create table if not exists privado.telegram_enlaces (
  dueno_id  bigint primary key references public.duenos (id) on delete cascade,  -- uno por jefe: pedir otro pisa el anterior
  huella    text not null unique,                                                  -- sha256 del código (el código no se guarda)
  vence     timestamptz not null
);
revoke all on privado.telegram_enlaces from public, anon, authenticated;

create table if not exists privado.telegram_cola (
  bot      text primary key,   -- el número del bot (lo que va antes de ":" en la clave): si se cambia de bot, arranca de cero
  proximo  bigint not null default 0
);
revoke all on privado.telegram_cola from public, anon, authenticated;

create table if not exists privado.telegram_inicios (
  huella   text not null,
  chat_id  bigint not null,
  nombre   text not null default '',
  llegado  timestamptz not null default now(),
  primary key (huella, chat_id)
);
revoke all on privado.telegram_inicios from public, anon, authenticated;

/** El jefe pide un enlace nuevo: el anterior deja de servir. */
create or replace function privado.telegram_nuevo_enlace(p_huella text, p_minutos integer)
returns void
language plpgsql security definer set search_path = ''
as $$
declare
  v_dueno bigint := privado.mi_dueno_id();
begin
  if v_dueno is null then
    raise exception 'SIN_FICHA' using errcode = 'P0002';
  end if;
  delete from privado.telegram_inicios i using privado.telegram_enlaces e where e.dueno_id = v_dueno and i.huella = e.huella;
  insert into privado.telegram_enlaces (dueno_id, huella, vence) values (v_dueno, p_huella, now() + make_interval(mins => p_minutos))
  on conflict (dueno_id) do update set huella = excluded.huella, vence = excluded.vence;
end;
$$;

/** Desde qué mensaje leer la cola del bot. Traba la fila hasta el final de la transacción: si dos pedidos leen
    a la vez, el segundo espera y sigue desde donde terminó el primero (nadie se saltea ni repite mensajes). */
create or replace function privado.telegram_cola_tomar(p_bot text)
returns bigint
language plpgsql security definer set search_path = ''
as $$
declare
  v_proximo bigint;
begin
  insert into privado.telegram_cola (bot) values (p_bot) on conflict (bot) do nothing;
  select c.proximo into v_proximo from privado.telegram_cola c where c.bot = p_bot for update;
  return v_proximo;
end;
$$;

/** Anota lo leído: hasta dónde llegó y los "/start <código>" (solo los de códigos vigentes; el resto se ignora). */
create or replace function privado.telegram_cola_anotar(p_bot text, p_proximo bigint, p_inicios jsonb)
returns void
language plpgsql security definer set search_path = ''
as $$
begin
  update privado.telegram_cola set proximo = greatest(proximo, p_proximo) where bot = p_bot;
  insert into privado.telegram_inicios (huella, chat_id, nombre)
  select i ->> 'huella', (i ->> 'chat')::bigint, left(coalesce(i ->> 'nombre', ''), 100)
    from jsonb_array_elements(coalesce(p_inicios, '[]'::jsonb)) i
   where exists (select 1 from privado.telegram_enlaces e where e.huella = i ->> 'huella' and e.vence > now())
  on conflict (huella, chat_id) do nothing;
  delete from privado.telegram_inicios i
   where not exists (select 1 from privado.telegram_enlaces e where e.huella = i.huella and e.vence > now());
  delete from privado.telegram_enlaces where vence < now() - interval '1 day';
end;
$$;

/** ¿Ya apretó Iniciar? estado: VENCIDO (no hay enlace o pasaron los 5 minutos), ESPERANDO (todavía no llegó),
    VARIOS (dos chats distintos mandaron el código: no se conecta ninguno) u OK (se guardó el chat en la ficha;
    chat_anterior es el que estaba antes, para avisarle). */
create or replace function privado.telegram_confirmar()
returns table (estado text, chat_id bigint, nombre text, chat_anterior bigint)
language plpgsql security definer set search_path = ''
as $$
declare
  v_dueno bigint := privado.mi_dueno_id();
  v_enlace privado.telegram_enlaces;
  v_cuantos integer;
  v_inicio privado.telegram_inicios;
  v_anterior bigint;
begin
  select * into v_enlace from privado.telegram_enlaces e where e.dueno_id = v_dueno for update;
  if not found or v_enlace.vence <= now() then
    return query select 'VENCIDO'::text, null::bigint, ''::text, null::bigint;
    return;
  end if;
  select count(*) into v_cuantos from privado.telegram_inicios i where i.huella = v_enlace.huella;
  if v_cuantos = 0 then
    return query select 'ESPERANDO'::text, null::bigint, ''::text, null::bigint;
    return;
  end if;
  -- Se usó (bien o mal): el código no sirve más
  delete from privado.telegram_enlaces where dueno_id = v_dueno;
  if v_cuantos > 1 then
    delete from privado.telegram_inicios where huella = v_enlace.huella;
    return query select 'VARIOS'::text, null::bigint, ''::text, null::bigint;
    return;
  end if;
  delete from privado.telegram_inicios where huella = v_enlace.huella returning * into v_inicio;
  select d.telegram_chat_id into v_anterior from public.duenos d where d.id = v_dueno for update;
  update public.duenos set telegram_chat_id = v_inicio.chat_id, telegram_nombre = v_inicio.nombre where id = v_dueno;
  return query select 'OK'::text, v_inicio.chat_id, v_inicio.nombre, v_anterior;
end;
$$;

revoke all on function privado.telegram_nuevo_enlace(text, integer), privado.telegram_cola_tomar(text),
  privado.telegram_cola_anotar(text, bigint, jsonb), privado.telegram_confirmar() from public, anon, authenticated;
grant execute on function privado.telegram_nuevo_enlace(text, integer), privado.telegram_cola_tomar(text),
  privado.telegram_cola_anotar(text, bigint, jsonb), privado.telegram_confirmar() to mantenete_api_backend;

-- ---------------------------------------------------------------- 3) borrar un cliente con facturas

create table if not exists privado.facturas_archivadas (
  id              bigint generated always as identity primary key,
  cliente         text not null,       -- el mail del cliente borrado
  comercio        text not null,
  cuit_emisor     text not null,
  punto_venta     integer not null,
  cbte_tipo       smallint not null,
  numero          bigint not null,
  fecha           date not null,
  cae             text not null,
  vencimiento_cae date not null,
  imp_total       numeric(14,2) not null,
  doc_tipo        smallint not null,
  doc_nro         bigint not null,
  archivada       timestamptz not null default now(),
  archivada_por   text not null default ''
);
revoke all on privado.facturas_archivadas from public, anon, authenticated;

drop function if exists privado.admin_borrar_cliente(bigint, text);
create or replace function privado.admin_borrar_cliente(p_dueno_id bigint, p_confirmar_email text,
                                                        p_facturas_entregadas boolean default false)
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
  v_con_cae    bigint;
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
  v_comercios := array(select k.id from public.comercios k where k.dueno_id = p_dueno_id);
  -- Facturas de producción con CAE: tienen validez fiscal. Antes de borrar, el administrador confirma que el
  -- cliente ya las tiene (las descargó en ZIP, o sabe que están en "Mis Comprobantes" de ARCA).
  select count(*) into v_con_cae from public.facturas f
   where f.comercio_id = any (v_comercios) and f.ambiente = 'produccion' and f.estado = 'autorizada';
  if v_con_cae > 0 and not coalesce(p_facturas_entregadas, false) then
    raise exception 'TIENE_FACTURAS' using errcode = 'P0001', detail = v_con_cae::text;
  end if;
  -- Y queda un registro mínimo de cada una (sin los productos ni los montos del resto del sistema).
  insert into privado.facturas_archivadas (cliente, comercio, cuit_emisor, punto_venta, cbte_tipo, numero, fecha, cae,
                                           vencimiento_cae, imp_total, doc_tipo, doc_nro, archivada_por)
  select v_email, k.nombre, f.cuit_emisor, f.punto_venta, f.cbte_tipo, f.numero, f.fecha, f.cae, f.vencimiento_cae,
         f.imp_total, f.doc_tipo, f.doc_nro, coalesce((select u.email from auth.users u where u.id = (select auth.uid())), '')
    from public.facturas f join public.comercios k on k.id = f.comercio_id
   where f.comercio_id = any (v_comercios) and f.ambiente = 'produccion' and f.estado = 'autorizada';
  -- Algunas tablas no se borran en cascada a propósito (por ejemplo, un producto con ventas no se puede
  -- borrar suelto). Acá sí se borra todo, así que primero van las filas que apuntan a otras, en orden.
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
  -- (su CUIT queda en privado.cuits_de_clientes como "de un cliente borrado": nadie más lo toma sin el admin)
  return v_email;
end;
$$;
revoke all on function privado.admin_borrar_cliente(bigint, text, boolean) from public, anon, authenticated;
grant execute on function privado.admin_borrar_cliente(bigint, text, boolean) to mantenete_api_backend;

-- ---------------------------------------------------------------- 4) un mail, un dueño

create unique index if not exists duenos_email_unico on public.duenos (lower(email)) where email <> '';
