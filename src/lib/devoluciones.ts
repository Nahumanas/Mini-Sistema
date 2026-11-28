import type { Devolucion, Venta } from "./tipos";

// Las cuentas de las devoluciones (como servidor/app/rutas/devoluciones.py). La que vale es la de la API: acá se
// calcula lo mismo para mostrarlo antes de confirmar, y para que los reportes resten lo devuelto.

const centavos = (n: number) => Math.round(n * 100);
const plata = (n: number) => Math.round(n * 100) / 100;
const redondearCantidad = (n: number) => Math.round(n * 1000) / 1000;

/** Las devoluciones de una venta, de la primera a la última. */
export function devolucionesDe(devoluciones: Devolucion[], ventaId: number) {
  return devoluciones.filter((d) => d.ventaId === ventaId).sort((a, b) => a.fecha.localeCompare(b.fecha) || a.id - b.id);
}

/**
 * Lo que queda por devolver de una venta: por renglón (en el orden de venta.items) y la plata (el total menos lo que
 * ya se devolvió). Las cuotas del gimnasio (productoId negativo) no se devuelven: quedan en 0.
 */
export function loQueQuedaDeLaVenta(venta: Venta, devoluciones: Devolucion[]) {
  const devuelto = new Map<number, number>();
  const suyas = devolucionesDe(devoluciones, venta.id);
  for (const d of suyas) for (const i of d.items) devuelto.set(i.renglon, (devuelto.get(i.renglon) ?? 0) + i.cantidad);
  const renglones = venta.items.map((item, renglon) => ({
    renglon,
    item,
    queda: item.productoId > 0 ? Math.max(redondearCantidad(item.cantidad - (devuelto.get(renglon) ?? 0)), 0) : 0,
  }));
  const plataQueda = Math.max((centavos(venta.total) - suyas.reduce((t, d) => t + centavos(d.monto), 0)) / 100, 0);
  return { renglones, plata: plataQueda, devueltas: suyas };
}

/** "entera" si ya no queda nada para devolver, "parcial" si se devolvió una parte, null si nunca se devolvió nada. */
export function estadoDevolucion(venta: Venta, devoluciones: Devolucion[]): "entera" | "parcial" | null {
  const { renglones, devueltas } = loQueQuedaDeLaVenta(venta, devoluciones);
  if (!devueltas.length) return null;
  return renglones.every((r) => r.queda === 0) ? "entera" : "parcial";
}

/**
 * La plata de una devolución: lo devuelto a precio de lista, con el mismo descuento que tuvo la venta (en
 * proporción). Si devuelve todo lo que queda, justo lo que queda (así los centavos no dejan un resto suelto).
 * cantidades: renglón → cuánto se devuelve (sumando lo que vuelve al stock y lo que se descarta).
 */
export function montoDevolucion(venta: Venta, devoluciones: Devolucion[], cantidades: Record<number, number>) {
  const { renglones, plata: queda } = loQueQuedaDeLaVenta(venta, devoluciones);
  const elegidos = renglones.filter((r) => (cantidades[r.renglon] ?? 0) > 0);
  if (!elegidos.length || queda <= 0) return 0;
  const conAlgo = renglones.filter((r) => r.queda > 0);
  if (conAlgo.every((r) => cantidades[r.renglon] === r.queda)) return queda;
  const importe = (precio: number, cantidad: number) => plata(precio * cantidad);
  const bruto = elegidos.reduce((t, r) => t + importe(r.item.precioUnitario, cantidades[r.renglon]), 0);
  const subtotal = venta.items.reduce((t, i) => t + importe(i.precioUnitario, i.cantidad), 0);
  if (subtotal <= 0) return 0;
  return Math.min(plata((bruto * venta.total) / subtotal), queda);
}

/**
 * Las devoluciones como "ventas en negativo", para que los reportes las resten el día que se hicieron (lo cobrado,
 * por medio de pago, por hora, lo más vendido y la ganancia). Llevan `devolucion` con su id: no cuentan como una
 * venta más (ni en la cantidad de ventas ni en el ticket promedio). Las de una venta que después se anuló no
 * cuentan: la venta tampoco.
 */
export function comoVentas(devoluciones: Devolucion[]): Venta[] {
  return devoluciones
    .filter((d) => !d.ventaAnulada)
    .map((d) => {
      const bruto = plata(d.items.reduce((t, i) => t + i.cantidad * i.precioUnitario, 0));
      return {
        id: -d.id,
        numero: d.ventaNumero,
        comercioId: d.comercioId,
        cajaId: d.cajaId,
        fecha: d.fecha,
        items: d.items.map((i) => ({ productoId: i.productoId, nombre: i.nombre, categoria: i.categoria, cantidad: -i.cantidad, precioUnitario: i.precioUnitario, costoUnitario: i.costoUnitario })),
        subtotal: -bruto,
        descuento: -plata(bruto - d.monto),
        total: -d.monto,
        medioPago: d.medioPago,
        vendidoPor: d.hechaPor,
        devolucion: d.id,
      };
    });
}

/** Lo que salió de la caja en efectivo por devoluciones (todas las de esa caja, o solo las de un tramo). */
export function efectivoDevuelto(devoluciones: Devolucion[]) {
  return devoluciones.filter((d) => d.medioPago === "efectivo").reduce((t, d) => t + d.monto, 0);
}
