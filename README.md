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
| 6 | RPC y minería | Hecha |
| 7 | Cartera: claves, descriptores, PSBT, elección de monedas y firma | Hecha, sin miniscript ni MuSig2 |
| 8 | Mainnet: rendimiento, poda, reindexación y fuzzing contra Bitcoin Core | Código hecho. Falta sincronizar mainnet |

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
también guarda y retransmite transacciones.

Comprueba los scripts en todos los núcleos (`-par` los limita). Como Bitcoin Core, se salta los de los bloques
muy enterrados bajo uno que esa versión da por bueno; con `-assumevalid=0` los comprueba todos.

- `-prune=MIB` borra los bloques más antiguos cuando ocupan más de ese tamaño, con un mínimo de 550.
- `-reindex` rehace la base de datos a partir de los bloques guardados, por si se daña. Si había bloques
  borrados, los descarga otra vez. `-reindex-chainstate` rehace solo la lista de monedas sin gastar.
- `-txindex` guarda dónde está cada transacción. No se puede usar junto con la poda.

### Darle órdenes

```sh
blood build cli.main --release -o bitcoin-cli
./bitcoin-cli -chain=signet getblockchaininfo
./bitcoin-cli -chain=signet help
```

El nodo atiende las órdenes con el mismo JSON-RPC que Bitcoin Core, solo desde el propio ordenador
mientras no se le diga otra cosa con `-rpcbind`. Con ellas se consultan bloques, transacciones, mempool y
red, se envían transacciones y se minan bloques (`getblocktemplate`, `submitblock` y, en regtest,
`generatetoaddress`).

No están los filtros de bloque, `muhash`, la lista de pares vetados, la interfaz REST, los proxies ni ZMQ.

### La cartera

```sh
./bitcoin-cli -chain=signet createwallet mia
./bitcoin-cli -chain=signet getnewaddress
./bitcoin-cli -chain=signet sendtoaddress DIRECCION 0.01
```

Funciona con descriptores, como las de Bitcoin Core: direcciones de los cuatro tipos, multifirma, PSBT,
aumento de comisión, carteras cifradas y copias de seguridad. Se guarda en `wallets/` con un formato propio.

Lo que no hace o hace de otra forma:

- No entiende miniscript ni MuSig2.
- No abre los archivos de cartera de Bitcoin Core, ni Bitcoin Core los suyos. Para pasar de una a otra sirven
  `listdescriptors` e `importdescriptors`.
- Volver a recorrer la cadena para buscar pagos antiguos detiene el nodo hasta que acaba.
- El cifrado usa scrypt y AES-GCM de la biblioteca estándar de Blood, que no están auditados.

### Sincronizar una red pública

La prueba que cierra la fase 4 es descargar y validar signet y testnet4 desde el primer bloque, y la que
cierra la fase 8, mainnet. Están preparadas, pero **aún no se han ejecutado**: necesitan un ordenador con
salida a la red de Bitcoin.

```sh
tools/sync-test.sh signet /ruta/con/espacio
tools/sync-test.sh testnet4 /ruta/con/espacio
tools/sync-test.sh main /ruta/con/espacio -dbcache=4000
```

| Red | Altura final | Espacio, según las previsiones de Bitcoin Core | Puerto de salida |
|---|---|---|---|
| signet | 320000 | unos 30 GB | 38333 |
| testnet4 | 150000 | unos 33 GB | 48333 |
| mainnet | 965000 | unos 910 GB | 8333 |

Al llegar compara con Bitcoin Core el hash del último bloque y el de todas las monedas sin gastar, y escribe
`OK` si coinciden. Se puede parar y volver a lanzar: sigue donde estaba. Con `-prune=550` al final de la orden
ocupa mucho menos.

### Probar contra Bitcoin Core

```sh
tools/interop-regtest.py ./bitcoind /ruta/a/bitcoin-32.2/bin
```

Pone este nodo entre dos nodos de Bitcoin Core en regtest y comprueba que los bloques y las
transacciones pasan de uno a otro. Después paga con la cartera desde cada tipo de dirección y comprueba que
Bitcoin Core acepta lo que firma.

```sh
tools/functional.py /ruta/al/codigo/de/bitcoin ./bitcoind ./bitcoin-cli
```

Ejecuta las pruebas funcionales de Bitcoin Core contra este nodo, sin cambiarlas. Sin más argumentos lanza
las que pasan, que están en la lista `PASSING`. Lo que esas pruebas buscan en el registro de Bitcoin Core no
se comprueba, y la herramienta dice cuántas veces ocurre en cada una.

```sh
tools/fuzz-scripts.py /ruta/al/codigo/de/bitcoin /ruta/a/su/build
tools/fuzz-blocks.py /ruta/al/codigo/de/bitcoin ./bitcoind /ruta/a/bitcoin-32.2/bin/bitcoind
```

Inventan casos al azar y comparan lo que dicen este proyecto y Bitcoin Core. El primero prueba scripts y
transacciones, y exige el mismo error en cada uno. El segundo da a dos nodos los mismos bloques, buenos y
malos, con reorganizaciones y cierres forzados del nuestro. Con `--prune`, además borra bloques antiguos.

## Estructura

| Ruta | Contenido |
|---|---|
| `lib/bitcoin` | Tipos y reglas de consenso. Código puro, sin acceso a archivos ni a la red |
| `lib/secp` | Firmas con `libsecp256k1` |
| `lib/script` | Intérprete de scripts, hashes de firma, SegWit, Taproot y firma de bloque de signet |
| `lib/chain` | Árbol de bloques, mejor cadena y salidas sin gastar, guardados en disco |
| `lib/mempool` | Transacciones sin confirmar: política, reemplazo, paquetes, orden y estimación de comisiones |
| `lib/p2p` | Protocolo de red, cifrado BIP324, libreta de direcciones, bloques, transacciones y conexiones |
| `lib/address` | Direcciones: base58 y bech32 |
| `lib/keys` | Derivación de claves (BIP32) y claves WIF |
| `lib/descriptor` | Descriptores de salida |
| `lib/signer` | Firma de transacciones y PSBT |
| `lib/wallet` | Cartera: monedas, historial, elección de monedas, cifrado y archivo |
| `lib/mining` | Plantillas de bloque |
| `lib/config` | Opciones de la línea de órdenes y del archivo de configuración |
| `lib/rpc` | Servidor HTTP y JSON-RPC, y sus métodos |
| `apps/bitcoind` | El nodo |
| `apps/bitcoin-cli` | Da órdenes al nodo |
| `apps/btc-inspect` | Decodifica y comprueba un bloque o una transacción |
| `apps/verdict` | Da su veredicto sobre los casos de `tools/fuzz-scripts.py` |
| `tools/` | Genera los datos de prueba a partir de Bitcoin Core |
