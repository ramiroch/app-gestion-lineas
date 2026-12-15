# Mapeo de la planta SMNI (limón)

Archivo: `data/historico/Oil Extraction Control - Production 1 (actualizado).xlsx` (no se sube). Importador:
`core/importar_smni.py` (con `--simular` y reporte, como los de LEDESMA). Este documento no lleva nombres de personas
ni valores de la planta.

## 1. Hojas

| Hoja | Encabezado | Se usa para |
|---|---|---|
| BOE | fila 4 | Laboratorio eBOE 2025 (columnas B–P). A la derecha, el control del miniBOE (19 datos de emulsión): no se importa. |
| BOE 2026 | fila 1 | Laboratorio eBOE 2026 (incluye la fruta de verano de ene–feb). |
| Oil Centrifuge | fila 4 | Centrífugas 2025 (primaria y, a la derecha, pulidora). |
| Oil Centrifuge 2026 | fila 1 | Centrífugas 2026. |
| Yields | fila 1 | Producción por día y turno → `RegistroProduccion`. |
| DT | fila 1 | Tiempo sin procesar por día y motivo (2026) → `ParadaPlanta`. |
| Parameters | — | Rangos → `RangoReferencia` con fuente "Parameters SMNI" (se cargan desde los maestros). |

No se usan: Hoja4, Oil per hour, Sheet3 y las tablas dinámicas.

## 2. Día de producción y turnos

- Turnos: **M (Morning) 06:00–17:59** y **N (Night) 18:00–05:59**. Día de producción desde las 06:00 (`hora_inicio_dia`):
  una muestra de 00:00–05:59 es del día de producción anterior.
- El turno de cada muestra (laboratorio y centrífugas) sale de su hora, con `core.turnos.turno_de()`.
- En Yields la noche lleva la fecha del día en que empezó (= el día de producción).
- Fecha real de cada fila (`resolver_momentos`): se muestrea cada 1–2 h, así que un paso de 0 a 6 h desde el registro
  anterior es normal. Criterio de mínimas correcciones: se confía en la fecha escrita y se corrige solo la fila que no
  encaja (marcada en `revisar`):
  - Celda sin fecha válida (vacía, solo hora "00:00:00", texto ilegible, "0-Jan-00", año 1900 u otra temporada): la del
    registro anterior, con la regla de LEDESMA (si la hora retrocede y la fecha no avanzó, +1 día).
  - Fecha en texto que se puede leer ("29-Apr-25", "26-April-25", "24-Aug-26"): se usa y se marca.
  - Hacia atrás: primero la regla de la medianoche (misma fecha, hora menor → día siguiente); si no alcanza, la fecha
    del registro anterior; si tampoco, la hora en formato de 12 horas (12:00 → 00:00, 1:00 → 13:00); si nada da un paso
    normal, se rechaza.
  - Salto hacia adelante: si la ronda siguiente vuelve a un momento entre el registro anterior y esta fila, es un pico
    aislado (fecha mal escrita) y se corrige igual; si no, es una parada de planta y se respeta.
  - La regla literal (solo la medianoche) daba ~155 choques de eBOE y hora y rechazaba el dato bueno: por eso el
    control de secuencia (confirmado por Ramiro; también en centrífugas).
- Pares copiados (misma fecha, hora, eBOE y valores que uno anterior): se rechazan antes de armar las fechas
  (`quitar_copias`). En 2025 el día 25/09 está pegado dos veces (filas 10138–10230 = 10042–10134): sin sacarlo, todo
  lo que seguía quedaba un día corrido y el laboratorio terminaba medio día después del último turno de Yields. Sin la
  copia, termina el 29/09 12:00 (dentro del último día de Yields). Resultado: 2025, 48 pares copiados, 81 filas
  corregidas por secuencia; 2026, 1 copiado y 99 corregidas (más 969 fechas en texto).
- `--reemplazar` borra lo que cargó antes el importador (salvo lo corregido en la app) y vuelve a cargar: hace falta
  cuando cambia la regla de fechas.

