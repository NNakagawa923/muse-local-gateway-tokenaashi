#!/usr/bin/env python3
"""TLS-terminating relay for the muse-local-gateway fork (aashi), v2.

Why: in this stack (tailscale container, userspace networking), tailnet
connections to the gateway node are spliced RAW to 127.0.0.1:<port> in
the sidecar's network namespace -- Tailscale Serve's Web-mode TLS
termination does not engage (verified in gateway logs: raw ClientHello
bytes reached the plain-HTTP backend, 2026-11-28). So this relay does
the TLS termination itself, using the node's own Let's Encrypt
certificate (exported once with `tailscale cert`), then forwards the
decrypted stream to the gateway/bench containers:

    127.0.0.1:8730  --TLS-->  gateway:8730   (files API, plain HTTP)
    127.0.0.1:8731  --TLS-->  bench:8731     (shell API, plain HTTP)

Authentication stays end-to-end: the gateway/bench bearer-token check
and peer-IP check run exactly as before.
"""
import socket
import ssl
import sys
import threading

CERT = "/app/cert.crt"
KEY = "/app/cert.key"
ROUTES = [
    ("127.0.0.1", 8730, "gateway", 8730),
    ("127.0.0.1", 8731, "bench", 8731),
]


def pump(src, dst):
    try:
        while True:
            data = src.recv(65536)
            if not data:
                break
            dst.sendall(data)
    except (OSError, ssl.SSLError):
        pass
    finally:
        try:
            dst.shutdown(socket.SHUT_WR)
        except (OSError, ssl.SSLError):
            pass


def handle(raw_client, ctx, target_host, target_port):
    try:
        client = ctx.wrap_socket(raw_client, server_side=True)
    except (OSError, ssl.SSLError) as e:
        print(f"relay: TLS handshake failed: {e}", flush=True)
        raw_client.close()
        return
    try:
        upstream = socket.create_connection((target_host, target_port), timeout=30)
    except OSError as e:
        print(f"relay: connect to {target_host}:{target_port} failed: {e}", flush=True)
        client.close()
        return
    threading.Thread(target=pump, args=(client, upstream), daemon=True).start()
    threading.Thread(target=pump, args=(upstream, client), daemon=True).start()


def serve(listen_host, listen_port, target_host, target_port, ctx):
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind((listen_host, listen_port))
    srv.listen(64)
    print(f"relay: TLS {listen_host}:{listen_port} -> {target_host}:{target_port}", flush=True)
    while True:
        client, _ = srv.accept()
        threading.Thread(
            target=handle, args=(client, ctx, target_host, target_port), daemon=True
        ).start()


def main():
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(CERT, KEY)
    threads = []
    for route in ROUTES:
        t = threading.Thread(target=serve, args=(*route, ctx), daemon=True)
        t.start()
        threads.append(t)
    for t in threads:
        t.join()


if __name__ == "__main__":
    sys.exit(main())
