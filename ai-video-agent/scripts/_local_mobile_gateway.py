# -*- coding: utf-8 -*-
"""Local-only mobile LAN gateway (verification tool, NOT a product entry point).

Pure TCP forward: 0.0.0.0:8766 -> 127.0.0.1:8765
Zero product change: no config.py / main.cjs / webapp / contract edits.
Because the SPA uses relative asset paths and `${location.host}/ws/progress`,
same-origin forwarding works for HTTP, static media and WebSocket upgrade.

Usage: python _local_mobile_gateway.py [--port 8766]
Stop:  Ctrl+C (or kill this single python PID). It does NOT touch the 8765 service.
"""
import argparse
import socket
import socketserver
import threading

TARGET = ("127.0.0.1", 8765)
BUF = 65536
SOCK_TIMEOUT = 300


def _pipe(src, dst, done):
    try:
        while True:
            data = src.recv(BUF)
            if not data:
                break
            dst.sendall(data)
    except OSError:
        pass
    finally:
        try:
            dst.shutdown(socket.SHUT_WR)
        except OSError:
            pass
        done.append(True)


class _Handler(socketserver.BaseRequestHandler):
    def handle(self):
        try:
            up = socket.create_connection(TARGET, timeout=10)
        except OSError:
            return
        try:
            self.request.settimeout(SOCK_TIMEOUT)
            up.settimeout(SOCK_TIMEOUT)
            done = []
            t1 = threading.Thread(target=_pipe, args=(self.request, up, done), daemon=True)
            t2 = threading.Thread(target=_pipe, args=(up, self.request, done), daemon=True)
            t1.start()
            t2.start()
            t1.join()
            t2.join()
        finally:
            try:
                up.close()
            except OSError:
                pass


class _Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8766)
    ap.add_argument("--host", default="0.0.0.0")
    a = ap.parse_args()
    srv = _Server((a.host, a.port), _Handler)
    print("[mobile-gateway] %s:%d -> %s:%d  (Ctrl+C to stop)" %
          (a.host, a.port, TARGET[0], TARGET[1]), flush=True)
    try:
        srv.serve_forever(poll_interval=0.2)
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
        print("[mobile-gateway] stopped", flush=True)


if __name__ == "__main__":
    main()
