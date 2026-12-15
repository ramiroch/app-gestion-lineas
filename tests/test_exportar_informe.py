"""Prueba de privacidad de scripts/exportar_informe.py (nombres inventados): sin --con-nombres no aparece ningún nombre
de operador o químico en ningún archivo; con el flag, solo en los de las figuras 05 y 06, nunca en indice.md ni en
resumen_informe.json."""

import importlib.util
from pathlib import Path

import pytest

from tests.test_carga_scott import sesion  # noqa: F401  (fixture)
from tests.test_exportar_reunion import NOMBRES, _texto, base_con_personas  # noqa: F401  (fixture)
from tests.test_inicio import planta  # noqa: F401  (fixture)


def _modulo():
    ruta = Path(__file__).resolve().parent.parent / "scripts" / "exportar_informe.py"
    especificacion = importlib.util.spec_from_file_location("exportar_informe", ruta)
    modulo = importlib.util.module_from_spec(especificacion)
    especificacion.loader.exec_module(modulo)
    return modulo


@pytest.mark.parametrize("con_nombres", [False, True])
def test_nombres_solo_con_el_flag_y_solo_en_05_y_06(base_con_personas, tmp_path, con_nombres):  # noqa: F811
    sesion_, planta_ = base_con_personas
    modulo = _modulo()
    figuras = modulo.exportar(sesion_, planta_, 2026, tmp_path, con_nombres=con_nombres, png=False,
                              avisar=lambda *_: None)
    archivos = sorted(tmp_path.iterdir())
    assert {"indice.md", "resumen_informe.json"} <= {a.name for a in archivos}
    assert any(f.codigo == "05" and f.motivo is None for f in figuras)
    con_nombre = {a.name for a in archivos if any(n in _texto(a) for n in NOMBRES)}
    if not con_nombres:
        assert con_nombre == set()
        assert "Operador A" in _texto(next(a for a in archivos if a.name.startswith("05") and a.suffix == ".xlsx"))
    else:
        assert modulo.PERSONAS == ("05", "06")
        assert con_nombre and all(n.startswith(modulo.PERSONAS) for n in con_nombre)
