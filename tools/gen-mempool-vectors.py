#!/usr/bin/env python3
"""Sends random transactions to a real Bitcoin Core on regtest and writes down what it says.

    tools/gen-mempool-vectors.py CORE_SOURCE_DIR CORE_BIN_DIR SEED STEPS > verdicts.tsv

`lib/mempool/verdict_tests.blood` repeats the steps. The columns are in `lib/mempool/testdata/README.md`.
"""
import base64, hashlib, http.client, json, os, random, shutil, socket, subprocess, sys, tempfile
from math import gcd

sys.path.insert(0, os.path.join(sys.argv[1], "test/functional"))
from test_framework.address import script_to_p2wsh
from test_framework.crypto.ripemd160 import ripemd160
from test_framework.key import ECKey, compute_xonly_pubkey, sign_schnorr
from test_framework.messages import COutPoint, CTransaction, CTxIn, CTxInWitness, CTxOut, sha256, tx_from_hex
from test_framework.script import (CScript, LegacySignatureHash, OP_0, OP_CHECKSIG, OP_DROP, OP_DUP, OP_ENDIF,
    OP_EQUALVERIFY, OP_HASH160, OP_IF, OP_RETURN, OP_TRUE, SIGHASH_ALL, SegwitV0SignatureHash, TaprootSignatureHash,
    hash160, taproot_construct)
from test_framework.script_util import program_to_witness_script, script_to_p2sh_script, script_to_p2wsh_script

SOURCE, BIN, SEED, STEPS = sys.argv[1], sys.argv[2], int(sys.argv[3]), int(sys.argv[4])
rng = random.Random(SEED)
COIN = 100_000_000
key = ECKey()
key.set(hashlib.sha256(b"mempool vectors").digest(), True)
pub = key.get_pubkey().get_bytes()
secret = key.get_bytes()

TRUE = CScript([OP_TRUE])
DROP = CScript([OP_DROP, OP_TRUE])
MANY = CScript([OP_0, OP_IF] + [OP_CHECKSIG] * 300 + [OP_ENDIF, OP_TRUE])
SH15 = CScript([OP_0, OP_IF] + [OP_CHECKSIG] * 15 + [OP_ENDIF, OP_TRUE])
SH16 = CScript([OP_0, OP_IF] + [OP_CHECKSIG] * 16 + [OP_ENDIF, OP_TRUE])
PKH = CScript([OP_DUP, OP_HASH160, hash160(pub), OP_EQUALVERIFY, OP_CHECKSIG])
TREE = taproot_construct(compute_xonly_pubkey(secret)[0], [("true", TRUE), ("drop", DROP)])
SCRIPTS = {
    "wsh": script_to_p2wsh_script(TRUE), "drop": script_to_p2wsh_script(DROP), "many": script_to_p2wsh_script(MANY),
    "sh": script_to_p2sh_script(TRUE), "sh15": script_to_p2sh_script(SH15), "sh16": script_to_p2sh_script(SH16),
    "shwsh": script_to_p2sh_script(script_to_p2wsh_script(TRUE)), "pkh": PKH,
    "wpkh": program_to_witness_script(0, hash160(pub)), "tr": TREE.scriptPubKey, "leaf": TREE.scriptPubKey,
    "anchor": CScript(bytes([0x51, 2, 0x4e, 0x73])), "bare": TRUE, "future": program_to_witness_script(2, b"\1" * 32),
}
COMMON = ["wsh", "drop", "sh", "shwsh", "pkh", "wpkh", "tr", "leaf", "anchor"]


def control(name):
    leaf = TREE.leaves[name]
    return bytes([leaf.version + TREE.negflag]) + TREE.internal_pubkey + leaf.merklebranch


class Coin:
    def __init__(self, kind, value, outpoint, version=2, dust=False):
        self.kind, self.value, self.outpoint, self.version, self.dust = kind, value, outpoint, version, dust


