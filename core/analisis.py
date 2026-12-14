"""Tablas de análisis de una planta (fruta y emulsión) y filtros de la barra global.

tabla_analisis() lee la base y arma una fila por análisis de fruta entrada o salida de
los eBOE, con lo que necesitan las páginas de análisis; tabla_emulsion(), lo mismo para
la emulsión. filtrar() aplica los filtros
sobre esa tabla con pandas (sin volver a la base). Nada de esto depende de Streamlit:
la página guarda la tabla en caché y llama a filtrar() cada vez que cambia un filtro.
"""

from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta

import pandas as pd
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from core.calculos import aceite_en_emulsion, aceite_en_fruta, eficiencia_eboe
from core.models import (AnalisisScott, Equipo, LecturaOperacion, LecturaPLC, Linea, MuestraCentrifuga, Planta,
                         PuntoMuestreo, RegistroProduccion)
from core.operacion import lecturas_plc
from core.programa import numero_programa
from core.turnos import fecha_produccion, turno_de

TIPO_EBOE = "BOE"
# Marca en AnalisisScott.revisar de un valor fuera del rango del método: el análisis queda guardado y marcado, pero sin
# resultado en los cálculos (promedios, eficiencia del par y comparaciones). Lo pone el importador (por ejemplo SMNI:
# entrada fuera de 3–10 kg/MT).
FUERA_DE_LOS_CALCULOS = "no entra en los cálculos"
LUGARES = {"fruta entrada": "Entrada", "fruta salida": "Salida"}
COLUMNAS = ["analisis_id", "fecha_hora", "fecha_produccion", "turno", "temporada", "proceso_id",
            "proceso", "eboe", "lugar", "analista", "aceite_fruta", "eficiencia_par", "programa", "tph",
            "caudal_fase_pesada", "rallado", "peso_muestra_g", "vol_ml", "blanco_ml", "normalidad", "n_frutos",
            "peso_fruta_kg", "calidad", "fruta", "programa_plc", "ton_set_plc", "ton_calc_plc",
            "horometro_plc", "revisar", "en_comparaciones", "proceso_etiqueta"]
TIPO_EMULSION = "emulsión"
COLUMNAS_EMULSION = ["analisis_id", "fecha_hora", "fecha_produccion", "turno", "temporada", "proceso_id",
                     "proceso", "eboe", "analista", "aceite_emulsion", "brix", "ph", "programa", "tph",
                     "caudal_fase_pesada", "programa_plc", "ton_set_plc", "ton_calc_plc",
                     "horometro_plc", "en_comparaciones", "proceso_etiqueta"]
TOLERANCIA_PLC = pd.Timedelta(minutes=10)      # lectura del PLC más cercana al análisis: ± 10 min
# Columnas de la lectura del PLC → columnas que se agregan a cada análisis
COLUMNAS_UNION_PLC = {"programa": "programa_plc", "ton_seteadas": "ton_set_plc", "ton_calculadas": "ton_calc_plc"}
FUENTES = ["PLC", "Laboratorio"]
ATAJO_MES = "Último mes"
ATAJO_SEMANA = "Última semana"
ATAJO_PERSONALIZADO = "Personalizado"


@dataclass
class Filtros:
    """Filtros de la barra global. None o lista vacía = sin filtrar por ese campo.

    desde y hasta son fechas de producción (incluidas). procesos lleva ids de Proceso,
    porque el número de proceso se repite en cada temporada.
    """
    desde: date | None = None
    hasta: date | None = None
    eboes: list[int] = field(default_factory=list)
    turnos: list[str] = field(default_factory=list)
    procesos: list[int] = field(default_factory=list)
    programas: list[str] = field(default_factory=list)


