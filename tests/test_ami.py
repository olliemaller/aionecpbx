"""AmiClient against a fake FreePBX manager on loopback."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

import pytest

from aionecpbx import (
    LIVE_ANSWERED,
    LIVE_ENDED,
    LIVE_RINGING,
    AmiAuthError,
    AmiClient,
    LiveCall,
    async_test_login,
    parse_message,
)
import aionecpbx.ami as ami_module

from .fakes import FakeAmi, wait_for


@pytest.fixture(autouse=True)
def fast(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ami_module, "_RECONNECT_MIN", 0.05)
    monkeypatch.setattr(ami_module, "_RECONNECT_MAX", 0.1)
    monkeypatch.setattr(ami_module, "AUTH_RETRY", 0.05)


@pytest.fixture
async def fake() -> AsyncIterator[FakeAmi]:
    server = FakeAmi()
    await server.start()
    yield server
    await server.stop()


def test_parse_message() -> None:
    assert parse_message("Event: Hangup\nUniqueid: 1\nUniqueid: 2\nnot a pair") == {
        "Event": "Hangup",
        "Uniqueid": "1",
    }


async def test_call_lifecycle_and_dnd(fake: FakeAmi) -> None:
    changes: list[tuple[str, str]] = []
    states: list[bool] = []

    def on_change(call: LiveCall, what: str) -> None:
        changes.append((call.caller_number or "", what))

    client = AmiClient("127.0.0.1", fake.port, "ha", "s3cret", on_change, states.append)
    client.start()
    await wait_for(lambda: client.connected)

    # Not a call coming in: an outgoing leg is ignored.
    await fake.event(Event="Newchannel", Uniqueid="9", ChannelStateDesc="Down")
    await fake.event(
        Event="Newchannel",
        Uniqueid="1",
        Linkedid="1",
        ChannelStateDesc="Ring",
        CallerIDNum="0491570156",
        CallerIDName="<unknown>",
        Exten="s",
    )
    await wait_for(lambda: len(client.ringing) == 1)
    call = client.ringing[0]
    assert call.caller_name is None
    assert call.extension is None
    await fake.event(Event="DialBegin", Uniqueid="1", Linkedid="1", DestCallerIDNum="103")
    await wait_for(lambda: client.calls["1"].extension == "103")
    await fake.event(Event="Newstate", Uniqueid="2", Linkedid="1", ChannelStateDesc="Up")
    await wait_for(lambda: len(client.active) == 1)
    await fake.event(Event="Hangup", Uniqueid="2", Linkedid="1")  # one leg only
    await fake.event(Event="Hangup", Uniqueid="1", Linkedid="1")
    await wait_for(lambda: not client.calls)
    assert changes == [
        ("0491570156", LIVE_RINGING),
        ("0491570156", LIVE_RINGING),
        ("0491570156", LIVE_ANSWERED),
        ("0491570156", LIVE_ENDED),
    ]

    # Answered through DialEnd instead.
    await fake.event(Event="Newstate", Uniqueid="5", ChannelStateDesc="Ringing")
    await fake.event(Event="DialEnd", Uniqueid="5", DialStatus="ANSWER", DestCallerIDNum="104")
    await wait_for(lambda: len(client.active) == 1)
    assert client.active[0].extension == "104"

    assert await client.get_dnd("103") is False
    await client.set_dnd("103", True)
    assert fake.db == {"DND/103": "YES"}
    assert await client.get_dnd("103") is True
    await client.set_dnd("103", False)
    assert fake.db == {}

    # A dropped connection ends every live call and reconnects by itself.
    await fake.drop()
    await wait_for(lambda: not client.connected)
    assert changes[-1][1] == LIVE_ENDED
    await wait_for(lambda: client.connected)
    assert states[:3] == [True, False, True]
    await client.stop()
    with pytest.raises(ConnectionError):
        await client.action("Ping")


async def test_dnd_events(fake: FakeAmi) -> None:
    seen: list[tuple[str, bool]] = []
    client = AmiClient(
        "127.0.0.1",
        fake.port,
        "ha",
        "s3cret",
        lambda _c, _w: None,
        on_dnd=lambda e, on: seen.append((e, on)),
    )
    client.start()
    await wait_for(lambda: client.connected)
    await fake.event(Event="DeviceStateChange", Device="Custom:DND901", State="BUSY")
    await fake.event(Event="DeviceStateChange", Device="Custom:DND901", State="UNKNOWN")
    await fake.event(Event="DeviceStateChange", Device="DND/902", State="INUSE")
    await fake.event(
        Event="DeviceStateChange", Device="PJSIP/901", State="BUSY"
    )  # a phone, not DND
    await fake.event(Event="DeviceStateChange", Device="Custom:DND901", State="NOT_INUSE")
    await wait_for(lambda: len(seen) == 3)
    assert seen == [("901", True), ("902", True), ("901", False)]
    await client.stop()


async def test_wrong_secret_stops_trying(fake: FakeAmi) -> None:
    failures: list[str] = []
    client = AmiClient(
        "127.0.0.1", fake.port, "ha", "wrong", lambda _c, _w: None, None, failures.append
    )
    client.start()
    await wait_for(lambda: client.auth_failed)
    assert client.last_error.startswith("login:")
    assert failures == ["Authentication failed"]
    assert sum(a.get("Action") == "Login" for a in fake.actions) == 2  # tried once more
    await wait_for(lambda: client._task is not None and client._task.done())
    await client.stop()


async def test_bad_event_is_logged_not_fatal(
    fake: FakeAmi, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = AmiClient("127.0.0.1", fake.port, "ha", "s3cret", lambda _c, _w: None)

    def boom(_event: str, _msg: dict[str, str]) -> None:
        raise ValueError("odd")

    monkeypatch.setattr(client, "_call_event", boom)
    client.start()
    await wait_for(lambda: client.connected)
    await fake.event(Event="Newchannel", Uniqueid="1")
    await fake.event(Event="Unrelated")  # no id: ignored before _call_event
    assert client.connected
    await client.stop()


async def test_test_login(fake: FakeAmi) -> None:
    await async_test_login("127.0.0.1", fake.port, "ha", "s3cret")
    with pytest.raises(AmiAuthError):
        await async_test_login("127.0.0.1", fake.port, "ha", "nope")
    with pytest.raises(OSError):
        await async_test_login("127.0.0.1", 1, "ha", "s3cret")
    with pytest.raises(AmiAuthError):
        await async_test_login("127.0.0.1", fake.port, "ha", "x\r\nAction: Originate")


async def test_line_breaks_in_fields_are_refused(fake: FakeAmi) -> None:
    client = AmiClient("127.0.0.1", fake.port, "ha", "s3cret", lambda _c, _w: None)
    client.start()
    await wait_for(lambda: client.connected)
    with pytest.raises(ValueError, match="line breaks"):
        await client.set_dnd("101\r\nAction: Originate", True)
    assert not client._pending
    assert await client.get_dnd("101") in (True, False)  # still works after the refusal
    await client.stop()


async def test_line_over_64_kib_reconnects(fake: FakeAmi, caplog: pytest.LogCaptureFixture) -> None:
    """asyncio's readline raises ValueError on a very long line; the client
    logs it and reconnects instead of stopping for good."""
    states: list[bool] = []
    client = AmiClient("127.0.0.1", fake.port, "ha", "s3cret", lambda _c, _w: None, states.append)
    client.start()
    await wait_for(lambda: client.connected)
    await fake.event(Event="Newchannel", Uniqueid="1", Junk="x" * 70_000)
    await wait_for(lambda: states[:3] == [True, False, True])
    assert "failed; reconnecting" in caplog.text
    await client.stop()


async def test_failing_callbacks_do_not_stop_the_client(fake: FakeAmi) -> None:
    states: list[bool] = []

    def on_state(value: bool) -> None:
        states.append(value)
        raise RuntimeError("broken")

    def on_change(_call: LiveCall, _what: str) -> None:
        raise RuntimeError("broken")

    client = AmiClient("127.0.0.1", fake.port, "ha", "s3cret", on_change, on_state)
    client.start()
    await wait_for(lambda: client.connected)
    await fake.event(Event="Newchannel", Uniqueid="1", ChannelStateDesc="Ring")
    await wait_for(lambda: len(client.ringing) == 1)
    await fake.drop()  # ends every call, calling the broken callbacks again
    await wait_for(lambda: states[:3] == [True, False, True])
    assert not client.calls
    await client.stop()


async def test_ringing_call_expires_when_its_hangup_is_missed(
    fake: FakeAmi, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ami_module, "RINGING_MAX_AGE", 0.1)
    changes: list[str] = []
    client = AmiClient(
        "127.0.0.1", fake.port, "ha", "s3cret", lambda _c, what: changes.append(what)
    )
    client.start()
    await wait_for(lambda: client.connected)
    await fake.event(Event="Newchannel", Uniqueid="1", ChannelStateDesc="Ring")
    await wait_for(lambda: len(client.ringing) == 1)
    await wait_for(lambda: not client.calls)
    assert changes == [LIVE_RINGING, LIVE_ENDED]
    # An answered call is left alone.
    await fake.event(Event="Newchannel", Uniqueid="2", ChannelStateDesc="Ring")
    await fake.event(Event="DialEnd", Uniqueid="2", DialStatus="ANSWER")
    await wait_for(lambda: len(client.active) == 1)
    await asyncio.sleep(0.2)
    assert len(client.active) == 1
    await client.stop()


async def test_silent_freepbx_is_noticed_by_ping(
    fake: FakeAmi, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A FreePBX that stops answering without closing the socket is noticed."""
    monkeypatch.setattr(ami_module, "PING_INTERVAL", 0.05)
    monkeypatch.setattr(ami_module, "_TIMEOUT", 0.1)
    states: list[bool] = []
    client = AmiClient("127.0.0.1", fake.port, "ha", "s3cret", lambda _c, _w: None, states.append)
    client.start()
    await wait_for(lambda: client.connected)
    await wait_for(lambda: any(a.get("Action") == "Ping" for a in fake.actions))
    fake.answer_pings = False
    await wait_for(lambda: states[:2] == [True, False])
    fake.answer_pings = True
    await wait_for(lambda: client.connected)
    await client.stop()


