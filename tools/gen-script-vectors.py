#!/usr/bin/env python3
"""Builds lib/script/testdata from a Bitcoin Core checkout.

    python3 tools/gen-script-vectors.py /path/to/bitcoin

Most rows are Bitcoin Core's JSON vectors with their script text turned into bytes. The Taproot
spends come from its functional test `feature_taproot.py`, which signs them in Python and says which
error each broken one must give. Here they run without a node.
"""
import json
import random
import sys
from pathlib import Path

core = Path(sys.argv[1]).resolve()
out = Path(__file__).resolve().parent.parent / "lib/script/testdata"
out.mkdir(exist_ok=True)
sys.path.insert(0, str(core / "test/functional"))
import feature_signet  # noqa: E402
import feature_taproot  # noqa: E402
from test_framework.key import compute_xonly_pubkey  # noqa: E402
from test_framework.messages import COutPoint, CTransaction, CTxIn, CTxInWitness, CTxOut, tx_from_hex  # noqa: E402
from test_framework.script import CScript, CScriptNum, OPCODE_NAMES, taproot_construct  # noqa: E402

data = core / "src/test/data"

# In the order of their bits. See lib/script/flags.blood.
FLAGS = """P2SH STRICTENC DERSIG LOW_S NULLDUMMY SIGPUSHONLY MINIMALDATA DISCOURAGE_UPGRADABLE_NOPS
CLEANSTACK CHECKLOCKTIMEVERIFY CHECKSEQUENCEVERIFY WITNESS DISCOURAGE_UPGRADABLE_WITNESS_PROGRAM MINIMALIF
NULLFAIL WITNESS_PUBKEYTYPE CONST_SCRIPTCODE TAPROOT DISCOURAGE_UPGRADABLE_TAPROOT_VERSION
DISCOURAGE_OP_SUCCESS DISCOURAGE_UPGRADABLE_PUBKEYTYPE""".split()

OPCODES = {}
for code, name in OPCODE_NAMES.items():
    # Bitcoin Core's ParseScript has no names for the opcodes that only push a number.
    if int(code) >= 0x61 or int(code) == 0x50:
        OPCODES[name] = OPCODES[name.removeprefix("OP_")] = int(code)
OPCODES["OP_NOP2"] = OPCODES["NOP2"] = 0xB1
OPCODES["OP_NOP3"] = OPCODES["NOP3"] = 0xB2


def load(name):
    return json.loads((data / name).read_text())


def write(name, rows):
    (out / name).write_text("\n".join("\t".join(str(x) for x in row) for row in rows) + "\n")
    print(name, len(rows), "rows")


def flag_bits(text):
    names = [n for n in text.split(",") if n and n != "NONE"]
    return sum(1 << FLAGS.index(n) for n in names)


def push(raw):
    return bytes(CScript([raw]))


def parse_script(text):
    script = b""
    for word in text.split():
        if word.lstrip("-").isdigit():
            n = int(word)
            if n == 0:
                script += b"\x00"
            elif n == -1 or 1 <= n <= 16:
                script += bytes([0x50 + n])
            else:
                script += CScriptNum.encode(CScriptNum(n))
        elif word.startswith("0x"):
            script += bytes.fromhex(word[2:])
        elif len(word) >= 2 and word[0] == word[-1] == "'":
            script += push(word[1:-1].encode())
        else:
            script += bytes([OPCODES[word]])
    return script


def items(stack):
    """A list of byte strings. Each has a comma after it, so an empty list and an empty item differ."""
    return "".join(x.hex() + "," for x in stack)


def outputs(txouts):
    return "".join(f"{value}:{script.hex()}," for value, script in txouts)


def script_tests():
    internal = compute_xonly_pubkey((1).to_bytes(32, "big"))[0]
    for case in load("script_tests.json"):
        if len(case) == 1:
            continue
        witness, amount, tap = [], 0, None
        if isinstance(case[0], list):
            *stack, coins = case.pop(0)
            amount = round(coins * 100_000_000)
            for item in stack:
                if item.startswith("#SCRIPT#"):
                    witness.append(parse_script(item.removeprefix("#SCRIPT#")))
                elif item == "#CONTROLBLOCK#":
                    tap = taproot_construct(internal, [("leaf", CScript(witness[-1]))])
                    witness.append(bytes([0xC0 + tap.negflag]) + internal)
                else:
                    witness.append(bytes.fromhex(item))
        script_sig, script_pubkey, flags, error = case[:4]
        if "#TAPROOTOUTPUT#" in script_pubkey:
            script_pubkey = tap.scriptPubKey
        else:
            script_pubkey = parse_script(script_pubkey)
        yield [items(witness), amount, parse_script(script_sig).hex(), script_pubkey.hex(), flag_bits(flags), error]


