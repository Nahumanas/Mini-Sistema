import { describe, expect, it } from "vitest";
import type { CopiaDelMes } from "@/lib/api";
import { lineaDeTiempo, turnoEnCurso, ventasDelTramo } from "@/lib/caja";
import { porMedio, rankingProductos, resumen, ventasEntre } from "@/lib/calculos";
import { juntarMeses, resumenDeLaCopia } from "@/lib/copia-datos";
import { comoVentas, estadoDevolucion, loQueQuedaDeLaVenta, montoDevolucion } from "@/lib/devoluciones";
import type { Devolucion, Venta } from "@/lib/tipos";
import { caja, item, relevo, venta } from "./ayuda";

// Las devoluciones: cuánto queda por devolver, cuánta plata es, y que los reportes y la caja las resten
// (el día que se hicieron, desde la caja de ese día). La cuenta que vale es la de la API; acá, la que se muestra.

/** Una devolución de los renglones de la venta (renglón → cantidad), con la plata ya calculada. */
function devolucion(v: Venta, id: number, cantidades: Record<number, number>, extra: Partial<Devolucion> = {}): Devolucion {
  return {
    id,
    comercioId: v.comercioId,
    ventaId: v.id,
    ventaNumero: v.numero,
    ventaAnulada: false,
    cajaId: 1,
    fecha: "2026-10-21T10:00",
    medioPago: v.medioPago,
    hechaPor: "Jefe",
    monto: 0,
    motivo: "vino fallado",
    items: Object.entries(cantidades).map(([renglon, cantidad]) => {
      const i = v.items[Number(renglon)];
      return { renglon: Number(renglon), productoId: i.productoId, nombre: i.nombre, cantidad, precioUnitario: i.precioUnitario, costoUnitario: i.costoUnitario, destino: "stock" as const };
    }),
    ...extra,
  };
}

/** Hace las devoluciones una atrás de otra, calculando la plata de cada una con lo que quedaba. */
function enCadena(v: Venta, pasos: Record<number, number>[]) {
  const hechas: Devolucion[] = [];
  for (const [n, cantidades] of pasos.entries()) hechas.push(devolucion(v, n + 1, cantidades, { monto: montoDevolucion(v, hechas, cantidades) }));
  return hechas;
}

describe("lo que queda de la venta", () => {
  const v = venta({ id: 1, items: [item(1, 3, 1000), item(2, 1, 500), item(-7, 1, 9000)] }); // la última es una cuota del gimnasio

  it("resta lo devuelto por renglón; la cuota del gimnasio no se devuelve", () => {
    const q = loQueQuedaDeLaVenta(v, [devolucion(v, 1, { 0: 2 }, { monto: 2000 })]);
    expect(q.renglones.map((r) => r.queda)).toEqual([1, 1, 0]);
    expect(q.plata).toBe(v.total - 2000);
  });

  it("sin devoluciones no tiene estado; con una parte, parcial; con todo, entera", () => {
    const solo = venta({ id: 2, items: [item(1, 2, 1000), item(2, 1, 500)] });
    expect(estadoDevolucion(solo, [])).toBeNull();
    expect(estadoDevolucion(solo, [devolucion(solo, 1, { 0: 1 })])).toBe("parcial");
    expect(estadoDevolucion(solo, [devolucion(solo, 1, { 0: 1 }), devolucion(solo, 2, { 0: 1, 1: 1 })])).toBe("entera");
  });

  it("solo cuentan las devoluciones de esa venta", () => {
    const otra = venta({ id: 9 });
    expect(loQueQuedaDeLaVenta(v, [devolucion(otra, 1, { 0: 1 }, { monto: 1000 })]).plata).toBe(v.total);
  });
});

