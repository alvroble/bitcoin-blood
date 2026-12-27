#!/usr/bin/env python3
"""Runs our node between two real Bitcoin Core nodes on regtest.

    core A  --blocks-->  ours  --blocks-->  core B

B only knows our node, so when B has A's tip, our node downloaded, checked, stored and
served the whole chain. Repeats that with new blocks, reorganizations, restarts and both
kinds of connection. Then does the same with transactions and compact blocks.

    tools/interop-regtest.py OUR_BITCOIND CORE_BIN_DIR
"""
import hashlib, json, os, shutil, signal, socket, struct, subprocess, sys, tempfile, time

OURS, CORE = os.path.abspath(sys.argv[1]), os.path.abspath(sys.argv[2])


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Core:
    def __init__(self, root, name, *extra):
        self.dir = os.path.join(root, name)
        os.mkdir(self.dir)
        self.port, self.rpc = free_port(), free_port()
        self.extra = extra
        self.start()

    def start(self):
        self.process = subprocess.Popen(
            [f"{CORE}/bitcoind", "-regtest", f"-datadir={self.dir}", f"-bind=127.0.0.1:{self.port}",
             f"-rpcport={self.rpc}", "-dnsseed=0", "-fixedseeds=0", "-discover=0", "-debug=net", *self.extra],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self("-rpcwait", "getblockcount")

    def __call__(self, *args):
        out = subprocess.run([f"{CORE}/bitcoin-cli", "-regtest", f"-datadir={self.dir}", f"-rpcport={self.rpc}",
                              *[a if isinstance(a, str) else json.dumps(a) for a in args]],
                             capture_output=True, text=True)
        if out.returncode:
            raise RuntimeError(f"{args[0]}: {out.stderr.strip()}")
        try:
            return json.loads(out.stdout)
        except ValueError:
            return out.stdout.strip()

    def stop(self):
        if self.process.poll() is None:
            self.process.terminate()
            self.process.wait(60)


class Ours:
    def __init__(self, root, port, *args):
        self.dir, self.port = os.path.join(root, "ours"), port
        os.mkdir(self.dir)
        self.log = open(os.path.join(root, "ours.log"), "a")
        self.start(*args)

    def start(self, *args):
        self.process = subprocess.Popen(
            [OURS, "-chain=regtest", f"-datadir={self.dir}", f"-bind=127.0.0.1:{self.port}", *args],
            stdout=self.log, stderr=self.log)

    def stop(self, how=signal.SIGTERM):
        self.process.send_signal(how)
        code = self.process.wait(60)
        assert how == signal.SIGKILL or code == 0, f"our node ended with {code}"


def wait(what, check, seconds=60):
    end = time.time() + seconds
    while not check():
        assert ours.process.poll() is None, "our node stopped"
        assert time.time() < end, f"timed out: {what}"
        time.sleep(0.05)


def same_tip(what, seconds=60):
    start = time.time()
    tip = a("getbestblockhash")
    wait(what, lambda: b("getbestblockhash") == tip, seconds)
    print(f"ok   {what}: height {b('getblockcount')} in {time.time() - start:.1f} s", flush=True)


def same_pool(what, node, other, seconds=60):
    start = time.time()
    wait(what, lambda: sorted(node("getrawmempool")) == sorted(other("getrawmempool")), seconds)
    print(f"ok   {what}: {len(node('getrawmempool'))} transactions in {time.time() - start:.1f} s", flush=True)


# Pays to the hash of `OP_TRUE`, so that anyone can spend it and it's standard.
ANYONE = "0020" + hashlib.sha256(b"\x51").hexdigest()


def spend(prevouts, outputs, bare=False):
    """A transaction as hex, and its txid. `prevouts` are (txid, index), and `outputs` are satoshis.
    `bare` is for coins that pay to `OP_TRUE` itself."""
    outs = [struct.pack("<q", value) + b"\x22" + bytes.fromhex(ANYONE) for value in outputs]
    ins = b"".join(bytes.fromhex(t)[::-1] + struct.pack("<IBI", n, 0, 0xfffffffd) for t, n in prevouts)
    head, tail = struct.pack("<i", 2), struct.pack("<I", 0)
    body = bytes([len(prevouts)]) + ins + bytes([len(outs)]) + b"".join(outs)
    txid = hashlib.sha256(hashlib.sha256(head + body + tail).digest()).digest()[::-1].hex()
    if bare:
        return (head + body + tail).hex(), txid
    return (head + b"\0\1" + body + b"\1\1\x51" * len(prevouts) + tail).hex(), txid


def log_of(node):
    with open(os.path.join(node.dir, "regtest", "debug.log"), errors="replace") as f:
        return f.read()


def mine(node, count, script="51"):
    output = node("getdescriptorinfo", f"raw({script})")["descriptor"]
    return node("generatetodescriptor", str(count), output)


root = tempfile.mkdtemp(prefix="interop-")
ours = a = b = None
passed = False
try:
    a = Core(root, "a")
    mine(a, 2500)
    # A block that spends 100 old coinbases. Anyone can spend `raw(51)`, so there is nothing to sign.
    spends = []
    for height in range(1, 101):
        coinbase = a("getblock", a("getblockhash", str(height)))["tx"][0]
        spends.append(a("createrawtransaction", [{"txid": coinbase, "vout": 0}], [{"data": "00" * 40}]))
    a("generateblock", a("getdescriptorinfo", "raw(51)")["descriptor"], spends)

    our_port = free_port()
    ours = Ours(root, our_port, f"-connect=127.0.0.1:{a.port}")
    b = Core(root, "b", f"-connect=127.0.0.1:{our_port}")
    same_tip("first download, encrypted")
    kinds = {p["transport_protocol_type"] for p in a("getpeerinfo") + b("getpeerinfo")}
    assert kinds == {"v2"}, kinds

    mine(a, 1)
    same_tip("one new block")
    for _ in range(20):
        mine(a, 1)
    same_tip("20 new blocks, one by one")

    # A drops 30 blocks and builds 31 others.
    fork = a("getblockhash", str(a("getblockcount") - 29))
    a("invalidateblock", fork)
    mine(a, 31, "52")  # another output, so that the blocks aren't the same again
    same_tip("reorganization of 30 blocks")

    ours.stop()
    mine(a, 50)
    ours.start(f"-connect=127.0.0.1:{a.port}")
    same_tip("restart, 50 blocks behind", 90)

    ours.stop(signal.SIGKILL)
    mine(a, 5)
    ours.start(f"-connect=127.0.0.1:{a.port}")
    same_tip("killed, 5 blocks behind", 90)

    # The same without encryption, from scratch.
    ours.stop()
    b.stop()
    shutil.rmtree(ours.dir)
    os.mkdir(ours.dir)
    ours.start(f"-connect=127.0.0.1:{a.port}", "-v2transport=0")
    b = Core(root, "b-plain", f"-connect=127.0.0.1:{our_port}", "-v2transport=0")
    same_tip("first download, plain")
    kinds = {p["transport_protocol_type"] for p in a("getpeerinfo") + b("getpeerinfo")}
    assert kinds == {"v1"}, kinds

    # A node that only speaks plain hangs up on our encryption, and we have to try again.
    a.stop()
    a.extra = ("-v2transport=0",)
    ours.stop()
    a.start()
    mine(a, 3)
    ours.start(f"-connect=127.0.0.1:{a.port}")
    same_tip("fall back to plain", 90)

    # Blocks that come from the other side.
    mine(b, 4)
    tip = b("getbestblockhash")
    wait("blocks from the node that connected to us", lambda: a("getbestblockhash") == tip)
    print("ok   blocks from the node that connected to us")

    # Transactions. Core adds a random delay before it announces each one.
    value = 100_000_000
    old = a("getblock", a("getblockhash", "101"))["tx"][0]
    raw, funding = spend([(old, 0)], [value] * 40, bare=True)
    a("generateblock", a("getdescriptorinfo", "raw(51)")["descriptor"], [raw])
    same_tip("a block with coins to spend")
    coins = [(funding, n) for n in range(40)]
    raw, fan = spend([coins[0]], [value // 40] * 39)
    a("sendrawtransaction", raw, "0")
    same_pool("one transaction", a, b)
    children = []
    for n in range(30):
        raw, txid = spend([(fan, n)], [value // 40 - 1000 * (n + 1)])
        a("sendrawtransaction", raw, "0")
        children.append(txid)
    same_pool("30 children", a, b)
    raw, _ = spend([(fan, 0)], [value // 40 - 50_000])
    b("sendrawtransaction", raw, "0")
    same_pool("a replacement, from the other side", b, a)
    assert children[0] not in a("getrawmempool")

    # A parent that pays nothing enters with a child that pays for both.
    parent, parent_id = spend([coins[1]], [value])
    child, _ = spend([(parent_id, 0)], [value - 5000])
    result = a("submitpackage", [parent, child])
    assert result["package_msg"] == "success", result
    same_pool("a parent that its child pays for", a, b, 90)

    # B gets the block as a compact block, and has everything.
    for _ in range(3):
        mine(a, 1)
        same_tip("block with what the pool has")
        raw, _ = spend([coins.pop()], [value - 2000])
        a("sendrawtransaction", raw, "0")
        same_pool("one more transaction", a, b)
    assert not b("getrawmempool")[1:], "the pool didn't follow the blocks"
    assert "received: cmpctblock" in log_of(b), "B got no compact blocks"
    # This one has a transaction that nobody saw.
    raw, _ = spend([coins.pop()], [value - 2000])
    a("generateblock", a("getdescriptorinfo", f"raw({ANYONE})")["descriptor"], [raw])
    same_tip("block with an unknown transaction")
    received = {p["subver"]: p["bytesrecv_per_msg"] for p in a("getpeerinfo")}
    assert any("getblocktxn" in m for m in received.values()), received
    print("ok   compact blocks in both directions")

    # What a reorganization takes out of the chain goes back to the pool.
    raw, txid = spend([coins.pop()], [value - 3000])
    a("sendrawtransaction", raw, "0")
    same_pool("before the reorganization", a, b)
    old = mine(a, 1)[0]
    same_tip("the block that will go")
    a("invalidateblock", old)
    empty = a("getdescriptorinfo", "raw(52)")["descriptor"]
    a("generateblock", empty, [])
    a("generateblock", empty, [])
    same_tip("reorganization with transactions")
    assert txid in a("getrawmempool")
    same_pool("the pool after it", a, b)

    # Our pool survives a restart.
    ours.stop()
    ours.start("-connect=127.0.0.1:1")
    count = len(a("getrawmempool"))
    wait("our pool after a restart", lambda: f"{count} transactions from mempool.dat" in open(ours.log.name).read())
    print("ok   the pool after a restart")
    ours.stop()
    passed = True
finally:
    for node in (a, b):
        if node:
            node.stop()
    if ours and ours.process.poll() is None:
        ours.process.kill()
    if passed:
        shutil.rmtree(root)
        print("all passed")
    else:
        print(f"FAILED, logs in {root}")