def _leer(sesion: Session, planta_id: int, tipos_punto, desde: datetime | None = None,
          hasta: datetime | None = None) -> tuple[Planta, list[dict]]:
    """Lee los análisis de los eBOE de la planta en esos tipos de punto de muestreo.

    Devuelve la planta y una fila por análisis con las columnas comunes (fechas, turno,
    temporada, proceso, eBOE, analista; programa, tph y caudal_fase_pesada (m³/h) de la
    lectura del mismo eBOE y fecha_hora) más "_analisis" (el objeto, para calcular) y "_equipo_id".
    desde y hasta: solo los análisis con desde ≤ fecha_hora < hasta (None: sin límite).
    """
    planta = sesion.get(Planta, planta_id)
    if planta is None:
        raise ValueError(f"No existe la planta con id {planta_id}.")

    analisis = sesion.scalars(
        select(AnalisisScott)
        .join(AnalisisScott.punto_muestreo).join(PuntoMuestreo.equipo).join(Equipo.linea)
        .where(Linea.planta_id == planta_id, Equipo.tipo == TIPO_EBOE, PuntoMuestreo.tipo.in_(tipos_punto),
               *([AnalisisScott.fecha_hora >= desde] if desde is not None else []),
               *([AnalisisScott.fecha_hora < hasta] if hasta is not None else []))
        .options(selectinload(AnalisisScott.proceso),
                 selectinload(AnalisisScott.punto_muestreo).selectinload(PuntoMuestreo.equipo))
    ).all()
    lecturas = {(l.equipo_id, l.fecha_hora): l for l in sesion.scalars(
        select(LecturaOperacion).join(LecturaOperacion.equipo).join(Equipo.linea)
        .where(Linea.planta_id == planta_id))}

    filas = []
    for a in analisis:
        equipo = a.punto_muestreo.equipo
        lectura = lecturas.get((equipo.id, a.fecha_hora))
        filas.append({
            "analisis_id": a.id, "fecha_hora": a.fecha_hora,
            "fecha_produccion": fecha_produccion(planta, a.fecha_hora),
            "turno": turno_de(planta, a.fecha_hora).nombre,
            "temporada": a.proceso.temporada, "proceso_id": a.proceso_id, "proceso": a.proceso.numero,
            "en_comparaciones": a.proceso.en_comparaciones is not False, "proceso_etiqueta": a.proceso.etiqueta,
            "eboe": equipo.numero, "analista": a.analista,
            "programa": lectura.programa if lectura else None,
            "tph": lectura.tph if lectura else None,
            "caudal_fase_pesada": lectura.caudal_fase_pesada if lectura else None,
            "_analisis": a, "_equipo_id": equipo.id,
        })
    return planta, filas


def resultado_analisis(planta, a, calculo) -> float:
    """Resultado de un análisis Scott: el valor reportado por la planta si no hay titulación (models.VALOR_REPORTADO,
    por ejemplo SMNI) o, si no, calculo(planta, mL, blanco, N, g) con los datos crudos (core.calculos)."""
    if a.es_reportado:
        return a.valor_reportado
    return calculo(planta, a.vol_ml, a.blanco_ml, a.normalidad, a.peso_muestra_g)


def _a_tabla(filas: list[dict], columnas: list[str]) -> pd.DataFrame:
    tabla = pd.DataFrame(filas, columns=columnas + ["_equipo_id"])
    for columna in ("fecha_hora", "fecha_produccion"):   # fechas de pandas, también con la tabla vacía
        tabla[columna] = pd.to_datetime(tabla[columna])
    return tabla


