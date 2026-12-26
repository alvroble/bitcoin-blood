/* Builds libsecp256k1 as part of this file and wraps the four checks that Bitcoin needs.
 *
 * The wrappers use libsecp256k1's static context, which is enough to verify, so Blood holds no C
 * pointers. Each returns 1 for yes and 0 for no. The caller has checked every length. */

#define ENABLE_MODULE_EXTRAKEYS 1
#define ENABLE_MODULE_SCHNORRSIG 1

#include "vendor/secp256k1/src/secp256k1.c"
#include "vendor/secp256k1/src/precomputed_ecmult.c"
#include "vendor/secp256k1/src/precomputed_ecmult_gen.c"

/* libsecp256k1 asks for this before the first use of the static context. It aborts if the library
 * was built wrong for this machine. */
__attribute__((constructor)) static void bitcoin_blood_selftest(void) { secp256k1_selftest(); }

int bitcoin_blood_ecdsa_verify(const unsigned char *sig64, const unsigned char *hash32,
                               const unsigned char *key, size_t key_len) {
    secp256k1_ecdsa_signature sig;
    secp256k1_pubkey pubkey;
    if (!secp256k1_ec_pubkey_parse(secp256k1_context_static, &pubkey, key, key_len)) return 0;
    if (!secp256k1_ecdsa_signature_parse_compact(secp256k1_context_static, &sig, sig64)) return 0;
    /* libsecp256k1 only accepts low S, but Bitcoin's consensus rules allow high S too. */
    secp256k1_ecdsa_signature_normalize(secp256k1_context_static, &sig, &sig);
    return secp256k1_ecdsa_verify(secp256k1_context_static, &sig, hash32, &pubkey);
}

int bitcoin_blood_ecdsa_is_low_s(const unsigned char *sig64) {
    secp256k1_ecdsa_signature sig;
    /* A value over the curve order counts as zero, as in Bitcoin Core. */
    if (!secp256k1_ecdsa_signature_parse_compact(secp256k1_context_static, &sig, sig64)) return 1;
    return !secp256k1_ecdsa_signature_normalize(secp256k1_context_static, NULL, &sig);
}

int bitcoin_blood_schnorr_verify(const unsigned char *sig64, const unsigned char *hash32,
                                 const unsigned char *key32) {
    secp256k1_xonly_pubkey pubkey;
    if (!secp256k1_xonly_pubkey_parse(secp256k1_context_static, &pubkey, key32)) return 0;
    return secp256k1_schnorrsig_verify(secp256k1_context_static, sig64, hash32, 32, &pubkey);
}

int bitcoin_blood_tweak_check(const unsigned char *output32, int parity,
                              const unsigned char *internal32, const unsigned char *tweak32) {
    secp256k1_xonly_pubkey internal;
    if (!secp256k1_xonly_pubkey_parse(secp256k1_context_static, &internal, internal32)) return 0;
    return secp256k1_xonly_pubkey_tweak_add_check(secp256k1_context_static, output32, parity,
                                                  &internal, tweak32);
}
