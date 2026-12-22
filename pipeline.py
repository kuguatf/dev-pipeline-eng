#!/usr/bin/env python3
"""直接运行入口：python pipeline.py <cmd> ..."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent / "src"))

from pipeline_eng.cli import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main())