def tabla_analisis(sesion: Session, planta_id: int, desde: datetime | None = None,
                   con_plc: bool = True, hasta: datetime | None = None) -> pd.DataFrame:
    """Una fila por análisis de fruta (entrada o salida) de los eBOE de la planta.

    Columnas (COLUMNAS): fecha_produccion y turno se calculan con core.turnos;
    aceite_fruta (kg/MT) con core.calculos desde los datos crudos (o el valor reportado, resultado_analisis()); vacío si
    el análisis tiene la marca FUERA_DE_LOS_CALCULOS (sigue en la tabla, sin resultado ni eficiencia de par); rallado tal como se cargó (se
    registra en la Salida: Ok, Poco rallada, Sobre rallada); eficiencia_par
    (fracción) va en las dos filas del par entrada/salida del mismo eBOE y la misma
    fecha_hora, y queda vacía si falta una de las dos; programa y tph salen de la lectura
    de operación del mismo eBOE y fecha_hora (si la hay). Los datos crudos de la titulación
    (peso_muestra_g, vol_ml, blanco_ml, normalidad) y de la fruta (n_frutos, peso_fruta_kg, calidad) van tal
    como se cargaron, para las páginas de laboratorio y factores. revisar: motivos del análisis;
    entrada_repetida: la entrada del par está repetida en otro eBOE (core.repetidas), en las dos filas del par.
    desde y hasta: solo los análisis con desde ≤ fecha_hora < hasta; con_plc=False: sin las columnas del PLC llenas
    (más rápido).
    """
    planta, filas = _leer(sesion, planta_id, LUGARES, desde, hasta)
    for fila in filas:
        a = fila.pop("_analisis")
        fila["lugar"] = LUGARES[a.punto_muestreo.tipo]
        fila["rallado"] = a.rallado
        fila["peso_muestra_g"], fila["vol_ml"] = a.peso_muestra_g, a.vol_ml
        fila["blanco_ml"], fila["normalidad"] = a.blanco_ml, a.normalidad
        fila["n_frutos"], fila["peso_fruta_kg"], fila["calidad"] = a.n_frutos, a.peso_fruta_kg, a.calidad
        fila["fruta"] = a.fruta
        fila["aceite_fruta"] = (None if FUERA_DE_LOS_CALCULOS in (a.revisar or "")
                                else resultado_analisis(planta, a, aceite_en_fruta))
        fila["revisar"] = a.revisar
    tabla = unir_plc(_a_tabla(filas, COLUMNAS), _plc(sesion, planta_id, con_plc))
    tabla["eficiencia_par"] = _eficiencias_de_pares(tabla)
    tabla["entrada_repetida"] = _entradas_repetidas(tabla)
    return tabla.drop(columns="_equipo_id").sort_values(["fecha_hora", "eboe", "lugar"], ignore_index=True)


def _entradas_repetidas(tabla: pd.DataFrame) -> pd.Series:
    """True en las dos filas (entrada y salida) del par cuya entrada tiene la marca de entrada repetida."""
    from core.repetidas import REVISAR_ENTRADA_REPETIDA
    marcada = (tabla["lugar"] == "Entrada") & tabla["revisar"].fillna("").str.contains(REVISAR_ENTRADA_REPETIDA,
                                                                                         regex=False)
    claves = set(zip(tabla.loc[marcada, "eboe"], tabla.loc[marcada, "fecha_hora"]))
    return pd.Series([(e, f) in claves for e, f in zip(tabla["eboe"], tabla["fecha_hora"])], index=tabla.index,
                     dtype=bool)


def _plc(sesion: Session, planta_id: int, con_plc: bool) -> pd.DataFrame:
    """Lecturas del PLC de la planta, o una tabla vacía si no hacen falta."""
    from core.operacion import COLUMNAS_PLC
    return lecturas_plc(sesion, planta_id) if con_plc else pd.DataFrame(columns=COLUMNAS_PLC)


def tabla_emulsion(sesion: Session, planta_id: int, desde: datetime | None = None,
                   con_plc: bool = True, hasta: datetime | None = None) -> pd.DataFrame:
    """Una fila por análisis de emulsión (licor) de los eBOE de la planta.

    Columnas (COLUMNAS_EMULSION): las mismas de filtro que tabla_analisis() (fechas, turno,
    temporada, proceso, eBOE, programa), así se filtra con filtrar(); aceite_emulsion (%)
    con core.calculos.aceite_en_emulsion desde los datos crudos (o el valor reportado); brix y ph tal como se cargaron. desde y con_plc:
    como en tabla_analisis().
    """
    planta, filas = _leer(sesion, planta_id, [TIPO_EMULSION], desde, hasta)
    for fila in filas:
        a = fila.pop("_analisis")
        fila["aceite_emulsion"] = resultado_analisis(planta, a, aceite_en_emulsion)
        fila["brix"], fila["ph"] = a.brix, a.ph
    tabla = unir_plc(_a_tabla(filas, COLUMNAS_EMULSION), _plc(sesion, planta_id, con_plc))
    return tabla.drop(columns="_equipo_id").sort_values(["fecha_hora", "eboe"], ignore_index=True)


