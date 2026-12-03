"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { ArrowLeft, ArrowRight, BarChart3, CalendarDays, Check, ClipboardList, CreditCard, DoorOpen, KeyRound, Package, Receipt, TriangleAlert, Users, Wallet } from "lucide-react";
import { cambio, conStockBajo, porDia, rango, rankingProductos, resumen, tandasVencidas, ventasEntre } from "@/lib/calculos";
import { ddmm, diaDeLaSemana, hora, hoy, sumarDias } from "@/lib/fechas";
import { pesos } from "@/lib/formato";
import { plural, reglasDe, resumenSocios } from "@/lib/gimnasio";
import { motivosParaRevisar, ventasParaRevisar } from "@/lib/para-revisar";
import type { Comercio } from "@/lib/tipos";
import { useComercioActivo, useSesion } from "@/store/comercio";
import { useDatos } from "@/store/datos";
import { useIntentar } from "@/store/interfaz";
import { ICONO_RUBRO, RUBROS } from "../layout/Topbar";
import { Boton, Chip, Encabezado, Kpi, Tarjeta } from "../ui/base";
import { GraficoArea } from "../ui/Graficos";

const ATAJOS = [
  { titulo: "Caja", ruta: "/caja", icono: Wallet },
  { titulo: "Compras", ruta: "/compras", icono: Package },
  { titulo: "Gastos", ruta: "/gastos", icono: Receipt },
  { titulo: "Panel del día", ruta: "/panel-del-dia", icono: BarChart3 },
  { titulo: "Stock", ruta: "/stock", icono: ClipboardList },
];

// La pantalla de entrada del jefe. Con "Todos mis comercios": una tarjeta por comercio y los números
// de todos juntos. Con un comercio elegido (arriba a la derecha o tocando su tarjeta): el tablero de ese comercio.
export function Inicio() {
  const verTodos = useSesion((s) => s.verTodos);
  const comercios = useDatos((s) => s.comercios);
  const activo = useComercioActivo();
  return verTodos && comercios.length > 1 ? <VistaTodos /> : <VistaComercio comercio={activo} />;
}

const ATAJOS_GIMNASIO = [
  { titulo: "Ingreso por DNI", ruta: "/ingreso-dni", icono: DoorOpen },
  { titulo: "Socios", ruta: "/socios", icono: Users },
  { titulo: "Cuotas", ruta: "/cuotas", icono: CreditCard },
  { titulo: "Clases", ruta: "/clases", icono: CalendarDays },
  { titulo: "Caja", ruta: "/caja", icono: Wallet },
  { titulo: "Panel del día", ruta: "/panel-del-dia", icono: BarChart3 },
];

function Atajos({ gimnasio = false }: { gimnasio?: boolean }) {
  const atajos = gimnasio ? ATAJOS_GIMNASIO : ATAJOS;
  return (
    <nav aria-label="Atajos" className="flex flex-wrap gap-2">
      {atajos.map(({ titulo, ruta, icono: Icono }) => (
        <Link key={ruta} href={ruta} className="inline-flex items-center gap-2 rounded-md border border-borde bg-superficie px-3.5 py-2 text-[15px] hover:bg-superficie-suave">
          <Icono className="size-4 text-texto-suave" strokeWidth={1.75} />
          {titulo}
        </Link>
      ))}
    </nav>
  );
}

/** Los números de hoy, la semana y el mes de esos comercios, comparados con el período anterior. */
function useKpis(comercioIds: number[]) {
  const ventas = useDatos((s) => s.ventas);
  const devoluciones = useDatos((s) => s.devoluciones);
  return (["hoy", "semana", "mes"] as const).map((p) => {
    const r = rango(p);
    const actual = resumen(ventasEntre(ventas, r.desde, r.hasta, comercioIds, devoluciones));
    const antes = resumen(ventasEntre(ventas, r.antesDesde, r.antesHasta, comercioIds, devoluciones));
    return { nombre: r.nombre, ...actual, cambio: cambio(actual.total, antes.total) };
  });
}

function useUltimos30(comercioIds: number[]) {
  const ventas = useDatos((s) => s.ventas);
  const devoluciones = useDatos((s) => s.devoluciones);
  const fecha = hoy();
  const desde = sumarDias(fecha, -29);
  return porDia(ventasEntre(ventas, desde, fecha, comercioIds, devoluciones), desde, fecha).map((d) => ({ ...d, dia: ddmm(d.fecha) }));
}

