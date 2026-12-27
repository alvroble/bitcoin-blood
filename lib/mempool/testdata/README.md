# `mempool` test data

`verdicts.tsv` is what a real Bitcoin Core v32.2 answered, on regtest, to random transactions.
`tools/gen-mempool-vectors.py` makes it (seed 21, 260 steps). Each line is a step, with its columns separated
by tabs:

| Step | Columns |
| --- | --- |
| `time` | the time, in seconds |
| `block` | the block in hexadecimal and the tip after it |
| `invalid` | the block that is declared invalid |
| `tx` | the transaction, and `ok fee size` or why it was rejected |
| `test` | several transactions that are tested together, and the result of each one |
| `package` | a package, its result and the result of each transaction |
| `delta` | a transaction and what is added to its fee |
| `pool` | how many transactions there are, and a hash of their ids with the fee and weight of their chunk |
| `fee` | a target and the fees estimated for it |
| `estimates` | the hash of the file of estimates when closing |

To test with others: `MEMPOOL_VERDICTS=/path/others.tsv blood test lib/mempool`. With `FULL=1`, the generator
also writes the whole list in each `pool`.

Two things can differ without being an error, always after blocks are removed. Bitcoin Core doesn't always
find the best order of a large cluster right away, and this project always looks for the best one. And if the
transactions that come back leave a cluster that is too large, which ones are evicted depends on that order.
