"""Bode plot widget for EIS impedance data.

Provides a dual-subplot widget showing |Z| vs frequency (log-log)
and Phase vs frequency (log-linear) with per-channel curves matching
the colour scheme used by ``LivePlotWidget``.
"""

from __future__ import annotations

import logging
import math

import numpy as np
import pyqtgraph as pg
from PyQt6.QtCore import pyqtSlot

from src.data.models import DataPoint
from src.gui.plot_widget import CHANNEL_COLORS, CHANNEL_SYMBOLS, _PEN_STYLES

logger = logging.getLogger(__name__)


class BodePlotWidget(pg.GraphicsLayoutWidget):
    """Dual-subplot Bode plot for EIS/GEIS data.

    Displays two vertically stacked plots:

    * **Top:** |Z| vs Frequency (log-log scale)
    * **Bottom:** Phase vs Frequency (log x, linear y)

    Per-channel colours are fixed (CH1 always blue, etc.) and pen styles
    cycle when the same channel appears in multiple runs.
    """

    def __init__(self, parent=None) -> None:
        super().__init__(parent=parent)
        self.setBackground("w")

        # (run_id, channel) → data buffers
        self._freq: dict[tuple[int, int], list[float]] = {}
        self._zmag: dict[tuple[int, int], list[float]] = {}
        self._phase: dict[tuple[int, int], list[float]] = {}

        # (run_id, channel) → curve items
        self._mag_curves: dict[tuple[int, int], pg.PlotDataItem] = {}
        self._phase_curves: dict[tuple[int, int], pg.PlotDataItem] = {}

        # channel → how many times seen (for pen style cycling)
        self._ch_run_count: dict[int, int] = {}

        self._run_names: dict[int, str] = {}
        self._current_run_id: int = -1

        self._setup_plots()

    # ---- Setup ---------------------------------------------------

    def _setup_plots(self) -> None:
        """Create the two stacked subplots."""
        # Top: |Z| vs Frequency (log-log)
        self._mag_plot = self.addPlot(row=0, col=0)
        self._mag_plot.setLogMode(x=True, y=True)
        self._mag_plot.setLabel("bottom", "Frequency (Hz)")
        self._mag_plot.setLabel("left", "|Z| (\u03a9)")
        self._mag_plot.showGrid(x=True, y=True, alpha=0.3)

        # Bottom: Phase vs Frequency (log x, linear y)
        self._phase_plot = self.addPlot(row=1, col=0)
        self._phase_plot.setLogMode(x=True, y=False)
        self._phase_plot.setLabel("bottom", "Frequency (Hz)")
        self._phase_plot.setLabel("left", "Phase (\u00b0)")
        self._phase_plot.showGrid(x=True, y=True, alpha=0.3)

        # Link x axes so zoom/pan is synchronised
        self._phase_plot.setXLink(self._mag_plot)

    # ---- Public API — run management --------------------------------

    def start_run(self, run_id: int, run_name: str) -> None:
        """Activate a new run so that incoming EIS data is routed to it.

        Args:
            run_id: Unique identifier for this run.
            run_name: Display name (used in debug logs).
        """
        self._current_run_id = run_id
        self._run_names[run_id] = run_name

    def update_run_name(self, run_id: int, run_name: str) -> None:
        """Update the stored run name for logging and tooltips.

        Args:
            run_id: Run whose name changed.
            run_name: New name.
        """
        self._run_names[run_id] = run_name

    def set_curve_visible(
        self, run_id: int, channel: int, visible: bool
    ) -> None:
        """Show or hide a single channel curve.

        Args:
            run_id: Run the curve belongs to.
            channel: 1-indexed channel number.
            visible: ``True`` to show, ``False`` to hide.
        """
        key = (run_id, channel)
        if key in self._mag_curves:
            self._mag_curves[key].setVisible(visible)
        if key in self._phase_curves:
            self._phase_curves[key].setVisible(visible)

    # ---- Public API — data ------------------------------------------

    def add_point(
        self,
        channel: int,
        freq: float,
        impedance: float,
        phase: float,
    ) -> None:
        """Append a data point to the active run's Bode curves.

        Args:
            channel: 1-indexed MUX channel number.
            freq: Frequency in Hz.
            impedance: |Z| magnitude in ohms.
            phase: Phase angle in degrees.
        """
        run_id = self._current_run_id
        if run_id < 0:
            return

        key = (run_id, channel)
        if key not in self._mag_curves:
            self._init_channel(run_id, channel)

        self._freq[key].append(freq)
        self._zmag[key].append(impedance)
        self._phase[key].append(phase)

        freq_arr = np.array(self._freq[key])
        self._mag_curves[key].setData(freq_arr, np.array(self._zmag[key]))
        self._phase_curves[key].setData(freq_arr, np.array(self._phase[key]))

    def clear_plot(self) -> None:
        """Clear all curves and data from both subplots."""
        for key in list(self._mag_curves):
            self._mag_plot.removeItem(self._mag_curves[key])
        for key in list(self._phase_curves):
            self._phase_plot.removeItem(self._phase_curves[key])

        self._mag_curves.clear()
        self._phase_curves.clear()
        self._freq.clear()
        self._zmag.clear()
        self._phase.clear()
        self._run_names.clear()
        self._ch_run_count.clear()
        self._current_run_id = -1

        logger.debug("Bode plot cleared.")

    def on_measurement_finished(self) -> None:
        """Handle measurement completion by restoring auto-range."""
        self.enable_auto_range()
        logger.debug("Bode measurement finished — auto-range restored.")

    def enable_auto_range(self) -> None:
        """Re-enable auto-range on both subplots."""
        self._mag_plot.enableAutoRange()
        self._phase_plot.enableAutoRange()

    # ---- Slots for engine signals ------------------------------------

    @pyqtSlot(object)
    def on_data_point(self, data_point: DataPoint) -> None:
        """Handle a ``data_point_ready`` signal for EIS data.

        Args:
            data_point: The decoded data point from the engine.
        """
        freq = data_point.variables.get("set_frequency")
        zreal = data_point.variables.get("zreal")
        zimag = data_point.variables.get("zimag")
        if freq is None or zreal is None or zimag is None:
            return

        zmag = math.sqrt(zreal**2 + zimag**2)
        phase_deg = math.degrees(math.atan2(zimag, zreal))
        self.add_point(data_point.channel, freq, zmag, phase_deg)

    # ---- Internal ------------------------------------------------

    def _init_channel(self, run_id: int, channel: int) -> None:
        """Create curves and buffers for a (run, channel) pair.

        Args:
            run_id: Run identifier.
            channel: 1-indexed channel number.
        """
        color = CHANNEL_COLORS[(channel - 1) % len(CHANNEL_COLORS)]
        style_idx = self._ch_run_count.get(channel, 0)
        style = _PEN_STYLES[style_idx % len(_PEN_STYLES)]
        self._ch_run_count[channel] = style_idx + 1

        sym_idx = (channel - 1) % len(CHANNEL_SYMBOLS)
        symbol = CHANNEL_SYMBOLS[sym_idx]
        pen = pg.mkPen(color=color, width=2, style=style)
        brush = pg.mkBrush(color)
        sym_pen = pg.mkPen(color)

        key = (run_id, channel)
        self._mag_curves[key] = self._mag_plot.plot(
            [], [],
            pen=pen,
            symbol=symbol,
            symbolSize=8,
            symbolBrush=brush,
            symbolPen=sym_pen,
        )
        self._phase_curves[key] = self._phase_plot.plot(
            [], [],
            pen=pen,
            symbol=symbol,
            symbolSize=8,
            symbolBrush=brush,
            symbolPen=sym_pen,
        )

        self._freq[key] = []
        self._zmag[key] = []
        self._phase[key] = []

        logger.debug(
            "Bode: initialised curves run=%d ch=%d color=%s style=%s",
            run_id, channel, color, style,
        )
