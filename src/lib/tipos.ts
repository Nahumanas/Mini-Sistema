import type { MedioDePago } from "./formato";

// Cómo es cada cosa del sistema. Son las mismas tablas de la base de Streamlit (esquema.sql),
// con nombres en camelCase. La API de FastAPI va a devolver estos mismos datos.

export type Rubro = "kiosco" | "ferreteria" | "ropa" | "almacen" | "panaderia" | "gimnasio" | "otro";

// "precios" no es una pantalla: deja cambiar el precio de venta desde Stock (va colgado de Stock en Mis comercios)
export type Permiso = "panel_del_dia" | "stock" | "precios" | "compras" | "gastos" | "vencimientos" | "socios" | "cuotas" | "clases";

export type Comercio = {
  id: number;
  nombre: string;
  rubro: Rubro;
  direccion: string;
  usaTicket: boolean;
  permisosEmpleado: Permiso[];
  combinarPromos: "mejor" | "sumar";
  // Horario del local y sus turnos (los carga el jefe en Mis comercios). null = todavía no los cargó.
  horaApertura: string | null; // "08:00"
  horaCierre: string | null;
  turnos: Turno[];
};

/** Un turno del local: "Mañana" de 08:00 a 14:00. Si termina antes de lo que empieza, pasa la medianoche. */
export type Turno = { nombre: string; desde: string; hasta: string };

export type Producto = {
  id: number;
  comercioId: number;
  codigo: string;
  nombre: string;
  categoria: string;
  precioVenta: number;
  costo: number;
  stock: number;
  stockMinimo: number;
  diasDuracion: number | null; // si vence (lácteos, panificados): cuántos días dura
  activo: boolean;
};

export type Caja = {
  id: number;
  comercioId: number;
  responsable: string;
  abierta: string; // fecha y hora
  montoInicial: number;
  cerrada: string | null;
  efectivoEsperado: number | null;
  efectivoContado: number | null;
  nota: string;
};

export type ItemVenta = {
  productoId: number;
  nombre: string;
  cantidad: number;
  precioUnitario: number;
  costoUnitario?: number;
  categoria?: string;
};

export type Venta = {
  id: number;
  numero: number;
  comercioId: number;
  cajaId: number | null;
  fecha: string; // fecha y hora
  items: ItemVenta[];
  subtotal: number;
  descuento: number;
  total: number;
  medioPago: MedioDePago;
  vendidoPor: string;
  promos?: { nombre: string; monto: number }[]; // las promos que se aplicaron y cuánto descontó cada una
  anulada?: string | null; // vacío = venta válida; con fecha y hora = el jefe la anuló con un ajuste de caja
  idCliente?: string | null; // el número único que inventó la página (para no guardarla dos veces)
  provisorio?: string; // cobrada sin internet y todavía sin mandar: "SC-K7QD-12" (todavía no tiene N°)
  // Factura de ARCA que salió con la venta (si el comercio factura al cobrar): la Caja la sigue hasta que ARCA conteste
  factura?: { id: number; estado: "pendiente" | "enviando" | "autorizada" | "rechazada" };
  // Solo en los reportes: una devolución puesta como venta en negativo (su id). Ver lib/devoluciones.ts (comoVentas).
  devolucion?: number;
  // Cobrada sin internet: si algo no cuadró (otro precio, otro descuento, la hora) queda para que el jefe la mire
  origen?: "en_linea" | "sin_conexion";
  revisar?: boolean;
  dispositivo?: string | null;
  cobradaEn?: string | null; // la hora que tenía la compu al cobrar
  diferencias?: DiferenciaVenta[];
};

/** Lo que el servidor anotó al guardar una venta sin conexión que no cuadraba (ver servidor/app/rutas/ventas.py). */
export type DiferenciaVenta =
  | { productoId: number; cobrado: string; precioActual: string } // se cobró a otro precio que el de la base
  | { descuento: string; segunPromos: string; promosDeLaCompu?: { nombre: string; monto: number }[] }; // otro descuento

/**
 * Un relevo de turno: cambia quien atiende y la caja sigue abierta. El que se va cuenta el efectivo
 * y queda anotado si faltó o sobró algo EN SU TURNO. El que entra arranca con lo contado.
 */
