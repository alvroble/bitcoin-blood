#!/usr/bin/env python3
"""Turns the cases of Bitcoin Core's descriptor_tests.cpp into lib/descriptor/testdata/descriptors.tsv.

Usage: gen-descriptor-vectors.py <bitcoin source folder>

Columns of the good ones: `ok`, private text, public text, normalized text, `range` or `one`, type or `-`, and the
scripts: `;` after each place and `,` between those of one place. Of the bad ones: `bad`, private, public, error.
Those with musig() or miniscript are left out, because this project has neither.
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TYPES = {"LEGACY": "legacy", "P2SH_SEGWIT": "p2sh-segwit", "BECH32": "bech32", "BECH32M": "bech32m"}
KNOWN = {"pk", "pkh", "wpkh", "combo", "multi", "sortedmulti", "multi_a", "sortedmulti_a", "sh", "wsh", "tr", "rawtr", "raw", "addr", "unused"}


def calls(source, name):
    """The arguments of each call, split at the commas outside of strings and brackets."""
    for match in re.finditer(r"^    " + name + r"\(", source, re.M):
        args, level, start, at, in_text = [], 0, match.end(), match.end(), False
        while True:
            c = source[at]
            if in_text:
                if c == "\\":
                    at += 1
                elif c == '"':
                    in_text = False
            elif c == '"':
                in_text = True
            elif c in "({[":
                level += 1
            elif c in ")}]":
                if level == 0:
                    args.append(source[start:at].strip())
                    break
                level -= 1
            elif c == "," and level == 0:
                args.append(source[start:at].strip())
                start = at + 1
            at += 1
        yield args


def text(arg):
    return "".join(re.findall(r'"((?:[^"\\]|\\.)*)"', arg)).replace("\\'", "'") if '"' in arg else None


def is_ours(descriptor):
    if descriptor.startswith("tr(") and "pkh(" in descriptor:  # That one is miniscript.
        return False
    return "musig" not in descriptor and all(f in KNOWN for f in re.findall(r"([a-z_:0-9]+)\(", descriptor))


def main():
    source = (Path(sys.argv[1]) / "src/test/descriptor_tests.cpp").read_text()
    source = source[source.index("BOOST_AUTO_TEST_CASE(descriptor_test)"):]
    source = re.sub(r"^\s*//.*$", "", source, flags=re.M)
    rows = []
    for a in calls(source, "Check"):
        prv, pub, norm = (text(x) for x in a[:3])
        if None in (prv, pub, norm) or not is_ours(prv) or not is_ours(norm):
            continue
        groups = re.findall(r"\{([^{}]*)\}", a[4])
        scripts = "".join(",".join(re.findall(r'"([0-9a-f]*)"', g)) + ";" for g in groups)
        kind = re.search(r"OutputType::(\w+)", a[5])
        rows.append(["ok", prv, pub, norm, "range" if "RANGE" in a[3] else "one", TYPES[kind[1]] if kind else "-", scripts])
    for a in calls(source, "CheckUnparsable"):
        prv, pub, error = (text(x) for x in a[:3])
        if None in (prv, pub, error) or not is_ours(prv) or not is_ours(pub) or "\t" in prv + pub:
            continue
        rows.append(["bad", prv, pub, error])
    out = ROOT / "lib/descriptor/testdata/descriptors.tsv"
    out.parent.mkdir(exist_ok=True)
    out.write_text("".join("\t".join(r) + "\n" for r in rows))
    print(sum(r[0] == "ok" for r in rows), "good,", sum(r[0] == "bad" for r in rows), "bad")


main()
