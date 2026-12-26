"""Constants for the Atorch S1 integration."""

DOMAIN = "atorch_s1"
NOTIFY_UUID = "0000ffe1-0000-1000-8000-00805f9b34fb"
DATA_TIMEOUT = 60  # seconds without a valid report before reconnecting
MAX_BACKOFF = 60
COMMAND_UUIDS = {
    "ffe1": NOTIFY_UUID,
    "ffe2": "0000ffe2-0000-1000-8000-00805f9b34fb",
}

CMD_TOGGLE = 0x33  # short press of [+]: switches the output, also in standby
OFF_ATTEMPTS = 3  # only repeated while measured power proves the output is on
FRESH_TIMEOUT = 4  # seconds to wait for a new report before switching
CONFIRM_TIMEOUT = 6  # seconds to wait for the reports to show the change
