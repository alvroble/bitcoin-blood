#!/bin/sh
# Downloads and checks a public test network from the first block, and compares the result with a block
# hash from Bitcoin Core v32.2's src/kernel/chainparams.cpp. Can be stopped and started again.
#
#     tools/sync-test.sh signet|testnet4 [DATADIR]
set -eu
cd "$(dirname "$0")/.."
chain=${1:-}
dir=${2:-$HOME/.bitcoin-blood}
case $chain in
signet) height=320000 hash=0000000740ae66b284da84387dcfa14d7b1385b0bad482005ba4e770ea6c4b95 ;;
testnet4) height=150000 hash=0000000000d9877342754dea8ec1eb24631517d38e3443c370465ee53a8b7434 ;;
*) echo "usage: tools/sync-test.sh signet|testnet4 [DATADIR]" >&2; exit 2 ;;
esac
mkdir -p "$dir"
blood build bitcoind.main --release -o "$dir/bitcoind"
# `-listen=0`: it only needs outgoing connections.
"$dir/bitcoind" -chain="$chain" -datadir="$dir" -listen=0 -stopatheight="$height" 2>&1 | tee -a "$dir/$chain.log"
if tail -n 5 "$dir/$chain.log" | grep -q "block $height is $hash"; then
    echo "OK: $chain matches Bitcoin Core at height $height"
else
    echo "NOT DONE: $chain didn't reach the expected block. Run it again to go on." >&2
    exit 1
fi
