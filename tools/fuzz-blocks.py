#!/usr/bin/env python3
"""Gives the same random blocks to this project's node and to a Bitcoin Core node, and compares what they say.

    python3 tools/fuzz-blocks.py /path/to/bitcoin OUR_BITCOIND CORE_BITCOIND [--count N] [--seed N]

Most blocks are good and some break one or two rules. Some extend old blocks, so there are reorganizations,
and some extend bad ones. After each block both nodes must give the same answer and have the same tip, and
from time to time the same hash of all the unspent outputs. Our node restarts now and then, sometimes killed.
"""
import argparse
import base64
import copy
import hashlib
import http.client
import json
import random
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
parser.add_argument("core", type=Path)
parser.add_argument("ours")
parser.add_argument("theirs")
parser.add_argument("--count", type=int, default=5000)
parser.add_argument("--seed", type=int, default=random.getrandbits(32))
parser.add_argument("--prune", action="store_true", help="make our node delete old blocks")
args = parser.parse_args()
sys.path.insert(0, str(args.core.resolve() / "test/functional"))
from test_framework.blocktools import add_witness_commitment, create_block, script_BIP34_coinbase_height  # noqa: E402
from test_framework.messages import COIN, COutPoint, CTransaction, CTxIn, CTxInWitness, CTxOut  # noqa: E402
from test_framework.script import CScript, OP_1NEGATE, OP_CHECKLOCKTIMEVERIFY, OP_CHECKMULTISIG, OP_CHECKSEQUENCEVERIFY, OP_CHECKSIG, OP_DROP, OP_RETURN, OP_TRUE  # noqa: E402

rng = random.Random(args.seed)
NOW = 1_700_000_000
SCRIPT_FAILED = "block-script-verify-flag-failed"


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Node:
    def __init__(self, program, folder, options):
        self.program, self.folder, self.options, self.port, self.link = program, folder, options, free_port(), None
        folder.mkdir()
        self.start()

    def start(self):
        self.log = (self.folder / "output.txt").open("a")
        self.process = subprocess.Popen(
            [self.program, "-regtest", f"-datadir={self.folder}", f"-rpcport={self.port}", "-listen=0", "-connect=0",
             f"-mocktime={NOW}", *self.options], stdout=self.log, stderr=self.log)
        for _ in range(600):
            try:
                return self("getblockcount")
            except (OSError, RuntimeError, ValueError):
                assert self.process.poll() is None, f"{self.program} stopped"
                self.link = None
                time.sleep(0.05)
        raise AssertionError(f"{self.program} doesn't answer")

    def __call__(self, method, *params):
        if self.link is None:
            login = (self.folder / "regtest/.cookie").read_text()
            self.head = {"Authorization": "Basic " + base64.b64encode(login.encode()).decode()}
            self.link = http.client.HTTPConnection("127.0.0.1", self.port, timeout=120)
        self.link.request("POST", "/", json.dumps({"id": 0, "method": method, "params": params}), self.head)
        answer = json.loads(self.link.getresponse().read())
        if answer["error"]:
            raise RuntimeError(f"{method}: {answer['error']}")
        return answer["result"]

    def stop(self, how=signal.SIGTERM):
        self.link = None
        self.process.send_signal(how)
        code = self.process.wait(120)
        assert how == signal.SIGKILL or code == 0, f"{self.program} ended with {code}"


def sha256(raw):
    return hashlib.sha256(raw).digest()


def hash160(raw):
    return hashlib.new("ripemd160", sha256(raw)).digest()


