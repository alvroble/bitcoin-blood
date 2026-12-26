# Test data

Everything here comes from Bitcoin Core v32.2 (MIT license, copyright The Bitcoin Core developers).
`tools/gen-script-vectors.py` builds the files.

| File | Contents | Source in Bitcoin Core |
|---|---|---|
| `script_tests.tsv` | 1237 pairs of scripts, with the error each must give | `src/test/data/script_tests.json` |
| `tx_tests.tsv` | 121 valid and 84 invalid transactions, with their flags | `src/test/data/tx_valid.json` and `tx_invalid.json` |
| `sighash.tsv` | 500 legacy signature hashes | `src/test/data/sighash.json` |
| `bip341_trees.tsv`, `bip341_spends.tsv` | BIP341's own vectors | `src/test/data/bip341_wallet_vectors.json` |
| `taproot_spends.tsv` | 5468 spends, good and broken, most of them Taproot | `test/functional/feature_taproot.py`, run without a node and with a fixed seed |
| `signet_blocks.tsv` | The first 10 signet blocks | `test/functional/feature_signet.py` |

The 9 `BADTX` cases of `tx_invalid.json` are in `lib/bitcoin/testdata`, because they break rules that
don't need scripts.
