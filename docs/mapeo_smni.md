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

- Bloques de 4 filas por muestreo: Emulsion, Light phase, Heavy phase, Discharge (columna Stream). Equipo en
  "Primary centrifuge": **GEA 750** (primaria) y **Alfa Laval 450** (primaria de respaldo, poco uso; "Alfalaval 449" se
  toma como 450). Bloques sin equipo: se marcan.
- A la derecha, el bloque de la **pulidora** (Feed, Oil, Heavy phase, Discharge): se importa lo que la app usa de una
  pulidora (aceite en descarga y tiempo entre descargas).
- El aceite de cada fase es un valor reportado (`aceite_pct_medido`), marcado "valor reportado" (no es un "valor
  pegado": no se invalida).
- "Discharge time [min]" → `t_descarga_s` = min × 60. "Back pressure" de las filas Light y Heavy → CP liviana y CP
  pesada. "Solids" está en la fila Light (sólidos en la fase liviana): se guarda, pero no se compara con la referencia
  de sólidos en la emulsión.
- Se ignoran: "Juice Added", pH de la emulsión de centrífugas, densidades, caudales, kg/h, distribución y eficiencia
  calculados por la planilla: la app los recalcula con `core/centrifugas.py`. Los de la planilla quedan como referencia en
  el reporte de importación (diferencia contra la app por temporada).
- La planilla calcula el caudal de descarga como 16 L × 60 / minutos entre descargas. **Volumen por descarga** de la
  GEA 750 y la Alfa Laval 450: 16 L (`Equipo.volumen_descarga_l`, nota "supuesto de la planilla, a confirmar con el
  fabricante").
- Diferencias de cálculo con la planilla: densidades iguales (0,852·x + 0,997·(1 − x)). En 2026 la planilla da ~0,3 % más
  de caudal de fase liviana (su balance de masa cierra pero el de aceite no). En 2025, 4 de ~900 eficiencias no son la
  razón de sus propios kg/h. Se usa el cálculo de la app.
- 2025 tiene muchos bloques prellenados vacíos (septiembre): solo se importan los que tienen algún dato.

## 5. Producción (Yields) y paradas (DT)

- Yields → `RegistroProduccion` (estado aprobado, origen importación): fecha = día de producción, Morning = M, Night = N,
  fruta neta (MT) → `fruta_t`, aceite producido (kg) → `aceite_envasado_kg`. "No Production": se cuentan, no se cargan.
- MTPH de planta, aceite en fruta, rendimiento, eficiencia y "BOE Efficiency" (desde mayo 2026) no se importan: la app
  los calcula; los de la planilla quedan como referencia en el reporte.
- No hay jugo concentrado: la tarjeta de rendimiento de jugo no aplica.
- DT (2026) → `ParadaPlanta`: Downtime (hh:mm) → minutos (00:00 = 0 min; vacío = sin dato); CIP: "YES" = CIP general,
  "CENTRIFUGE" = limpieza de centrífugas, "END SEASON" = fin de temporada, "NO" = sin CIP.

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

No aplican (se ocultan con un aviso, `core/aplicabilidad.py`): flowsheet (no hay imagen), fase pesada calculada y
volatilización (faltan los parámetros del balance), °Brix de la emulsión, análisis por químico y químico × operador (no
se registra el analista), brecha del turno T (dos turnos), segunda primaria en paralelo y retorno de FP por eBOE (sin
umbral), vistas de titulación (no hay crudos), PLC y jugo concentrado.
