import { create } from "zustand";
import { persist } from "zustand/middleware";
import { anularLlave } from "@/lib/api";
import { alPerderLaLlave, borrarLlave, llaveGuardada } from "@/lib/llave";
import { buscarEmpleado } from "@/lib/navegacion";
import type { Sesion } from "@/lib/tipos";
import { useDatos } from "./datos";
import { useSuscripcion } from "./suscripcion";

// Quién entró (jefe o empleado) y en qué comercio (sucursal) se está trabajando.
// El jefe cambia de sucursal con el selector de la barra de arriba; el empleado queda en la suya.
// verTodos: en Inicio, el jefe ve todos sus comercios juntos (en vez del tablero de uno).
// Queda guardado en el navegador para la próxima vez.
// Por seguridad, la sesión del jefe se cierra sola si nadie toca la compu durante este tiempo
// (así un empleado no encuentra abierta la vista del jefe). La del empleado no: atiende todo el día.
export const MINUTOS_SIN_USO_JEFE = 30;

type EstadoSesion = {
  sesion: Sesion | null;
  ultimoUso: number; // cuándo se usó por última vez (milisegundos)
  marcarUso: () => void;
  comercioId: number;
  verTodos: boolean;
  ingresar: (sesion: Sesion) => void;
  /** "Salir" (o la sesión del jefe que se cierra sola): borra la llave, la anula en la API y cierra las otras pestañas. */
  salir: () => void;
  /** Cierra el turno solo en esta pestaña, sin anular la llave (cuando la llave ya no sirve o falta). */
  cerrarAca: () => void;
  elegir: (id: number) => void;
  elegirTodos: () => void;
};

export const useSesion = create<EstadoSesion>()(
  persist(
    (set) => ({
      sesion: null,
      ultimoUso: 0,
      marcarUso: () => set({ ultimoUso: Date.now() }),
      comercioId: 1,
      verTodos: true,
      ingresar: (sesion) => set({ sesion, comercioId: sesion.comercioId, verTodos: sesion.rol === "jefe", ultimoUso: Date.now() }),
      salir: () => {
        // La llave del cifrado es del turno: se va con él. Y se anula en la API: si alguien se guardó una copia
        // (por ejemplo, la del jefe en la compu que comparte con los empleados), ya no sirve.
        const llave = llaveGuardada();
        if (llave) void anularLlave(llave);
        borrarLlave();
        set({ sesion: null });
        avisarALasOtrasPestanas();
      },
      cerrarAca: () => {
        borrarLlave();
        set({ sesion: null });
      },
      elegir: (comercioId) => set({ comercioId, verTodos: false }),
      elegirTodos: () => set({ verTodos: true }),
    }),
    { name: "mantenete-sesion", skipHydration: true },
  ),
);

// Si la API dice que la llave del cifrado ya no sirve (venció a las 12 horas), se cierra el turno y se vuelve a
// pedir el PIN o el código (la cuenta de Gmail sigue abierta).
alPerderLaLlave.avisar = () => useSesion.getState().cerrarAca();

// ---------------------------------------------------------------- las otras pestañas
// Todas las pestañas de la compu usan la misma llave (localStorage). Cuando una sale, las demás también: si no,
// la vista del jefe (con costos, cajas cerradas y configuración) seguía abierta en otra pestaña hasta recargarla.
const CANAL = "mantenete-turno";
let canal: BroadcastChannel | null = null;
try {
  if (typeof BroadcastChannel !== "undefined") {
    canal = new BroadcastChannel(CANAL);
    (canal as unknown as { unref?: () => void }).unref?.(); // (en las pruebas, que corren en Node: no lo deja colgado)
    canal.onmessage = (evento) => {
      // Solo se cierra acá: la llave ya la borró y anuló la pestaña que salió (y no se vuelve a avisar)
      if (evento.data === "salio" && useSesion.getState().sesion) useSesion.setState({ sesion: null });
    };
  }
} catch {
  canal = null; // navegador viejo: cada pestaña se cierra sola al primer pedido (la llave ya no sirve)
}

function avisarALasOtrasPestanas() {
  try {
    canal?.postMessage("salio");
  } catch {
    // nada: sin canal, las otras pestañas se enteran en su próximo pedido
  }
}

export function useEsJefe() {
  return useSesion((s) => s.sesion?.rol === "jefe");
}

export function useComercioActivo() {
  const id = useSesion((s) => s.comercioId);
  const comercios = useDatos((s) => s.comercios);
  return comercios.find((c) => c.id === id) ?? comercios[0];
}

/** ¿La cuenta tiene la personalización "Qué ve cada empleado"? En la nube la prende Nahuel desde /admin
 * (se cobra aparte); en la demo está prendida, para mostrarla. Apagada, todos los empleados ven lo del comercio. */
export function usePermisosPorEmpleado() {
  const demo = useDatos((s) => s.modo !== "nube");
  const activa = useSuscripcion((s) => s.permisosPorEmpleado);
  return demo || activa;
}

/** El empleado que está atendiendo (undefined si entró el jefe): para saber qué secciones le dio el jefe.
 * Sin la personalización también da undefined: así vale lo del comercio, igual que en la API. */
export function useEmpleadoActual() {
  const sesion = useSesion((s) => s.sesion);
  const empleados = useDatos((s) => s.empleados);
  const porEmpleado = usePermisosPorEmpleado();
  if (!sesion || sesion.rol === "jefe" || !porEmpleado) return undefined;
  return buscarEmpleado(empleados, sesion.comercioId, sesion.nombre);
}

/** ¿Pasó demasiado tiempo sin uso con la sesión del jefe abierta? */
export function sesionVencida(sesion: Sesion | null, ultimoUso: number) {
  return sesion?.rol === "jefe" && Date.now() - ultimoUso > MINUTOS_SIN_USO_JEFE * 60_000;
}
