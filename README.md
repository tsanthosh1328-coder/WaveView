# WaveView

Dual-channel ±5 V USB oscilloscope built on an STM32F411CEU6 (Black Pill) and a PyQt5 + PyQtGraph desktop interface.

TIM2 triggers 12-bit ADC1 in 2-channel scan mode (`PA1` and `PA2`) via circular DMA2 at `1 kHz` to `100 kHz` per channel, streaming checksummed binary frames over USB OTG FS (Virtual COM Port) to a keyboard-driven host UI.

## Features

- **Dual-channel simultaneous scan capture:** `PA1` (`ADC1_IN1`, CH1) and `PA2` (`ADC1_IN2`, CH2) via `DMA2_Stream0` circular ping-pong buffers (`256` sample-pairs per packet).
- **Dynamic sample rate:** Switch between `1 kHz`, `5 kHz`, `10 kHz`, `25 kHz`, `50 kHz`, and `100 kHz` per channel on the fly (`SR <hz>` command to `TIM2`).
- **±5 V analog front-end scaling:** Maps `-5 V` to `+5 V` probe inputs into `0.15 V` to `3.15 V` (`1.65 V` center, `0.30` gain) with per-channel 2-point calibration stored in `python/calibration.json`.
- **Keyboard-driven scope UI:** Zero-copy NumPy double-ring buffer (up to `100,000` samples, capped at `5 s` for `10 kHz` and below), live `Vpp` / `Vmax` / `Vmin` / `Vavg` / `Freq` readouts, and dual-guideline Measure mode (`T1`, `T2`, `ΔT`, `1/ΔT`, `ΔV`).

## Project structure

```text
WaveView/
├── Core/                     # STM32 application source (main.c, adc.c, tim.c, dma.c)
├── USB_DEVICE/               # USB CDC device interface (usbd_cdc_if.c)
├── Drivers/                  # STM32F4xx HAL & CMSIS drivers
├── Middlewares/              # ST USB Device CDC library
├── WaveView.ioc              # STM32CubeMX project configuration
└── python/
    ├── waveview.py           # Main PyQt5 + PyQtGraph oscilloscope UI
    ├── scope_model.py        # Ring buffer, AFE scaling, and measurement math
    ├── serial_worker.py      # QThread binary packet reader & command sender
    ├── theme.qss             # Dark instrument QSS stylesheet
    ├── calibrate.py          # Interactive 2-point per-channel calibration CLI
    ├── calibration.json      # Per-channel gain and offset calibration
    └── requirements.txt      # Python dependencies
```

## Hardware setup

Each channel uses the following ±5 V level-shifting front-end into the STM32F411CEU6 (`96 MHz` SYSCLK from `25 MHz` HSE, `48 MHz` USB clock):

- **Input divider:** `100 kΩ` from probe to op-amp `+`, `60.4 kΩ` from `+3.3 V` to op-amp `+`, `150 kΩ` from op-amp `+` to `GND` (`~143 kΩ` input impedance).
- **Clamp protection:** `BAT54S` dual Schottky diode clamping the op-amp `+` node to `+3.3 V` and `GND`.
- **Buffer & charge-bucket filter:** Rail-to-rail dual op-amp unity-gain buffer (`MCP6022` / `TLV9062`) followed by `47 Ω` series and `470 pF` C0G to `GND` into `PA1` (`A1`) and `PA2` (`A2`).
- **USB connection:** Connect the Black Pill USB-C port (`PA11`/`PA12`) to the host PC using a data-capable USB cable.

> [!WARNING]
> Do not power the Black Pill simultaneously from ST-Link `3.3 V` and USB-C. Disconnect ST-Link `3.3 V` (or unplug ST-Link) before connecting USB-C.

## Firmware build and flash

1. Open the project in **STM32CubeIDE** and build (`Ctrl+B`) to generate `Debug/WaveView.elf`.
2. Flash via OpenOCD with ST-Link connected:

```bash
openocd -f interface/stlink.cfg -f target/stm32f4x.cfg -c "reset_config none" -c "program Debug/WaveView.elf verify reset exit"
```

## Host software setup

Create a Python virtual environment and install dependencies:

```bash
python3 -m venv venv
./venv/bin/pip install -r python/requirements.txt
```

Run the oscilloscope:

```bash
./venv/bin/python python/waveview.py
```

### Front-end calibration

After wiring the analog front-end, run the 2-point calibration utility to measure `0 V` (`GND`) and a known positive reference (`3.3 V` or `5.0 V`) per channel:

```bash
./venv/bin/python python/calibrate.py
```

Pass `--channel 1` or `--channel 2` to calibrate a single channel, or `--reset` to restore unity (`gain = 1.0`, `offset = 0.0`) in `python/calibration.json`.

## Keyboard shortcuts

| Key | Action |
| :--- | :--- |
| `Space` | Toggle `RUNNING` / `STOPPED` |
| `S` | Open sample-rate menu (`↑` / `↓` to navigate, `Enter` to apply) |
| `I` / `O` | Zoom in / out along the X-axis (`10 ms` to `5000 ms`) |
| `←` / `→` | Scroll history when Measure mode is off; move active guideline (`T1`/`T2`) when Measure mode is on |
| `Shift` + `←` / `→` | Move active guideline by 1 sample in Measure mode |
| `M` | Toggle Measure mode (`T1` and `T2` guidelines + 4-subbox readout) |
| `T` | Switch active guideline (`T1` / `T2`) in Measure mode |
| `1` / `2` | Toggle `CH1` / `CH2` trace visibility |

## Binary packet protocol

Each frame emitted by the STM32 (`1035` bytes for `256` dual-channel sample pairs) uses little-endian encoding:

| Offset | Size | Field | Description |
| :--- | :--- | :--- | :--- |
| `0` | `2` | Sync | `0xAA 0x55` |
| `2` | `1` | Version | `0x02` |
| `3` | `1` | Channels | `2` (`PA1`, `PA2`) |
| `4` | `4` | Sample rate | Active rate per channel in Hz (`uint32`) |
| `8` | `2` | Sample count | Sample pairs `N` (`256`, `uint16`) |
| `10` | `2 * N * 2` | Payload | Interleaved `uint16` ADC counts (`[CH1, CH2, ...]`) |
| `10 + 4*N` | `1` | Checksum | XOR of bytes `2` through `10 + 4*N - 1` |

Host-to-device commands are newline-terminated ASCII strings (`SR <hz>\n`, clamped to `500..100000` Hz).