/** Cuántos avisos tiene un comercio: stock bajo, mercadería vencida y (en un gimnasio) cómo están las cuotas. */
function useEstadoComercio(comercio: Comercio) {
  const { productos, lotes, socios, planes, reglasGimnasio, ventas } = useDatos();
  const bajo = conStockBajo(productos.filter((p) => p.comercioId === comercio.id)).length;
  const paraRevisar = ventasParaRevisar(ventas, comercio.id).length;
  const vencidas = tandasVencidas(lotes, comercio.id).reduce((s, l) => s + l.cantidad, 0);
  const gimnasio = comercio.rubro === "gimnasio" ? resumenSocios(socios, planes, comercio.id, hoy(), reglasDe(reglasGimnasio, comercio.id).diasAviso) : null;
  const vencenHoy = gimnasio ? socios.filter((s) => s.comercioId === comercio.id && s.activo && s.vence === hoy()).length : 0;
  return { bajo, vencidas, gimnasio, vencenHoy, paraRevisar };
}

/** Las insignias de los avisos de un comercio. Cada una lleva a su pantalla. */
function Insignias({ comercio, corto = false }: { comercio: Comercio; corto?: boolean }) {
  const router = useRouter();
  const elegir = useSesion((s) => s.elegir);
  const { bajo, vencidas, gimnasio, vencenHoy, paraRevisar } = useEstadoComercio(comercio);
  const irA = (ruta: string) => {
    elegir(comercio.id);
    router.push(ruta);
  };
  return (
    <>
      {gimnasio && gimnasio.activos > 0 && (
        <>
          <button onClick={() => irA("/socios")}>
            <Chip tono="verde">{corto ? `${gimnasio.alDia} al día` : plural(gimnasio.alDia, "socio al día", "socios al día")}</Chip>
          </button>
          {vencenHoy > 0 && (
            <button onClick={() => irA("/cuotas")}>
              <Chip tono="amarillo">{plural(vencenHoy, "vence", "vencen")} hoy</Chip>
            </button>
          )}
          {gimnasio.deben > 0 && (
            <button onClick={() => irA("/cuotas")}>
              <Chip tono="rojo">{plural(gimnasio.deben, "debe", "deben")}{corto ? "" : " la cuota"}</Chip>
            </button>
          )}
        </>
      )}
      {bajo > 0 && (
        <button onClick={() => irA("/stock?filtro=bajo")}>
          <Chip tono="amarillo">{bajo} {corto ? "" : bajo === 1 ? "producto " : "productos "}con stock bajo</Chip>
        </button>
      )}
      {vencidas > 0 && (
        <button onClick={() => irA("/vencimientos")}>
          <Chip tono="rojo">{vencidas} {corto ? "vencidas" : "unidades vencidas para retirar"}</Chip>
        </button>
      )}
      {paraRevisar > 0 && (
        <button onClick={() => irA("/inicio")}>
          <Chip tono="rojo">{corto ? `${paraRevisar} para revisar` : plural(paraRevisar, "venta para revisar", "ventas para revisar")}</Chip>
        </button>
      )}
    </>
  );
}

/** Los avisos sueltos (en las tarjetas de "Todos mis comercios"). */
function Alertas({ comercio }: { comercio: Comercio }) {
  const { bajo, vencidas, gimnasio, paraRevisar } = useEstadoComercio(comercio);
  if (!bajo && !vencidas && !gimnasio?.activos && !paraRevisar) return null;
  return (
    <div className="relative z-10 flex flex-wrap gap-2">
      <Insignias comercio={comercio} />
    </div>
  );
}

