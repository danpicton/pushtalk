"""Shared socket-path resolution.

Kept in its own module (rather than in daemon.py) so that sttctl — which
runs on every keypress — doesn't pay for importing numpy.
"""

import os


def _runtime_dir():
    return os.environ.get("XDG_RUNTIME_DIR", f"/tmp/user-{os.getuid()}")


def default_socket_path():
    """Path of the control socket.

    PUSHTALK_SOCKET overrides everything, so daemon and client agree
    without having to pass --socket to both.
    """
    override = os.environ.get("PUSHTALK_SOCKET")
    if override:
        return override
    return os.path.join(_runtime_dir(), "sttd.sock")


def default_state_path():
    """Path of the state file (one word: idle/recording/transcribing/off).

    Written on every transition so status bars can read the current state
    without connecting to the socket on a timer.
    """
    override = os.environ.get("PUSHTALK_STATE")
    if override:
        return override
    return os.path.join(_runtime_dir(), "sttd.state")
