import type { MedioDePago } from "./formato";
import { alPerderLaLlave, borrarLlave, llaveGuardada } from "./llave";
import { red } from "./red";
import { hayNube, supabase } from "./supabase";
import type { AjusteCaja, Asistencia, Caja, Clase, Comercio, Compra, Cuota as CuotaGimnasio, DestinoDevuelto, Devolucion, Disciplina, Empleado, Gasto, Lote, Permiso, Plan, Producto, Promo, Proveedor, ReglasGimnasio, Relevo, Reserva, Retiro, Socio, Venta } from "./tipos";

// La conexión con la API de Mantenete (FastAPI, en Render), que guarda todo en Supabase.
//
// Se prende con la variable NEXT_PUBLIC_API_URL (la dirección de la API, por ejemplo
// https://mantenete-api.onrender.com; no es secreta). Sin ella, o sin las de Supabase, el sistema
// sigue como demo con los datos guardados en el navegador.
//
// Cada pedido lleva el token de la cuenta del dueño (Gmail). La API lo comprueba y la base,
// con sus reglas RLS, le muestra solo lo suyo: nunca se manda "de qué dueño soy".
// Con el cifrado activado, también lleva la llave de sesión del turno (ver lib/llave.ts).

export const API = (process.env.NEXT_PUBLIC_API_URL ?? "").replace(/\/+$/, "");

/** ¿La página trabaja con la base de la nube? Hacen falta Supabase (para entrar) y la dirección de la API. */
export const hayApi = hayNube && API !== "";

/** Un error de la API, ya en castellano para mostrarlo tal cual. */
export class ErrorDeApi extends Error {
  constructor(
    mensaje: string,
    readonly estado: number,
  ) {
    super(mensaje);
  }
}

/** Pasa a castellano lo que contestó la API cuando algo salió mal. */
export async function mensajeDeError(respuesta: Response): Promise<string> {
  const datos = (await respuesta.json().catch(() => null)) as { detail?: unknown } | null;
  // Los mensajes que arma la API ("La caja está cerrada...") ya vienen en castellano
  if (typeof datos?.detail === "string") return datos.detail;
  if (respuesta.status === 401) return "Se venció la sesión. Volvé a entrar con tu Gmail.";
  if (respuesta.status === 423) return "Por seguridad, volvé a poner tu PIN de jefe (o el código de empleados).";
  if (respuesta.status === 422) return "Algún dato no es válido. Revisalo y probá de nuevo.";
  if (respuesta.status >= 500) return "El servidor tuvo un problema. Probá de nuevo en un rato.";
  return `No se pudo hacer (error ${respuesta.status}). Probá de nuevo.`;
}

type Metodo = "GET" | "POST" | "PUT" | "PATCH" | "DELETE";

/** Un pedido a la API con el token de la cuenta. Si algo sale mal, tira un ErrorDeApi con el motivo.
 * cerrarTurnoSi423: false para mandar las ventas guardadas sin internet (si venció la llave, se pide el PIN
 * sin cerrar el turno: ver lib/sin-conexion/sincronizar.ts).
 * tiempo: cuántos milisegundos esperar la respuesta antes de darla por perdida (como si no hubiera internet). */
export async function pedir<T>(ruta: string, metodo: Metodo = "GET", cuerpo?: unknown,
  { cerrarTurnoSi423 = true, tiempo }: { cerrarTurnoSi423?: boolean; tiempo?: number } = {}): Promise<T> {
  const sesion = (await supabase()?.auth.getSession())?.data.session;
  if (!sesion) throw new ErrorDeApi("Se cerró la cuenta. Volvé a entrar con tu Gmail.", 401);
  const llave = llaveGuardada();
  let respuesta: Response;
  const salio = Date.now();
  try {
    respuesta = await fetch(`${API}${ruta}`, {
      method: metodo,
      headers: {
        Authorization: `Bearer ${sesion.access_token}`,
        ...(cuerpo === undefined ? {} : { "Content-Type": "application/json" }),
        ...(llave ? { "X-Llave": llave } : {}),
      },
      body: cuerpo === undefined ? undefined : JSON.stringify(cuerpo),
      signal: tiempo ? AbortSignal.timeout(tiempo) : undefined,
    });
  } catch (err) {
    const venció = err instanceof DOMException && err.name === "TimeoutError";
    red.falla(`${metodo} ${ruta.split("?")[0]} ${venció ? `tardó más de ${Math.round((tiempo ?? 0) / 1000)} s` : "no llegó al servidor"}`);
    throw new ErrorDeApi("No se pudo conectar con el servidor. Revisá internet y probá de nuevo.", 0);
  }
  red.exito(salio);
  if (respuesta.status === 423) {
    // La llave del cifrado falta, venció o no sirve: se borra y se vuelve a pedir el PIN o el código
    borrarLlave();
    if (cerrarTurnoSi423) alPerderLaLlave.avisar();
  }
  if (!respuesta.ok) throw new ErrorDeApi(await mensajeDeError(respuesta), respuesta.status);
  return (await respuesta.json()) as T;
}

/** Al salir: la API anula esa llave (aunque alguien se haya guardado una copia, ya no sirve). Se manda aunque la
 *  página se esté yendo (keepalive) y nunca tira error: si no llega, la llave igual vence sola. */