/** La cuarta tarjeta del tablero: en un gimnasio, los socios; en los demás, lo que hay que reponer. */
function TarjetaEstado({ comercio }: { comercio: Comercio }) {
  const { bajo, vencidas, gimnasio, paraRevisar } = useEstadoComercio(comercio);
  const conAvisos = bajo > 0 || vencidas > 0 || paraRevisar > 0 || (gimnasio?.activos ?? 0) > 0;
  const insignias = conAvisos ? <Insignias comercio={comercio} corto /> : undefined;
  if (gimnasio) {
    return (
      <Kpi titulo="Socios" valor={String(gimnasio.activos)} detalle={gimnasio.activos === 1 ? "activo" : "activos"}>
        {insignias}
      </Kpi>
    );
  }
  return (
    <Kpi titulo="Para reponer" valor={String(bajo)} detalle={bajo ? (bajo === 1 ? "producto con stock bajo" : "productos con stock bajo") : "todo con stock"}>
      {conAvisos ? insignias : undefined}
    </Kpi>
  );
}

/** La insignia de la caja, para la tarjeta de "Hoy". */
function InsigniaCaja({ caja }: { caja?: { responsable: string; abierta: string } }) {
  return (
    <span title={caja ? `Caja abierta por ${caja.responsable} desde las ${hora(caja.abierta)}` : undefined}>
      <Chip tono={caja ? "verde" : "gris"}>{caja ? `Abierta · ${hora(caja.abierta)}` : "Caja cerrada"}</Chip>
    </span>
  );
}

function VistaTodos() {
  const router = useRouter();
  const { sesion, elegir } = useSesion();
  const { comercios, ventas, devoluciones, cajas } = useDatos();
  const fecha = hoy();
  const mes = rango("mes");
  const todos = comercios.map((c) => c.id);
  const kpis = useKpis(todos);
  const ultimos30 = useUltimos30(todos);

  return (
    <div className="mx-auto flex max-w-6xl flex-col gap-8">
      <Encabezado
        titulo={`Hola, ${sesion?.nombre.split(" ")[0]}`}
        descripcion={`Hoy es ${diaDeLaSemana(fecha)} ${ddmm(fecha, true)}. Tocá un comercio para ver su tablero.`}
      />
      <Atajos />

      <section className="flex flex-col gap-4">
        <h2 className="text-lg font-semibold">Tus comercios</h2>
        <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
          {comercios.map((c) => {
            const Icono = ICONO_RUBRO[c.rubro];
            const caja = cajas.find((x) => x.comercioId === c.id && !x.cerrada);
            const delDia = resumen(ventasEntre(ventas, fecha, fecha, [c.id], devoluciones));
            const delMes = resumen(ventasEntre(ventas, mes.desde, mes.hasta, [c.id], devoluciones));
            return (
              // Toda la tarjeta se puede tocar (el botón del título la cubre); los botones de adentro van por encima
              <article key={c.id} className="relative flex min-w-0 flex-col gap-4 rounded-lg border border-borde bg-superficie p-5 transition-colors hover:border-borde-fuerte hover:bg-superficie-suave/40">
                <div className="flex items-start justify-between gap-3">
                  <div className="min-w-0">
                    <h3 className="truncate text-lg font-semibold">
                      <button
                        onClick={() => {
                          elegir(c.id);
                          window.scrollTo({ top: 0 });
                        }}
                        className="text-left after:absolute after:inset-0 after:rounded-lg focus-visible:outline-none focus-visible:after:outline-2 focus-visible:after:outline-primary"
                      >
                        {c.nombre}
                      </button>
                    </h3>
                    <p className="flex items-center gap-1.5 truncate text-sm text-texto-suave">
                      <Icono className="size-3.5 shrink-0" strokeWidth={1.75} />
                      {RUBROS[c.rubro]} · {c.direccion}
                    </p>
                  </div>
                  <Chip tono={caja ? "verde" : "gris"}>{caja ? "Caja abierta" : "Caja cerrada"}</Chip>
                </div>

                <div className="rounded-md bg-superficie-suave p-4">
                  <p className="text-sm text-texto-suave">Vendido hoy</p>
                  <p className="numeros text-3xl font-semibold tracking-tight">{pesos(delDia.total)}</p>
                  <p className="numeros mt-1 text-sm text-texto-suave">
                    {delDia.cantidad} {delDia.cantidad === 1 ? "venta" : "ventas"} · {pesos(delMes.total)} en el mes
                  </p>
                </div>

                <Alertas comercio={c} />

                <div className="mt-auto flex items-center justify-between gap-3 border-t border-borde pt-4 text-sm text-texto-suave">
                  <span className="truncate">{caja ? `Abierta por ${caja.responsable} desde las ${hora(caja.abierta)}` : "Todavía no abrió hoy"}</span>
                  <button
                    onClick={() => {
                      elegir(c.id);
                      router.push("/caja");
                    }}
                    className="relative z-10 inline-flex shrink-0 items-center gap-1 font-medium text-texto hover:text-primary"
                  >
                    Ir a la caja <ArrowRight className="size-4" />
                  </button>
                </div>
              </article>
            );
          })}
        </div>
      </section>

      <section className="flex flex-col gap-4">
        <h2 className="text-lg font-semibold">Todos tus comercios juntos</h2>
        <div className="grid grid-cols-2 gap-3 xl:grid-cols-4">
          {kpis.map((k) => (
            <Kpi key={k.nombre} titulo={k.nombre} valor={pesos(k.total)} cambio={k.cambio} detalle={`${k.cantidad} ventas`} />
          ))}
          <Kpi
            titulo="Cajas abiertas"
            valor={`${comercios.filter((c) => cajas.some((x) => x.comercioId === c.id && !x.cerrada)).length} de ${comercios.length}`}
            detalle="comercios atendiendo ahora"
          />
        </div>
        <Tarjeta titulo="Ventas de los últimos 30 días">
          <GraficoArea datos={ultimos30} x="dia" y="total" />
        </Tarjeta>
      </section>
    </div>
  );
}