def tx_tests():
    for name in ("tx_valid", "tx_invalid"):
        for case in load(name + ".json"):
            if len(case) != 3 or case[2] == "BADTX":
                continue
            spent = {(p[0], p[1] & 0xFFFFFFFF): (p[3] if len(p) > 3 else 0, parse_script(p[2])) for p in case[0]}
            tx = tx_from_hex(case[1])
            prevouts = [spent[("%064x" % i.prevout.hash, i.prevout.n)] for i in tx.vin]
            yield [name, flag_bits(case[2]), outputs(prevouts), case[1]]


def bip341_trees():
    """One row for each output key, with its Merkle root and the leaves that lead to it."""
    for case in load("bip341_wallet_vectors.json")["scriptPubKey"]:
        given, inner, expected = case["given"], case["intermediary"], case["expected"]
        leaves = []

        def walk(node):
            if isinstance(node, list):
                for child in node:
                    walk(child)
            elif node:
                leaves.append(node)

        walk(given["scriptTree"])
        leaves.sort(key=lambda leaf: leaf["id"])
        paths = []
        for i, leaf in enumerate(leaves):
            control = expected["scriptPathControlBlocks"][i]
            paths.append(":".join([str(leaf["leafVersion"]), leaf["script"], inner["leafHashes"][i], control]))
        yield [given["internalPubkey"], inner["merkleRoot"] or "", inner["tweak"], inner["tweakedPubkey"], ",".join(paths)]


def bip341_spends():
    for case in load("bip341_wallet_vectors.json")["keyPathSpending"]:
        given, inner = case["given"], case["intermediary"]
        spent = outputs((u["amountSats"], bytes.fromhex(u["scriptPubKey"])) for u in given["utxosSpent"])
        shared = [inner[k] for k in ("hashPrevouts", "hashAmounts", "hashScriptPubkeys", "hashSequences", "hashOutputs")]
        for spend in case["inputSpending"]:
            yield [
                given["rawUnsignedTx"], spent, ",".join(shared), spend["given"]["txinIndex"],
                spend["given"]["hashType"], spend["intermediary"]["sigHash"], spend["expected"]["witness"][0],
            ]


def taproot_spends():
    """Drives the spenders of `feature_taproot.py` the way its `test_spenders` does."""
    random.seed(341)
    ft = feature_taproot
    spenders = ft.sample_spenders() + ft.spenders_taproot_active() + ft.spenders_taproot_nonstandard()
    normal = [s for s in spenders if not s.need_vin_vout_mismatch]
    mismatch = [s for s in spenders if s.need_vin_vout_mismatch]
    random.shuffle(normal)
    while normal:
        # A spender that needs an input with no matching output can't come first.
        group = [normal.pop() for _ in range(min(len(normal), random.choice([1, 2, 2, 3])))]
        if mismatch:
            group.append(mismatch.pop())
        tx = CTransaction()
        tx.version = random.choice([0, 1, 2, 3, random.getrandbits(32)])
        tx.nLockTime = random.getrandbits(32)
        spent = [CTxOut(random.randrange(10_000, 100_000_000), s.script) for s in group]
        tx.vin = [CTxIn(COutPoint(random.getrandbits(256), random.randrange(4)), nSequence=random.getrandbits(32)) for _ in group]
        tx.wit.vtxinwit = [CTxInWitness() for _ in group]
        limit = min([i for i, s in enumerate(group) if s.need_vin_vout_mismatch], default=4)
        for _ in range(random.randint(1, limit)):
            tx.vout.append(CTxOut(random.randrange(1000, 10_000), random.choice(spent).scriptPubKey))
        raw = tx.serialize_without_witness().hex()
        prevouts = outputs((o.nValue, bytes(o.scriptPubKey)) for o in spent)
        for i, spender in enumerate(group):
            for valid in (True, False):
                if not valid and spender.no_fail:
                    continue
                script_sig, witness = spender.sat_function(tx, i, spent, valid)
                error = "OK" if valid else spender.err_msg or "any"
                yield [
                    spender.comment, "standard" if spender.is_standard else "consensus", error, i,
                    bytes(script_sig).hex(), items(witness), prevouts, raw,
                ]


write("script_tests.tsv", list(script_tests()))
write("tx_tests.tsv", list(tx_tests()))
write("sighash.tsv", [case for case in load("sighash.json") if len(case) > 1])
write("bip341_trees.tsv", list(bip341_trees()))
write("bip341_spends.tsv", list(bip341_spends()))
write("signet_blocks.tsv", [[raw] for raw in feature_signet.signet_blocks])
write("taproot_spends.tsv", list(taproot_spends()))