export type Relevo = {
  id: number;
  comercioId: number;
  cajaId: number;
  fecha: string; // fecha y hora
  sale: string; // quién entrega la caja
  entra: string; // quién la recibe
  esperado: number; // con lo que arrancó el turno + lo que se cobró en efectivo en el turno
  contado: number;
  diferencia: number; // contado − esperado
  nota: string;
  ultimaVentaId: number; // la última venta del turno que termina (para no mezclar las del mismo minuto)
  ultimaDevolucionId?: number | null; // la última devolución del turno (las de después son del turno que sigue)
  turno?: string | null; // el turno que termina ("Mañana"), si el local tiene turnos cargados
};

/** Qué pasa con lo devuelto: vuelve al stock, o se descarta (queda como un retiro "tirado" o "vencido"). */
export type DestinoDevuelto = "stock" | "roto" | "vencido";

/**
 * Una devolución: el cliente trajo algo de una venta y se le devolvió la plata. La plata sale de la caja abierta
 * del día de la devolución (cajaId) y se cuenta ese día; la venta queda como estaba. No se cambia ni se borra.
 */
export type Devolucion = {
  id: number;
  comercioId: number;
  ventaId: number;
  ventaNumero: number;
  ventaAnulada: boolean; // la venta se anuló después: ni la venta ni sus devoluciones cuentan en los reportes
  cajaId: number;
  fecha: string; // fecha y hora
  medioPago: MedioDePago;
  hechaPor: string;
  monto: number;
  motivo: string;
  notaCreditoId?: number | null; // la nota de crédito de ARCA que salió con la devolución (si la venta tenía factura)
  // renglon: qué renglón de la venta (0 = el primero, en el orden de venta.items)
  items: { renglon: number; productoId: number; nombre: string; categoria?: string; cantidad: number; precioUnitario: number; costoUnitario?: number; destino: DestinoDevuelto }[];
};

/**
 * Una corrección del jefe sobre una caja ya cerrada. La caja no se toca: el ajuste queda anotado
 * con fecha, quién y por qué, y el arqueo muestra la diferencia antes y después de los ajustes.
 */
export type AjusteCaja = {
  id: number;
  comercioId: number;
  cajaId: number;
  fecha: string;
  hechoPor: string;
  tipo: "anular_venta" | "recontar";
  ventaId: number | null; // la venta anulada (solo en anular_venta)
  monto: number; // anular_venta: el total de la venta; recontar: el efectivo recontado
  motivo: string;
};

export type Proveedor = { id: number; comercioId: number; nombre: string; telefono: string };

export type Compra = {
  id: number;
  comercioId: number;
  proveedorId: number | null;
  fecha: string;
  items: { productoId: number; nombre: string; cantidad: number; costoUnitario: number }[];
  total: number;
  cargadaPor: string;
};

export const CATEGORIAS_GASTO = ["Alquiler", "Luz", "Gas", "Agua", "Internet", "Sueldos", "Impuestos", "Mantenimiento", "Otro"];

export type Gasto = { id: number; comercioId: number; fecha: string; categoria: string; descripcion: string; monto: number };

/** Una tanda de un producto que vence (lo que llegó o se horneó un día). */
export type Lote = { id: number; comercioId: number; productoId: number; cantidad: number; ingreso: string; vence: string };

export type Retiro = {
  id: number;
  comercioId: number;
  productoId: number;
  nombre: string;
  cantidad: number;
  motivo: "tirado" | "regalado" | "vencido";
  fecha: string;
  costo: number;
  // Quién lo hizo: lo anota la base con la llave del que estaba (no lo manda la página). Sin dato en los de antes.
  hechoPor?: string | null;
  hechoPorNombre?: string | null;
};

export type TipoPromo = "combo" | "producto" | "medio_pago";

export type Promo = {
  id: number;
  comercioId: number;
  nombre: string; // sale en el ticket
  tipo: TipoPromo;
  porcentaje: number; // en el combo: % de descuento en la unidad que va gratis o rebajada
  cada: number | null; // solo combo: cada cuántas unidades (2x1 → 2, 3x2 → 3)
  productoId: number | null; // a qué producto se aplica (o null = categoría)
  categoria: string | null;
  medioPago: MedioDePago | null; // solo medio_pago
  activa: boolean;
};