function VistaComercio({ comercio }: { comercio: Comercio }) {
  const router = useRouter();
  const { sesion, elegirTodos } = useSesion();
  const { comercios, ventas, devoluciones, cajas } = useDatos();
  const fecha = hoy();
  const mes = rango("mes");
  const kpis = useKpis([comercio.id]);
  const ultimos30 = useUltimos30([comercio.id]);
  const masVendidos = rankingProductos(ventasEntre(ventas, mes.desde, mes.hasta, [comercio.id], devoluciones)).slice(0, 5);
  const caja = cajas.find((x) => x.comercioId === comercio.id && !x.cerrada);
  const Icono = ICONO_RUBRO[comercio.rubro];

  return (
    <div className="mx-auto flex max-w-6xl flex-col gap-8">
      <div className="flex flex-col gap-3">
        {comercios.length > 1 && (
          <button onClick={elegirTodos} className="inline-flex w-fit items-center gap-1.5 text-sm text-texto-suave hover:text-texto">
            <ArrowLeft className="size-4" />
            Todos mis comercios
          </button>
        )}
        <Encabezado
          titulo={comercio.nombre}
          descripcion={
            <span>
              <Icono className="mr-1.5 inline size-4 align-[-2px]" strokeWidth={1.75} />
              {RUBROS[comercio.rubro]} · {comercio.direccion} · {diaDeLaSemana(fecha)} {ddmm(fecha, true)}
            </span>
          }
        />
      </div>
      {sesion?.rol === "jefe" && <Atajos gimnasio={comercio.rubro === "gimnasio"} />}

      <div className="grid grid-cols-2 gap-3 xl:grid-cols-4">
        {kpis.map((k, i) => (
          <Kpi key={k.nombre} titulo={k.nombre} valor={pesos(k.total)} cambio={k.cambio} detalle={`${k.cantidad} ventas`} insignia={i === 0 ? <InsigniaCaja caja={caja} /> : undefined} />
        ))}
        <TarjetaEstado comercio={comercio} />
      </div>

      <ParaRevisar comercio={comercio} />
      <CodigoPorCambiar comercio={comercio} />

      <div className="grid gap-6 lg:grid-cols-3">
        <Tarjeta titulo="Ventas de los últimos 30 días" className="lg:col-span-2">
          <GraficoArea datos={ultimos30} x="dia" y="total" />
        </Tarjeta>
        <Tarjeta titulo="Lo más vendido del mes">
          {masVendidos.length ? (
            <ol className="flex flex-col gap-3">
              {masVendidos.map((p, i) => (
                <li key={p.productoId} className="flex items-center gap-3 text-[15px]">
                  <span className="numeros w-5 shrink-0 text-texto-suave">{i + 1}</span>
                  <span className="min-w-0 flex-1 truncate">{p.nombre}</span>
                  <span className="numeros shrink-0 font-medium">{pesos(p.total)}</span>
                </li>
              ))}
            </ol>
          ) : (
            <p className="text-texto-suave">Todavía no hay ventas este mes.</p>
          )}
          <button onClick={() => router.push("/reportes")} className="mt-5 inline-flex items-center gap-1 text-sm font-medium hover:text-primary">
            Ver reportes <ArrowRight className="size-4" />
          </button>
        </Tarjeta>
      </div>
    </div>
  );
}

