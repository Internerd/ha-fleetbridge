"""Constants for the FleetBridge integration."""

from __future__ import annotations

from datetime import timedelta

DOMAIN = "fleetbridge"

CONF_ACCOUNT = "account"
CONF_API_KEY = "apikey"

# Set in entry.data once this entry has created a message queue itself. Only
# such a queue is ever deleted again.
CONF_QUEUE_CREATED = "queue_created"

OPT_SCAN_INTERVAL = "scan_interval"
OPT_DRIVERS = "drivers"
OPT_HIDE_PRIVATE = "hide_private_trips"
OPT_TRIPS = "trip_report"
OPT_QUEUE = "message_queue"
OPT_QUEUE_INTERVAL = "queue_interval"

DEFAULT_SCAN_INTERVAL = 60
MIN_SCAN_INTERVAL = 60
MAX_SCAN_INTERVAL = 3600
DEFAULT_QUEUE_INTERVAL = 20
MIN_QUEUE_INTERVAL = 15
MAX_QUEUE_INTERVAL = 30

DEFAULT_OPTIONS = {
    OPT_SCAN_INTERVAL: DEFAULT_SCAN_INTERVAL,
    OPT_DRIVERS: False,
    OPT_HIDE_PRIVATE: True,
    OPT_TRIPS: True,
    OPT_QUEUE: False,
    OPT_QUEUE_INTERVAL: DEFAULT_QUEUE_INTERVAL,
}

TRIP_INTERVAL = timedelta(minutes=15)
TRIP_RETRY_INTERVAL = timedelta(minutes=2)
