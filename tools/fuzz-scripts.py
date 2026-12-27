#!/usr/bin/env python3
"""Compares this project with Bitcoin Core on random scripts and transactions.

    python3 tools/fuzz-scripts.py /path/to/bitcoin /path/to/its/build [--count N] [--seed N]

It starts from the vectors in lib/script/testdata, breaks them in many ways, adds scripts made at random, and
asks two programs about each case: `apps/verdict` and one that it builds from tools/fuzz/verdict.cpp with
Bitcoin Core's own libraries. Both must give the same error, not only agree on whether it's valid. The cases
where they differ stay in a file.
"""
import argparse
import random
import subprocess
import sys
import tempfile
from pathlib import Path

root = Path(__file__).resolve().parent.parent
parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
parser.add_argument("core", type=Path)
parser.add_argument("build", type=Path)
parser.add_argument("--count", type=int, default=200_000)
parser.add_argument("--seed", type=int, default=random.getrandbits(32))
parser.add_argument("--blood", default="blood")
args = parser.parse_args()
sys.path.insert(0, str(args.core.resolve() / "test/functional"))
from test_framework.messages import COutPoint, CTransaction, CTxIn, CTxInWitness, CTxOut, tx_from_hex  # noqa: E402

rng = random.Random(args.seed)
data = root / "lib/script/testdata"
P2SH, CLEANSTACK, WITNESS, TAPROOT, ALL = 1 << 0, 1 << 8, 1 << 11, 1 << 17, (1 << 21) - 1
INTERESTING = [0x00, 0x01, 0x02, 0x4B, 0x4C, 0x4D, 0x4E, 0x4F, 0x50, 0x51, 0x60, 0x7F, 0x80, 0x81, 0xC0, 0xFF]
NUMBERS = [b"", b"\x01", b"\x81", b"\x02", b"\x7f", b"\x80", b"\xff\x00", b"\x00\x80", b"\x01\x00", b"\xff\xff\xff\x7f", b"\xff\xff\xff\xff", b"\x00\x00\x00\x80\x00", b"\xff\xff\xff\xff\x7f", b"\x01\x02\x03\x04\x05\x06"]


def rows(name):
    return [line.split("\t") for line in (data / name).read_text().splitlines()]


def items(text):
    return [bytes.fromhex(x) for x in text.split(",")[:-1]]


def outputs(text):
    return [(int(x.split(":")[0]), bytes.fromhex(x.split(":")[1])) for x in text.split(",")[:-1]]


def credit(value, script_pubkey):
    """The transaction that Bitcoin Core's script_tests spends."""
    tx = CTransaction()
    tx.version = 1
    tx.vin = [CTxIn(COutPoint(0, 0xFFFFFFFF), b"\x00\x00", 0xFFFFFFFF)]
    tx.vout = [CTxOut(value, script_pubkey)]
    return tx


def spend(value, script_sig, script_pubkey, witness):
    tx = CTransaction()
    tx.version = 1
    tx.vin = [CTxIn(COutPoint(credit(value, script_pubkey).txid_int, 0), script_sig, 0xFFFFFFFF)]
    tx.vout = [CTxOut(value, b"")]
    tx.wit.vtxinwit = [CTxInWitness()]
    tx.wit.vtxinwit[0].scriptWitness.stack = witness
    return tx


def seeds():
    """Transactions with the input to check, the outputs that they spend and some flags."""
    out = []
    for witness, value, script_sig, script_pubkey, flags, _ in rows("script_tests.tsv"):
        spk = bytes.fromhex(script_pubkey)
        out.append((spend(int(value), bytes.fromhex(script_sig), spk, items(witness)).serialize().hex(), 0, [(int(value), spk)], int(flags)))
    for _, flags, spent, raw in rows("tx_tests.tsv"):
        spent = outputs(spent)
        out += [(raw, i, spent, int(flags)) for i in range(len(spent))]
    for _, _, _, i, script_sig, witness, spent, raw in rows("taproot_spends.tsv"):
        tx, i = tx_from_hex(raw), int(i)
        tx.vin[i].scriptSig = bytes.fromhex(script_sig)
        tx.wit.vtxinwit = [CTxInWitness() for _ in tx.vin]
        tx.wit.vtxinwit[i].scriptWitness.stack = items(witness)
        out.append((tx.serialize().hex(), i, outputs(spent), ALL if rng.random() < 0.5 else P2SH | WITNESS | TAPROOT))
    return out


