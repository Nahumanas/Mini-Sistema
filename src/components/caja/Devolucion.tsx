"use client";

import { useEffect, useState } from "react";
import { ArrowLeft, RefreshCw, Undo2 } from "lucide-react";
import { api } from "@/lib/api";
import { estadoDevolucion, loQueQuedaDeLaVenta, montoDevolucion } from "@/lib/devoluciones";
import { numeroFactura } from "@/lib/factura";
import { ddmm, hora, hoy } from "@/lib/fechas";
import { MEDIOS_DE_PAGO, type MedioDePago, medioEnFrase, pesos } from "@/lib/formato";
import type { DestinoDevuelto, Devolucion as DevolucionHecha, Venta } from "@/lib/tipos";
import { useSesion } from "@/store/comercio";
import { anotarEstadoFactura, useDatos } from "@/store/datos";
import { useInterfaz } from "@/store/interfaz";
import { useSinInternet } from "@/store/nube";
import { Boton, Campo, Chip, claseInput } from "../ui/base";
import { Dialogo } from "../ui/Dialogo";

// La devolución de una venta (solo el jefe): el cliente trae lo que compró y se le devuelve la plata.
// Lo que vuelve en buen estado entra al stock; lo roto o vencido se descarta (queda como un retiro, a lo que costó).
// La plata sale de la caja de HOY, aunque la venta sea de otro día: así no se toca una caja que ya se cerró.
// La cuenta que vale es la de la API (servidor/app/rutas/devoluciones.py); acá se muestra antes de confirmar.

const DESTINOS: { valor: DestinoDevuelto; texto: string }[] = [
  { valor: "stock", texto: "Vuelve al stock" },
  { valor: "roto", texto: "Se descarta: roto" },
  { valor: "vencido", texto: "Se descarta: vencido" },
];

const AYUDA_MEDIO: Record<MedioDePago, string> = {
  efectivo: "Sale del cajón: la caja de hoy lo resta del efectivo que tiene que haber.",
  debito: "Se devuelve desde el posnet: no sale efectivo del cajón.",
  credito: "Se devuelve desde el posnet: no sale efectivo del cajón.",
  transferencia: "Le hacés la transferencia de vuelta: no sale efectivo del cajón.",
  mercadopago: "Devolvelo desde la app de MP: Mantenete solo lo anota.",
};

/** Las ventas de ese comercio que todavía tienen algo para devolver, de la más nueva a la más vieja. */
export function ventasParaDevolver(ventas: Venta[], devoluciones: DevolucionHecha[], comercioId: number) {
  return ventas
    .filter((v) => v.comercioId === comercioId && !v.anulada && !v.provisorio && v.items.some((i) => i.productoId > 0))
    .filter((v) => estadoDevolucion(v, devoluciones) !== "entera")
    .sort((a, b) => b.fecha.localeCompare(a.fecha) || b.id - a.id);
}

/** El botón de la Caja que abre la devolución. Solo lo ve el jefe (la API también lo controla). */
export function BotonDevolucion({ comercioId }: { comercioId: number }) {
  const [abierta, setAbierta] = useState(false);
  const sinInternet = useSinInternet();
  return (
    <>
      <button
        onClick={() => setAbierta(true)}
        disabled={sinInternet}
        title={sinInternet ? "Necesita internet" : undefined}
        className="inline-flex min-h-11 items-center gap-1.5 rounded-md border border-borde bg-superficie px-3.5 text-[15px] hover:bg-superficie-suave disabled:cursor-not-allowed disabled:opacity-40"
      >
        <Undo2 className="size-3.5" />
        Devolución
      </button>
      {abierta && <DialogoDevolucion comercioId={comercioId} alCerrar={() => setAbierta(false)} />}
    </>
  );
}

export function DialogoDevolucion({ comercioId, alCerrar }: { comercioId: number; alCerrar: () => void }) {
  const { ventas, devoluciones } = useDatos();
  const [ventaId, setVentaId] = useState<number | null>(null);
  const venta = ventas.find((v) => v.id === ventaId) ?? null;
  return venta ? (
    <FormularioDevolucion venta={venta} alVolver={() => setVentaId(null)} alCerrar={alCerrar} />
  ) : (
    <ElegirVenta lista={ventasParaDevolver(ventas, devoluciones, comercioId)} devoluciones={devoluciones} alElegir={setVentaId} alCerrar={alCerrar} />
  );
}

