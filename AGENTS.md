# AGENTS.md

This file provides guidance to AI Agents when working with code in this repository.

Home Assistant custom integration (`atorch_s1`) for the Bluetooth version of the Atorch S1 metering socket. Distributed through HACS / the Home Assistant Marketplace; there is no build step.

## Commands

Python 3.14, as in CI:

```sh
python3.14 -m venv .venv && .venv/bin/pip install -r requirements_test.txt
.venv/bin/pytest                                       # all tests
.venv/bin/pytest tests/test_switch.py::test_no_load    # a single test
```

No linter is configured. CI (`.github/workflows/validate.yml`) also runs the HACS action and hassfest, which validate the manifest, translations and `services.yaml`.

The Bluetooth packages in `requirements_test.txt` must match the Home Assistant version that `pytest-homeassistant-custom-component` pins; update them together.

## Architecture

Data is pushed, not polled. `__init__.py` starts `AtorchCoordinator.async_run()` as a background task of the config entry. It holds one BLE connection open and reconnects with backoff. Notifications arrive as fragments: `FrameAssembler.feed()` rebuilds frames, `decode()` returns a `Reading` or `None`, and the coordinator pushes it to the entities. Setup does not wait for a connection, so entities start as unavailable.

`protocol.py` has no Home Assistant imports; keep it that way.

### Switching the output

The socket only has a *toggle* command and does not report its output state (verified on the S1BP_BLE: no flag in the report, no reply to a toggle). `Reading.output_on` only means power is drawn. The switch shows `OutputTracker.state` (`protocol.py`), the remembered state:

- Measured power sets `True`. When power stops without a toggle of ours, or the runtime goes back (the socket restarted), it becomes `None` (unknown). It starts as `None`.
- `False`, and `True` without power, are only set by `async_set_output()` after its own toggles. `send_command` resets the state to `None` unless power is measured, as it may have toggled.

`AtorchCoordinator.async_set_output()` works around the missing state, and its rules are there for safety:

- It waits for a new report before sending anything. Reports stop while the socket's settings menu is open, and a toggle there would change a setting.
- A toggle is confirmed by two matching reports in a row, because a stale report can arrive just after the command.
- If reports stop after a toggle, it raises instead of retrying, since a second toggle could undo the first.
- Switching on toggles only once. Without a load the output may already be live, so repeating could switch it off or power-cycle a slow-starting device. Without power afterwards the result is "on" if the state was `False`, otherwise unknown and an error.
- Switching off while the state is unknown sends nothing and raises, since a toggle could switch it on.
- Switching off retries (`OFF_ATTEMPTS`) only while measured power proves the output is still on. If it is remembered as on without load, it toggles once; power appearing then proves it was off and the retry loop follows.
- `_command_lock` serialises the switch and the `send_command` action.

### Protocol quirks

- The S1BP_BLE sends a checksum that does not follow the usual Atorch algorithm. `decode()` therefore accepts a frame with a bad checksum if `Reading.plausible` holds. Do not make the checksum mandatory.
- Energy counts in steps of 10 Wh (`ENERGY_WH_PER_COUNT`).
- `EnergyGuard` rejects reports with an unexpected energy value until three in a row agree. This also applies to the first reports after a start, so tests must send three before entities become available.
- The README lists the known command frames and their effects.

### send_command

This action is for investigating other models. Its `command` field only accepts the button presses in `BUTTONS`; the reset commands (1-5) are deliberately only possible through raw `data`. The allowed buttons are listed in both `BUTTONS` (`__init__.py`) and `services.yaml`. Sent commands, raw notifications and decoded frames are kept in bounded deques on the coordinator, which `diagnostics.py` exports for bug reports.

## Tests

Both test files replace `establish_connection` with a fake BLE client. The `sim` fixture in `tests/test_switch.py` simulates a socket that reports continuously, with knobs for dropped commands, no load and silence; use it for changes to the switching logic.
