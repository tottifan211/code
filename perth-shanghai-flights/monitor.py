#!/usr/bin/env python3
"""Top-level CLI entrypoint for Perth (PER) <-> Shanghai (PVG) WA School Holidays Flight Monitor."""

from __future__ import annotations

import sys

from src.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
