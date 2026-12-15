"""Pruebas de core/paradas.py: horas sin procesar por motivo y mes, turno de la parada (inferido del hueco del
laboratorio) y comparación de la eficiencia de los días y turnos con parada."""

from datetime import date, datetime, time

import pandas as pd
import pytest

from core.models import Cliente, ParadaPlanta, Planta, Turno
from core.paradas import (DIA_PARADA, DIA_SIGUIENTE, NO_IDENTIFICADO, OTROS_TURNOS, SIN_MOTIVO, SIN_PARADA,
                          TURNO_PARADA, TURNO_SIGUIENTE, categorias_de_dias, categorias_de_turnos,
                          comparar_con_paradas, del_periodo, horas_por_motivo_y_mes, meses_con_paradas, orden_turnos,
                          resumen_paradas, solo_meses, tabla_paradas, textos_paradas, turno_de_la_parada,
                          turno_siguiente)
from tests.test_carga_scott import sesion  # noqa: F401  (fixture)


def _paradas(*filas) -> pd.DataFrame:
    """(día, minutos, motivo) → la tabla de tabla_paradas()."""
    return pd.DataFrame([{"fecha_produccion": d, "minutos": m, "horas": m / 60 if m is not None else None,
                          "motivo": motivo or SIN_MOTIVO, "texto_motivo": None} for d, m, motivo in filas])


@pytest.fixture
def planta_dos_turnos():
    """Planta con turnos M 06:00–17:59 y N 18:00–05:59 (como SMNI), sin base."""
    planta = Planta(nombre="Sur", pais="Sudáfrica", cliente=Cliente(nombre="S", pais="Sudáfrica"),
                    hora_inicio_dia=time(6))
    planta.turnos = [Turno(nombre="N", hora_inicio=time(18), hora_fin=time(5, 59)),
                     Turno(nombre="M", hora_inicio=time(6), hora_fin=time(17, 59))]
    return planta


def test_tabla_paradas_lee_la_base_con_sin_motivo(sesion):  # noqa: F811
    planta = sesion.query(Planta).one()
    sesion.add_all([ParadaPlanta(planta_id=planta.id, fecha_produccion=date(2026, 8, 2), minutos=90,
                                 motivo="CIP general", texto_motivo="YES", cargado_por="prueba"),
                    ParadaPlanta(planta_id=planta.id, fecha_produccion=date(2026, 8, 1), minutos=30, cargado_por="prueba")])
    sesion.commit()
    tabla = tabla_paradas(sesion, planta.id)
    assert list(tabla["fecha_produccion"]) == [date(2026, 8, 1), date(2026, 8, 2)]
    assert list(tabla["motivo"]) == [SIN_MOTIVO, "CIP general"] and list(tabla["horas"]) == [0.5, 1.5]


def test_resumen_y_tabla_por_motivo_y_mes():
    paradas = _paradas((date(2026, 8, 30), 180, "CIP general"), (date(2026, 9, 1), 120, "CIP general"),
                       (date(2026, 9, 2), 60, "limpieza de centrífugas"), (date(2026, 9, 3), 0, "fin de temporada"),
                       (date(2026, 9, 4), None, None))
    resumen = resumen_paradas(paradas)
    assert resumen["horas"] == 6 and resumen["dias"] == 3          # sin los de 0 minutos ni sin dato
    assert resumen["por_motivo"][0] == {"motivo": "CIP general", "dias": 2, "horas": 5.0}
    tabla = horas_por_motivo_y_mes(paradas)
    assert tabla.loc["CIP general", "2026-08"] == 3 and tabla.loc["CIP general", "2026-09"] == 2
    assert tabla.loc["Total", "Total"] == 6 and tabla.loc["CIP general", "Días"] == 2
    assert horas_por_motivo_y_mes(_paradas((date(2026, 9, 3), 0, None))).empty
    assert len(del_periodo(paradas, date(2026, 9, 1), date(2026, 9, 2))) == 2
    assert len(del_periodo(paradas, None, None)) == 5
    assert textos_paradas(paradas)[0] == "30/08/2026: CIP general, 3,0 h"


