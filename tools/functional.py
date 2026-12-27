#!/usr/bin/env python3
"""Runs Bitcoin Core's own functional tests against our node.

    tools/functional.py CORE_SOURCE OUR_BITCOIND OUR_BITCOIN_CLI [TEST]... [-- ARGUMENT...]

The tests aren't changed, but three things around them are, because they look at how Bitcoin Core works
inside and not at what it does:

- Our files have other names, so the chain that the tests start from is prepared here, and the tests that
  copy or delete the coins do it with our files.
- What Bitcoin Core writes in its log isn't checked. `--log-lines` counts how many of those checks
  each test skipped.
- We don't use SQLite, so the errors that start with its name are looked for without it.

Without test names, it runs all of the ones in PASSING.
"""
import concurrent.futures, os, re, shutil, subprocess, sys, tempfile, time

CORE, NODE, CLI = (os.path.abspath(a) for a in sys.argv[1:4])
REST = sys.argv[4:]
EXTRA = REST[REST.index("--") + 1:] if "--" in REST else []
NAMES = REST[:REST.index("--")] if "--" in REST else REST

COMPONENTS = "ENABLE_CLI=true\nENABLE_WALLET=true\nENABLE_BITCOIND=true\n" + "\n".join(name + "=false" for name in """
BUILD_BENCH BUILD_BITCOIN_TX ENABLE_BITCOIN_UTIL ENABLE_BITCOIN_CHAINSTATE ENABLE_WALLET_TOOL ENABLE_FUZZ_BINARY
ENABLE_ZMQ ENABLE_EMBEDDED_ASMAP ENABLE_EXTERNAL_SIGNER ENABLE_USDT_TRACEPOINTS ENABLE_IPC BUILD_GUI
""".split())

PASSING = """
rpc_getchaintips rpc_invalidateblock rpc_preciousblock rpc_packages rpc_orphans rpc_deprecated rpc_uptime rpc_txoutproof
mempool_accept mempool_accept_wtxid mempool_cluster mempool_datacarrier mempool_dust mempool_ephemeral_dust mempool_expiry mempool_limit mempool_package_limits mempool_package_rbf mempool_packages mempool_reorg mempool_resurrect mempool_sigoplimit mempool_spend_coinbase mempool_truc mempool_unbroadcast mempool_updatefromblock
mining_getblocktemplate_longpoll mining_prioritisetransaction mining_template_verification
feature_bip68_sequence feature_block feature_chain_tiebreaks feature_cltv feature_csv_activation feature_dersig feature_framework_testshell feature_maxtipage feature_minchainwork feature_rbf feature_shutdown feature_uacomment
p2p_1p1c_network p2p_addr_relay p2p_block_sync p2p_blocksonly p2p_compactblocks p2p_feefilter p2p_getdata p2p_ibd_stalling p2p_ibd_txrelay p2p_invalid_block p2p_invalid_locator p2p_invalid_messages p2p_invalid_tx p2p_leak p2p_leak_tx p2p_mutated_blocks p2p_nobloomfilter_messages p2p_opportunistic_1p1c p2p_orphan_handling p2p_outbound_eviction p2p_ping p2p_segwit p2p_unrequested_blocks
interface_rpc
rpc_createmultisig rpc_deriveaddresses rpc_getdescriptorinfo rpc_psbt rpc_scantxoutset rpc_signmessagewithprivkey rpc_signrawtransactionwithkey
wallet_abandonconflict wallet_address_types wallet_anchor wallet_avoid_mixing_output_types wallet_avoidreuse wallet_balance wallet_blank wallet_bumpfee wallet_change_address wallet_coinbase_category wallet_conflicts wallet_create_tx wallet_createwallet wallet_createwalletdescriptor wallet_deprecated_rbf wallet_derivehdkey wallet_disable wallet_encryption wallet_fallbackfee wallet_fast_rescan wallet_fundrawtransaction wallet_gethdkeys wallet_groups wallet_hd wallet_importprunedfunds wallet_keypool wallet_keypool_topup wallet_labels wallet_listreceivedby wallet_listsinceblock wallet_listtransactions wallet_multisig_descriptor_psbt wallet_orphanedreward wallet_reorgsrestore wallet_rescan_unconfirmed wallet_resendwallettransactions wallet_send wallet_sendall wallet_sendmany wallet_signmessagewithaddress wallet_signrawtransactionwithwallet wallet_simulaterawtx wallet_spend_unconfirmed wallet_startup wallet_taproot wallet_timelock wallet_transactiontime_rescan wallet_txn_clone wallet_txn_doublespend wallet_v3_txs
feature_assumevalid feature_fastprune feature_prune_stale_fork feature_reindex feature_reindex_readonly p2p_node_network_limited wallet_reindex wallet_basic wallet_backup
""".split()