export async function anularLlave(llave: string) {
  try {
    const sesion = (await supabase()?.auth.getSession())?.data.session;
    if (!API || !sesion) return;
    await fetch(`${API}/yo/salir`, {
      method: "POST",
      headers: { Authorization: `Bearer ${sesion.access_token}`, "X-Llave": llave },
      keepalive: true,
    });
  } catch {
    // sin internet: vence sola (a las 4 horas la del jefe)
  }
}

/** Un pedido SIN cuenta: lo usa la página del socio del gimnasio (entra con el link y su DNI). */
async function pedirSinCuenta<T>(ruta: string, metodo: Metodo = "GET", cuerpo?: unknown): Promise<T> {
  if (!API) throw new ErrorDeApi("Las reservas desde el celular todavía no están listas.", 0);
  let respuesta: Response;
  try {
    respuesta = await fetch(`${API}${ruta}`, {
      method: metodo,
      headers: cuerpo === undefined ? {} : { "Content-Type": "application/json" },
      body: cuerpo === undefined ? undefined : JSON.stringify(cuerpo),
    });
  } catch {
    throw new ErrorDeApi("No se pudo conectar. Revisá internet y probá de nuevo.", 0);
  }
  if (!respuesta.ok) throw new ErrorDeApi(await mensajeDeError(respuesta), respuesta.status);
  return (await respuesta.json()) as T;
}

/** Las reservas desde el celular de un gimnasio (lo que ve el jefe). */
export type EstadoReservasWeb = { prendida: boolean; codigo: string | null };

/** Lo que ve el socio en su celular: su plan y las clases de los próximos 7 días. */
export type ClaseWeb = {
  claseId: number;
  hora: string;
  duracionMinutos: number;
  actividad: string;
  profesor: string;
  libres: number;
  espera: number;
  mia: { reservaId: number; estado: "reservado" | "vino" | "espera"; posicion: number | null } | null;
  motivo: string | null; // por qué no puede reservarla (null = puede)
};
export type PanelSocio = {
  gimnasio: string;
  socio: { nombre: string; plan: string | null; vence: string | null; clasesRestantes: number | null };
  horasCancelacion: number;
  dias: { fecha: string; clases: ClaseWeb[] }[];
  mensaje?: string;
};

/** Lo que trae /inicio: todo lo del dueño que la página necesita al entrar
 * (ventas, cajas, compras, gastos, retiros, reservas y entradas de los últimos 2 meses; cuotas del último año). */
export type BajaSinCambiarCodigo = { comercioId: number; nombre: string; dadoDeBaja: string };

export type DatosDeInicio = {
  dueno: { nombre: string; email: string; pinConfigurado: boolean; cifradoActivo?: boolean } & Partial<EstadoDeCuenta>;
  /** Los comercios que ya tienen código de empleados, y desde cuándo (sin código, con el cifrado activado, no entra nadie como empleado). */
  codigos?: { comercioId: number; codigoCambiado: string }[];
  /** Solo al jefe: empleados dados de baja después del último cambio de código (saben el código: hay que cambiarlo). */
  bajasSinCambiarCodigo?: BajaSinCambiarCodigo[];
  comercios: Comercio[];
  empleados: Empleado[];
  productos: Producto[];
  cajas: Caja[];
  relevos: Relevo[];
  ventas: Venta[];
  devoluciones?: Devolucion[]; // las de los últimos 2 meses y las de la caja abierta (falta si la API es de antes)
  promos: Promo[];
  ajustes: AjusteCaja[];
  proveedores: Proveedor[];
  compras: Compra[];
  gastos: Gasto[];
  lotes: Lote[];
  retiros: Retiro[];
  disciplinas: Disciplina[];
  planes: Plan[];
  clases: Clase[];
  reglasGimnasio: ReglasGimnasio[];
  socios: Socio[];
  reservas: Reserva[];
  cuotas: CuotaGimnasio[];
  asistencias: Asistencia[];
};

export type NuevoProducto = Omit<Producto, "id" | "comercioId" | "activo">;
/** renglon: el renglón de la venta (0 = el primero de venta.items). */
export type NuevaDevolucion = {
  items: { renglon: number; cantidad: number; destino: DestinoDevuelto }[];
  medioPago: MedioDePago;
  motivo: string;
  hechaPor: string;
};
// stockAntes: el stock que se veía al editar. Si otra compu vendió mientras tanto, la API no lo pisa (409).
export type CambiosProducto = Partial<Producto> & { stockAntes?: number };
export type FilaExcel = Pick<Producto, "codigo" | "nombre" | "categoria" | "precioVenta" | "costo" | "stock" | "stockMinimo">;
export type NuevaVenta = {
  items: { productoId: number; cantidad: number }[];
  medioPago: MedioDePago;
  vendidoPor: string;
  descuento: number;
  promos: { nombre: string; monto: number }[];
  idCliente?: string; // un número único por venta: si llega dos veces, la API no la guarda de nuevo
};
/** Una venta cobrada sin internet, como la manda la cola (lib/sin-conexion/cola.ts). */
export type VentaSinConexion = {
  idCliente: string;
  comercioId: number;
  cajaId: number;
  cobradaEn: string;
  dispositivo: string;
  numeroProvisorio: string;
  items: { productoId: number; cantidad: number; precioCobrado: number; nombre: string }[];
  medioPago: "efectivo";
  vendidoPor: string;
  descuento: number;
  promos: { nombre: string; monto: number }[];
};
export type ResultadoSinConexion = {
  idCliente: string;
  estado: "guardada" | "ya_estaba" | "rechazada";
  venta?: Venta;
  motivo?: string;
  stockNegativo?: number[];
};
export type NuevaCompra = { proveedorId: number | null; items: { productoId: number; cantidad: number; costoUnitario: number }[]; cargadaPor: string };
export type DatosPromo = Omit<Promo, "id" | "comercioId">;
type Cuota = { id: number; anulada: string | null };
export type DatosSocioApi = Pick<Socio, "nombre" | "dni" | "telefono" | "email" | "nota">;
export type FilaSocioApi = Pick<Socio, "nombre" | "dni" | "telefono" | "email" | "planId" | "vence">;
export type DatosPlan = Omit<Plan, "id" | "comercioId">;
export type DatosClase = Omit<Clase, "id" | "comercioId">;
/** Las reservas y socios que cambiaron (por ejemplo, los que entraron de la lista de espera). */
type Cambios = { reservas: Reserva[]; socios: Socio[] };
type Entraron = { socio: string; telefono: string }[];
/** La llave de sesión del cifrado (la página no la puede leer: solo la guarda y la manda) y cuándo vence. */
export type LlaveNueva = { llave: string; vence: string };