def test_turno_de_la_parada_por_el_hueco_del_laboratorio(planta_dos_turnos):
    # Día 01/08: muestras cada hora salvo de 06:00 a 10:00 (CIP en el turno M). Día 02/08: muestras cada hora sin
    # huecos (no se distingue). Día 03/08: hueco de 19:00 a 23:00 (turno N).
    momentos = [datetime(2026, 8, 1, h) for h in range(6, 24) if not 6 < h < 10] + \
        [datetime(2026, 8, 2, h) for h in range(0, 24)] + [datetime(2026, 8, 3, h) for h in range(0, 24)] + \
        [datetime(2026, 8, 4, h) for h in range(0, 24) if not 19 < h < 23]
    paradas = _paradas((date(2026, 8, 1), 150, "CIP general"), (date(2026, 8, 2), 60, "limpieza de centrífugas"),
                       (date(2026, 8, 4), 200, None))
    tabla = turno_de_la_parada(paradas, pd.Series(momentos), planta_dos_turnos)
    assert list(tabla["turno"]) == ["M", NO_IDENTIFICADO, "N"]
    assert tabla["hueco_h"].iloc[0] == 4 and tabla["hueco_hasta"].iloc[0] == pd.Timestamp(2026, 8, 1, 10)


def test_turno_siguiente_y_categorias(planta_dos_turnos):
    orden = orden_turnos(planta_dos_turnos)
    assert orden == ["M", "N"]
    assert turno_siguiente(date(2026, 8, 1), "M", orden) == (date(2026, 8, 1), "N")
    assert turno_siguiente(date(2026, 8, 1), "N", orden) == (date(2026, 8, 2), "M")
    paradas = _paradas((date(2026, 8, 1), 150, "CIP general"), (date(2026, 8, 3), 60, "limpieza de centrífugas"))
    dias = categorias_de_dias(pd.Series(pd.to_datetime(["2026-08-01", "2026-08-02", "2026-08-03", "2026-08-05"])),
                              paradas)
    assert list(dias["categoria"]) == [DIA_PARADA, DIA_SIGUIENTE, DIA_PARADA, SIN_PARADA]
    assert list(dias["motivo"])[:2] == ["CIP general", "CIP general"]
    con_turno = paradas.assign(turno=["N", NO_IDENTIFICADO])
    turnos = pd.DataFrame({"fecha_produccion": pd.to_datetime(["2026-08-01", "2026-08-01", "2026-08-02",
                                                               "2026-08-02", "2026-08-03", "2026-08-04"]),
                           "turno": ["M", "N", "M", "N", "M", "M"]})
    categorias = categorias_de_turnos(turnos, con_turno, orden)
    # el día 03 tuvo una parada sin turno identificado: sus turnos quedan afuera
    assert [None if pd.isna(c) else c for c in categorias["categoria"]] == [
        OTROS_TURNOS, TURNO_PARADA, TURNO_SIGUIENTE, OTROS_TURNOS, None, OTROS_TURNOS]


def test_comparar_con_paradas_medianas_y_mann_whitney():
    valores = pd.DataFrame({"fecha_produccion": pd.date_range("2026-08-01", periods=10),
                            "eficiencia": [80, 81, 82, 83, 84, 70, 71, 72, 90, None]})
    categorias = pd.DataFrame({"fecha_produccion": [d.date() for d in pd.date_range("2026-08-01", periods=10)],
                               "categoria": [SIN_PARADA] * 5 + [DIA_PARADA] * 3 + [DIA_SIGUIENTE] * 2,
                               "motivo": [None] * 5 + ["CIP general"] * 3 + ["CIP general"] * 2})
    tabla = comparar_con_paradas(valores, categorias, "eficiencia", SIN_PARADA, ["fecha_produccion"])
    base = tabla[tabla["categoria"] == SIN_PARADA].iloc[0]
    assert base["n"] == 5 and base["mediana"] == 82
    parada = tabla[(tabla["categoria"] == DIA_PARADA) & (tabla["motivo"] == "todos")].iloc[0]
    assert parada["mediana"] == 71 and parada["diferencia"] == -11 and parada["p"] < 0.05
    siguiente = tabla[(tabla["categoria"] == DIA_SIGUIENTE) & (tabla["motivo"] == "todos")].iloc[0]
    assert siguiente["n"] == 1 and pd.isna(siguiente["p"])          # menos de 3: sin prueba


def test_solo_los_meses_con_paradas():
    paradas = _paradas((date(2026, 8, 1), 150, "CIP general"), (date(2026, 10, 1), 0, None))
    assert meses_con_paradas(paradas) == {(2026, 8)}
    datos = pd.DataFrame({"fecha_produccion": pd.to_datetime(["2026-07-31", "2026-08-15", "2026-10-02"])})
    assert list(solo_meses(datos, {(2026, 8)})["fecha_produccion"].dt.day) == [15]


