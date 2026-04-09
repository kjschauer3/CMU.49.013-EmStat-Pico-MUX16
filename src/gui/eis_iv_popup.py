"""Live current/voltage amplitude popup for EIS measurements.

Shows two log-log plots — current amplitude and voltage amplitude vs
frequency — that update in real-time as each EIS data point arrives.

For potentiostatic EIS/EIS_OCP:
    |V_ac| = e_ac  (constant excitation voltage from params)
    |I_ac| = e_ac / |Z|

For galvanostatic EIS (GEIS):
    |I_ac| = i_ac  (constant excitation current from params)
    |V_ac| = i_ac * |Z|
"""

from __future__ import annotations

import math
import logging

import pyqtgraph as pg
from PyQt6.QtCore import Qt, pyqtSlot
from PyQt6.QtWidgets import QDialog, QVBoxLayout

from src.data.models import DataPoint
from src.gui.plot_widget import CHANNEL_COLORS, CHANNEL_SYMBOLS, _PEN_STYLES

logger = logging.getLogger(__name__)

_EIS_TECHNIQUES = frozenset({"eis", "geis"})


class EISIVPopup(QDialog):
    """Floating popup showing |I_ac| and |V_ac| vs frequency during EIS.

    Automatically pops up when an EIS measurement starts and updates
    live as data points arrive. The user can close it at any time;
    it will reappear on the next EIS run.

    Attributes:
        None public — all state is internal.
    """

    def __init__(self, parent=None) -> None:
        super().__init__(
            parent,
            Qt.WindowType.Window | Qt.WindowType.WindowStaysOnTopHint,
        )
        self.setWindowTitle("EIS — Current & Voltage Amplitudes")
        self.resize(520, 420)

        self._active: bool = False
        self._technique: str = ""
        self._e_ac: float = 0.01   # volts
        self._i_ac: float = 1e-5   # amps

        # (run_id, channel) → data buffers
        self._freq: dict[tuple[int, int], list[float]] = {}
        self._i_amp: dict[tuple[int, int], list[float]] = {}
        self._v_amp: dict[tuple[int, int], list[float]] = {}

        # (run_id, channel) → curve items
        self._i_curves: dict[tuple[int, int], pg.PlotDataItem] = {}
        self._v_curves: dict[tuple[int, int], pg.PlotDataItem] = {}

        self._ch_run_count: dict[int, int] = {}
        self._current_run_id: int = -1

        self._setup_ui()

    # ---- Setup -----------------------------------------------------------

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)

        self._gw = pg.GraphicsLayoutWidget()
        self._gw.setBackground("w")
        layout.addWidget(self._gw)

        # Top: |I_ac| vs Frequency (log-log)
        self._i_plot = self._gw.addPlot(row=0, col=0)
        self._i_plot.setLogMode(x=True, y=True)
        self._i_plot.setLabel("bottom", "Frequency (Hz)")
        self._i_plot.setLabel("left", "|I_ac| (A)")
        self._i_plot.showGrid(x=True, y=True, alpha=0.3)

        # Bottom: |V_ac| vs Frequency (log-log)
        self._v_plot = self._gw.addPlot(row=1, col=0)
        self._v_plot.setLogMode(x=True, y=True)
        self._v_plot.setLabel("bottom", "Frequency (Hz)")
        self._v_plot.setLabel("left", "|V_ac| (V)")
        self._v_plot.showGrid(x=True, y=True, alpha=0.3)

        # Sync x-axis zoom/pan
        self._v_plot.setXLink(self._i_plot)

    # ---- Public API -------------------------------------------------------

    def start_run(
        self, run_id: int, technique: str, params: dict
    ) -> None:
        """Prepare the popup for a new EIS run.

        If the technique is not EIS-type, this is a no-op and the popup
        remains hidden.

        Args:
            run_id: Unique run identifier.
            technique: Lowercase technique name.
            params: Technique parameter dict (needs e_ac / i_ac).
        """
        self._technique = technique.lower()
        if self._technique not in _EIS_TECHNIQUES:
            self._active = False
            return

        self._active = True
        self._current_run_id = run_id
        self._e_ac = float(params.get("e_ac", 0.01))
        self._i_ac = float(params.get("i_ac", 1e-5))
        self.show()
        self.raise_()

    @pyqtSlot(object)
    def on_data_point(self, data_point: DataPoint) -> None:
        """Receive a live data point and update the plots.

        Silently ignores non-EIS points or when inactive.

        Args:
            data_point: The decoded data point from the engine.
        """
        if not self._active:
            return

        freq = data_point.get("set_frequency", 0.0)
        zreal = data_point.get("zreal", 0.0)
        zimag = data_point.get("zimag", 0.0)
        if freq <= 0.0:
            return

        zmag = math.sqrt(zreal * zreal + zimag * zimag)
        if zmag <= 0.0:
            return

        if self._technique == "geis":
            i_amp = self._i_ac
            v_amp = self._i_ac * zmag
        else:
            v_amp = self._e_ac
            i_amp = self._e_ac / zmag

        key = (self._current_run_id, data_point.channel)
        if key not in self._freq:
            self._freq[key] = []
            self._i_amp[key] = []
            self._v_amp[key] = []
            self._add_curves(key, data_point.channel)

        self._freq[key].append(freq)
        self._i_amp[key].append(i_amp)
        self._v_amp[key].append(v_amp)

        self._i_curves[key].setData(self._freq[key], self._i_amp[key])
        self._v_curves[key].setData(self._freq[key], self._v_amp[key])

    def on_measurement_finished(self) -> None:
        """Mark measurement as done; popup stays visible for inspection."""
        self._active = False

    def clear(self) -> None:
        """Remove all curves and reset buffers."""
        for item in list(self._i_curves.values()):
            self._i_plot.removeItem(item)
        for item in list(self._v_curves.values()):
            self._v_plot.removeItem(item)
        self._freq.clear()
        self._i_amp.clear()
        self._v_amp.clear()
        self._i_curves.clear()
        self._v_curves.clear()
        self._ch_run_count.clear()

    # ---- Internal --------------------------------------------------------

    def _add_curves(self, key: tuple[int, int], channel: int) -> None:
        """Create and register curve items for a new (run, channel) pair.

        Args:
            key: (run_id, channel) tuple.
            channel: 1-indexed channel number.
        """
        run_count = self._ch_run_count.get(channel, 0)
        self._ch_run_count[channel] = run_count + 1

        color = CHANNEL_COLORS[(channel - 1) % len(CHANNEL_COLORS)]
        symbol = CHANNEL_SYMBOLS[(channel - 1) % len(CHANNEL_SYMBOLS)]
        pen_style = _PEN_STYLES[run_count % len(_PEN_STYLES)]

        pen = pg.mkPen(color=color, width=2, style=pen_style)
        brush = pg.mkBrush(color)
        name = f"CH{channel}"

        i_curve = self._i_plot.plot(
            pen=pen, symbol=symbol, symbolBrush=brush,
            symbolSize=6, name=name,
        )
        v_curve = self._v_plot.plot(
            pen=pen, symbol=symbol, symbolBrush=brush,
            symbolSize=6, name=name,
        )
        self._i_curves[key] = i_curve
        self._v_curves[key] = v_curve
