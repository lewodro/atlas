"""The one place the Atlas version is written.

`pyproject.toml` reads this file at build time, `atlas --version` prints it,
and the web UI can show it. Bump it here only.
"""

__version__ = "0.6.0"