def test_eficiencia_por_turno_de_eboe_y_de_proceso():
    from core.paradas import eficiencia_por_turno
    dia = pd.Timestamp("2026-08-01")
    pares = pd.DataFrame({"eboe": [1, 2, 1], "fecha_produccion": [dia, dia, dia], "turno": ["M", "M", "N"],
                          "eficiencia_pct": [80.0, 90.0, 70.0], "aceite_fruta": [5.0, 5.0, 6.0],
                          "aceite_salida": [1.0, 0.5, 1.8], "tph": [12.0, 12.0, 12.0], "temporada": [2026] * 3})
    toneladas = pd.DataFrame({"fecha_produccion": [dia, dia], "turno": ["M", "N"], "fruta_t": [100.0, 50.0]})
    produccion = pd.DataFrame({"fecha_produccion": [dia, dia], "turno": ["M", "N"], "fruta_t": [100.0, 50.0],
                               "aceite_envasado_kg": [400.0, 150.0], "jugo_conc_kg": [None, None]})
    tabla = eficiencia_por_turno(pares, toneladas, produccion).set_index("turno")
    assert tabla.loc["M", "eficiencia_eboe"] == 85 and tabla.loc["M", "n_pares"] == 2
    assert tabla.loc["M", "eficiencia_proceso"] == pytest.approx(4.0 / 5.0 * 100)      # 4 kg/MT / 5 kg/MT
    assert tabla.loc["N", "eficiencia_proceso"] == pytest.approx(3.0 / 6.0 * 100)
    assert eficiencia_por_turno(pares.iloc[0:0], toneladas, produccion).empty


def test_ventanas_de_turnos_y_lectura_del_cip(planta_dos_turnos):
    """El turno del CIP envasa menos y el siguiente envasa lo que quedó en los tanques: la ventana de 2 turnos no cae."""
    from core.paradas import VENTANA_SIN_PARADA, comparar_ventanas, eficiencia_en_ventanas, lectura_cip
    dias = pd.date_range("2026-08-01", periods=8)
    filas_p, filas_r = [], []
    for k, dia in enumerate(dias):
        for turno in ("M", "N"):
            filas_p.append({"eboe": 1, "fecha_produccion": dia, "turno": turno, "aceite_fruta": 5.0,
                            "eficiencia_pct": 85.0})
            aceite = 400.0
            if k in (2, 5) and turno == "M":       # CIP en el turno M: 100 kg quedan en los tanques…
                aceite = 300.0
            if k in (2, 5) and turno == "N":       # … y se envasan en el turno N
                aceite = 500.0
            filas_r.append({"fecha_produccion": dia, "turno": turno, "fruta_t": 100.0, "aceite_envasado_kg": aceite})
    pares, produccion = pd.DataFrame(filas_p), pd.DataFrame(filas_r)
    toneladas = produccion[["fecha_produccion", "turno", "fruta_t"]]
    con_turno = _paradas((date(2026, 8, 3), 180, "CIP general"), (date(2026, 8, 6), 180, "CIP general")).assign(
        turno=["M", "M"])
    orden = orden_turnos(planta_dos_turnos)
    uno = eficiencia_en_ventanas(pares, toneladas, produccion, con_turno, orden, 1)
    assert set(uno.loc[uno["categoria"] == "CIP general", "eficiencia_proceso"]) == {60.0}     # 3 kg/MT / 5
    dos = eficiencia_en_ventanas(pares, toneladas, produccion, con_turno, orden, 2)
    assert set(dos.loc[dos["categoria"] == "CIP general", "eficiencia_proceso"]) == {80.0}     # 8 / 2 / 5
    assert (dos["categoria"] == VENTANA_SIN_PARADA).sum() > 0
    tabla = comparar_ventanas(dos).set_index("motivo")
    assert tabla.loc["CIP general", "diferencia"] == 0
    texto = lectura_cip({"diferencia": -1.0, "p": 0.4}, tabla.loc["CIP general"].to_dict())
    assert "no una pérdida" in texto
    assert "no se explica" in lectura_cip({"diferencia": -6.0, "p": 0.001}, {"diferencia": -5.9, "p": 0.001})