def push(raw):
    if len(raw) < 0x4C and rng.random() < 0.95:
        return bytes([len(raw)]) + raw
    if len(raw) < 0x100 and rng.random() < 0.9:
        return b"\x4c" + bytes([len(raw)]) + raw
    return b"\x4d" + len(raw).to_bytes(2, "little") + raw


def random_script(tapscript):
    out = b""
    depth = 0
    for _ in range(rng.choice([3, 8, 20, 60])):
        kind = rng.random()
        if kind < 0.35:
            out += bytes([rng.choice([0x00, 0x4F, 0x51, 0x52, 0x53, 0x55, 0x60])])
        elif kind < 0.5:
            out += push(rng.choice(NUMBERS))
        elif kind < 0.53:
            out += push(rng.randbytes(rng.choice([1, 20, 32, 33, 64, 65, 75, 76, 520, 521])))
        elif kind < 0.6:
            out += bytes([rng.choice([0x63, 0x64])])
            depth += 1
        elif kind < 0.66 and depth:
            out += bytes([rng.choice([0x67, 0x68])])
        elif kind < 0.98:
            # Every operation that looks at the stack, numbers and hashes.
            out += bytes([rng.choice([*range(0x61, 0x63), *range(0x69, 0x7E), 0x82, 0x87, 0x88, *range(0x8B, 0x8D), *range(0x8F, 0x95), *range(0x9A, 0xBB)])])
        else:
            out += bytes([rng.randrange(256)])
    return out + b"\x68" * (depth if rng.random() < 0.7 else 0) + (b"\x51" if rng.random() < 0.5 else b"")


def broken(raw):
    """A byte string with a few changes."""
    raw = bytearray(raw)
    for _ in range(rng.choice([1, 1, 1, 2, 4])):
        at = rng.randrange(len(raw) + 1)
        kind = rng.randrange(6)
        if kind == 0 and at < len(raw):
            raw[at] ^= 1 << rng.randrange(8)
        elif kind == 1 and at < len(raw):
            raw[at] = rng.choice(INTERESTING)
        elif kind == 2:
            raw[at:at] = bytes([rng.randrange(0x4F, 0xBB)])
        elif kind == 3:
            del raw[at:at + rng.choice([1, 1, 2, 8])]
        elif kind == 4:
            raw[at:at] = push(rng.choice(NUMBERS))
        else:
            part = raw[at:at + rng.choice([1, 2, 33, 70])]
            raw[at:at] = part
    return bytes(raw)


def legal(flags):
    """Bitcoin Core only allows some combinations."""
    if flags & CLEANSTACK:
        flags |= WITNESS
    if flags & WITNESS:
        flags |= P2SH
    return flags


def line(tx, i, spent, flags):
    return "\t".join([tx, str(i), str(legal(flags)), "".join(f"{v}:{s.hex()}," for v, s in spent)])


def broken_spend(seed):
    raw, i, spent, flags = seed
    tx, spent = tx_from_hex(raw), list(spent)
    while len(tx.wit.vtxinwit) < len(tx.vin):
        tx.wit.vtxinwit.append(CTxInWitness())
    stack = tx.wit.vtxinwit[i].scriptWitness.stack
    for _ in range(rng.choice([1, 1, 2, 3])):
        kind = rng.randrange(13)
        if kind == 0:
            spent[i] = (spent[i][0], broken(spent[i][1]))
        elif kind == 1:
            tx.vin[i].scriptSig = broken(tx.vin[i].scriptSig)
        elif kind in (2, 3, 4) and stack:
            k = rng.randrange(len(stack))
            stack[k] = broken(stack[k])
        elif kind == 5 and stack:
            del stack[rng.randrange(len(stack))]
        elif kind == 6:
            stack.insert(rng.randrange(len(stack) + 1), rng.choice([*NUMBERS, b"\x50", b"\x50\x01"]))
        elif kind == 7:
            flags = rng.getrandbits(21)
        elif kind == 8:
            flags ^= 1 << rng.randrange(21)
        elif kind == 9:
            tx.nLockTime = rng.choice([0, 1, 499_999_999, 500_000_000, 0xFFFFFFFF])
            tx.vin[i].nSequence = rng.choice([0, 1, 0xFFFFFFFE, 0xFFFFFFFF, 1 << 22, 1 << 31])
        elif kind == 10:
            tx.version = rng.choice([0, 1, 2, 3, 0xFFFFFFFF])
        elif kind == 11:
            spent[i] = (rng.choice([0, 1, spent[i][0] + 1]), spent[i][1])
        elif tx.vout:
            tx.vout[rng.randrange(len(tx.vout))].nValue ^= 1
    return line(tx.serialize_with_witness().hex(), i, spent, flags)


