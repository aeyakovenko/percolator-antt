#!/usr/bin/env python3
"""Run one Percolator withdrawal rule, written in Crust and in Lean, on the same 4,000 cases in LiteSVM.

usage: python3 run.py --crust-home CRUST [--check | --write]

Needs: pip install solders==0.29.0 z3-solver==5.5.0, and a Crust checkout at CRUST_PIN.
Prints the results. --check also compares them with results.json, --write replaces it.
"""
import argparse
import hashlib
import json
import random
import statistics
import struct
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
CRUST_PIN = "dcb175a"
M = 2**64 - 1
IX = bytes([183, 18, 70, 156, 148, 109, 161, 34])
RECORD = bytes([121, 34, 121, 35, 91, 62, 85, 222])
# A Crust `require` error is 6000 plus its position. These are the errors Percolator gives for the same rule.
CRUST_ERRORS = {6001: 103, 6002: 108, 6003: 107, 2: 24 << 32}
# Which instructions are the math: the five comparisons and four additions or subtractions of the rule.
MATH = {"crust": (51, 52, 54, 55, 57, 60, 61, 64, 65), "lean": (120, 121, 122, 123, 127, 128, 132, 137, 139)}
MARGIN = "require book.free_cap - amount + book.locked_mm >= book.total_im;"
BROKEN = {
    "cannot withdraw the full balance": ("require amount <= book.free_cap;", "require amount < book.free_cap;"),
    "ignores locked margin": (MARGIN, "require book.free_cap - amount >= book.total_im;"),
    "margin check off by one": (MARGIN, MARGIN.replace(">=", ">")),
    "forgets to update the vault": ("book.vault_bal = book.vault_bal - amount;", "book.vault_bal = book.vault_bal;"),
}


def cases():
    r, out = random.Random(281), []
    edge = [0, 1, 2, 999, 1000, 2**32 - 1, 2**32, 2**63 - 1, 2**63, M - 1, M]
    for _ in range(1500):  # realistic numbers, near each limit
        f = r.randrange(1, 10**r.randrange(2, 16))
        m = r.randrange(0, f + 1)
        a = r.choice([1, f, f + 1, r.randrange(1, f + 1), r.randrange(1, f + 1), 0])
        i = max(0, f - a + m + r.choice([-1, 0, 1, -r.randrange(0, f + 1)]))
        t = max(0, f + r.choice([0, 1, -1, r.randrange(0, 10**15)]))
        v = max(0, t + r.choice([0, -1, r.randrange(0, 10**12)]))
        out.append((a, f, m, i, t, v))
    for _ in range(1500):  # extremes, for overflow
        out.append(tuple(r.choice(edge) for _ in range(6)))
    for _ in range(1000):  # valid ones, across the whole range
        f = r.randrange(1, M + 1)
        a = r.randrange(1, f + 1)
        m = r.randrange(0, M - (f - a) + 1)
        out.append((a, f, m, r.randrange(0, f - a + m + 1), r.randrange(a, M + 1), r.randrange(a, M + 1)))
    return out


