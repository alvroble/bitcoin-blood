# bitcoin-blood

Un port de Bitcoin a [Blood](https://github.com/anomalyco/blood). El objetivo es un nodo que valide la
cadena de Bitcoin con las mismas reglas que Bitcoin Core. La referencia es Bitcoin Core v32.2.

> **No lo uses con dinero real.** Blood está en pre-alpha, su criptografía no está auditada y este
> proyecto todavía no sincroniza la cadena.

## Estado

| Fase | Contenido | Estado |
|---|---|---|
| 1 | Formatos, hashes, Merkle, prueba de trabajo y reglas que no dependen de la cadena | Hecha |
| 2 | Script y firmas (ECDSA, Schnorr, SegWit y Taproot) | Hecha |
| 3 | Estado de la cadena: cabeceras, UTXO, reorganizaciones y disco | Hecha |
| 4 | Red P2P y sincronización inicial | Pendiente |
| 5 | Mempool y retransmisión | Pendiente |
| 6 | RPC y minería | Pendiente |
| 7 | Cartera | Pendiente |
| 8 | Mainnet: rendimiento, poda y fuzzing contra Bitcoin Core | Pendiente |

Las firmas se comprueban con `libsecp256k1`, la misma biblioteca en C que usa Bitcoin Core. Su código
está en `lib/secp/vendor`, así que no hay que instalar nada. Todo lo demás está escrito en Blood.

## Uso

Necesitas Blood 0.0.24 y Clang 16 o posterior.

```sh
blood test
blood build btc_inspect.main -o btc-inspect
./btc-inspect genesis
./btc-inspect block lib/bitcoin/testdata/block413567.raw
```

## Estructura

| Ruta | Contenido |
|---|---|
| `lib/bitcoin` | Tipos y reglas de consenso. Código puro, sin acceso a archivos ni a la red |
| `lib/secp` | Comprobación de firmas con `libsecp256k1` |
| `lib/script` | Intérprete de scripts, hashes de firma, SegWit, Taproot y firma de bloque de signet |
| `lib/chain` | Árbol de bloques, mejor cadena y salidas sin gastar, guardados en disco |
| `apps/btc-inspect` | Decodifica y comprueba un bloque o una transacción |
| `tools/` | Genera los datos de prueba a partir de Bitcoin Core |
