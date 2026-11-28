// Plata en pesos argentinos, sin centavos: 33220 → "$ 33.220"
const PESOS = new Intl.NumberFormat("es-AR", { maximumFractionDigits: 0 });

export function pesos(valor: number) {
  return `$ ${PESOS.format(Math.round(valor))}`;
}

export const MEDIOS_DE_PAGO = {
  efectivo: "Efectivo",
  debito: "Débito",
  credito: "Crédito",
  transferencia: "Transferencia / QR",
  // El QR de Mercado Pago que arma Mantenete (la venta se guarda sola cuando el cliente paga). Etapa 8.
  mercadopago: "Mercado Pago",
} as const;

export type MedioDePago = keyof typeof MEDIOS_DE_PAGO;

/** El medio dentro de una frase ("$ 500 en efectivo"): en minúscula, salvo Mercado Pago, que es un nombre. */
export const medioEnFrase = (m: MedioDePago) => (m === "mercadopago" ? MEDIOS_DE_PAGO[m] : MEDIOS_DE_PAGO[m].toLowerCase());

/** Los medios que no se pueden cobrar sin internet (hay que confirmar el pago con alguien de afuera). */
export const NECESITAN_INTERNET: ReadonlySet<MedioDePago> = new Set(["debito", "credito", "transferencia", "mercadopago"]);

/** Para buscar sin mayúsculas ni tildes: "cano" encuentra "Caño PVC". */
export function normalizar(texto: string) {
  return texto.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase().trim();
}
