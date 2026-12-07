#!/usr/bin/env python3
"""2-point per-channel front-end calibration tool for WaveView."""

import argparse
import glob
import json
import struct
import sys
import numpy as np
import serial

from scope_model import CALIBRATION_PATH, counts_to_volts


def detect_port() -> str:
    ports = sorted(glob.glob("/dev/ttyACM*") + glob.glob("/dev/ttyUSB*"))
    return ports[0] if ports else "/dev/ttyACM0"


def read_exact(ser: serial.Serial, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = ser.read(n - len(buf))
        if not chunk:
            raise TimeoutError("Timed out reading serial packet")
        buf.extend(chunk)
    return bytes(buf)


def find_sync(ser: serial.Serial) -> None:
    prev = b""
    while True:
        b = ser.read(1)
        if not b:
            raise TimeoutError("Timed out waiting for 0xAA 0x55 sync")
        if prev == b"\xaa" and b == b"\x55":
            return
        prev = b


def measure_nominal_avg(port: str, channel: int, num_packets: int = 4) -> float:
    """Average `num_packets` packets of raw ADC counts converted to nominal volts."""
    vals = []
    with serial.Serial(port, 115200, timeout=2.0) as ser:
        ser.reset_input_buffer()
        while len(vals) < num_packets:
            find_sync(ser)
            hdr = read_exact(ser, 8)
            ver, ch_cnt, _, n_samples = struct.unpack("<BBIH", hdr)
            if ver != 2 or ch_cnt not in (1, 2) or n_samples == 0 or n_samples > 2048:
                continue
            payload = read_exact(ser, n_samples * ch_cnt * 2)
            chk = read_exact(ser, 1)[0]
            calc = 0
            for byte in hdr:
                calc ^= byte
            for byte in payload:
                calc ^= byte
            if calc != chk:
                continue
            arr = np.frombuffer(payload, dtype="<u2")
            ch_samples = arr[(channel - 1)::ch_cnt]
            vals.append(float(np.mean(counts_to_volts(ch_samples))))
    return float(np.mean(vals))


def calibrate_channel(port: str, ch: int) -> tuple[float, float]:
    print(f"\n=== Calibrating CH{ch} (PA{ch}) ===")
    input(f"1) Connect CH{ch} probe to 0.00 V (GND), then press Enter...")
    v_ref1 = float(input("   Enter exact reference voltage 1 [0.0]: ").strip() or "0.0")
    v_meas1 = measure_nominal_avg(port, ch)
    print(f"   Measured nominal: {v_meas1:+.4f} V")

    input(f"2) Connect CH{ch} probe to a known positive voltage (e.g. 3.30 V or 5.00 V), then press Enter...")
    v_ref2 = float(input("   Enter exact reference voltage 2 [3.3]: ").strip() or "3.3")
    v_meas2 = measure_nominal_avg(port, ch)
    print(f"   Measured nominal: {v_meas2:+.4f} V")

    if abs(v_meas2 - v_meas1) < 0.05:
        raise ValueError("Measured voltages are too close to compute gain!")

    gain = (v_ref2 - v_ref1) / (v_meas2 - v_meas1)
    offset = v_ref1 - gain * v_meas1
    print(f"   => CH{ch} calibrated: gain={gain:.5f}, offset={offset:+.5f} V")
    return gain, offset


def main() -> None:
    parser = argparse.ArgumentParser(description="WaveView 2-point AFE calibration")
    parser.add_argument("--port", default=detect_port(), help="Serial port (default: auto)")
    parser.add_argument("--channel", choices=("1", "2", "both"), default="both", help="Channel to calibrate")
    parser.add_argument("--reset", action="store_true", help="Reset calibration.json to unity")
    args = parser.parse_args()

    if args.reset:
        data = {"ch1": {"gain": 1.0, "offset": 0.0}, "ch2": {"gain": 1.0, "offset": 0.0}}
        CALIBRATION_PATH.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
        print(f"Reset {CALIBRATION_PATH} to unity.")
        return

    data = json.loads(CALIBRATION_PATH.read_text(encoding="utf-8")) if CALIBRATION_PATH.exists() else {
        "ch1": {"gain": 1.0, "offset": 0.0},
        "ch2": {"gain": 1.0, "offset": 0.0},
    }

    channels = (1, 2) if args.channel == "both" else (int(args.channel),)
    for ch in channels:
        gain, offset = calibrate_channel(args.port, ch)
        data[f"ch{ch}"] = {"gain": round(gain, 6), "offset": round(offset, 6)}

    CALIBRATION_PATH.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")
    print(f"\nSaved calibration to {CALIBRATION_PATH}")


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nCanceled.")
        sys.exit(1)
