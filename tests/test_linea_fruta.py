"""Pruebas de core/linea_fruta.py con una planta inventada."""

import pandas as pd
import pytest

from core.crear_base import crear_tablas
from core.db import crear_motor, crear_sesion
from core.linea_fruta import agregar_linea_fruta, etiqueta_eboe, lineas_fruta
from core.models import Cliente, Equipo, Linea, LineaFrutaEboe, Planta


@pytest.fixture
def sesion():
    motor = crear_motor("sqlite://")
    crear_tablas(motor)
    with crear_sesion(motor) as sesion:
        yield sesion


@pytest.fixture
def planta(sesion):
    planta = Planta(cliente=Cliente(nombre="C", pais="X"), nombre="Planta Tamañada", pais="X")
    linea = Linea(planta=planta, nombre="Línea 1")
    uno = Equipo(linea=linea, codigo="TAM-BOE-01", nombre="BOE 1", tipo="BOE", numero=1)
    dos = Equipo(linea=linea, codigo="TAM-BOE-02", nombre="BOE 2", tipo="BOE", numero=2)
    sesion.add_all([
        LineaFrutaEboe(equipo=uno, temporada=2030, linea_fruta="toda la fruta", con_miniboe=True),
        LineaFrutaEboe(equipo=uno, temporada=2031, linea_fruta="fruta grande", con_miniboe=True),
        LineaFrutaEboe(equipo=dos, temporada=2031, linea_fruta="fruta chica", con_miniboe=False)])
    sesion.commit()
    return planta


def test_lineas_fruta_por_eboe_y_temporada(sesion, planta):
    tabla = lineas_fruta(sesion, planta.id)
    assert tabla.to_dict("records") == [
        {"eboe": 1, "temporada": 2030, "linea_fruta": "toda la fruta", "con_miniboe": True},
        {"eboe": 1, "temporada": 2031, "linea_fruta": "fruta grande", "con_miniboe": True},
        {"eboe": 2, "temporada": 2031, "linea_fruta": "fruta chica", "con_miniboe": False}]


def test_planta_sin_configuracion_da_tabla_vacia(sesion, planta):
    otra = Planta(cliente=planta.cliente, nombre="Otra", pais="X")
    sesion.add(otra)
    sesion.commit()
    assert lineas_fruta(sesion, otra.id).empty


def test_etiqueta_eboe():
    assert etiqueta_eboe(1) == "eBOE 1"
    assert etiqueta_eboe(1, "fruta chica", True) == "eBOE 1 (fruta chica + mini)"
    assert etiqueta_eboe(2, "fruta grande") == "eBOE 2 (fruta grande)"
    assert etiqueta_eboe(1, None, True) == "eBOE 1 + mini"
    with pytest.raises(ValueError, match="número de eBOE"):
        etiqueta_eboe(None)


def test_agregar_linea_fruta_por_temporada(sesion, planta):
    datos = pd.DataFrame({"eboe": [1, 1, 2, 2], "temporada": [2030, 2031, 2031, 2032], "x": [1, 2, 3, 4]},
                         index=[10, 11, 12, 13])
    salida = agregar_linea_fruta(datos, lineas_fruta(sesion, planta.id))
    assert list(salida.index) == [10, 11, 12, 13] and list(salida["x"]) == [1, 2, 3, 4]
    assert list(salida["eboe_etiqueta"]) == ["eBOE 1 (toda la fruta + mini)", "eBOE 1 (fruta grande + mini)",
                                             "eBOE 2 (fruta chica)", "eBOE 2"]   # 2032 sin configuración
    assert salida["linea_fruta"].isna().tolist() == [False, False, False, True]


def test_agregar_linea_fruta_sin_configuracion_deja_eboe_n():
    datos = pd.DataFrame({"eboe": [1, 3], "temporada": [2025, 2025]})
    salida = agregar_linea_fruta(datos, pd.DataFrame(columns=["eboe", "temporada", "linea_fruta", "con_miniboe"]))
    assert list(salida["eboe_etiqueta"]) == ["eBOE 1", "eBOE 3"]
    with pytest.raises(ValueError, match="temporada"):
        agregar_linea_fruta(pd.DataFrame({"eboe": [1]}), salida)


def test_linea_fruta_no_valida():
    with pytest.raises(ValueError, match="no válida"):
        LineaFrutaEboe(temporada=2030, linea_fruta="mediana")
    with pytest.raises(ValueError, match="año"):
        LineaFrutaEboe(temporada=30, linea_fruta="fruta chica")