# Runs in the test's own process, before it.
PATCH = '''
import contextlib, fcntl, os, pathlib, runpy, shutil, sys, time
sys.path.insert(0, sys.argv[1])
script = sys.argv[2]
sys.argv = [script] + sys.argv[3:]
from test_framework import test_framework as tf, test_node as tn, util
from test_framework.test_node import TestNode
skipped = []

@contextlib.contextmanager
def assert_debug_log(self, expected_msgs, unexpected_msgs=None, timeout=2, **kw):
    skipped.append(expected_msgs)
    yield

@contextlib.contextmanager
def busy_wait_for_debug_log(self, expected_msgs, timeout=60):
    skipped.append(expected_msgs)
    yield
    # The test wants to go on when the node has done something.
    time.sleep(1)

TestNode.assert_debug_log = assert_debug_log
# This node doesn't scramble its files.
TestNode.read_xor_key = lambda self: bytes(8)
TestNode.busy_wait_for_debug_log = busy_wait_for_debug_log

_assert_start_raises_init_error = TestNode.assert_start_raises_init_error

def assert_start_raises_init_error(self, extra_args=None, expected_msg=None, *args, **kw):
    if isinstance(expected_msg, str):
        expected_msg = expected_msg.replace("SQLiteDatabase: ", "")
    return _assert_start_raises_init_error(self, extra_args, expected_msg, *args, **kw)

TestNode.assert_start_raises_init_error = assert_start_raises_init_error

def _initialize_chain(self):
    # Only the first test that gets here makes the chain.
    with open(self.options.cachedir + ".lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        _make_cache(self)
    for i in range(self.num_nodes):
        shutil.copytree(util.get_datadir_path(self.options.cachedir, 0), util.get_datadir_path(self.options.tmpdir, i))
        tf.initialize_datadir(self.options.tmpdir, i, self.chain, self.disable_autoconnect)

def _make_cache(self):
    cache = util.get_datadir_path(self.options.cachedir, 0)
    if not os.path.isdir(cache):
        tf.initialize_datadir(self.options.cachedir, 0, self.chain, self.disable_autoconnect)
        self.nodes.append(TestNode(0, cache, chain=self.chain, extra_conf=["bind=127.0.0.1"], extra_args=[],
            rpchost=None, timewait=self.rpc_timeout, timeout_factor=self.options.timeout_factor,
            binaries=self.get_binaries(), coverage_dir=None, cwd=self.options.tmpdir, uses_wallet=self.uses_wallet))
        self.start_node(0)
        node = self.nodes[0]
        node.wait_for_rpc_connection()
        node.setmocktime(node.getblockheader(node.getbestblockhash())["time"])
        addresses = [k.address for k in TestNode.PRIV_KEYS][:3] + [tf.create_deterministic_address_bcrt1_p2tr_op_true()[0]]
        for i in range(8):
            self.generatetoaddress(node, nblocks=25 if i != 7 else 24, address=addresses[i % 4])
        self.stop_nodes()
        self.nodes = []
        for entry in (cache / self.chain).iterdir():
            if entry.name == "wallets":
                shutil.rmtree(entry)
            elif entry.name not in ("blocks", "state"):
                entry.unlink()

tf.BitcoinTestFramework._initialize_chain = _initialize_chain

_cleanup_folder = tf.BitcoinTestFramework.cleanup_folder
# This node keeps the coins in another folder.
def cleanup_folder(self, path):
    path = pathlib.Path(path)
    if path.name == "chainstate":
        for part in path.parent.glob("state*"):
            shutil.rmtree(part) if part.is_dir() else part.unlink()
    else:
        _cleanup_folder(self, path)

tf.BitcoinTestFramework.cleanup_folder = cleanup_folder

_copytree = shutil.copytree

def copytree(source, target, *args, **kw):
    source, target = pathlib.Path(source), pathlib.Path(target)
    if source.name != "chainstate":
        return _copytree(source, target, *args, **kw)
    for part in source.parent.glob("state*"):
        (_copytree if part.is_dir() else shutil.copyfile)(part, target.parent / part.name)

shutil.copytree = copytree
try:
    runpy.run_path(script, run_name="__main__")
finally:
    print(f"LOG CHECKS SKIPPED: {len(skipped)}")
'''


