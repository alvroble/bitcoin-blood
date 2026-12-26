#!/usr/bin/env python3
"""Builds lib/p2p/testdata from a Bitcoin Core checkout.

    python3 tools/gen-p2p-vectors.py /path/to/bitcoin

`bip324.tsv` has the vectors of `src/test/bip324_tests.cpp`, one packet per row: how many packets go before
it, our secret key, our public key, theirs, whether we are the initiator, the contents, how many times they
repeat, the AAD, whether to ignore the packet, both terminators, the session id, and the encrypted packet or
only its end.

`messages.tsv` has a command and its payload, as the Python node of the functional tests writes them.
"""
import re
import sys
from pathlib import Path

core = Path(sys.argv[1]).resolve()
out = Path(__file__).resolve().parent.parent / "lib/p2p/testdata"
out.mkdir(exist_ok=True)
sys.path.insert(0, str(core / "test/functional"))
from test_framework import messages as m  # noqa: E402

source = (core / "src/test/bip324_tests.cpp").read_text()
source = source[source.index("packet_test_vectors") :]
rows = []
for call in re.findall(r"^    TestBIP324PacketVector\((.*?)\);", source, re.S | re.M):
    fields = [field.strip().strip('"') for field in call.split(",")]
    assert len(fields) == 14, fields
    rows.append("\t".join(fields))
assert rows
(out / "bip324.tsv").write_text("\n".join(rows) + "\n")


def address(ip, services, net=m.CAddress.NET_IPV4):
    a = m.CAddress()
    a.time, a.nServices, a.net, a.ip, a.port = 1_700_000_000, services, net, ip, 38333
    return a


hashes = [int.from_bytes(bytes([i]) * 32, "little") for i in range(1, 4)]
version = m.msg_version()
version.nVersion, version.nServices, version.nTime = 70016, 0xC09, 1_700_000_000
version.addrTo.ip, version.addrTo.port = "1.2.3.4", 8333
version.addrTo.nServices, version.addrFrom.nServices = 0, 0xC09
version.nNonce, version.strSubVer, version.nStartingHeight, version.relay = 2**63 + 5, "/test:1.0/", 900_000, 0

addr = m.msg_addr()
addr.addrs = [address("8.8.4.4", 9), address("1.2.3.4", 0xC09)]
addrv2 = m.msg_addrv2()
addrv2.addrs = [
    address("8.8.4.4", 9),
    address("2a01:4f8::1", 2**40, m.CAddress.NET_IPV6),
    address("pg6mmjiyjmcrsslvykfwnntlaru7p5svn6y2ymmju6nubxndf4pscryd.onion", 9, m.CAddress.NET_TORV3),
]
locator = m.CBlockLocator()
locator.vHave = hashes[:2]
getheaders = m.msg_getheaders()
getheaders.locator, getheaders.hashstop = locator, hashes[2]
header = m.CBlockHeader()
header.nVersion, header.hashPrevBlock, header.hashMerkleRoot = 0x20000000, hashes[0], hashes[1]
header.nTime, header.nBits, header.nNonce = 1_700_000_000, 0x1D00FFFF, 7
inventory = [m.CInv(m.MSG_WITNESS_FLAG | m.MSG_BLOCK, hashes[0]), m.CInv(m.MSG_TX, hashes[1])]

rows = []
for message in [
    version, addr, addrv2, getheaders, m.msg_headers([header] * 2),
    m.msg_inv(inventory), m.msg_getdata(inventory), m.msg_ping(2**64 - 2),
]:
    # The sender's own address, which Bitcoin Core leaves as zeros.
    payload = message.serialize().hex().replace("ffff" + "0" * 8, "0" * 12)
    rows.append(f"{message.msgtype.decode()}\t{payload}")
(out / "messages.tsv").write_text("\n".join(rows) + "\n")