/** El plan del dueño y si está suspendido (solo lectura). admin: es Nahuel (ve la pantalla de administrador). */
/** permisosPorEmpleado: la personalización "Qué ve cada empleado" (la prende Nahuel desde /admin para el que la pide). */
/** facturacion: la factura electrónica de ARCA (etapa 1, solo pruebas de ARCA), que Nahuel prende desde /admin. */
export type EstadoDeCuenta = { admin: boolean; suspendido: boolean; plan: PlanCliente | null; vence: string | null; permisosPorEmpleado: boolean; facturacion: boolean };

/** Pantalla de administrador (solo Nahuel): los planes que se cobran y cada cliente. */
export type PlanCliente = "prueba" | "mensual" | "trimestral" | "semestral";
/** Un comercio de un cliente con sus datos fiscales, como lo ve /admin (para pasarlo a producción). */
export type ComercioFacturacion = {
  comercioId: number;
  nombre: string;
  cuit: string;
  razonSocial: string;
  puntoVenta: number;
  ambiente: AmbienteArca;
  porSalir: number; // facturas sin respuesta de ARCA: con alguna, no se cambia de ambiente
  cambiado: string | null;
};

export type ClienteAdmin = {
  duenoId: number;
  email: string;
  nombreDueno: string;
  nombre: string;
  plan: PlanCliente | null;
  vence: string | null;
  suspendido: boolean;
  comercios: number;
  pinConfigurado: boolean;
  cifrado: boolean;
  ingreso: string | null;
  creado: string;
  esAdmin: boolean;
  permisosPorEmpleado: boolean;
  /** Cuántos comercios tiene pagos (el plan trae 1; cada extra +$6.500/mes). Al llegar, no puede crear otro. */
  comerciosPagos: number;
  /** La factura electrónica de ARCA (etapa 1: solo homologación). */
  facturacion: boolean;
};
export type DatosCliente = { email: string; nombre: string; plan: PlanCliente; vence: string | null };

/** Los avisos al Telegram del jefe (etapa 6). */
export type TipoAviso = "apertura" | "cierre" | "relevo" | "stock_bajo";
export type EstadoTelegram = { listo: boolean; conectado: boolean; nombre: string; avisos: TipoAviso[] };
/** Avisos por mail: stock = stock bajo, caja = resumen al cerrar. email null = el de la cuenta (emailCuenta). */
export type EstadoAvisosMail = { listo: boolean; stock: boolean; caja: boolean; email: string | null; emailCuenta: string };

/** Factura electrónica de ARCA (etapa 1, solo homologación = pruebas de ARCA, sin valor fiscal). */
export type DatosFiscales = {
  cuit: string;
  razonSocial: string;
  domicilio: string;
  inicioActividades: string; // AAAA-MM-DD
  ingresosBrutos: string;
  puntoVenta: number;
};
/** Lo que devuelve la API de los datos fiscales: lo que se carga más el interruptor de "facturar al cobrar" (etapa 2). */
/** El ambiente de ARCA: homologación (prueba, sin valor fiscal) o producción (facturas de verdad). Lo cambia /admin. */
export type AmbienteArca = "homologacion" | "produccion";
export type DatosFiscalesGuardados = DatosFiscales & { comercioId: number; facturarAlCobrar?: boolean; ambiente?: AmbienteArca };
export type EstadoFacturacion = { activa: boolean; ambiente: AmbienteArca; servidorListo: boolean; datos: DatosFiscalesGuardados | null };
export type EstadoFactura = "pendiente" | "enviando" | "autorizada" | "rechazada";
export type Factura = {
  id: number;
  comercioId: number;
  ventaId: number;
  tipo: "factura_c" | "nota_credito_c";
  cbteTipo: number;
  asociadaId: number | null;
  ambiente: AmbienteArca;
  cuitEmisor: string;
  puntoVenta: number;
  numero: number | null;
  fecha: string | null;
  impTotal: number;
  descuento: number;
  concepto: 1 | 2 | 3; // 1 productos, 2 servicios (cuotas del gimnasio), 3 los dos
  docTipo: number; // 99 = consumidor final sin identificar, 96 = DNI, 80 = CUIT
  docNro: number;
  condicionIvaReceptor?: number; // 5 = consumidor final (ver CONDICIONES_IVA en lib/factura.ts)
  /** El comprador identificado (nombre y domicilio, que no van a ARCA). null = consumidor final sin identificar. */
  comprador?: { nombre: string; domicilio: string } | null;
  estado: EstadoFactura;
  cae: string | null;
  vencimientoCae: string | null;
  errorMensaje: string;
  observaciones: string;
  intentos: number;
  proximoIntento: string | null; // etapa 2: cuándo la vuelve a mandar sola el servidor (si sigue sin CAE)
  creada: string;
  /** id: el renglón. itemOrigenId: en una nota de crédito, el renglón de la factura que devuelve. */
  items: { id?: number; itemOrigenId?: number | null; productoId: number | null; cantidad: number; nombre: string; precioUnitario: number }[];
};
/** El comprador identificado de una Factura C (sin él, va a consumidor final). condicionIva: códigos de ARCA. */
export type CompradorFactura = { docTipo: 80 | 96; docNro: string; condicionIva: 1 | 4 | 5 | 6; nombre: string; domicilio: string };
export type PruebaArca = { ok: true; arcaAnda: boolean; ultimos: { facturaC: number; notaCreditoC: number }; cuitCertificado: string; certificadoVence: string };

