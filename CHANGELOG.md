# Changelog

## Unreleased

- AMI: `get_dnd` raises `ConnectionError` when FreePBX refuses the request (for
  example when the manager user lacks `system` access) instead of returning
  `False`, which read as do-not-disturb being off.
- SMDR: when the phone system's clock is up to five minutes ahead, a call just
  after its midnight gets the new day's date (and at New Year the new year's),
  not one a day (or a year) too early.

## 0.3.0

Bug, privacy and reliability fixes from a code audit.

- SMDR: a call whose caller or extension name holds a column title (for
  example "PETROL STATION") is no longer skipped as a header. A header now
  needs at least two column titles.
- SMDR: a masked number ("0412XXXXXX") only takes a phonebook name when the
  visible digits lead to exactly one name.
- SMDR: a start time printed with seconds is no longer read as the duration.
- SMDR: LOST and ABANDON only count as missed-call flags after the last time
  column, so a name such as "LOST DOGS HOME" doesn't mark a call as missed.
- `parse_mapping` keeps a comma inside a name ("Smith, Sam"); a comma or
  semicolon only starts a new pair when a number and a colon follow.
- New `redact_line()` hides digits after the first four and names in a call-log
  line. The SMDR debug log now uses it, so it no longer holds full numbers or
  names.
- AMI: TCP keepalive plus a `Ping` every 60 seconds. A FreePBX that stops
  answering is noticed, `connected` goes false and the client reconnects.
- AMI: calls dialled from FreePBX's own phones (a PJSIP, SIP or IAX2 channel in
  context `from-internal`) are no longer reported as ringing. Local channels,
  such as a transfer ringing a phone, still are.
- AMI: `set_dnd` also sets FreePBX's `Custom:DND<ext>` hint, as `*76` does, so
  phone lamps follow. This needs write "call" on the manager user; without it
  only AstDB changes, as before.
- AMI: `set_dnd(..., False)` raises when FreePBX refuses, except when the key
  was already gone. `action()` refuses everything but Login until logged in.
- AMI: a rejected login is tried once more after 60 seconds (FreePBX may be
  reloading `manager.conf`) before the client gives up.
- AMI: optional `ssl=` context on `AmiClient` and `async_test_login` for
  Asterisk's manager over TLS (usually port 5039).
- CI: actions pinned to commits; Dependabot for actions and pip.

## 0.2.5

Released 7 December 2026. Security fix.

- `AmiClient` refuses an action whose field values contain a line break
  (carriage return or line feed), so a value can't add extra AMI headers or
  actions.
- The release workflow pins the PyPI publish action to a commit and gives the
  workflow token read-only access by default.
- Tests use made-up extension names.

## 0.2.4

Released 30 November 2026.

- Docs and the command-line help use generic example addresses (192.168.1.x).
- README: new logo and light/dark banner; licence file copyright lines fixed. No code changes.

## 0.2.3

- New `on_dnd(extension, on)` callback on `AmiClient`. FreePBX sets the hint
  `Custom:DND<ext>` whenever do-not-disturb changes (from a phone with *76, the
  GUI or UCP), and Asterisk reports it as a `DeviceStateChange` event, so the
  caller hears about it straight away instead of having to poll `get_dnd`.
  This needs FreePBX's do-not-disturb hints on (Advanced Settings, on by
  default). `DND/<ext>` devices are read the same way.

## 0.2.2

Released 24 November 2026. Reliability and privacy fixes.

- `AmiClient` no longer stops for good on a line over 64 KiB (asyncio's
  `readline` raises `ValueError`) or when a callback raises. Both clients now
  log the error and reconnect, and a failing `on_state`, `on_change` or
  `on_auth_failed` callback is logged instead of ending the read loop.
- A call left ringing because FreePBX's Hangup was missed now ends by itself
  after `RINGING_MAX_AGE` (10 minutes). Answered calls are not affected.
- `SmdrClient` only resets its reconnect back-off once a line arrives or the
  connection has stayed up for `STABLE_AFTER` (60 seconds). A phone system
  that accepts and closes straight away no longer gets a new connection every
  5 seconds.
- A failing `on_line` callback no longer writes the SMDR line, which can hold
  phone numbers, to the error log. The line is still logged at debug level.
- `parse_line` removes the external number from the exact place it was found,
  so the same digits inside another token can't be mistaken for it.
- The comment on the external number pattern now says 5 or more digits, which
  is what it matches.

## 0.2.1

- Fixed: a call was marked missed when a name on the line contained one of the
  missed-call words, such as the caller ID name "BLOSTON" (LOST). They now count
  only as whole words.

## 0.2.0

- `AmiClient` takes an `on_auth_failed` callback, called once with FreePBX's
  message when the login is rejected, and has an `auth_failed` property. The
  client still stops trying after a rejected login, so it can't lock the
  manager user out.

## 0.1.0

First release, moved out of the [NEC PBX integration for Home Assistant](https://github.com/olliemaller/ha-nec-pbx) so it can be used on its own.

- `SmdrClient`: SMDR TCP client with TCP keepalive and reconnect back-off (5 s to 5 min).
- `parse_line` and helpers: token-based SMDR parser for SL2100 and SV9100 layouts, phonebook and extension name lookup, Australian number normalising.
- `AmiClient`: FreePBX live calls (ringing, answered, ended) and do-not-disturb, with `async_test_login`.
- `aionecpbx` command-line tool: `parse`, `listen`, `ami`.
- Fully typed (`mypy --strict`), 98% test coverage.
