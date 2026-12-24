#!/usr/bin/env python3
"""Check that replay_op9_prenav.py rejects small edits to the Crust pre-NAV model.

Each mutant changes one bound, error code or guard order in a temporary copy of
vault_op9_prenav.crust. The replay must refuse every mutant and accept the
unmodified source. Nothing in the repository is modified.
"""
import argparse
import importlib.util
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
MUTANTS = [
    ("destTok length bound 165 -> 164", "if d_len < 165 { 29 }", "if d_len < 164 { 29 }"),
    ("portfolio length bound 112 -> 104", "if pfl_len < 112 { 36 }", "if pfl_len < 104 { 36 }"),
    ("vault magic constant", "if v_magic != 1414288976 { 19 }", "if v_magic != 1414288977 { 19 }"),
    ("lockup overflow off by one", "if last_dep > U64_MAX - lockup { 34 }", "if last_dep >= U64_MAX - lockup { 34 }"),
    ("guard 37 error code", "if g == 37 { 501 }", "if g == 37 { 502 }"),
    ("guard 39 error code", "if g == 39 { 514 }", "if g == 39 { 513 }"),
    ("guards 38 and 39 swapped", "if burn == 0 { 38 } else {\n                                if unlock > slot { 39 }",
     "if unlock > slot { 39 } else {\n                                if burn == 0 { 38 }"),
]


def load_replay():
    spec = importlib.util.spec_from_file_location("replay_op9_prenav", HERE / "replay_op9_prenav.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def outcome(replay, home, source, fixture):
    replay.SOURCE = source
    with TemporaryDirectory(prefix="percolator-crust-mutant-") as tmp:
        try:
            f, _ = replay.compiled(home, Path(tmp))
            replay.run_checks(f, fixture)
        except ValueError as e:
            return "refused: " + str(e)[:160]
    return "accepted"


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--crust-home", type=Path, required=True)
    a = p.parse_args()
    replay = load_replay()
    original = (HERE / "vault_op9_prenav.crust").read_text(encoding="utf-8")
    fixture = json.loads((HERE.parent / "tools/fixtures/op9/settle-positive.json").read_bytes())
    home = a.crust_home.resolve()
    results = {}
    with TemporaryDirectory(prefix="percolator-crust-mutants-") as tmp:
        path = Path(tmp) / "vault_op9_prenav.crust"
        path.write_text(original, encoding="utf-8")
        results["unmodified"] = outcome(replay, home, path, fixture)
        for name, old, new in MUTANTS:
            replay.check(original.count(old) == 1, "mutation site not unique: " + name)
            path.write_text(original.replace(old, new), encoding="utf-8")
            results[name] = outcome(replay, home, path, fixture)
    ok = results["unmodified"] == "accepted" and all(
        v.startswith("refused") for k, v in results.items() if k != "unmodified")
    print(json.dumps({"mutants": len(MUTANTS), "all_refused_and_original_accepted": ok,
                      "results": results}, indent=2))
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