async def test_outgoing_call_from_an_extension_is_not_ringing(fake: FakeAmi) -> None:
    """A phone dialling out starts its own channel in state Ring too."""
    changes: list[str] = []
    client = AmiClient(
        "127.0.0.1", fake.port, "ha", "s3cret", lambda _c, what: changes.append(what)
    )
    client.start()
    await wait_for(lambda: client.connected)
    await fake.event(
        Event="Newchannel",
        Channel="PJSIP/101-00000001",
        Uniqueid="10",
        Linkedid="10",
        ChannelStateDesc="Ring",
        Context="from-internal",
        CallerIDNum="101",
        Exten="0491570157",
    )
    await fake.event(
        Event="Newchannel",
        Channel="PJSIP/trunk-00000002",
        Uniqueid="11",
        Linkedid="10",
        ChannelStateDesc="Down",
        Context="from-trunk",
    )
    await fake.event(
        Event="DialBegin",
        Channel="PJSIP/101-00000001",
        Uniqueid="10",
        Linkedid="10",
        Context="from-internal",
        CallerIDNum="101",
        DestUniqueid="11",
        DestLinkedid="10",
        DialString="0491570157@trunk",
    )
    await fake.event(Event="Newstate", Uniqueid="11", Linkedid="10", ChannelStateDesc="Ringing")
    await fake.event(Event="Newstate", Uniqueid="11", Linkedid="10", ChannelStateDesc="Up")
    await fake.event(Event="Hangup", Uniqueid="11", Linkedid="10")
    await fake.event(Event="Hangup", Uniqueid="10", Linkedid="10")
    # An incoming call afterwards is still followed.
    await fake.event(
        Event="Newchannel",
        Uniqueid="20",
        Linkedid="20",
        ChannelStateDesc="Ring",
        Context="from-trunk",
        CallerIDNum="0491570157",
    )
    await wait_for(lambda: len(client.ringing) == 1)
    assert changes == [LIVE_RINGING]
    assert client.ringing[0].uniqueid == "20"
    await client.stop()


