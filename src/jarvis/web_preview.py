"""Run the updated web application on a separate local port."""
from __future__ import annotations

import argparse
from dataclasses import replace
from pathlib import Path

from jarvis.api import serve
from jarvis.launcher import _configure


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8766)
    args = parser.parse_args()
    settings = _configure(Path(__file__).resolve().parents[2])
    serve(replace(settings, port=args.port))


if __name__ == "__main__":
    main()
