# bitcoin-blood

Un port de Bitcoin a [Blood](https://github.com/anomalyco/blood). El objetivo es un nodo que valide la
cadena de Bitcoin con las mismas reglas que Bitcoin Core. La referencia es Bitcoin Core v32.2.

> **No lo uses con dinero real.** Blood está en pre-alpha, su criptografía no está auditada y este
> proyecto todavía no ha sincronizado ninguna red pública.

## Estado

| Fase | Contenido | Estado |
|---|---|---|
| 1 | Formatos, hashes, Merkle, prueba de trabajo y reglas que no dependen de la cadena | Hecha |
| 2 | Script y firmas (ECDSA, Schnorr, SegWit y Taproot) | Hecha |
| 3 | Estado de la cadena: cabeceras, UTXO, reorganizaciones y disco | Hecha |
| 4 | Red P2P y sincronización inicial | Código hecho. Falta sincronizar signet y testnet4 |
| 5 | Mempool y retransmisión | Hecha |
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

### Arrancar el nodo

```sh
blood build bitcoind.main --release -o bitcoind
./bitcoind -chain=signet
```

`./bitcoind -help` muestra las opciones, que se llaman como las de Bitcoin Core. Los datos se guardan en
`~/.bitcoin-blood`. Para pararlo, Ctrl+C.

El nodo busca pares, descarga la cadena, la valida entera y la sirve a otros nodos. Cuando está al día,
también guarda y retransmite transacciones. Todavía no se maneja por RPC (fase 6) y valida en un solo hilo
(fase 8).

### Sincronizar una red de prueba

La prueba que cierra la fase 4 es descargar y validar signet y testnet4 desde el primer bloque. Está
preparada, pero **aún no se ha ejecutado**: necesita un ordenador con salida a la red de Bitcoin.

```sh
tools/sync-test.sh signet /ruta/con/espacio
tools/sync-test.sh testnet4 /ruta/con/espacio
```

| Red | Altura final | Espacio, según las previsiones de Bitcoin Core | Puerto de salida |
|---|---|---|---|
| signet | 320000 | unos 30 GB | 38333 |
| testnet4 | 150000 | unos 33 GB | 48333 |

Al llegar compara el hash del último bloque con el que publica Bitcoin Core y escribe `OK` si coincide. Se
puede parar y volver a lanzar: sigue donde estaba.

### Probar contra Bitcoin Core

```sh
tools/interop-regtest.py ./bitcoind /ruta/a/bitcoin-32.2/bin
```

Pone este nodo entre dos nodos de Bitcoin Core en regtest y comprueba que los bloques y las
transacciones pasan de uno a otro.

## Estructura

| Ruta | Contenido |
|---|---|
| `lib/bitcoin` | Tipos y reglas de consenso. Código puro, sin acceso a archivos ni a la red |
| `lib/secp` | Comprobación de firmas con `libsecp256k1` |
| `lib/script` | Intérprete de scripts, hashes de firma, SegWit, Taproot y firma de bloque de signet |
| `lib/chain` | Árbol de bloques, mejor cadena y salidas sin gastar, guardados en disco |
| `lib/mempool` | Transacciones sin confirmar: política, reemplazo, paquetes, orden y estimación de comisiones |
| `lib/p2p` | Protocolo de red, cifrado BIP324, libreta de direcciones, bloques, transacciones y conexiones |
| `apps/bitcoind` | El nodo |
| `apps/btc-inspect` | Decodifica y comprueba un bloque o una transacción |
| `tools/` | Genera los datos de prueba a partir de Bitcoin Core |