describe("la plata de la devolución", () => {
  it("lleva el mismo descuento que tuvo la venta, en proporción", () => {
    // 2 x 1000 + 1 x 500 = 2500, con 10 % de descuento = 2250
    const v = venta({ id: 1, items: [item(1, 2, 1000), item(2, 1, 500)], descuento: 250, total: 2250 });
    expect(montoDevolucion(v, [], { 0: 1 })).toBe(900);
    expect(montoDevolucion(v, [], { 1: 1 })).toBe(450);
  });

  it("la última devolución es justo lo que queda: los centavos no dejan un resto suelto", () => {
    // 3 x 30 = 90 con 1 centavo de descuento = 89,99: de a una dan 30 + 30 + 29,99
    const v = venta({ id: 1, items: [item(1, 3, 30)], descuento: 0.01, total: 89.99 });
    const hechas = enCadena(v, [{ 0: 1 }, { 0: 1 }, { 0: 1 }]);
    expect(hechas.map((d) => d.monto)).toEqual([30, 30, 29.99]);
    expect(Math.round(hechas.reduce((t, d) => t + d.monto, 0) * 100)).toBe(8999);
    expect(loQueQuedaDeLaVenta(v, hechas).plata).toBe(0);
  });

  it("nada elegido o nada que quede: 0", () => {
    const v = venta({ id: 1 });
    expect(montoDevolucion(v, [], {})).toBe(0);
    expect(montoDevolucion(v, [devolucion(v, 1, { 0: 1 }, { monto: 1000 })], { 0: 1 })).toBe(0);
  });
});

describe("los reportes restan lo devuelto el día que se devolvió", () => {
  const v = venta({ id: 1, fecha: "2026-10-20T10:00", items: [item(1, 2, 1000, { costoUnitario: 600 })], medioPago: "efectivo" }); // 2000
  const d = devolucion(v, 1, { 0: 1 }, { fecha: "2026-10-21T09:00", monto: 1000, medioPago: "debito" });

  it("el día de la venta no cambia; el de la devolución resta (y no cuenta como una venta más)", () => {
    expect(resumen(ventasEntre([v], "2026-10-20", "2026-10-20", [1], [d])).total).toBe(2000);
    const otroDia = resumen(ventasEntre([v], "2026-10-21", "2026-10-21", [1], [d]));
    expect(otroDia).toMatchObject({ total: -1000, cantidad: 0, devuelto: 1000, ganancia: -400 });
    const todo = resumen(ventasEntre([v], "2026-10-20", "2026-10-21", [1], [d]));
    expect(todo).toMatchObject({ total: 1000, cantidad: 1, ticketPromedio: 1000, unidades: 1, ganancia: 400, devuelto: 1000 });
  });

  it("lo más vendido y los medios de pago, netos", () => {
    const todo = ventasEntre([v], "2026-10-20", "2026-10-21", [1], [d]);
    expect(rankingProductos(todo)[0]).toMatchObject({ productoId: 1, unidades: 1, total: 1000 });
    // pagó en efectivo y se le devolvió por débito: efectivo 2000 y débito −1000 (no aparece: no suma)
    expect(porMedio(todo).map((m) => [m.medio, m.monto])).toEqual([["efectivo", 2000]]);
  });

  it("la devolución de una venta que después se anuló no cuenta (la venta tampoco)", () => {
    const anulada = { ...v, anulada: "2026-10-22T08:00" };
    expect(comoVentas([{ ...d, ventaAnulada: true }])).toEqual([]);
    expect(resumen(ventasEntre([anulada], "2026-10-20", "2026-10-22", [1], [{ ...d, ventaAnulada: true }])).total).toBe(0);
  });

  it("solo los comercios elegidos", () => {
    const deOtro = { ...d, id: 2, comercioId: 2 };
    expect(resumen(ventasEntre([], "2026-10-21", "2026-10-21", [1], [deOtro])).devuelto).toBe(0);
  });
});