/** La cuenta de Mercado Pago de un comercio (etapa 8): con ella la Caja cobra con QR. */
export type EstadoMercadoPago = { conectada: boolean; nombre: string; conectadaEl: string | null };
export type DatosMercadoPago = {
  accessToken: string;
  calle: string;
  numero: string;
  ciudad: string;
  provincia: string;
  latitud: number;
  longitud: number;
};
/** Un cobro con QR: mientras "esperando", la Caja muestra el QR; al pasar a "pagado" trae la venta ya guardada. */
export type CobroMercadoPago = {
  id: number;
  estado: "esperando" | "pagado" | "cancelado" | "vencido";
  vence: string;
  venta: Venta | null;
  qrData?: string;
  total?: number;
};
export type NuevoCobro = Omit<NuevaVenta, "medioPago">;

/** Cada cosa que la página le puede pedir a la API (ver servidor/README.md). */
/** Lo de UN mes de todos los comercios del jefe, ya abierto (Descargar mis datos). Con actuales, además la foto de hoy
 * de lo que no tiene fecha (stock, proveedores, empleados, socios, datos fiscales). Ver servidor/app/rutas/exportar.py. */
export type CopiaDelMes = {
  mes: string;
  comercios: Comercio[];
  cajas: Caja[];
  relevos: Relevo[];
  ajustes: AjusteCaja[];
  ventas: Venta[];
  devoluciones?: Devolucion[]; // las del mes en que se hicieron (la venta puede ser de otro mes)
  compras: Compra[];
  gastos: Gasto[];
  retiros: Retiro[];
  cuotas: CuotaGimnasio[];
  reservas: Reserva[];
  facturas: Factura[];
  productos?: Producto[];
  proveedores?: Proveedor[];
  promos?: Promo[];
  lotes?: Lote[];
  empleados?: Empleado[];
  socios?: Socio[];
  planes?: Plan[];
  disciplinas?: Disciplina[];
  clases?: Clase[];
  datosFiscales?: (DatosFiscales & { comercioId: number; condicionIva?: string })[];
};