## 3. Laboratorio eBOE (hojas BOE y BOE 2026)

- Pares de filas por eBOE y hora: **Entry** (eBOE, programa, MTPH, emulsión, pH (2026), caudal de fase pesada, limones en
  10 kg, aceite) y **Exit** (aceite y limones en 10 kg). Cada eBOE tiene su propia muestra de entrada.
- eBOE 1 = fruta chica (con miniBOE), eBOE 2 = fruta grande.
- "Oil content [%]" ya está en **kg/MT**. No hay mL, gramos ni normalidad: se guarda el valor anotado en
  `AnalisisScott.valor_reportado` (la muestra queda como "valor reportado"; no se recalcula Scott). La eficiencia se
  calcula igual: (entrada − salida) / entrada.
- "Emulsion" (fila Entry) = aceite en emulsión del eBOE en %, también valor reportado (punto Emulsión), con su pH.
- MTPH = la seteada por eBOE (2025 la escribe "MPTH"). Programa: números (6 a 12,5), los programas de limón de la
  planta; nunca se convierten a N.
- **"Operator" = operador del eBOE** (quien muestrea y opera) → `LecturaOperacion.operador`. El analista no se registra
  en esta planilla: `AnalisisScott.analista` vacío.
- Caudal de fase pesada: la planilla lo anota en L/h; se guarda en m³/h (÷ 1000), como en LEDESMA.
- Limones en 10 kg (Entry y Exit) → `peso_fruta_kg` = 10 y `n_frutos` = limones (calibre y Sistema › Muestreo).
  "Fruit sample [kg]" y "Lemons in the sample" (2025) están vacías.
- Se ignoran: peso de cangilón ("Bucket Weight"), "Program mini", "eBOE efficiency" de la planilla (se recalcula).
- Filas vacías de la plantilla (sin aceite): se saltean (2025 tiene ~7.000 pares de filas y ~2.870 con datos).
- Fuera de rango (se marca en `revisar`, no se borra): entrada fuera de 3–10 kg/MT (además queda fuera de los cálculos:
  `core.analisis.FUERA_DE_LOS_CALCULOS`; en 2026, 96 y 0,62), salida fuera de 0,1–2,5 kg/MT,
  limones en 10 kg fuera de 40–100, caudal de fase pesada < 1.000 L/h, pH igual al aceite en emulsión (posible copia).
- **Fruta de verano (ene–feb 2026)**: proceso con temporada 2026, etiqueta "verano 2026" y `en_comparaciones` = no:
  fuera de las comparaciones, de los botones de temporada y de los límites por defecto, sin botón; se ve solo eligiendo
  esas fechas en la barra.

## 4. Centrífugas (hojas Oil Centrifuge y Oil Centrifuge 2026)

- Bloques de 4 filas por muestreo: Emulsion, Light phase, Heavy phase, Discharge (columna Stream). Solo se importan los
  bloques con algún aceite anotado: 2025 trae ~8.500 bloques prellenados (tiempo de descarga, densidad y caudal de
  descarga) y solo ~1.400 con muestras. Equipo en "Primary centrifuge": **GEA 750** → SMN-CEN-01 y **Alfa Laval 450**
  → SMN-CEN-02 ("Alfalaval 449" es un error de tipeo: se toma como 450, marcado). Sin equipo: el del bloque anterior
  del mismo día (el operario lo anota en el primer bloque); si no hay, la única primaria del mes; si ese mes hubo dos
  (17 bloques), se carga en la GEA 750 con revisar = "primaria no identificada (fuera de las comparaciones entre
  equipos)": entra en el total de la primaria, no en GEA 750 contra Alfa Laval 450 (pedido por Ramiro).
- A la derecha del segundo "Stream", el bloque de la **pulidora** (Feed → emulsión, Oil → fase liviana, Heavy phase,
  Discharge con su tiempo entre descargas) → SMN-PUL-01.
