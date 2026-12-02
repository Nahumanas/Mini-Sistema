import type { Venta } from "./tipos";

/** Las ventas que el jefe tiene que mirar (cobradas sin internet con algo que no cuadró), la más vieja primero. */
export function ventasParaRevisar(ventas: Venta[], comercioId: number): Venta[] {
  return ventas.filter((v) => v.comercioId === comercioId && v.revisar && !v.anulada).sort((a, b) => a.fecha.localeCompare(b.fecha));
}

const plata = (texto: string) => `$ ${Number(texto).toLocaleString("es-AR", { minimumFractionDigits: 0, maximumFractionDigits: 2 })}`;

/** Por qué quedó para revisar, en palabras. Sale de lo que anotó el servidor al guardarla. */
export function motivosParaRevisar(venta: Venta): string[] {
  const motivos: string[] = [];
  for (const d of venta.diferencias ?? []) {
    if ("productoId" in d) {
      const nombre = venta.items.find((i) => i.productoId === d.productoId)?.nombre ?? "Un producto";
      motivos.push(`${nombre} se cobró ${plata(d.cobrado)}, pero en Stock vale ${plata(d.precioActual)}.`);
    } else {
      motivos.push(`Se hizo un descuento de ${plata(d.descuento)}, pero según las promos correspondían ${plata(d.segunPromos)}.`);
    }
  }
  const borrados = venta.items.filter((i) => i.productoId == null);
  if (borrados.length) motivos.push(`Se vendió algo que ya no está en Stock: ${borrados.map((i) => i.nombre).join(", ")}.`);
  if (!motivos.length) {
    // Lo único que queda: la hora (la compu tenía la hora adelantada, o la venta tardó más de una semana en llegar)
    motivos.push("La hora de la compu no cuadra: tenía la hora adelantada o la venta tardó más de una semana en llegar.");
  }
  return motivos;
}
