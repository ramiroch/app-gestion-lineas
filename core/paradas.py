"""Paradas de planta (tabla ParadaPlanta): horas sin procesar por motivo y por mes, turno de la parada (inferido) y
eficiencia de los días y turnos con parada contra los que no tuvieron.

Fuente: hoja DT de SMNI (core.importar_smni.importar_dt): un registro por día de producción con los minutos sin
procesar y el motivo (MOTIVOS_PARADA; vacío = "sin motivo").

Turno de la parada: la hoja DT trae solo el día y los minutos. Durante una parada el laboratorio no muestrea, así que
la parada se ubica en el hueco más largo entre muestras del laboratorio de ese día de producción; su turno es el del
punto medio del hueco (core.turnos.turno_de). Es una inferencia: si el hueco más largo no se distingue del paso normal
del muestreo (no pasa de PASO_NORMAL_H o hay dos huecos iguales), el turno queda "no identificado" y la parada no entra
en la comparación por turno (sí en la del día).
"""

from datetime import date, datetime, timedelta

import pandas as pd
from scipy import stats
from sqlalchemy import select
from sqlalchemy.orm import Session

from core.estadistica import media_ponderada_por_turno
from core.models import ParadaPlanta, Planta
from core.proceso import resumen_proceso
from core.turnos import fecha_produccion, turno_de

SIN_MOTIVO = "sin motivo"
PASO_NORMAL_H = 1.0          # paso normal entre rondas del laboratorio (h): un hueco más largo puede ser una parada
NO_IDENTIFICADO = "no identificado"
# Categorías de la comparación (en este orden en las tablas)
DIA_PARADA, DIA_SIGUIENTE, SIN_PARADA = "día de la parada", "día siguiente", "sin parada"
TURNO_PARADA, TURNO_SIGUIENTE, OTROS_TURNOS = "turno de la parada", "turno siguiente", "turnos sin parada"
COLUMNAS_PARADAS = ["fecha_produccion", "minutos", "horas", "motivo", "texto_motivo"]


def tabla_paradas(sesion: Session, planta_id: int) -> pd.DataFrame:
    """Paradas de la planta: fecha_produccion (date), minutos, horas (minutos / 60), motivo (SIN_MOTIVO si está vacío)
    y texto_motivo (el texto original de la planilla). Los días sin dato de minutos quedan con minutos vacíos."""
    filas = [{"fecha_produccion": p.fecha_produccion, "minutos": p.minutos,
              "horas": p.minutos / 60 if p.minutos is not None else None,
              "motivo": p.motivo or SIN_MOTIVO, "texto_motivo": p.texto_motivo}
             for p in sesion.scalars(select(ParadaPlanta).where(ParadaPlanta.planta_id == planta_id)
                                     .order_by(ParadaPlanta.fecha_produccion))]
    return pd.DataFrame(filas, columns=COLUMNAS_PARADAS)


def con_parada(paradas: pd.DataFrame) -> pd.DataFrame:
    """Solo los días con tiempo sin procesar (minutos > 0)."""
    return paradas[pd.to_numeric(paradas["minutos"], errors="coerce").fillna(0) > 0]


def del_periodo(paradas: pd.DataFrame, desde: date | None, hasta: date | None) -> pd.DataFrame:
    """Paradas con fecha de producción entre desde y hasta (inclusive; None = sin límite)."""
    fechas = pd.to_datetime(paradas["fecha_produccion"]).dt.date
    dentro = pd.Series(True, index=paradas.index)
    if desde is not None:
        dentro &= fechas >= desde
    if hasta is not None:
        dentro &= fechas <= hasta
    return paradas[dentro]


def resumen_paradas(paradas: pd.DataFrame) -> dict:
    """Horas sin procesar de un conjunto de paradas (por ejemplo, las del período).

    Devuelve horas (Σ minutos / 60), dias (días con minutos > 0) y por_motivo: lista de {motivo, dias, horas}
    ordenada de más a menos horas. Sin paradas: horas 0 y lista vacía.
    """
    paradas = con_parada(paradas)
    por_motivo = (paradas.groupby("motivo").agg(dias=("minutos", "size"), horas=("horas", "sum"))
                  .reset_index().sort_values("horas", ascending=False))
    return {"horas": float(paradas["horas"].sum()) if len(paradas) else 0.0, "dias": len(paradas),
            "por_motivo": por_motivo.to_dict("records")}