def unir_plc(tabla: pd.DataFrame, plc: pd.DataFrame, tolerancia: pd.Timedelta = TOLERANCIA_PLC) -> pd.DataFrame:
    """Agrega a cada análisis la lectura del PLC más cercana del mismo eBOE (± tolerancia).

    tabla lleva _equipo_id y fecha_hora; plc: core.operacion.lecturas_plc(). Agrega programa_plc (tal como
    lo registra el PLC: "N3" o "9"), ton_set_plc y ton_calc_plc (TON seteadas y calculadas); quedan vacías
    si no hay lectura a menos de la tolerancia; horometro_plc = horas_maquina + minutos / 60 (horas acumuladas
    del eBOE). Mantiene el orden de las filas.
    """
    nuevas = [*COLUMNAS_UNION_PLC.values(), "horometro_plc"]
    tabla = tabla.drop(columns=nuevas, errors="ignore")
    if tabla.empty or plc.empty:
        return tabla.assign(**{c: None for c in nuevas})
    izquierda = tabla.reset_index().sort_values("fecha_hora")
    derecha = (plc.assign(horometro_plc=plc["horas_maquina"] + plc["minutos"] / 60)
               .rename(columns={"equipo_id": "_equipo_id", "fecha_hora": "_fecha_plc", **COLUMNAS_UNION_PLC})
               [["_equipo_id", "_fecha_plc", *nuevas]].sort_values("_fecha_plc"))
    unida = pd.merge_asof(izquierda, derecha, left_on="fecha_hora", right_on="_fecha_plc", by="_equipo_id",
                          direction="nearest", tolerance=tolerancia)
    return unida.set_index("index").sort_index().drop(columns="_fecha_plc").rename_axis(None)


def con_fuente(tabla: pd.DataFrame, fuente: str) -> pd.DataFrame:
    """La tabla con el programa y la MTPH de la fuente elegida ("PLC" o "Laboratorio").

    PLC: programa = programa_plc, solo si es N0–N9. Los numéricos del PLC ("9") son otros programas (los de
    limón y pomelo, o pruebas en naranja): no se comparan con los del laboratorio y quedan vacíos. tph = TON
    calculadas del PLC (vacía si son 0: el elevador no llevaba fruta). Laboratorio: lo anotado en la planilla (sin cambios).
    """
    if fuente not in FUENTES:
        raise ValueError(f"Fuente desconocida: {fuente}. Las válidas son: {', '.join(FUENTES)}.")
    if fuente == "Laboratorio":
        return tabla
    programa = tabla["programa_plc"].where(tabla["programa_plc"].map(numero_programa).notna())
    return tabla.assign(programa=programa, tph=tabla["ton_calc_plc"].where(tabla["ton_calc_plc"] > 0))


def _eficiencias_de_pares(tabla: pd.DataFrame) -> pd.Series:
    """Eficiencia de cada par entrada/salida, repetida en las dos filas del par."""
    eficiencias = pd.Series(float("nan"), index=tabla.index)
    for _, par in tabla.groupby(["_equipo_id", "fecha_hora"]):
        lugares = dict(zip(par["lugar"], par["aceite_fruta"]))
        if "Entrada" in lugares and "Salida" in lugares and lugares["Entrada"] > 0:
            eficiencias[par.index] = eficiencia_eboe(lugares["Entrada"], lugares["Salida"])
    return eficiencias


def filtrar(tabla: pd.DataFrame, filtros: Filtros) -> pd.DataFrame:
    """Filas de tabla_analisis() que cumplen todos los filtros (los vacíos no filtran).

    Los procesos fuera de las comparaciones (Proceso.en_comparaciones = no, por ejemplo la fruta de verano de SMNI)
    quedan afuera cuando no se pide un período (los análisis que comparan temporadas) ni ese proceso: se ven eligiendo
    sus fechas o su proceso en la barra.
    """
    seleccion = pd.Series(True, index=tabla.index)
    if "en_comparaciones" in tabla and filtros.desde is None and filtros.hasta is None and not filtros.procesos:
        seleccion &= tabla["en_comparaciones"].fillna(True).astype(bool)
    if filtros.desde is not None:
        seleccion &= tabla["fecha_produccion"] >= pd.Timestamp(filtros.desde)
    if filtros.hasta is not None:
        seleccion &= tabla["fecha_produccion"] <= pd.Timestamp(filtros.hasta)
    for columna, valores in (("eboe", filtros.eboes), ("turno", filtros.turnos),
                             ("proceso_id", filtros.procesos), ("programa", filtros.programas)):
        if valores:
            seleccion &= tabla[columna].isin(valores)
    return tabla[seleccion].reset_index(drop=True)


