"""GUI control panels for connection, technique, channels, and measurement.

Provides four panel widgets that compose together in the main window:

- ``ConnectionPanel`` -- COM port selection, connect/disconnect, status
- ``TechniquePanel`` -- technique dropdown with dynamic parameter fields
- ``ChannelPanel`` -- 4x4 grid of channel checkboxes (CH1-CH16)
- ``MeasurementControlPanel`` -- Start, Stop, Halt, Resume buttons

All panels emit signals for state changes. No panel performs serial I/O
directly; the main window wires panel signals to the engine and connection.
"""

from __future__ import annotations

import logging
import os
from typing import Any, Optional

from PyQt6.QtCore import Qt, QPoint, pyqtSignal
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from src.techniques.scripts import supported_techniques, technique_params

logger = logging.getLogger(__name__)

# -----------------------------------------------------------------------
# Friendly technique display names
# -----------------------------------------------------------------------

_TECHNIQUE_LABELS: dict[str, str] = {
    "cv": "Cyclic Voltammetry (CV)",
    "lsv": "Linear Sweep Voltammetry (LSV)",
    "dpv": "Differential Pulse Voltammetry (DPV)",
    "swv": "Square Wave Voltammetry (SWV)",
    "npv": "Normal Pulse Voltammetry (NPV)",
    "acv": "AC Voltammetry (ACV)",
    "ca": "Chronoamperometry (CA)",
    "fca": "Fixed-Potential CA (FCA)",
    "cp": "Chronopotentiometry (CP)",
    "ocp": "Open Circuit Potential (OCP)",
    "eis": "EIS (Potentiostatic)",
    "geis": "EIS (Galvanostatic)",
    "pad": "Preconcentration + DPV (PAD)",
    "lsp": "Linear Sweep Potentiometry (LSP)",
    "fcv": "Fast Cyclic Voltammetry (FCV)",
    "ca_alt_mux": "CA (MUX-Alternating)",
    "cp_alt_mux": "CP (MUX-Alternating)",
    "ocp_alt_mux": "OCP (MUX-Alternating)",
    "msa": "Multistep Amperometry (MSA)",
}

# Parameter display names and units for spin box labels
_PARAM_LABELS: dict[str, tuple[str, str]] = {
    "e_begin": ("E begin", "V"),
    "e_end": ("E end", "V"),
    "e_step": ("E step", "V"),
    "e_vertex1": ("E vertex 1", "V"),
    "e_vertex2": ("E vertex 2", "V"),
    "e_pulse": ("E pulse", "V"),
    "e_dc": ("E DC", "V"),
    "e_ac": ("E AC", "V"),
    "e_cond": ("E conditioning", "V"),
    "e_dep": ("E deposition", "V"),
    "e_eq": ("E equilibration", "V"),
    "scan_rate": ("Scan rate", "V/s"),
    "t_pulse": ("t pulse", "s"),
    "t_run": ("t run", "s"),
    "t_interval": ("t interval", "s"),
    "t_base": ("t base", "s"),
    "t_cond": ("t conditioning", "s"),
    "t_dep": ("t deposition", "s"),
    "t_eq": ("t equilibration", "s"),
    "use_ocp": ("Use OCP as DC bias", ""),
    "t_ocp": ("OCP measurement time", "s"),
    "amplitude": ("Amplitude", "V"),
    "frequency": ("Frequency", "Hz"),
    "freq_start": ("Freq start", "Hz"),
    "freq_end": ("Freq end", "Hz"),
    "i_dc": ("I DC", "A"),
    "i_ac": ("I AC", "A"),
    "n_scans": ("# Scans", ""),
    "n_freq": ("# Frequencies", ""),
    "cr": ("Current range", ""),
    "n_steps": ("# Steps (1-6)", ""),
    "n_cycles": ("# Cycles", ""),
    "e_step_1": ("E step 1", "V"),
    "t_step_1": ("t step 1", "s"),
    "e_step_2": ("E step 2", "V"),
    "t_step_2": ("t step 2", "s"),
    "e_step_3": ("E step 3", "V"),
    "t_step_3": ("t step 3", "s"),
    "e_step_4": ("E step 4", "V"),
    "t_step_4": ("t step 4", "s"),
    "e_step_5": ("E step 5", "V"),
    "t_step_5": ("t step 5", "s"),
    "e_step_6": ("E step 6", "V"),
    "t_step_6": ("t step 6", "s"),
}

