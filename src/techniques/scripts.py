"""MethodSCRIPT generator for all electrochemical techniques.

Generates parameterised MethodSCRIPT programs for the EmStat Pico.
Each script follows the template:

    preamble  (pgstat config, current range, cell_on)
    technique (measurement loop with pck_start/pck_add/pck_end)
    postamble (on_finished: cell_off)

Values are formatted with MethodSCRIPT SI prefix notation (e.g.,
``500m`` for 0.5 V). Integer values are suffixed with ``i``.

The public API consists of three functions:

- ``generate(technique, params, channels)`` -- full script lines
- ``supported_techniques()`` -- list of technique keys
- ``technique_params(technique)`` -- default parameters for a technique
"""

from __future__ import annotations

import logging
import math
from typing import Any

from src.comms.mux import MuxController

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# SI prefix formatting
# ---------------------------------------------------------------------------

# Ordered from largest to smallest magnitude.
_SI_TABLE: list[tuple[str, int]] = [
    ("E", 18),
    ("P", 15),
    ("T", 12),
    ("G", 9),
    ("M", 6),
    ("k", 3),
    (" ", 0),
    ("m", -3),
    ("u", -6),
    ("n", -9),
    ("p", -12),
    ("f", -15),
    ("a", -18),
]


def _format_si(value: float) -> str:
    """Format a float using MethodSCRIPT SI prefix notation.

    Selects the SI prefix that keeps the mantissa in the range
    [1, 1000) when possible, falling back to unity for zero.

    Args:
        value: The numeric value to format.

    Returns:
        String such as ``'500m'``, ``'1 '``, or ``'-200u'``.
        The space character represents the unity prefix.

    Examples:
        >>> _format_si(0.5)
        '500m'
        >>> _format_si(0.001)
        '1m'
        >>> _format_si(-0.0002)
        '-200u'
        >>> _format_si(0.0)
        '0m'
    """
    if value == 0.0:
        return "0m"

    abs_val = abs(value)

    for prefix, exp in _SI_TABLE:
        scaled = abs_val / (10**exp)
        if scaled >= 1.0 or exp == -18:
            mantissa = value / (10**exp)
            # Unity prefix: use bare number (no trailing space)
            pfx = "" if prefix == " " else prefix
            if abs(mantissa - round(mantissa)) < 1e-9:
                return f"{int(round(mantissa))}{pfx}"
            return f"{mantissa:g}{pfx}"

    # Fallback (should not be reached)
    return f"{value:g}"  # pragma: no cover


def _indent(lines: list[str]) -> list[str]:
    """Indent MethodSCRIPT lines with two spaces for loop body."""
    return [f"  {line}" for line in lines]


def _format_int(value: int) -> str:
    """Format an integer with the MethodSCRIPT ``i`` suffix.

    Args:
        value: Integer value.

    Returns:
        String like ``'10i'`` or ``'0i'``.
    """
    return f"{value}i"


# ---------------------------------------------------------------------------
# Default parameters per technique
# ---------------------------------------------------------------------------