def pares_con_emulsion(fruta: pd.DataFrame, emulsion: pd.DataFrame) -> pd.DataFrame:
    """Un renglón por par entrada/salida con su eficiencia, el caudal y el aceite en emulsión.

    fruta y emulsion son tabla_analisis() y tabla_emulsion() (ya filtradas). Se toman las filas de
    Entrada con eficiencia_par y se les agrega aceite_salida (kg/MT) y rallado_salida, de la fila de
    Salida del mismo eBOE y fecha_hora, y aceite_emulsion (del análisis de emulsión del mismo eBOE y fecha_hora; vacío
    si no hay). aceite_fruta sigue siendo el de entrada. eficiencia_pct = eficiencia_par × 100.
    Sin pares (período vacío), una tabla vacía con las mismas columnas.
    """
    pares = fruta[(fruta["lugar"] == "Entrada") & fruta["eficiencia_par"].notna()]
    if pares.empty:             # pandas no une una fecha vacía con una columna de texto vacía
        return pares.assign(aceite_salida=pd.Series(dtype=float), rallado_salida=pd.Series(dtype=object),
                            aceite_emulsion=pd.Series(dtype=float), eficiencia_pct=pd.Series(dtype=float))
    salidas = fruta.loc[fruta["lugar"] == "Salida", ["eboe", "fecha_hora", "aceite_fruta", "rallado"]].rename(
        columns={"aceite_fruta": "aceite_salida", "rallado": "rallado_salida"})
    licor = emulsion[["eboe", "fecha_hora", "aceite_emulsion"]]
    unidos = (pares.merge(salidas, on=["eboe", "fecha_hora"], how="left", validate="one_to_one")
              .merge(licor, on=["eboe", "fecha_hora"], how="left", validate="one_to_one"))
    return unidos.assign(eficiencia_pct=unidos["eficiencia_par"] * 100)


def filtros_sin_periodo(filtros: Filtros) -> Filtros:
    """Copia de los filtros sin fechas ni procesos, para comparar temporadas.

    Cada proceso pertenece a una sola temporada: si se dejara, no habría nada que comparar.
    Se mantienen eBOE, turno y programa.
    """
    return replace(filtros, desde=None, hasta=None, procesos=[])


def analisis_filtrados(sesion: Session, planta_id: int, filtros: Filtros) -> pd.DataFrame:
    """Análisis de fruta de la planta que cumplen los filtros (tabla_analisis + filtrar)."""
    return filtrar(tabla_analisis(sesion, planta_id), filtros)


def ultima_fecha_de_datos(sesion: Session, planta_id: int) -> date | None:
    """Último día de producción con algún dato de la planta: análisis Scott, muestras de centrífugas, producción
    (también los borradores) o lecturas del PLC. None si no hay nada."""
    planta = sesion.get(Planta, planta_id)
    equipos = select(Equipo.id).join(Linea).where(Linea.planta_id == planta_id)
    momentos = [
        sesion.scalar(select(func.max(AnalisisScott.fecha_hora)).join(AnalisisScott.punto_muestreo)
                      .where(PuntoMuestreo.equipo_id.in_(equipos))),
        sesion.scalar(select(func.max(MuestraCentrifuga.fecha_hora)).where(MuestraCentrifuga.equipo_id.in_(equipos))),
        sesion.scalar(select(func.max(LecturaPLC.fecha_hora)).where(LecturaPLC.equipo_id.in_(equipos))),
    ]
    dias = [fecha_produccion(planta, m) for m in momentos if m is not None]
    produccion = sesion.scalar(select(func.max(RegistroProduccion.fecha_produccion))
                               .where(RegistroProduccion.planta_id == planta_id))
    if produccion is not None:
        dias.append(produccion)
    return max(dias) if dias else None


