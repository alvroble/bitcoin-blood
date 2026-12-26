#!/usr/bin/env python3
"""Builds lib/chain/testdata from a Bitcoin Core checkout.

    python3 tools/gen-chain-vectors.py /path/to/bitcoin

Each file is the script of one of Bitcoin Core's functional tests: the blocks it sends to a node, in
order, and what it expects of the node after each step. The tests build and sign every block in
Python. Here they talk to `Node`, which writes everything down instead of checking it.

A row is one step:

    P name height           use this activation height
    B time block            send a block when the clock says `time`
    T hash                  the best chain now ends in this block
    N hash reason           it doesn't, and if there is a reason, one of the last blocks gave it
    I hash                  mark this block as invalid
    C txid index height     this output is unspent and comes from a block at this height

Blocks are in hex. `(ab*20)` stands for 20 bytes of 0xab.
"""
import random
import re
import sys
import time
from decimal import Decimal
from pathlib import Path

core = Path(sys.argv[1]).resolve()
out = Path(__file__).resolve().parent.parent / "lib/chain/testdata"
out.mkdir(exist_ok=True)
sys.path.insert(0, str(core / "test/functional"))
import feature_block  # noqa: E402
import feature_csv_activation  # noqa: E402
from test_framework.authproxy import JSONRPCException  # noqa: E402
from test_framework.blocktools import create_block, create_coinbase  # noqa: E402
from test_framework.key import ECKey  # noqa: E402
from test_framework.messages import COIN, tx_from_hex  # noqa: E402

GENESIS = "0f9188f13cb7b2c71f2a335e3a4fc328bf5beb436012afca590b1a11466e2206"
GENESIS_TIME = 1296688602
NOW = 1_780_000_000
time.time = lambda: NOW


def pack(raw):
    text, at = "", 0
    for run in re.finditer(rb"(.)\1{15,}", raw, re.DOTALL):
        text += f"{raw[at:run.start()].hex()}({run[1].hex()}*{len(run[0])})"
        at = run.end()
    return text + raw[at:].hex()


class Tip(str):
    """The best block's hash. Comparing it with another is one of the test's checks."""

    def __new__(cls, node, value):
        tip = super().__new__(cls, value)
        tip.node = node
        return tip

    def __ne__(self, other):
        self.node.row("T", other)
        self.node.tip = other
        return False

    __hash__ = str.__hash__


class Confirmations:
    def __init__(self, node, txid, n):
        self.step = node, txid, n

    def __ne__(self, count):
        node, txid, n = self.step
        node.row("C", txid, n, node.height(node.tip) - count + 1)
        return False


class Pool(list):
    """A mempool that has whatever the test looks for."""

    def __contains__(self, txid):
        return True