def horas_por_motivo_y_mes(paradas: pd.DataFrame) -> pd.DataFrame:
    """Horas sin procesar por motivo (filas) y mes (columnas "AAAA-MM"), con la columna Total y la fila Total.
    También la columna Días (días con parada de cada motivo). Vacía si no hay paradas."""
    paradas = con_parada(paradas)
    if paradas.empty:
        return pd.DataFrame()
    datos = paradas.assign(mes=pd.to_datetime(paradas["fecha_produccion"]).dt.strftime("%Y-%m"))
    tabla = datos.pivot_table(index="motivo", columns="mes", values="horas", aggfunc="sum")
    tabla["Total"] = tabla.sum(axis=1)
    tabla.insert(0, "Días", datos.groupby("motivo").size())
    tabla = tabla.sort_values("Total", ascending=False)
    tabla.loc["Total"] = tabla.sum(axis=0, min_count=1)
    tabla.index.name = "Motivo"
    return tabla


# ---------------------------------------------------------------- turno de la parada (inferido)

def turno_de_la_parada(paradas: pd.DataFrame, momentos: pd.Series, planta: Planta) -> pd.DataFrame:
    """Turno de cada parada, inferido del hueco más largo entre muestras del laboratorio de su día de producción.

    momentos: fecha y hora de las muestras del laboratorio de la planta (se usan las horas distintas). Para cada día
    con parada se miran los huecos entre muestras consecutivas que tocan el día (se suma la última muestra anterior al
    día y la primera posterior). El turno es el del punto medio del hueco más largo si ese punto medio cae dentro del
    día y el hueco pasa de PASO_NORMAL_H y es el único con ese largo; si no, NO_IDENTIFICADO.
    Columnas: las de paradas + turno, hueco_h, hueco_desde, hueco_hasta.
    """
    horas = pd.Series(sorted(pd.to_datetime(pd.Series(momentos)).dropna().unique()))
    filas = []
    for parada in con_parada(paradas).to_dict("records"):
        dia = pd.Timestamp(parada["fecha_produccion"]).date()
        inicio = datetime.combine(dia, planta.hora_inicio_dia)
        fin = inicio + timedelta(days=1)
        antes, despues = horas[horas < inicio], horas[horas >= fin]
        dentro = horas[(horas >= inicio) & (horas < fin)]
        puntos = ([antes.iloc[-1]] if len(antes) else []) + list(dentro) + ([despues.iloc[0]] if len(despues) else [])
        huecos = sorted(((b - a, a, b) for a, b in zip(puntos, puntos[1:])), reverse=True)
        turno, largo, desde, hasta = NO_IDENTIFICADO, None, None, None
        if huecos:
            largo, desde, hasta = huecos[0]
            medio = desde + largo / 2
            unico = len(huecos) == 1 or huecos[1][0] < largo
            if (largo > pd.Timedelta(hours=PASO_NORMAL_H) and unico
                    and fecha_produccion(planta, medio.to_pydatetime()) == dia):
                turno = turno_de(planta, medio.to_pydatetime()).nombre
            largo = largo.total_seconds() / 3600
        filas.append({**parada, "turno": turno, "hueco_h": largo, "hueco_desde": desde, "hueco_hasta": hasta})
    return pd.DataFrame(filas, columns=COLUMNAS_PARADAS + ["turno", "hueco_h", "hueco_desde", "hueco_hasta"])


def orden_turnos(planta: Planta) -> list[str]:
    """Nombres de los turnos en el orden del día de producción (el que empieza a la hora de inicio del día, primero)."""
    return [t.nombre for t in sorted(planta.turnos, key=lambda t: (t.hora_inicio < planta.hora_inicio_dia,
                                                                     t.hora_inicio))]


def turno_siguiente(dia: date, turno: str, orden: list[str]) -> tuple[date, str]:
    """El turno que sigue a (día, turno): el próximo del mismo día o el primero del día siguiente."""
    k = orden.index(turno)
    return (dia, orden[k + 1]) if k + 1 < len(orden) else (dia + timedelta(days=1), orden[0])


