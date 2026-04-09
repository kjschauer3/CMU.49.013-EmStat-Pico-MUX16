"""Live pyqtgraph plot widget with per-run, per-channel curves.

Each channel is assigned a fixed colour from a 16-colour palette so
CH1 is always the same colour regardless of which run it belongs to.
Multiple runs accumulate on the plot until ``clear_plot()`` is called.

The plot has no built-in legend — the ``RunListPanel`` acts as the legend,
with one row per channel curve showing the matching colour swatch.

Key public API::

    plot.start_run(run_id, run_name)          # activate a new run
    plot.add_point(channel, x, y)             # stream data to active run
    plot.set_curve_visible(run_id, ch, bool)  # show/hide one curve
    plot.set_zoom_mode(box_zoom=True)         # rubber-band box zoom
    plot.enable_auto_range()                  # fit all visible data
    plot.clear_plot()                         # remove all curves
"""

from __future__ import annotations

import logging
from typing import Optional

import numpy as np
import pyqtgraph as pg
from PyQt6.QtCore import Qt, pyqtSignal, pyqtSlot

from src.data.models import DataPoint

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# 16-colour palette — one fixed colour per channel (CH1–CH16)
# ---------------------------------------------------------------------------

CHANNEL_COLORS: list[str] = [
    "#1f77b4",  # CH1  — blue
    "#ff7f0e",  # CH2  — orange
    "#2ca02c",  # CH3  — green
    "#d62728",  # CH4  — red
    "#9467bd",  # CH5  — purple
    "#8c564b",  # CH6  — brown
    "#e377c2",  # CH7  — pink
    "#7f7f7f",  # CH8  — grey
    "#bcbd22",  # CH9  — olive
    "#17becf",  # CH10 — cyan
    "#aec7e8",  # CH11 — light blue
    "#ffbb78",  # CH12 — light orange
    "#98df8a",  # CH13 — light green
    "#ff9896",  # CH14 — light red
    "#c5b0d5",  # CH15 — light purple
    "#c49c94",  # CH16 — light brown
]

# Kept for backward compatibility with bode_widget
RUN_COLORS = CHANNEL_COLORS

# Per-channel marker symbols for EIS scatter plots
CHANNEL_SYMBOLS: list[str] = [
    "o", "s", "d", "t", "+", "x", "star", "p",
    "h", "t1", "t2", "t3", "o", "s", "d", "t",
]

# EIS technique identifiers
EIS_TECHNIQUES: frozenset[str] = frozenset({"eis", "geis"})

# Technique axis presets
_TECHNIQUE_AXES: dict[str, tuple[str, str, str, str, str, str]] = {
    "cv":  ("Potential", "Current", "V", "A", "set_potential", "current"),
    "lsv": ("Potential", "Current", "V", "A", "set_potential", "current"),
    "dpv": ("Potential", "Current", "V", "A", "set_potential", "current"),
    "swv": ("Potential", "Current", "V", "A", "set_potential", "current"),
    "npv": ("Potential", "Current", "V", "A", "set_potential", "current"),
    "acv": ("Potential", "Current", "V", "A", "set_potential", "current"),
    "fcv": ("Potential", "Current", "V", "A", "set_potential", "current"),
    "lsp": ("Potential", "Current", "V", "A", "set_potential", "current"),
    "pad": ("Potential", "Current", "V", "A", "set_potential", "current"),
    "ca":  ("Time", "Current", "s", "A", "time", "current"),
    "fca": ("Time", "Current", "s", "A", "time", "current"),
    "ca_alt_mux": ("Time", "Current", "s", "A", "time", "current"),
    "msa": ("Time", "Current", "s", "A", "time", "current"),
    "cp":  ("Time", "Potential", "s", "V", "time", "potential"),
    "ocp": ("Time", "Potential", "s", "V", "time", "potential"),
    "cp_alt_mux":  ("Time", "Potential", "s", "V", "time", "potential"),
    "ocp_alt_mux": ("Time", "Potential", "s", "V", "time", "potential"),
    "eis": ("Z\u2019 (real)", "-Z\u2033 (imag)", "\u03a9", "\u03a9",
            "zreal", "zimag"),
    "geis": ("Z\u2019 (real)", "-Z\u2033 (imag)", "\u03a9", "\u03a9",
             "zreal", "zimag"),
}

