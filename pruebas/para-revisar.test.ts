import { describe, expect, it } from "vitest";
import { motivosParaRevisar, ventasParaRevisar } from "@/lib/para-revisar";
import type { Venta } from "@/lib/tipos";

const venta = (cambios: Partial<Venta>): Venta => ({
  id: 1, numero: 1, comercioId: 1, cajaId: 1, fecha: "2026-12-02T10:00:00", subtotal: 3000, descuento: 0, total: 3000,
  medioPago: "efectivo", vendidoPor: "Martina", items: [{ productoId: 7, nombre: "Alfajor", cantidad: 2, precioUnitario: 1500 }],
  ...cambios,
});

describe("ventas para revisar", () => {
  it("solo las marcadas, de ese comercio y sin anular, la más vieja primero", () => {
    const ventas = [
      venta({ id: 1, revisar: true, fecha: "2026-12-02T10:00:00" }),
      venta({ id: 2, revisar: true, fecha: "2026-12-01T10:00:00" }),
      venta({ id: 3, revisar: false }),
      venta({ id: 4, revisar: true, comercioId: 2 }),
      venta({ id: 5, revisar: true, anulada: "2026-12-02T11:00:00" }),
    ];
    expect(ventasParaRevisar(ventas, 1).map((v) => v.id)).toEqual([2, 1]);
  });

  it("explica cada motivo en palabras", () => {
    const motivos = motivosParaRevisar(venta({
      diferencias: [
        { productoId: 7, cobrado: "1400.00", precioActual: "1500.00" },
        { descuento: "2900.00", segunPromos: "0", promosDeLaCompu: [{ nombre: "Inventada", monto: 2900 }] },
      ],
    }));
    expect(motivos).toEqual([
      "Alfajor se cobró $ 1.400, pero en Stock vale $ 1.500.",
      "Se hizo un descuento de $ 2.900, pero según las promos correspondían $ 0.",
    ]);
    expect(motivosParaRevisar(venta({ diferencias: [] }))[0]).toContain("hora");
  });
});
