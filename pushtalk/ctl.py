"""sttctl — tiny client for the pushtalk daemon."""

import argparse
import socket
import sys

from .paths import default_socket_path

COMMANDS = ("start", "stop", "toggle", "cancel", "status")


def main():
    p = argparse.ArgumentParser(prog="sttctl",
                                description="Control the pushtalk daemon")
    p.add_argument("command", choices=COMMANDS)
    p.add_argument("--socket", default=None,
                   help="daemon control socket (default: $PUSHTALK_SOCKET, "
                        "else $XDG_RUNTIME_DIR/sttd.sock); must match the "
                        "daemon's --socket")
    args = p.parse_args()
    path = args.socket or default_socket_path()

    s = socket.socket(socket.AF_UNIX)
    s.settimeout(5)
    try:
        s.connect(path)
    except OSError as e:
        print(f"sttctl: cannot reach daemon at {path} ({e}). "
              f"Is sttd running?", file=sys.stderr)
        sys.exit(1)
    with s:
        s.sendall(args.command.encode() + b"\n")
        try:
            reply = s.recv(256).decode().strip()
        except OSError as e:
            print(f"sttctl: no reply from daemon ({e})", file=sys.stderr)
            sys.exit(1)
    if not reply:
        print("sttctl: daemon closed the connection without replying",
              file=sys.stderr)
        sys.exit(1)
    print(reply)


if __name__ == "__main__":
    main()
