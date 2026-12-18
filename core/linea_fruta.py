"""Línea de fruta de cada eBOE por temporada (tabla LineaFrutaEboe, hoja LineaFruta de los maestros).

En una planta que tamaña la fruta antes de los eBOE, cada eBOE procesa la fruta grande o la chica, y eso puede
cambiar de una temporada a otra (por ejemplo, en una temporada el eBOE 1 lleva la grande y en la siguiente la chica).
Por eso las comparaciones entre eBOE tienen que mostrar qué fruta llevaba cada uno: sin eso, una diferencia de
eficiencia entre eBOE puede ser de la fruta y no del equipo. Si además el eBOE tiene un miniBOE en serie y la salida
se muestrea después del mini, el resultado es del eBOE + mini (no se puede separar).

- lineas_fruta(): la configuración de la planta como tabla (eboe, temporada, linea_fruta, con_miniboe).
- etiqueta_eboe(): "eBOE 1 (fruta chica + mini)", el nombre que se muestra en las comparaciones.
- agregar_linea_fruta(): agrega esas columnas a una tabla por eBOE y temporada (tabla_analisis, por ejemplo).
Una planta sin configuración (LEDESMA, SMNI) no cambia: la etiqueta queda "eBOE n".
"""

import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session

from core.models import Equipo, Linea, LineaFrutaEboe

COLUMNAS = ["eboe", "temporada", "linea_fruta", "con_miniboe"]


def lineas_fruta(sesion: Session, planta_id: int) -> pd.DataFrame:
    """Línea de fruta de los eBOE de la planta: una fila por eBOE (número) y temporada, con linea_fruta (uno de
    models.LINEAS_FRUTA) y con_miniboe (bool). Vacía si la planta no la tiene cargada."""
    filas = sesion.execute(
        select(Equipo.numero, LineaFrutaEboe.temporada, LineaFrutaEboe.linea_fruta, LineaFrutaEboe.con_miniboe)
        .join(LineaFrutaEboe.equipo).join(Equipo.linea).where(Linea.planta_id == planta_id)
        .order_by(LineaFrutaEboe.temporada, Equipo.numero)).all()
    tabla = pd.DataFrame([tuple(f) for f in filas], columns=COLUMNAS)
    return tabla.astype({"eboe": int, "temporada": int, "con_miniboe": bool}) if not tabla.empty else tabla


def etiqueta_eboe(numero: int, linea_fruta: str | None = None, con_miniboe: bool = False) -> str:
    """Nombre del eBOE para las comparaciones: "eBOE 1" o, con la línea de fruta, "eBOE 1 (fruta chica + mini)",
    "eBOE 2 (fruta grande)", "eBOE 1 (toda la fruta + mini)". Sin línea de fruta y con mini: "eBOE 1 + mini"."""
    if numero is None or pd.isna(numero):
        raise ValueError("Falta el número de eBOE.")
    base = f"eBOE {int(numero)}"
    sin_linea = linea_fruta is None or (isinstance(linea_fruta, float) and pd.isna(linea_fruta))
    mini = " + mini" if con_miniboe is True else ""
    if sin_linea:
        return base + mini
    return f"{base} ({linea_fruta}{mini})"


def agregar_linea_fruta(tabla: pd.DataFrame, lineas: pd.DataFrame) -> pd.DataFrame:
    """La tabla con linea_fruta, con_miniboe y eboe_etiqueta (etiqueta_eboe) de cada fila, por eBOE y temporada.

    tabla lleva "eboe" y "temporada"; lineas: lineas_fruta(). Las filas sin configuración (otra planta, o una temporada
    que no está en la hoja) quedan con linea_fruta vacía, con_miniboe False y la etiqueta "eBOE n". No cambia el orden
    ni el índice de la tabla.
    """
    for columna in ("eboe", "temporada"):
        if columna not in tabla:
            raise ValueError(f'La tabla necesita la columna "{columna}" para agregar la línea de fruta.')
    salida = tabla.drop(columns=["linea_fruta", "con_miniboe", "eboe_etiqueta"], errors="ignore")
    if lineas.empty:
        salida = salida.assign(linea_fruta=None, con_miniboe=False)
    else:
        claves = {(int(f.eboe), int(f.temporada)): (f.linea_fruta, bool(f.con_miniboe))
                  for f in lineas.itertuples(index=False)}
        valores = [claves.get((int(e), int(t)), (None, False)) if pd.notna(e) and pd.notna(t) else (None, False)
                   for e, t in zip(salida["eboe"], salida["temporada"])]
        salida = salida.assign(linea_fruta=[v[0] for v in valores], con_miniboe=[v[1] for v in valores])
    salida["eboe_etiqueta"] = [etiqueta_eboe(e, l, m) if pd.notna(e) else None
                               for e, l, m in zip(salida["eboe"], salida["linea_fruta"], salida["con_miniboe"])]
    return salida
