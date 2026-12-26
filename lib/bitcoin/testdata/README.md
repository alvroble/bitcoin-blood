# Test data

Everything here comes from Bitcoin Core v32.2 (MIT license, copyright The Bitcoin Core developers).

| File | Contents | Source in Bitcoin Core |
|---|---|---|
| `txs.tsv` | 714 transactions | `src/test/data/tx_valid.json`, `tx_invalid.json` and `sighash.json` |
| `blocks.tsv` | 10 testnet3 blocks and 104 regtest blocks | `src/test/data/blockfilters.json` and `test/functional/data/rpc_getblockstats.json` |
| `block413567.raw` | One mainnet block | `src/bench/data/block413567.raw` |

`tools/gen-vectors.py` builds the files. It works out the expected ids, Merkle roots and weights with
Bitcoin Core's own Python test framework, so they don't depend on the code under test.
