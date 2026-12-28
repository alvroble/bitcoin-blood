#!/usr/bin/env python3
"""Measures how long nodes take to validate the same blocks, from the same file and with the same options.

    chainbench make chain.bin 200 45
    tools/compare-speed.py chain.bin /path/to/bitcoin-cli ./bitcoind /path/to/bitcoin-32.2/bin/bitcoind

`chainbench` is `apps/bench`. Each node starts from an empty folder with the blocks in it and `-reindex`, and
the time goes from its start to when it has the last block. Every script is checked. Compare only builds with
their usual optimizations.
"""
import argparse
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

MAGIC = bytes.fromhex("fabfb5da")
GENESIS = bytes.fromhex(
    "0100000000000000000000000000000000000000000000000000000000000000000000003ba3edfd7a7b12b27ac72c3e67768f61"
    "7fc81bc3888a51323a9fb8aa4b1e5e4adae5494dffff7f2002000000010100000001000000000000000000000000000000000000"
    "0000000000000000000000000000ffffffff4d04ffff001d0104455468652054696d65732030332f4a616e2f323030392043"
    "68616e63656c6c6f72206f6e206272696e6b206f66207365636f6e64206261696c6f757420666f722062616e6b73ffffffff01"
    "00f2052a01000000434104678afdb0fe5548271967f1a67130b7105cd6a828e03909a67962e0ea1f61deb649f6bc3f4cef38c4"
    "f35504e51ec112de5c384df7ba0b8d578a4c702b6bf11d5fac00000000"
)

parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
parser.add_argument("chain", type=Path)
parser.add_argument("cli")
parser.add_argument("nodes", nargs="+")
parser.add_argument("--dbcache", default="450")
parser.add_argument("--par", default="0")
parser.add_argument("--port", default="19555")
args = parser.parse_args()


def measure(node, folder, height):
    options = ["-regtest", f"-datadir={folder}", f"-rpcport={args.port}"]
    start = time.monotonic()
    with open(folder / "out", "w") as out:
        process = subprocess.Popen(
            [node, *options, "-reindex", "-assumevalid=0", f"-dbcache={args.dbcache}", f"-par={args.par}",
             "-listen=0", "-connect=0", "-server=1", "-persistmempool=0"],
            stdout=out, stderr=subprocess.STDOUT,
        )
    try:
        while True:
            time.sleep(0.1)
            if process.poll() is not None:
                sys.exit(f"{node} stopped: {(folder / 'out').read_text()[-500:]}")
            answer = subprocess.run([args.cli, *options, "getblockcount"], capture_output=True, text=True)
            if answer.returncode == 0 and int(answer.stdout) >= height:
                break
        elapsed = time.monotonic() - start
        tip = subprocess.run([args.cli, *options, "getbestblockhash"], capture_output=True, text=True).stdout.strip()
    finally:
        process.terminate()
        process.wait()
    return elapsed, tip


with tempfile.TemporaryDirectory(prefix="compare-speed-") as root:
    raw = args.chain.read_bytes()
    blocks = Path(root) / "blocks.dat"
    at = height = 0
    with open(blocks, "wb") as out:
        out.write(MAGIC + len(GENESIS).to_bytes(4, "little") + GENESIS)
        while at < len(raw):
            end = at + 4 + int.from_bytes(raw[at:at + 4], "little")
            out.write(MAGIC + raw[at:end])
            at = end
            height += 1
    del raw
    tips = set()
    for i, node in enumerate(args.nodes):
        folder = Path(root) / str(i)
        (folder / "regtest/blocks").mkdir(parents=True)
        shutil.copy(blocks, folder / "regtest/blocks/blk00000.dat")
        subprocess.run(["sync"])
        elapsed, tip = measure(node, folder, height)
        tips.add(tip)
        print(f"{elapsed:7.1f} s  {height} blocks  {node}", flush=True)
        shutil.rmtree(folder)
    if len(tips) != 1:
        sys.exit("they don't end at the same block")
