#!/bin/sh
# Downloads and checks a public network from the first block, and compares the result with what Bitcoin Core
# v32.2 has in src/kernel/chainparams.cpp: the hash of a block and the hash of every unspent output after it.
# Can be stopped and started again.
#
#     tools/sync-test.sh signet|testnet4|main [DATADIR] [-OPTION=VALUE]...
#
# The options go to the node, for example -prune=550 to need less space or -dbcache=4000 to go faster.
set -eu
cd "$(dirname "$0")/.."
chain=${1:-}
dir=${2:-$HOME/.bitcoin-blood}
case $chain in
signet)
    height=320000 hash=0000000740ae66b284da84387dcfa14d7b1385b0bad482005ba4e770ea6c4b95
    coins=1aaf72ecb376cc16957fbb8d5d406bfd6e3165510e2fc83879b6d14cd20b4462 ;;
testnet4)
    height=150000 hash=0000000000d9877342754dea8ec1eb24631517d38e3443c370465ee53a8b7434
    coins=ca068cae50679d7c947454bbe4f0e6aeec1fbe2c6c2735a08bb988623649f950 ;;
main)
    height=965000 hash=00000000000000000001595977e6000ce56129f5c9b4073e31ccc30b90b97da9
    coins=4a8d794337118c0c615b574f817c7306c687584a537184b8d233df42bf477ec2 ;;
*) echo "usage: tools/sync-test.sh signet|testnet4|main [DATADIR] [-OPTION=VALUE]..." >&2; exit 2 ;;
esac
shift
if [ $# -gt 0 ]; then shift; fi
mkdir -p "$dir"
blood build bitcoind.main --release -o "$dir/bitcoind"
blood build cli.main --release -o "$dir/bitcoin-cli"
# `-listen=0`: it only needs outgoing connections. `-assumevalid=0`: every script has to pass.
"$dir/bitcoind" -chain="$chain" -datadir="$dir" -listen=0 -assumevalid=0 -stopatheight="$height" "$@" 2>&1 | tee -a "$dir/$chain.log"
if ! tail -n 5 "$dir/$chain.log" | grep -q "block $height is $hash"; then
    echo "NOT DONE: $chain didn't reach the expected block. Run it again to go on." >&2
    exit 1
fi
echo "OK: $chain matches Bitcoin Core at height $height. Now the unspent outputs."

ask() { "$dir/bitcoin-cli" -chain="$chain" -datadir="$dir" -rpcwait -rpcclienttimeout=0 "$@"; }
# Without connections, so that the chain stays where it is.
"$dir/bitcoind" -chain="$chain" -datadir="$dir" -listen=0 -connect=0 "$@" >>"$dir/$chain.log" 2>&1 &
extra=
if [ "$(ask getblockcount)" -gt "$height" ]; then
    # It got a few more blocks before it stopped.
    extra=$(ask getblockhash $((height + 1)))
    ask invalidateblock "$extra"
fi
found=$(ask gettxoutsetinfo hash_serialized_3 | sed -n 's/.*"hash_serialized_3": "\([0-9a-f]*\)".*/\1/p')
if [ -n "$extra" ]; then ask reconsiderblock "$extra"; fi
ask stop >/dev/null
wait
if [ "$found" = "$coins" ]; then
    echo "OK: the unspent outputs of $chain match Bitcoin Core at height $height"
else
    echo "WRONG: the hash of the unspent outputs is $found, not $coins" >&2
    exit 1
fi
