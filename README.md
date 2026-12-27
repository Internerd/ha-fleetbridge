# FleetBridge

[![hacs_badge](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://github.com/hacs/integration)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Validate](https://github.com/Internerd/ha-fleetbridge/actions/workflows/validate.yml/badge.svg)](https://github.com/Internerd/ha-fleetbridge/actions/workflows/validate.yml)

*Unofficial, community-run project. Not affiliated with, supported by, or
endorsed by Webfleet or Bridgestone Mobility Solutions B.V. - see the
[Disclaimer](#disclaimer).*

Custom Home Assistant integration that brings the vehicles of a fleet account
into Home Assistant, using the WEBFLEET.connect interface. Position, odometer,
fuel, ignition and more, set up entirely in the UI.

## What you get

One device per vehicle:

| Entity | Notes |
|---|---|
| Device tracker | GPS position, with course, GPS status and vehicle number as attributes |
| Odometer | km |
| Fuel level (%) / fuel volume (l) | Each one appears only once the vehicle reports it, which depends on the tracking hardware |
| Speed, last position | |
| Address | Street address, with the coordinates as an attribute |
| Destination, estimated arrival, distance to destination | While a navigation destination is set; the destination has its coordinates as an attribute |
| Trips today, distance today | From the trip report, every 15 minutes (optional) |
| Ignition, standstill | |
| GPS valid, private trip | Diagnostic |
| Last message | Diagnostic, disabled by default |
| Driver, driver work state | **Off by default**, see [Privacy](#privacy) |

New vehicles appear on their own. Devices of vehicles that left the account
can be deleted in the UI.

## Requirements

- Home Assistant 2025.8 or newer
- An account with WEBFLEET.connect enabled
- An API key (customers request it through the provider's support form)
- A user with the WEBFLEET.connect access right that can see the vehicles

**Use a dedicated user for Home Assistant.** The service rejects overlapping
requests of the same user, so sharing one with other software causes errors on
both sides. Give it read access to the vehicles only.

## Installation

1. HACS → three-dot menu → **Custom repositories**.
2. Add `https://github.com/Internerd/ha-fleetbridge`, category **Integration**.
3. Install **FleetBridge** and restart Home Assistant.
4. **Settings → Devices & services → Add integration → FleetBridge**, then
   enter account name, username, password and API key.

## Options

| Option | Default | |
|---|---|---|
| Polling interval | 60 s | 60 s is also the minimum. One request covers all vehicles. |
| Trips and distance today | on | |
| Driver sensors | off | Switching this off again removes the entities. |
| Hide position during private trips | on | |
| Message queue | off | Experimental, see below. |
| Message queue interval | 20 s | 15-30 s |

### Message queue (experimental)

Polling shows where a vehicle was at the last poll. The message queue delivers
every position the vehicle sends, within seconds. Polling continues alongside
it, both as a fallback and for the fields the queue does not carry.

- The queue belongs to the API user. Messages fetched here are gone for any
  other application reading the same user's queue, so **only enable it with a
  dedicated user**.
- It is created only if it is missing, and deleted when you switch the option
  off or remove the integration. A queue that already existed is used but never
  deleted.

## Privacy

Vehicle positions and driver names are personal data of the people driving. In
the EU the GDPR applies, and employee tracking usually needs a legal basis and
often the works council's consent. The defaults are therefore conservative:

- Driver data is not even requested unless you enable it.
- During a private trip, position, address, speed, course and destination are
  unavailable. Ignition, odometer, the time of the last position and the daily
  totals stay visible. A vehicle stays hidden for as long as its trip mode is
  "private", which can include being parked.
- Home Assistant records history. Consider excluding the entities from the
  [recorder](https://www.home-assistant.io/integrations/recorder/) or shortening
  how long it keeps data.
- Credentials are never logged, and diagnostics redact credentials, names,
  numbers and locations.

## Good to know

- **Quotas:** if the service reports an exhausted quota, FleetBridge sends no
  further request of that kind until the quota window has passed. Entities may
  be unavailable for a minute or two.
- **"Today"** is determined by the service. Trips count on the day they end,
  and the totals reset with the first trip report after midnight.
- **One entry per account.**

## Troubleshooting

| Message | Meaning |
|---|---|
| The user may not use the interface | API key or the WEBFLEET.connect access right is missing |
| The sign-in works, but this user cannot see any vehicles | The user has no rights for the vehicles |
| Error 8015 in the log | Another application is using the same user |

For bug reports, download the diagnostics from the integration's menu and
enable debug logging there.

## Development

```bash
pip install pytest-homeassistant-custom-component ruff
```

```bash
python -m pytest
```

The tests run against a simulated server; no account is needed.

- **AI-assisted development**: this integration was developed with the help of
  Claude (Anthropic) under human direction.

## Disclaimer

Provided as is, without warranty; see [LICENSE](LICENSE). Webfleet is a
registered trademark of Bridgestone Mobility Solutions B.V. or one of its
affiliates. The name is used here only to state which service this integration
works with.