class Node:
    def __init__(self):
        self.rows = []
        self.now = NOW
        self.tip = GENESIS
        self.blocks = {}
        self.mempool = []
        self.pools = [[], [], Pool([1, 2])]
        self.csv_height = None

    def row(self, *fields):
        self.rows.append("\t".join(str(f) for f in fields))

    def height(self, block_hash):
        height = 0
        while block_hash != GENESIS:
            block_hash = "%064x" % self.blocks[block_hash].hashPrevBlock
            height += 1
        return height

    def median_time(self):
        times, at = [], self.tip
        while at != GENESIS and len(times) < 11:
            times.append(self.blocks[at].nTime)
            at = "%064x" % self.blocks[at].hashPrevBlock
        if len(times) < 11:
            times.append(GENESIS_TIME)
        return sorted(times)[len(times) // 2]

    def send(self, block):
        self.row("B", self.now, pack(block.serialize()))
        self.blocks[block.hash_hex] = block

    def mine(self, script, txs):
        height = self.height(self.tip) + 1
        coinbase = create_coinbase(height)
        coinbase.vout[0].scriptPubKey = script
        block_time = max(self.median_time() + 1, self.now)
        block = create_block(int(self.tip, 16), coinbase, ntime=block_time, txlist=txs)
        block.solve()
        return block

    # What the tests call over RPC.

    def setmocktime(self, now):
        self.now = now or NOW

    def getbestblockhash(self):
        return Tip(self, self.tip)

    def invalidateblock(self, block_hash):
        self.row("I", str(block_hash))
        self.tip = "%064x" % self.blocks[str(block_hash)].hashPrevBlock

    def gettxout(self, txid, n):
        return {"confirmations": Confirmations(self, txid, n)}

    def getrawmempool(self, verbose=False):
        return {} if verbose else self.pools.pop(0)

    def getdeploymentinfo(self):
        return {"deployments": {"csv": {"active": self.height(self.tip) + 1 >= self.csv_height}}}

    def getblockchaininfo(self):
        return {"blocks": self.height(self.tip)}

    def scantxoutset(self, action, scanobjects):
        wanted = bytes.fromhex(re.match(r"raw\((\w+)\)", scanobjects[0])[1])
        found, spent, at = [], set(), self.tip
        while at != GENESIS:
            height = self.height(at)
            for i, tx in enumerate(self.blocks[at].vtx):
                spent.update((v.prevout.hash, v.prevout.n) for v in tx.vin)
                for n, o in enumerate(tx.vout):
                    if o.scriptPubKey == wanted:
                        found.append((tx.txid_int, n, {
                            "txid": tx.txid_hex, "vout": n, "amount": Decimal(o.nValue) / COIN, "height": height,
                            "coinbase": i == 0, "confirmations": self.height(self.tip) - height + 1,
                        }))
            at = "%064x" % self.blocks[at].hashPrevBlock
        unspents = [coin for txid, n, coin in found if (txid, n) not in spent]
        return {"success": True, "height": self.height(self.tip), "unspents": unspents}

    def sendrawtransaction(self, hexstring, **_):
        self.mempool.append(tx_from_hex(hexstring))
        return self.mempool[-1].txid_hex

    def generatetodescriptor(self, count, descriptor, **_):
        script = bytes.fromhex(re.match(r"raw\((\w+)\)", descriptor)[1])
        hashes = []
        for _ in range(count):
            block = self.mine(script, self.mempool)
            self.mempool = []
            self.send(block)
            self.tip = block.hash_hex
            self.row("T", self.tip)
            hashes.append(self.tip)
        return hashes

    def generate(self, count, **_):
        return self.generatetodescriptor(count, "raw(51)")

    def decoderawtransaction(self, hexstring):
        return describe(tx_from_hex(hexstring))

    def getblock(self, block_hash, _verbosity=1):
        return {"height": self.height(block_hash), "tx": [describe(tx) for tx in self.blocks[block_hash].vtx]}


def describe(tx):
    spent = [{"txid": "%064x" % v.prevout.hash, "vout": v.prevout.n} for v in tx.vin]
    created = [
        {"n": n, "value": Decimal(o.nValue) / COIN, "scriptPubKey": {"hex": o.scriptPubKey.hex()}}
        for n, o in enumerate(tx.vout)
    ]
    return {"txid": tx.txid_hex, "vin": spent, "vout": created}


def send_blocks(node, blocks, success=True, reject_reason=None, **_):
    for block in blocks:
        node.send(block)
    last = blocks[-1].hash_hex
    if success:
        node.tip = last
        node.row("T", last)
    else:
        node.row("N", last, reject_reason or "")


class Peer:
    def send_blocks_and_test(self, blocks, node, **how):
        send_blocks(node, blocks, **how)


def generateblock(node, output, transactions):
    """The two calls in `feature_block.py`: the first block is good and the second isn't."""
    txs = [tx_from_hex(raw) for raw in transactions]
    block = node.mine(bytes.fromhex(re.match(r"raw\((\w+)\)", output)[1]), txs)
    node.generated = getattr(node, "generated", 0) + 1
    if node.generated == 1:
        send_blocks(node, [block])
        return {"hash": block.hash_hex}
    reason = "bad-txns-inputs-missingorspent"
    send_blocks(node, [block], False, reason)
    problem = f"CheckTxInputs: inputs missing/spent in transaction {txs[0].txid_hex}"
    raise JSONRPCException({"code": -25, "message": f"TestBlockValidity failed: {reason}, {problem}"}, 500)


def new_key(self, compressed=True):
    self.set(random.randbytes(32), compressed)


def record(name, test_class, heights, **replaced):
    random.seed(name)
    node = Node()
    node.csv_height = heights.get("csv")
    for rule, height in heights.items():
        node.row("P", rule, height)
    test = object.__new__(test_class)
    test.nodes = [node]
    test.log = type("Log", (), {"info": lambda *_: None, "debug": lambda *_: None})()
    test.options = type("Options", (), {"skip_reorg": True, "v2transport": False})()
    test.generate = lambda generator, count, **_: generator.generate(count)
    test.generateblock = generateblock
    node.add_p2p_connection = lambda *_, **__: Peer()
    node.disconnect_p2ps = lambda: None
    for attribute, value in replaced.items():
        setattr(test, attribute, value)
    test.run_test()
    (out / f"{name}.tsv").write_text("\n".join(node.rows) + "\n")
    print(name, len(node.rows), "rows")


ECKey.generate = new_key
record(
    "feature_block", feature_block.FullBlockTest, {"bip34": 2},
    bootstrap_p2p=lambda **_: setattr(feature_block.FullBlockTest, "helper_peer", Peer()),
)
record("feature_csv_activation", feature_csv_activation.BIP68_112_113Test, {"csv": feature_csv_activation.CSV_ACTIVATION_HEIGHT})
