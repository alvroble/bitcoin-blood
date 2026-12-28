#!/usr/bin/env python3
"""Runs our node between two real Bitcoin Core nodes on regtest.

    core A  --blocks-->  ours  --blocks-->  core B

B only knows our node, so when B has A's tip, our node downloaded, checked, stored and
served the whole chain. Repeats that with new blocks, reorganizations, restarts and both
kinds of connection. Then does the same with transactions and compact blocks, and at last
our wallet pays from every kind of address and the Core nodes judge what it signs.

    tools/interop-regtest.py OUR_BITCOIND CORE_BIN_DIR
"""
import base64, hashlib, http.client, json, os, shutil, signal, socket, struct, subprocess, sys, tempfile, time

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
        self.dir, self.port, self.rpc = os.path.join(root, "ours"), port, free_port()
        os.mkdir(self.dir)
        self.log = open(os.path.join(root, "ours.log"), "a")
        self.start(*args)

    def start(self, *args):
        self.process = subprocess.Popen(
            [OURS, "-chain=regtest", f"-datadir={self.dir}", f"-bind=127.0.0.1:{self.port}",
             f"-rpcport={self.rpc}", *args],
            stdout=self.log, stderr=self.log)

    def __call__(self, method, *args, wallet=None, **named):
        with open(os.path.join(self.dir, "regtest", ".cookie")) as f:
            login = base64.b64encode(f.read().encode()).decode()
        link = http.client.HTTPConnection("127.0.0.1", self.rpc, timeout=60)
        link.request("POST", f"/wallet/{wallet}" if wallet else "/",
                     json.dumps({"id": 0, "method": method, "params": named or args}), {"Authorization": "Basic " + login})
        answer = json.loads(link.getresponse().read())
        if answer["error"]:
            raise RuntimeError(f"{method}: {answer['error']}")
        return answer["result"]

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
    """A transaction as hex, and its txid. `prevouts` are (txid, index), and `outputs` are satoshis,
    or pairs of satoshis and a script. `bare` is for coins that pay to `OP_TRUE` itself."""
    pairs = [o if isinstance(o, tuple) else (o, ANYONE) for o in outputs]
    outs = [struct.pack("<q", value) + bytes([len(script) // 2]) + bytes.fromhex(script) for value, script in pairs]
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


def judged(what, raw):
    """Core has to accept a transaction of ours before anyone sends it."""
    verdict = a("testmempoolaccept", [raw])[0]
    assert verdict["allowed"], f"{what}: {verdict}"


def check_wallet():
    """Pays from each kind of address to all the others, with our wallet and Core as the judge."""
    ours("createwallet", "one")
    kinds = ["legacy", "p2sh-segwit", "bech32", "bech32m"]
    to = [ours("getnewaddress", "", kind, wallet="one") for kind in kinds for _ in range(2)]
    coinbase = a("getblock", a("getblockhash", "102"))["tx"][0]
    raw, _ = spend([(coinbase, 0)], [(500_000_000, ours("getaddressinfo", t, wallet="one")["scriptPubKey"]) for t in to], bare=True)
    a("generateblock", a("getdescriptorinfo", "raw(51)")["descriptor"], [raw])
    same_tip("blocks that pay our wallet")
    tip = a("getbestblockhash")
    wait("the wallet at the tip", lambda: ours("getwalletinfo", wallet="one")["lastprocessedblock"]["hash"] == tip)
    coins = {}
    for c in ours("listunspent", wallet="one"):
        coins.setdefault(ours("getaddressinfo", c["address"], wallet="one")["desc"].split("(")[0], []).append(c)
    assert len(coins) == 4 and all(len(c) == 2 for c in coins.values()), coins

    def pay(what, inputs):
        outputs = [{ours("getnewaddress", "", kind, wallet="one"): 0.5} for kind in kinds]
        made = ours("send", wallet="one", outputs=outputs, options={
            "inputs": [{"txid": c["txid"], "vout": c["vout"]} for c in inputs], "add_to_wallet": False, "fee_rate": 5})
        assert made["complete"], made
        judged(what, made["hex"])
        ours("sendrawtransaction", made["hex"])
        return made["txid"]

    sent = [pay(f"from {kind}", found[:1]) for kind, found in coins.items()]
    sent.append(pay("from all of them at once", [found[1] for found in coins.values()]))
    wait("our payments at both nodes", lambda: all(set(sent) <= set(node("getrawmempool")) for node in (a, b)))
    print("ok   Core accepts payments from legacy, p2sh-segwit, bech32 and bech32m")

    old = ours("sendtoaddress", ours("getnewaddress", wallet="one"), 1, wallet="one")
    judged_ids = [old, ours("bumpfee", old, wallet="one")["txid"]]
    wait("the replacement at Core", lambda: judged_ids[1] in a("getrawmempool") and old not in a("getrawmempool"))
    print("ok   Core takes the replacement of a payment")
    mine(a, 1)
    same_tip("the block with the payments")
    wait("the payments confirmed", lambda: ours("gettransaction", judged_ids[1], wallet="one")["confirmations"] == 1)

    # Two of three keys, each in its wallet. Core joins what they sign, and closes it.
    names = ["one", "two", "three"]
    for name in names[1:]:
        ours("createwallet", name)
    keys = {"public": [], "private": []}
    for name in names:
        for kind, found in keys.items():
            listed = ours("listdescriptors", kind == "private", wallet=name)["descriptors"]
            found.append(next(d["desc"] for d in listed if d["desc"].startswith("wpkh(") and not d["internal"]).split("wpkh(")[1].split(")")[0])
    for shape in ("wsh(sortedmulti(2,{}))", "sh(wsh(sortedmulti(2,{})))", "tr({},{{pk({}),multi_a(2,{})}})"):
        def text(mine):
            chosen = [keys["private" if k == mine else "public"][k] for k in range(3)]
            joined = ",".join(chosen)
            if not shape.startswith("tr("):
                return shape.format(joined)
            # Nobody has the key of this point, so only the scripts are left.
            nobody = "50929b74c1a04954b78b4b6035e97a5e078a5a0f28ec96d547bfee9ace803ac0"
            return shape.format(nobody, nobody, joined)
        for k in range(3):
            name = f"{shape.split('(')[0]}{len(shape)}-{k}"
            ours("createwallet", name, False, True)
            desc = ours("getdescriptorinfo", text(k))
            full = f"{text(k)}#{desc['checksum']}"
            result = ours("importdescriptors", [
                {"desc": full, "active": True, "internal": False, "range": [0, 10], "timestamp": "now"}], wallet=name)
            assert result[0]["success"], result
        group = [f"{shape.split('(')[0]}{len(shape)}-{k}" for k in range(3)]
        kind = "bech32m" if shape.startswith("tr(") else "bech32" if shape.startswith("wsh") else "p2sh-segwit"
        address = ours("getnewaddress", "", kind, wallet=group[0])
        assert address == ours("getnewaddress", "", kind, wallet=group[1]), "two wallets with other addresses"
        assert a("deriveaddresses", a("getdescriptorinfo", text(None))["descriptor"], [0, 0]) == [address], "Core derives another"
        paid = ours("sendtoaddress", address, 2, wallet="one")
        wait("the shared coin at Core", lambda: paid in a("getrawmempool"))
        mine(a, 1)
        same_tip("the block with a shared coin")
        wait("the shared coin confirmed", lambda: ours("getbalance", wallet=group[2]) == 2)
        psbt = ours("walletcreatefundedpsbt", [], [{ours("getnewaddress", wallet="one"): 1}], 0,
                    {"fee_rate": 5, "changeAddress": address}, wallet=group[0])["psbt"]
        signed = [ours("walletprocesspsbt", psbt, True, "DEFAULT", True, False, wallet=name)["psbt"] for name in group[1:]]
        for one in signed:
            assert not a("finalizepsbt", one)["complete"], "one signature is enough"
        closed = a("finalizepsbt", a("combinepsbt", signed))
        assert closed["complete"], a("analyzepsbt", a("combinepsbt", signed))
        judged(shape, closed["hex"])
        # And ours closes it the same way.
        assert ours("finalizepsbt", ours("combinepsbt", signed))["hex"] == closed["hex"], shape
        print(f"ok   Core joins two signatures of {shape.format('…', '…', '…')}")
    # What it costs to get wrong: a signature for other amounts isn't good.
    made = ours("send", [{ours("getnewaddress", wallet="one"): 1}], None, "unset", 5, {"add_to_wallet": False}, wallet="one")["hex"]
    spoilt = made.replace(struct.pack("<q", 100_000_000).hex(), struct.pack("<q", 100_000_001).hex())
    assert spoilt != made and not a("testmempoolaccept", [spoilt])[0]["allowed"], "Core accepts anything"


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

    # What we count as sent is what Core received, once both are quiet.
    def same_bytes():
        sent = sum(p["bytessent"] for p in ours("getpeerinfo"))
        others = [p["bytesrecv"] for node in (a, b) for p in node("getpeerinfo")]
        return sent > 0 and sent == sum(others) and ours("getnettotals")["totalbytessent"] >= sent
    wait("the bytes we sent", same_bytes)
    print("ok   the count of bytes sent")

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

    ours.start(f"-connect=127.0.0.1:{a.port}", "-fallbackfee=0.0001")
    same_tip("start again for the wallet", 90)
    wait("our RPC", lambda: os.path.exists(os.path.join(ours.dir, "regtest", ".cookie")))
    check_wallet()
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