export const api = {
  inicio: () => pedir<DatosDeInicio>("/inicio"),

  // Con el cifrado activado, entrar (como jefe o como empleado) devuelve la llave de sesión
  verificarPin: (pin: string) => pedir<{ ok: boolean } & Partial<LlaveNueva>>("/yo/pin/verificar", "POST", { pin }),
  cambiarPin: (actual: string, nuevo: string) => pedir<{ ok: boolean }>("/yo/pin", "PUT", { actual, nuevo }),

  // Cifrado (etapa 5): la frase de recuperación, activarlo, "me olvidé el PIN" y el código de empleados de cada comercio
  fraseNueva: () => pedir<{ frase: string }>("/yo/cifrado/frase-nueva"),
  activarCifrado: (pin: string, frase: string) => pedir<{ ok: true } & LlaveNueva>("/yo/cifrado/activar", "POST", { pin, frase, acepto: true }),
  recuperarPin: (frase: string, nuevo: string) => pedir<{ ok: true } & LlaveNueva>("/yo/pin/recuperar", "POST", { frase, nuevo }),
  cambiarCodigo: (comercioId: number, pin: string, codigo: string) =>
    pedir<{ ok: true; codigoCambiado: string }>(`/comercios/${comercioId}/codigo-empleados`, "PUT", { pin, codigo }),
  // El empleado escribe su nombre y pone el código del comercio. La API revisa las dos cosas.
  llaveEmpleado: (comercioId: number, codigo: string, nombre: string) =>
    pedir<{ ok: boolean; empleado?: { id: number; nombre: string } } & Partial<LlaveNueva>>(`/comercios/${comercioId}/llave-empleado`, "POST", {
      codigo,
      nombre,
    }),

  // Avisos por Telegram (solo el jefe): conectar el bot, elegir los avisos, probar y desconectar
  telegram: () => pedir<EstadoTelegram>("/yo/telegram"),
  enlaceTelegram: () => pedir<{ enlace: string; bot: string }>("/yo/telegram/enlace", "POST"),
  confirmarTelegram: () => pedir<EstadoTelegram>("/yo/telegram/confirmar", "POST"),
  elegirAvisos: (avisos: TipoAviso[]) => pedir<EstadoTelegram>("/yo/telegram/avisos", "PUT", { avisos }),
  probarTelegram: () => pedir<{ ok: true }>("/yo/telegram/prueba", "POST"),
  desconectarTelegram: () => pedir<EstadoTelegram>("/yo/telegram", "DELETE"),
  avisosMail: () => pedir<EstadoAvisosMail>("/yo/avisos-mail"),
  elegirAvisosMail: (datos: { stock: boolean; caja: boolean; email: string | null }) =>
    pedir<EstadoAvisosMail>("/yo/avisos-mail", "PUT", datos),
  probarMail: () => pedir<{ ok: true; para: string }>("/yo/avisos-mail/prueba", "POST"),

  // Reservas desde el celular del socio (solo el jefe las prende, por gimnasio)
  reservasWeb: (comercioId: number) => pedir<EstadoReservasWeb>(`/comercios/${comercioId}/reservas-web`),
  prenderReservasWeb: (comercioId: number, prendida: boolean) =>
    pedir<EstadoReservasWeb>(`/comercios/${comercioId}/reservas-web`, "PUT", { prendida }),
  linkNuevoReservasWeb: (comercioId: number) => pedir<EstadoReservasWeb>(`/comercios/${comercioId}/reservas-web/link-nuevo`, "POST"),

  crearComercio: (datos: Pick<Comercio, "nombre" | "rubro" | "direccion" | "usaTicket">) => pedir<Comercio>("/comercios", "POST", datos),
  actualizarComercio: (id: number, cambios: Partial<Comercio>) => pedir<Comercio>(`/comercios/${id}`, "PATCH", cambios),
  agregarEmpleado: (comercioId: number, nombre: string) => pedir<Empleado>(`/comercios/${comercioId}/empleados`, "POST", { nombre }),
  quitarEmpleado: (id: number) => pedir<Empleado>(`/empleados/${id}`, "DELETE"),
  cambiarPermisosEmpleado: (id: number, permisos: Permiso[] | null) => pedir<Empleado>(`/empleados/${id}/permisos`, "PUT", { permisos }),

  crearProducto: (comercioId: number, producto: NuevoProducto) => pedir<Producto>(`/comercios/${comercioId}/productos`, "POST", producto),
  actualizarProducto: (id: number, cambios: CambiosProducto) => pedir<Producto>(`/productos/${id}`, "PATCH", cambios),
  importarProductos: (comercioId: number, filas: FilaExcel[]) =>
    pedir<{ nuevos: number; actualizados: number; productos: Producto[] }>(`/comercios/${comercioId}/productos/importar`, "POST", { filas }),

  cajaAbierta: (comercioId: number) => pedir<Caja | null>(`/comercios/${comercioId}/caja`),
  abrirCaja: (comercioId: number, responsable: string, montoInicial: number) => pedir<Caja>(`/comercios/${comercioId}/caja/abrir`, "POST", { responsable, montoInicial }),
  cerrarCaja: (comercioId: number, efectivoContado: number, nota: string) => pedir<Caja>(`/comercios/${comercioId}/caja/cerrar`, "POST", { efectivoContado, nota }),
  relevo: (comercioId: number, datos: { entra: string; efectivoContado: number; nota: string; turno: string | null }) =>
    pedir<{ relevo: Relevo; caja: Caja }>(`/comercios/${comercioId}/caja/relevo`, "POST", datos),

  // Con internet lento, a los 20 s se deja de esperar y la venta en efectivo va a la cola (con el mismo idCliente,
  // así que si había llegado no se guarda dos veces)
  registrarVenta: (comercioId: number, venta: NuevaVenta) => pedir<Venta>(`/comercios/${comercioId}/ventas`, "POST", venta, { tiempo: 20_000 }),
  // Las ventas cobradas sin internet, de a 20 (sin cerrar el turno si venció la llave)
  sincronizarVentas: (comercioId: number, ventas: Omit<VentaSinConexion, "comercioId" | "numeroProvisorio">[]) =>
    pedir<{ resultados: ResultadoSinConexion[]; productos: Producto[] }>(`/comercios/${comercioId}/ventas/sin-conexion`, "POST",
      { ventas }, { cerrarTurnoSi423: false }),

  // Mercado Pago (etapa 8): conectar la cuenta del comercio (solo el jefe) y cobrar con QR
  mercadoPago: (comercioId: number) => pedir<EstadoMercadoPago>(`/comercios/${comercioId}/mercadopago`),
  conectarMercadoPago: (comercioId: number, datos: DatosMercadoPago) => pedir<EstadoMercadoPago>(`/comercios/${comercioId}/mercadopago`, "PUT", datos),
  desconectarMercadoPago: (comercioId: number) => pedir<EstadoMercadoPago>(`/comercios/${comercioId}/mercadopago`, "DELETE"),
  cobrarConQr: (comercioId: number, cobro: NuevoCobro) => pedir<CobroMercadoPago>(`/comercios/${comercioId}/mercadopago/cobros`, "POST", cobro),
  verCobro: (comercioId: number, id: number) => pedir<CobroMercadoPago>(`/comercios/${comercioId}/mercadopago/cobros/${id}`),
  cancelarCobro: (comercioId: number, id: number) => pedir<CobroMercadoPago>(`/comercios/${comercioId}/mercadopago/cobros/${id}/cancelar`, "POST"),
  revisarCobros: (comercioId: number) => pedir<{ cobros: CobroMercadoPago[]; esperando: number }>(`/comercios/${comercioId}/mercadopago/revisar`, "POST"),
  // Si la venta tenía factura de ARCA, la API emite la nota de crédito que la anula (notaCredito)
  anularVenta: (cajaId: number, datos: { ventaId: number; hechoPor: string; motivo: string }) =>
    pedir<{ ajuste: AjusteCaja; venta: Venta; productos: Producto[]; cuota: Cuota | null; socio: Socio | null; notaCredito: Factura | null }>(
      `/cajas/${cajaId}/anular-venta`, "POST", datos),
  // Devolución de una venta (solo el jefe): stock o descarte, la plata de la caja de hoy y la nota de crédito sola
  devolverVenta: (ventaId: number, datos: NuevaDevolucion) =>
    pedir<{ devolucion: Devolucion; productos: Producto[]; retiros: Retiro[]; notaCredito: Factura | null }>(`/ventas/${ventaId}/devolucion`, "POST", datos),

  // Factura electrónica de ARCA (solo pruebas de ARCA por ahora): datos fiscales, facturar una venta y reintentar
  facturacion: (comercioId: number) => pedir<EstadoFacturacion>(`/comercios/${comercioId}/facturacion`),
  guardarDatosFiscales: (comercioId: number, datos: DatosFiscales) =>
    pedir<DatosFiscalesGuardados>(`/comercios/${comercioId}/facturacion`, "PUT", datos),
  probarArca: (comercioId: number) => pedir<PruebaArca>(`/comercios/${comercioId}/facturacion/probar`, "POST"),
  // Etapa 2: "Facturar cada venta al cobrar" (solo el jefe). Prendido, cada venta sale con su factura sin esperar a ARCA.
  facturarAlCobrar: (comercioId: number, activa: boolean) =>
    pedir<{ ok: true; activa: boolean }>(`/comercios/${comercioId}/facturacion/al-cobrar`, "PUT", { activa }),
  facturas: (comercioId: number) => pedir<Factura[]>(`/comercios/${comercioId}/facturas`),
  factura: (facturaId: number) => pedir<Factura>(`/facturas/${facturaId}`),
  // Descargar mis datos (solo el jefe): de a un mes por pedido, así el servidor nunca abre un año entero de golpe
  copiaDelMes: (mes: string, actuales: boolean) => pedir<CopiaDelMes>(`/exportar/${mes}${actuales ? "?actuales=true" : ""}`),
  facturar: (ventaId: number, comprador?: CompradorFactura | null) =>
    pedir<Factura>(`/ventas/${ventaId}/facturar`, "POST", comprador ? { comprador } : {}),
  // Nota de crédito PARCIAL: qué renglones de la factura se devuelven y cuántos (no toca la caja ni el stock)
  notaCreditoParcial: (facturaId: number, items: { itemId: number; cantidad: number }[]) =>
    pedir<Factura>(`/facturas/${facturaId}/nota-credito`, "POST", { items }),
  // Todas las del mes (sin tope), para el ZIP con los PDF y el Excel. Solo el jefe.
  facturasDelMes: (comercioId: number, mes: string) => pedir<Factura[]>(`/comercios/${comercioId}/facturas/mes/${mes}`),
  reintentarFactura: (facturaId: number) => pedir<Factura>(`/facturas/${facturaId}/reintentar`, "POST", {}),
  recontar: (cajaId: number, datos: { efectivo: number; hechoPor: string; motivo: string }) => pedir<AjusteCaja>(`/cajas/${cajaId}/recontar`, "POST", datos),

  agregarProveedor: (comercioId: number, nombre: string, telefono: string) => pedir<Proveedor>(`/comercios/${comercioId}/proveedores`, "POST", { nombre, telefono }),
  registrarCompra: (comercioId: number, compra: NuevaCompra) =>
    pedir<{ compra: Compra; productos: Producto[]; lotes: Lote[] }>(`/comercios/${comercioId}/compras`, "POST", compra),
  cargarGasto: (comercioId: number, gasto: Omit<Gasto, "id" | "comercioId">) => pedir<Gasto>(`/comercios/${comercioId}/gastos`, "POST", gasto),
  borrarGasto: (id: number) => pedir<{ ok: boolean }>(`/gastos/${id}`, "DELETE"),

  agregarTanda: (comercioId: number, productoId: number, cantidad: number) =>
    pedir<{ lote: Lote; producto: Producto }>(`/comercios/${comercioId}/lotes`, "POST", { productoId, cantidad }),
  retirarVencidos: (comercioId: number) =>
    pedir<{ retirados: number; lotesQuitados: number[]; retiros: Retiro[]; productos: Producto[] }>(`/comercios/${comercioId}/lotes/retirar-vencidos`, "POST"),
  sacarDeTanda: (loteId: number, cantidad: number, motivo: Retiro["motivo"] | "vendido") =>
    pedir<{ lote: Lote | null; retiro: Retiro | null; producto: Producto }>(`/lotes/${loteId}/sacar`, "POST", { cantidad, motivo }),

  crearPromo: (comercioId: number, promo: DatosPromo) => pedir<Promo>(`/comercios/${comercioId}/promos`, "POST", promo),
  actualizarPromo: (id: number, promo: DatosPromo) => pedir<Promo>(`/promos/${id}`, "PUT", promo),
  borrarPromo: (id: number) => pedir<{ ok: boolean }>(`/promos/${id}`, "DELETE"),
  marcarRevisada: (ventaId: number) => pedir<{ ok: boolean }>(`/ventas/${ventaId}/revisada`, "POST"),

  // Gimnasio: socios y cuotas
  crearSocio: (comercioId: number, datos: DatosSocioApi) => pedir<Socio>(`/comercios/${comercioId}/socios`, "POST", datos),
  actualizarSocio: (id: number, datos: DatosSocioApi) => pedir<Socio>(`/socios/${id}`, "PATCH", datos),
  darDeBaja: (id: number, hechaPor: string) => pedir<{ canceladas: number } & Cambios>(`/socios/${id}/baja`, "POST", { hechaPor }),
  reactivarSocio: (id: number) => pedir<Socio>(`/socios/${id}/reactivar`, "POST"),
  importarSocios: (comercioId: number, filas: FilaSocioApi[]) =>
    pedir<{ nuevos: number; actualizados: number; socios: Socio[] }>(`/comercios/${comercioId}/socios/importar`, "POST", { filas }),
  cobrarCuota: (comercioId: number, datos: { socioId: number; planId: number; medioPago: MedioDePago; monto: number; vence: string; cobradaPor: string }) =>
    pedir<{ cuota: CuotaGimnasio; venta: Venta; socio: Socio; clases: number; clasesQueSePierden: number }>(`/comercios/${comercioId}/cuotas`, "POST", datos),

  // Gimnasio: actividades, planes, reglas y ejemplo
  crearDisciplina: (comercioId: number, nombre: string) => pedir<Disciplina>(`/comercios/${comercioId}/disciplinas`, "POST", { nombre }),
  actualizarDisciplina: (id: number, nombre: string, activa: boolean) => pedir<Disciplina>(`/disciplinas/${id}`, "PATCH", { nombre, activa }),
  crearPlan: (comercioId: number, plan: DatosPlan) => pedir<Plan>(`/comercios/${comercioId}/planes`, "POST", plan),
  actualizarPlan: (id: number, plan: DatosPlan) => pedir<Plan>(`/planes/${id}`, "PUT", plan),
  guardarReglas: (comercioId: number, reglas: Omit<ReglasGimnasio, "comercioId">) => pedir<ReglasGimnasio>(`/comercios/${comercioId}/reglas-gimnasio`, "PUT", reglas),
  cargarEjemplo: (comercioId: number, ejemplo: { disciplinas: { id: number; nombre: string }[]; planes: DatosPlan[]; clases: (DatosClase & { disciplinaId: number })[] }) =>
    pedir<{ disciplinas: Disciplina[]; planes: Plan[]; clases: Clase[]; reglas: ReglasGimnasio }>(`/comercios/${comercioId}/gimnasio/ejemplo`, "POST", ejemplo),

  // Gimnasio: clases, reservas y entradas por DNI
  crearClase: (comercioId: number, clase: DatosClase) => pedir<{ clase: Clase; entraron: Entraron } & Cambios>(`/comercios/${comercioId}/clases`, "POST", clase),
  actualizarClase: (id: number, clase: DatosClase) => pedir<{ clase: Clase; entraron: Entraron } & Cambios>(`/clases/${id}`, "PUT", clase),
  desactivarClase: (id: number, hechaPor: string) => pedir<{ clase: Clase; canceladas: number } & Cambios>(`/clases/${id}/desactivar`, "POST", { hechaPor }),
  reservar: (comercioId: number, datos: { claseId: number; socioId: number; fecha: string; hechaPor: string }) =>
    pedir<{ reserva: Reserva; estado: "reservado" | "espera"; posicion: number | null; clasesRestantes: number | null; socio: Socio }>(`/comercios/${comercioId}/reservas`, "POST", datos),
  cancelarReserva: (id: number, hechaPor: string, devolver?: boolean) =>
    pedir<{ devuelta: boolean; aTiempo: boolean; eraEspera: boolean; planLibre: boolean; entraron: Entraron } & Cambios>(`/reservas/${id}/cancelar`, "POST", { hechaPor, devolver: devolver ?? null }),
  marcarAsistencia: (id: number, vino: boolean) => pedir<Reserva>(`/reservas/${id}/asistencia`, "POST", { vino }),
  reservasDesde: (comercioId: number, desde: string) =>
    pedir<{ desde: string; reservas: Reserva[]; socios: Socio[] }>(`/comercios/${comercioId}/reservas?desde=${desde}`),
  cerrarClasesPasadas: (comercioId: number) => pedir<{ reservas: Reserva[] }>(`/comercios/${comercioId}/reservas/cerrar-pasadas`, "POST"),
  registrarIngreso: (comercioId: number, datos: { socioId: number; registradoPor: string; resultado: "paso" | "rechazado"; motivo: string }) =>
    pedir<{ repetido: boolean; asistencia: Asistencia | null; reserva: Reserva | null }>(`/comercios/${comercioId}/ingresos`, "POST", datos),
};