class Known:
    """A block that the nodes have, and what can be spent after it."""

    def __init__(self, hash, height, times, coins):
        self.hash, self.height, self.times, self.coins = hash, height, times, coins

    def median(self):
        last = sorted(self.times[-11:])
        return last[len(last) // 2]


def new_output(value):
    """An output that anyone can spend, with what it takes: the script, how it goes in and the lock times."""
    kind = rng.randrange(6)
    script, sequence, lock = CScript([OP_TRUE]), 0xFFFFFFFE, 0
    if kind == 4:
        sequence = rng.choice([1, 2, 5, (1 << 22) | 1])
        script = CScript([sequence, OP_CHECKSEQUENCEVERIFY, OP_DROP, OP_TRUE])
    elif kind == 5:
        lock = rng.choice([1, 100, 150, 1_296_688_700])
        script = CScript([lock, OP_CHECKLOCKTIMEVERIFY, OP_DROP, OP_TRUE])
    wrap = rng.choice(["bare", "p2sh", "p2wsh", "both"])
    outer = bytes(script)
    if wrap in ("p2wsh", "both"):
        outer = b"\x00\x20" + sha256(script)
    if wrap in ("p2sh", "both"):
        outer = b"\xa9\x14" + hash160(outer) + b"\x87"
    return CTxOut(value, outer), (wrap, bytes(script), sequence, lock)


def spend(coins, fee=None):
    """A transaction that spends some (outpoint, coin) pairs."""
    tx = CTransaction()
    tx.version = 2
    total = 0
    for (txid, n), (value, (wrap, script, sequence, lock), _, _) in coins:
        total += value
        script_sig = b""
        if wrap == "p2sh":
            script_sig = bytes(CScript([script]))
        elif wrap == "both":
            script_sig = bytes(CScript([b"\x00\x20" + sha256(script)]))
        tx.vin.append(CTxIn(COutPoint(txid, n), script_sig, sequence))
        tx.wit.vtxinwit.append(CTxInWitness())
        if wrap in ("p2wsh", "both"):
            tx.wit.vtxinwit[-1].scriptWitness.stack = [script]
        tx.nLockTime = max(tx.nLockTime, lock)
    fee = rng.randrange(0, 1000) if fee is None else fee
    left, hows = max(total - fee, 0), []
    for k in range(rng.choice([1, 1, 2, 3, 8])):
        value = left if k == 0 else rng.randrange(tx.vout[0].nValue + 1)
        if k:
            tx.vout[0].nValue -= value
        out, how = new_output(value)
        tx.vout.append(out)
        hows.append(how)
    return tx, hows


# What can go wrong with a transaction. Some of these may still be fine.
def break_tx(tx, coins):
    kind = rng.randrange(12)
    if kind == 0:
        tx.vout[0].nValue += rng.choice([1, 1001, COIN])
    elif kind == 1:
        tx.vin[0].prevout.n += 1
    elif kind == 2:
        tx.vin.append(copy.deepcopy(tx.vin[0]))
        tx.wit.vtxinwit.append(copy.deepcopy(tx.wit.vtxinwit[0]))
    elif kind == 3:
        tx.nLockTime = rng.choice([1, 500, NOW, 0xFFFFFFFF])
        tx.vin[0].nSequence = rng.choice([0, 0xFFFFFFFE, 0xFFFFFFFF])
    elif kind == 4:
        tx.vin[0].nSequence = rng.choice([0, 1, 10, 1000, (1 << 22) | 1, (1 << 22) | 1000, 1 << 31])
    elif kind == 5:
        tx.version = rng.choice([0, 1, 2, 3])
    elif kind == 6:
        tx.vin[0].scriptSig = rng.choice([b"", b"\x51", b"\x00", b"\x61", b"\x6a"])
    elif kind == 7:
        tx.wit.vtxinwit[0].scriptWitness.stack = rng.choice([[], [b""], [b"\x51"], [b"\x01", b"\x51"], [b"\x00"]])
    elif kind == 8:
        tx.vout = []
    elif kind == 9:
        tx.vout[0].nValue = rng.choice([-1, 21_000_000 * COIN + 1, 21_000_000 * COIN])
    elif kind == 10:
        tx.vin[0].prevout = COutPoint(0, 0xFFFFFFFF)
    else:
        tx.vout.append(CTxOut(0, rng.choice([b"\x6a", b"\xac" * 5000, b"\xae" * 1001, b"\x51" * 10_001])))


def break_block(block, parent):
    kind = rng.randrange(17)
    coinbase = block.vtx[0]
    if kind == 0:
        coinbase.vout[0].nValue += rng.choice([1, COIN])
    elif kind == 1:
        coinbase.vin[0].scriptSig = rng.choice([b"\x51", script_BIP34_coinbase_height(parent.height + 2), b"\x51" * 101, b""])
    elif kind == 2:
        block.nTime = rng.choice([parent.median(), parent.median() + 1, NOW + 7200, NOW + 7201])
    elif kind == 3:
        block.nBits = rng.choice([0x1D00FFFF, 0x207FFFFE, 0])
    elif kind == 4:
        block.nVersion = rng.choice([0, 1, 2, 3, 4, 0x7FFFFFFF, -1])
    elif kind == 5 and len(block.vtx) > 1:
        block.vtx.append(copy.deepcopy(block.vtx[-1]))
    elif kind == 6:
        block.vtx.append(copy.deepcopy(coinbase))
    elif kind == 7:
        block.vtx = block.vtx[1:]
    elif kind == 8:
        rng.shuffle(block.vtx)
    elif kind == 9 and len(block.vtx) > 2:
        block.vtx[1:] = block.vtx[:0:-1]
    elif kind == 10:
        return "root"
    elif kind == 11:
        return "commitment"
    elif kind == 12:
        return "witness"
    elif kind == 13:
        return "work"
    elif kind == 14:
        coinbase.vout.append(CTxOut(0, b"\xac" * rng.choice([19_990, 20_000, 20_001])))
    elif kind == 15:
        coinbase.vout.append(CTxOut(0, b"\x6a" * rng.choice([990_000, 999_500, 1_000_000])))
    else:
        coinbase.wit.vtxinwit = [CTxInWitness()]
        coinbase.wit.vtxinwit[0].scriptWitness.stack = rng.choice([[b"\x00" * 31], [b"\x01" * 32], [b"\x00" * 32] * 2])
        return "nonce"
    return None


def make(parent):
    """A block after `parent`, and what is known after it."""
    height = parent.height + 1
    coins, txs, fees = dict(parent.coins), [], 0
    mature = [c for c in coins.items() if not c[1][3] or height - c[1][2] >= 100]
    for _ in range(rng.choice([0, 0, 1, 2, 5, 12])):
        pool = mature if rng.random() < 0.98 else list(coins.items())
        if not pool:
            break
        chosen = rng.sample(pool, min(len(pool), rng.choice([1, 1, 2, 4])))
        tx, hows = spend(chosen)
        if rng.random() < 0.04:
            break_tx(tx, chosen)
        # Half of the times, a coin that's spent can be spent again.
        for coin in chosen:
            if rng.random() < 0.995:
                coins.pop(coin[0], None)
                mature = [c for c in mature if c[0] != coin[0]]
        fees += max(0, sum(c[1][0] for c in chosen) - sum(o.nValue for o in tx.vout))
        txs.append(tx)
        for n, how in enumerate(hows[:len(tx.vout)]):
            coins[(tx.txid_int, n)] = (tx.vout[n].nValue, how, height, False)
            mature.append(((tx.txid_int, n), coins[(tx.txid_int, n)]))
    coinbase = CTransaction()
    coinbase.vin = [CTxIn(COutPoint(0, 0xFFFFFFFF), CScript(bytes(script_BIP34_coinbase_height(height)) + bytes(CScript([rng.randbytes(4)]))), 0xFFFFFFFF)]
    out, how = new_output((50 * COIN >> height // 150) + rng.choice([0, fees]))
    coinbase.vout = [out]
    last = parent.times[-1] if parent.times[-1] < NOW else parent.median()
    block_time = max(parent.median() + 1, last + rng.choice([-300, 0, 1, 600, 600]))
    block = create_block(int(parent.hash, 16), coinbase, ntime=block_time)
    block.vtx += txs
    trouble = None
    if rng.random() < 0.15:
        trouble = break_block(block, parent)
    if block.vtx and trouble != "commitment" and (trouble or any(not t.wit.is_null() for t in block.vtx) or rng.random() < 0.3):
        nonce = block.vtx[0].wit
        add_witness_commitment(block)
        if trouble == "nonce":
            block.vtx[0].wit = nonce
        if trouble == "witness":
            tx = rng.choice(block.vtx)
            tx.wit.vtxinwit = [CTxInWitness() for _ in tx.vin]
            tx.wit.vtxinwit[0].scriptWitness.stack = [rng.randbytes(32)]
    if block.vtx:
        block.hashMerkleRoot = block.calc_merkle_root()
    if trouble == "root":
        block.hashMerkleRoot ^= 1
    if trouble == "work":
        while int(block.hash_hex, 16) <= 0x7FFFFF << 232:
            block.nNonce += 1
    elif block.nBits == 0x207FFFFF:
        block.solve()
    coins[(block.vtx[0].txid_int if block.vtx else 0, 0)] = (out.nValue, how, height, True)
    # Few enough to copy for each block.
    while len(coins) > 400:
        coins.pop(next(iter(coins)))
    return block, Known(block.hash_hex, height, parent.times[-11:] + [block.nTime], coins)


work = Path(tempfile.mkdtemp(prefix="fuzz-blocks-"))
theirs = Node(args.theirs, work / "core", ["-dnsseed=0", "-fixedseeds=0", "-discover=0"])
ours = Node(args.ours, work / "ours", ["-prune=1", "-fastprune"] if args.prune else [])
print(f"seed {args.seed}, files in {work}", flush=True)
start = theirs("getblockheader", theirs("getblockhash", 0))
known, bad, answers = [Known(start["hash"], 0, [start["time"]], {})], [], {}
best = known[0]
reorgs, raw = 0, ""
# What our node may lose if it doesn't stop well, in order.
unsaved = []
try:
    for count in range(1, args.count + 1):
        kind = rng.random()
        parent = best
        if kind < 0.08:
            parent = rng.choice(known[-6:])
        elif kind < 0.09 and bad:
            parent = rng.choice(bad[-10:])
        elif kind < 0.7 and known[-1] is not best and known[-1].height > best.height - 8:
            # A branch only wins if it goes on.
            parent = known[-1]
        block, new = make(parent)
        raw = block.serialize().hex()
        if rng.random() < 0.01:
            raw = raw[:rng.randrange(len(raw) // 2) * 2] + rng.choice(["", "00"])
        said = []
        for node in (theirs, ours):
            try:
                said.append(node("submitblock", raw))
                # If several scripts fail, Bitcoin Core gives the error that some thread found first.
                if said[-1] and said[-1].startswith(SCRIPT_FAILED):
                    said[-1] = SCRIPT_FAILED
            except RuntimeError as e:
                said.append(str(e))
        unsaved.append(raw)
        tips = [node("getbestblockhash") for node in (theirs, ours)]
        assert said[0] == said[1] and tips[0] == tips[1], f"block {count}: Core says {said[0]} and has {tips[0]}, ours {said[1]} and {tips[1]}"
        answers[said[0]] = answers.get(said[0], 0) + 1
        if said[0] in (None, "inconclusive"):
            known.append(new)
        else:
            bad.append(new)
        if tips[0] != best.hash:
            if tips[0] != new.hash or new.height != best.height + 1 or parent is not best:
                reorgs += 1
            best = next(k for k in reversed(known + bad) if k.hash == tips[0])
        if count % 200 == 0:
            infos = [node("gettxoutsetinfo", "hash_serialized_3") for node in (theirs, ours)]
            for field in ("height", "txouts", "hash_serialized_3", "total_amount"):
                assert infos[0][field] == infos[1][field], f"{field}: {infos[0][field]} and {infos[1][field]}"
        if args.prune and count % 500 == 0 and best.height > 300:
            ours("pruneblockchain", best.height)
        if count % 700 == 0:
            how = rng.choice([signal.SIGTERM, signal.SIGKILL])
            ours.stop(how)
            ours.start()
            if how == signal.SIGTERM:
                unsaved = []
            for old in unsaved:
                try:
                    ours("submitblock", old)
                except RuntimeError:
                    pass
            assert ours("getbestblockhash") == best.hash, "it doesn't get back to the tip"
        if count % 1000 == 0:
            print(f"{count} blocks, height {best.height}, {reorgs} reorganizations", flush=True)
except BaseException:
    print(f"it stopped at block {count}; its bytes are in {work / 'last-block.txt'}")
    (work / "last-block.txt").write_text(raw)
    raise
finally:
    for node in (theirs, ours):
        node.process.kill()
for why, count in sorted(answers.items(), key=lambda x: -x[1]):
    print(f"{count:8} {why or 'accepted'}")
shutil.rmtree(work)
