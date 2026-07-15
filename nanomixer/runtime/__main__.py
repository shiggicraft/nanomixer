"""Allows `python3 -m nanomixer.runtime` as the systemd ExecStart."""

from .mixer import main

if __name__ == "__main__":
    main()
