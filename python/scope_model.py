"""Pure Python/NumPy data model for WaveView (zero-copy ring buffer)."""

from dataclasses import dataclass
import json
from pathlib import Path
import numpy as np

VREF = 3.3
ADC_MAX = 4095.0
AFE_CENTER_V = 1.65
AFE_GAIN = 0.30
CALIBRATION_PATH = Path(__file__).with_name("calibration.json")

HISTORY_SECONDS = 5.0
DEFAULT_SAMPLE_RATE_HZ = 10000
MAX_HISTORY_SAMPLES = 100000

WINDOW_MS_STEPS = (10, 20, 50, 100, 200, 500, 1000, 2000, 5000)


@dataclass(frozen=True)
class ChannelMetrics:
    vpp: float
    vmax: float
    vmin: float
    vavg: float
    freq_hz: float | None


def load_calibration(path: Path = CALIBRATION_PATH) -> dict[str, tuple[float, float]]:
    """Load per-channel (gain, offset) calibration; defaults to (1.0, 0.0)."""
    cal = {"ch1": (1.0, 0.0), "ch2": (1.0, 0.0)}
    if not path.exists():
        return cal
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        for key in ("ch1", "ch2"):
            if key in data:
                cal[key] = (float(data[key].get("gain", 1.0)), float(data[key].get("offset", 0.0)))
    except Exception:
        pass
    return cal


def counts_to_volts(counts: np.ndarray, gain: float = 1.0, offset: float = 0.0) -> np.ndarray:
    """Convert 12-bit ADC counts to +/-5 V input voltage with per-channel calibration."""
    v_adc = counts.astype(np.float64) * (VREF / ADC_MAX)
    v_nom = (v_adc - AFE_CENTER_V) / AFE_GAIN
    return gain * v_nom + offset


def compute_metrics(samples: np.ndarray, sample_rate_hz: int) -> ChannelMetrics:
    """Compute Vpp, Vmax, Vmin, Vavg, and fundamental frequency from voltage samples."""
    if samples.size == 0:
        return ChannelMetrics(0.0, 0.0, 0.0, 0.0, None)

    vmax = float(np.max(samples))
    vmin = float(np.min(samples))
    vpp = vmax - vmin
    vavg = float(np.mean(samples))

    freq_hz = None
    if vpp >= 0.2 and samples.size >= 8 and sample_rate_hz > 0:
        mid = 0.5 * (vmax + vmin)
        above = samples > mid
        rising = np.flatnonzero(~above[:-1] & above[1:])
        if rising.size >= 2:
            avg_period_samples = float(np.mean(np.diff(rising)))
            if avg_period_samples > 0:
                freq_hz = sample_rate_hz / avg_period_samples

    return ChannelMetrics(vpp=vpp, vmax=vmax, vmin=vmin, vavg=vavg, freq_hz=freq_hz)


