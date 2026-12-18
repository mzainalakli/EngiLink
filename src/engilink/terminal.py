"""Sesi terminal (ConPTY lewat pywinpty) yang mengalirkan keluaran ke antarmuka."""
from __future__ import annotations

import threading
import time
from typing import Callable, Sequence

FLUSH_INTERVAL = 0.012  # detik; gabungkan potongan kecil agar UI tidak kebanjiran


def _winpty_spawn(argv, cwd, env, rows, cols):
    from winpty import PtyProcess  # hanya ada di Windows

    return PtyProcess.spawn(list(argv), cwd=cwd, env=env, dimensions=(rows, cols))


class PtySession:
    """Satu proses di dalam pseudo-terminal. `spawn` bisa diganti untuk pengujian."""

    def __init__(self, spawn: Callable | None = None) -> None:
        self._spawn = spawn or _winpty_spawn
        self._proc = None
        self._buf: list[str] = []
        self._lock = threading.Lock()
        self._emit = threading.Lock()
        self._wake = threading.Event()
        self._closed = False

    def start(self, argv: Sequence[str], cwd: str, env: dict, rows: int, cols: int,
              on_data: Callable[[str], None], on_exit: Callable[[int | None], None]) -> None:
        self._proc = self._spawn(argv, cwd, env, rows, cols)
        self._on_data, self._on_exit = on_data, on_exit
        threading.Thread(target=self._read_loop, daemon=True).start()
        threading.Thread(target=self._flush_loop, daemon=True).start()

    # --- masukan dari pengguna ---
    def write(self, data: str) -> None:
        if self._proc is not None and not self._closed:
            try:
                self._proc.write(data)
            except (OSError, EOFError):
                pass

    def resize(self, rows: int, cols: int) -> None:
        if self._proc is not None and not self._closed:
            try:
                self._proc.setwinsize(max(rows, 2), max(cols, 10))
            except (OSError, EOFError):
                pass

    def close(self) -> None:
        """Hentikan proses (dipakai saat jendela ditutup atau sesi dimulai ulang)."""
        self._closed = True
        self._wake.set()
        proc, self._proc = self._proc, None
        if proc is not None:
            try:
                proc.terminate(force=True)
            except Exception:  # noqa: BLE001 - proses mungkin sudah selesai
                pass

    # --- internal ---
    def _read_loop(self) -> None:
        proc = self._proc
        try:
            while not self._closed:
                chunk = proc.read(4096)
                if chunk:
                    with self._lock:
                        self._buf.append(chunk)
                    self._wake.set()
        except (EOFError, OSError):
            pass
        finally:
            self._drain()
            code = None
            try:
                code = proc.exitstatus
            except Exception:  # noqa: BLE001
                pass
            was_closed = self._closed
            self._closed = True
            self._wake.set()
            if not was_closed:
                self._on_exit(code)

    def _flush_loop(self) -> None:
        while not self._closed:
            self._wake.wait()
            self._wake.clear()
            time.sleep(FLUSH_INTERVAL)
            self._drain()

    def _drain(self) -> None:
        # _emit menjaga urutan: dua thread tidak boleh mengirim potongan secara bersamaan.
        with self._emit:
            with self._lock:
                data, self._buf = "".join(self._buf), []
            if data:
                self._on_data(data)