async def test_dnd_also_sets_the_freepbx_hint(fake: FakeAmi) -> None:
    client = AmiClient("127.0.0.1", fake.port, "ha", "s3cret", lambda _c, _w: None)
    client.start()
    await wait_for(lambda: client.connected)
    await client.set_dnd("103", True)
    await client.set_dnd("103", False)
    hints = [(a["Variable"], a["Value"]) for a in fake.actions if a.get("Action") == "Setvar"]
    assert hints == [
        ("DEVICE_STATE(Custom:DND103)", "BUSY"),
        ("DEVICE_STATE(Custom:DND103)", "NOT_INUSE"),
    ]
    await client.stop()


async def test_dnd_off_reports_a_refusal(fake: FakeAmi) -> None:
    client = AmiClient("127.0.0.1", fake.port, "ha", "s3cret", lambda _c, _w: None)
    client.start()
    await wait_for(lambda: client.connected)
    fake.dbdel_error = "Database entry not found"
    await client.set_dnd("103", False)  # already off: fine
    fake.dbdel_error = "Permission denied"
    with pytest.raises(ConnectionError, match="Permission denied"):
        await client.set_dnd("103", False)
    await client.stop()


async def test_get_dnd_reports_a_refusal(fake: FakeAmi) -> None:
    client = AmiClient("127.0.0.1", fake.port, "ha", "s3cret", lambda *a: None)
    client.start()
    await wait_for(lambda: client.connected)
    assert await client.get_dnd("103") is False  # "Database entry not found" means off
    fake.dbget_error = "Permission denied"
    with pytest.raises(ConnectionError, match="Permission denied"):
        await client.get_dnd("103")
    await client.stop()