# ---------------------------------------------------------------- eficiencia alrededor de las paradas

def categorias_de_dias(dias: pd.Series, paradas: pd.DataFrame) -> pd.DataFrame:
    """Categoría de cada día: DIA_PARADA (con minutos > 0; motivo de esa parada), DIA_SIGUIENTE (el día después de
    una parada, si no tuvo la suya; motivo de la parada anterior) o SIN_PARADA. Columnas fecha_produccion, categoria
    y motivo (vacío en SIN_PARADA)."""
    con = con_parada(paradas)
    motivo_de = {pd.Timestamp(f).date(): m for f, m in zip(con["fecha_produccion"], con["motivo"])}
    filas = []
    for dia in pd.to_datetime(pd.Series(dias)).dt.date:
        if dia in motivo_de:
            filas.append({"fecha_produccion": dia, "categoria": DIA_PARADA, "motivo": motivo_de[dia]})
        elif dia - timedelta(days=1) in motivo_de:
            filas.append({"fecha_produccion": dia, "categoria": DIA_SIGUIENTE,
                          "motivo": motivo_de[dia - timedelta(days=1)]})
        else:
            filas.append({"fecha_produccion": dia, "categoria": SIN_PARADA, "motivo": None})
    return pd.DataFrame(filas, columns=["fecha_produccion", "categoria", "motivo"])


def categorias_de_turnos(turnos: pd.DataFrame, paradas_con_turno: pd.DataFrame, orden: list[str]) -> pd.DataFrame:
    """Categoría de cada turno (fecha_produccion, turno): TURNO_PARADA (el turno inferido de la parada), TURNO_SIGUIENTE
    (el que le sigue, si no es a su vez el de otra parada) u OTROS_TURNOS (turnos sin parada: los de días sin parada
    y los que no son el de la parada ni el siguiente). Los turnos de un día con parada cuyo turno no se identificó
    quedan afuera (categoría vacía): no se sabe si tuvieron la parada. paradas_con_turno: turno_de_la_parada()."""
    parada_en, siguiente_de, dias_sin_identificar = {}, {}, set()
    for p in paradas_con_turno.to_dict("records"):
        dia = pd.Timestamp(p["fecha_produccion"]).date()
        if p["turno"] == NO_IDENTIFICADO:
            dias_sin_identificar.add(dia)
            continue
        parada_en[(dia, p["turno"])] = p["motivo"]
        siguiente_de[turno_siguiente(dia, p["turno"], orden)] = p["motivo"]
    filas = []
    for dia, turno in zip(pd.to_datetime(turnos["fecha_produccion"]).dt.date, turnos["turno"]):
        clave = (dia, turno)
        if clave in parada_en:
            categoria, motivo = TURNO_PARADA, parada_en[clave]
        elif clave in siguiente_de:
            categoria, motivo = TURNO_SIGUIENTE, siguiente_de[clave]
        elif dia in dias_sin_identificar:
            categoria, motivo = None, None
        else:
            categoria, motivo = OTROS_TURNOS, None
        filas.append({"fecha_produccion": dia, "turno": turno, "categoria": categoria, "motivo": motivo})
    return pd.DataFrame(filas, columns=["fecha_produccion", "turno", "categoria", "motivo"])