_DEFAULTS: dict[str, dict[str, Any]] = {
    "lsv": {
        "t_eq": 0.0,
        "e_begin": -0.5,
        "e_end": 0.5,
        "e_step": 0.01,
        "scan_rate": 0.1,
        "cr": "100u",
    },
    "dpv": {
        "t_eq": 0.0,
        "e_begin": -0.5,
        "e_end": 0.5,
        "e_step": 0.005,
        "e_pulse": 0.05,
        "t_pulse": 0.05,
        "scan_rate": 0.05,
        "cr": "4u",
    },
    "swv": {
        "t_eq": 2.0,
        "e_begin": -0.5,
        "e_end": 0.5,
        "e_step": 0.005,
        "amplitude": 0.025,
        "frequency": 25.0,
        "cr": "4u",
    },
    "npv": {
        "t_eq": 0.0,
        "e_begin": -0.5,
        "e_end": 0.5,
        "e_step": 0.01,
        "e_pulse": 0.05,
        "t_pulse": 0.05,
        "t_base": 0.5,
        "cr": "100u",
    },
    "acv": {
        "t_eq": 0.0,
        "e_begin": -0.5,
        "e_end": 0.5,
        "e_step": 0.005,
        "amplitude": 0.01,
        "frequency": 50.0,
        "cr": "100u",
    },
    "cv": {
        "t_eq": 0.0,
        "e_begin": -0.5,
        "e_vertex1": 0.5,
        "e_vertex2": -0.5,
        "e_step": 0.01,
        "scan_rate": 0.1,
        "n_scans": 1,
        "cr": "100u",
    },
    "ca": {
        "t_eq": 0.0,
        "e_dc": 0.2,
        "t_run": 10.0,
        "t_interval": 0.1,
        "cr": "100u",
    },
    "fca": {
        "t_eq": 0.0,
        "e_dc": 0.2,
        "t_run": 10.0,
        "t_interval": 0.1,
        "cr": "100u",
    },
    "cp": {
        "t_eq": 0.0,
        "i_dc": 0.0001,
        "t_run": 10.0,
        "t_interval": 0.1,
        "cr": "100u",
    },
    "ocp": {
        "t_eq": 0.0,
        "t_run": 60.0,
        "t_interval": 0.1,
    },
    "eis": {
        "t_eq": 0.0,
        "use_ocp": False,
        "t_ocp": 10.0,
        "e_dc": 0.0,
        "e_ac": 0.01,
        "freq_start": 100000.0,
        "freq_end": 0.1,
        "n_freq": 50,
        "cr": "100u",
    },
    "geis": {
        "t_eq": 0.0,
        "i_dc": 0.0,
        "i_ac": 0.00001,
        "freq_start": 100000.0,
        "freq_end": 0.1,
        "n_freq": 50,
        "cr": "100u",
    },
    "pad": {
        "e_cond": -0.2,
        "t_cond": 0.5,
        "e_dep": -0.5,
        "t_dep": 5.0,
        "e_eq": -0.2,
        "t_eq": 1.0,
        "e_begin": -0.5,
        "e_end": 0.5,
        "e_step": 0.005,
        "e_pulse": 0.05,
        "t_pulse": 0.05,
        "scan_rate": 0.05,
        "cr": "100u",
    },
    "lsp": {
        "t_eq": 0.0,
        "e_begin": -0.5,
        "e_end": 0.5,
        "e_step": 0.01,
        "scan_rate": 0.1,
        "cr": "100u",
    },
    "fcv": {
        "t_eq": 0.0,
        "e_begin": -0.5,
        "e_vertex1": 0.5,
        "e_vertex2": -0.5,
        "e_step": 0.01,
        "scan_rate": 1.0,
        "n_scans": 1,
        "cr": "100u",
    },
    # MUX round-robin (continuous mode)
    "ca_alt_mux": {
        "t_eq": 0.0,
        "e_dc": 0.2,
        "t_run": 300.0,
        "t_interval": 0.1,
        "cr": "100u",
    },
    # Multistep amperometry — up to 6 potential steps, each with
    # independent potential (e_step_N) and duration (t_step_N).
    # Only the first n_steps steps are executed.
    "msa": {
        "t_eq": 0.0,
        "n_steps": 3,
        "n_cycles": 1,
        "e_step_1": 0.2,
        "t_step_1": 10.0,
        "e_step_2": 0.0,
        "t_step_2": 5.0,
        "e_step_3": 0.4,
        "t_step_3": 10.0,
        "e_step_4": 0.0,
        "t_step_4": 10.0,
        "e_step_5": 0.0,
        "t_step_5": 10.0,
        "e_step_6": 0.0,
        "t_step_6": 10.0,
        "t_interval": 0.1,
        "cr": "100u",
    },
}

# ---------------------------------------------------------------------------
# Current range helper
# ---------------------------------------------------------------------------

_CR_MAP: dict[str, str] = {
    "100n": "0",
    "2u": "1",
    "4u": "2",
    "8u": "3",
    "16u": "4",
    "32u": "5",
    "63u": "6",
    "100u": "7",
    "1m": "8",
    "10m": "9",
    "100m": "10",
}


def _cr_index(cr: str) -> str:
    """Convert a current range string to its MethodSCRIPT index.

    Args:
        cr: Current range string (e.g., '100u', '1m').

    Returns:
        Index string for ``set_cr``.
    """
    return _CR_MAP.get(cr, "7")  # default 100uA


# ---------------------------------------------------------------------------
# Technique script builders
# ---------------------------------------------------------------------------


def _preamble(
    params: dict[str, Any],
    bandwidth: int | None = None,
    mode: int = 2,
    e_range: tuple[float, float] | None = None,
    fixed_range: bool = False,
) -> list[str]:
    """Build the standard script preamble.

    Configures both potentiostat channels (chan 1 off, chan 0 in
    potentiostatic mode), sets current range. cell_on is intentionally
    omitted — generate() emits it after GPIO channel selection and set_e
    so the potentiostat activates only against a connected electrode at
    the correct starting potential. Turning the cell on before any
    electrode is selected causes the instrument to latch on
    cable/parasitic impedance and produces a large charging transient.

    bandwidth: set_max_bandwidth value (Hz). Required for high-frequency
        pulse techniques — PSTrace uses ~12× the SWV frequency. Mode 2
        is capped at ~200 Hz; mode 3 supports the full range.
    mode: pgstat mode for chan 0. 2 = standard potentiostatic (CA, MSA),
        3 = high-speed potentiostatic (SWV, DPV, CV). PSTrace uses mode 3
        for all voltammetric techniques.
    e_range: optional (e_min, e_max) for set_range_minmax da, which
        optimises DAC resolution to the actual potential window used.
    fixed_range: when True, omit set_autoranging. PSTrace manual (§3.5.2)
        warns that autoranging causes spikes during fast/pulsed techniques.
        Must be True for SWV, DPV, ACV, NPV.
    """
    lines: list[str] = []
    lines.append("e")
    cr = params.get("cr", "100u")
    lines.append("var p")
    lines.append("var c")
    lines.append("set_pgstat_chan 1")
    lines.append("set_pgstat_mode 0")
    lines.append("set_pgstat_chan 0")
    lines.append(f"set_pgstat_mode {mode}")
    if bandwidth is not None:
        lines.append(f"set_max_bandwidth {bandwidth}")
    if e_range is not None:
        e_min, e_max = e_range
        lines.append(f"set_range_minmax da {_format_si(e_min)} {_format_si(e_max)}")
    lines.append(f"set_range ba {cr}")
    if not fixed_range:
        lines.append(f"set_autoranging ba 100n {cr}")
    return lines


