import asyncio
from types import SimpleNamespace as NS
from unittest.mock import AsyncMock, patch
import pytest
from homeassistant.config_entries import SOURCE_BLUETOOTH, ConfigEntryState
from custom_components.atorch_s1.protocol import (
    EnergyGuard,
    FrameAssembler,
    OutputTracker,
    checksum_ok,
    decode,
)
from custom_components.atorch_s1.diagnostics import async_get_config_entry_diagnostics

F = [
    bytes.fromhex(x)
    for x in (
        "FF55010100090400000E0000040000000000006401F40085002F00000A093C0000000039",
        "FF5501010008EB000000000000000001FE00006401F40000002F003125143C0000000066",
        "FF5501010008FF0000270000210000000000006401F401740031000038083C0000000088",
    )
]
ADDR = "AA:BB:CC:DD:EE:FF"


@pytest.fixture(autouse=True)
def _en(enable_custom_integrations):
    pass


def test_decode():
    r = decode(F[2])
    assert (
        r.voltage,
        r.current,
        r.power,
        r.frequency,
        r.power_factor,
        r.temperature,
    ) == (230.3, 0.039, 3.3, 50.0, 0.372, 49)
    assert decode(F[1]).energy == 5100
    assert all(checksum_ok(f) for f in F)
    bad = bytearray(F[2])
    bad[-1] ^= 1
    assert decode(bytes(bad))  # plausible values, odd checksum
    bad[5] = 0xFF
    assert decode(bytes(bad)) is None


def test_output_tracker():
    on, off = decode(F[2]), decode(F[1])  # runtimes 0:56:08 and 49:37:20
    t = OutputTracker()
    t.update(off)
    assert t.state is None  # no power: off, or on without load
    t.update(on)
    assert t.state is True
    t.update(on)
    t.update(off, switching=True)
    assert t.state is True  # the coordinator decides after its own toggle
    t.state = False
    t.update(off)
    assert t.state is False
    t.update(on)
    t.update(off)
    assert t.state is None  # load stopped, or switched off on the socket
    t.state = False
    t.update(on.__class__(**{**on.__dict__, "current": 0, "power": 0}))
    assert t.state is None  # runtime went back: the socket restarted


@pytest.mark.parametrize("n", [1, 7, 20, 36])
def test_fragments(n):
    a = FrameAssembler()
    out = []
    s = b"\x01\xff" + b"".join(F)
    for i in range(0, len(s), n):
        out += a.feed(s[i : i + n])
    assert out == F or (n in (7, 20, 36) and out)


def _guard(energy=5000):
    guard = EnergyGuard()
    assert [guard.accept(energy, t) for t in range(3)] == [False, False, True]
    return guard


def test_energy_normal_and_after_gap():
    guard = _guard()
    assert guard.accept(5010, 3)
    assert not guard.accept(7000, 4)  # 2 kWh in a second
    assert guard.accept(7000, 3603)  # but fine after an hour out of range


@pytest.mark.parametrize("wrong", [0, 4990, 900000])
def test_energy_single_wrong_value(wrong):
    guard = _guard()
    assert not guard.accept(wrong, 3)
    assert guard.accept(5000, 4)
    assert not guard.accept(wrong, 5)  # earlier wrong value is forgotten
    assert not guard.accept(wrong, 6)


def test_energy_differing_wrong_values():
    guard = _guard()
    assert not any(guard.accept(e, 3 + i) for i, e in enumerate((900000, 0, 70000, 10)))
    assert guard.accept(5000, 7)


def test_energy_reset():
    guard = _guard()
    assert [guard.accept(e, 3 + i) for i, e in enumerate((0, 0, 10, 10))] == [
        False,
        False,
        True,
        True,
    ]


async def test_flow_and_sensors(hass):
    cbs = {}
    char = NS(
        uuid="0000ffe1-0000-1000-8000-00805f9b34fb", properties=["notify", "write"]
    )
    sent = []

    class Svc(list):
        def get_characteristic(self, u):
            return char if u == char.uuid else None

    class Client:
        services = Svc([NS(uuid="ffe0", characteristics=[char])])

        async def write_gatt_char(self, c, d, response):
            sent.append(d.hex())
            cbs["n"](c, bytearray.fromhex("ff55020101000040"))

        disconnect = AsyncMock()

        async def start_notify(self, c, cb):
            cbs["n"] = cb

    async def conn(cls, dev, name, disconnected_callback):
        cbs["d"] = disconnected_callback
        return Client()

    P = "custom_components.atorch_s1.coordinator."
    hass.config.components.add("bluetooth_adapters")
    hass.config.components.add("bluetooth")
    with (
        patch(P + "establish_connection", conn),
        patch(P + "bluetooth.async_ble_device_from_address", return_value=object()),
    ):
        res = await hass.config_entries.flow.async_init(
            "atorch_s1",
            context={"source": SOURCE_BLUETOOTH},
            data=NS(address=ADDR, name="S1BP_BLE"),
        )
        assert res["step_id"] == "confirm"
        res = await hass.config_entries.flow.async_configure(res["flow_id"], {})
        await hass.async_block_till_done()
        entry = res["result"]
        assert entry.state is ConfigEntryState.LOADED
        assert hass.states.get("sensor.atorch_s1_power").state == "unavailable"
        await asyncio.sleep(0.05)
        for _ in range(3):  # the first energy value needs three equal reports
            assert hass.states.get("sensor.atorch_s1_power").state == "unavailable"
            cbs["n"](char, bytearray(F[2][:20]))
            cbs["n"](char, bytearray(F[2][20:]))
        await hass.async_block_till_done()
        assert hass.states.get("sensor.atorch_s1_voltage").state == "230.3"
        d = await async_get_config_entry_diagnostics(hass, entry)
        assert [f["accepted"] for f in d["frames"]] == [False, False, True]
        spike = bytearray(F[2])
        spike[0x0E] = 0x10
        cbs["n"](char, spike)
        await hass.async_block_till_done()
        assert float(hass.states.get("sensor.atorch_s1_energy").state) == 0
        assert not sent

        def call(data):
            return hass.services.async_call(
                "atorch_s1", "send_command", data, blocking=True, return_response=True
            )

        r = await call({"command": "50"})
        assert sent == ["ff551101320000000000"] and r["received"] == [
            "ff55020101000040"
        ]
        await call({"data": "FF551101310000000007"})
        assert sent[-1] == "ff551101310000000007"
        import voluptuous as vol
        from homeassistant.exceptions import HomeAssistantError

        for bad in ({"command": 5}, {}, {"data": "zz"}, {"command": 50, "data": "00"}):
            with pytest.raises(vol.Invalid):
                await call(bad)
        with pytest.raises(HomeAssistantError):
            await call({"command": 50, "characteristic": "ffe2"})
        cbs["d"](None)
        await asyncio.sleep(0.05)
        await hass.async_block_till_done()
        assert hass.states.get("sensor.atorch_s1_voltage").state == "unavailable"
        assert await hass.config_entries.async_unload(entry.entry_id)
        Client.disconnect.assert_awaited()