# Current range options for combo box
_CURRENT_RANGES = [
    "100n", "2u", "4u", "8u", "16u",
    "32u", "63u", "100u", "1m", "10m", "100m",
]


# =======================================================================
# ConnectionPanel
# =======================================================================


class ConnectionPanel(QGroupBox):
    """COM port selection, connect/disconnect, and status display.

    Signals:
        connect_requested(str): Emitted with the selected port name
            when the user clicks Connect.
        disconnect_requested(): Emitted when the user clicks Disconnect.
    """

    connect_requested = pyqtSignal(str)
    disconnect_requested = pyqtSignal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__("Connection", parent)
        self._connected = False
        self.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed
        )
        self._setup_ui()

    def _setup_ui(self) -> None:
        """Build the panel layout."""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 10, 6, 6)
        layout.setSpacing(4)

        # Port + connect row (all on one line)
        row1 = QHBoxLayout()
        row1.setSpacing(4)
        self._port_combo = QComboBox()
        self._port_combo.setEditable(True)
        self._port_combo.setFixedHeight(26)
        row1.addWidget(self._port_combo, 1)

        self._refresh_btn = QPushButton("↺")
        self._refresh_btn.setFixedSize(26, 26)
        self._refresh_btn.setToolTip("Scan for available COM ports")
        self._refresh_btn.clicked.connect(self.refresh_ports)
        row1.addWidget(self._refresh_btn)

        self._connect_btn = QPushButton("Connect")
        self._connect_btn.setObjectName("start_btn")
        self._connect_btn.setFixedHeight(26)
        self._connect_btn.clicked.connect(self._on_connect_clicked)
        row1.addWidget(self._connect_btn)

        self._disconnect_btn = QPushButton("Disconnect")
        self._disconnect_btn.setFixedHeight(26)
        self._disconnect_btn.setEnabled(False)
        self._disconnect_btn.clicked.connect(self._on_disconnect_clicked)
        row1.addWidget(self._disconnect_btn)
        layout.addLayout(row1)

        # Status + firmware on one line
        row2 = QHBoxLayout()
        row2.setSpacing(6)
        self._status_label = QLabel("● Disconnected")
        self._status_label.setStyleSheet(
            "color: #8e8e93; font-weight: 600; font-size: 11px;"
        )
        row2.addWidget(self._status_label)
        self._firmware_label = QLabel("")
        self._firmware_label.setStyleSheet("color: #aeaeb2; font-size: 10px;")
        row2.addWidget(self._firmware_label)
        row2.addStretch()
        layout.addLayout(row2)

        # Initial port scan
        self.refresh_ports()

    # ---- Public API ------------------------------------------------------

    def refresh_ports(self) -> None:
        """Scan system for available serial ports and update combo box.

        On macOS, ``cu.*`` ports are listed before ``tty.*`` ports and
        ``tty.*`` counterparts of ``cu.*`` devices are hidden to avoid
        duplicates (``cu.*`` is the correct port for outgoing connections).
        """
        self._port_combo.clear()
        try:
            from serial.tools.list_ports import comports
            import sys

            ports = list(comports())

            if sys.platform == "darwin":
                # On macOS hide tty.* ports that have a cu.* counterpart
                cu_devices = {
                    p.device.replace("/dev/cu.", "/dev/tty.")
                    for p in ports
                    if p.device.startswith("/dev/cu.")
                }
                ports = [
                    p for p in ports
                    if not (
                        p.device.startswith("/dev/tty.")
                        and p.device in cu_devices
                    )
                ]
                # Sort: cu.* first, then everything else
                ports.sort(
                    key=lambda p: (
                        0 if p.device.startswith("/dev/cu.") else 1,
                        p.device,
                    )
                )
            else:
                ports.sort(key=lambda p: p.device)

            for port_info in ports:
                label = port_info.device
                if port_info.description and port_info.description != "n/a":
                    label += f" — {port_info.description}"
                self._port_combo.addItem(label, port_info.device)
        except ImportError:
            logger.warning("serial.tools.list_ports not available.")

    def selected_port(self) -> str:
        """Return the currently selected port device path.

        Returns:
            The port string (e.g., 'COM3' or '/dev/ttyUSB0').
            Falls back to the combo box text if no data is stored.
        """
        data = self._port_combo.currentData()
        if data:
            return str(data)
        return self._port_combo.currentText().split(" — ")[0].strip()

    def set_connected(self, firmware: str = "") -> None:
        """Update UI to reflect a connected state.

        Args:
            firmware: Firmware version string to display.
        """
        self._connected = True
        self._connect_btn.setEnabled(False)
        self._disconnect_btn.setEnabled(True)
        self._port_combo.setEnabled(False)
        self._refresh_btn.setEnabled(False)
        self._status_label.setText("● Connected")
        self._status_label.setStyleSheet(
            "color: #34c759; font-weight: 700; font-size: 12px;"
        )
        self._firmware_label.setText(firmware if firmware else "")

    def set_disconnected(self) -> None:
        """Update UI to reflect a disconnected state."""
        self._connected = False
        self._connect_btn.setEnabled(True)
        self._disconnect_btn.setEnabled(False)
        self._port_combo.setEnabled(True)
        self._refresh_btn.setEnabled(True)
        self._status_label.setText("● Disconnected")
        self._status_label.setStyleSheet(
            "color: #8e8e93; font-weight: 600; font-size: 12px;"
        )
        self._firmware_label.setText("")

    def set_error(self, message: str) -> None:
        """Display an error state.

        Args:
            message: Short error description to show.
        """
        self._status_label.setText(f"● {message}")
        self._status_label.setStyleSheet(
            "color: #ff3b30; font-weight: 700; font-size: 12px;"
        )

    @property
    def is_connected(self) -> bool:
        """Whether the panel reflects a connected state."""
        return self._connected

    # ---- Private slots ---------------------------------------------------

    def _on_connect_clicked(self) -> None:
        """Emit connect_requested with the selected port."""
        port = self.selected_port()
        if port:
            self.connect_requested.emit(port)
        else:
            self.set_error("No port selected")

    def _on_disconnect_clicked(self) -> None:
        """Emit disconnect_requested."""
        self.disconnect_requested.emit()


