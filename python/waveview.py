#!/usr/bin/env python3
"""WaveView: Dual-channel STM32F411 oscilloscope GUI."""

from pathlib import Path
import glob
import sys
import numpy as np
import pyqtgraph as pg
from PyQt5.QtCore import Qt, QTimer
from PyQt5.QtGui import QColor, QKeySequence, QPalette
from PyQt5.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPushButton,
    QShortcut,
    QVBoxLayout,
    QWidget,
)

from scope_model import ChannelMetrics, ScopeModel, compute_metrics
from serial_worker import SerialWorker

SAMPLE_RATES = (
    ("1 kHz", 1000),
    ("5 kHz", 5000),
    ("10 kHz", 10000),
    ("25 kHz", 25000),
    ("50 kHz", 50000),
    ("100 kHz", 100000),
)


def detect_serial_port() -> str:
    ports = sorted(glob.glob("/dev/ttyACM*") + glob.glob("/dev/ttyUSB*"))
    return ports[0] if ports else "/dev/ttyACM0"


class ChannelBox(QFrame):
    """Floating channel box with toggle checkbox and live auto-measurements."""

    def __init__(self, title: str, badge_object_name: str, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("ChannelBox")
        self.setFixedWidth(245)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(10)

        header = QHBoxLayout()
        badge = QLabel(title)
        badge.setObjectName(badge_object_name)
        self.toggle = QCheckBox("Show")
        self.toggle.setChecked(True)
        header.addWidget(badge)
        header.addStretch(1)
        header.addWidget(self.toggle)
        layout.addLayout(header)

        grid = QGridLayout()
        grid.setHorizontalSpacing(14)
        grid.setVerticalSpacing(6)

        self._values: dict[str, QLabel] = {}
        fields = (("Vpp", "vpp"), ("Vmax", "vmax"), ("Vmin", "vmin"), ("Vavg", "vavg"), ("Freq", "freq"))
        for row, (label_text, key) in enumerate(fields):
            lbl = QLabel(label_text)
            lbl.setObjectName("MetricLabel")
            val = QLabel("--")
            val.setObjectName("MetricValue")
            val.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            grid.addWidget(lbl, row, 0)
            grid.addWidget(val, row, 1)
            self._values[key] = val

        grid.setColumnStretch(1, 1)
        layout.addLayout(grid)

    def update_metrics(self, m: ChannelMetrics) -> None:
        self._values["vpp"].setText(f"{m.vpp:6.3f} V")
        self._values["vmax"].setText(f"{m.vmax:+6.3f} V")
        self._values["vmin"].setText(f"{m.vmin:+6.3f} V")
        self._values["vavg"].setText(f"{m.vavg:+6.3f} V")
        self._values["freq"].setText(f"{m.freq_hz:7.1f} Hz" if m.freq_hz else "--")


class MeasureSubBox(QFrame):
    """Sub-box showing Time and Voltage at one guideline (T1 or T2) for one channel."""

    def __init__(self, title: str, title_object_name: str, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("MeasureSubBox")
        self.setProperty("active", "false")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(4)

        hdr = QLabel(title)
        hdr.setObjectName(title_object_name)
        layout.addWidget(hdr)

        grid = QGridLayout()
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(2)

        t_lbl = QLabel("Time")
        t_lbl.setObjectName("MetricLabel")
        self.t_val = QLabel("-- ms")
        self.t_val.setObjectName("MetricValue")
        self.t_val.setAlignment(Qt.AlignRight | Qt.AlignVCenter)

        v_lbl = QLabel("Volt")
        v_lbl.setObjectName("MetricLabel")
        self.v_val = QLabel("-- V")
        self.v_val.setObjectName("MetricValue")
        self.v_val.setAlignment(Qt.AlignRight | Qt.AlignVCenter)

        grid.addWidget(t_lbl, 0, 0)
        grid.addWidget(self.t_val, 0, 1)
        grid.addWidget(v_lbl, 1, 0)
        grid.addWidget(self.v_val, 1, 1)
        grid.setColumnStretch(1, 1)
        layout.addLayout(grid)

    def set_active(self, active: bool) -> None:
        self.setProperty("active", "true" if active else "false")
        self.style().unpolish(self)
        self.style().polish(self)

    def update_reading(self, t_ms: float, volt: float | None) -> None:
        self.t_val.setText(f"{t_ms:6.2f} ms")
        self.v_val.setText(f"{volt:+6.3f} V" if volt is not None else "-- V")


class MeasureBox(QFrame):
    """Right-dock Measure Box with 4 sub-boxes (CH1 T1/T2, CH2 T1/T2) and deltas."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("MeasureBox")
        self.setFixedWidth(245)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)

        header = QHBoxLayout()
        title = QLabel("MEASURE")
        title.setObjectName("MeasureTitle")
        self.active_badge = QLabel("Active: T1")
        self.active_badge.setObjectName("ActiveCursorBadge")
        header.addWidget(title)
        header.addStretch(1)
        header.addWidget(self.active_badge)
        layout.addLayout(header)

        self.ch1_t1 = MeasureSubBox("CH1 · T1", "SubBoxTitleCh1")
        self.ch1_t2 = MeasureSubBox("CH1 · T2", "SubBoxTitleCh1")
        self.ch2_t1 = MeasureSubBox("CH2 · T1", "SubBoxTitleCh2")
        self.ch2_t2 = MeasureSubBox("CH2 · T2", "SubBoxTitleCh2")
        layout.addWidget(self.ch1_t1)
        layout.addWidget(self.ch1_t2)
        layout.addWidget(self.ch2_t1)
        layout.addWidget(self.ch2_t2)

        delta_grid = QGridLayout()
        delta_grid.setHorizontalSpacing(10)
        delta_grid.setVerticalSpacing(4)
        self._deltas: dict[str, QLabel] = {}
        for row, (label_text, key) in enumerate((("ΔT", "dt"), ("1/ΔT", "freq"), ("CH1 ΔV", "dv1"), ("CH2 ΔV", "dv2"))):
            k = QLabel(label_text)
            k.setObjectName("MetricLabel")
            v = QLabel("--")
            v.setObjectName("MetricValue")
            v.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            delta_grid.addWidget(k, row, 0)
            delta_grid.addWidget(v, row, 1)
            self._deltas[key] = v
        delta_grid.setColumnStretch(1, 1)
        layout.addLayout(delta_grid)

    def set_active_cursor(self, active_idx: int) -> None:
        self.active_badge.setText(f"Active: T{active_idx}")
        self.ch1_t1.set_active(active_idx == 1)
        self.ch2_t1.set_active(active_idx == 1)
        self.ch1_t2.set_active(active_idx == 2)
        self.ch2_t2.set_active(active_idx == 2)

    def update_readings(
        self,
        t1_ms: float,
        t2_ms: float,
        v1_t1: float | None,
        v1_t2: float | None,
        v2_t1: float | None,
        v2_t2: float | None,
    ) -> None:
        self.ch1_t1.update_reading(t1_ms, v1_t1)
        self.ch1_t2.update_reading(t2_ms, v1_t2)
        self.ch2_t1.update_reading(t1_ms, v2_t1)
        self.ch2_t2.update_reading(t2_ms, v2_t2)

        dt = abs(t2_ms - t1_ms)
        self._deltas["dt"].setText(f"{dt:6.2f} ms")
        self._deltas["freq"].setText(f"{1000.0 / dt:7.2f} Hz" if dt > 1e-6 else "--")
        self._deltas["dv1"].setText(f"{(v1_t2 - v1_t1):+6.3f} V" if (v1_t1 is not None and v1_t2 is not None) else "--")
        self._deltas["dv2"].setText(f"{(v2_t2 - v2_t1):+6.3f} V" if (v2_t1 is not None and v2_t2 is not None) else "--")


def make_cursor_block(label_text: str, value_object_name: str, default_val: str) -> tuple[QVBoxLayout, QLabel]:
    box = QVBoxLayout()
    box.setContentsMargins(0, 0, 0, 0)
    box.setSpacing(1)
    k = QLabel(label_text)
    k.setObjectName("CursorKey")
    v = QLabel(default_val)
    v.setObjectName(value_object_name)
    box.addWidget(k)
    box.addWidget(v)
    return box, v


class WaveViewWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("WaveView")
        self.resize(1280, 760)

        self.model = ScopeModel()
        self.worker: SerialWorker | None = None
        self.measure_mode: bool = False
        self.active_cursor: int = 1
        self.t1_ms: float = self.model.window_ms * 0.5
        self.t2_ms: float = self.model.window_ms * 0.5

        self._build_ui()
        self._wire_signals()

        self.render_timer = QTimer(self)
        self.render_timer.timeout.connect(self._refresh_plot)
        self.render_timer.start(20)

        self._connect_serial()

    def _build_ui(self) -> None:
        root = QWidget()
        root.setObjectName("CentralRoot")
        self.setCentralWidget(root)

        main_layout = QVBoxLayout(root)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        top_bar = QFrame()
        top_bar.setObjectName("TopToolbar")
        top_layout = QHBoxLayout(top_bar)
        top_layout.setContentsMargins(20, 12, 24, 12)
        top_layout.setSpacing(16)

        self.conn_dot = QLabel()
        self.conn_dot.setObjectName("ConnDot")
        self.conn_dot.setProperty("connected", "false")
        brand = QLabel("WaveView")
        brand.setObjectName("BrandTitle")

        top_layout.addWidget(self.conn_dot)
        top_layout.addWidget(brand)
        top_layout.addStretch(1)

        self.run_stop_btn = QPushButton("RUNNING")
        self.run_stop_btn.setObjectName("RunStopBtn")
        self.run_stop_btn.setProperty("paused", "false")
        top_layout.addWidget(self.run_stop_btn)

        self.srate_combo = QComboBox()
        self.srate_combo.setEditable(True)
        self.srate_combo.lineEdit().setReadOnly(True)
        self.srate_combo.lineEdit().setAlignment(Qt.AlignCenter)
        self.srate_combo.lineEdit().setFocusPolicy(Qt.NoFocus)
        for i, (label, _) in enumerate(SAMPLE_RATES):
            self.srate_combo.addItem(label)
            self.srate_combo.setItemData(i, Qt.AlignCenter, Qt.TextAlignmentRole)
        self.srate_combo.setCurrentIndex(2)
        self.srate_combo.setFocusPolicy(Qt.NoFocus)
        pal = self.srate_combo.view().palette()
        pal.setColor(QPalette.Highlight, QColor("#0EA5E9"))
        pal.setColor(QPalette.HighlightedText, QColor("#FFFFFF"))
        self.srate_combo.view().setPalette(pal)
        top_layout.addWidget(self.srate_combo)

        top_layout.addStretch(1)

        t_box, self.t_val = make_cursor_block("Window", "CursorTimeVal", "500 ms")
        c1_box, self.ch1_val = make_cursor_block("CH1 (PA1)", "CursorCh1Val", "-- V")
        c2_box, self.ch2_val = make_cursor_block("CH2 (PA2)", "CursorCh2Val", "-- V")
        top_layout.addLayout(t_box)
        top_layout.addSpacing(20)
        top_layout.addLayout(c1_box)
        top_layout.addSpacing(20)
        top_layout.addLayout(c2_box)

        main_layout.addWidget(top_bar)

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 14, 0)
        body.setSpacing(12)

        pg.setConfigOptions(antialias=True)
        self.plot = pg.PlotWidget()
        self.plot.setBackground("#0C1118")
        self.plot.showGrid(x=True, y=True, alpha=0.22)
        self.plot.setLabel("left", "Voltage", units="V", color="#F8FAFC")
        self.plot.setLabel("bottom", "Time", units="ms", color="#F8FAFC")
        self.plot.getAxis("bottom").enableAutoSIPrefix(False)
        self.plot.getAxis("left").setPen("#F8FAFC")
        self.plot.getAxis("bottom").setPen("#F8FAFC")
        self.plot.getAxis("left").setTextPen("#F8FAFC")
        self.plot.getAxis("bottom").setTextPen("#F8FAFC")
        self.plot.setYRange(-6.0, 6.0, padding=0.0)
        self.plot.setXRange(0.0, 500.0, padding=0.0)
        self.plot.setMouseEnabled(x=False, y=False)
        self.plot.hideButtons()
        self.plot.setMenuEnabled(False)

        self.plot.addLine(y=0.0, pen=pg.mkPen("#94A3B8", width=1))
        self.plot.addLine(y=5.0, pen=pg.mkPen("#475569", width=1, style=Qt.DotLine))
        self.plot.addLine(y=-5.0, pen=pg.mkPen("#475569", width=1, style=Qt.DotLine))

        self.ch1_curve = self.plot.plot(pen=pg.mkPen("#38BDF8", width=1.8))
        self.ch2_curve = self.plot.plot(pen=pg.mkPen("#FBBF24", width=1.8))
        self.ch1_curve.setDownsampling(auto=True, method="peak")
        self.ch2_curve.setDownsampling(auto=True, method="peak")
        self.ch1_curve.setClipToView(True)
        self.ch2_curve.setClipToView(True)

        self.t1_line = pg.InfiniteLine(
            pos=self.t1_ms, angle=90, movable=False,
            pen=pg.mkPen("#E2E8F0", width=1.8),
            label="T1", labelOpts={"position": 0.95, "color": "#E2E8F0"},
        )
        self.t2_line = pg.InfiniteLine(
            pos=self.t2_ms, angle=90, movable=False,
            pen=pg.mkPen("#94A3B8", width=1.4, style=Qt.DashLine),
            label="T2", labelOpts={"position": 0.88, "color": "#94A3B8"},
        )
        self.t1_line.setVisible(False)
        self.t2_line.setVisible(False)
        self.plot.addItem(self.t1_line, ignoreBounds=True)
        self.plot.addItem(self.t2_line, ignoreBounds=True)

        body.addWidget(self.plot, stretch=1)

        boxes_col = QVBoxLayout()
        boxes_col.setContentsMargins(0, 14, 0, 14)
        boxes_col.setSpacing(12)
        self.ch1_box = ChannelBox("CH1 · PA1", "Ch1Badge")
        self.ch2_box = ChannelBox("CH2 · PA2", "Ch2Badge")
        self.measure_box = MeasureBox()
        self.measure_box.setVisible(False)
        boxes_col.addWidget(self.ch1_box)
        boxes_col.addWidget(self.ch2_box)
        boxes_col.addWidget(self.measure_box)
        boxes_col.addStretch(1)

        body.addLayout(boxes_col)
        main_layout.addLayout(body, stretch=1)

    def _wire_signals(self) -> None:
        self.run_stop_btn.clicked.connect(self._toggle_pause)
        self.srate_combo.activated.connect(self._on_srate_activated)
        self.ch1_box.toggle.toggled.connect(self.ch1_curve.setVisible)
        self.ch2_box.toggle.toggled.connect(self.ch2_curve.setVisible)

        QShortcut(QKeySequence(Qt.Key_Space), self).activated.connect(self._toggle_pause)
        QShortcut(QKeySequence(Qt.Key_Left), self).activated.connect(lambda: self._on_arrow(-1, fine=False))
        QShortcut(QKeySequence(Qt.Key_Right), self).activated.connect(lambda: self._on_arrow(1, fine=False))
        QShortcut(QKeySequence(Qt.SHIFT + Qt.Key_Left), self).activated.connect(lambda: self._on_arrow(-1, fine=True))
        QShortcut(QKeySequence(Qt.SHIFT + Qt.Key_Right), self).activated.connect(lambda: self._on_arrow(1, fine=True))
        QShortcut(QKeySequence("S"), self).activated.connect(self._open_srate_menu)
        QShortcut(QKeySequence("M"), self).activated.connect(self._toggle_measure_mode)
        QShortcut(QKeySequence("T"), self).activated.connect(self._toggle_active_cursor)
        QShortcut(QKeySequence("I"), self).activated.connect(self._zoom_x_in)
        QShortcut(QKeySequence("O"), self).activated.connect(self._zoom_x_out)
        QShortcut(QKeySequence("1"), self).activated.connect(self.ch1_box.toggle.toggle)
        QShortcut(QKeySequence("2"), self).activated.connect(self.ch2_box.toggle.toggle)

    def _open_srate_menu(self) -> None:
        self.srate_combo.showPopup()
        self.srate_combo.view().setFocus()

    def _on_srate_activated(self, idx: int) -> None:
        if 0 <= idx < len(SAMPLE_RATES) and self.worker is not None:
            _, hz = SAMPLE_RATES[idx]
            self.worker.send_sample_rate(hz)
        self.setFocus()

    def _toggle_measure_mode(self) -> None:
        self.measure_mode = not self.measure_mode
        if self.measure_mode:
            center = self.model.window_ms * 0.5
            self.t1_ms = center
            self.t2_ms = center
            self.active_cursor = 1
            self._update_cursor_styles()
        self.t1_line.setVisible(self.measure_mode)
        self.t2_line.setVisible(self.measure_mode)
        self.ch1_box.setVisible(not self.measure_mode)
        self.ch2_box.setVisible(not self.measure_mode)
        self.measure_box.setVisible(self.measure_mode)

    def _toggle_active_cursor(self) -> None:
        if not self.measure_mode:
            return
        self.active_cursor = 2 if self.active_cursor == 1 else 1
        self._update_cursor_styles()

    def _update_cursor_styles(self) -> None:
        self.measure_box.set_active_cursor(self.active_cursor)
        if self.active_cursor == 1:
            self.t1_line.setPen(pg.mkPen("#E2E8F0", width=1.8))
            self.t2_line.setPen(pg.mkPen("#94A3B8", width=1.4, style=Qt.DashLine))
        else:
            self.t1_line.setPen(pg.mkPen("#94A3B8", width=1.4, style=Qt.DashLine))
            self.t2_line.setPen(pg.mkPen("#E2E8F0", width=1.8))

    def _on_arrow(self, direction: int, fine: bool) -> None:
        if self.measure_mode:
            dt_ms = 1000.0 / max(1, self.model.sample_rate_hz)
            step = dt_ms if fine else max(dt_ms, self.model.window_ms / 50.0)
            if self.active_cursor == 1:
                self.t1_ms = max(0.0, min(self.model.window_ms, self.t1_ms + direction * step))
            else:
                self.t2_ms = max(0.0, min(self.model.window_ms, self.t2_ms + direction * step))
            return

        step = max(16, self.model.window_samples // 8)
        self.model.scroll(-direction * step)

    def _zoom_x_in(self) -> None:
        if self.model.zoom_in_x():
            self.t1_ms = min(self.t1_ms, self.model.window_ms)
            self.t2_ms = min(self.t2_ms, self.model.window_ms)

    def _zoom_x_out(self) -> None:
        self.model.zoom_out_x()

    def _connect_serial(self) -> None:
        port = detect_serial_port()
        self.worker = SerialWorker(port, self)
        self.worker.packet_received.connect(self.model.append_counts)
        self.worker.stats_updated.connect(self._on_stats_updated)
        self.worker.status_changed.connect(self._on_status_changed)
        self.worker.start()

    def _on_status_changed(self, connected: bool, msg: str) -> None:
        self.conn_dot.setProperty("connected", "true" if connected else "false")
        self.conn_dot.setToolTip(msg)
        self.conn_dot.style().unpolish(self.conn_dot)
        self.conn_dot.style().polish(self.conn_dot)

    def _on_stats_updated(self, pps: float, bad_chk: int) -> None:
        self.conn_dot.setToolTip(f"Connected · {pps:4.1f} pkts/s · {bad_chk} checksum errors")

    def _toggle_pause(self) -> None:
        paused = not self.model.paused
        self.model.set_paused(paused)
        self.run_stop_btn.setText("STOPPED" if paused else "RUNNING")
        self.run_stop_btn.setProperty("paused", "true" if paused else "false")
        self.run_stop_btn.style().unpolish(self.run_stop_btn)
        self.run_stop_btn.style().polish(self.run_stop_btn)

    def _refresh_plot(self) -> None:
        t_ms, y1, y2, win_ms = self.model.get_windows()
        if t_ms.size == 0:
            return

        if self.ch1_box.toggle.isChecked():
            self.ch1_curve.setData(t_ms, y1)
        if self.ch2_box.toggle.isChecked() and y2.size == t_ms.size:
            self.ch2_curve.setData(t_ms, y2)

        self.plot.setXRange(0.0, win_ms, padding=0.0)
        self.t_val.setText(f"{win_ms:g} ms")
        self.ch1_val.setText(f"{y1[-1]:+5.2f} V")
        if y2.size > 0:
            self.ch2_val.setText(f"{y2[-1]:+5.2f} V")

        if self.measure_mode:
            self.t1_line.setPos(self.t1_ms)
            self.t2_line.setPos(self.t2_ms)
            i1 = int(np.clip(np.searchsorted(t_ms, self.t1_ms), 0, t_ms.size - 1))
            i2 = int(np.clip(np.searchsorted(t_ms, self.t2_ms), 0, t_ms.size - 1))
            v1_t1 = float(y1[i1]) if self.ch1_box.toggle.isChecked() and i1 < y1.size else None
            v1_t2 = float(y1[i2]) if self.ch1_box.toggle.isChecked() and i2 < y1.size else None
            v2_t1 = float(y2[i1]) if self.ch2_box.toggle.isChecked() and i1 < y2.size else None
            v2_t2 = float(y2[i2]) if self.ch2_box.toggle.isChecked() and i2 < y2.size else None
            self.measure_box.update_readings(self.t1_ms, self.t2_ms, v1_t1, v1_t2, v2_t1, v2_t2)
        else:
            self.ch1_box.update_metrics(compute_metrics(y1, self.model.sample_rate_hz))
            self.ch2_box.update_metrics(compute_metrics(y2, self.model.sample_rate_hz))

    def closeEvent(self, event) -> None:
        if self.worker:
            self.worker.stop()
            self.worker.wait(1000)
            self.worker = None
        super().closeEvent(event)


def main() -> None:
    app = QApplication(sys.argv)
    qss_path = Path(__file__).with_name("theme.qss")
    if qss_path.exists():
        app.setStyleSheet(qss_path.read_text(encoding="utf-8"))
    win = WaveViewWindow()
    win.show()
    sys.exit(app.exec_())


if __name__ == "__main__":
    main()
