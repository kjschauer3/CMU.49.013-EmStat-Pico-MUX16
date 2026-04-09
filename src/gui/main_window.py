"""Main application window for the EmStat Pico MUX16 Controller.

Assembles all GUI panels (connection, technique, channel, measurement
controls) with a live pyqtgraph plot in a dock-based QMainWindow layout.
Wires Qt signals between the control panels, measurement engine, and
plot widget so that data flows engine -> GUI exclusively through signals.

Typical launch::

    source ~/envs/cmu.49.013/Scripts/activate
    python -m src.gui.main_window

Or import and instantiate::

    from src.gui.main_window import MainWindow
    window = MainWindow()
    window.show()
"""

from __future__ import annotations

import logging
import os
import sys
from datetime import datetime
from typing import Optional

from PyQt6.QtCore import QObject, Qt, pyqtSignal, pyqtSlot
from PyQt6.QtGui import QAction
from PyQt6.QtWidgets import (
    QApplication,
    QDockWidget,
    QFileDialog,
    QInputDialog,
    QLabel,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from src.comms.serial_connection import PicoConnection, PicoConnectionError
from src.data.exporters import PsSessionExporter
from src.data.models import AutoSaveConfig, MeasurementResult, TechniqueConfig
from src.data.presets import Preset, PresetManager
from src.data.sequence import MeasurementSequence
from src.engine.measurement_engine import MeasurementEngine
from src.gui.controls import (
    ChannelPanel,
    ConnectionPanel,
    MeasurementControlPanel,
    TechniquePanel,
)
from src.gui.eis_plot_container import EISPlotContainer
from src.gui.plot_widget import LivePlotWidget
from src.gui.run_list_panel import RunListPanel
from src.gui.sequence_builder import SequenceBuilderPanel

logger = logging.getLogger(__name__)

# Application metadata
APP_NAME = "EmStat Pico MUX16 Controller"
APP_VERSION = "0.1.0"

# ---- Global application stylesheet (Apple / Fusion inspired) -------------
_APP_STYLESHEET = """
QWidget {
    font-family: "SF Pro Text", "Helvetica Neue", "Segoe UI", Arial, sans-serif;
    font-size: 13px;
    color: #1d1d1f;
}

/* ── Background ─────────────────────────────────────────── */
QMainWindow > QWidget,
QDialog { background: #f2f2f7; }

/* ── Group boxes ─────────────────────────────────────────── */
QGroupBox {
    background: #ffffff;
    border: 1px solid #d2d2d7;
    border-radius: 10px;
    margin-top: 18px;
    padding: 4px 6px 8px 6px;
}
QGroupBox::title {
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 12px;
    padding: 1px 6px;
    font-weight: 700;
    font-size: 11px;
    color: #8e8e93;
    background: #f2f2f7;
}

/* ── Buttons — default ──────────────────────────────────── */
QPushButton {
    background: #ffffff;
    color: #1d1d1f;
    border: 1px solid #d2d2d7;
    border-radius: 7px;
    padding: 5px 14px;
    font-weight: 500;
}
QPushButton:hover   { background: #f2f2f7; border-color: #aeaeb2; }
QPushButton:pressed { background: #e5e5ea; }
QPushButton:disabled { color: #c7c7cc; background: #f9f9fb;
                       border-color: #e5e5ea; }

/* ── Accent — green (Start / Run Sequence) ──────────────── */
QPushButton#start_btn,
QPushButton#run_btn {
    background: #34c759; color: #ffffff;
    border: none; font-weight: 700; padding: 4px 12px;
}
QPushButton#start_btn:hover,  QPushButton#run_btn:hover  { background: #30b552; }
QPushButton#start_btn:pressed,QPushButton#run_btn:pressed{ background: #2aa34a; }
QPushButton#start_btn:disabled,QPushButton#run_btn:disabled{
    background: #a8deb5; color: #ffffff; }

/* ── Accent — red (Stop) ────────────────────────────────── */
QPushButton#stop_btn,
QPushButton#seq_stop_btn {
    background: #ff3b30; color: #ffffff;
    border: none; font-weight: 700; padding: 4px 12px;
}
QPushButton#stop_btn:hover,      QPushButton#seq_stop_btn:hover  { background: #e8352b; }
QPushButton#stop_btn:pressed,    QPushButton#seq_stop_btn:pressed{ background: #d42f26; }
QPushButton#stop_btn:disabled,   QPushButton#seq_stop_btn:disabled{
    background: #ffb3af; color: #ffffff; }

/* ── Inputs ─────────────────────────────────────────────── */
QLineEdit, QDoubleSpinBox, QSpinBox, QComboBox {
    background: #ffffff;
    border: 1px solid #d2d2d7;
    border-radius: 7px;
    padding: 4px 8px;
    selection-background-color: #0071e3;
    selection-color: #ffffff;
}
QLineEdit:focus, QDoubleSpinBox:focus,
QSpinBox:focus,  QComboBox:focus    { border-color: #0071e3; }
QLineEdit:disabled, QDoubleSpinBox:disabled,
QSpinBox:disabled { background: #f5f5f7; color: #aeaeb2; }

QComboBox::drop-down { border: none; width: 24px; }
QComboBox QAbstractItemView {
    background: #ffffff;
    border: 1px solid #d2d2d7;
    selection-background-color: #0071e3;
    selection-color: #ffffff;
}

/* ── Check / radio ──────────────────────────────────────── */
QCheckBox { spacing: 6px; }
QCheckBox::indicator {
    width: 17px; height: 17px;
    border: 1.5px solid #c7c7cc;
    border-radius: 4px; background: #ffffff;
}
QCheckBox::indicator:checked  { background: #0071e3; border-color: #0071e3; }
QCheckBox::indicator:hover    { border-color: #8e8e93; }
QCheckBox::indicator:disabled { background: #f5f5f7; border-color: #e5e5ea; }

QRadioButton { spacing: 6px; }
QRadioButton::indicator {
    width: 17px; height: 17px;
    border: 1.5px solid #c7c7cc;
    border-radius: 9px; background: #ffffff;
}
QRadioButton::indicator:checked { background: #0071e3; border-color: #0071e3; }

/* ── Scroll bars ─────────────────────────────────────────── */
QScrollBar:vertical {
    background: transparent; width: 8px; margin: 0;
}
QScrollBar::handle:vertical {
    background: #c7c7cc; border-radius: 4px; min-height: 28px;
}
QScrollBar::handle:vertical:hover { background: #8e8e93; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }

QScrollBar:horizontal {
    background: transparent; height: 8px; margin: 0;
}
QScrollBar::handle:horizontal {
    background: #c7c7cc; border-radius: 4px; min-width: 28px;
}
QScrollBar::handle:horizontal:hover { background: #8e8e93; }
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal { width: 0; }

QScrollArea { background: transparent; border: none; }

/* ── List widget ─────────────────────────────────────────── */
QListWidget {
    background: #ffffff;
    border: 1px solid #d2d2d7;
    border-radius: 8px;
    outline: none;
}
QListWidget::item {
    padding: 5px 8px;
    border-radius: 5px;
    margin: 1px 2px;
}
QListWidget::item:selected          { background: #0071e3; color: #ffffff; }
QListWidget::item:hover:!selected   { background: #f2f2f7; }

/* ── Log console ─────────────────────────────────────────── */
QPlainTextEdit {
    background: #1c1c1e; color: #e5e5ea;
    border: none;
    font-family: "SF Mono", "Menlo", "Monaco", "Courier New", monospace;
    font-size: 11px;
    selection-background-color: #0071e3;
}

/* ── Menu bar ────────────────────────────────────────────── */
QMenuBar {
    background: #f2f2f7;
    border-bottom: 1px solid #d2d2d7;
    padding: 2px;
}
QMenuBar::item { padding: 4px 10px; border-radius: 5px; background: transparent; }
QMenuBar::item:selected { background: #e5e5ea; }

QMenu {
    background: #ffffff; border: 1px solid #d2d2d7;
    border-radius: 8px; padding: 4px;
}
QMenu::item         { padding: 5px 24px; border-radius: 5px; }
QMenu::item:selected{ background: #0071e3; color: #ffffff; }
QMenu::separator    { height: 1px; background: #e5e5ea; margin: 3px 8px; }

/* ── Status bar ──────────────────────────────────────────── */
QStatusBar {
    background: #e8e8ed;
    border-top: 1px solid #d2d2d7;
    font-size: 11px;
}
QStatusBar::item { border: none; }

/* ── Dock widgets ────────────────────────────────────────── */
QDockWidget { font-weight: 600; font-size: 12px; }
QDockWidget::title {
    background: #e8e8ed;
    padding: 5px 10px;
    border-bottom: 1px solid #d2d2d7;
    text-align: left;
}

/* ── Separators ──────────────────────────────────────────── */
QFrame[frameShape="4"] { background: #e5e5ea; border: none; max-height: 1px; }
QFrame[frameShape="5"] { background: #e5e5ea; border: none; max-width:  1px; }

/* ── Tooltips ────────────────────────────────────────────── */
QToolTip {
    background: #2c2c2e; color: #ffffff;
    border: none; border-radius: 6px;
    padding: 4px 8px; font-size: 12px;
}
"""


class _LogSignalBridge(QObject):
    """Thread-safe bridge: emits a signal so the GUI thread updates."""

    log_message = pyqtSignal(str)


class _LogHandler(logging.Handler):
    """Logging handler that appends formatted records to a QPlainTextEdit.

    Uses a signal to marshal messages from any thread to the GUI thread,
    since QWidget.appendPlainText must only be called from the GUI thread.
    """

    def __init__(self, text_widget: QPlainTextEdit) -> None:
        super().__init__()
        self._bridge = _LogSignalBridge()
        self._bridge.log_message.connect(text_widget.appendPlainText)

    def emit(self, record: logging.LogRecord) -> None:
        msg = self.format(record)
        self._bridge.log_message.emit(msg)


class MainWindow(QMainWindow):
    """Main application window for the EmStat Pico MUX16 Controller.

    Provides a dock-based layout with:

    * **Left panel** -- Connection, Technique, Channel, and Measurement
      control panels stacked vertically.
    * **Centre** -- Live pyqtgraph plot widget with toolbar (auto-range,
      box zoom) for real-time data.
    * **Right (Sequence tab)** -- Sequence builder panel.
    * **Right (Runs tab)** -- PSTrace-style run list: per-run show/hide
      toggle and inline rename (live, even during measurement).
    * **Bottom** -- Log console showing application messages.
    * **Status bar** -- Connection state, measurement progress, and
      current channel indicator.
    * **Menu bar** -- File (export, quit), Device (connect, disconnect),
      Help (about).

    All serial I/O is delegated to ``PicoConnection`` and
    ``MeasurementEngine``; the GUI thread never performs blocking I/O.
    """

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(APP_NAME)
        self.resize(1280, 800)

        # Core objects
        self._connection = PicoConnection()
        self._engine = MeasurementEngine(parent=self)
        self._last_result: Optional[MeasurementResult] = None
        self._last_results: list[MeasurementResult] = []
        self._preset_mgr = PresetManager()
        self._auto_save_active = False
        self._sequence_active = False

        # Run tracking — each measurement (or sequence step) is one run
        self._run_counter: int = 0
        self._current_run_id: int = -1
        self._run_id_to_result: dict[int, MeasurementResult] = {}
        self._run_id_to_name: dict[int, str] = {}
        # Name to use for the next run (set before the engine starts)
        self._pending_run_name: str = ""
        # Sequence stored so we can look up step labels
        self._current_sequence: Optional[MeasurementSequence] = None

        # Build UI
        self._build_central_widget()
        self._build_control_dock()
        self._build_right_docks()
        self._build_log_dock()
        self._build_menu_bar()
        self._build_status_bar()

        # Wire signals
        self._wire_signals()

        # Load presets into UI
        self._load_presets_into_ui()

        # Initial state
        self._update_ui_disconnected()

    # ------------------------------------------------------------------
    # UI construction
    # ------------------------------------------------------------------

    def _build_central_widget(self) -> None:
        """Create the EIS plot container as the central widget."""
        self._plot_container = EISPlotContainer(parent=self)
        self._plot = self._plot_container.nyquist
        self.setCentralWidget(self._plot_container)

    def _build_control_dock(self) -> None:
        """Build left dock with stacked control panels."""
        dock = QDockWidget("Controls", self)
        dock.setFeatures(
            QDockWidget.DockWidgetFeature.DockWidgetMovable
            | QDockWidget.DockWidgetFeature.DockWidgetFloatable
        )
        dock.setMinimumWidth(200)
        dock.setMaximumWidth(280)

        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)

        self._conn_panel = ConnectionPanel()
        layout.addWidget(self._conn_panel)

        self._tech_panel = TechniquePanel()
        layout.addWidget(self._tech_panel, 1)  # takes all spare vertical space

        self._chan_panel = ChannelPanel()
        layout.addWidget(self._chan_panel)

        self._meas_panel = MeasurementControlPanel()
        layout.addWidget(self._meas_panel)
        dock.setWidget(container)
        self.addDockWidget(Qt.DockWidgetArea.LeftDockWidgetArea, dock)

    def _build_right_docks(self) -> None:
        """Build right docks: Sequence builder and Run list, tabbed."""
        # Sequence dock
        seq_dock = QDockWidget("Sequence", self)
        seq_dock.setFeatures(
            QDockWidget.DockWidgetFeature.DockWidgetMovable
            | QDockWidget.DockWidgetFeature.DockWidgetFloatable
        )
        self._seq_panel = SequenceBuilderPanel()
        seq_dock.setWidget(self._seq_panel)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, seq_dock)

        # Run list dock — tabbed on top of the sequence dock
        run_dock = QDockWidget("Runs", self)
        run_dock.setFeatures(
            QDockWidget.DockWidgetFeature.DockWidgetMovable
            | QDockWidget.DockWidgetFeature.DockWidgetFloatable
        )
        self._run_list = RunListPanel()
        run_dock.setWidget(self._run_list)
        self.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, run_dock)
        self.tabifyDockWidget(seq_dock, run_dock)

        # Show sequence tab by default
        seq_dock.raise_()
        self._run_dock = run_dock

    def _build_log_dock(self) -> None:
        """Build bottom dock with a log console."""
        dock = QDockWidget("Log", self)
        dock.setFeatures(
            QDockWidget.DockWidgetFeature.DockWidgetMovable
            | QDockWidget.DockWidgetFeature.DockWidgetFloatable
        )

        self._log_text = QPlainTextEdit()
        self._log_text.setReadOnly(True)
        self._log_text.setMaximumBlockCount(2000)
        dock.setWidget(self._log_text)
        self.addDockWidget(Qt.DockWidgetArea.BottomDockWidgetArea, dock)

        # Attach a logging handler to the root logger
        handler = _LogHandler(self._log_text)
        handler.setFormatter(
            logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")
        )
        logging.getLogger().addHandler(handler)

    def _build_menu_bar(self) -> None:
        """Create the menu bar with File, Device, and Help menus."""
        menu_bar = self.menuBar()

        # -- File menu ----
        file_menu = menu_bar.addMenu("&File")

        self._export_action = QAction("&Export Results...", self)
        self._export_action.setShortcut("Ctrl+E")
        self._export_action.setEnabled(False)
        self._export_action.triggered.connect(self._on_export)
        file_menu.addAction(self._export_action)

        file_menu.addSeparator()

        quit_action = QAction("&Quit", self)
        quit_action.setShortcut("Ctrl+Q")
        quit_action.triggered.connect(self.close)
        file_menu.addAction(quit_action)

        # -- Device menu ----
        device_menu = menu_bar.addMenu("&Device")

        self._connect_action = QAction("&Connect", self)
        self._connect_action.triggered.connect(self._on_connect)
        device_menu.addAction(self._connect_action)

        self._disconnect_action = QAction("&Disconnect", self)
        self._disconnect_action.setEnabled(False)
        self._disconnect_action.triggered.connect(self._on_disconnect)
        device_menu.addAction(self._disconnect_action)

        # -- Help menu ----
        help_menu = menu_bar.addMenu("&Help")

        about_action = QAction("&About", self)
        about_action.triggered.connect(self._on_about)
        help_menu.addAction(about_action)

    def _build_status_bar(self) -> None:
        """Create permanent status bar widgets."""
        self._status_conn = QLabel("● Disconnected")
        self._status_conn.setStyleSheet(
            "padding: 2px 10px; font-size: 11px; color: #8e8e93;"
        )
        self.statusBar().addPermanentWidget(self._status_conn)

        sep1 = QLabel("|")
        sep1.setStyleSheet("color: #c7c7cc; padding: 0;")
        self.statusBar().addPermanentWidget(sep1)

        self._status_progress = QLabel("Idle")
        self._status_progress.setStyleSheet(
            "padding: 2px 10px; font-size: 11px; color: #6e6e73;"
        )
        self.statusBar().addPermanentWidget(self._status_progress)

        sep2 = QLabel("|")
        sep2.setStyleSheet("color: #c7c7cc; padding: 0;")
        self.statusBar().addPermanentWidget(sep2)

        self._status_channel = QLabel("CH —")
        self._status_channel.setStyleSheet(
            "padding: 2px 10px; font-size: 11px; color: #6e6e73;"
        )
        self.statusBar().addPermanentWidget(self._status_channel)

        self.statusBar().showMessage("Ready")

    # ------------------------------------------------------------------
    # Signal wiring
    # ------------------------------------------------------------------

    def _wire_signals(self) -> None:
        """Connect all panel, engine, and plot signals."""
        # Connection panel -> main window
        self._conn_panel.connect_requested.connect(self._on_connect)
        self._conn_panel.disconnect_requested.connect(
            self._on_disconnect
        )

        # Technique panel -> plot container
        self._tech_panel.technique_changed.connect(
            self._plot_container.set_technique
        )

        # Measurement controls -> engine actions
        self._meas_panel.start_requested.connect(
            self._on_start_measurement
        )
        self._meas_panel.stop_requested.connect(
            self._on_stop_measurement
        )
        self._meas_panel.halt_requested.connect(
            self._on_halt_measurement
        )
        self._meas_panel.resume_requested.connect(
            self._on_resume_measurement
        )

        # Preset selector -> main window
        self._tech_panel.preset_selected.connect(
            self._on_preset_selected
        )

        # Save preset button -> main window
        self._tech_panel.save_preset_requested.connect(
            self._on_save_preset
        )

        # Sequence panel signals
        self._seq_panel.run_sequence_requested.connect(
            self._on_run_sequence
        )
        self._seq_panel.stop_requested.connect(
            self._on_stop_measurement
        )

        # Run list panel signals
        self._run_list.visibility_changed.connect(
            self._on_run_visibility_changed
        )
        self._run_list.name_changed.connect(
            self._on_run_name_changed
        )
        self._run_list.clear_requested.connect(
            self._on_run_list_clear
        )

        # Plot curve_added → populate run list rows
        self._plot_container.nyquist.curve_added.connect(
            self._on_curve_added
        )

        # Engine signals -> GUI updates
        self._engine.data_point_ready.connect(
            self._plot_container.on_data_point
        )
        self._engine.measurement_started.connect(
            self._on_measurement_started
        )
        self._engine.measurement_finished.connect(
            self._on_measurement_finished
        )
        self._engine.measurement_error.connect(
            self._on_measurement_error
        )
        self._engine.channel_changed.connect(
            self._on_channel_changed
        )
        self._engine.auto_save_completed.connect(
            self._on_auto_save_completed
        )
        self._engine.sequence_step_started.connect(
            self._on_sequence_step_started
        )
        self._engine.sequence_finished.connect(
            self._on_sequence_finished
        )

    # ------------------------------------------------------------------
    # Connection handling
    # ------------------------------------------------------------------

    @pyqtSlot(str)
    @pyqtSlot()
    def _on_connect(self, port: str = "") -> None:
        """Handle connect request from panel or menu.

        Args:
            port: COM port path. If empty, reads from the connection
                panel's current selection.
        """
        if not port:
            port = self._conn_panel.selected_port()
        if not port:
            self._conn_panel.set_error("No port selected")
            return

        try:
            self._connection.connect(port)
        except PicoConnectionError as exc:
            self._conn_panel.set_error(str(exc))
            logger.error("Connection failed: %s", exc)
            return

        firmware = self._connection.firmware_version or ""
        self._conn_panel.set_connected(firmware)
        self._update_ui_connected()
        logger.info(
            "Connected to %s (firmware: %s)", port, firmware
        )

    @pyqtSlot()
    def _on_disconnect(self) -> None:
        """Handle disconnect request."""
        if self._engine.isRunning():
            self._engine.abort()
            self._engine.wait(3000)

        self._connection.disconnect()
        self._conn_panel.set_disconnected()
        self._update_ui_disconnected()
        logger.info("Disconnected.")

    # ------------------------------------------------------------------
    # Measurement lifecycle
    # ------------------------------------------------------------------

    @pyqtSlot()
    def _on_start_measurement(self) -> None:
        """Gather config from panels and start the measurement engine."""
        if not self._connection.is_connected:
            self.statusBar().showMessage("Not connected to device.")
            return

        technique = self._tech_panel.selected_technique()
        params = self._tech_panel.get_params()
        channels = self._chan_panel.selected_channels()

        if not channels:
            QMessageBox.warning(
                self,
                "No Channels",
                "Select at least one channel before starting.",
            )
            return

        # Build auto-save config if enabled
        auto_save = None
        if self._meas_panel.is_auto_save_enabled():
            auto_dir = self._meas_panel.auto_save_directory()
            if not auto_dir:
                auto_dir = os.path.join(
                    os.path.dirname(os.path.abspath(__file__)),
                    "..", "..", "exports",
                )
                auto_dir = os.path.normpath(auto_dir)
            auto_save = AutoSaveConfig(
                enabled=True, output_dir=auto_dir
            )
            self._auto_save_active = True

        run_name = self._meas_panel.run_name() or technique.upper()
        self._pending_run_name = run_name
        self._current_sequence = None

        config = TechniqueConfig(
            technique=technique,
            params=params,
            channels=channels,
            auto_save=auto_save,
            continuous=False,
            run_name=run_name,
        )

        self._plot_container.set_technique(technique)

        try:
            self._engine.start_measurement(self._connection, config)
        except RuntimeError as exc:
            QMessageBox.warning(self, "Engine Busy", str(exc))

    @pyqtSlot()
    def _on_stop_measurement(self) -> None:
        """Abort the running measurement."""
        self._engine.abort()

    @pyqtSlot()
    def _on_halt_measurement(self) -> None:
        """Pause the running measurement."""
        self._engine.halt()
        self._meas_panel.set_halted()
        self._status_progress.setText("Halted")

    @pyqtSlot()
    def _on_resume_measurement(self) -> None:
        """Resume a halted measurement."""
        self._engine.resume()
        self._meas_panel.set_running()
        self._status_progress.setText("Running")

    @pyqtSlot(str)
    def _on_measurement_started(self, technique: str) -> None:
        """Handle measurement_started signal from engine.

        Allocates a new run ID, picks a colour, registers it with the
        plot container and the run list panel.
        """
        # Allocate run
        run_id = self._run_counter
        self._run_counter += 1
        self._current_run_id = run_id
        run_name = self._pending_run_name or technique.upper()

        # In sequence mode set_technique isn't called before the engine
        # starts, so do it now from the technique name.
        if self._sequence_active:
            self._plot_container.set_technique(technique)

        # Register with plot (run list rows are added via curve_added signal)
        self._plot_container.start_run(run_id, run_name)
        self._run_id_to_name[run_id] = run_name

        # EIS I/V popup — for sequence mode, get params from current step
        if not self._sequence_active:
            self._meas_panel.set_running()

        self._status_progress.setText(
            f"Running: {technique.upper()}"
        )
        self.statusBar().showMessage(
            f"Measurement started: {technique.upper()}"
        )
        logger.info("Measurement started: %s (run %d)", technique, run_id)

    @pyqtSlot(object)
    def _on_measurement_finished(
        self, result: MeasurementResult
    ) -> None:
        """Handle measurement_finished signal from engine.

        In single-measurement mode: stores result, updates UI to idle,
        and prompts for export.  In sequence mode: updates plot and
        status only; the sequence runner manages panel state.
        """
        run_id = self._current_run_id
        self._run_id_to_result[run_id] = result
        self._last_result = result
        self._last_results = list(self._run_id_to_result.values())
        self._export_action.setEnabled(True)
        self._plot_container.on_measurement_finished()

        # Sync run name from result (engine may have set a step label)
        if result.run_name:
            self._run_list.update_run_name(run_id, result.run_name)
            self._plot_container.update_run_name(run_id, result.run_name)
            self._run_id_to_name[run_id] = result.run_name

        n_points = result.num_points
        n_channels = len(result.measured_channels)
        logger.info(
            "Measurement complete: %d points, %d channel(s).",
            n_points,
            n_channels,
        )

        # Sequence mode: don't change panels or prompt export per step
        if self._sequence_active:
            self.statusBar().showMessage(
                f"Step complete: {n_points} points "
                f"across {n_channels} channel(s)"
            )
            return

        self._meas_panel.set_idle()
        self._status_progress.setText("Idle")
        self.statusBar().showMessage(
            f"Measurement complete: {n_points} points "
            f"across {n_channels} channel(s)"
        )

        if self._auto_save_active:
            self._auto_save_active = False
            QMessageBox.information(
                self,
                "Auto-Save Complete",
                f"Data auto-saved during measurement.\n"
                f"{n_points} points across {n_channels} channel(s).\n\n"
                "Use File > Export for additional formats.",
            )
        else:
            self._prompt_export(result)

    @pyqtSlot(str)
    def _on_measurement_error(self, message: str) -> None:
        """Handle measurement_error signal from engine."""
        if self._sequence_active:
            self._sequence_active = False
            self._seq_panel.set_idle()
        self._meas_panel.set_idle()
        self._status_progress.setText("Error")
        self.statusBar().showMessage(f"Error: {message}")
        logger.error("Measurement error: %s", message)

        # Enable export if we collected any data (e.g. abort mid-EIS)
        if (
            self._engine.result is not None
            and self._engine.result.num_points > 0
        ):
            run_id = self._current_run_id
            self._run_id_to_result[run_id] = self._engine.result
            self._last_result = self._engine.result
            self._last_results = list(self._run_id_to_result.values())
            self._export_action.setEnabled(True)

        if "aborted" not in message.lower():
            QMessageBox.critical(
                self, "Measurement Error", message
            )

    @pyqtSlot(int)
    def _on_channel_changed(self, channel: int) -> None:
        """Update status bar with the current MUX channel."""
        self._status_channel.setText(f"CH {channel}")

    # ------------------------------------------------------------------
    # Sequence
    # ------------------------------------------------------------------

    @pyqtSlot(object)
    def _on_run_sequence(self, sequence: MeasurementSequence) -> None:
        """Start a measurement sequence from the sequence builder panel."""
        if not self._connection.is_connected:
            self.statusBar().showMessage("Not connected to device.")
            return

        self._sequence_active = True
        self._current_sequence = sequence
        self._meas_panel.set_disabled()

        try:
            self._engine.start_sequence(self._connection, sequence)
            self._seq_panel.set_running()
        except RuntimeError as exc:
            self._sequence_active = False
            self._current_sequence = None
            self._meas_panel.set_idle()
            QMessageBox.warning(self, "Engine Busy", str(exc))

    @pyqtSlot(int, int)
    def _on_sequence_step_started(
        self, step_idx: int, total: int
    ) -> None:
        """Highlight the active step and set pending run name."""
        # Derive the step label from the stored sequence
        if self._current_sequence is not None:
            steps = self._current_sequence.steps
            n_steps = len(steps)
            if n_steps > 0:
                local_idx = step_idx % n_steps
                step = steps[local_idx]
                if step.step_type == "measurement":
                    self._pending_run_name = (
                        step.label
                        or f"{step.technique.upper()} step {local_idx + 1}"
                    )
                else:
                    self._pending_run_name = (
                        f"Wait {step.wait_seconds:.0f}s"
                    )

        self._seq_panel.highlight_step(step_idx % len(
            self._current_sequence.steps
        ) if self._current_sequence else step_idx)
        self._status_progress.setText(
            f"Sequence {step_idx + 1}/{total}"
        )
        self.statusBar().showMessage(
            f"Sequence: running step {step_idx + 1} of {total}"
        )

    @pyqtSlot(object)
    def _on_sequence_finished(
        self, results: list
    ) -> None:
        """Handle sequence_finished signal from engine."""
        self._sequence_active = False
        self._current_sequence = None
        self._seq_panel.set_idle()
        self._meas_panel.set_idle()
        self._status_progress.setText("Idle")
        n = len(results)
        self.statusBar().showMessage(
            f"Sequence complete: {n} measurement(s) finished"
        )
        logger.info("Sequence complete: %d measurements.", n)

        if results:
            self._last_results = list(self._run_id_to_result.values())
            self._last_result = results[-1]
            self._export_action.setEnabled(True)
            self._prompt_export_sequence(results)

    # ------------------------------------------------------------------
    # Run list panel handlers
    # ------------------------------------------------------------------

    @pyqtSlot(int, int, str)
    def _on_curve_added(
        self, run_id: int, channel: int, color: str
    ) -> None:
        """Add a row to the run list when a new channel curve is created.

        Args:
            run_id: Run the curve belongs to.
            channel: 1-indexed channel number.
            color: CSS colour hex string for the swatch.
        """
        run_name = self._run_id_to_name.get(run_id, f"Run {run_id + 1}")
        name = f"{run_name} CH{channel}"
        self._run_list.add_curve(run_id, channel, name, color)
        self._run_dock.raise_()

    @pyqtSlot(int, int, bool)
    def _on_run_visibility_changed(
        self, run_id: int, channel: int, visible: bool
    ) -> None:
        """Show or hide a single channel curve on the plot.

        Args:
            run_id: Run whose curve visibility changed.
            channel: 1-indexed channel number.
            visible: ``True`` to show, ``False`` to hide.
        """
        self._plot_container.set_curve_visible(run_id, channel, visible)

    @pyqtSlot(int, int, str)
    def _on_run_name_changed(
        self, run_id: int, channel: int, name: str
    ) -> None:
        """Rename a curve row and update the stored result.

        Args:
            run_id: Run whose curve was renamed.
            channel: 1-indexed channel number.
            name: New display name.
        """
        result = self._run_id_to_result.get(run_id)
        if result is not None:
            result.run_name = name

    @pyqtSlot()
    def _on_run_list_clear(self) -> None:
        """Clear the plot and all stored run data."""
        self._plot_container.clear_plot()
        self._run_counter = 0
        self._current_run_id = -1
        self._run_id_to_result.clear()
        self._run_id_to_name.clear()
        self._last_results = []
        self._last_result = None
        self._export_action.setEnabled(False)

    # ------------------------------------------------------------------
    # Export
    # ------------------------------------------------------------------

    def _prompt_export(self, result: MeasurementResult) -> None:
        """Ask the user whether to export results after measurement.

        Args:
            result: The completed measurement result.
        """
        reply = QMessageBox.question(
            self,
            "Export Results",
            f"Measurement complete ({result.num_points} points).\n"
            "Export results to CSV and .pssession?",
            QMessageBox.StandardButton.Yes
            | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if reply == QMessageBox.StandardButton.Yes:
            self._do_export([result])

    def _prompt_export_sequence(
        self, results: list[MeasurementResult]
    ) -> None:
        """Ask whether to export after a sequence finishes.

        Args:
            results: All measurement results from the sequence.
        """
        n_steps = len(results)
        n_points = sum(r.num_points for r in results)
        reply = QMessageBox.question(
            self,
            "Export Results",
            f"Sequence complete ({n_steps} steps, {n_points} points).\n"
            "Export all results to a single CSV and .pssession?",
            QMessageBox.StandardButton.Yes
            | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if reply == QMessageBox.StandardButton.Yes:
            self._do_export(results)

    @pyqtSlot()
    def _on_export(self) -> None:
        """Handle File > Export menu action."""
        if self._last_results:
            self._do_export(self._last_results)
        else:
            QMessageBox.information(
                self,
                "No Data",
                "No measurement results to export.",
            )

    def _do_export(
        self, results: list[MeasurementResult]
    ) -> None:
        """Export measurement results to a user-chosen directory.

        Writes a single combined ``results.csv`` containing all channels
        and all runs, plus a ``.pssession`` file for the last result.

        Args:
            results: One or more measurement results to export.
        """
        if not results:
            return

        default_dir = os.path.join(
            os.path.dirname(os.path.abspath(__file__)),
            "..",
            "..",
            "exports",
        )
        default_dir = os.path.normpath(default_dir)

        directory = QFileDialog.getExistingDirectory(
            self,
            "Select Export Directory",
            default_dir,
            QFileDialog.Option.ShowDirsOnly,
        )
        if not directory:
            return

        # Create timestamped subdirectory
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        technique = results[0].technique or "unknown"
        export_dir = os.path.join(
            directory, f"{timestamp}_{technique}"
        )
        os.makedirs(export_dir, exist_ok=True)

        try:
            from src.data.exporters import CSVExporter

            exporter = CSVExporter()
            exporter.export_combined(results, export_dir)

            # Write .pssession for the last result
            last = results[-1]
            pssession_path = os.path.join(
                export_dir, f"{last.technique}.pssession"
            )
            ps_exporter = PsSessionExporter()
            ps_exporter.export_pssession(last, pssession_path)

            self.statusBar().showMessage(
                f"Results exported to {export_dir}"
            )
            logger.info("Results exported to %s", export_dir)
        except Exception as exc:
            logger.error("Export failed: %s", exc)
            QMessageBox.critical(
                self, "Export Error", f"Export failed: {exc}"
            )

    # ------------------------------------------------------------------
    # Presets and auto-save
    # ------------------------------------------------------------------

    def _load_presets_into_ui(self) -> None:
        """Populate the technique panel preset combo box."""
        presets = {
            k: p.name
            for k, p in self._preset_mgr.get_all().items()
        }
        self._tech_panel.refresh_presets(presets)

    @pyqtSlot()
    def _on_save_preset(self) -> None:
        """Prompt the user for a name and save current settings."""
        name, ok = QInputDialog.getText(
            self,
            "Save Preset",
            "Preset name:",
        )
        if not ok or not name.strip():
            return
        name = name.strip()

        key = name.lower().replace(" ", "_")

        technique = self._tech_panel.selected_technique()
        params = self._tech_panel.get_params()
        channels = self._chan_panel.selected_channels()
        auto_save = self._meas_panel.is_auto_save_enabled()

        preset = Preset(
            name=name,
            technique=technique,
            params=params,
            channels=channels,
            auto_save=auto_save,
            description=f"User preset: {name}",
        )
        self._preset_mgr.add_preset(key, preset)
        self._load_presets_into_ui()
        self.statusBar().showMessage(f"Preset saved: {name}")
        logger.info("Saved preset: %s (key=%s)", name, key)

    @pyqtSlot(str)
    def _on_preset_selected(self, key: str) -> None:
        """Load a preset into the technique, channel, and auto-save panels."""
        preset = self._preset_mgr.get_preset(key)
        if preset is None:
            return

        self._tech_panel.set_technique(preset.technique)
        self._tech_panel.set_params(preset.params)
        self._chan_panel.set_channels(preset.channels)

        default_dir = os.path.join(
            os.path.dirname(os.path.abspath(__file__)),
            "..", "..", "exports",
        )
        default_dir = os.path.normpath(default_dir)
        self._meas_panel.set_auto_save(
            preset.auto_save, default_dir
        )

        self.statusBar().showMessage(
            f"Loaded preset: {preset.name}"
        )
        logger.info("Loaded preset: %s", preset.name)

    @pyqtSlot(str)
    def _on_auto_save_completed(self, output_dir: str) -> None:
        """Update status bar when auto-save writes files."""
        dirname = os.path.basename(output_dir)
        self.statusBar().showMessage(
            f"Auto-saved to: {dirname}"
        )

    # ------------------------------------------------------------------
    # UI state management
    # ------------------------------------------------------------------

    def _update_ui_connected(self) -> None:
        """Update UI elements to reflect a connected state."""
        self._connect_action.setEnabled(False)
        self._disconnect_action.setEnabled(True)
        self._meas_panel.set_idle()
        self._seq_panel.set_idle()
        self._status_conn.setText("● Connected")
        self._status_conn.setStyleSheet(
            "padding: 2px 10px; font-size: 11px; color: #34c759; font-weight: 600;"
        )

    def _update_ui_disconnected(self) -> None:
        """Update UI elements to reflect a disconnected state."""
        self._connect_action.setEnabled(True)
        self._disconnect_action.setEnabled(False)
        self._meas_panel.set_disabled()
        self._seq_panel.set_disconnected()
        self._sequence_active = False
        self._current_sequence = None
        self._status_conn.setText("● Disconnected")
        self._status_conn.setStyleSheet(
            "padding: 2px 10px; font-size: 11px; color: #8e8e93;"
        )
        self._status_channel.setText("CH —")
        self._status_progress.setText("Idle")

    # ------------------------------------------------------------------
    # Help
    # ------------------------------------------------------------------

    @pyqtSlot()
    def _on_about(self) -> None:
        """Show the About dialog."""
        QMessageBox.about(
            self,
            f"About {APP_NAME}",
            f"<b>{APP_NAME}</b> v{APP_VERSION}<br><br>"
            "Python GUI for the PalmSens EmStat Pico with MUX16 "
            "multiplexer.<br><br>"
            "Supports 18 electrochemical techniques with real-time "
            "multi-channel plotting and CSV/.pssession export."
            "<br><br>"
            "Built with PyQt6 and pyqtgraph.",
        )

    # ------------------------------------------------------------------
    # Window lifecycle
    # ------------------------------------------------------------------

    def closeEvent(self, event) -> None:
        """Ensure clean shutdown on window close."""
        if self._engine.isRunning():
            self._engine.abort()
            self._engine.wait(3000)
        if self._connection.is_connected:
            self._connection.disconnect()
        event.accept()


# ------------------------------------------------------------------
# Application entry point
# ------------------------------------------------------------------


def main() -> None:
    """Launch the EmStat Pico MUX16 Controller application."""
    logging.basicConfig(
        level=logging.DEBUG,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    import traceback

    def exception_hook(exc_type, exc_value, exc_tb):
        """Print unhandled exceptions instead of silently crashing."""
        traceback.print_exception(exc_type, exc_value, exc_tb)
        logging.error(
            "Unhandled exception: %s", exc_value, exc_info=True
        )

    sys.excepthook = exception_hook

    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setApplicationVersion(APP_VERSION)
    app.setStyle("Fusion")
    app.setStyleSheet(_APP_STYLESHEET)

    window = MainWindow()
    window.show()

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