/** permisos: las secciones que el jefe le eligió A ESTE empleado (además de la Caja).
 * null o sin cargar = "igual que todos": las del comercio (Comercio.permisosEmpleado). */
export type Empleado = { id: number; comercioId: number; nombre: string; activo: boolean; permisos?: Permiso[] | null; dadoDeBaja?: string | null };

// ---------------------------------------------------------------------------
// Gimnasio (las mismas tablas que operaciones_gimnasio.py de Streamlit)
// ---------------------------------------------------------------------------

/** Un socio del gimnasio. El DNI no se repite dentro del mismo gimnasio. */
export type Socio = {
  id: number;
  comercioId: number;
  nombre: string;
  dni: string; // solo números: "30123456"
  telefono: string;
  email: string;
  nota: string;
  planId: number | null; // el último plan que pagó (null = nunca pagó)
  vence: string | null; // hasta qué día tiene la cuota paga
  clasesRestantes: number; // solo cuenta si el plan es por cantidad de clases
  alta: string; // fecha en que se anotó
  activo: boolean; // false = dado de baja (no se borra nada)
};

/** Una actividad del gimnasio: Crossfit, Funcional, Pesas libres... */
export type Disciplina = { id: number; comercioId: number; nombre: string; activa: boolean };

export type Plan = {
  id: number;
  comercioId: number;
  nombre: string;
  precio: number;
  duracionMeses: number | null; // 1, 2, 3, 6 o 12 meses...
  duracionDias: number | null; // ...o una cantidad de días (pase de 15 días)
  cantidadClases: number | null; // clases por mes (null = libre)
  actividades: number[]; // ids de disciplinas (vacío = todas)
  activo: boolean; // false = ya no se ofrece (los que lo tienen lo siguen teniendo)
};

export type ReglasGimnasio = {
  comercioId: number;
  horasCancelacion: number; // cancelando con esta anticipación se devuelve la clase
  clasesSobrantes: "vencen" | "se_acumulan";
  vencimiento: "dias_plan" | "fin_de_mes";
  diasAviso: number; // cuántos días antes se avisa que vence
};

/** Una clase de la grilla: se repite todas las semanas ese día a esa hora. */
export type Clase = {
  id: number;
  comercioId: number;
  disciplinaId: number;
  diaSemana: number; // 0 = lunes ... 6 = domingo
  horaInicio: string; // "19:00"
  duracionMinutos: number;
  profesor: string;
  cupoMaximo: number;
  activa: boolean;
};

export type EstadoReserva = "reservado" | "espera" | "vino" | "falto" | "cancelado";

/** Un socio anotado en una clase un día puntual. */
export type Reserva = {
  id: number;
  comercioId: number;
  claseId: number;
  socioId: number;
  fecha: string; // el día de la clase
  estado: EstadoReserva;
  creada: string; // fecha y hora (ordena la lista de espera)
  hechaPor: string;
  claseDescontada: boolean; // si se le restó una clase de su plan
  claseDevuelta: boolean; // si canceló y se le devolvió
};

/** Una cuota cobrada: entra a la caja como una venta (ventaId). */
export type Cuota = {
  id: number;
  comercioId: number;
  socioId: number;
  planId: number;
  ventaId: number;
  cajaId: number | null;
  fecha: string; // fecha y hora
  monto: number;
  medioPago: MedioDePago;
  cobradaPor: string;
  venceAntes: string | null;
  venceNuevo: string;
  clasesCargadas: number | null;
  clasesDespues: number;
  anulada?: string | null; // se anuló la venta de la cuota (ajuste de caja): el socio volvió a como estaba
};

/** Cada vez que alguien pasa el DNI por recepción (pasó o no lo dejaron pasar). */
export type Asistencia = {
  id: number;
  comercioId: number;
  socioId: number;
  fechaHora: string;
  resultado: "paso" | "rechazado";
  motivo: string;
  reservaId: number | null;
  registradoPor: string;
};

// enNube: si entró con los datos de la nube (cuenta del dueño) o de la demo. Si cambia, la sesión se cierra.
export type Sesion = { rol: "jefe" | "empleado"; nombre: string; comercioId: number; enNube?: boolean };