# =======================================================================
# TechniquePanel
# =======================================================================


class TechniquePanel(QGroupBox):
    """Technique selection with dynamic parameter fields.

    Uses ``supported_techniques()`` to populate the dropdown and
    ``technique_params()`` to generate appropriate spin boxes for
    each technique's default parameters.

    Signals:
        technique_changed(str): Emitted with the technique key when
            the user selects a different technique.
        params_changed(): Emitted when any parameter value changes.
        save_preset_requested(): Emitted when the user clicks Save.
    """

    technique_changed = pyqtSignal(str)
    params_changed = pyqtSignal()
    preset_selected = pyqtSignal(str)  # preset key
    save_preset_requested = pyqtSignal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__("Technique", parent)
        self._param_widgets: dict[str, QWidget] = {}
        self.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Expanding
        )
        self._setup_ui()

    def _setup_ui(self) -> None:
        """Build the panel layout."""
        layout = QVBoxLayout(self)
        layout.setSpacing(6)

        # Preset selector
        preset_row = QHBoxLayout()
        preset_row.addWidget(QLabel("Preset:"))
        self._preset_combo = QComboBox()
        self._preset_combo.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        self._preset_combo.addItem("(No Preset)", "")
        self._preset_combo.currentIndexChanged.connect(
            self._on_preset_selected
        )
        preset_row.addWidget(self._preset_combo, 1)

        self._save_preset_btn = QPushButton("Save...")
        self._save_preset_btn.setToolTip("Save current settings as preset")
        self._save_preset_btn.clicked.connect(
            self.save_preset_requested.emit
        )
        preset_row.addWidget(self._save_preset_btn)
        layout.addLayout(preset_row)

        # Separator
        sep = QFrame()
        sep.setFrameShape(QFrame.Shape.HLine)
        sep.setFrameShadow(QFrame.Shadow.Sunken)
        layout.addWidget(sep)

        # Technique selector
        selector_row = QHBoxLayout()
        selector_row.addWidget(QLabel("Technique:"))
        self._technique_combo = QComboBox()
        self._technique_combo.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )

        # Populate with supported techniques
        for tech_key in supported_techniques():
            label = _TECHNIQUE_LABELS.get(tech_key, tech_key.upper())
            self._technique_combo.addItem(label, tech_key)

        self._technique_combo.currentIndexChanged.connect(
            self._on_technique_selected
        )
        selector_row.addWidget(self._technique_combo, 1)
        layout.addLayout(selector_row)

        # Scrollable parameter area — expands to fill available dock space
        self._param_area = QScrollArea()
        self._param_area.setWidgetResizable(True)
        self._param_area.setFrameShape(QScrollArea.Shape.NoFrame)
        self._param_area.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        self._param_container = QWidget()
        self._param_layout = QGridLayout(self._param_container)
        self._param_layout.setContentsMargins(0, 4, 0, 0)
        self._param_area.setWidget(self._param_container)
        layout.addWidget(self._param_area)

        # Load params for the initial technique
        if self._technique_combo.count() > 0:
            self._load_params_for_technique(
                self._technique_combo.currentData()
            )

    # ---- Public API ------------------------------------------------------

    def selected_technique(self) -> str:
        """Return the currently selected technique key.

        Returns:
            Lowercase technique identifier (e.g., 'cv', 'dpv').
        """
        return self._technique_combo.currentData() or ""

    def get_params(self) -> dict[str, Any]:
        """Collect current parameter values from the spin boxes.

        Returns:
            Dict mapping parameter names to their current values.
        """
        params: dict[str, Any] = {}
        for name, widget in self._param_widgets.items():
            if isinstance(widget, QCheckBox):
                params[name] = widget.isChecked()
            elif isinstance(widget, QDoubleSpinBox):
                params[name] = widget.value()
            elif isinstance(widget, QSpinBox):
                params[name] = widget.value()
            elif isinstance(widget, QComboBox):
                params[name] = widget.currentText()
        return params

    def set_technique(self, technique: str) -> None:
        """Programmatically select a technique.

        Args:
            technique: Technique key (e.g., 'cv').
        """
        for i in range(self._technique_combo.count()):
            if self._technique_combo.itemData(i) == technique.lower():
                self._technique_combo.setCurrentIndex(i)
                return

    def set_params(self, params: dict[str, Any]) -> None:
        """Programmatically set parameter values.

        Only sets values for parameters that exist in the current
        technique's widget set.

        Args:
            params: Dict mapping parameter names to values.
        """
        for name, value in params.items():
            widget = self._param_widgets.get(name)
            if widget is None:
                continue
            if isinstance(widget, QCheckBox):
                widget.setChecked(bool(value))
            elif isinstance(widget, QDoubleSpinBox):
                widget.setValue(float(value))
            elif isinstance(widget, QSpinBox):
                widget.setValue(int(value))
            elif isinstance(widget, QComboBox):
                idx = widget.findText(str(value))
                if idx >= 0:
                    widget.setCurrentIndex(idx)

    def refresh_presets(
        self, presets: dict[str, str]
    ) -> None:
        """Reload the preset combo box.

        Args:
            presets: Dict mapping preset keys to display names.
        """
        self._preset_combo.blockSignals(True)
        self._preset_combo.clear()
        self._preset_combo.addItem("(No Preset)", "")
        for key, name in sorted(presets.items()):
            self._preset_combo.addItem(name, key)
        self._preset_combo.blockSignals(False)

    # ---- Internal --------------------------------------------------------

    def _on_preset_selected(self, index: int) -> None:
        """Handle preset combo box selection change."""
        key = self._preset_combo.itemData(index)
        if key:
            self.preset_selected.emit(key)

    def _on_technique_selected(self, index: int) -> None:
        """Handle technique combo box selection change."""
        tech_key = self._technique_combo.itemData(index)
        if tech_key:
            self._load_params_for_technique(tech_key)
            self.technique_changed.emit(tech_key)

    def _load_params_for_technique(self, technique: str) -> None:
        """Rebuild parameter fields for the selected technique.

        Args:
            technique: Technique key.
        """
        # Clear existing parameter widgets
        self._param_widgets.clear()
        while self._param_layout.count():
            item = self._param_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

        # Get default params for this technique
        try:
            defaults = technique_params(technique)
        except ValueError:
            logger.warning("No params for technique: %s", technique)
            return

        # Create a row for each parameter
        row = 0
        for param_name, default_value in defaults.items():
            label_text, unit = _PARAM_LABELS.get(
                param_name, (param_name, "")
            )
            display = f"{label_text}"
            if unit:
                display += f" ({unit})"

            label = QLabel(display)
            self._param_layout.addWidget(label, row, 0)

            widget = self._create_param_widget(
                param_name, default_value
            )
            self._param_layout.addWidget(widget, row, 1)
            self._param_widgets[param_name] = widget
            row += 1

        # Add vertical spacer at the bottom
        self._param_layout.setRowStretch(row, 1)

    def _create_param_widget(
        self, name: str, default: Any
    ) -> QWidget:
        """Create an appropriate input widget for a parameter.

        Args:
            name: Parameter name.
            default: Default value.

        Returns:
            A QDoubleSpinBox, QSpinBox, or QComboBox.
        """
        if name == "cr":
            # Current range uses a combo box
            combo = QComboBox()
            for cr in _CURRENT_RANGES:
                combo.addItem(cr)
            # Set to default
            idx = combo.findText(str(default))
            if idx >= 0:
                combo.setCurrentIndex(idx)
            combo.currentIndexChanged.connect(
                lambda: self.params_changed.emit()
            )
            return combo

        # bool must be checked before int because bool is a subclass of int
        if isinstance(default, bool):
            cb = QCheckBox()
            cb.setChecked(bool(default))
            cb.stateChanged.connect(lambda: self.params_changed.emit())
            return cb

        if isinstance(default, int):
            spin = QSpinBox()
            spin.setRange(0, 10000)
            spin.setValue(default)
            spin.valueChanged.connect(
                lambda: self.params_changed.emit()
            )
            return spin

        # Float parameter
        spin = QDoubleSpinBox()
        spin.setDecimals(6)
        spin.setRange(-10.0, 1e8)
        spin.setSingleStep(_guess_step(default))
        spin.setValue(float(default))
        spin.valueChanged.connect(
            lambda: self.params_changed.emit()
        )
        return spin