- Fechas: misma lógica que el laboratorio (control de secuencia, bloques copiados afuera, mismas marcas).
- El aceite de cada fase es un valor reportado (`aceite_pct_medido`, sin titulación): no es un "valor pegado" y no se
  invalida. `tabla_muestras` pide el factor de emulsión solo si hay muestras tituladas.
- "Inlet Flow" de la emulsión → caudal de emulsión; "Discharge time [min]" → `t_descarga_s` = min × 60; "Back
  pressure" de las filas Light y Heavy → CP liviana y CP pesada; "Solids" en la fila donde aparece (2025 sobre todo en
  la pesada, 2026 en la liviana; "0,5%" se lee como 0,5).
- No se importan: "Inlet Flow" de las filas Light, Heavy y Discharge (calculados por la planilla), "Flowrate (L/hr)"
  (vale 100 casi siempre: no es una medición), densidades, kg/h, distribución, "Juice Added" y pH de la emulsión.
- Volumen por descarga de GEA 750 y Alfa Laval 450: 16 L (supuesto de la planilla, a confirmar con el fabricante).
- Referencias: la eficiencia y los caudales de fase liviana y pesada de la planilla se comparan con el balance de la
  app en `data/referencias_centrifugas_smni.csv` (`guardar_referencias`). Mediana de la eficiencia, planilla / app:
  2025 GEA 750 85,60 / 85,38 % (−0,27), Alfa Laval 87,39 / 86,97 %; 2026 GEA 750 86,24 / 85,97 % (−0,28), Alfa Laval
  85,54 / 85,23 %. Caudal de fase liviana casi igual (−0,5 L/h); fase pesada −96 a −119 L/h: la app resta el caudal de
  descarga (16 L × 60 / 8–10 min), la planilla no.

## 5. Producción (Yields) y paradas (DT)

- Yields → `RegistroProduccion` (estado aprobado, origen importación): fecha = día de producción, Morning = M, Night = N,
  fruta neta (MT) → `fruta_t`, aceite producido (kg) → `aceite_envasado_kg`. "No Production" y filas sin turno: se
  cuentan, no se cargan. Lo cargado o corregido en la app no se toca.
- MTPH de planta, aceite en fruta, rendimiento, eficiencia y "BOE Efficiency" (desde mayo 2026) no se importan: la app
  los calcula; los de la planilla quedan como referencia en `data/referencias_yields_smni.csv` (`comparar_yields`: por
  día, mediana de los turnos de la planilla contra `core.volatilizacion.eficiencias_por_dia`, la definición de LEDESMA).
- Validación (14/12/2026): Morning 286, Night 281, No Production 64. 2025: 231 turnos, 53.489,9 t, 240.472 kg; 2026:
  336 turnos, 76.424,6 t, 339.115,6 kg (= planilla). Mediana por turno de Efficiency 83,4 % (2025) y 84,0 % (2026);
  BOE Efficiency 86,8 %. Por día (≥ 60 t con laboratorio), mediana planilla / app: eficiencia 2025 82,84 / 83,17 %,
  2026 83,13 / 82,45 % (r = 0,90); rendimiento 4,48 / 4,48 y 4,48 / 4,47 kg/MT; BOE Efficiency contra eficiencia eBOE
  86,9 / 86,8 % (136 días, r = 0,97). La planilla calcula la eficiencia por turno; la app, por día con el aceite en
  fruta ponderado por toneladas: las diferencias de un día son de esa definición.
- No hay jugo concentrado: la tarjeta de rendimiento de jugo no aplica.
- DT (2026) → `ParadaPlanta` (una por día; se puede correr de nuevo: actualiza): Downtime (hh:mm) → minutos (00:00 =
  0 min; vacío = sin dato); CIP: "YES" = CIP general, "CENTRIFUGE" = limpieza de centrífugas, "END SEASON" = fin de
  temporada, "NO" = sin CIP; otro texto se guarda en `texto_motivo`, sin motivo. 64 días con parada (todos ago–oct),
  182,9 h: CIP general 97,0 h (27 días), centrífugas 48,9 h (25), sin CIP 4,2 h (2), sin motivo 32,8 h (9, agosto).