/**
 * Empleados dados de baja después del último cambio del código de empleados: ya no pueden entrar con su nombre,
 * pero saben el código y podrían escribir el de un compañero. Queda hasta que el jefe cambie el código.
 */
function CodigoPorCambiar({ comercio }: { comercio: Comercio }) {
  const bajas = useDatos((s) => s.bajasSinCambiarCodigo).filter((b) => b.comercioId === comercio.id);
  const elegir = useSesion((s) => s.elegir);
  const router = useRouter();
  if (!bajas.length) return null;
  const nombres = [...new Set(bajas.map((b) => b.nombre))];
  const lista = nombres.length === 1 ? nombres[0] : `${nombres.slice(0, -1).join(", ")} y ${nombres[nombres.length - 1]}`;
  return (
    <Tarjeta
      titulo={
        <span className="inline-flex items-center gap-2">
          <KeyRound className="size-4 text-peligro" strokeWidth={1.75} />
          Cambiá el código de empleados
        </span>
      }
    >
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center">
        <p className="min-w-0 flex-1 text-sm text-texto-suave">
          {lista} {nombres.length === 1 ? "ya no trabaja" : "ya no trabajan"} acá, pero {nombres.length === 1 ? "sabe" : "saben"} el código de {comercio.nombre}. Con el código y el nombre de un compañero se puede entrar.
        </p>
        <Boton
          variante="secundario"
          icono={KeyRound}
          className="shrink-0"
          onClick={() => {
            elegir(comercio.id);
            router.push("/mis-comercios");
          }}
        >
          Cambiar el código
        </Boton>
      </div>
    </Tarjeta>
  );
}

/**
 * Las ventas cobradas sin internet que no cuadraron (otro precio, otro descuento, la hora): la plata ya entró,
 * así que se guardaron igual, pero el jefe las tiene que mirar. Al tocar "Ya la revisé" dejan de aparecer.
 * No cambia la plata ni el stock (si hubo un error, se corrige con un ajuste en Cajas anteriores).
 */
function ParaRevisar({ comercio }: { comercio: Comercio }) {
  const ventas = useDatos((s) => s.ventas);
  const marcarRevisada = useDatos((s) => s.marcarRevisada);
  const { intentar, enviando } = useIntentar();
  const lista = ventasParaRevisar(ventas, comercio.id);
  if (!lista.length) return null;
  return (
    <Tarjeta
      titulo={
        <span className="inline-flex items-center gap-2">
          <TriangleAlert className="size-4 text-peligro" strokeWidth={1.75} />
          {plural(lista.length, "venta para revisar", "ventas para revisar")}
        </span>
      }
    >
      <p className="mb-4 text-sm text-texto-suave">
        Se cobraron sin internet y algo no cuadró. La plata ya está en la caja, así que se guardaron igual. Si hubo un error, corregilo con un ajuste en Cajas anteriores.
      </p>
      <ul className="flex flex-col divide-y divide-borde">
        {lista.map((v) => (
          <li key={v.id} className="flex flex-col gap-3 py-3 first:pt-0 last:pb-0 sm:flex-row sm:items-start">
            <div className="min-w-0 flex-1">
              <p className="numeros">
                <b>N° {v.numero}</b> · {ddmm(v.fecha)} {hora(v.fecha)} · {pesos(v.total)} · {v.vendidoPor}
                {v.dispositivo ? <span className="text-texto-suave"> · compu {v.dispositivo}</span> : null}
              </p>
              <ul className="mt-1 list-disc pl-5 text-sm text-texto-suave">
                {motivosParaRevisar(v).map((m) => (
                  <li key={m}>{m}</li>
                ))}
              </ul>
            </div>
            <Boton variante="secundario" icono={Check} className="shrink-0" disabled={enviando} onClick={() => intentar(() => marcarRevisada(v.id))}>
              Ya la revisé
            </Boton>
          </li>
        ))}
      </ul>
    </Tarjeta>
  );
}