def _preamble_eis(params: dict[str, Any]) -> list[str]:
    """Build preamble for EIS (high-speed mode required).

    When ``use_ocp`` is True, extra OCP variables are declared and
    ``cell_off`` is emitted (meas_loop_ocp requires the cell to be off).
    Otherwise the cell state is left to the body (_gen_eis).

    Note: cell_on is intentionally omitted for the non-OCP path. It is
    deferred to _gen_eis so the potentiostat activates only after the MUX
    GPIO channel is selected and the DC bias is applied. Turning the cell
    on before any electrode is connected causes the instrument to latch
    onto cable/parasitic impedance.
    """
    use_ocp = bool(params.get("use_ocp", False))
    cr = params.get("cr", "100u")
    lines: list[str] = []
    lines.append("e")
    lines.append("var p")
    lines.append("var c")
    if use_ocp:
        lines.append("var ocp_t")
        lines.append("var ocp_iv")
    lines.append("set_pgstat_chan 1")
    lines.append("set_pgstat_mode 0")
    lines.append("set_pgstat_chan 0")
    lines.append("set_pgstat_mode 3")  # high speed for EIS
    lines.append(f"set_autoranging {cr} {cr}")
    if use_ocp:
        lines.append("cell_off")  # meas_loop_ocp requires cell off
    return lines


def _preamble_galvano(params: dict[str, Any]) -> list[str]:
    """Build preamble for galvanostatic techniques (CP, GEIS).

    Configures chan 1 off, chan 0 in galvanostatic mode.
    """
    lines: list[str] = []
    lines.append("e")
    cr = params.get("cr", "100u")
    lines.append("var p")
    lines.append("var c")
    lines.append("set_pgstat_chan 1")
    lines.append("set_pgstat_mode 0")
    lines.append("set_pgstat_chan 0")
    lines.append("set_pgstat_mode 3")
    lines.append(f"set_autoranging 100n {cr}")
    lines.append("cell_on")
    return lines


def _preamble_ocp() -> list[str]:
    """Build preamble for OCP.

    Per PalmSens example: mode 3 (high-speed), cell_off required.
    Declares ocp_iv and ocp_t as the interval/time variables used by
    meas_loop_ocp (which takes variable args, not literals).
    """
    lines: list[str] = []
    lines.append("e")
    lines.append("var p")
    lines.append("var ocp_iv")
    lines.append("var ocp_t")
    lines.append("set_pgstat_chan 1")
    lines.append("set_pgstat_mode 0")
    lines.append("set_pgstat_chan 0")
    lines.append("set_pgstat_mode 3")
    lines.append("cell_off")
    return lines


def _postamble() -> list[str]:
    """Build the standard script postamble with safety cell_off."""
    return [
        "on_finished:",
        "  cell_off",
    ]


def _pck_voltammetry() -> list[str]:
    """Packet config for voltammetric techniques (potential + current)."""
    return [
        "pck_start",
        "pck_add p",
        "pck_add c",
        "pck_end",
    ]


def _pck_amperometry() -> list[str]:
    """Packet config for amperometric techniques (time + current)."""
    return [
        "pck_start",
        "pck_add p",
        "pck_add c",
        "pck_end",
    ]


def _pck_potentiometry() -> list[str]:
    """Packet config for potentiometric techniques (time + potential)."""
    return [
        "pck_start",
        "pck_add p",
        "pck_add c",
        "pck_end",
    ]


def _pck_eis() -> list[str]:
    """Packet config for EIS — uses 3 variables (h, r, j)."""
    return [
        "pck_start",
        "pck_add h",
        "pck_add r",
        "pck_add j",
        "pck_end",
    ]


# ---------------------------------------------------------------------------
# Individual technique generators
# ---------------------------------------------------------------------------


def _gen_lsv(params: dict[str, Any]) -> list[str]:
    """Generate meas_loop_lsv script body."""
    e_begin = _format_si(params.get("e_begin", -0.5))
    e_end = _format_si(params.get("e_end", 0.5))
    e_step = _format_si(params.get("e_step", 0.01))
    scan_rate = _format_si(params.get("scan_rate", 0.1))
    lines: list[str] = []
    lines.append(
        f"meas_loop_lsv p c {e_begin} {e_end} {e_step} {scan_rate}"
    )
    lines.extend(_indent(_pck_voltammetry()))
    lines.append("endloop")
    return lines


def _gen_dpv(params: dict[str, Any]) -> list[str]:
    """Generate meas_loop_dpv script body."""
    e_begin = _format_si(params.get("e_begin", -0.5))
    e_end = _format_si(params.get("e_end", 0.5))
    e_step = _format_si(params.get("e_step", 0.005))
    e_pulse = _format_si(params.get("e_pulse", 0.05))
    t_pulse = _format_si(params.get("t_pulse", 0.05))
    scan_rate = _format_si(params.get("scan_rate", 0.05))
    lines: list[str] = []
    lines.append(
        f"meas_loop_dpv p c {e_begin} {e_end} {e_step}"
        f" {e_pulse} {t_pulse} {scan_rate}"
    )
    lines.extend(_indent(_pck_voltammetry()))
    lines.append("endloop")
    return lines


