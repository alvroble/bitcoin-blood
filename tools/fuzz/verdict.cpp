// What Bitcoin Core says about each line of a file. `apps/verdict` answers the same for this project, and
// `tools/fuzz-scripts.py` builds this program and compares both.
#include <consensus/tx_check.h>
#include <consensus/validation.h>
#include <policy/policy.h>
#include <primitives/transaction.h>
#include <script/interpreter.h>
#include <script/script_error.h>
#include <streams.h>
#include <util/strencodings.h>
#include <util/translation.h>

#include <fstream>
#include <iostream>
#include <sstream>

const TranslateFn G_TRANSLATION_FUN{nullptr};

// In the order of lib/script/flags.blood.
static const script_verify_flag_name FLAGS[] = {
    SCRIPT_VERIFY_P2SH, SCRIPT_VERIFY_STRICTENC, SCRIPT_VERIFY_DERSIG, SCRIPT_VERIFY_LOW_S, SCRIPT_VERIFY_NULLDUMMY,
    SCRIPT_VERIFY_SIGPUSHONLY, SCRIPT_VERIFY_MINIMALDATA, SCRIPT_VERIFY_DISCOURAGE_UPGRADABLE_NOPS,
    SCRIPT_VERIFY_CLEANSTACK, SCRIPT_VERIFY_CHECKLOCKTIMEVERIFY, SCRIPT_VERIFY_CHECKSEQUENCEVERIFY,
    SCRIPT_VERIFY_WITNESS, SCRIPT_VERIFY_DISCOURAGE_UPGRADABLE_WITNESS_PROGRAM, SCRIPT_VERIFY_MINIMALIF,
    SCRIPT_VERIFY_NULLFAIL, SCRIPT_VERIFY_WITNESS_PUBKEYTYPE, SCRIPT_VERIFY_CONST_SCRIPTCODE, SCRIPT_VERIFY_TAPROOT,
    SCRIPT_VERIFY_DISCOURAGE_UPGRADABLE_TAPROOT_VERSION, SCRIPT_VERIFY_DISCOURAGE_OP_SUCCESS,
    SCRIPT_VERIFY_DISCOURAGE_UPGRADABLE_PUBKEYTYPE};

static std::optional<CTransaction> Decode(const std::string& hex)
{
    try {
        DataStream in{ParseHex(hex)};
        CTransaction tx{deserialize, TX_WITH_WITNESS, in};
        if (!in.empty()) return std::nullopt;
        return tx;
    } catch (const std::exception&) {
        return std::nullopt;
    }
}

/** The outputs that a transaction spends, each as AMOUNT:SCRIPT and a comma. */
static std::vector<CTxOut> Outputs(const std::string& text)
{
    std::vector<CTxOut> out;
    std::istringstream in{text};
    for (std::string item; std::getline(in, item, ',');) {
        const auto colon = item.find(':');
        const auto script = ParseHex(item.substr(colon + 1));
        out.emplace_back(std::stoll(item.substr(0, colon)), CScript(script.begin(), script.end()));
    }
    return out;
}

static unsigned int LegacySigOps(const CTransaction& tx)
{
    unsigned int count = 0;
    for (const auto& in : tx.vin) count += in.scriptSig.GetSigOpCount(false);
    for (const auto& out : tx.vout) count += out.scriptPubKey.GetSigOpCount(false);
    return count;
}

static std::string Verdict(const std::vector<std::string>& row)
{
    const auto tx = Decode(row.at(0));
    if (!tx) return "undecodable";
    if (row.size() == 1) {
        TxValidationState state;
        const bool ok = CheckTransaction(*tx, state);
        return tx->GetHash().ToString() + " " + tx->GetWitnessHash().ToString() + " " + std::to_string(GetTransactionWeight(*tx)) + " " +
               std::to_string(LegacySigOps(*tx)) + " " + (ok ? "ok" : state.GetRejectReason());
    }
    const size_t input = std::stoul(row.at(1));
    const auto bits = std::stoul(row.at(2));
    auto spent = Outputs(row.at(3));
    script_verify_flags flags;
    for (size_t i = 0; i < std::size(FLAGS); ++i) if (bits >> i & 1) flags |= FLAGS[i];
    const CTxOut prevout = spent.at(input);
    PrecomputedTransactionData data;
    data.Init(*tx, std::move(spent));
    ScriptError error;
    const auto& in = tx->vin.at(input);
    const TransactionSignatureChecker checker{&*tx, static_cast<unsigned int>(input), prevout.nValue, data, MissingDataBehavior::ASSERT_FAIL};
    const bool ok = VerifyScript(in.scriptSig, prevout.scriptPubKey, &in.scriptWitness, flags, checker, &error);
    const auto sigops = CountWitnessSigOps(in.scriptSig, prevout.scriptPubKey, in.scriptWitness, script_verify_flags{SCRIPT_VERIFY_P2SH} | SCRIPT_VERIFY_WITNESS);
    return (ok ? "OK" : ScriptErrorString(error)) + " " + std::to_string(sigops);
}

int main(int argc, char** argv)
{
    std::ifstream in{argv[1]};
    for (std::string line; std::getline(in, line);) {
        std::vector<std::string> row;
        std::istringstream cells{line};
        for (std::string cell; std::getline(cells, cell, '\t');) row.push_back(cell);
        std::cout << Verdict(row) << "\n";
    }
}