/** El certificado de ARCA de un ambiente, cargado en Render. problema: no se lee, no es pareja de la clave, es el de
 * prueba cargado como de producción, o venció. */
export type CertificadoArca = {
  ambiente: AmbienteArca;
  cargado: boolean;
  cuit: string | null;
  vence: string | null;
  diasParaVencer: number | null;
  problema: string | null;
};
/** Pantalla de administrador (solo Nahuel). La API revisa en la base que la cuenta sea de administrador:
 * a cualquier otro le contesta 404, como si la página no existiera. */
export const apiAdmin = {
  soy: () => pedir<{ ok: true }>("/admin/soy"),
  clientes: () => pedir<{ clientes: ClienteAdmin[]; puedeInvitar: boolean }>("/admin/clientes"),
  invitar: (datos: DatosCliente) => pedir<{ ok: true; resultado: "invitado" | "ya_tenia_cuenta" }>("/admin/clientes/invitar", "POST", datos),
  guardarPlan: (datos: DatosCliente) => pedir<{ ok: true }>("/admin/clientes/plan", "PUT", datos),
  suspender: (duenoId: number, suspendido: boolean) =>
    pedir<{ ok: true; suspendido: boolean }>(`/admin/clientes/${duenoId}/suspension`, "PUT", { suspendido }),
  resetearPin: (duenoId: number) => pedir<{ ok: true }>(`/admin/clientes/${duenoId}/resetear-pin`, "POST"),
  // La personalización "Qué ve cada empleado" (se cobra aparte): prendida, el jefe elige en Mis comercios qué ve cada uno
  permisosPorEmpleado: (duenoId: number, activa: boolean) =>
    pedir<{ ok: true; activa: boolean }>(`/admin/clientes/${duenoId}/permisos-por-empleado`, "PUT", { activa }),
  // La factura electrónica de ARCA (etapa 1: solo homologación)
  facturacion: (duenoId: number, activa: boolean) =>
    pedir<{ ok: true; activa: boolean }>(`/admin/clientes/${duenoId}/facturacion`, "PUT", { activa }),
  comerciosFacturacion: (duenoId: number) =>
    pedir<{ comercios: ComercioFacturacion[]; produccionLista: boolean; produccionProblema: string | null }>(
      `/admin/clientes/${duenoId}/facturacion/comercios`),
  /** El certificado de ARCA de cada ambiente (uno solo para todos los comercios): si vence, ninguno factura. */
  certificadosArca: () => pedir<{ certificados: CertificadoArca[]; avisarDiasAntes: number }>("/admin/arca/certificados"),
  /** Producción: antes la API le pregunta a ARCA de producción por el punto de venta y la autorización del comercio. */
  ambiente: (duenoId: number, comercioId: number, ambiente: AmbienteArca) =>
    pedir<{ ok: true; ambiente: AmbienteArca; verificado: { puntoVenta: number; emisionTipo: string; ultimos: { facturaC: number; notaCreditoC: number } } | null }>(
      `/admin/clientes/${duenoId}/comercios/${comercioId}/facturacion/ambiente`, "PUT", { ambiente }),
  // El tope de comercios: el jefe no puede crear más de los que tiene pagos (la base lo frena)
  comerciosPagos: (duenoId: number, cantidad: number) =>
    pedir<{ ok: true; cantidad: number }>(`/admin/clientes/${duenoId}/comercios-pagos`, "PUT", { cantidad }),
  // Una invitación que nunca se usó (por ejemplo, un mail mal escrito) se borra directo. Un cliente que ya trabajó,
  // solo si está suspendido y con su mail escrito para confirmar: se borran TODOS sus datos (la base lo revisa).
  // Si tiene facturas de producción con CAE, además hay que confirmar que ya las tiene (facturasEntregadas).
  borrarCliente: (duenoId: number, confirmarEmail = "", facturasEntregadas = false) =>
    pedir<{ ok: true; email: string }>(`/admin/clientes/${duenoId}/borrar`, "POST", { confirmarEmail, facturasEntregadas }),
  /** De qué cliente es un CUIT (después de mirarlo en ARCA). Destraba un CUIT que cargaron dos clientes. */
  asignarCuit: (cuit: string, duenoId: number) =>
    pedir<{ ok: true; cuit: string; duenoId: number }>(`/admin/cuits/${cuit}`, "PUT", { duenoId }),
};

/** La página del socio (sin cuenta): el link del gimnasio y su DNI. */
export const apiSocio = {
  gimnasio: (codigo: string) => pedirSinCuenta<{ gimnasio: string }>(`/web/${encodeURIComponent(codigo)}`),
  entrar: (codigo: string, dni: string) => pedirSinCuenta<PanelSocio>(`/web/${encodeURIComponent(codigo)}/entrar`, "POST", { dni }),
  reservar: (codigo: string, dni: string, claseId: number, fecha: string) =>
    pedirSinCuenta<PanelSocio>(`/web/${encodeURIComponent(codigo)}/reservar`, "POST", { dni, claseId, fecha }),
  cancelar: (codigo: string, dni: string, reservaId: number) =>
    pedirSinCuenta<PanelSocio>(`/web/${encodeURIComponent(codigo)}/cancelar`, "POST", { dni, reservaId }),
};
