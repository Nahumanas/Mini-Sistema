import { api } from "@/lib/api";
import { guardarLlave } from "@/lib/llave";
import { fraseCompleta, validarCodigoNuevo, validarPinNuevo } from "@/lib/pin";
import { useDatos } from "./datos";

// El cifrado de los datos en la nube (paso 5, etapa 5). Solo existe en la nube: la demo guarda todo en el
// navegador y no tiene código de recuperación ni código de empleados. Las cuentas las hace la API (servidor/app/cifrado.py);
// acá se guarda la llave de sesión que devuelve y se anota en pantalla lo que cambió.

/** Activa el cifrado con el PIN de jefe y el código de recuperación que anotó en papel (en la API se llama "frase"). Devuelve la llave del jefe ya guardada. */
export async function activarCifrado(pin: string, frase: string) {
  if (!fraseCompleta(frase)) throw new Error("Escribí el código de recuperación completo: son 24 letras y números.");
  const r = await api.activarCifrado(pin, frase);
  guardarLlave(r.llave, r.vence);
  useDatos.setState({ cifradoActivo: true });
}

/** "Me olvidé el PIN": con el código de recuperación se elige un PIN nuevo (los datos siguen todos). */
export async function recuperarPin(frase: string, nuevo: string, repetido: string) {
  if (!fraseCompleta(frase)) throw new Error("Escribí el código de recuperación completo: son 24 letras y números.");
  validarPinNuevo(nuevo, repetido);
  const r = await api.recuperarPin(frase, nuevo);
  guardarLlave(r.llave, r.vence);
  useDatos.setState({ pinConfigurado: true });
}

/** El empleado entra escribiendo su nombre (uno que cargó el jefe en ese comercio) y el código del comercio.
 *  Devuelve su nombre tal como lo cargó el jefe ("juan" → "Juan"), o null si el código no es el correcto. Si el
 *  nombre no está (lo escribió distinto o el jefe lo dio de baja) la API contesta con un error y no entra. */
export async function entrarConCodigo(comercioId: number, codigo: string, nombre: string) {
  const r = await api.llaveEmpleado(comercioId, codigo, nombre);
  if (!r.ok) return null;
  if (r.llave && r.vence) guardarLlave(r.llave, r.vence);
  return r.empleado?.nombre ?? "";
}

/** El jefe elige (o cambia) el código de empleados de un comercio. Pide su PIN otra vez. */
export async function elegirCodigo(comercioId: number, pin: string, codigo: string, repetido: string) {
  validarCodigoNuevo(codigo, repetido, pin);
  const r = await api.cambiarCodigo(comercioId, pin, codigo);
  useDatos.setState((s) => ({
    codigos: { ...s.codigos, [comercioId]: r.codigoCambiado },
    bajasSinCambiarCodigo: s.bajasSinCambiarCodigo.filter((b) => b.comercioId !== comercioId), // ya no sirve el que sabían
  }));
}
