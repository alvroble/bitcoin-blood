# Datos de prueba de `mempool`

`verdicts.tsv` es lo que respondió un Bitcoin Core v32.2 real, en regtest, a transacciones al azar. Se
genera con `tools/gen-mempool-vectors.py` (semilla 21, 260 pasos). Cada línea es un paso, con columnas
separadas por tabuladores:

| Paso | Columnas |
| --- | --- |
| `time` | la hora, en segundos |
| `block` | el bloque en hexadecimal y la punta que queda |
| `invalid` | el bloque que se declara inválido |
| `tx` | la transacción, y `ok comisión tamaño` o el motivo del rechazo |
| `test` | varias transacciones que se prueban juntas, y el resultado de cada una |
| `package` | un paquete, su resultado y el de cada transacción |
| `delta` | una transacción y lo que se suma a su comisión |
| `pool` | cuántas transacciones hay y un hash de sus identificadores con la comisión y el peso de su grupo |
| `fee` | un plazo y las comisiones estimadas para él |
| `estimates` | el hash del archivo de estimaciones al cerrar |

Para probar con otras: `MEMPOOL_VERDICTS=/ruta/otros.tsv blood test lib/mempool`. Con `FULL=1`, el
generador escribe además la lista completa en cada `pool`.

Dos cosas pueden diferir sin que haya un error, siempre después de quitar bloques. Bitcoin Core no
siempre encuentra enseguida el mejor orden de un grupo grande, y aquí se busca siempre el mejor. Y si las
transacciones que vuelven dejan un grupo demasiado grande, qué se expulsa depende de ese orden.
