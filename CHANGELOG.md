# Changelog

All notable changes to this project are documented here. This project uses
[semantic versioning](https://semver.org/); the version in
`custom_components/fleetbridge/manifest.json` is what HACS and Home Assistant
read.

## 0.1.0

First version.

- Device tracker, sensors and binary sensors per vehicle, polled every 60 s
- Street address and coordinates of the vehicle and its navigation destination
- Trips and distance today
- Optional driver sensors, off by default
- Position hidden during private trips, on by default
- Experimental message queue mode for near real-time positions
- Config, reauthentication and options flow, diagnostics, English and German
