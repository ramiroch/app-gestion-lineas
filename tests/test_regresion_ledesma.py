"""Regresión de LEDESMA: con la base real (data/app.db) y la foto guardada (data/regresion/ledesma.json, ninguna de
las dos se sube), los números del informe de cierre y de la app no cambian. Se saltea si falta alguna. La foto se
saca con python scripts/regresion_ledesma.py --guardar."""

import importlib.util
import json
from pathlib import Path

import pytest
from sqlalchemy import select

from core.db import crear_motor, crear_sesion
from core.models import Planta

RAIZ = Path(__file__).resolve().parent.parent


def _modulo():
    ruta = RAIZ / "scripts" / "regresion_ledesma.py"
    especificacion = importlib.util.spec_from_file_location("regresion_ledesma", ruta)
    modulo = importlib.util.module_from_spec(especificacion)
    especificacion.loader.exec_module(modulo)
    return modulo


def test_normalizar_y_diferencias():
    regresion = _modulo()
    assert regresion.normalizar({"a": 1.123456789123, "b": float("nan"), "c": [1, "x"]}) == {
        "a": 1.123456789, "b": None, "c": [1, "x"]}
    assert regresion.diferencias({"a": 1, "b": {"c": 2}}, {"a": 1, "b": {"c": 3}, "d": 4}) == [
        "/b/c: 2 → 3", "/d: nuevo (4)"]


def test_ledesma_no_cambia():
    regresion = _modulo()
    if not regresion.RUTA_FOTO.exists() or not (RAIZ / "data" / "app.db").exists():
        pytest.skip("Sin la foto de regresión o sin la base real (no se suben a GitHub).")
    guardada = json.loads(regresion.RUTA_FOTO.read_text(encoding="utf-8"))["foto"]
    with crear_sesion(crear_motor()) as sesion:
        planta = sesion.scalars(select(Planta).where(Planta.nombre == guardada["planta"])).one()
        actual = regresion.foto(sesion, planta)
    cambios = regresion.diferencias(guardada, actual)
    assert not cambios, f"{len(cambios)} diferencias:\n" + "\n".join(cambios[:40])
