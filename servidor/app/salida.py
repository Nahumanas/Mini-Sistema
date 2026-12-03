"""Los pedidos que la API le hace a otros servicios (Mercado Pago, Telegram, Brevo, Supabase, ARCA).

urllib, tal como viene, sigue las redirecciones ("ahora está en tal otra dirección") y le vuelve a mandar al
sitio nuevo los encabezados del pedido, con la clave adentro (Authorization, apikey, api-key). Si uno de esos
servicios tuviera un error que redirige a cualquier lado, nuestra clave de Mercado Pago o la de Supabase
terminaría en un servidor ajeno (auditoría, notas de endurecimiento). Ninguno de estos servicios redirige en un
uso normal, así que acá directamente NO se sigue ninguna redirección: llega como un error HTTP más (3xx).
"""

import urllib.request


class _SinRedirecciones(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: PLR0913 (firma de urllib)
        return None  # urllib entonces tira HTTPError con ese 3xx, sin mandar nada a la dirección nueva


_abridor = urllib.request.build_opener(_SinRedirecciones)


def abrir(pedido: urllib.request.Request, timeout: float):
    """Como urllib.request.urlopen, pero sin seguir redirecciones."""
    return _abridor.open(pedido, timeout=timeout)
