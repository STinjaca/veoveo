"""Certificado local para servir la app del micrófono por HTTPS.

`getUserMedia` solo funciona en un contexto seguro: en un celular, la página tiene
que llegar por HTTPS. Este módulo crea el certificado y su clave para las
direcciones del Mac en la red del router propio:

    python -m mic_client.certificado --salida host/mic_client/.certs     (make mic-cert)

- Con `mkcert` instalado, el certificado sale firmado por su CA local. Si esa CA se
  instala en el celular (docs/mic_web.md), el navegador no muestra advertencias.
- Sin `mkcert`, se crea uno autofirmado con `openssl`: el celular muestra una
  advertencia la primera vez y hay que aceptarla.

El certificado y la clave quedan en `.certs/`, ignorado por git. No se comparten.
"""

import argparse
import ipaddress
import shutil
import socket
import subprocess
import sys
from pathlib import Path

CERT = 'mic.crt'
CLAVE = 'mic.key'


def ip_local() -> str:
    """IP del Mac en la red local (la de la interfaz que sale a la red), o 127.0.0.1."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(('10.255.255.255', 1))       # no envía nada: solo elige la interfaz
        return s.getsockname()[0]
    except OSError:
        return '127.0.0.1'
    finally:
        s.close()


def nombres(ips: list) -> list:
    """Nombres y direcciones que cubre el certificado."""
    host = socket.gethostname()
    out = ['localhost', host] + ([f'{host}.local'] if not host.endswith('.local') else [])
    for ip in ['127.0.0.1', *ips]:
        ipaddress.ip_address(ip)               # falla si no es una IP
        if ip not in out:
            out.append(ip)
    return out


def _san(nombres_: list) -> str:
    partes = []
    for n in nombres_:
        try:
            ipaddress.ip_address(n)
            partes.append(f'IP:{n}')
        except ValueError:
            partes.append(f'DNS:{n}')
    return ','.join(partes)


def crear(salida: Path, ips: list, forzar: bool = False, usar_mkcert: bool = True) -> tuple:
    """(cert, clave). No rehace un certificado que ya existe, salvo con `forzar`."""
    salida.mkdir(parents=True, exist_ok=True)
    cert, clave = salida / CERT, salida / CLAVE
    if cert.exists() and clave.exists() and not forzar:
        return cert, clave
    ns = nombres(ips)
    if usar_mkcert and shutil.which('mkcert'):
        subprocess.run(['mkcert', '-cert-file', str(cert), '-key-file', str(clave), *ns],
                       check=True, capture_output=True)
    else:
        subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes',
                        '-days', '825', '-subj', '/CN=veoveo-mic',
                        '-keyout', str(clave), '-out', str(cert),
                        '-addext', f'subjectAltName={_san(ns)}'],
                       check=True, capture_output=True)
    clave.chmod(0o600)
    return cert, clave


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    p.add_argument('--salida', type=Path, default=Path(__file__).resolve().parents[1] / '.certs')
    p.add_argument('--ip', action='append', help='IP del Mac en la red (por defecto, la detectada)')
    p.add_argument('--forzar', action='store_true', help='rehace el certificado')
    a = p.parse_args(argv)
    ips = a.ip or [ip_local()]
    cert, _ = crear(a.salida, ips, a.forzar)
    print(f'Certificado: {cert} (para {", ".join(nombres(ips))})')
    print('mkcert' if shutil.which('mkcert') else
          'Autofirmado con openssl: el celular mostrará una advertencia la primera vez.')
    return 0


if __name__ == '__main__':
    sys.exit(main())
