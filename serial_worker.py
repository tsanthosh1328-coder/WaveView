"""QThread serial reader for WaveView binary packets."""

import queue
import struct
import time
import numpy as np
import serial
from PyQt5.QtCore import QThread, pyqtSignal


class SerialWorker(QThread):
    packet_received = pyqtSignal(object, object, int)
    stats_updated = pyqtSignal(float, int)
    status_changed = pyqtSignal(bool, str)

    def __init__(self, port: str, parent=None) -> None:
        super().__init__(parent)
        self._port = port
        self._running = True
        self._tx_queue: queue.SimpleQueue[bytes] = queue.SimpleQueue()

    def send_sample_rate(self, hz: int) -> None:
        self._tx_queue.put(f"SR {int(hz)}\n".encode("ascii"))

    def stop(self) -> None:
        self._running = False

    def _read_exact(self, ser: serial.Serial, n: int) -> bytes | None:
        buf = bytearray()
        while self._running and len(buf) < n:
            chunk = ser.read(n - len(buf))
            if chunk:
                buf.extend(chunk)
        if len(buf) < n:
            return None
        return bytes(buf)

    def _find_sync(self, ser: serial.Serial) -> bool:
        prev = b""
        while self._running:
            b = ser.read(1)
            if not b:
                continue
            if prev == b"\xaa" and b == b"\x55":
                return True
            prev = b
        return False

    def run(self) -> None:
        try:
            ser = serial.Serial(self._port, 115200, timeout=0.2)
        except Exception as exc:
            self.status_changed.emit(False, f"Open failed: {exc}")
            return

        self.status_changed.emit(True, f"Connected ({self._port})")
        ok_pkts = 0
        bad_chk = 0
        t_start = time.monotonic()
        last_stats = t_start

        try:
            ser.reset_input_buffer()
            while self._running:
                while not self._tx_queue.empty():
                    ser.write(self._tx_queue.get_nowait())
                if not self._find_sync(ser):
                    break
                hdr = self._read_exact(ser, 8)
                if hdr is None:
                    break

                ver, ch_cnt, srate, n_samples = struct.unpack("<BBIH", hdr)
                if ver != 2 or ch_cnt not in (1, 2) or n_samples == 0 or n_samples > 2048:
                    continue

                payload = self._read_exact(ser, n_samples * ch_cnt * 2)
                chk_bytes = self._read_exact(ser, 1)
                if payload is None or chk_bytes is None:
                    break

                calc = 0
                for byte in hdr:
                    calc ^= byte
                for byte in payload:
                    calc ^= byte

                if calc != chk_bytes[0]:
                    bad_chk += 1
                    continue

                arr = np.frombuffer(payload, dtype="<u2")
                ch1 = arr[0::ch_cnt].copy()
                ch2 = arr[1::ch_cnt].copy() if ch_cnt >= 2 else np.empty(0, dtype=np.uint16)
                self.packet_received.emit(ch1, ch2, int(srate))

                ok_pkts += 1
                now = time.monotonic()
                if now - last_stats >= 0.5:
                    pps = ok_pkts / max(1e-3, now - t_start)
                    self.stats_updated.emit(pps, bad_chk)
                    last_stats = now
        except Exception as exc:
            if self._running:
                self.status_changed.emit(False, f"Disconnected: {exc}")
        finally:
            ser.close()
            if not self._running:
                self.status_changed.emit(False, "Disconnected")
