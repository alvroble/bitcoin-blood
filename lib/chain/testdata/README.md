# Test data

Everything here comes from Bitcoin Core v32.2 (MIT license, copyright The Bitcoin Core developers).

| File | Contents | Source in Bitcoin Core |
|---|---|---|
| `feature_block.tsv` | 230 blocks, good and bad, with several reorganisations | `test/functional/feature_block.py` |
| `feature_csv_activation.tsv` | Blocks with absolute and relative lock times, before and after BIP68 | `test/functional/feature_csv_activation.py` |

`tools/gen-chain-vectors.py` builds the files and explains their format. It leaves out the last part of
`feature_block.py`, a reorganisation of 1088 full blocks, because it takes 4 GB.