def sign(tx, coins, flaw):
    """Fills in what each input needs. With a flaw, one of them is wrong."""
    tx.wit.vtxinwit = [CTxInWitness() for _ in tx.vin]
    bad = rng.randrange(len(coins)) if flaw else -1
    for i, coin in enumerate(coins):
        stack, wrong = tx.wit.vtxinwit[i].scriptWitness, i == bad
        if coin.kind == "wsh": stack.stack = [DROP if wrong else TRUE]
        elif coin.kind == "drop": stack.stack = [rng.randbytes(81 if wrong else rng.choice([0, 1, 4, 80])), DROP]
        elif coin.kind == "many": stack.stack = [MANY]
        elif coin.kind == "sh": tx.vin[i].scriptSig = CScript([bytes(TRUE)] if not wrong else [bytes(DROP)])
        elif coin.kind == "sh15": tx.vin[i].scriptSig = CScript([bytes(SH15)])
        elif coin.kind == "sh16": tx.vin[i].scriptSig = CScript([bytes(SH16)])
        elif coin.kind == "shwsh":
            tx.vin[i].scriptSig = CScript([bytes(script_to_p2wsh_script(TRUE))])
            stack.stack = [] if wrong else [TRUE]
        elif coin.kind == "leaf":
            stack.stack = [rng.randbytes(81 if wrong else 5), DROP, control("drop")] if rng.random() < .5 else [TRUE, control("true")]
            if wrong and len(stack.stack) == 2: stack.stack.append(b"\x50")
        elif coin.kind == "anchor" and wrong: stack.stack = [b"\1"]
    for i, coin in enumerate(coins):
        wrong = i == bad
        if coin.kind == "pkh":
            sig = key.sign_ecdsa(LegacySignatureHash(PKH, tx, i, SIGHASH_ALL)[0]) + b"\1"
            tx.vin[i].scriptSig = CScript([sig, pub] if not wrong else [sig[:-1] + b"\2", pub])
    for i, coin in enumerate(coins):
        wrong = i == bad
        if coin.kind == "wpkh":
            sig = key.sign_ecdsa(SegwitV0SignatureHash(PKH, tx, i, SIGHASH_ALL, coin.value)) + b"\1"
            tx.wit.vtxinwit[i].scriptWitness.stack = [] if wrong else [sig, pub]
        elif coin.kind == "tr":
            spent = [CTxOut(c.value, SCRIPTS[c.kind]) for c in coins]
            from test_framework.key import tweak_add_privkey
            tweaked = tweak_add_privkey(secret, TREE.tweak)
            sig = sign_schnorr(tweaked, TaprootSignatureHash(tx, spent, 0, i))
            tx.wit.vtxinwit[i].scriptWitness.stack = [sig if not wrong else sig[:-1] + bytes([sig[-1] ^ 1])]


