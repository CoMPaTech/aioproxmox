"""Constant definitions."""

DEFAULT_PVE_PORT = 8006
# How long a host gets to prove it is there, at most - a client with a
# shorter timeout of its own uses that. Short on purpose: it is asked on
# the error path, where every second is added to a request that has
# already waited out its own timeout.
PROBE_TIMEOUT = 10.0
# How old the permissions a caller read may get before the client reads them
# again, in seconds. A privilege revoked in Proxmox is lost to the caller
# within this time, without the caller having to ask again.
PERMISSIONS_MAX_AGE = 900.0