def execute(elf, rows, crust):
    """(answers, compute units) from LiteSVM."""
    from solders.account import Account
    from solders.instruction import AccountMeta, Instruction
    from solders.keypair import Keypair
    from solders.litesvm import LiteSVM
    from solders.message import Message
    from solders.pubkey import Pubkey
    from solders.transaction import Transaction
    vm, program, payer, owner, book = LiteSVM(), Pubkey.new_unique(), Keypair(), Keypair(), Pubkey.new_unique()
    vm.add_program(program, elf)
    vm.airdrop(payer.pubkey(), 10**12)
    vm.airdrop(owner.pubkey(), 10**9)
    head, answers, units = RECORD + bytes(owner.pubkey()), [], []
    for amount, *fields in rows:
        before = head + struct.pack("<5Q", *fields)
        vm.set_account(book, Account(10**9, before, program, False, 0))
        call = Instruction(program, IX + struct.pack("<Q", amount),
                           [AccountMeta(book, False, True), AccountMeta(owner.pubkey(), True, False)])
        vm.expire_blockhash()
        block = vm.latest_blockhash()
        result = vm.send_transaction(
            Transaction([payer, owner], Message.new_with_blockhash([call], payer.pubkey(), block), block))
        after = bytes(vm.get_account(book).data)
        if hasattr(result, "err"):
            assert after == before, "a refused withdrawal changed the record"
            error = result.err().err
            code = getattr(error, "code", None)
            if code is None:
                code = 24 << 32 if "ArithmeticOverflow" in str(error) else str(error)
            answers.append(f"err {CRUST_ERRORS.get(code, code) if crust else code}")
            units.append(result.meta().compute_units_consumed())
        else:
            free, locked, need, total, vault = struct.unpack("<5Q", after[40:])
            assert after[:40] == head and [locked, need] == fields[1:3], "a field that should not change did"
            answers.append(f"ok {free} {total} {vault}")
            units.append(result.compute_units_consumed())
    return answers, units


def trace(elf, row):
    """The instructions one call executes, as positions in the code. A small sBPF interpreter."""
    base, stack_top = 0x400000000, 0x200001000
    code = elf[120:]
    rows = [struct.unpack_from("<BBhi", code, k) for k in range(0, len(code) - 7, 8)]
    program, owner = bytes([7] * 32), bytes([9] * 32)

    def account(key, signer, writable, holder, data):
        out = bytes([255, signer, writable, 0, 0, 0, 0, 0]) + key + holder + struct.pack("<QQ", 10**9, len(data))
        return out + data + bytes(10240 + -len(data) % 8) + struct.pack("<Q", M)

    call = IX + struct.pack("<Q", row[0])
    data = struct.pack("<Q", 2) + account(bytes([5] * 32), 0, 1, program, RECORD + owner + struct.pack("<5Q", *row[1:]))
    data += account(owner, 1, 0, bytes(32), b"") + struct.pack("<Q", len(call))
    reg = [0] * 11
    reg[1], reg[2], reg[10] = base, base + len(data), stack_top
    memory, stack, seen, pc = bytearray(data + call + program), bytearray(8192), [], 0
    size = {0x71: 1, 0x69: 2, 0x61: 4, 0x79: 8, 0x73: 1, 0x6b: 2, 0x63: 4, 0x7b: 8, 0x72: 1, 0x7a: 8}
    where = lambda at: (memory, at - base) if at >= base else (stack, at - stack_top + 4096)
    while True:
        op, regs, off, imm = rows[pc]
        d, s = regs & 15, regs >> 4
        seen.append(pc)
        pc += 1
        y = reg[s] if op & 8 else imm & M
        if op == 0x95:
            assert reg[0] == 0
            return seen
        if op == 0x18:
            reg[d] = (imm & 0xffffffff) | (rows[pc][3] & 0xffffffff) << 32
            pc += 1
        elif op in (0x71, 0x69, 0x61, 0x79):
            space, at = where(reg[s] + off)
            reg[d] = int.from_bytes(space[at:at + size[op]], "little")
        elif op in size:
            space, at = where(reg[d] + off)
            value = reg[s] if op & 7 == 3 else imm & M
            space[at:at + size[op]] = (value & 256**size[op] - 1).to_bytes(size[op], "little")
        elif op == 0x05:
            pc += off
        elif op & 7 == 5:
            x = reg[d]
            pc += off * {1: x == y, 2: x > y, 3: x >= y, 4: bool(x & y), 5: x != y, 10: x < y, 11: x <= y}[op >> 4]
        elif op & 7 == 7:
            x = reg[d]
            reg[d] = {0: x + y, 1: x - y, 2: x * y, 4: x | y, 5: x & y, 6: x << (y & 63), 7: x >> (y & 63),
                      10: x ^ y, 11: y}[op >> 4] & M
        else:
            raise SystemExit(f"this interpreter does not know opcode {op:#x}")


