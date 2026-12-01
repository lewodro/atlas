"""Give a spawned native shell its controlling PTY before exec."""

from __future__ import annotations

import fcntl
import os
import sys
import termios


def main() -> None:
    shell = sys.argv[1]
    fcntl.ioctl(0, termios.TIOCSCTTY, 0)
    os.execv(shell, [shell, "-l", "-i"])


if __name__ == "__main__":
    main()
