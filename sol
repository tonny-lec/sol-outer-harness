#!/usr/bin/env python3
import os
import sys
from pathlib import Path

sys.dont_write_bytecode = True
os.umask(0o077)
sys.path.insert(0, str(Path(__file__).resolve().parent))

from solharness.cli import main

if __name__ == "__main__":
    raise SystemExit(main())