def _guess_step(value: float) -> float:
    """Guess a reasonable spin box step size from a default value.

    Args:
        value: The default parameter value.

    Returns:
        A step size (order-of-magnitude smaller than the value).
    """
    if value == 0:
        return 0.001
    abs_val = abs(value)
    if abs_val >= 100:
        return 1.0
    if abs_val >= 1:
        return 0.1
    if abs_val >= 0.01:
        return 0.001
    if abs_val >= 0.0001:
        return 0.00001
    return abs_val / 10.0


# =======================================================================
# _ChannelPopup — floating channel picker
# =======================================================================


class _ChannelPopup(QFrame):
    """Floating 4×4 channel picker that appears below the trigger button.

    Signals:
        channels_changed(list): Re-emitted whenever any checkbox toggles.
    """

    channels_changed = pyqtSignal(list)

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent, Qt.WindowType.Popup)
        self._checkboxes: list[QCheckBox] = []
        self.setStyleSheet(
            "QFrame { background: #ffffff; border: 1px solid #d2d2d7; "
            "border-radius: 10px; } "
            "QCheckBox { font-size: 12px; spacing: 4px; }"
        )
        self._setup_ui()

    def _setup_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(12, 10, 12, 10)
        outer.setSpacing(8)

        # 4×4 grid
        grid = QGridLayout()
        grid.setSpacing(6)
        for i in range(16):
            cb = QCheckBox(f"CH{i + 1}")
            cb.setChecked(i == 0)
            cb.toggled.connect(self._on_toggled)
            grid.addWidget(cb, i // 4, i % 4)
            self._checkboxes.append(cb)
        outer.addLayout(grid)

        # All / None
        sep = QFrame()
        sep.setFrameShape(QFrame.Shape.HLine)
        sep.setStyleSheet("background:#e5e5ea; border:none; max-height:1px;")
        outer.addWidget(sep)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(6)
        all_btn = QPushButton("All")
        all_btn.setFixedHeight(26)
        all_btn.clicked.connect(self._select_all)
        none_btn = QPushButton("None")
        none_btn.setFixedHeight(26)
        none_btn.clicked.connect(self._select_none)
        btn_row.addWidget(all_btn)
        btn_row.addWidget(none_btn)
        outer.addLayout(btn_row)

    def selected_channels(self) -> list[int]:
        return [i + 1 for i, cb in enumerate(self._checkboxes) if cb.isChecked()]

    def set_channels(self, channels: list[int]) -> None:
        for i, cb in enumerate(self._checkboxes):
            cb.blockSignals(True)
            cb.setChecked((i + 1) in channels)
            cb.blockSignals(False)
        self.channels_changed.emit(self.selected_channels())

    def _on_toggled(self) -> None:
        self.channels_changed.emit(self.selected_channels())

    def _select_all(self) -> None:
        for cb in self._checkboxes:
            cb.blockSignals(True)
            cb.setChecked(True)
            cb.blockSignals(False)
        self.channels_changed.emit(self.selected_channels())

    def _select_none(self) -> None:
        for cb in self._checkboxes:
            cb.blockSignals(True)
            cb.setChecked(False)
            cb.blockSignals(False)
        self.channels_changed.emit(self.selected_channels())


# =======================================================================
# ChannelPanel
# =======================================================================


class ChannelPanel(QGroupBox):
    """Compact channel selector: one button opens a floating picker popup.

    Signals:
        channels_changed(list): Emitted with selected 1-indexed channel
            numbers whenever the selection changes.
    """

    channels_changed = pyqtSignal(list)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__("Channels", parent)
        self._popup: Optional[_ChannelPopup] = None
        self.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed
        )
        self._setup_ui()

    def _setup_ui(self) -> None:
        layout = QHBoxLayout(self)
        layout.setContentsMargins(6, 10, 6, 6)
        layout.setSpacing(4)

        self._pick_btn = QPushButton("CH 1  ▾")
        self._pick_btn.setFixedHeight(26)
        self._pick_btn.setToolTip("Click to choose channels")
        self._pick_btn.clicked.connect(self._show_popup)
        layout.addWidget(self._pick_btn, 1)

    # ---- Public API ------------------------------------------------------

    def selected_channels(self) -> list[int]:
        """Return the list of 1-indexed selected channel numbers."""
        if self._popup is None:
            return [1]
        return self._popup.selected_channels()

    def select_all(self) -> None:
        """Check all 16 channel checkboxes."""
        if self._popup:
            self._popup._select_all()
            self._update_button_label()

    def select_none(self) -> None:
        """Uncheck all channel checkboxes."""
        if self._popup:
            self._popup._select_none()
            self._update_button_label()

    def set_channels(self, channels: list[int]) -> None:
        """Programmatically set which channels are checked."""
        self._ensure_popup()
        self._popup.set_channels(channels)
        self._update_button_label()

    # ---- Internal --------------------------------------------------------

    def _ensure_popup(self) -> None:
        if self._popup is None:
            self._popup = _ChannelPopup(self)
            self._popup.channels_changed.connect(self._on_channels_changed)

    def _show_popup(self) -> None:
        self._ensure_popup()
        # Position below the button
        btn_bottom_left = self._pick_btn.mapToGlobal(
            QPoint(0, self._pick_btn.height())
        )
        self._popup.adjustSize()
        self._popup.move(btn_bottom_left)
        self._popup.show()
        self._popup.raise_()

    def _on_channels_changed(self, channels: list[int]) -> None:
        self._update_button_label()
        self.channels_changed.emit(channels)

    def _update_button_label(self) -> None:
        channels = self.selected_channels()
        n = len(channels)
        if n == 0:
            label = "No channels  ▾"
        elif n == 1:
            label = f"CH {channels[0]}  ▾"
        elif n == 16:
            label = "All channels  ▾"
        else:
            label = f"{n} channels  ▾"
        self._pick_btn.setText(label)