def new_spend():
    """A script made at random, on its own or inside a P2SH, P2WSH or both."""
    import hashlib

    script, stack = random_script(False), [rng.choice(NUMBERS) for _ in range(rng.randrange(5))]
    sig, witness, spk = b"".join(map(push, stack)), [], script
    kind = rng.randrange(4)
    if kind >= 2:
        witness, sig = [*stack, script], b""
        spk = b"\x00\x20" + hashlib.sha256(script).digest()
        script = spk
    if kind % 2:
        sig += push(script)
        spk = b"\xa9\x14" + hashlib.new("ripemd160", hashlib.sha256(script).digest()).digest() + b"\x87"
    flags = rng.choice([ALL, rng.getrandbits(21), P2SH | WITNESS | TAPROOT])
    tx = spend(1000, sig, spk, witness)
    tx.version = rng.choice([1, 2])
    tx.nLockTime = rng.choice([0, 5, 500_000_005])
    tx.vin[0].nSequence = rng.choice([0, 5, (1 << 22) | 5, 0xFFFFFFFF])
    return line(tx.serialize_with_witness().hex(), 0, [(1000, spk)], flags)


def broken_tx(seed):
    raw = bytearray.fromhex(seed[0])
    for _ in range(rng.choice([0, 1, 1, 2, 3])):
        at = rng.randrange(min(len(raw), 60) if rng.random() < 0.5 else len(raw))
        kind = rng.randrange(4)
        if kind == 0:
            raw[at] = rng.choice(INTERESTING + [0xFD, 0xFE])
        elif kind == 1:
            raw[at] ^= 1 << rng.randrange(8)
        elif kind == 2:
            del raw[at:at + rng.choice([1, 4, 41])]
        else:
            raw[at:at] = raw[at:at + rng.choice([1, 9, 41])]
        if not raw:
            break
    return raw.hex() or "00"


def run(program, path):
    done = subprocess.run([program, str(path)], capture_output=True, text=True)
    if done.returncode:
        sys.exit(f"{program} stopped: {done.stderr[-2000:]}")
    return done.stdout.splitlines()


work = Path(tempfile.mkdtemp(prefix="fuzz-"))
src, libs = args.core / "src", args.build / "lib"
subprocess.run(["g++", "-std=c++20", "-O1", f"-I{src}", f"-I{args.build / 'src'}", f"-I{src / 'univalue/include'}", str(root / "tools/fuzz/verdict.cpp"),
    "-o", str(work / "core"), f"-L{libs}", *[f"-lbitcoin_{x}" for x in ("common", "consensus", "util", "crypto", "clientversion")],
    str(args.build / "src/secp256k1/lib/libsecp256k1.a")], check=True)
subprocess.run([args.blood, "build", "verdict.main", "--release", "-o", str(work / "ours")], check=True, cwd=root, stdout=subprocess.DEVNULL)

known = seeds()
small = [s for s in known if len(s[0]) < 20_000]
print(f"seed {args.seed}, {len(known)} known spends, files in {work}", flush=True)
done = different = 0
results = {}
while done < args.count:
    cases = []
    for _ in range(min(20_000, args.count - done)):
        kind = rng.random()
        cases.append(broken_spend(rng.choice(small)) if kind < 0.6 else new_spend() if kind < 0.85 else broken_tx(rng.choice(small)))
    path = work / "cases.tsv"
    path.write_text("\n".join(cases) + "\n")
    core, ours = run(work / "core", path), run(work / "ours", path)
    if not len(core) == len(ours) == len(cases):
        sys.exit(f"{len(cases)} cases, but {len(core)} and {len(ours)} answers")
    with (work / "different.tsv").open("a") as out:
        for case, a, b in zip(cases, core, ours):
            kind = a.rsplit(" ", 1)[0] if "\t" in case else "transaction " + a.split(" ")[-1]
            results[kind] = results.get(kind, 0) + 1
            if a != b:
                different += 1
                out.write(f"{a}\t{b}\t{case}\n")
    done += len(cases)
    print(f"{done} cases, {different} different", flush=True)
for kind, count in sorted(results.items(), key=lambda x: -x[1]):
    print(f"{count:8} {kind}")
sys.exit(1 if different else 0)
