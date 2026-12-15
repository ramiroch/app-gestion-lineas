"""Límites de una temporada base (fase I) y alertas de la temporada siguiente como "histórico", para una planta
nueva (como se hizo con LEDESMA: fase I = 2025 completo, alertas 2026 como histórico).

    python -m core.fase1 --planta "San Miguel Natural Ingredients" --base 2025 --historico 2026 --simular

- Congela los límites I-MR-S por turno (core.limites.congelar_temporada) con la temporada base completa, sin
  exclusiones del usuario, con las convenciones de LEDESMA: aceite en emulsión sin alerta inmediata; pH solo alerta por
  rango (Nelson 1, 2, 3, 5 y S se marcan); "pH emulsión (aviso)" no lleva límites (solo el rango).
- Evalúa cada turno de la temporada histórica en orden (core.carga_scott.evaluar_turno, historico=True): las alertas
  quedan "histórico". Cada turno queda en TurnoEvaluado con evaluado_por HISTORICO_IMPORTACION.
- Los turnos de la temporada base y los de procesos fuera de las comparaciones (verano) quedan en TurnoEvaluado
  "… (sin evaluar)" (core.carga_scott.SIN_EVALUAR): no se evalúan nunca, ni al corregir un dato.
- Los procesos fuera de las comparaciones no entran ni en los límites ni en las alertas.
- Los datos sin fruta (una emulsión sin entrada a la misma hora) toman la fruta más frecuente de su temporada
  (completar_fruta): si no, quedarían como otra fruta, con límites aparte.
Si la planta ya tiene límites vigentes o turnos evaluados, no hace nada (error claro). --simular trabaja sobre una copia
temporal de la base (SQLite).
"""

import argparse
from datetime import datetime

import pandas as pd
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from core.alertas import HISTORICO
from core.analisis import tabla_analisis
from core.carga_scott import DIAS_PREVIOS, SIN_EVALUAR, evaluar_turno
from core.limites import ENTRE_DENTRO, congelar_temporada, series_de_planta
from core.models import Alerta, Equipo, LimitesControl, Linea, Planta, TurnoEvaluado

HISTORICO_IMPORTACION = "histórico (importación)"
VARIABLES_FASE1 = ("eficiencia", "aceite_salida", "aceite_emulsion", "brix", "ph", "cp_pesada", "aceite_descarga")
SIN_INMEDIATA = ("aceite_emulsion",)                 # sin alerta inmediata (como LEDESMA)
REGLAS_PH = {"reglas_alerta": "rango", "reglas_marca": "1,2,3,5,S"}


def completar_fruta(series: dict) -> dict:
    """La fruta (especie) de los datos sin fruta: la más frecuente de esa serie y temporada. Por ejemplo, una emulsión
    sin entrada a la misma hora (la fruta sale de la entrada) quedaría como otra fruta, con límites aparte."""
    completas = {}
    for variable, serie in series.items():
        frecuente = serie.dropna(subset=["fruta"]).groupby("temporada")["fruta"].agg(lambda f: f.mode().iloc[0])
        completas[variable] = serie.assign(fruta=serie["fruta"].fillna(serie["temporada"].map(frecuente)))
    return completas


def _ya_cargada(sesion: Session, planta: Planta) -> str | None:
    equipos = select(Equipo.id).join(Linea).where(Linea.planta_id == planta.id)
    limites = sesion.scalar(select(func.count()).select_from(LimitesControl).where(
        LimitesControl.vigente.is_(True),
        (LimitesControl.planta_id == planta.id) | LimitesControl.equipo_id.in_(equipos)))
    turnos = sesion.scalar(select(func.count()).select_from(TurnoEvaluado).where(TurnoEvaluado.planta_id == planta.id))
    if limites or turnos:
        return (f'La planta "{planta.nombre}" ya tiene {limites} límites vigentes y {turnos} turnos evaluados: no se '
                "carga de nuevo.")
    return None