def _gen_swv(params: dict[str, Any]) -> list[str]:
    """Generate meas_loop_swv script body."""
    e_begin = _format_si(params.get("e_begin", -0.5))
    e_end = _format_si(params.get("e_end", 0.5))
    e_step = _format_si(params.get("e_step", 0.005))
    amplitude = _format_si(params.get("amplitude", 0.025))
    frequency = _format_si(params.get("frequency", 25.0))
    lines: list[str] = []
    lines.append(
        f"meas_loop_swv p c f r {e_begin} {e_end} {e_step}"
        f" {amplitude} {frequency}"
    )
    lines.extend(_indent(_pck_voltammetry()))
    lines.append("endloop")
    return lines


def _gen_npv(params: dict[str, Any]) -> list[str]:
    """Generate meas_loop_npv script body."""
    e_begin = _format_si(params.get("e_begin", -0.5))
    e_end = _format_si(params.get("e_end", 0.5))
    e_step = _format_si(params.get("e_step", 0.01))
    e_pulse = _format_si(params.get("e_pulse", 0.05))
    t_pulse = _format_si(params.get("t_pulse", 0.05))
    t_base = _format_si(params.get("t_base", 0.5))
    lines: list[str] = []
    lines.append(
        f"meas_loop_npv p c {e_begin} {e_end} {e_step}"
        f" {e_pulse} {t_pulse} {t_base}"
    )
    lines.extend(_indent(_pck_voltammetry()))
    lines.append("endloop")
    return lines


def _gen_acv(params: dict[str, Any]) -> list[str]:
    """Generate meas_loop_acv script body."""
    e_begin = _format_si(params.get("e_begin", -0.5))
    e_end = _format_si(params.get("e_end", 0.5))
    e_step = _format_si(params.get("e_step", 0.005))
    amplitude = _format_si(params.get("amplitude", 0.01))
    frequency = _format_si(params.get("frequency", 50.0))
    lines: list[str] = []
    lines.append(
        f"meas_loop_acv p c {e_begin} {e_end} {e_step}"
        f" {amplitude} {frequency}"
    )
    lines.extend(_indent(_pck_voltammetry()))
    lines.append("endloop")
    return lines


def _gen_cv(params: dict[str, Any]) -> list[str]:
    """Generate meas_loop_cv script body.

    Note: ``nscans`` is a separate command before the measurement loop,
    NOT a trailing argument to ``meas_loop_cv`` (which causes ``!4005``).
    """
    e_begin = _format_si(params.get("e_begin", -0.5))
    e_vertex1 = _format_si(params.get("e_vertex1", 0.5))
    e_vertex2 = _format_si(params.get("e_vertex2", -0.5))
    e_step = _format_si(params.get("e_step", 0.01))
    scan_rate = _format_si(params.get("scan_rate", 0.1))
    n_scans = int(params.get("n_scans", 1))
    scan_body = [
        f"meas_loop_cv p c {e_begin} {e_vertex1} {e_vertex2}"
        f" {e_step} {scan_rate}",
        *_indent(_pck_voltammetry()),
        "endloop",
    ]
    lines: list[str] = []
    for _ in range(n_scans):
        lines.extend(scan_body)
    return lines


def _gen_ca(params: dict[str, Any]) -> list[str]:
    """Generate meas_loop_ca script body."""
    e_dc = _format_si(params.get("e_dc", 0.2))
    t_run = _format_si(params.get("t_run", 10.0))
    t_interval = _format_si(params.get("t_interval", 0.1))
    lines: list[str] = []
    lines.append(
        f"meas_loop_ca p c {e_dc} {t_interval} {t_run}"
    )
    lines.extend(_indent(_pck_amperometry()))
    lines.append("endloop")
    return lines


def _gen_fca(params: dict[str, Any]) -> list[str]:
    """Generate meas_loop_fca (fixed-potential CA) script body."""
    e_dc = _format_si(params.get("e_dc", 0.2))
    t_run = _format_si(params.get("t_run", 10.0))
    t_interval = _format_si(params.get("t_interval", 0.1))
    lines: list[str] = []
    lines.append(
        f"meas_loop_fca p c {e_dc} {t_run} {t_interval}"
    )
    lines.extend(_indent(_pck_amperometry()))
    lines.append("endloop")
    return lines


def _gen_cp(params: dict[str, Any]) -> list[str]:
    """Generate meas_loop_cp script body."""
    i_dc = _format_si(params.get("i_dc", 0.0001))
    t_run = _format_si(params.get("t_run", 10.0))
    t_interval = _format_si(params.get("t_interval", 0.1))
    lines: list[str] = []
    lines.append(
        f"meas_loop_cp p c {i_dc} {t_run} {t_interval}"
    )
    lines.extend(_indent(_pck_potentiometry()))
    lines.append("endloop")
    return lines


def _gen_ocp(params: dict[str, Any]) -> list[str]:
    """Generate meas_loop_ocp script body.

    Per PalmSens example (MSLoopExample011), meas_loop_ocp takes three
    variable arguments: <potential_var> <interval_var> <time_var>.
    The interval and time must be pre-stored via store_var.
    Cell must be off (set in _preamble_ocp); pgstat mode 3 required.
    """
    t_run = _format_si(params.get("t_run", 60.0))
    t_interval = _format_si(params.get("t_interval", 0.1))
    lines: list[str] = []
    lines.append(f"store_var ocp_iv {t_interval} aa")
    lines.append(f"store_var ocp_t {t_run} aa")
    lines.append("meas_loop_ocp p ocp_iv ocp_t")
    lines.append("  pck_start")
    lines.append("  pck_add p")
    lines.append("  pck_end")
    lines.append("endloop")
    return lines


