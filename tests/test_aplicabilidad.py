"""Pruebas de core/aplicabilidad.py: qué análisis aplican a cada planta según sus datos."""

from datetime import date, datetime

from sqlalchemy import select

from core.aplicabilidad import (ANALISTA, BRIX, JUGO, MOTIVOS, PARADAS, PLC, TITULACION, TURNO_T, aplicabilidad)
from core.models import AnalisisScott, ParadaPlanta, Planta, Proceso, PuntoMuestreo
from tests.test_carga_scott import sesion  # noqa: F401  (fixture)


def test_sin_datos_no_aplica_y_con_datos_aplica(sesion):  # noqa: F811
    planta = sesion.scalars(select(Planta)).one()
    vacia = aplicabilidad(sesion, planta.id)
    assert vacia[TITULACION] == MOTIVOS[TITULACION] and vacia[PLC] == MOTIVOS[PLC] and vacia[JUGO] == MOTIVOS[JUGO]
    assert vacia[TURNO_T] is None                                          # la planta de prueba tiene M, T y N
    punto = sesion.scalars(select(PuntoMuestreo).where(PuntoMuestreo.tipo == "emulsión")).first()
    proceso = Proceso(planta_id=planta.id, temporada=2026, numero=1)
    sesion.add(proceso)
    sesion.flush()
    sesion.add(AnalisisScott(punto_muestreo=punto, proceso_id=proceso.id, fecha_hora=datetime(2026, 7, 1, 8),
                             valor_reportado=0.9, brix=4.0, cargado_por="prueba"))
    sesion.add(ParadaPlanta(planta_id=planta.id, fecha_produccion=date(2026, 7, 1), minutos=60, cargado_por="prueba"))
    sesion.commit()
    con = aplicabilidad(sesion, planta.id)
    assert con[BRIX] is None and con[PARADAS] is None
    assert con[TITULACION] is not None and con[ANALISTA] is not None       # valor reportado, sin analista
