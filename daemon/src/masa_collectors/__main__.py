"""python -m masa_collectors run --panels DİZİN --out DİZİN  |  python -m masa_collectors once"""

import argparse
import logging
import sys
from pathlib import Path

from . import runner


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(prog="masa-collectors")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--panels", type=Path, required=True)
    r.add_argument("--out", type=Path, required=True)
    sub.add_parser("once")
    args = ap.parse_args(argv)
    if args.cmd == "once":
        return runner.once()
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(asctime)s %(levelname)s %(message)s")
    return runner.run(args.panels, args.out)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