def build(coins, rate, version=2, outputs=None, flaw=False, dust=0, pad=0, fee=None, odd=None):
    """A transaction that pays about `rate` satoshis per 1000 vbytes."""
    tx = CTransaction()
    tx.version = version
    tx.vin = [CTxIn(c.outpoint, nSequence=rng.choice([0xffffffff, 0xfffffffd])) for c in coins]
    kinds = outputs or [rng.choice(COMMON) for _ in range(rng.choice([1, 1, 2, 2, 3, 6]))]
    total = sum(c.value for c in coins)
    tx.vout = [CTxOut(0, SCRIPTS[k]) for k in kinds]
    for _ in range(dust): tx.vout.append(CTxOut(rng.choice([0, 100]), SCRIPTS["anchor"]))
    if pad: tx.vout.append(CTxOut(0, CScript([OP_RETURN, rng.randbytes(pad)])))
    if odd == "lock": tx.nLockTime, tx.vin[0].nSequence = height + rng.choice([0, 1, 2]), 1 << 31
    if odd == "sequence": tx.vin[0].nSequence = rng.choice([1, 2, 5, (1 << 22) | 1, (1 << 22) | 3])
    state = rng.getstate()
    sign(tx, coins, flaw)
    size = tx.get_vsize()
    if fee is None: fee = -(-rate * size // 1000)
    left = total - fee - sum(o.nValue for o in tx.vout)
    if odd == "overspend": left = total + 1
    if left < 0: left = 0
    for i in range(len(kinds)): tx.vout[i].nValue = left // len(kinds)
    tx.vout[0].nValue += left % len(kinds)
    rng.setstate(state)
    sign(tx, coins, flaw)
    made = [Coin(k, o.nValue, COutPoint(tx.txid_int, n), version) for n, (k, o) in enumerate(zip(kinds, tx.vout))]
    for n in range(dust): made.append(Coin("anchor", tx.vout[len(kinds) + n].nValue, COutPoint(tx.txid_int, len(kinds) + n), version, True))
    return tx, made


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Node:
    def __init__(self):
        self.dir, self.port = tempfile.mkdtemp(), free_port()
        self.process = subprocess.Popen([f"{BIN}/bitcoind", "-regtest", f"-datadir={self.dir}", f"-rpcport={self.port}",
            "-listen=0", "-dnsseed=0", "-fixedseeds=0", "-rpcuser=u", "-rpcpassword=p", "-acceptnonstdtxn=0",
            "-mocktime=1800000000"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        subprocess.run([f"{BIN}/bitcoin-cli", "-regtest", f"-rpcport={self.port}", "-rpcuser=u", "-rpcpassword=p",
                        "-rpcwait", "getblockcount"], check=True, stdout=subprocess.DEVNULL)
        self.http = http.client.HTTPConnection("127.0.0.1", self.port, timeout=120)

    def __call__(self, method, *params):
        self.http.request("POST", "/", json.dumps({"method": method, "params": params}),
                          {"Authorization": "Basic " + base64.b64encode(b"u:p").decode()})
        reply = json.loads(self.http.getresponse().read())
        if reply["error"]: raise RuntimeError(f"{method}: {reply['error']['message']}")
        return reply["result"]


def sats(x): return round(x * COIN)


def say(*columns): print(*columns, sep="\t")


def show_pool():
    lines = []
    for txid, e in sorted(node("getrawmempool", True).items()):
        fee, weight = sats(e["fees"]["chunk"]), e["chunkweight"]
        g = gcd(fee, weight)
        lines.append(f"{txid}:{fee // g}/{weight // g}")
    digest = hashlib.sha256(hashlib.sha256("\n".join(lines).encode()).digest()).digest()[::-1].hex()
    say("pool", len(lines), digest, *([" ".join(lines)] if os.environ.get("FULL") else []))


def reason(text):
    """Leaves out the details that follow some reasons."""
    return text.split(", ")[0]


def verdict(r):
    if "package-error" in r: return "package:" + reason(r["package-error"])
    if "allowed" not in r: return "-"
    if r["allowed"]: return f"ok {sats(r['fees']['base'])} {r['vsize']}"
    return r["reject-reason"]


def send(tx, made):
    raw = tx.serialize().hex()
    r = node("testmempoolaccept", [raw], 0)[0]
    say("tx", raw, verdict(r))
    if r["allowed"]:
        node("sendrawtransaction", raw, 0, 21_000_000)
        coins.extend(made)
    return r["allowed"]


def test_many(txs):
    raws = [t.serialize().hex() for t in txs]
    say("test", ",".join(raws), ";".join(verdict(r) for r in node("testmempoolaccept", raws, 0)))


def send_package(txs, made):
    raws = [t.serialize().hex() for t in txs]
    try: r = node("submitpackage", raws, 0, 21_000_000)
    # The RPC refuses some shapes before the mempool sees them.
    except RuntimeError as e:
        if "package topology disallowed" in str(e): return
        raise
    each = []
    for t in txs:
        one = r["tx-results"].get(t.wtxid_hex, {"error": "package-not-validated"})
        if "error" in one: each.append("-" if one["error"] == "package-not-validated" else reason(one["error"]))
        else: each.append("other" if "other-wtxid" in one else "ok")
    say("package", ",".join(raws), reason(r["package_msg"]), ";".join(each))
    pool = set(node("getrawmempool"))
    for t, m in zip(txs, made):
        if t.txid_hex in pool: coins.extend(m)


def mine(count=1, empty=False, extra=()):
    global now, height
    for _ in range(count):
        now += 600
        node("setmocktime", now)
        say("time", now)
        address = script_to_p2wsh(CScript([rng.randbytes(4), OP_DROP, OP_TRUE]))
        if empty or extra: tip = node("generateblock", address, list(extra))["hash"]
        else: tip = node("generatetoaddress", 1, address)[0]
        height += 1
        say("block", node("getblock", tip, 0), tip)


def show_fees():
    """What Bitcoin Core estimates, for a few targets."""
    node("syncwithvalidationinterfacequeue")
    for target in rng.sample([1, 2, 3, 6, 12, 13, 24, 48, 49, 144, 1008], 3):
        raw = node("estimaterawfee", target, .5)
        rates = [str(sats(raw[h].get("feerate", 0))) if h in raw else "0" for h in ["short", "medium", "long"]]
        for mode in ["economical", "conservative"]:
            smart = node("estimatesmartfee", target, mode, {"fee_rate_estimator": "block_policy"})
            rates.append(f"{sats(smart['feerate'])}/{smart['blocks']}" if "feerate" in smart else "-")
        say("fee", target, " ".join(rates))


def pick(n, pool_only=False):
    """Coins, spent or not, but mostly recent ones. The ones that are spent make replacements."""
    recent = coins[-40:] if rng.random() < .6 else coins
    chosen = rng.sample(recent, min(n, len(recent)))
    return chosen


def rate():
    return rng.choice([0, 50, 99, 100, 101, 150, 200, 1000, 1000, 2000, 3000, 5000, 10000, 20000])


def dust_spenders(made):
    dust = [c for c in made if c.dust]
    return dust + [c for c in made if not c.dust][:1]


node = Node()
try:
    now, height, coins = 1_800_000_000, 0, []
    say("time", now)
    # Coinbases that anyone can spend. The first ones pay for everything.
    seeds = []
    for _ in range(112):
        now += 600
        node("setmocktime", now)
        say("time", now)
        tip = node("generatetoaddress", 1, script_to_p2wsh(TRUE))[0]
        height += 1
        say("block", node("getblock", tip, 0), tip)
        seeds.append(Coin("wsh", 50 * COIN, COutPoint(int(node("getblock", tip)["tx"][0], 16), 0)))
    fans = []
    for s in seeds[:10]:
        tx, made = build([s], 1000, outputs=[rng.choice(COMMON + ["many", "sh15", "sh16", "bare", "future"]) for _ in range(30)])
        fans.append(tx.serialize().hex())
        coins.extend(made)
    mine(extra=fans)
    immature = seeds[20:]
    # What has just one transaction can still fail for its shape.
    for step in range(STEPS):
        r = rng.random()
        if r < .52:
            count = rng.choice([1, 1, 1, 2, 2, 3, 8])
            odd = rng.choice([None] * 12 + ["lock", "sequence", "overspend"])
            version = rng.choice([2] * 10 + [1, 3, 3, 3, 0, 4])
            tx, made = build(pick(count), rate(), version, flaw=rng.random() < .06, dust=rng.choice([0] * 20 + [1, 2]),
                             pad=rng.choice([0] * 9 + [40, 900, 3000, 9000]), odd=odd,
                             outputs=[rng.choice(COMMON + ["bare", "future", "sh15", "many"])] if rng.random() < .1 else None)
            send(tx, made)
            if rng.random() < .05: send(tx, [])
        elif r < .60:
            # A chain or a fan, to reach the limits of a cluster.
            tip = [pick(1)[0]]
            for _ in range(rng.choice([3, 10, 30, 66])):
                tx, made = build([tip[-1]], rng.choice([100, 200, 1000, 5000]), pad=rng.choice([0] * 20 + [30000]),
                                 outputs=["wsh"] if rng.random() < .7 else ["wsh", "drop", "anchor"])
                if not send(tx, made): break
                tip = made if rng.random() < .8 else tip + made
        elif r < .66:
            # Joins what others left.
            tx, made = build(pick(rng.choice([5, 20])), rng.choice([500, 5000]), outputs=["wsh"] * rng.choice([1, 20]))
            send(tx, made)
        elif r < .69:
            tx, made = build([rng.choice(immature)], 1000)
            send(tx, made)
        elif r < .85:
            # Parents that pay little and a child that pays for them.
            version = rng.choice([2, 2, 3, 3])
            txs, made, below = [], [], []
            for _ in range(rng.choice([1, 1, 1, 1, 2, 4])):
                dust = rng.choice([0, 0, 1])
                tx, m = build(pick(rng.choice([1, 1, 2])), 0 if dust else rate(), version, dust=dust, flaw=rng.random() < .04)
                txs.append(tx); made.append(m); below.extend(dust_spenders(m) if rng.random() < .85 else m[:1])
            if rng.random() < .15: below += pick(1)
            tx, m = build(below, rng.choice([100, 1000, 3000, 10000, 30000]), rng.choice([version] * 8 + [2, 3]),
                          pad=rng.choice([0, 0, 0, 0, 950]))
            txs.append(tx); made.append(m)
            if rng.random() < .05: txs.reverse(); made.reverse()
            if rng.random() < .3: test_many(txs)
            send_package(txs, made)
        elif r < .88:
            pool = node("getrawmempool")
            if pool:
                txid, delta = rng.choice(sorted(pool)), rng.choice([-5000, -100, 100, 5000, 100000])
                try: node("prioritisetransaction", txid, 0, delta)
                except RuntimeError: continue  # It has dust.
                say("delta", txid, delta)
        elif r < .90:
            # Same transaction, another witness.
            c = next((c for c in reversed(coins) if c.kind == "drop"), None)
            if c:
                tx, made = build([c], 40000, outputs=["wsh"])
                send(tx, made)
                tx.wit.vtxinwit[0].scriptWitness.stack[0] = rng.randbytes(9)
                send(tx, [])
                kid, kid_made = build(made[:1], 50000, outputs=["wsh"])
                send_package([tx, kid], [made, kid_made])
        elif r < .96:
            mine(rng.choice([1, 1, 2]), empty=rng.random() < .3)
            show_fees()
        else:
            # A reorganization: takes some blocks away and mines others.
            depth = rng.choice([1, 2, 4])
            if height - depth > 115:
                # One at a time: Bitcoin Core updates the pool after each block it takes away like this.
                for _ in range(depth):
                    gone = node("getbestblockhash")
                    node("invalidateblock", gone)
                    height -= 1
                    say("invalid", gone)
                    show_pool()
                mine(rng.choice([1, depth]), empty=True)
        show_pool()
    node.process.terminate()
    node.process.wait(60)
    saved = open(next(os.path.join(d, "block_policy_estimates.dat") for d, _, names in os.walk(node.dir) if "block_policy_estimates.dat" in names), "rb").read()
    say("estimates", hashlib.sha256(hashlib.sha256(saved).digest()).digest()[::-1].hex())
finally:
    node.process.terminate()
    node.process.wait(60)
    shutil.rmtree(node.dir)