def _gen_eis(params: dict[str, Any]) -> list[str]:
    """Generate meas_loop_eis script body.

    When ``use_ocp`` is True, an OCP measurement loop runs first and the
    last measured potential is used as the DC bias (``set_e p``).
    Otherwise the explicit ``e_dc`` parameter sets the DC bias.

    cell_on is placed here (after set_e / set_e p) so the potentiostat
    activates only after the MUX GPIO channel is selected and the DC bias
    is applied. n_freq and eis_opt carry the ``i`` suffix required for
    integer arguments in MethodSCRIPT.
    """
    use_ocp = bool(params.get("use_ocp", False))
    e_ac = _format_si(params.get("e_ac", 0.01))
    freq_start = _format_si(params.get("freq_start", 100000.0))
    freq_end = _format_si(params.get("freq_end", 0.1))
    n_freq = int(params.get("n_freq", 50))
    lines: list[str] = []

    if use_ocp:
        t_ocp = _format_si(params.get("t_ocp", 10.0))
        t_interval = _format_si(0.1)  # 100 ms OCP sampling interval
        lines.append(f"store_var ocp_iv {t_interval} aa")
        lines.append(f"store_var ocp_t {t_ocp} aa")
        lines.append("meas_loop_ocp p ocp_iv ocp_t")
        lines.append("  pck_start")
        lines.append("  pck_add p")
        lines.append("  pck_end")
        lines.append("endloop")
        lines.append("set_e p")  # last OCP value → DC bias
    else:
        e_dc = _format_si(params.get("e_dc", 0.0))
        lines.append(f"set_e {e_dc}")

    lines.append("cell_on")
    lines.append(
        f"meas_loop_eis h r j {e_ac}"
        f" {freq_start} {freq_end} {n_freq}i 0i"
    )
    lines.extend(_indent(_pck_eis()))
    lines.append("endloop")
    lines.append("cell_off")
    return lines


def _gen_geis(params: dict[str, Any]) -> list[str]:
    """Generate meas_loop_geis (galvanostatic EIS) script body."""
    i_dc = _format_si(params.get("i_dc", 0.0))
    i_ac = _format_si(params.get("i_ac", 0.00001))
    freq_start = _format_si(params.get("freq_start", 100000.0))
    freq_end = _format_si(params.get("freq_end", 0.1))
    n_freq = int(params.get("n_freq", 50))
    lines: list[str] = []
    lines.append(f"set_i {i_dc}")
    lines.append(
        f"meas_loop_geis h r j {i_ac}"
        f" {freq_start} {freq_end} {n_freq}i 0i"
    )
    lines.extend(_indent(_pck_eis()))
    lines.append("endloop")
    return lines


def _gen_pad(params: dict[str, Any]) -> list[str]:
    """Generate PAD (preconcentration + stripping DPV) script body.

    PAD combines conditioning, deposition, and equilibration steps
    followed by a DPV measurement.
    """
    e_cond = _format_si(params.get("e_cond", -0.2))
    t_cond = _format_si(params.get("t_cond", 0.5))
    e_dep = _format_si(params.get("e_dep", -0.5))
    t_dep = _format_si(params.get("t_dep", 5.0))
    e_eq = _format_si(params.get("e_eq", -0.2))
    t_eq = _format_si(params.get("t_eq", 1.0))
    e_begin = _format_si(params.get("e_begin", -0.5))
    e_end = _format_si(params.get("e_end", 0.5))
    e_step = _format_si(params.get("e_step", 0.005))
    e_pulse = _format_si(params.get("e_pulse", 0.05))
    t_pulse = _format_si(params.get("t_pulse", 0.05))
    scan_rate = _format_si(params.get("scan_rate", 0.05))
    lines: list[str] = []
    # Conditioning step
    lines.append(f"set_e {e_cond}")
    lines.append(f"wait {t_cond}")
    # Deposition step
    lines.append(f"set_e {e_dep}")
    lines.append(f"wait {t_dep}")
    # Equilibration step
    lines.append(f"set_e {e_eq}")
    lines.append(f"wait {t_eq}")
    # DPV measurement
    lines.append(
        f"meas_loop_dpv p c {e_begin} {e_end} {e_step}"
        f" {e_pulse} {t_pulse} {scan_rate}"
    )
    lines.extend(_indent(_pck_voltammetry()))
    lines.append("endloop")
    return lines


def _gen_lsp(params: dict[str, Any]) -> list[str]:
    """Generate meas_loop_lsp (linear sweep potentiometry) body."""
    e_begin = _format_si(params.get("e_begin", -0.5))
    e_end = _format_si(params.get("e_end", 0.5))
    e_step = _format_si(params.get("e_step", 0.01))
    scan_rate = _format_si(params.get("scan_rate", 0.1))
    lines: list[str] = []
    lines.append(
        f"meas_loop_lsp p c {e_begin} {e_end} {e_step} {scan_rate}"
    )
    lines.extend(_indent(_pck_voltammetry()))
    lines.append("endloop")
    return lines


