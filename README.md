# Atorch S1 Bluetooth Socket for Home Assistant

![Atorch logo](custom_components/atorch_s1/brand/logo.png)

Local control and energy monitoring for the **Bluetooth** version of the Atorch S1 / S1BP / S1B / S1BWP
metering socket. No cloud, no app and no extra hardware beyond a Bluetooth adapter
(an ESPHome Bluetooth proxy with active connections should also work, but is untested).

<img src="https://ae-pic-a1.aliexpress-media.com/kf/S2848faf203994c8588174bc03e38882bp.jpg" alt="Front and back of the Atorch S1 metering socket" width="400">

## Supported devices

| Bluetooth name | Status |
| --- | --- |
| `S1BP_BLE` | Developed on this model |
| Other names starting with `S1B` | Discovered, but untested. Please report your results |

The Wi-Fi (Tuya) versions of the S1 are not supported.

## What you get

- A switch for the output
- Voltage, current, power, energy, frequency, power factor and internal temperature,
  updated every second
- Runtime (disabled by default)

## Installation

1. In Home Assistant 2026.11 or newer, go to **Settings > Marketplace**, choose
   **Add from link** and enter the address of this repository. On older versions, add
   it to HACS as a custom repository of type **Integration**.
2. Install **Atorch S1 Bluetooth Socket** and restart Home Assistant.
3. Close the E_test phone app: the socket seems to accept one connection at a time.
4. The socket appears as discovered under **Settings > Devices & services**.

To install by hand, copy `custom_components/atorch_s1` to your `custom_components`
folder and restart. To remove the integration, delete its entry under **Devices &
services**, uninstall it in the Marketplace and restart.

## Good to know

> [!WARNING]
> The socket does not report whether its output is on, so the switch remembers it.
> Measured power proves "on". "Off", and "on" without power drawn, come from the
> integration's own toggles. When power stops without such a toggle, after a restart and
> after `send_command`, the switch shows "unknown". A press on the socket while nothing
> draws power goes unseen, so the switch can show "off" while the output is live. Never
> use it to decide whether a socket is safe to touch.
>
> While the state is unknown, switching off sends nothing and gives an error, and
> switching on toggles the output once, which can switch a live output off. If no power
> appears, you then get an error that the state is unknown.

- The socket only has a *toggle* command. The integration checks the readings before
  and after each toggle, and reports an error if it cannot confirm the result.
- Nothing is sent while the readings are paused, for example while the settings menu
  is open on the socket.
- Timer pages on the socket can switch the output by themselves when it is in AUTO.

## The send_command action

`atorch_s1.send_command` sends a raw command and returns the answer. It exists to
investigate other models. Some commands change settings or reset the energy counter.

## Protocol notes

The socket uses the known Atorch protocol on service `FFE0`, characteristic `FFE1`,
as an AC meter (device type `01`). Findings on the `S1BP_BLE`:

| Frame | Effect |
| --- | --- |
| `ff551101330000000001` (short press +) | Toggles the output, also in standby |
| `ff551101340000000002` (short press -) | Toggles the output, also in standby |
| `ff551101320000000000` (enter) | Next page |
| `ff551101310000000007` (setup) | M button |
| `ff551101110000000067`, `ff551101120000000060` | Only wake the screen |

Reports do not contain the output state: only the measured values change when it
switches, voltage is measured before the relay, the runtime keeps counting while the
output is off, and the socket does not answer a toggle.

The energy counter counts in steps of 10 Wh. Reports end in a checksum that does not
follow the usual Atorch algorithm, so reports are checked for plausible values instead.
An unexpected energy value, such as after a counter reset, is only used once three reports
in a row agree.
If you know the algorithm, please open an issue.

## Problems

Open an issue and attach the diagnostics file (**Devices & services > Atorch S1 >
menu > Download diagnostics**).

## Credits

Protocol documentation by [NiceLabs/atorch-console](https://github.com/NiceLabs/atorch-console)
and [syssi/esphome-atorch-dl24](https://github.com/syssi/esphome-atorch-dl24).
Developed with help from Claude, an AI assistant.

This project is not affiliated with or endorsed by Atorch. The Atorch name and logo
belong to their owner. Code is released under the [MIT license](LICENSE); the logo is
not covered by it.
