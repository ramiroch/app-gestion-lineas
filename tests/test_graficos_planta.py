"""Gráficos de app/graficos.py con datos de una planta de programas numéricos y paradas (SMNI): se arman sin errores,
con los programas en su orden y las bandas de los días con parada."""

import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))

import graficos  # noqa: E402
from core.programa import combinaciones, uso_de_programas  # noqa: E402


def _pares():
    return pd.DataFrame({"eboe": [1] * 9, "programa": ["9"] * 3 + ["11,5"] * 3 + ["10"] * 3, "tph": [12.0] * 9,
                         "eficiencia_pct": [80.0, 81.0, 82.0, 88.0, 89.0, 90.0, 85.0, 85.0, 86.0]})


def test_burbujas_y_uso_con_programas_numericos():
    combos = combinaciones(_pares(), tipo="número")
    figura, claves = graficos.burbujas(combos, "número")
    assert [t.name for t in figura.data] == ["9", "10", "11,5"]                    # por su valor, no alfabético
    assert len({t.marker.color for t in figura.data}) == 3
    uso = uso_de_programas(_pares(), "número")
    barras = graficos.barras_uso(uso, "número")
    assert list(barras.layout.xaxis.categoryarray) == ["9", "10", "11,5"]


def test_serie_diaria_con_bandas_de_parada():
    dias = pd.DataFrame({"fecha_produccion": pd.to_datetime(["2026-08-01", "2026-08-02"]),
                         "eficiencia_proceso": [80.0, 84.0], "fruta_t": [400.0, 420.0]})
    paradas = pd.DataFrame({"fecha_produccion": [pd.Timestamp("2026-08-01").date()], "horas": [3.0],
                            "motivo": ["CIP general"]})
    figura = graficos.serie_diaria_con_paradas(dias, "eficiencia_proceso", "Eficiencia de proceso", "%", "%", 1,
                                               paradas)
    assert len(figura.layout.shapes) == 1                                          # una banda por día con parada
    assert "Parada: CIP general · 3,0 h" in figura.data[0].customdata[0][2]
