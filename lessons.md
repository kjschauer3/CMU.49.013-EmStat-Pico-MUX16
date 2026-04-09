# Lessons Learned

Patterns captured from mistakes, corrections, and failed validations. Agents review this at session start.

## Format

Each lesson follows this pattern:
- **Date:** When it happened
- **Mistake:** What went wrong
- **Root Cause:** Why it happened
- **Rule:** How to prevent it (imperative, actionable)

## Lessons

---

- **Date:** 2026-04-09
- **Mistake:** EIS produced identical Nyquist/Bode curves regardless of electrolyte (ferri/ferrocyanide vs PBS) and DC bias voltage.
- **Root Cause:** Two bugs in `src/techniques/scripts.py`:
  1. `cell_on` was called in `_preamble_eis` **before** the MUX GPIO channel was configured. In high-speed mode 3, the potentiostat activates AC excitation immediately on `cell_on`. With no electrode connected (GPIO not yet set), the instrument latches onto cable/parasitic impedance and measures that instead of the electrochemical cell — producing the same curve every time.
  2. `n_freq` and `eis_opt` in `meas_loop_eis` / `meas_loop_geis` were emitted as bare integers (`41 0`) instead of MethodSCRIPT integer literals (`41i 0i`). Bare numbers are parsed as SI-prefix floats; the firmware may silently misinterpret them.
- **Rule:** For EIS/GEIS, `cell_on` must be called **inside the measurement body**, after `set_gpio` has selected the MUX channel and `set_e`/`set_i` has applied the DC bias. Never place `cell_on` in the preamble for AC techniques. Integer arguments to `meas_loop_eis` and `meas_loop_geis` (`n_freq`, `eis_opt`) must carry the `i` suffix.
