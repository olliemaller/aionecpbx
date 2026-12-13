<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/olliemaller/aionecpbx/main/images/banner-dark.png">
    <img src="https://raw.githubusercontent.com/olliemaller/aionecpbx/main/images/banner.png" alt="aionecpbx" width="100%">
  </picture>
</p>

# aionecpbx

[![PyPI](https://img.shields.io/pypi/v/aionecpbx?style=for-the-badge&color=FFFFFF&labelColor=000000)](https://pypi.org/project/aionecpbx/)
[![Checks](https://img.shields.io/github/actions/workflow/status/olliemaller/aionecpbx/ci.yml?branch=main&style=for-the-badge&label=checks&labelColor=000000)](https://github.com/olliemaller/aionecpbx/actions/workflows/ci.yml)
[![Licence](https://img.shields.io/badge/licence-MIT-FFFFFF?style=for-the-badge&labelColor=000000)](https://github.com/olliemaller/aionecpbx/blob/main/LICENSE)
[![Read the write-up](https://img.shields.io/badge/Read-the%20write--up-FFFFFF?style=for-the-badge&labelColor=000000)](https://maller.com.au/projects/nec-pbx/)
[![maller.com.au](https://img.shields.io/badge/Site-maller.com.au-FFFFFF?style=for-the-badge&labelColor=000000)](https://maller.com.au/)

Async Python clients for **NEC SL2100 and SV9100** phone systems, and for live calls through **FreePBX**.

- **`SmdrClient`** keeps a connection to the phone system's SMDR (call log) port open, reconnects by itself, and hands over each line.
- **`parse_line`** turns an SMDR line into an `SmdrRecord`: direction, start, ring and talk time, line, extension, number, and whether it was missed. It works on tokens rather than fixed columns, so the different 35-01 and 35-02 layouts read the same way, and it never raises.
- **`AmiClient`** follows calls through FreePBX's Asterisk Manager Interface as they ring, are answered and end, and turns do-not-disturb on and off per extension.

Standard library only. Python 3.12 or later. It powers the [NEC PBX integration for Home Assistant](https://github.com/olliemaller/ha-nec-pbx).

## Install

```bash
pip install aionecpbx
```

## Call log (SMDR)

Turn SMDR on in the phone system first (PC Pro or WebPro):

| Program | Setting |
|---|---|
| 10-20, type 5 | SMDR output TCP port: `4001` on Australian systems |
| 35-01-01 | Output port: **LAN** |
| 35-02-08 | Print incoming calls: **on** (or you won't see incoming or missed calls) |

Only one program can hold the SMDR port at a time.

```python
import asyncio
from aionecpbx import SmdrClient, parse_line


def on_line(line: str) -> None:
    record = parse_line(line, extensions={"103": "Kitchen"}, phonebook={"0491570156": "Alex"})
    if record:
        print(
            record.direction, record.station_name, record.number, record.caller_name, record.missed
        )


async def main() -> None:
    client = SmdrClient("192.168.1.10", 4001, on_line)
    client.start()
    await asyncio.sleep(3600)
    await client.stop()


asyncio.run(main())
```

A record is only written when a call **ends**. For calls as they ring, use FreePBX below.

A few things `parse_line` is careful about:

- **Headers.** The phone system prints column-title lines now and then. A line counts as a header, and returns `None`, only when it holds at least two column titles, so a call from "PETROL STATION" isn't thrown away.
- **Masked numbers.** Some lines show the number partly hidden, such as `0491XXXXXX`. It only takes a phonebook name when the visible digits lead to exactly one entry; otherwise the call has no name rather than the wrong one.

To log or share a call-log line without the numbers and names in it, use `redact_line()`. It keeps the first four digits of a number and the layout, and hides the rest:

```python
from aionecpbx import redact_line

redact_line("IC 0001  10:00  001   00:01:00  103   0491570156   0:08")
# 'IC 0001  10:00  001   00:01:00  103   0491xxxxxx   0:08'
```

`SmdrClient`'s own debug log already uses it.

`SmdrClient` reconnects by itself, waiting 5 seconds at first and doubling up to 5 minutes. The wait starts again from 5 seconds once a line arrives or the connection has stayed up for a minute, so a phone system that accepts and drops the connection straight away isn't hammered. `on_state(connected)` is called when the connection comes and goes, and `last_error` says why it last dropped.

To check an address and port before you start the client, for example in a setup form:

```python
from aionecpbx import async_probe

await async_probe("192.168.1.10", 4001)  # raises OSError or TimeoutError if it can't connect
```

`async_probe` opens a connection and closes it again. The phone system only lets one program hold the SMDR port, so don't probe while your own client is connected: the probe either fails or takes the port for a moment.

## Live calls (FreePBX)

In FreePBX, **Settings > Asterisk Manager Users > Add Manager**: permit your address, and give it at least read `call` and `system`, and write `system` for do-not-disturb. Write `call` is optional: it lets `set_dnd` also set FreePBX's do-not-disturb hint, so phone lamps follow. Pass `ssl=` (an `ssl.SSLContext`) to `AmiClient` or `async_test_login` to use the manager's TLS port, usually 5039. Without it the login and every call go over the network in plain text, so use plain 5038 only on a network you trust.

```python
from aionecpbx import AmiClient, LiveCall


def on_change(call: LiveCall, what: str) -> None:
    print(what, call.caller_number, call.caller_name, call.extension)  # ringing / answered / ended


client = AmiClient("192.168.1.20", 5038, "homeassistant", "secret", on_change)
client.start()
...
await client.set_dnd("103", True)
```

To hear when do-not-disturb changes anywhere else, such as *76 on a phone, pass `on_dnd`. FreePBX reports it through its `Custom:DND<ext>` hint, so its do-not-disturb hints must be on (they are by default):

```python
client = AmiClient(..., on_change, on_dnd=lambda extension, on: print(extension, on))
```

A rejected login is tried once more after 60 seconds, in case FreePBX was reloading its manager settings. If that fails too, the client stops rather than retrying, so it can't lock the manager user out. To hear about it, pass `on_auth_failed`, which is called once with FreePBX's message, for example to ask the user for a new secret. The `auth_failed` property stays true until you make a new client:

```python
def on_auth_failed(message: str) -> None:
    print("FreePBX rejected the login:", message)


client = AmiClient(
    "192.168.1.20",
    5038,
    "homeassistant",
    "secret",
    on_change,
    on_auth_failed=on_auth_failed,
)
```

The client sends a `Ping` every 60 seconds and turns on TCP keepalive. If FreePBX stops answering without closing the connection, `connected` goes false and the client reconnects by itself, waiting 5 seconds at first and up to 5 minutes.

Only incoming calls are reported. A call dialled from one of FreePBX's own phones (a `PJSIP/`, `SIP/` or `IAX2/` channel in context `from-internal`) is skipped. A `Local/` channel in `from-internal` still counts: that's FreePBX ringing a phone for someone else, such as a transfer or ring group, and it carries the real caller.

`async_test_login()` checks a login once. A call still ringing after 10 minutes (`RINGING_MAX_AGE`) is treated as ended, in case FreePBX's Hangup event was missed.

## Command line

```bash
aionecpbx parse "IC 0001  10:00  001   00:01:00  103   0491570156   0:08"
aionecpbx listen 192.168.1.10            # print each call as JSON as it ends
aionecpbx ami 192.168.1.20 --username homeassistant --secret ...
```

## Development

```bash
pip install -e ".[test,lint]"
pytest --cov=aionecpbx
ruff check . && ruff format --check . && mypy
```

Releases are automatic: bump `__version__` in `src/aionecpbx/__init__.py`, add a `CHANGELOG.md` section, and push to `main`.

## Licence

[MIT](LICENSE). See [NOTICE](NOTICE) for trademarks.