## 6. Rangos (Parameters → RangoReferencia, fuente "Parameters SMNI")

| Variable | Rango | Alerta |
|---|---|---|
| Eficiencia eBOE | ≥ 90 % | no (referencia) |
| Aceite en emulsión eBOE, mezcla y tanque | 0,8–1 % | sí |
| Aceite en emulsión miniBOE | 0–0,5 % | sí |
| Aceite en fase pesada | 0–0,2 % | sí |
| Aceite en descarga | 0–0,5 % | sí |
| Aceite en fase liviana | 75–90 % | sí |

"Oil Content DISCHARGE 0,03" (segunda línea de descarga) no se carga.

## 7. Parámetros de la planta

`hora_inicio_dia` 06:00; `tolerancia_calibre_pct` 5; episodios de alerta como LEDESMA (`turnos_para_alertar` 2,
`turnos_fin_episodio` 3, `sigma_alerta_inmediata` 4); `grupos_programa` "≤ 9; 9,5–10,5; ≥ 11"; `cortes_mtph`
"11, 13, 15" (≤ 11, 11–13, 13–15, > 15); `mostrar_personas` = no. A definir: blanco y factores (no se titula),
`umbral_paralelo_lh`, parámetros del balance de fase pesada (`omega_*`, `caudal_aspersores_lh`,
`eficiencia_ref_rango_pct`) y `horas_rondas`.

## 8. Qué aplica en la app

Un único punto decide qué aplica, por los datos de la planta (`core/aplicabilidad.py`); las páginas muestran el motivo.

| Página o vista | SMNI |
|---|---|
| Inicio | Tarjetas, botones 2025 y 2026 (sin el verano) y "Horas sin procesar" con el detalle por motivo. Sin jugo concentrado ni flowsheet. |
| Análisis › Período | Más "Paradas de planta": horas por motivo y mes, y eficiencia eBOE y de proceso por día con bandas grises en los días con parada. |
| Análisis › Programa y MTPH | Programas numéricos (6 a 12,5) por su valor; sin PLC, solo lo anotado. |
| Análisis › Factores | Con los grupos de programa de la planta; sin fuente PLC ni balance aceite–jugo (no hay jugo). La comparación justa usa MTPH ≤ 10 / 10–12 / > 12 (fijos). |
| Control, Alertas | Sí (límites y alertas: etapa 7). En el detalle de una alerta, "Parada ese día". |
| Laboratorio | No aplica (el laboratorio manda el resultado, sin g, mL ni normalidad). |
| Operación (PLC) | No aplica (no hay PLC). |
| Centrífugas | Sí; pestaña Primarias: GEA 750 contra Alfa Laval 450 por temporada. Sin retorno de FP por eBOE (sin umbral de paralelo). Condiciones de eficiencia: falta el caudal nominal ("Caudal de emulsión") de la GEA 750. |
| Sistema › Efectos principales, Umbral de MTPH | Sí, con los grupos y cortes de la planta y la fase pesada específica (sin el balance). |
| Sistema › Volatilización y Fase pesada | No (faltan los parámetros del balance). |
| Sistema › Emulsión | Sin zonas °Brix–pH (no se mide el °Brix); dilución sí. |
| Sistema › Muestreo, Antes/después | Sí. |
| Sistema › Paradas | Sí (solo plantas con paradas). |
| Sistema › Equipos de trabajo | Oculta (`mostrar_personas` = no). |
| Carga Scott | Con valor reportado: el resultado y el operador del eBOE, sin g, mL, normalidad ni analista. |
| Datos | Corrige el resultado reportado. |

### Paradas y eficiencia (Sistema › Paradas, 2026, meses con paradas)

