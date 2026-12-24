#!/usr/bin/env python3
"""Replay the Vault Op 9, Vault Ops 5/6, insurance receipt and insurance deposit/withdraw model lanes and reject stale checked-in receipts."""
import argparse
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
LANES = (
    ("replay_op9.py", "op9-model-receipt.json"),
    ("replay_op9_prenav.py", "op9-prenav-model-receipt.json"),
    ("replay_op9_tail.py", "op9-tail-model-receipt.json"),
    ("replay_op56.py", "op56-model-receipt.json"),
    ("replay_ins_receipt.py", "ins-receipt-model-receipt.json"),
    ("replay_ins_depwd.py", "ins-depwd-model-receipt.json"),
    ("replay_core_linked.py", "core-linked-model-receipt.json"),
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--crust-home", type=Path, required=True)
    parser.add_argument("--out-dir", type=Path, required=True,
                        help="new directory for verified receipts; must not exist")
    parser.add_argument("--allow-unpinned-local-tree", action="store_true",
                        help="diagnostic only: compare everything except the compiler-pin flag")
    args = parser.parse_args()
    compiler = args.crust_home.resolve()
    output = args.out_dir.resolve()
    if output.exists():
        parser.error("--out-dir must not exist")
    if not output.parent.is_dir():
        parser.error("--out-dir parent must exist")
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1")
    with TemporaryDirectory(prefix=".op9-receipts-", dir=output.parent) as tmp:
        stage = Path(tmp) / "verified"
        stage.mkdir()
        for script, filename in LANES:
            command = [sys.executable, str(HERE / script), "--crust-home", str(compiler)]
            if args.allow_unpinned_local_tree:
                command.append("--allow-unpinned-local-tree")
            raw = subprocess.check_output(command, cwd=HERE.parent, env=env)
            expected = json.loads((HERE / filename).read_bytes())
            actual = json.loads(raw)
            if expected.get("crust_checkout_pin_verified") is not True:
                sys.exit(f"{filename}: checked-in receipt must be from a pinned checkout")
            pin = not args.allow_unpinned_local_tree
            if actual.get("crust_checkout_pin_verified") is not pin:
                sys.exit(f"{filename}: replay reported unexpected compiler-pin status")
            if not pin:
                expected["crust_checkout_pin_verified"] = False
            diffs = sorted(key for key in expected.keys() | actual.keys()
                           if key not in expected or key not in actual or expected[key] != actual[key])
            if diffs:
                sys.exit(f"{filename}: replay differs at {', '.join(diffs)}; review and refresh the checked-in receipt")
            (stage / filename).write_bytes(raw)
            print(f"{filename}: matched", flush=True)
        stage.rename(output)
    print(f"All {len(LANES)} receipts match" + (" (unpinned diagnostic)" if args.allow_unpinned_local_tree else ""))


if __name__ == "__main__":
    main()