# =======================================================================
# MeasurementControlPanel
# =======================================================================


class MeasurementControlPanel(QGroupBox):
    """Start, Stop (abort), Halt, and Resume buttons.

    Button enable/disable logic:

    - **Idle**: Start enabled, others disabled
    - **Running**: Stop and Halt enabled, Start disabled, Resume disabled
    - **Halted**: Resume and Stop enabled, Start and Halt disabled

    Signals:
        start_requested(): User clicked Start.
        stop_requested(): User clicked Stop (abort).
        halt_requested(): User clicked Halt.
        resume_requested(): User clicked Resume.
    """

    start_requested = pyqtSignal()
    stop_requested = pyqtSignal()
    halt_requested = pyqtSignal()
    resume_requested = pyqtSignal()
    auto_save_changed = pyqtSignal(bool)
    auto_save_dir_changed = pyqtSignal(str)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__("Measurement", parent)
        self._auto_save_dir: str = ""
        self.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed
        )
        self._setup_ui()
        self.set_idle()

    def _setup_ui(self) -> None:
        """Build the button layout."""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 10, 6, 6)
        layout.setSpacing(4)

        # Row 1: Start / Stop / Halt / Resume + run name
        row1 = QHBoxLayout()
        row1.setSpacing(4)

        self._start_btn = QPushButton("▶ Start")
        self._start_btn.setObjectName("start_btn")
        self._start_btn.setFixedHeight(26)
        self._start_btn.clicked.connect(self.start_requested.emit)
        row1.addWidget(self._start_btn)

        self._stop_btn = QPushButton("■ Stop")
        self._stop_btn.setObjectName("stop_btn")
        self._stop_btn.setFixedHeight(26)
        self._stop_btn.clicked.connect(self.stop_requested.emit)
        row1.addWidget(self._stop_btn)

        self._halt_btn = QPushButton("⏸")
        self._halt_btn.setToolTip("Halt measurement")
        self._halt_btn.setFixedSize(26, 26)
        self._halt_btn.clicked.connect(self.halt_requested.emit)
        row1.addWidget(self._halt_btn)

        self._resume_btn = QPushButton("▶")
        self._resume_btn.setToolTip("Resume measurement")
        self._resume_btn.setFixedSize(26, 26)
        self._resume_btn.clicked.connect(self.resume_requested.emit)
        row1.addWidget(self._resume_btn)
        layout.addLayout(row1)

        # Row 2: run name + auto-save on one line
        row2 = QHBoxLayout()
        row2.setSpacing(4)
        row2.addWidget(QLabel("Name:"))
        self._run_name_edit = QLineEdit()
        self._run_name_edit.setFixedHeight(24)
        self._run_name_edit.setPlaceholderText("Optional label…")
        row2.addWidget(self._run_name_edit, 1)

        self._auto_save_cb = QCheckBox("Auto-save")
        self._auto_save_cb.setToolTip("Auto-save CSV during measurement")
        self._auto_save_cb.toggled.connect(self._on_auto_save_toggled)
        row2.addWidget(self._auto_save_cb)

        self._browse_btn = QPushButton("…")
        self._browse_btn.setFixedSize(24, 24)
        self._browse_btn.setToolTip("Choose auto-save directory")
        self._browse_btn.clicked.connect(self._on_browse_clicked)
        row2.addWidget(self._browse_btn)
        layout.addLayout(row2)

        self._dir_label = QLabel("")
        self._dir_label.setStyleSheet("color: #aeaeb2; font-size: 10px;")
        layout.addWidget(self._dir_label)

    # ---- Public state management -----------------------------------------

    def set_idle(self) -> None:
        """Set button states for idle (no measurement running)."""
        self._start_btn.setEnabled(True)
        self._stop_btn.setEnabled(False)
        self._halt_btn.setEnabled(False)
        self._resume_btn.setEnabled(False)

    def set_running(self) -> None:
        """Set button states for an active measurement."""
        self._start_btn.setEnabled(False)
        self._stop_btn.setEnabled(True)
        self._halt_btn.setEnabled(True)
        self._resume_btn.setEnabled(False)

    def set_halted(self) -> None:
        """Set button states for a halted measurement."""
        self._start_btn.setEnabled(False)
        self._stop_btn.setEnabled(True)
        self._halt_btn.setEnabled(False)
        self._resume_btn.setEnabled(True)

    def set_disabled(self) -> None:
        """Disable all buttons (e.g., when not connected)."""
        self._start_btn.setEnabled(False)
        self._stop_btn.setEnabled(False)
        self._halt_btn.setEnabled(False)
        self._resume_btn.setEnabled(False)

    # ---- Run name API ----------------------------------------------------

    def run_name(self) -> str:
        """Return the current run name entered by the user.

        Returns:
            Stripped text from the run name field, or empty string.
        """
        return self._run_name_edit.text().strip()

    # ---- Auto-save API ---------------------------------------------------

    def is_auto_save_enabled(self) -> bool:
        """Return whether auto-save is checked."""
        return self._auto_save_cb.isChecked()

    def auto_save_directory(self) -> str:
        """Return the configured auto-save directory."""
        return self._auto_save_dir

    def set_auto_save(
        self, enabled: bool, directory: str = ""
    ) -> None:
        """Programmatically set auto-save state.

        Args:
            enabled: Whether to enable auto-save.
            directory: Output directory path.
        """
        self._auto_save_cb.blockSignals(True)
        self._auto_save_cb.setChecked(enabled)
        self._auto_save_cb.blockSignals(False)
        if directory:
            self._auto_save_dir = directory
            self._dir_label.setText(os.path.basename(directory))
            self._dir_label.setStyleSheet("font-size: 11px; color: #6e6e73;")
            self._dir_label.setToolTip(directory)

    # ---- Private slots ---------------------------------------------------

    def _on_auto_save_toggled(self, checked: bool) -> None:
        """Handle auto-save checkbox toggle."""
        self.auto_save_changed.emit(checked)

    def _on_browse_clicked(self) -> None:
        """Open directory picker for auto-save output."""
        path = QFileDialog.getExistingDirectory(
            self,
            "Select Auto-Save Directory",
            self._auto_save_dir or "",
        )
        if path:
            self._auto_save_dir = path
            self._dir_label.setText(os.path.basename(path))
            self._dir_label.setStyleSheet("font-size: 11px; color: #6e6e73;")
            self._dir_label.setToolTip(path)
            self.auto_save_dir_changed.emit(path)
