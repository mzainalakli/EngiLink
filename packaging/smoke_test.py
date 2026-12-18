"""Uji asap server MCP: jalankan perintah server, lakukan handshake, minta daftar tool.

Pemakaian:  python packaging/smoke_test.py <perintah server...>
Contoh:     python packaging/smoke_test.py dist\\engilink-server\\engilink-server.exe
"""
import json
import subprocess
import sys
import threading

EXPECTED = {"draw_line", "draw_circle", "run_command", "run_script", "engilink_version"}


def main(cmd: list[str]) -> int:
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, bufsize=1)
    timer = threading.Timer(60, proc.kill)
    timer.start()

    def send(obj):
        proc.stdin.write(json.dumps(obj) + "\n")
        proc.stdin.flush()

    def recv(want_id):
        while True:
            line = proc.stdout.readline()
            if not line:
                raise RuntimeError("server berhenti sebelum menjawab:\n" + proc.stderr.read())
            msg = json.loads(line)
            if msg.get("id") == want_id:
                return msg

    try:
        send({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
            "protocolVersion": "2024-11-05", "capabilities": {},
            "clientInfo": {"name": "smoke", "version": "0"}}})
        recv(1)
        send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        send({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        names = {t["name"] for t in recv(2)["result"]["tools"]}
        missing = EXPECTED - names
        if missing:
            print("Tool hilang:", sorted(missing))
            return 1
        print(f"OK: {len(names)} tool terdaftar")
        return 0
    finally:
        timer.cancel()
        proc.kill()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
