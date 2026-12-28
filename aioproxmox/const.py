"""Constant definitions."""

DEFAULT_PVE_PORT = 8006
# How long a host gets to prove it is there, at most - a client with a
# shorter timeout of its own uses that. Short on purpose: it is asked on
# the error path, where every second is added to a request that has
# already waited out its own timeout.
PROBE_TIMEOUT = 10.0
# How old the permissions a caller read may get before the client tries to
# read them again, in seconds. Best effort: a read that fails keeps the old
# permissions until the next try, one interval later.
PERMISSIONS_MAX_AGE = 900.0
# How long a permissions refresh, with the wait for one, may take when
# neither the client nor the request sets a timeout: the refresh holds a
# lock every request on the client waits for, so a read that stalls must
# not hold them all.
PERMISSIONS_REFRESH_TIMEOUT = 30.0
