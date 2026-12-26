#!/usr/bin/env python3
"""Builds lib/bitcoin/testdata from a Bitcoin Core checkout.

    python3 tools/gen-vectors.py /path/to/bitcoin

The expected ids and weights come from Bitcoin Core's own Python test framework, so the tests
compare this port with code that shares nothing with it.
"""
import json
import shutil
import sys
from io import BytesIO
from pathlib import Path

core = Path(sys.argv[1]).resolve()
out = Path(__file__).resolve().parent.parent / "lib/bitcoin/testdata"
sys.path.insert(0, str(core / "test/functional"))
from test_framework.messages import CBlock, CTransaction  # noqa: E402

data = core / "src/test/data"


def load(name):
    return json.loads((data / name).read_text())


def tx_row(source, raw, check):
    tx = CTransaction()
    stream = BytesIO(bytes.fromhex(raw))
    tx.deserialize(stream)
    assert not stream.read(), source
    return "\t".join([source, check, tx.txid_hex, tx.wtxid_hex, str(tx.get_weight()), raw])


rows = []
for name in ("tx_valid.json", "tx_invalid.json"):
    for case in load(name):
        if len(case) == 3:
            rows.append(tx_row(name, case[1], "bad" if case[2] == "BADTX" else "ok"))
for case in load("sighash.json"):
    if len(case) > 1:
        rows.append(tx_row("sighash.json", case[0], "any"))
(out / "txs.tsv").write_text("\n".join(rows) + "\n")


def block_row(network, height, block_hash, raw):
    block = CBlock()
    stream = BytesIO(bytes.fromhex(raw))
    block.deserialize(stream)
    assert not stream.read()
    assert block.hash_hex == block_hash
    root = "%064x" % block.calc_merkle_root()
    witness_root = "%064x" % block.calc_witness_merkle_root()
    return "\t".join([network, str(height), block_hash, root, witness_root, str(block.get_weight()), raw])


rows = []
for case in load("blockfilters.json")[1:]:
    rows.append(block_row("testnet3", case[0], case[1], case[2]))
stats = json.loads((core / "test/functional/data/rpc_getblockstats.json").read_text())
for height, raw in enumerate(stats["blocks"]):
    block = CBlock()
    block.deserialize(BytesIO(bytes.fromhex(raw)))
    rows.append(block_row("regtest", height, block.hash_hex, raw))
(out / "blocks.tsv").write_text("\n".join(rows) + "\n")

shutil.copy(core / "src/bench/data/block413567.raw", out / "block413567.raw")