def opciones(tabla: pd.DataFrame, ultima_fecha: date | None = None) -> dict:
    """Valores posibles de cada filtro según los datos de la tabla.

    Devuelve eboes, turnos (en orden M, T, N según aparecen en el día), programas,
    procesos ({"2025 · P07": proceso_id}), temporadas ({2025: (primera, última fecha)})
    y ultima_fecha (último día de producción con datos, o None si la tabla está vacía).
    ultima_fecha (opcional, de ultima_fecha_de_datos()): el último dato de cualquier tipo; si es posterior al último
    análisis, cierra ahí los atajos (la temporada más reciente, si es del mismo año, y el último mes y semana).
    """
    fechas = tabla["fecha_produccion"].dt.date
    # El rango de cada temporada, sin los procesos fuera de las comparaciones (la fruta de verano de SMNI).
    comparables = (tabla["en_comparaciones"].fillna(True).astype(bool) if "en_comparaciones" in tabla
                   else pd.Series(True, index=tabla.index))
    por_temporada = fechas[comparables].groupby(tabla.loc[comparables, "temporada"])
    columnas_proceso = ["temporada", "proceso", "proceso_id"] + (["proceso_etiqueta"] if "proceso_etiqueta" in tabla
                                                                  else [])
    procesos = tabla[columnas_proceso].drop_duplicates().sort_values(["temporada", "proceso"])
    # Orden de los turnos dentro del día de producción: por la hora más temprana de cada uno,
    # contada desde el inicio del día (así N, que cruza la medianoche, queda último).
    turnos = tabla.assign(_hora=(tabla["fecha_hora"] - tabla["fecha_produccion"])).groupby("turno")["_hora"].min()
    temporadas = {int(t): (f.min(), f.max()) for t, f in por_temporada}
    ultima = fechas.max() if len(tabla) else None
    if ultima_fecha is not None and (ultima is None or ultima_fecha > ultima):
        ultima = ultima_fecha
        if temporadas and ultima_fecha.year == max(temporadas):
            inicio, _ = temporadas[max(temporadas)]
            temporadas[max(temporadas)] = (inicio, ultima_fecha)
    return {
        "eboes": sorted(tabla["eboe"].unique().tolist()),
        "turnos": turnos.sort_values().index.tolist(),
        "programas": sorted(tabla["programa"].dropna().unique().tolist()),
        "procesos": {(f"{t} · {fila.get('proceso_etiqueta')}" if isinstance(fila.get("proceso_etiqueta"), str)
                      else f"{t} · P{n:02d}"): int(i)
                     for t, n, i, fila in zip(procesos["temporada"], procesos["proceso"], procesos["proceso_id"],
                                              procesos.to_dict("records"))},
        "temporadas": temporadas,
        "ultima_fecha": ultima,
    }


def atajos(opciones_: dict) -> list[str]:
    """Atajos de fechas: una temporada por año con datos (la más reciente primero),
    último mes, última semana y personalizado."""
    temporadas = [f"Temporada {t}" for t in sorted(opciones_["temporadas"], reverse=True)]
    return temporadas + [ATAJO_MES, ATAJO_SEMANA, ATAJO_PERSONALIZADO]


def rango_de_atajo(atajo: str, opciones_: dict) -> tuple[date, date] | None:
    """(desde, hasta) de un atajo de fechas, o None para "Personalizado" o si no hay datos.

    Temporada: de su primer a su último día de producción con datos. Último mes y última
    semana: los 30 o 7 días que terminan en el último día con datos (no en la fecha de hoy,
    para que sirvan también con datos históricos).
    """
    ultima = opciones_["ultima_fecha"]
    if atajo == ATAJO_PERSONALIZADO or ultima is None:
        return None
    if atajo == ATAJO_MES:
        return ultima - timedelta(days=29), ultima
    if atajo == ATAJO_SEMANA:
        return ultima - timedelta(days=6), ultima
    if atajo.startswith("Temporada "):
        temporada = int(atajo.removeprefix("Temporada "))
        if temporada in opciones_["temporadas"]:
            return opciones_["temporadas"][temporada]
    raise ValueError(f'Atajo de fechas "{atajo}" no válido.')