class ScopeModel:
    """Zero-copy NumPy double-ring buffer (max 100k samples, hard-capped at 5 s)."""

    def __init__(self, max_history: int = MAX_HISTORY_SAMPLES) -> None:
        self._max_history = max_history
        self._cap = max_history * 2
        self._ch1_ring = np.empty(self._cap, dtype=np.float64)
        self._ch2_ring = np.empty(self._cap, dtype=np.float64)
        self._write_idx: int = 0
        self._count: int = 0

        self.sample_rate_hz: int = DEFAULT_SAMPLE_RATE_HZ
        self.history_size: int = self._calc_history_size(self.sample_rate_hz)
        self.zoom_idx: int = WINDOW_MS_STEPS.index(500)
        self.paused: bool = False
        self.scroll_offset: int = 0
        self.cal = load_calibration()

        self._snap_ch1: np.ndarray = np.empty(0, dtype=np.float64)
        self._snap_ch2: np.ndarray = np.empty(0, dtype=np.float64)

    def _calc_history_size(self, srate: int) -> int:
        return min(self._max_history, max(1000, int(round(HISTORY_SECONDS * srate))))

    @property
    def window_ms(self) -> float:
        return float(WINDOW_MS_STEPS[self.zoom_idx])

    @property
    def window_samples(self) -> int:
        return max(10, int(round(self.window_ms * self.sample_rate_hz / 1000.0)))

    def append_counts(self, ch1_counts: np.ndarray, ch2_counts: np.ndarray, srate: int) -> None:
        if srate != self.sample_rate_hz and srate > 0:
            self.sample_rate_hz = srate
            self.history_size = self._calc_history_size(srate)
            self._write_idx = 0
            self._count = 0
            self.scroll_offset = 0
        if self.paused or ch1_counts.size == 0:
            return

        g1, o1 = self.cal["ch1"]
        g2, o2 = self.cal["ch2"]

        n = int(ch1_counts.size)
        if n >= self.history_size:
            self._ch1_ring[:self.history_size] = counts_to_volts(ch1_counts[-self.history_size:], g1, o1)
            if ch2_counts.size >= self.history_size:
                self._ch2_ring[:self.history_size] = counts_to_volts(ch2_counts[-self.history_size:], g2, o2)
            self._write_idx = self.history_size
            self._count = self.history_size
            return

        if self._write_idx + n > self._cap:
            keep = self.history_size
            start = self._write_idx - keep
            self._ch1_ring[:keep] = self._ch1_ring[start:self._write_idx]
            self._ch2_ring[:keep] = self._ch2_ring[start:self._write_idx]
            self._write_idx = keep

        end = self._write_idx + n
        self._ch1_ring[self._write_idx:end] = counts_to_volts(ch1_counts, g1, o1)
        if ch2_counts.size == n:
            self._ch2_ring[self._write_idx:end] = counts_to_volts(ch2_counts, g2, o2)
        self._write_idx = end
        self._count = min(self.history_size, self._count + n)

    def set_paused(self, paused: bool) -> None:
        self.paused = paused
        self.scroll_offset = 0
        if paused:
            start = self._write_idx - self._count
            self._snap_ch1 = self._ch1_ring[start:self._write_idx].copy()
            self._snap_ch2 = self._ch2_ring[start:self._write_idx].copy()

    def zoom_in_x(self) -> bool:
        if self.zoom_idx > 0:
            self.zoom_idx -= 1
            self._clamp_scroll()
            return True
        return False

    def zoom_out_x(self) -> bool:
        if self.zoom_idx < len(WINDOW_MS_STEPS) - 1:
            self.zoom_idx += 1
            self._clamp_scroll()
            return True
        return False

    def scroll(self, delta_samples: int) -> None:
        self.scroll_offset += delta_samples
        self._clamp_scroll()

    def _clamp_scroll(self) -> None:
        avail = self._snap_ch1.size if self.paused else self._count
        max_off = max(0, avail - self.window_samples)
        self.scroll_offset = max(0, min(max_off, self.scroll_offset))

    def get_windows(self) -> tuple[np.ndarray, np.ndarray, np.ndarray, float]:
        """Return (t_ms [0..window_ms], ch1_v, ch2_v, window_ms)."""
        n = self.window_samples + 1
        win_ms = self.window_ms
        dt_ms = 1000.0 / max(1, self.sample_rate_hz)

        if self.paused:
            total = self._snap_ch1.size
            end = max(0, total - self.scroll_offset)
            start = max(0, end - n)
            y1 = self._snap_ch1[start:end]
            y2 = self._snap_ch2[start:end]
        else:
            end = max(0, self._write_idx - self.scroll_offset)
            avail = max(0, self._count - self.scroll_offset)
            take = min(n, avail)
            start = end - take
            y1 = self._ch1_ring[start:end]
            y2 = self._ch2_ring[start:end]

        t_ms = np.arange(y1.size, dtype=np.float64) * dt_ms
        return t_ms, y1, y2, win_ms
