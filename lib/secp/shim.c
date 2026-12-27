/* Builds libsecp256k1 as part of this file and wraps what Bitcoin needs: the checks for scripts, the key
 * exchange of encrypted connections (BIP324), and the keys and signatures of the wallet.
 *
 * Checks use libsecp256k1's static context. What needs a secret key uses `signer`, which is made and
 * randomized when the program starts and doesn't change after that. Unless it says otherwise, each returns
 * 1 for yes and 0 for no. The caller has checked every length. */

#include <unistd.h>
#include <sys/random.h>

#define ENABLE_MODULE_EXTRAKEYS 1
#define ENABLE_MODULE_SCHNORRSIG 1
#define ENABLE_MODULE_ELLSWIFT 1
#define ENABLE_MODULE_RECOVERY 1

#include "vendor/secp256k1/src/secp256k1.c"
#include "vendor/secp256k1/src/precomputed_ecmult.c"
#include "vendor/secp256k1/src/precomputed_ecmult_gen.c"

/* libsecp256k1 asks for this before the first use of the static context. It aborts if the library
 * was built wrong for this machine. */
static secp256k1_context *signer = NULL;

__attribute__((constructor)) static void bitcoin_blood_start(void) {
    unsigned char seed[32];
    secp256k1_selftest();
    signer = secp256k1_context_create(SECP256K1_CONTEXT_NONE);
    /* The seed hides secrets from someone who measures the computer. */
    if (signer == NULL || getentropy(seed, sizeof(seed)) != 0 || !secp256k1_context_randomize(signer, seed)) abort();
    secp256k1_memclear_explicit(seed, sizeof(seed));
}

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

int bitcoin_blood_ellswift_create(unsigned char *out64, const unsigned char *seckey32,
                                  const unsigned char *entropy32) {
    return secp256k1_ellswift_create(signer, out64, seckey32, entropy32);
}

int bitcoin_blood_ellswift_xdh(unsigned char *out32, const unsigned char *initiator64,
                               const unsigned char *responder64, const unsigned char *seckey32,
                               int is_responder) {
    return secp256k1_ellswift_xdh(secp256k1_context_static, out32, initiator64, responder64, seckey32,
                                  is_responder, secp256k1_ellswift_xdh_hash_function_bip324, NULL);
}

/* Writes a key in 33 or 65 bytes. */
static int write_key(unsigned char *out65, const secp256k1_pubkey *key, int compressed) {
    size_t len = compressed ? 33 : 65;
    return secp256k1_ec_pubkey_serialize(secp256k1_context_static, out65, &len, key,
                                         compressed ? SECP256K1_EC_COMPRESSED : SECP256K1_EC_UNCOMPRESSED);
}

int bitcoin_blood_key_read(unsigned char *out65, const unsigned char *key, size_t key_len, int compressed) {
    secp256k1_pubkey pubkey;
    return secp256k1_ec_pubkey_parse(secp256k1_context_static, &pubkey, key, key_len) &&
           write_key(out65, &pubkey, compressed);
}

int bitcoin_blood_key_create(unsigned char *out65, const unsigned char *seckey32, int compressed) {
    secp256k1_pubkey pubkey;
    return secp256k1_ec_pubkey_create(signer, &pubkey, seckey32) && write_key(out65, &pubkey, compressed);
}

int bitcoin_blood_secret_add(unsigned char *seckey32, const unsigned char *tweak32) {
    return secp256k1_ec_seckey_tweak_add(secp256k1_context_static, seckey32, tweak32);
}

int bitcoin_blood_key_add(unsigned char *out65, const unsigned char *key33, const unsigned char *tweak32) {
    secp256k1_pubkey pubkey;
    return secp256k1_ec_pubkey_parse(secp256k1_context_static, &pubkey, key33, 33) &&
           secp256k1_ec_pubkey_tweak_add(secp256k1_context_static, &pubkey, tweak32) &&
           write_key(out65, &pubkey, 1);
}