def _gen_fcv(params: dict[str, Any]) -> list[str]:
    """Generate meas_loop_fcv (fast cyclic voltammetry) body."""
    e_begin = _format_si(params.get("e_begin", -0.5))
    e_vertex1 = _format_si(params.get("e_vertex1", 0.5))
    e_vertex2 = _format_si(params.get("e_vertex2", -0.5))
    e_step = _format_si(params.get("e_step", 0.01))
    scan_rate = _format_si(params.get("scan_rate", 1.0))
    n_scans = int(params.get("n_scans", 1))
    lines: list[str] = []
    lines.append(
        f"meas_loop_fcv p c {e_begin} {e_vertex1} {e_vertex2}"
        f" {e_step} {scan_rate} {_format_int(n_scans)}"
    )
    lines.extend(_indent(_pck_voltammetry()))
    lines.append("endloop")
    return lines


def _gen_msa(params: dict[str, Any]) -> list[str]:
    """Generate multistep amperometry script body.

    Chains ``n_steps`` consecutive ``meas_loop_ca`` blocks, each with its
    own potential (``e_step_N``) and duration (``t_step_N``).  When
    ``n_cycles > 1`` the whole step chain is wrapped in a
    ``loop n < n_cyclesi`` block (requires ``var n`` in the preamble,
    injected by ``generate()``).

    Steps beyond ``n_steps`` are ignored; the maximum supported is 6.
    """
    n_steps = max(1, min(int(params.get("n_steps", 3)), 6))
    n_cycles = max(1, int(params.get("n_cycles", 1)))
    t_interval = _format_si(float(params.get("t_interval", 0.1)))

    # Build the inner step chain
    step_lines: list[str] = []
    for i in range(1, n_steps + 1):
        e = _format_si(float(params.get(f"e_step_{i}", 0.0)))
        t = _format_si(float(params.get(f"t_step_{i}", 10.0)))
        step_lines.append(f"meas_loop_ca p c {e} {t_interval} {t}")
        step_lines.extend(_indent(_pck_amperometry()))
        step_lines.append("endloop")

    if n_cycles == 1:
        return step_lines

    # Wrap in a cycle loop (var n declared by generate())
    lines: list[str] = []
    lines.append("store_var n 0i aa")
    lines.append(f"loop n < {_format_int(n_cycles)}")
    for sl in step_lines:
        lines.append(f"  {sl}")
    lines.append("  add_var n 1i")
    lines.append("endloop")
    return lines


# --- MUX-alternating techniques ---


def _gen_ca_alt_mux(params: dict[str, Any]) -> list[str]:
    """Generate round-robin CA body (1 data point per channel per round).

    Uses standard meas_loop_ca with t_run = t_interval so each channel
    gets exactly 1 data point.  This is the per-channel measurement
    body; the outer time loop and MUX switching are handled by
    ``_gen_ca_alt_mux_full()`` in ``generate()``.
    """
    e_dc = _format_si(params.get("e_dc", 0.2))
    t_interval = _format_si(params.get("t_interval", 0.1))
    lines: list[str] = []
    lines.append(
        f"meas_loop_ca p c {e_dc} {t_interval} {t_interval}"
    )
    lines.extend(_indent(_pck_amperometry()))
    lines.append("endloop")
    return lines


# ---------------------------------------------------------------------------
# Technique registry
# ---------------------------------------------------------------------------