describe("la caja resta lo devuelto desde ella", () => {
  const v = venta({ id: 1, fecha: "2026-10-20T09:00", total: 3000, subtotal: 3000, items: [item(1, 3, 1000)] });
  const enEfectivo = devolucion(v, 1, { 0: 1 }, { fecha: "2026-10-20T11:00", monto: 1000, medioPago: "efectivo" });
  const porDebito = devolucion(v, 2, { 0: 1 }, { fecha: "2026-10-20T12:00", monto: 1000, medioPago: "debito" });

  it("en efectivo baja lo que tiene que haber; por débito solo baja lo cobrado", () => {
    const t = turnoEnCurso(caja(), [v], [], [enEfectivo, porDebito]);
    expect(t).toMatchObject({ total: 1000, devuelto: 2000, devoluciones: 2, efectivo: 2000, efectivoDevuelto: 1000, esperado: 7000, cantidad: 1 });
  });

  it("las devoluciones de otra caja no se tocan", () => {
    const t = ventasDelTramo([v], 1, null, null, [{ ...enEfectivo, cajaId: 2 }]);
    expect(t.efectivo).toBe(3000);
    expect(t.devuelto).toBe(0);
  });

  it("cada relevo se queda con las devoluciones hasta la suya (ultimaDevolucionId)", () => {
    const r = relevo({ id: 10, fecha: "2026-10-20T11:30", contado: 7000, ultimaVentaId: 1, ultimaDevolucionId: 1 });
    const antes = ventasDelTramo([v], 1, null, r, [enEfectivo, porDebito]);
    const despues = ventasDelTramo([v], 1, r, null, [enEfectivo, porDebito]);
    expect([antes.efectivoDevuelto, antes.devoluciones]).toEqual([1000, 1]);
    expect([despues.devuelto, despues.efectivoDevuelto, despues.devoluciones]).toEqual([1000, 0, 1]);
    expect(despues.ultimaDevolucionId).toBe(2);
    // Un relevo viejo (sin ultimaDevolucionId) cuenta como 0: las devoluciones son del turno que sigue
    const viejo = relevo({ id: 11, fecha: "2026-10-20T11:30", contado: 8000, ultimaVentaId: 1 });
    expect(ventasDelTramo([v], 1, viejo, null, [enEfectivo]).devoluciones).toBe(1);
  });

  it("la línea de tiempo muestra lo devuelto en cada tramo", () => {
    const c = caja({ cerrada: "2026-10-20T21:00", efectivoEsperado: 7000, efectivoContado: 7000 });
    const cierre = lineaDeTiempo(c, [v], [], [], [enEfectivo]).at(-1);
    expect(cierre).toMatchObject({ tipo: "cierre", total: 2000, devuelto: 1000, devoluciones: 1, esperado: 7000, diferencia: 0 });
  });
});

describe("Descargar mis datos resta lo devuelto", () => {
  it("ventas, costo de lo vendido y medios de pago, netos", () => {
    const v = venta({ id: 1, items: [item(1, 2, 1000, { costoUnitario: 600 })] }); // 2000, costó 1200
    const d = devolucion(v, 1, { 0: 1 }, { monto: 1000 });
    const mes: CopiaDelMes = {
      mes: "2026-10", comercios: [], cajas: [], relevos: [], ajustes: [], ventas: [v], devoluciones: [d, { ...d, id: 2, ventaAnulada: true }],
      compras: [], gastos: [], retiros: [], cuotas: [], reservas: [], facturas: [],
    };
    const r = resumenDeLaCopia(juntarMeses([mes]));
    expect(r).toMatchObject({ ventas: 1000, costoVendido: 600, bruto: 400, devuelto: 1000, devoluciones: 1, cantidadVentas: 1 });
    expect(r.porMedio).toEqual([{ medio: "Efectivo", monto: 1000 }]);
  });
});

describe("la factura de la venta, al día", () => {
  it("lo que contestó ARCA queda en la venta del navegador (la Devolución ya no la frena)", async () => {
    const { anotarEstadoFactura, useDatos } = await import("@/store/datos");
    const conFactura = venta({ id: 70, factura: { id: 900, estado: "pendiente" } });
    const otra = venta({ id: 71, factura: { id: 901, estado: "pendiente" } });
    useDatos.setState({ ventas: [conFactura, otra] });
    anotarEstadoFactura(900, "autorizada");
    expect(useDatos.getState().ventas.map((v) => v.factura?.estado)).toEqual(["autorizada", "pendiente"]);
    // Si ya estaba así, no se toca la lista (no se redibuja la pantalla de gusto)
    const antes = useDatos.getState().ventas;
    anotarEstadoFactura(900, "autorizada");
    expect(useDatos.getState().ventas).toBe(antes);
  });
});
