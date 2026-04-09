"""Container widget for EIS Nyquist/Bode plot switching with toolbar.

Wraps a ``LivePlotWidget`` (Nyquist) and ``BodePlotWidget`` (Bode) in a
stacked widget with:

* A **plot toolbar** (always visible): Auto-range button and Box Zoom toggle.
* An **EIS selector** (visible only for EIS/GEIS): combo box to switch
  between Nyquist and Bode views.
"""

from __future__ import annotations

import logging

from PyQt6.QtCore import pyqtSlot
from PyQt6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from src.data.models import DataPoint
from src.gui.bode_widget import BodePlotWidget
from src.gui.plot_widget import EIS_TECHNIQUES, LivePlotWidget

logger = logging.getLogger(__name__)


class EISPlotContainer(QWidget):
    """Switchable container for Nyquist and Bode EIS views with toolbar.

    For non-EIS techniques only the Nyquist (``LivePlotWidget``) is
    shown and the EIS selector row is hidden.  For EIS/GEIS the user
    can switch between Nyquist and Bode views via a combo box.

    The **plot toolbar** is always visible and provides:

    * **Auto** — resets the view to fit all data.
    * **Box Zoom** (toggle) — switches between rubber-band box selection
      zoom and the default pan/scroll mode.

    Attributes:
        nyquist: The Nyquist live-plot widget.
        bode: The Bode dual-subplot widget.
    """

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._technique: str = ""

        # -- Plot toolbar (always visible) ---------------------------------
        toolbar = QWidget()
        toolbar.setStyleSheet(
            "QWidget { background: #f2f2f7; border-bottom: 1px solid #e5e5ea; }"
        )
        tb_layout = QHBoxLayout(toolbar)
        tb_layout.setContentsMargins(8, 4, 8, 4)
        tb_layout.setSpacing(6)

        self._auto_btn = QPushButton("⟳  Fit")
        self._auto_btn.setToolTip("Reset view to fit all data")
        self._auto_btn.setFixedWidth(68)
        self._auto_btn.clicked.connect(self._on_auto)
        tb_layout.addWidget(self._auto_btn)

        self._box_btn = QPushButton("⬚  Box Zoom")
        self._box_btn.setCheckable(True)
        self._box_btn.setToolTip(
            "Toggle rubber-band box zoom\n"
            "Draw a box on the plot to zoom in; click Fit to reset"
        )
        self._box_btn.setFixedWidth(106)
        self._box_btn.toggled.connect(self._on_box_zoom_toggled)
        tb_layout.addWidget(self._box_btn)
        tb_layout.addStretch()

        # -- EIS selector row (visible only for EIS/GEIS) -----------------
        self._selector_row = QWidget()
        row_layout = QHBoxLayout(self._selector_row)
        row_layout.setContentsMargins(4, 2, 4, 2)
        row_layout.addWidget(QLabel("EIS View:"))

        self._combo = QComboBox()
        self._combo.addItem("Nyquist (Z\u2019 vs -Z\u2033)")
        self._combo.addItem("Bode (|Z| & Phase vs Freq)")
        row_layout.addWidget(self._combo)
        row_layout.addStretch()

        # -- Stacked plot widget -------------------------------------------
        self._stack = QStackedWidget()
        self.nyquist = LivePlotWidget(parent=self)
        self.bode = BodePlotWidget(parent=self)
        self._stack.addWidget(self.nyquist)   # index 0
        self._stack.addWidget(self.bode)      # index 1

        # -- Layout --------------------------------------------------------
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(toolbar)
        layout.addWidget(self._selector_row)
        layout.addWidget(self._stack)

        # EIS selector hidden by default
        self._selector_row.setVisible(False)

        # Connect combo to stack
        self._combo.currentIndexChanged.connect(
            self._stack.setCurrentIndex
        )

    # ---- Public API — technique / axis -----------------------------------

    def set_technique(self, technique: str) -> None:
        """Configure technique and show/hide the EIS selector.

        Args:
            technique: Lowercase technique identifier.
        """
        self._technique = technique.lower()
        is_eis = self._technique in EIS_TECHNIQUES
        self._selector_row.setVisible(is_eis)
        self.nyquist.set_technique(self._technique)
        if not is_eis:
            self._stack.setCurrentIndex(0)
            self._combo.setCurrentIndex(0)

    def set_axes(self, x_label: str, y_label: str) -> None:
        """Forward manual axis labels to the Nyquist widget only.

        Args:
            x_label: Label for the X (bottom) axis.
            y_label: Label for the Y (left) axis.
        """
        self.nyquist.set_axes(x_label, y_label)

    # ---- Public API — run management -------------------------------------

    def start_run(self, run_id: int, run_name: str) -> None:
        """Activate a new run on both sub-widgets.

        Args:
            run_id: Unique identifier for this run.
            run_name: Display name.
        """
        self.nyquist.start_run(run_id, run_name)
        self.bode.start_run(run_id, run_name)

    def update_run_name(self, run_id: int, run_name: str) -> None:
        """Update the run name on both Nyquist and Bode widgets.

        Args:
            run_id: Run whose name changed.
            run_name: New name.
        """
        self.nyquist.update_run_name(run_id, run_name)
        self.bode.update_run_name(run_id, run_name)

    def set_curve_visible(
        self, run_id: int, channel: int, visible: bool
    ) -> None:
        """Show or hide a single channel curve on both sub-widgets.

        Args:
            run_id: Run the curve belongs to.
            channel: 1-indexed channel number.
            visible: ``True`` to show, ``False`` to hide.
        """
        self.nyquist.set_curve_visible(run_id, channel, visible)
        self.bode.set_curve_visible(run_id, channel, visible)

    # ---- Public API — data / lifecycle ----------------------------------

    @pyqtSlot(object)
    def on_data_point(self, data_point: DataPoint) -> None:
        """Forward data to Nyquist always; also to Bode for EIS.

        Args:
            data_point: The decoded data point from the engine.
        """
        self.nyquist.on_data_point(data_point)
        if self._technique in EIS_TECHNIQUES:
            self.bode.on_data_point(data_point)

    def on_measurement_finished(self) -> None:
        """Forward measurement-finished to both sub-widgets."""
        self.nyquist.on_measurement_finished()
        self.bode.on_measurement_finished()

    def clear_plot(self) -> None:
        """Clear both sub-widgets."""
        self.nyquist.clear_plot()
        self.bode.clear_plot()

    def enable_auto_range(self) -> None:
        """Re-enable auto-range on both sub-widgets."""
        self.nyquist.enable_auto_range()
        self.bode.enable_auto_range()

    # ---- Toolbar slots --------------------------------------------------

    def _on_auto(self) -> None:
        """Reset the view to fit all visible data."""
        self.enable_auto_range()

    def _on_box_zoom_toggled(self, checked: bool) -> None:
        """Switch between box zoom and pan/zoom mouse mode.

        Args:
            checked: ``True`` when box zoom is active.
        """
        self.nyquist.set_zoom_mode(box_zoom=checked)
        self._box_btn.setText("☑  Box Zoom" if checked else "⬚  Box Zoom")