function ElegirVenta({ lista, devoluciones, alElegir, alCerrar }: { lista: Venta[]; devoluciones: DevolucionHecha[]; alElegir: (id: number) => void; alCerrar: () => void }) {
  const [numero, setNumero] = useState("");
  const buscado = numero.trim();
  const encontradas = (buscado ? lista.filter((v) => String(v.numero).startsWith(buscado)) : lista).slice(0, 8);
  return (
    <Dialogo
      titulo="Devolución"
      descripcion="Buscá la venta por el número del ticket. La plata sale de la caja de hoy, aunque la venta sea de otro día."
      alCerrar={alCerrar}
      pie={<Boton onClick={alCerrar}>Cancelar</Boton>}
    >
      <div className="flex flex-col gap-4">
        <Campo etiqueta="N° de venta">
          <input id="devolucion-numero" inputMode="numeric" value={numero} onChange={(e) => setNumero(e.target.value.replace(/\D/g, ""))} placeholder="Ej.: 152" className={`${claseInput} numeros`} />
        </Campo>
        {encontradas.length ? (
          <ul className="flex flex-col gap-2">
            {encontradas.map((v) => (
              <li key={v.id}>
                <button onClick={() => alElegir(v.id)} className="flex w-full flex-col gap-0.5 rounded-md border border-borde px-3 py-2.5 text-left hover:bg-superficie-suave">
                  <span className="numeros flex flex-wrap items-center gap-x-2 gap-y-1 text-[15px]">
                    <b>N° {v.numero}</b>
                    <span className="text-texto-suave">
                      {v.fecha.slice(0, 10) === hoy() ? "hoy" : ddmm(v.fecha)} {hora(v.fecha)} · {pesos(v.total)} · {MEDIOS_DE_PAGO[v.medioPago]}
                    </span>
                    {estadoDevolucion(v, devoluciones) === "parcial" && <Chip tono="amarillo">Parcialmente devuelta</Chip>}
                  </span>
                  <span className="truncate text-sm text-texto-suave">{v.items.map((i) => `${i.cantidad} x ${i.nombre}`).join(", ")}</span>
                </button>
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-sm text-texto-suave">
            {buscado ? `No hay una venta N° ${buscado} con algo para devolver.` : "Todavía no hay ventas para devolver."} Las anuladas, las ya devueltas enteras y las cuotas del gimnasio no aparecen.
          </p>
        )}
      </div>
    </Dialogo>
  );
}

const SIN_RESPUESTA = new Set(["pendiente", "enviando"]);

/**
 * Cómo está la factura de la venta, preguntado de nuevo al servidor si el navegador la tenía sin respuesta de ARCA
 * (la Caja deja de mirar al minuto, y una venta de antes trae el estado de cuando se cargó). Si no se puede preguntar,
 * queda lo que se sabía: la que decide es la API.
 */
function useFacturaAlDia(factura: Venta["factura"]) {
  const [estado, setEstado] = useState(factura?.estado);
  const [mirando, setMirando] = useState(Boolean(factura && SIN_RESPUESTA.has(factura.estado)));
  const id = factura?.id;
  const sinRespuestaAlAbrir = Boolean(factura && SIN_RESPUESTA.has(factura.estado));
  /** Pregunta al servidor; los cambios de estado van recién con la respuesta (nunca de una dentro del efecto). */
  const preguntar = (facturaId: number, sigue: () => boolean) =>
    api.factura(facturaId).then(
      (f) => {
        if (!sigue()) return;
        setEstado(f.estado);
        anotarEstadoFactura(f.id, f.estado);
        setMirando(false);
      },
      () => sigue() && setMirando(false), // sin internet o el servidor ocupado: queda lo que se sabía
    );
  useEffect(() => {
    if (id == null || !sinRespuestaAlAbrir) return;
    let vigente = true;
    void preguntar(id, () => vigente);
    return () => {
      vigente = false;
    };
    // solo al abrir la venta: después se vuelve a mirar con el botón
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id]);
  function mirar() {
    if (id == null) return;
    setMirando(true);
    void preguntar(id, () => true);
  }
  return { estado, mirando, mirar };
}

function FormularioDevolucion({ venta, alVolver, alCerrar }: { venta: Venta; alVolver: () => void; alCerrar: () => void }) {
  const { devoluciones, cajas, devolverVenta } = useDatos();
  const quien = useSesion((s) => s.sesion?.nombre ?? "");
  const avisar = useInterfaz((s) => s.avisar);
  const [cantidades, setCantidades] = useState<Record<number, string>>({});
  const [destinos, setDestinos] = useState<Record<number, DestinoDevuelto>>({});
  const [medio, setMedio] = useState<MedioDePago>(venta.medioPago);
  const [motivo, setMotivo] = useState("");
  const [error, setError] = useState("");
  const [enviando, setEnviando] = useState(false);
  const factura = useFacturaAlDia(venta.factura);

  const queda = loQueQuedaDeLaVenta(venta, devoluciones);
  const renglones = queda.renglones.filter((r) => r.item.productoId > 0);
  const elegidas: Record<number, number> = {};
  for (const r of renglones) {
    const n = Number((cantidades[r.renglon] ?? "").replace(",", "."));
    if (n > 0) elegidas[r.renglon] = n;
  }
  const pasada = renglones.find((r) => (elegidas[r.renglon] ?? 0) > r.queda);
  const monto = pasada ? 0 : montoDevolucion(venta, devoluciones, elegidas);
  const yaDevuelto = queda.devueltas.reduce((t, d) => t + d.monto, 0);

  // Lo que la API frena igual, avisado antes de que el jefe llene todo
  const caja = cajas.find((c) => c.comercioId === venta.comercioId && !c.cerrada);
  const sinRespuesta = Boolean(factura.estado && SIN_RESPUESTA.has(factura.estado));
  const freno = !caja
    ? "La caja está cerrada. Abrila para hacer la devolución: la plata sale de la caja de hoy."
    : caja.abierta.slice(0, 10) !== hoy()
      ? `La caja abierta es del ${ddmm(caja.abierta)}. Cerrala y abrí la de hoy para hacer la devolución (se cuenta el día que se devuelve).`
      : sinRespuesta && !factura.mirando
        ? "La factura de esta venta todavía no tiene respuesta de ARCA. Esperá a que salga (o reintentala desde Facturas) y después hacé la devolución."
        : null;

  function todo() {
    setCantidades(Object.fromEntries(renglones.map((r) => [r.renglon, String(r.queda)])));
    setError("");
  }

  async function confirmar(e?: React.FormEvent) {
    e?.preventDefault();
    if (enviando || freno || factura.mirando) return;
    setError("");
    if (!Object.keys(elegidas).length) return setError("Escribí cuánto devuelve de cada producto.");
    if (pasada) return setError(pasada.queda ? `De ${pasada.item.nombre} quedan ${pasada.queda} para devolver.` : `${pasada.item.nombre} ya se devolvió entero.`);
    if (!motivo.trim()) return setError("Escribí el motivo: es lo que explica la devolución más adelante.");
    setEnviando(true);
    try {
      const items = Object.entries(elegidas).map(([renglon, cantidad]) => ({ renglon: Number(renglon), cantidad, destino: destinos[Number(renglon)] ?? "stock" }));
      const { devolucion, notaCredito } = await devolverVenta(venta.id, { items, medioPago: medio, motivo, hechaPor: quien || "Jefe" });
      const cuanto = `${pesos(devolucion.monto)} en ${medioEnFrase(devolucion.medioPago)}`;
      // Si la venta tenía factura de ARCA, salió sola la nota de crédito por lo devuelto (o quedó para reintentar)
      if (notaCredito?.estado === "autorizada") avisar(`Devolución guardada (${cuanto}). ARCA autorizó la ${numeroFactura(notaCredito)}.`);
      else if (notaCredito) avisar(`Devolución guardada (${cuanto}), pero la nota de crédito no salió todavía: ${notaCredito.errorMensaje || "reintentala desde Facturas"}.`, "error");
      else avisar(`Devolución guardada: ${cuanto}.`);
      alCerrar();
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setEnviando(false);
    }
  }

  return (
    <Dialogo
      titulo={`Devolución de la venta N° ${venta.numero}`}
      descripcion={
        <>
          {ddmm(venta.fecha)} a las {hora(venta.fecha)} · {pesos(venta.total)} · {MEDIOS_DE_PAGO[venta.medioPago]}
          {yaDevuelto > 0 && <> · ya se devolvieron {pesos(yaDevuelto)}</>}
        </>
      }
      alCerrar={alCerrar}
      pie={
        <>
          <Boton onClick={alVolver} icono={ArrowLeft} className="mr-auto">
            Otra venta
          </Boton>
          <Boton variante="primario" icono={Undo2} data-principal onClick={() => confirmar()} disabled={enviando || Boolean(freno) || factura.mirando || monto <= 0 || !motivo.trim()}>
            {enviando ? "Guardando…" : monto > 0 ? `Devolver ${pesos(monto)}` : "Devolver"}
          </Boton>
        </>
      }
    >
      <form onSubmit={confirmar} className="flex flex-col gap-4">
        {factura.mirando && sinRespuesta && <p className="text-sm text-texto-suave">Revisando cómo está la factura con ARCA…</p>}
        {freno && (
          <div className="flex flex-col gap-2 rounded-md border border-amber-400/50 bg-amber-400/10 p-3 text-[15px]">
            <p>{freno}</p>
            {sinRespuesta && (
              <button type="button" onClick={factura.mirar} className="inline-flex w-fit items-center gap-1.5 text-sm font-medium text-primary hover:underline">
                <RefreshCw className="size-3.5" />
                Volver a mirar
              </button>
            )}
          </div>
        )}

        <div className="flex flex-col gap-3">
          <div className="flex items-center justify-between gap-3">
            <h3 className="font-medium">¿Qué devuelve?</h3>
            <button type="button" onClick={todo} className="text-sm text-primary hover:underline">
              Devuelve todo
            </button>
          </div>
          {renglones.map((r) => (
            <div key={r.renglon} className="flex flex-col gap-2 rounded-md border border-borde p-3">
              <p className="flex flex-wrap justify-between gap-x-3 text-[15px]">
                <span className="font-medium">{r.item.nombre}</span>
                <span className="numeros text-sm text-texto-suave">
                  {r.queda === r.item.cantidad ? `llevó ${r.item.cantidad}` : r.queda ? `quedan ${r.queda} de ${r.item.cantidad}` : "ya se devolvió"} · {pesos(r.item.precioUnitario)} c/u
                </span>
              </p>
              {r.queda > 0 && (
                <div className="flex gap-2">
                  {/* claseInput ya trae w-full: el ancho fijo va en una caja alrededor */}
                  <div className="w-24 shrink-0">
                    <input
                      id={`devuelve-${r.renglon}`}
                      aria-label={`Cuánto devuelve de ${r.item.nombre}`}
                      type="number"
                      min={0}
                      max={r.queda}
                      step={Number.isInteger(r.item.cantidad) ? 1 : "any"}
                      inputMode="decimal"
                      placeholder="0"
                      value={cantidades[r.renglon] ?? ""}
                      onChange={(e) => setCantidades((c) => ({ ...c, [r.renglon]: e.target.value }))}
                      className={`${claseInput} numeros`}
                    />
                  </div>
                  <select
                    aria-label={`Qué pasa con ${r.item.nombre}`}
                    value={destinos[r.renglon] ?? "stock"}
                    onChange={(e) => setDestinos((d) => ({ ...d, [r.renglon]: e.target.value as DestinoDevuelto }))}
                    className={`${claseInput} min-w-0 flex-1`}
                  >
                    {DESTINOS.map((d) => (
                      <option key={d.valor} value={d.valor}>
                        {d.texto}
                      </option>
                    ))}
                  </select>
                </div>
              )}
            </div>
          ))}
          <p className="text-sm text-texto-suave">Lo que se descarta no vuelve al stock: queda anotado como mercadería tirada o vencida, a lo que costó.</p>
        </div>

        <Campo etiqueta="¿Cómo le devolvés la plata?" ayuda={AYUDA_MEDIO[medio]}>
          <select id="devolucion-medio" value={medio} onChange={(e) => setMedio(e.target.value as MedioDePago)} className={claseInput}>
            {(Object.keys(MEDIOS_DE_PAGO) as MedioDePago[]).map((m) => (
              <option key={m} value={m}>
                {MEDIOS_DE_PAGO[m]}
                {m === venta.medioPago ? " (como pagó)" : ""}
              </option>
            ))}
          </select>
        </Campo>

        <Campo etiqueta="Motivo (obligatorio)">
          <input id="devolucion-motivo" value={motivo} onChange={(e) => setMotivo(e.target.value)} maxLength={200} placeholder="Ej.: vino fallado, se equivocó de talle" className={claseInput} />
        </Campo>

        <div className="numeros flex items-baseline justify-between gap-3 border-t border-borde pt-3">
          <span className="text-texto-suave">Le devolvés</span>
          <span className="text-xl font-semibold">{pesos(monto)}</span>
        </div>
        {factura.estado === "autorizada" && monto > 0 && <p className="-mt-2 text-sm text-texto-suave">La venta tiene factura: sale sola la nota de crédito por lo devuelto.</p>}
        {venta.descuento > 0 && monto > 0 && <p className="-mt-2 text-sm text-texto-suave">Con el mismo descuento que tuvo la venta.</p>}
        {error && <p className="text-sm text-peligro">{error}</p>}
      </form>
    </Dialogo>
  );
}