La hoja DT no trae la hora: el turno de la parada se infiere del hueco más largo entre muestras del laboratorio
del día. CIP general: 23 en el turno M, 3 en el N, 1 sin identificar; limpieza de centrífugas: 8 M y 17 sin
identificar (1–2 h no se distinguen del muestreo). La eficiencia eBOE no cambia con las paradas.

¿Pérdida o aceite que se envasa después? Eficiencia de proceso (mediana) del CIP general contra sin parada:

| Turnos juntos | CIP | Sin parada | Diferencia | p |
|---|---|---|---|---|
| Solo el del CIP | 72,7 % | 85,5 % | −12,8 | < 0,001 |
| CIP + siguiente | 79,2 % | 85,1 % | −5,9 | < 0,001 |
| CIP + 2 | 80,2 % | 85,5 % | −5,3 | < 0,001 |
| CIP + 3 (dos días) | 81,9 % | 83,7 % | −1,8 | 0,009 |
| Día del CIP | 78,9 % | 85,0 % | −6,0 | < 0,001 |

La caída sigue en el día y en los dos turnos juntos: no se explica por aceite que se envasa en el turno siguiente.
Se achica al sumar dos días: puede ser aceite que se envasa más tarde o que se pierde en la limpieza; a confirmar con
la planta (nivel de los tanques). Sistema › Paradas lo muestra con esta lectura automática (`core.paradas.lectura_cip`).

## 9. Límites y alertas (etapa 7)

`python -m core.fase1 --planta "San Miguel Natural Ingredients" --base 2025 --historico 2026` (con `--simular`
primero, sobre una copia de la base). Fase I = 2025 completo, I-MR-S por turno, sin exclusiones del usuario, con las
convenciones de LEDESMA (aceite en emulsión sin alerta inmediata; pH solo por rango). Los turnos de 2026 se evalúan en
orden con los 10 días anteriores (como la operación diaria) y las alertas quedan "histórico".

| Variable | Equipo | N | LC | LCS | LCI |
|---|---|---|---|---|---|
| Eficiencia eBOE (%) | eBOE 1 / 2 | 1.462 / 1.285 | 88,3 / 89,8 | 91,9 / 93,0 | 84,7 / 86,6 |
| Aceite en salida (kg/MT) | eBOE 1 / 2 | 1.481 / 1.285 | 0,63 / 0,55 | 0,82 / 0,73 | 0,44 / 0,38 |
| Aceite en emulsión (%) | eBOE 1 / 2 | 120 / 1.893 | 0,82 / 0,90 | 1,50 / 1,32 | 0,14 / 0,48 |
| CP fase pesada (bar) | GEA 750 / Alfa Laval 450 | 740 / 133 | 4,9 / 1,6 | 7,1 / 2,0 | 2,7 / 1,2 |
| Aceite en descarga (%) | GEA 750 / Alfa Laval 450 / pulidora | 970 / 189 / 1.149 | 0,27 / 0,36 / 1,50 | 0,61 / 1,00 / 4,04 | sin límite inferior |

Sin límites: °Brix (no se mide) y pH (en 2025 no se anotó; en 2026 solo alerta por rango si hay uno). La emulsión del
eBOE 1 tiene pocos datos en 2025 (120): sus límites son anchos. Las emulsiones sin entrada a la misma hora toman la
fruta de la temporada (`core.fase1.completar_fruta`). Turnos: 330 de 2026 evaluados, 249 de 2025 (base) y 7 del verano
como "sin evaluar". Alertas 2026: 182 (todas histórico): eficiencia 55, aceite en salida 54, aceite en emulsión 53
(44 por rango 0,8–1 %), CP pesada 12, descarga 8.

## 10. Exportación

`python scripts/exportar_reunion.py --planta "San Miguel Natural Ingredients" --salida data/capturas/reunion_smni_2026`.
Lo que no aplica queda "no generada" con el motivo: flowsheet (05a, 05b), rango de fase pesada (09, sin balance),
condiciones de la primaria (16, caudal nominal a definir), confiabilidad del laboratorio 19e–19o (no se titula) y las
de químicos (19d; sin analista).