# Maps technique key to (body_generator, preamble_builder).
# The preamble_builder is a callable that takes params and returns lines.
_TECHNIQUE_REGISTRY: dict[str, tuple] = {
    "lsv": (_gen_lsv, _preamble),
    "dpv": (_gen_dpv, _preamble),
    "swv": (_gen_swv, _preamble),
    "npv": (_gen_npv, _preamble),
    "acv": (_gen_acv, _preamble),
    "cv": (_gen_cv, _preamble),
    "ca": (_gen_ca, _preamble),
    "fca": (_gen_fca, _preamble),
    "cp": (_gen_cp, _preamble_galvano),
    "ocp": (_gen_ocp, _preamble_ocp),
    "eis": (_gen_eis, _preamble_eis),
    "geis": (_gen_geis, _preamble_galvano),
    "pad": (_gen_pad, _preamble),
    "lsp": (_gen_lsp, _preamble),
    "fcv": (_gen_fcv, _preamble),
    "ca_alt_mux": (_gen_ca_alt_mux, _preamble),
    "msa": (_gen_msa, _preamble),
}


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def generate(
    technique: str,
    params: dict[str, Any],
    channels: list[int],
) -> list[str]:
    """Generate a complete MethodSCRIPT for the given technique.

    Assembles preamble, MUX channel setup, technique measurement body,
    and the safety postamble (``on_finished: cell_off``).

    For multi-channel runs, the technique body is wrapped in a MUX scan
    loop that iterates over each channel. MUX-alternating techniques
    (``ca_alt_mux``, ``cp_alt_mux``, ``ocp_alt_mux``) handle channel
    switching internally within their measurement loop.

    Args:
        technique: Technique identifier (case-insensitive), e.g.
            ``'cv'``, ``'dpv'``, ``'eis'``, ``'ca_alt_mux'``.
        params: Technique-specific parameters. Missing keys fall back
            to built-in defaults.
        channels: 1-indexed MUX channel numbers (e.g., ``[1, 2, 5]``).

    Returns:
        List of MethodSCRIPT lines (no trailing newlines, no empty
        lines) ready to be sent via ``PicoConnection.send_script()``.

    Raises:
        ValueError: If the technique is not supported or channels
            is empty.
    """
    technique = technique.lower()
    if technique not in _TECHNIQUE_REGISTRY:
        raise ValueError(
            f"Unsupported technique {technique!r}. "
            f"Supported: {supported_techniques()}"
        )
    if not channels:
        raise ValueError("At least one channel must be specified.")

    body_gen, preamble_fn = _TECHNIQUE_REGISTRY[technique]

    # Merge user params with defaults
    merged = dict(_DEFAULTS.get(technique, {}))
    merged.update(params)

    # PSTrace uses mode 3 (high-speed potentiostatic) for all voltammetric
    # techniques. Mode 2 is capped at ~200 Hz bandwidth which is insufficient
    # for high-frequency SWV/DPV. CA/MSA/CA_alt_mux keep mode 2 (DC, slow).
    _VOLTAMMETRIC = {"swv", "dpv", "cv", "lsv", "acv", "npv", "lsp", "fcv", "fca", "pad"}
    _pgstat_mode = 3 if technique in _VOLTAMMETRIC else 2

    # set_max_bandwidth: firmware low-pass filter, PSTrace ~12× SWV frequency.
    # Required to suppress ADC noise at high pulse frequencies.
    _bandwidth: int | None = None
    if technique == "swv":
        freq = float(merged.get("frequency", 25.0))
        _bandwidth = max(200, int(freq * 12))
    elif technique in ("dpv", "acv", "npv"):
        _bandwidth = 1200

    # Pulse techniques: disable autoranging. The firmware switches current ranges
    # mid-sweep when autoranging is enabled, causing current spikes/jumps that
    # appear as noise. PSTrace manual §3.5.2 explicitly recommends a fixed range
    # for fast/pulsed measurements. Use a single fixed range for these techniques.
    _PULSE_TECHNIQUES = {"swv", "dpv", "acv", "npv"}
    _fixed_range = technique in _PULSE_TECHNIQUES

    # set_range_minmax da: narrows the DAC range to the actual potential window
    # for better resolution. PSTrace sets ±(scan_range + amplitude).
    _e_range: tuple[float, float] | None = None
    if technique == "swv":
        amp = float(merged.get("amplitude", 0.025))
        e_min = float(merged.get("e_begin", -0.5)) - amp
        e_max = float(merged.get("e_end", 0.5)) + amp
        _e_range = (e_min, e_max)
    elif technique in ("dpv", "cv", "lsv", "acv", "npv", "lsp"):
        e_min = float(merged.get("e_begin", -0.5))
        e_max = float(merged.get("e_end", 0.5))
        _e_range = (min(e_min, e_max), max(e_min, e_max))

    # Build preamble
    if preamble_fn == _preamble_ocp:
        script_lines = _preamble_ocp()
    elif preamble_fn == _preamble:
        script_lines = _preamble(
            merged, bandwidth=_bandwidth, mode=_pgstat_mode, e_range=_e_range,
            fixed_range=_fixed_range,
        )
    else:
        script_lines = preamble_fn(merged)

    # EIS uses extra variables (h, r, j) instead of (p, c)
    if technique in ("eis", "geis"):
        insert_idx = 0
        for idx, line in enumerate(script_lines):
            if line.startswith("var "):
                insert_idx = idx + 1
        for v in ("var j", "var r", "var h"):
            script_lines.insert(insert_idx, v)

    # EIS with OCP pre-measurement has two loops per channel (OCP + EIS)
    if technique == "eis" and bool(merged.get("use_ocp", False)):
        params["n_scans"] = 2

    # SWV requires 4 output vars: p (potential), c (net current),
    # f (forward current), r (reverse current).  Only p and c are
    # added to packets; f and r are needed by the command syntax.
    if technique == "swv":
        insert_idx = 0
        for idx, line in enumerate(script_lines):
            if line.startswith("var "):
                insert_idx = idx + 1
        for v in ("var r", "var f"):
            script_lines.insert(insert_idx, v)

    mux = MuxController()

    # Pre-measurement equilibration wait (applied to all techniques
    # except PAD which has its own internal equilibration sequence)
    t_eq = float(merged.get("t_eq", 0.0))

    # Techniques where _preamble() is used and cell_on must be deferred
    # to generate() (EIS/OCP/GEIS/CP manage cell state themselves).
    _needs_deferred_cell_on = preamble_fn == _preamble

    def _start_potential_cmd() -> str | None:
        """Return a set_e command for the measurement starting potential."""
        if technique in ("pad", "ocp", "eis", "geis", "cp"):
            return None
        if "e_begin" in merged:
            return f"set_e {_format_si(float(merged['e_begin']))}"
        if "e_dc" in merged:
            return f"set_e {_format_si(float(merged['e_dc']))}"
        if technique == "msa":
            return f"set_e {_format_si(float(merged.get('e_step_1', 0.0)))}"
        return None

    def _cell_on_and_equil() -> list[str]:
        """Return [cell_on, set_e, wait t_eq] lines for standard preamble.

        cell_on fires first (at 0 V default) so the DAC is live.
        set_e is then issued against an active cell — firmware ignores
        set_e while the cell is off, so reversing this order would leave
        the electrode equilibrating at 0 V instead of e_begin.
        Only applies to techniques using _preamble(); EIS/OCP/GEIS/CP
        handle their own cell_on sequencing internally.
        """
        if not _needs_deferred_cell_on:
            return []
        out: list[str] = []
        out.append("cell_on")
        cmd = _start_potential_cmd()
        if cmd:
            out.append(cmd)
        if t_eq > 0 and technique != "pad":
            out.append(f"wait {_format_si(t_eq)}")
        return out

    # MSA: communicate step×cycle count to the engine via n_scans so
    # the existing loop-counter logic (scan_counter >= n_scans → advance
    # channel) works without any engine changes.
    if technique == "msa":
        n_steps = max(1, min(int(merged.get("n_steps", 3)), 6))
        n_cycles = max(1, int(merged.get("n_cycles", 1)))
        params["n_scans"] = n_steps * n_cycles
        # Inject var n for the cycle loop counter when n_cycles > 1
        if n_cycles > 1:
            insert_idx = 0
            for idx, line in enumerate(script_lines):
                if line.startswith("var "):
                    insert_idx = idx + 1
            script_lines.insert(insert_idx, "var n")

    # Build technique body
    body = body_gen(merged)

    # -- ca_alt_mux: single self-looping script (no re-sends) -----------
    if technique == "ca_alt_mux":
        t_run = float(merged.get("t_run", 300.0))
        t_interval = float(merged.get("t_interval", 0.1))
        n_rounds = max(1, int(t_run / t_interval))
        # Store n_rounds in the caller's params dict so the engine
        # can read it instead of recomputing (avoids silent drift
        # if defaults change independently).
        params["_n_rounds"] = n_rounds

        # Add loop counter variable after existing var declarations
        insert_idx = 0
        for idx, line in enumerate(script_lines):
            if line.startswith("var "):
                insert_idx = idx + 1
        script_lines.insert(insert_idx, "var n")

        # GPIO config + first channel select so WE is connected before cell_on
        script_lines.extend(mux.gpio_config_script())
        first_addr = mux.channel_address(channels[0])
        script_lines.append(f"set_gpio 0x{first_addr:03X}i")
        if _needs_deferred_cell_on:
            script_lines.append("cell_on")
        e_dc_cmd = _start_potential_cmd()
        if e_dc_cmd:
            script_lines.append(e_dc_cmd)
        if t_eq > 0:
            script_lines.append(f"wait {_format_si(t_eq)}")

        # Outer time loop: n_rounds iterations
        script_lines.append("store_var n 0i aa")
        script_lines.append(f"loop n < {n_rounds}i")

        # For each channel: switch GPIO, settle, measure 1 point
        for ch in channels:
            addr = mux.channel_address(ch)
            script_lines.append(f"  set_gpio 0x{addr:03X}i")
            script_lines.append("  wait 50m")
            for bline in body:
                script_lines.append(f"  {bline}")

        script_lines.append("  add_var n 1i")
        script_lines.append("endloop")

    # -- Normal techniques -----------------------------------------------
    elif len(channels) == 1:
        # Single channel: configure GPIO, select channel, run technique.
        # cell_on is deferred to after set_e so the potentiostat activates
        # at the correct starting potential, not at 0 V against a floating WE.
        script_lines.extend(mux.gpio_config_script())
        script_lines.extend(mux.select_channel_script(channels[0]))
        script_lines.extend(_cell_on_and_equil())
        script_lines.extend(body)
    else:
        # Multi-channel: add loop variables if using compact pattern
        if mux._is_consecutive(channels):
            # Insert var i / var e after the existing var declarations
            insert_idx = 0
            for idx, line in enumerate(script_lines):
                if line.startswith("var "):
                    insert_idx = idx + 1
            script_lines.insert(insert_idx, "var e")
            script_lines.insert(insert_idx, "var i")
        # Prepend set_e + cell_on + wait per channel so each electrode
        # equilibrates at the starting potential after GPIO switching.
        script_lines.extend(
            mux.scan_channels_script_with_body(channels, _cell_on_and_equil() + body)
        )

    # Postamble (safety: cell_off on finish)
    script_lines.extend(_postamble())

    # Strip the leading 'e' command — it's the script-loading trigger
    # that PicoConnection.send_script() handles separately
    if script_lines and script_lines[0] == "e":
        script_lines = script_lines[1:]

    return script_lines


# Techniques verified against hardware during validation session.
# Other techniques remain in the registry but are hidden from the GUI
# until they are validated.
_VERIFIED_TECHNIQUES = {"cv", "ca", "ca_alt_mux", "eis", "dpv", "swv", "msa"}


def supported_techniques() -> list[str]:
    """Return a sorted list of hardware-verified technique identifiers.

    Returns:
        List of lowercase technique keys for techniques that have been
        validated against real hardware.
    """
    return sorted(_VERIFIED_TECHNIQUES)


def technique_params(technique: str) -> dict[str, Any]:
    """Return the default parameters for a technique.

    Args:
        technique: Technique identifier (case-insensitive).

    Returns:
        A copy of the default parameter dict. Returns an empty dict
        if the technique has no defined defaults.

    Raises:
        ValueError: If the technique is not supported.
    """
    technique = technique.lower()
    if technique not in _TECHNIQUE_REGISTRY:
        raise ValueError(
            f"Unsupported technique {technique!r}. "
            f"Supported: {supported_techniques()}"
        )
    return dict(_DEFAULTS.get(technique, {}))