def bits(flags):
    """0/1 flags as hex, first case first."""
    return f"{int(''.join('01'[f] for f in flags), 2):0{len(flags) // 4}x}"


def measure(crust_home):
    sys.path.insert(0, str(crust_home))
    from compiler.program_sbpf import compile_program
    from verify.program import prove_program
    rows = cases()
    lines = (HERE / "expected.txt").read_text().splitlines()
    source = (HERE / "core_withdraw.crust").read_text()
    build = compile_program(source, optimize=True)
    proof = prove_program(source, build, optimize=True)
    accepted = [line.startswith("ok") for line in lines]
    assert len(rows) == len(lines) == 4000
    out = {"cases": len(rows), "accepted": sum(accepted), "accepted_bits": bits(accepted),
           "crust_commit": CRUST_PIN, "crust_proof": proof["status"], "crust_rules_proved": len(proof["rules"]),
           "crust_cu_without_optimize": None, "programs": {}, "broken": {}}
    sample = next(r for r, ok in zip(rows, accepted) if ok and r[1] > 10**6 and r[0] > 1000)
    for name, elf in (("crust", build.elf), ("lean", (HERE / "lean_withdraw.so").read_bytes())):
        answers, units = execute(elf, rows, name == "crust")
        good = {u for u, ok in zip(units, accepted) if ok}
        path = trace(elf, sample)
        assert good == {len(path)}, "the trace and LiteSVM count different compute units"
        assert set(MATH[name]) <= set(path)
        out["programs"][name] = {
            "sha256": hashlib.sha256(elf).hexdigest(), "bytes": len(elf), "cu_accepted": len(path),
            "cu_refused_mean": round(statistics.mean(u for u, ok in zip(units, accepted) if not ok), 1),
            "wrong_answers": sum(a != b for a, b in zip(answers, lines)),
            "math": "".join("01"[pc in MATH[name]] for pc in path)}
    _, units = execute(compile_program(source).elf, rows, True)
    out["crust_cu_without_optimize"] = max(u for u, ok in zip(units, accepted) if ok)
    for name, (old, new) in BROKEN.items():
        assert source.count(old) == 1
        answers, _ = execute(compile_program(source.replace(old, new), optimize=True).elf, rows, True)
        wrong = [a != b for a, b in zip(answers, lines)]
        proof = prove_program(source.replace(old, new), optimize=True)
        out["broken"][name] = {"wrong_answers": sum(wrong), "wrong_bits": bits(wrong), "crust_proof": proof["status"]}
    return out


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--crust-home", type=Path, required=True)
    p.add_argument("--check", action="store_true")
    p.add_argument("--write", action="store_true")
    args = p.parse_args()
    head = subprocess.run(["git", "-C", str(args.crust_home), "rev-parse", "HEAD"], capture_output=True, text=True)
    if not head.stdout.startswith(CRUST_PIN):
        print(f"note: this Crust checkout is not at {CRUST_PIN}", file=sys.stderr)
    row = measure(args.crust_home.resolve())
    for name, r in row["programs"].items():
        print(f"{name:6} {r['cu_accepted']} CU, {r['math'].count('1')} of them math, {r['bytes']:,} bytes, "
              f"{r['wrong_answers']} wrong of {row['cases']:,}")
    print(f"Crust proof: {row['crust_proof']}, {row['crust_rules_proved']} rules")
    for name, r in row["broken"].items():
        print(f"broken on purpose, {name}: {r['wrong_answers']:,} wrong answers caught, Crust proof: {r['crust_proof']}")
    text, path = json.dumps(row, indent=1) + "\n", HERE / "results.json"
    if args.write:
        path.write_text(text)
    if args.check and path.read_text() != text:
        print("DIFFERENT from results.json")
        return 1
    if args.check:
        print("same as results.json")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
