# kv

The ordered key/value store that comes with Blood (`pkg/kv` at tag `v0.0.24`, commit
`41b020de0f8213cccfbd1d538d937ca0eb4b9c1a`), with some changes to validate blocks faster. It's under the MIT
licence in `LICENSE`, by its own authors. Upstream's README describes the format and the guarantees, which are the
same here: either version opens what the other one wrote.

What is different:

- `lookup.blood`: `KvDb.look_up` only reads the handle, so many threads can look keys up at once.
- `merge_wide.blood`: `compact_step` splits what it merges by key, and merges the parts in many threads. It now needs
  `std.tasks.Tasks`.
- No table is compressed. Upstream uses Zstd from level 3 on. Coins are mostly hashes and keys, so it saved little,
  and it was over half of the time of a merge.
- New tables are read through memory maps from the start, not only after `remap_tables`. Upstream asks the system for
  each step of each search until then.
- Making the index of a table in memory happens once for each table, not again for all of them after every merge.

Upstream's tests aren't copied here. 178 of its 182 tests pass with these changes. The other 4 damage a table on a
simulated disk while it's open, and expect the next read to notice. A memory map of that disk is a copy, so it can't.
With `open_mapped_backing` doing what `open_pread_backing` does, all 182 pass.