/* Returns 2 if the Y coordinate of the result is odd. */
int bitcoin_blood_xonly_add(unsigned char *out32, const unsigned char *key32, const unsigned char *tweak32) {
    secp256k1_xonly_pubkey internal, output;
    secp256k1_pubkey pubkey;
    int odd;
    if (!secp256k1_xonly_pubkey_parse(secp256k1_context_static, &internal, key32) ||
        !secp256k1_xonly_pubkey_tweak_add(secp256k1_context_static, &pubkey, &internal, tweak32) ||
        !secp256k1_xonly_pubkey_from_pubkey(secp256k1_context_static, &output, &odd, &pubkey) ||
        !secp256k1_xonly_pubkey_serialize(secp256k1_context_static, out32, &output)) return 0;
    return odd ? 2 : 1;
}

/* Writes a DER signature and returns its length. It tries until R is low, which makes it one byte
 * shorter, in the same way as Bitcoin Core, so both make the same signatures. */
int bitcoin_blood_ecdsa_sign(unsigned char *out72, const unsigned char *seckey32, const unsigned char *hash32) {
    unsigned char extra[32] = {0};
    unsigned char compact[64];
    unsigned int counter = 0;
    size_t len = 72;
    secp256k1_ecdsa_signature sig;
    secp256k1_pubkey pubkey;
    for (;;) {
        if (!secp256k1_ecdsa_sign(signer, &sig, hash32, seckey32, secp256k1_nonce_function_rfc6979,
                                  counter == 0 ? NULL : extra)) return 0;
        secp256k1_ecdsa_signature_serialize_compact(secp256k1_context_static, compact, &sig);
        if (compact[0] < 0x80) break;
        counter++;
        extra[0] = counter & 0xff;
        extra[1] = (counter >> 8) & 0xff;
    }
    /* A fault while signing can give the key away, so nobody gets to see a wrong signature. */
    if (!secp256k1_ec_pubkey_create(signer, &pubkey, seckey32) ||
        !secp256k1_ecdsa_verify(secp256k1_context_static, &sig, hash32, &pubkey) ||
        !secp256k1_ecdsa_signature_serialize_der(secp256k1_context_static, out72, &len, &sig)) return 0;
    return (int)len;
}

/* Signs with the key, or with the key plus a tweak (BIP341). */
int bitcoin_blood_schnorr_sign(unsigned char *out64, const unsigned char *seckey32, const unsigned char *hash32,
                               const unsigned char *random32, const unsigned char *tweak32, int has_tweak) {
    secp256k1_keypair pair;
    secp256k1_xonly_pubkey pubkey;
    int ok = secp256k1_keypair_create(signer, &pair, seckey32) &&
             (!has_tweak || secp256k1_keypair_xonly_tweak_add(secp256k1_context_static, &pair, tweak32)) &&
             secp256k1_schnorrsig_sign32(signer, out64, hash32, &pair, random32) &&
             secp256k1_keypair_xonly_pub(secp256k1_context_static, &pubkey, NULL, &pair) &&
             secp256k1_schnorrsig_verify(secp256k1_context_static, out64, hash32, 32, &pubkey);
    secp256k1_memclear_explicit(&pair, sizeof(pair));
    if (!ok) memset(out64, 0, 64);
    return ok;
}

/* Signs so that the key can be found from the signature. Returns 1 plus the number that it takes to do so. */
int bitcoin_blood_sign_recoverable(unsigned char *out64, const unsigned char *seckey32,
                                   const unsigned char *hash32) {
    secp256k1_ecdsa_recoverable_signature sig;
    int which = 0;
    if (!secp256k1_ecdsa_sign_recoverable(signer, &sig, hash32, seckey32, secp256k1_nonce_function_rfc6979, NULL) ||
        !secp256k1_ecdsa_recoverable_signature_serialize_compact(secp256k1_context_static, out64, &which, &sig)) return 0;
    return which + 1;
}

int bitcoin_blood_recover(unsigned char *out65, const unsigned char *sig64, int which,
                          const unsigned char *hash32, int compressed) {
    secp256k1_ecdsa_recoverable_signature sig;
    secp256k1_pubkey pubkey;
    return secp256k1_ecdsa_recoverable_signature_parse_compact(secp256k1_context_static, &sig, sig64, which) &&
           secp256k1_ecdsa_recover(secp256k1_context_static, &pubkey, &sig, hash32) &&
           write_key(out65, &pubkey, compressed);
}
