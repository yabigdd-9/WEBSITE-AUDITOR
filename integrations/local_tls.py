"""TLS for local integration listeners."""
import os
import socket
import ssl
from http.server import ThreadingHTTPServer


class IPv6Server(ThreadingHTTPServer):
    address_family = socket.AF_INET6


def tls_server(host, port, handler):
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(os.environ["MM_LOCAL_TLS_CERT"], os.environ["MM_LOCAL_TLS_KEY"])
    server_type = IPv6Server if host == "::1" else ThreadingHTTPServer
    server = server_type((host, port), handler)
    try:
        server.socket = context.wrap_socket(server.socket, server_side=True)
    except Exception:
        server.server_close()
        raise
    return server