def eficiencia_por_turno(pares: pd.DataFrame, toneladas: pd.DataFrame, produccion: pd.DataFrame) -> pd.DataFrame:
    """Por turno de producción: eficiencia eBOE (%, media de los pares del turno), eficiencia de proceso (%, la de
    Análisis › Proceso con el registro aprobado del turno: rendimiento del turno / aceite en fruta de entrada del
    turno) y fruta_t. pares: core.analisis.pares_con_emulsion() con eficiencia_pct; produccion: registros aprobados.
    Columnas fecha_produccion (como en pares), turno, eficiencia_eboe, eficiencia_proceso, fruta_t, n_pares."""
    columnas = ["fecha_produccion", "turno", "eficiencia_eboe", "eficiencia_proceso", "fruta_t", "n_pares"]
    if pares.empty:
        return pd.DataFrame(columns=columnas)
    por_turno = ({(pd.Timestamp(d), t): sub for (d, t), sub in produccion.groupby(["fecha_produccion", "turno"])}
                 if len(produccion) else {})
    filas = []
    for (dia, turno), sub in pares.groupby(["fecha_produccion", "turno"], sort=True):
        totales = resumen_proceso(sub, toneladas, por_turno.get((pd.Timestamp(dia), turno),
                                                                produccion.iloc[0:0]))["totales"]
        filas.append({"fecha_produccion": dia, "turno": turno,
                      "eficiencia_eboe": media_ponderada_por_turno(sub, "eficiencia_pct", toneladas)["valor"],
                      "eficiencia_proceso": totales["eficiencia_proceso"], "fruta_t": totales["fruta_t"],
                      "n_pares": len(sub)})
    return pd.DataFrame(filas, columns=columnas)


def comparar_con_paradas(valores: pd.DataFrame, categorias: pd.DataFrame, columna: str, referencia: str,
                         claves: list[str]) -> pd.DataFrame:
    """Mediana de una columna por categoría y motivo, contra la categoría de referencia (SIN_PARADA u OTROS_TURNOS).

    valores y categorias se unen por claves (["fecha_produccion"] o ["fecha_produccion", "turno"]). Por cada
    categoría (todas juntas: motivo "todos"; y por motivo): n, mediana, diferencia de medianas contra la referencia
    (puntos) y p de Mann-Whitney contra la referencia (vacío si alguno de los dos lados tiene menos de 3 datos).
    """
    datos = valores.assign(fecha_produccion=pd.to_datetime(valores["fecha_produccion"]).dt.date).merge(
        categorias, on=claves).dropna(subset=[columna, "categoria"])
    base = datos.loc[datos["categoria"] == referencia, columna]
    mediana_base = float(base.median()) if len(base) else None
    filas = [{"categoria": referencia, "motivo": "todos", "n": len(base), "mediana": mediana_base,
              "diferencia": None, "p": None}]
    for categoria, sub in datos[datos["categoria"] != referencia].groupby("categoria", sort=False):
        grupos = [("todos", sub)] + [(m, s) for m, s in sub.groupby("motivo", sort=True)]
        for motivo, grupo in grupos:
            mediana = float(grupo[columna].median())
            p = (float(stats.mannwhitneyu(grupo[columna], base, alternative="two-sided").pvalue)
                 if len(grupo) >= 3 and len(base) >= 3 else None)
            filas.append({"categoria": categoria, "motivo": motivo, "n": len(grupo), "mediana": mediana,
                          "diferencia": mediana - mediana_base if mediana_base is not None else None, "p": p})
    return pd.DataFrame(filas, columns=["categoria", "motivo", "n", "mediana", "diferencia", "p"])


def meses_con_paradas(paradas: pd.DataFrame) -> set[tuple[int, int]]:
    """(año, mes) de los meses con alguna parada: para comparar dentro de los mismos meses (la fruta y el clima
    cambian en la temporada, y en SMNI las paradas están solo en ago–oct)."""
    fechas = pd.to_datetime(con_parada(paradas)["fecha_produccion"])
    return set(zip(fechas.dt.year, fechas.dt.month))


def solo_meses(datos: pd.DataFrame, meses: set[tuple[int, int]]) -> pd.DataFrame:
    """Las filas de datos (con fecha_produccion) de los meses dados."""
    fechas = pd.to_datetime(datos["fecha_produccion"])
    return datos[[(a, m) in meses for a, m in zip(fechas.dt.year, fechas.dt.month)]]


def textos_paradas(paradas: pd.DataFrame) -> list[str]:
    """"15/09/2026: CIP general, 3,0 h" por cada día con parada (minutos > 0), en orden: para el detalle de una alerta."""
    con = con_parada(paradas).sort_values("fecha_produccion")
    return [f"{pd.Timestamp(f):%d/%m/%Y}: {m}, {h:.1f} h".replace(".", ",")
            for f, m, h in zip(con["fecha_produccion"], con["motivo"], con["horas"])]
