"""Compatibility entry point for native-RVC technical qualification.

Example:
  uv run --extra engines python tools/benchmark_rvc.py voice.pth input.wav --index voice.index
"""

from __future__ import annotations

from studio.tools.qualify_rvc import main

if __name__ == "__main__":
    main()
