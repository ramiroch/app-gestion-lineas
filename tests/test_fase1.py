"""Pruebas de core/fase1.py: límites de la temporada base y alertas de la siguiente como histórico."""

from datetime import datetime, timedelta

import pandas as pd
import pytest
from sqlalchemy import delete, select

from core.alertas import HISTORICO
from core.carga_scott import SIN_EVALUAR, guardar_ronda
from core.fase1 import HISTORICO_IMPORTACION, cargar_fase1_e_historico
from core.models import Alerta, AlertaDato, LimitesControl, Planta, Proceso, TurnoEvaluado
from tests.test_carga_scott import sesion  # noqa: F401  (fixture)


def _ronda(momento, proceso_id, salida_ml):
    """Ronda de los 3 eBOE (como tests.test_carga_scott.ronda) con el proceso que se pasa."""
    v = (momento.hour * 7 + momento.day * 3) % 5                 # variación irregular entre turnos
    eboes = {n: {"entrada": {"g": 10.0, "ml": 10.0 + 0.2 * (n - 1) + 0.1 * v, "peso_fruta_kg": 8.0, "n_frutos": 40},
                 "salida": {"g": 10.0, "ml": salida_ml[n]},
                 "emulsion": {"g": 10.0, "ml": 25.0 + v, "brix": 4.0 + 0.1 * v, "ph": 5.5 + 0.1 * v},
                 "operacion": {"programa": "N3", "tph": 11.0}} for n in (1, 2, 3)}
    return {"fecha_hora": momento, "proceso_id": proceso_id, "analista": "Ana", "fruta": "N Val S/R",
            "normalidad": {"entrada": 0.1, "salida": 0.01, "emulsion": 0.1}, "eboes": eboes}


def _cargar(sesion, inicio, rondas, proceso_id, salida=lambda k: {1: 10.0 + (k * 7) % 5, 2: 11.0 + (k * 3) % 5, 3: 10.5 + (k * 5) % 3}):  # noqa: F811
    planta = sesion.scalars(select(Planta)).one()
    for k in range(rondas):
        momento = inicio + timedelta(hours=2 * k)
        datos = _ronda(momento, proceso_id, salida(k))
        guardar_ronda(sesion, planta, datos, "prueba", ahora=momento)


def test_fase1_con_la_base_y_alertas_historicas(sesion):  # noqa: F811
    planta = sesion.scalars(select(Planta)).one()
    with pytest.raises(ValueError, match="ya tiene"):           # el fixture trae límites vigentes
        cargar_fase1_e_historico(sesion, planta, 2025, 2026, "prueba", datetime(2026, 12, 1))
    sesion.execute(delete(LimitesControl))
    base = Proceso(numero=1, temporada=2025, planta=planta)
    sesion.add(base)
    sesion.commit()
    actual = sesion.scalars(select(Proceso).where(Proceso.temporada == 2026)).one().id
    _cargar(sesion, datetime(2025, 7, 1, 6, 10), 24, base.id)
    # 2026: dos turnos seguidos con la salida muy alta (eficiencia ~60 %) después de turnos normales
    _cargar(sesion, datetime(2026, 7, 1, 6, 10), 24, actual,
            salida=lambda k: {1: 40.0, 2: 40.0, 3: 40.0} if 8 <= k < 16 else {1: 10.0 + (k * 7) % 5, 2: 11.0 + (k * 3) % 5, 3: 10.5 + (k * 5) % 3})
    for tabla in (AlertaDato, Alerta, TurnoEvaluado):           # lo que evaluó la carga (sin límites): se rehace
        sesion.execute(delete(tabla))
    sesion.commit()
    resumen = cargar_fase1_e_historico(sesion, planta, 2025, 2026, "prueba", datetime(2026, 12, 1))
    limites = resumen["limites"].set_index(["variable", "equipo"])
    assert len(limites.loc["eficiencia"]) == 3 and pd.isna(limites.loc[("aceite_emulsion", "eBOE 1"), "inmediata"])
    assert limites.loc[("ph", "Planta"), "reglas_alerta"] == "rango"
    vigentes = sesion.scalars(select(LimitesControl).where(LimitesControl.variable == "eficiencia")).all()
    assert all(l.vigente and l.base_hasta.year == 2025 for l in vigentes)
    marcas = {t.evaluado_por for t in sesion.scalars(select(TurnoEvaluado))}
    assert marcas == {HISTORICO_IMPORTACION, f"fase I 2025 {SIN_EVALUAR}"}
    assert resumen["turnos"]["evaluados"] > 0 and resumen["turnos"]["base"] > 0
    alertas = sesion.scalars(select(Alerta)).all()
    assert alertas and all(a.estado == HISTORICO for a in alertas)
    assert any(a.variable == "eficiencia" and a.regla == "1" for a in alertas)
    with pytest.raises(ValueError, match="ya tiene"):           # no se carga dos veces
        cargar_fase1_e_historico(sesion, planta, 2025, 2026, "prueba", datetime(2026, 12, 1))


def test_completar_fruta_con_la_de_la_temporada():
    from core.fase1 import completar_fruta
    serie = pd.DataFrame({"temporada": [2025, 2025, 2025, 2026], "fruta": ["limón", None, "limón", None]})
    frutas = completar_fruta({"x": serie})["x"]["fruta"]
    assert list(frutas[:3]) == ["limón"] * 3 and pd.isna(frutas.iloc[3])            # 2026: no hay de dónde sacarla