def cargar_fase1_e_historico(sesion: Session, planta: Planta, base: int, historico: int, quien: str,
                             ahora: datetime, avisar=None) -> dict:
    """Congela los límites de la temporada base y evalúa la histórica (ver el módulo); guarda a medida que avanza
    (como la carga de alertas). Devuelve {"limites": DataFrame (variable, equipo, n, lc, lcs, lci, ...), "alertas":
    DataFrame (variable, regla, estado, ámbito, cantidad), "turnos": {"evaluados", "base", "fuera"}}."""
    error = _ya_cargada(sesion, planta)
    if error:
        raise ValueError(error)
    turnos = {t.nombre: t for t in planta.turnos}
    series = completar_fruta(series_de_planta(sesion, planta.id, solo_comparables=True))
    congelado_por = f"{quien} (fase I entre/dentro, {base} completo)"
    comentario = f"Fase I entre/dentro (I-MR-S) por turno: temporada {base} completa, sin exclusiones del usuario."
    registros = congelar_temporada(sesion, series, base, VARIABLES_FASE1, congelado_por, tipo_carta=ENTRE_DENTRO,
                                   comentario=comentario)
    for registro in registros:
        if registro.variable in SIN_INMEDIATA:
            registro.sigma_alerta_inmediata = None
        if registro.variable == "ph":
            registro.reglas_alerta, registro.reglas_marca = REGLAS_PH["reglas_alerta"], REGLAS_PH["reglas_marca"]
    sesion.commit()

    # turnos con análisis o muestras de centrífugas, por temporada y si son comparables
    analisis = tabla_analisis(sesion, planta.id, con_plc=False)
    claves = {}
    for serie in series.values():
        for dia, turno, temporada in zip(serie["fecha_produccion"], serie["turno"], serie["temporada"]):
            claves[(pd.Timestamp(dia).date(), turno)] = int(temporada)
    fuera = {(pd.Timestamp(d).date(), t) for d, t, c in
             zip(analisis["fecha_produccion"], analisis["turno"], analisis["en_comparaciones"]) if c is False}
    cuenta = {"evaluados": 0, "base": 0, "fuera": 0}
    for (dia, turno), temporada in sorted(claves.items(), key=lambda par: (par[0][0], list(turnos).index(par[0][1])
                                                                            if par[0][1] in turnos else 0)):
        if temporada == historico and (dia, turno) not in fuera:
            # como en la operación diaria (core.carga_scott.series_recientes): los datos de los DIAS_PREVIOS días
            # anteriores alcanzan para las reglas que miran hacia atrás (14 turnos), y es mucho más rápido
            desde, hasta = pd.Timestamp(dia) - pd.Timedelta(days=DIAS_PREVIOS), pd.Timestamp(dia) + pd.Timedelta(days=1)
            recientes = {v: s[(s["fecha_produccion"] >= desde) & (s["fecha_produccion"] <= hasta)]
                         for v, s in series.items()}
            evaluar_turno(sesion, planta, recientes, dia, turno, quien, historico=True)
            marca, cuenta["evaluados"] = HISTORICO_IMPORTACION, cuenta["evaluados"] + 1
            if avisar and cuenta["evaluados"] % 25 == 0:
                avisar(f"{cuenta['evaluados']} turnos evaluados (hasta el {dia:%d/%m/%Y} {turno})")
        elif temporada == base:
            marca, cuenta["base"] = f"fase I {base} {SIN_EVALUAR}", cuenta["base"] + 1
        else:
            continue
        sesion.add(TurnoEvaluado(planta_id=planta.id, fecha_produccion=dia, turno_id=turnos[turno].id,
                                 evaluado_en=ahora, evaluado_por=marca))
        sesion.flush()
    for dia, turno in sorted(fuera):
        if (dia, turno) not in claves or claves[(dia, turno)] != base:
            sesion.add(TurnoEvaluado(planta_id=planta.id, fecha_produccion=dia, turno_id=turnos[turno].id,
                                     evaluado_en=ahora, evaluado_por=f"fuera de las comparaciones {SIN_EVALUAR}"))
            cuenta["fuera"] += 1
    sesion.flush()
    sesion.commit()
    return _resumen(sesion, planta, registros, cuenta)


def _resumen(sesion: Session, planta: Planta, registros: list, cuenta: dict) -> dict:
    limites = pd.DataFrame([{"variable": r.variable, "equipo": sesion.get(Equipo, r.equipo_id).nombre
                             if r.equipo_id else "Planta", "n": r.n, "lc": r.lc, "lcs": r.lcs, "lci": r.lci,
                             "reglas_alerta": r.reglas_alerta, "inmediata": r.sigma_alerta_inmediata}
                            for r in registros])
    equipos = select(Equipo.id).join(Linea).where(Linea.planta_id == planta.id)
    alertas = sesion.scalars(select(Alerta).where(
        (Alerta.planta_id == planta.id) | Alerta.equipo_id.in_(equipos))).all()
    tabla = pd.DataFrame([{"variable": a.variable, "regla": a.regla, "estado": a.estado,
                           "ambito": a.equipo.nombre if a.equipo else "Planta"} for a in alertas],
                         columns=["variable", "regla", "estado", "ambito"])
    return {"limites": limites, "alertas": tabla.groupby(["variable", "regla", "estado"]).size().rename("cantidad")
            .reset_index() if len(tabla) else tabla, "turnos": cuenta, "total_alertas": len(tabla),
            "historicas": int((tabla["estado"] == HISTORICO).sum()) if len(tabla) else 0}


def main() -> None:
    import shutil
    import tempfile
    from pathlib import Path
    from core.db import crear_motor, crear_sesion, ruta_base
    argumentos = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    argumentos.add_argument("--planta", required=True)
    argumentos.add_argument("--base", type=int, required=True, help="temporada de la fase I (límites)")
    argumentos.add_argument("--historico", type=int, required=True, help="temporada que se evalúa como histórico")
    argumentos.add_argument("--quien", default="Ramiro")
    argumentos.add_argument("--simular", action="store_true",
                            help="lo hace sobre una copia temporal de la base: la real no cambia")
    opciones = argumentos.parse_args()
    url = None
    if opciones.simular:
        copia = Path(tempfile.mkdtemp()) / "simulacion.db"
        shutil.copy(ruta_base(), copia)
        url = f"sqlite:///{copia.as_posix()}"
    with crear_sesion(crear_motor(url)) as sesion:
        planta = sesion.scalars(select(Planta).where(Planta.nombre == opciones.planta)).one()
        resumen = cargar_fase1_e_historico(sesion, planta, opciones.base, opciones.historico, opciones.quien,
                                           datetime.now(), avisar=lambda texto: print(texto, flush=True))
    print(("SIMULACIÓN: no se guardó nada\n" if opciones.simular else "") + resumen["limites"].to_string())
    print(resumen["alertas"].to_string())
    print(f"Turnos: {resumen['turnos']} · alertas: {resumen['total_alertas']} ({resumen['historicas']} histórico)")


if __name__ == "__main__":
    main()
