# bitcoin-blood

A port of Bitcoin to [Blood](https://github.com/anomalyco/blood). The goal is a node that validates the
Bitcoin chain with the same rules as Bitcoin Core. The reference is Bitcoin Core v32.2.

> **Don't use it with real money.** Blood is in pre-alpha, its cryptography isn't audited, and nobody
> has reviewed this project.

## Status

| Phase | Contents | Status |
|---|---|---|
| 1 | Formats, hashes, Merkle trees, proof of work and the rules that don't depend on the chain | Done |
| 2 | Script and signatures (ECDSA, Schnorr, SegWit and Taproot) | Done |
| 3 | Chain state: headers, UTXO set, reorganizations and disk | Done |
| 4 | P2P network and initial sync | Done |
| 5 | Mempool and relay | Done |
| 6 | RPC and mining | Done |
| 7 | Wallet: keys, descriptors, PSBT, coin selection and signing | Done, without miniscript or MuSig2 |
| 8 | Mainnet: performance, pruning, reindexing and fuzzing against Bitcoin Core | Done |

Signatures are checked with `libsecp256k1`, the same C library that Bitcoin Core uses. Its code is in
`lib/secp/vendor`, so there's nothing to install. Everything else is written in Blood.
The database in `lib/kv` is the one that comes with Blood, with some changes.

## Usage

You need Blood 0.0.24 and Clang 16 or later.

```sh
blood test
blood build btc_inspect.main -o btc-inspect
./btc-inspect genesis
./btc-inspect block lib/bitcoin/testdata/block413567.raw
```

### Start the node

```sh
blood build bitcoind.main --release -o bitcoind
./bitcoind -chain=signet
```

`./bitcoind -help` shows the options, which have the same names as in Bitcoin Core. The data goes in
`~/.bitcoin-blood`. Press Ctrl+C to stop it.

The node finds peers, downloads the chain, validates it and serves it to other nodes. Once it's up to date,
it also keeps and relays transactions.

It checks scripts on every core (`-par` limits them). Like Bitcoin Core, it skips the scripts of blocks that
are buried deep under one that this version takes as good. `-assumevalid=0` checks them all.

- `-prune=MIB` deletes the oldest blocks when they take more than that size, which is at least 550.
- `-reindex` rebuilds the database from the stored blocks, in case it gets damaged. If some blocks were
  deleted, it downloads them again. `-reindex-chainstate` only rebuilds the set of unspent outputs.
- `-txindex` stores where each transaction is. It can't be used with pruning.

### Give it commands

```sh
blood build cli.main --release -o bitcoin-cli
./bitcoin-cli -chain=signet getblockchaininfo
./bitcoin-cli -chain=signet help
```

The node takes commands through the same JSON-RPC as Bitcoin Core, only from the same computer unless
`-rpcbind` says otherwise. They look up blocks, transactions, the mempool and the network, send transactions
and mine blocks (`getblocktemplate`, `submitblock` and, on regtest, `generatetoaddress`).

There are no block filters, `muhash`, ban list, REST interface, proxies or ZMQ.

### The wallet

```sh
./bitcoin-cli -chain=signet createwallet mine
./bitcoin-cli -chain=signet getnewaddress
./bitcoin-cli -chain=signet sendtoaddress ADDRESS 0.01
```

It works with descriptors, like Bitcoin Core's wallets: the four types of address, multisig, PSBT, fee
bumping, encrypted wallets and backups. It's stored in `wallets/` in a format of its own.

What it doesn't do, or does differently:

- It doesn't understand miniscript or MuSig2.
- It can't open Bitcoin Core's wallet files, and Bitcoin Core can't open its own. To move from one to the
  other, use `listdescriptors` and `importdescriptors`.
- Rescanning the chain for old payments stops the node until it's done.
- Encryption uses scrypt and AES-GCM from Blood's standard library, which aren't audited.

### Sync a public network

This downloads and validates a network from the first block, with every script checked. It needs a computer
that can reach the Bitcoin network. **Signet, testnet4 and mainnet passed** on 2026-12-27 and 28, on a MacBook
Air (M1, 16 GB): the block hash and the unspent outputs are the same as Bitcoin Core's.

| Network | Up to block | Time | Space used |
|---|---|---|---|
| signet | 320000 | 51 minutes | 24 GB |
| testnet4 | 150000 | 37 minutes | 14 GB |
| mainnet, with `-prune=550` | 965000 | 31 hours | 12 GB, and about 770 GB of download |

```sh
tools/sync-test.sh signet /path/with/space
tools/sync-test.sh testnet4 /path/with/space
tools/sync-test.sh main /path/with/space -dbcache=4000
```

| Network | Final height | Space, from Bitcoin Core's estimates | Outgoing port |
|---|---|---|---|
| signet | 320000 | about 30 GB | 38333 |
| testnet4 | 150000 | about 33 GB | 48333 |
| mainnet | 965000 | about 910 GB | 8333 |

At the end it compares the hash of the last block and the hash of all the unspent outputs with Bitcoin
Core's, and prints `OK` for each one that matches. You can stop it and start it again: it goes on from where
it was. With `-prune=550` at the end of the command it takes much less space.

Those times are from before validation used many threads for more than scripts, so they should be shorter now.

### Speed

```sh
blood build bench.main --release -o chainbench
./chainbench make chain.bin 200 45
tools/compare-speed.py chain.bin /path/to/bitcoin-cli ./bitcoind /path/to/bitcoin-32.2/bin/bitcoind
```

Makes a regtest chain of full blocks and measures how long each node takes to validate it with `-reindex` and
`-assumevalid=0`. On 2026-12-28, on a virtual machine with 4 cores, with Bitcoin Core built with `-O2`:

| Chain | `-dbcache` | This node | Bitcoin Core v32.2 |
|---|---|---|---|
| `200 45`: 1.35 million coins, which fit in the cache | 450 | 12.4 s | 15.6 s |
| `80 700`: 21 million coins, which don't | 300 | 33.9 s | 71.2 s |

Take it as a sign that the two are close, not as a ranking. It's one computer, and all the payments are alike:
two P2WPKH inputs and two outputs. It says nothing about mainnet, where nobody has compared them yet.

### Test against Bitcoin Core

```sh
tools/interop-regtest.py ./bitcoind /path/to/bitcoin-32.2/bin
```

Puts this node between two Bitcoin Core nodes on regtest and checks that blocks and transactions go from one
to the other. Then it pays with the wallet from each type of address and checks that Bitcoin Core accepts
what it signs.

```sh
tools/functional.py /path/to/bitcoin/source ./bitcoind ./bitcoin-cli
```

Runs Bitcoin Core's functional tests against this node, without changing the tests. With no other arguments
it runs the ones that pass, which are in the list `PASSING`. What those tests look for in Bitcoin Core's log
isn't checked, and the tool says how many times that happens in each one.

```sh
tools/fuzz-scripts.py /path/to/bitcoin/source /path/to/its/build
tools/fuzz-blocks.py /path/to/bitcoin/source ./bitcoind /path/to/bitcoin-32.2/bin/bitcoind
```

They make up random cases and compare what this project and Bitcoin Core say. The first one tries scripts and
transactions, and expects the same error for each. The second one gives two nodes the same blocks, good and
bad, with reorganizations and forced stops of ours. With `--prune` it also deletes old blocks.

## Structure

| Path | Contents |
|---|---|
| `lib/bitcoin` | Types and consensus rules. Pure code, with no access to files or the network |
| `lib/secp` | Signatures with `libsecp256k1` |
| `lib/script` | Script interpreter, signature hashes, SegWit, Taproot and signet block signatures |
| `lib/chain` | Block tree, best chain and unspent outputs, stored on disk |
| `lib/kv` | The database: Blood's own, changed to use many threads |
| `lib/mempool` | Unconfirmed transactions: policy, replacement, packages, ordering and fee estimation |
| `lib/p2p` | Network protocol, BIP324 encryption, address book, blocks, transactions and connections |
| `lib/address` | Addresses: base58 and bech32 |
| `lib/keys` | Key derivation (BIP32) and WIF keys |
| `lib/descriptor` | Output descriptors |
| `lib/signer` | Transaction signing and PSBT |
| `lib/wallet` | Wallet: coins, history, coin selection, encryption and file |
| `lib/mining` | Block templates |
| `lib/config` | Options from the command line and the configuration file |
| `lib/rpc` | HTTP and JSON-RPC server, and its methods |
| `apps/bitcoind` | The node |
| `apps/bitcoin-cli` | Gives commands to the node |
| `apps/btc-inspect` | Decodes and checks a block or a transaction |
| `apps/bench` | Makes chains to measure how fast blocks are validated |
| `apps/verdict` | Gives its verdict on the cases of `tools/fuzz-scripts.py` |
| `tools/` | Makes the test data from Bitcoin Core and compares the two |