_DEFAULT_AXES = ("X", "Y", "", "", "", "")

# Pen styles used to distinguish same-channel curves across runs
_PEN_STYLES = [
    Qt.PenStyle.SolidLine,
    Qt.PenStyle.DashLine,
    Qt.PenStyle.DotLine,
    Qt.PenStyle.DashDotLine,
    Qt.PenStyle.DashDotDotLine,
]


class LivePlotWidget(pg.PlotWidget):
    """Real-time plot widget with per-run, per-channel curves.

    Colours are fixed per channel (CH1 is always blue, CH2 always orange,
    etc.).  When the same channel appears in multiple runs the pen style
    cycles (solid → dash → dot …) so the curves remain distinguishable.

    No legend is drawn on the plot — ``RunListPanel`` serves that role.

    Signals:
        curve_added(int, int, str): Emitted when a new curve is created.
            Payload: ``(run_id, channel, color_hex)``.
    """

    curve_added = pyqtSignal(int, int, str)  # run_id, channel, color

    def __init__(self, parent=None) -> None:
        super().__init__(parent=parent, background="w")

        self.technique: str = ""
        self.x_var: str = ""
        self.y_var: str = ""

        # (run_id, channel) → data buffers
        self._x: dict[tuple[int, int], list[float]] = {}
        self._y: dict[tuple[int, int], list[float]] = {}
        self._curves: dict[tuple[int, int], pg.PlotDataItem] = {}

        # run_id → run_name (for curve labels)
        self._run_names: dict[int, str] = {}
        # channel → how many times this channel has appeared (for style cycling)
        self._ch_run_count: dict[int, int] = {}

        self._current_run_id: int = -1
        self._auto_range_enabled: bool = True
        self._user_interacted: bool = False

        self._setup_plot()
        self.getPlotItem().getViewBox().sigRangeChangedManually.connect(
            self._on_manual_range_change
        )

    # ---- Setup -----------------------------------------------------------

    def _setup_plot(self) -> None:
        pi = self.getPlotItem()
        pi.showGrid(x=True, y=True, alpha=0.3)
        pi.setLabel("bottom", "X")
        pi.setLabel("left", "Y")
        # No legend — RunListPanel is the legend

    # ---- Properties -------------------------------------------------------

    @property
    def _is_eis(self) -> bool:
        return self.technique in EIS_TECHNIQUES

    # ---- Public API — technique -------------------------------------------

    def set_technique(self, technique: str) -> None:
        self.technique = technique.lower()
        axes = _TECHNIQUE_AXES.get(self.technique, _DEFAULT_AXES)
        x_label, y_label, x_unit, y_unit, self.x_var, self.y_var = axes
        pi = self.getPlotItem()
        pi.setLabel("bottom", x_label, units=x_unit or None)
        pi.setLabel("left",   y_label, units=y_unit or None)

    def set_axes(self, x_label: str, y_label: str) -> None:
        pi = self.getPlotItem()
        pi.setLabel("bottom", x_label)
        pi.setLabel("left", y_label)

    # ---- Public API — run management --------------------------------------

    def start_run(self, run_id: int, run_name: str) -> None:
        """Activate a new run so incoming data is routed to it.

        Args:
            run_id: Unique identifier for this run.
            run_name: Display name (used in curve tool-tips).
        """
        self._current_run_id = run_id
        self._run_names[run_id] = run_name

    def update_run_name(self, run_id: int, run_name: str) -> None:
        """Update the stored run name (no legend to refresh).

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
        curve = self._curves.get((run_id, channel))
        if curve is not None:
            curve.setVisible(visible)

    # ---- Public API — data ------------------------------------------------

    def add_point(self, channel: int, x: float, y: float) -> None:
        """Append a data point to the active run's channel curve.

        Args:
            channel: 1-indexed MUX channel number.
            x: X-axis value.
            y: Y-axis value.
        """
        run_id = self._current_run_id
        if run_id < 0:
            return
        key = (run_id, channel)
        if key not in self._curves:
            self._init_channel(run_id, channel)
        self._x[key].append(x)
        self._y[key].append(y)
        self._curves[key].setData(
            np.array(self._x[key]),
            np.array(self._y[key]),
        )
        if self._auto_range_enabled and not self._user_interacted:
            self.getPlotItem().enableAutoRange()

    def clear_plot(self) -> None:
        """Remove all curves and reset state."""
        for curve in self._curves.values():
            self.removeItem(curve)
        self._curves.clear()
        self._x.clear()
        self._y.clear()
        self._run_names.clear()
        self._ch_run_count.clear()
        self._current_run_id = -1
        self._user_interacted = False
        self._auto_range_enabled = True

    def reset(self) -> None:
        self.clear_plot()
        self.technique = ""
        self.x_var = ""
        self.y_var = ""
        pi = self.getPlotItem()
        pi.setLabel("bottom", "X")
        pi.setLabel("left", "Y")

    # ---- Public API — view ------------------------------------------------

    def enable_auto_range(self) -> None:
        self._user_interacted = False
        self._auto_range_enabled = True
        self.getPlotItem().enableAutoRange()

    def set_zoom_mode(self, box_zoom: bool) -> None:
        vb = self.getPlotItem().getViewBox()
        vb.setMouseMode(
            pg.ViewBox.RectMode if box_zoom else pg.ViewBox.PanMode
        )

    # ---- Slots ------------------------------------------------------------

    @pyqtSlot(object)
    def on_data_point(self, data_point: DataPoint) -> None:
        x = self._extract_x(data_point)
        y = self._extract_y(data_point)
        if x is not None and y is not None:
            self.add_point(data_point.channel, x, y)

    @pyqtSlot()
    def on_measurement_finished(self) -> None:
        self.enable_auto_range()

    # ---- Internal ---------------------------------------------------------

    def _init_channel(self, run_id: int, channel: int) -> None:
        """Create a curve for this (run, channel) pair and emit curve_added."""
        color = CHANNEL_COLORS[(channel - 1) % len(CHANNEL_COLORS)]
        # Cycle pen style if this channel has been seen in a previous run
        style_idx = self._ch_run_count.get(channel, 0)
        style = _PEN_STYLES[style_idx % len(_PEN_STYLES)]
        self._ch_run_count[channel] = style_idx + 1

        pen = pg.mkPen(color=color, width=2, style=style)
        plot_kwargs: dict = {"pen": pen}

        if self._is_eis:
            sym_idx = (channel - 1) % len(CHANNEL_SYMBOLS)
            plot_kwargs["symbol"] = CHANNEL_SYMBOLS[sym_idx]
            plot_kwargs["symbolSize"] = 8
            plot_kwargs["symbolBrush"] = pg.mkBrush(color)
            plot_kwargs["symbolPen"] = pg.mkPen(color)

        key = (run_id, channel)
        curve = self.plot([], [], **plot_kwargs)
        self._curves[key] = curve
        self._x[key] = []
        self._y[key] = []

        # Notify RunListPanel so it can add a row
        self.curve_added.emit(run_id, channel, color)
        logger.debug(
            "Curve created run=%d ch=%d color=%s style=%s",
            run_id, channel, color, style,
        )

    def _extract_x(self, dp: DataPoint) -> Optional[float]:
        if self.x_var == "time":
            val = dp.variables.get("time")
            return val if val is not None else dp.timestamp
        if self.x_var:
            return dp.variables.get(self.x_var)
        return dp.timestamp

    def _extract_y(self, dp: DataPoint) -> Optional[float]:
        if not self.y_var:
            return None
        val = dp.variables.get(self.y_var)
        if val is None:
            return None
        return -val if self.y_var == "zimag" else val

    def _on_manual_range_change(self) -> None:
        self._user_interacted = True