async def test_no_actions_before_login(fake: FakeAmi) -> None:
    client = AmiClient("127.0.0.1", fake.port, "ha", "s3cret", lambda _c, _w: None)
    client._writer = object()  # type: ignore[assignment]  # socket open, login not done
    with pytest.raises(ConnectionError):
        await client.action("DBGet", Family="DND", Key="101")


async def test_login_rejection_is_retried_once(
    fake: FakeAmi, monkeypatch: pytest.MonkeyPatch
) -> None:
    failures: list[str] = []
    fake.secret = "other"  # e.g. FreePBX reloading manager.conf
    client = AmiClient(
        "127.0.0.1", fake.port, "ha", "s3cret", lambda _c, _w: None, None, failures.append
    )
    client.start()
    await wait_for(lambda: client.last_error is not None)
    fake.secret = "s3cret"
    await wait_for(lambda: client.connected)
    assert failures == []
    assert not client.auth_failed
    await client.stop()


async def test_tls_context_is_passed_on(monkeypatch: pytest.MonkeyPatch) -> None:
    import ssl

    seen: list[object] = []

    async def fake_open(*_args: object, **kwargs: object) -> None:
        seen.append(kwargs.get("ssl"))
        raise OSError("refused")

    monkeypatch.setattr(asyncio, "open_connection", fake_open)
    context = ssl.create_default_context()
    with pytest.raises(OSError):
        await async_test_login("127.0.0.1", 5039, "ha", "s3cret", ssl=context)
    client = AmiClient("127.0.0.1", 5039, "ha", "s3cret", lambda _c, _w: None, ssl=context)
    client.start()
    await wait_for(lambda: len(seen) == 2)
    await client.stop()
    assert seen == [context, context]


async def test_local_transfer_ring_in_from_internal_still_rings(fake: FakeAmi) -> None:
    """A transfer that rings a house phone through Local/<ext>@from-internal is
    a call coming in, with the real caller's number."""
    client = AmiClient("127.0.0.1", fake.port, "ha", "s3cret", lambda _c, _w: None)
    client.start()
    await wait_for(lambda: client.connected)
    await fake.event(
        Event="Newchannel",
        Channel="Local/103@from-internal-00000001;2",
        Uniqueid="30",
        Linkedid="30",
        ChannelStateDesc="Ring",
        Context="from-internal",
        CallerIDNum="0491570156",
        Exten="103",
    )
    await wait_for(lambda: len(client.ringing) == 1)
    assert client.ringing[0].caller_number == "0491570156"
    await client.stop()