def run(name, root, seed):
    script = os.path.join(CORE, "test/functional", name if name.endswith(".py") else name + ".py")
    env = dict(os.environ, BITCOIND=NODE, BITCOINCLI=CLI, PYTHONDONTWRITEBYTECODE="1")
    label = re.sub(r"\W+", "_", name)
    started = time.time()
    try:
        done = subprocess.run(
            [sys.executable, "-c", PATCH, os.path.join(CORE, "test/functional"), script,
             f"--configfile={root}/config.ini", f"--cachedir={root}/cache", f"--tmpdir={root}/{label}",
             f"--portseed={seed}", *EXTRA],
            env=env, capture_output=True, text=True, timeout=int(os.environ.get("TEST_TIMEOUT", "1200")))
        output, code = done.stdout + done.stderr, done.returncode
    except subprocess.TimeoutExpired as e:
        output, code = (e.stdout or b"").decode() + "\nTIMEOUT", 1
    lines = re.search(r"LOG CHECKS SKIPPED: (\d+)", output)
    result = {0: "ok", 77: "skipped"}.get(code, "FAILED")
    print(f"{result:8}{name:45}{time.time() - started:6.0f} s  {lines[1] if lines else '?'} log checks not done", flush=True)
    if result == "FAILED":
        path = os.path.join(root, label + ".txt")
        with open(path, "w") as f:
            f.write(output)
        # The last line of our own test file in the trace, and the error.
        lines = output.splitlines()
        where = [k for k, l in enumerate(lines) if f'File "{script}"' in l]
        errors = [l for l in lines if re.match(r"[\w.]*(Error|Exception)\b|TIMEOUT", l)]
        for line in (lines[where[-1]:where[-1] + 2] if where else []) + errors[-1:]:
            print("        " + line.strip()[:230])
        print("        " + path, flush=True)
    return result


def main():
    root = tempfile.mkdtemp(prefix="functional-")
    with open(os.path.join(root, "config.ini"), "w") as f:
        f.write(f"""[environment]
CLIENT_NAME=Bitcoin Blood
CLIENT_BUGREPORT=https://github.com/bitcoin/bitcoin/issues
SRCDIR={CORE}
BUILDDIR={root}
EXEEXT=
RPCAUTH={CORE}/share/rpcauth/rpcauth.py
[components]
{COMPONENTS}
""")
    names = NAMES or PASSING
    # The first one prepares the chain that the rest copy.
    results = [run(names[0], root, 1)]
    with concurrent.futures.ThreadPoolExecutor(int(os.environ.get("JOBS", "3"))) as pool:
        results += pool.map(lambda k: run(names[k], root, k + 1), range(1, len(names)))
    print(f"{results.count('ok')} passed, {results.count('FAILED')} failed, {results.count('skipped')} skipped")
    if "FAILED" not in results:
        shutil.rmtree(root)
    sys.exit("FAILED" in results)


main()
