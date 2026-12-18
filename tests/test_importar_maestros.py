"""Pruebas de core/importar_maestros.py con una planilla chica inventada (no la real)."""

import copy
import csv
from datetime import datetime, time

import pytest
from openpyxl import Workbook
from sqlalchemy import func, select

from core.crear_base import crear_tablas
from core.db import crear_motor, crear_sesion
from core.importar_maestros import guardar_reporte, importar_maestros, texto_resumen
from core.models import Cliente, Equipo, Linea, Planta, PuntoMuestreo, RangoReferencia, Turno
from core.turnos import turno_de

# Misma estructura que data/maestros_clientes.xlsx, con datos ficticios.
PLANILLA_BASE = {
    "Cliente": [
        ["nombre", "pais_casa_matriz"],
        ["CLIENTE A", "Argentina"],
        ["CLIENTE B", "Uruguay"],
    ],
    "Planta": [
        ["cliente", "nombre", "pais", "blanco_ml", "factor_aceite_fruta",
         "factor_aceite_emulsion", "hora_inicio_dia", "observaciones", "sigla", "blanco_centrifugas_ml",
         "umbral_paralelo_lh", "turnos_fin_episodio", "turnos_para_alertar", "sigma_alerta_inmediata", "horas_rondas",
         "tolerancia_fp_verde_pct", "tolerancia_fp_amarillo_pct", "omega_licor_objetivo_pct", "omega_fp_pct",
         "caudal_aspersores_lh", "tolerancia_calibre_pct", "mostrar_personas", "eficiencia_ref_rango_pct",
         "grupos_programa", "cortes_mtph", "cortes_mtph_justa"],
        ["CLIENTE A", "Planta Norte", "Argentina", 0.3, 68.0, 3.4, time(6, 0), "nota", "NOR", 0.1, 17000, 3, 2, 4,
         "5:10; 07:10", 10, 20, 0.8, 0.12, 300, 6, "sí", 85, "≤ 9; 9,5–10,5; ≥ 11", "11, 13, 15", "11, 13, 15"],
        ["CLIENTE B", "Planta Sur", "Uruguay", None, None, None, None, None, "SUR", None, None, None, None, None, None,
         None, None, None, None, None, None, None, None, None, None, None],
    ],
    "Turno": [
        ["cliente", "planta", "nombre", "hora_inicio", "hora_fin"],
        ["CLIENTE A", "Planta Norte", "M", time(6, 0), time(13, 59)],
        ["CLIENTE A", "Planta Norte", "T", time(14, 0), time(21, 59)],
        ["CLIENTE A", "Planta Norte", "N", "22:00", "05:59"],   # como texto y cruzando la medianoche
    ],
    "Linea": [
        ["cliente", "planta", "nombre"],
        ["CLIENTE A", "Planta Norte", "Línea 1"],
        ["CLIENTE B", "Planta Sur", "Línea 1"],
    ],
    # Columnas (índice): 0 cliente, 1 planta, 2 linea, 3 nombre, 4 tipo, 5 numero, 6 modelo,
    # 7 serie_mc, 8 numero_serie, 9 codigo_activo_mc, 10 numero_activo_fijo, 11 estado,
    # 12 observaciones, 13 codigo, 14 volumen_descarga_l, 15 destino_fase_pesada
    "Equipo": [
        ["cliente", "planta", "linea", "nombre", "tipo", "numero", "modelo", "serie_mc",
         "numero_serie", "codigo_activo_mc", "numero_activo_fijo", "estado", "observaciones",
         "codigo", "volumen_descarga_l", "destino_fase_pesada", "nota_volumen_descarga"],
        ["CLIENTE A", "Planta Norte", "Línea 1", "BOE N°1", "BOE", 1, "6107E", None,
         "6107E-001", None, 100, "Operativo", None, "NOR-BOE-01", None],
        ["CLIENTE A", "Planta Norte", "Línea 1", "BOE N°2", "BOE", 2, None, None,
         None, None, 100, "Pendiente de instalación", None, "NOR-BOE-02", None],
        ["CLIENTE B", "Planta Sur", "Línea 1", "JEX N°1", "JEX", 1, "720", 750,
         "701-001", None, None, None, None, "SUR-JEX-01", None],
    ],
    "PuntoMuestreo": [
        ["Nota: por ahora solo Planta Norte.", None, None, None, None],
        [None, None, None, None, None],
        ["cliente", "planta", "equipo (codigo)", "tipo", "nombre"],
        ["CLIENTE A", "Planta Norte", "NOR-BOE-01", "fruta entrada", "BOE 1 – Fruta entrada"],
        ["CLIENTE A", "Planta Norte", "NOR-BOE-01", "fruta salida", "BOE 1 – Fruta salida"],
    ],
    "RangoReferencia": [
        ["planta", "variable", "punto o equipo", "fruta", "minimo", "maximo", "unidad", "fuente", "genera_alerta",
         "lado_capacidad"],
        ["Planta Norte", "Eficiencia BOE", "BOE (todos)", "Limón", 80, 90, "%", "prueba", None, "inferior"],
        ["Planta Norte", "°Brix emulsión", "Emulsión", "Limón", None, 5, "°Brix", "prueba", "No", None],
    ],
}

MODELOS = [Cliente, Planta, Turno, Linea, Equipo, PuntoMuestreo, RangoReferencia]


def escribir_planilla(ruta, datos):
    """Guarda en `ruta` una planilla con una hoja por clave de `datos`."""
    libro = Workbook()
    libro.remove(libro.active)
    for hoja, filas in datos.items():
        ws = libro.create_sheet(hoja)
        for fila in filas:
            ws.append(fila)
    libro.save(ruta)
    return ruta


def fila_equipo(nombre, numero, codigo, modelo=None, planta="Planta Sur", cliente="CLIENTE B"):
    return [cliente, planta, "Línea 1", nombre, "JEX", numero, modelo, None, None, None, None,
            "Operativo", None, codigo]


@pytest.fixture
def datos():
    """Copia de la planilla base, para que cada test la pueda modificar."""
    return copy.deepcopy(PLANILLA_BASE)


@pytest.fixture
def sesion():
    motor = crear_motor("sqlite://")
    crear_tablas(motor)
    with crear_sesion(motor) as sesion:
        yield sesion


def contar(sesion) -> dict:
    """Cantidad de registros por tabla."""
    return {m.__name__: sesion.scalar(select(func.count()).select_from(m)) for m in MODELOS}


def equipo_por_codigo(sesion, codigo):
    return sesion.scalars(select(Equipo).where(Equipo.codigo == codigo)).one()


def test_primera_corrida_crea_todo(sesion, datos, tmp_path):
    resumen, errores, avisos = importar_maestros(sesion, escribir_planilla(tmp_path / "m.xlsx", datos))

    assert errores == [] and avisos == []
    assert {hoja: c["creados"] for hoja, c in resumen.items()} == {
        "Cliente": 2, "Planta": 2, "Turno": 3, "Linea": 2, "Equipo": 3, "PuntoMuestreo": 2,
        "RangoReferencia": 2}
    assert contar(sesion) == {"Cliente": 2, "Planta": 2, "Turno": 3, "Linea": 2, "Equipo": 3,
                              "PuntoMuestreo": 2, "RangoReferencia": 2}
    assert equipo_por_codigo(sesion, "NOR-BOE-01").puntos_muestreo[0].tipo == "fruta entrada"


def test_importa_los_turnos_y_sirven_para_calcular(sesion, datos, tmp_path):
    importar_maestros(sesion, escribir_planilla(tmp_path / "m.xlsx", datos))

    norte = sesion.scalars(select(Planta).where(Planta.nombre == "Planta Norte")).one()
    turno_n = next(t for t in norte.turnos if t.nombre == "N")
    assert (turno_n.hora_inicio, turno_n.hora_fin) == (time(22, 0), time(5, 59))
    assert turno_de(norte, datetime(2025, 7, 10, 3, 0)).nombre == "N"


def test_turno_con_hora_invalida_va_al_reporte(sesion, datos, tmp_path):
    datos["Turno"][1][3] = "seis"

    _, errores, _ = importar_maestros(sesion, escribir_planilla(tmp_path / "m.xlsx", datos))

    assert [(hoja, fila) for hoja, fila, _ in errores] == [("Turno", 2)]
    assert '"hora_inicio" tiene que ser una hora' in errores[0][2]


def test_correr_dos_veces_no_duplica(sesion, datos, tmp_path):
    ruta = escribir_planilla(tmp_path / "m.xlsx", datos)
    importar_maestros(sesion, ruta)
    cantidades_antes = contar(sesion)

    resumen, errores, avisos = importar_maestros(sesion, ruta)

    assert errores == []
    assert avisos == []
    assert contar(sesion) == cantidades_antes
    assert all(c["creados"] == 0 for c in resumen.values())
    assert resumen["Equipo"]["actualizados"] == 3


def test_cambiar_nombre_modelo_o_numero_actualiza_el_mismo_equipo(sesion, datos, tmp_path):
    importar_maestros(sesion, escribir_planilla(tmp_path / "m.xlsx", datos))
    datos["Equipo"][1][3] = "BOE Nº 1 (renombrado)"
    datos["Equipo"][1][5] = 7
    datos["Equipo"][1][6] = "6107B"
    datos["Equipo"][1][8] = None                   # se borra su n.º de serie
    datos["Equipo"][1][11] = "Fuera de servicio"

    resumen, _, avisos = importar_maestros(sesion, escribir_planilla(tmp_path / "m2.xlsx", datos))

    boe = equipo_por_codigo(sesion, "NOR-BOE-01")
    assert (boe.nombre, boe.numero, boe.modelo) == ("BOE Nº 1 (renombrado)", 7, "6107B")
    assert boe.numero_serie is None
    assert boe.estado == "Fuera de servicio"
    assert resumen["Equipo"]["creados"] == 0 and avisos == []
    assert contar(sesion)["Equipo"] == 3


def test_mismo_nombre_con_distinto_codigo_son_equipos_distintos(sesion, datos, tmp_path):
    datos["Equipo"] += [fila_equipo("JEX", 1, "SUR-JEX-01-2", "1100"),
                        fila_equipo("JEX", 1, "SUR-JEX-01-3", "400")]
    ruta = escribir_planilla(tmp_path / "m.xlsx", datos)

    importar_maestros(sesion, ruta)
    resumen, errores, avisos = importar_maestros(sesion, ruta)

    assert errores == [] and avisos == []
    assert resumen["Equipo"] == {"creados": 0, "actualizados": 5}
    assert contar(sesion)["Equipo"] == 5


def test_equipo_que_sale_de_la_planilla_genera_aviso(sesion, datos, tmp_path):
    importar_maestros(sesion, escribir_planilla(tmp_path / "m.xlsx", datos))
    del datos["Equipo"][3]   # se quita el SUR-JEX-01

    _, errores, avisos = importar_maestros(sesion, escribir_planilla(tmp_path / "m2.xlsx", datos))

    assert errores == []
    assert len(avisos) == 1
    assert "SUR-JEX-01" in avisos[0][2] and "no en la planilla" in avisos[0][2]
    assert contar(sesion)["Equipo"] == 3     # avisa, pero no borra


def test_celdas_vacias_quedan_vacias(sesion, datos, tmp_path):
    importar_maestros(sesion, escribir_planilla(tmp_path / "m.xlsx", datos))

    norte = sesion.scalars(select(Planta).where(Planta.nombre == "Planta Norte")).one()
    sur = sesion.scalars(select(Planta).where(Planta.nombre == "Planta Sur")).one()
    assert (norte.blanco_ml, norte.factor_aceite_fruta, norte.hora_inicio_dia,
            norte.blanco_centrifugas_ml, norte.umbral_paralelo_lh, norte.turnos_fin_episodio,
            norte.turnos_para_alertar, norte.sigma_alerta_inmediata, norte.horas_rondas, norte.tolerancia_fp_verde_pct,
            norte.tolerancia_fp_amarillo_pct) == (0.3, 68.0, time(6, 0), 0.1, 17000, 3, 2, 4, "05:10, 07:10", 10, 20)
    assert (norte.omega_licor_objetivo_pct, norte.omega_fp_pct, norte.caudal_aspersores_lh,
            norte.tolerancia_calibre_pct, norte.mostrar_personas, norte.eficiencia_ref_rango_pct) == (0.8, 0.12, 300,
                                                                                                    6, True, 85)
    assert (norte.grupos_programa, norte.cortes_mtph, sur.grupos_programa) == ("≤ 9; 9,5–10,5; ≥ 11", "11, 13, 15", None)
    assert (norte.cortes_mtph_justa, sur.cortes_mtph_justa) == ("11, 13, 15", None)
    assert (sur.blanco_ml, sur.factor_aceite_fruta, sur.factor_aceite_emulsion,
            sur.hora_inicio_dia, sur.blanco_centrifugas_ml, sur.omega_licor_objetivo_pct) == (None,) * 6   # vacíos
    assert sur.mostrar_personas is False                                       # vacío = no

    jex = equipo_por_codigo(sesion, "SUR-JEX-01")
    assert jex.codigo_activo_mc is None
    assert jex.estado == "Operativo"          # estado vacío → valor por defecto
    assert jex.serie_mc == "750"              # un número de Excel se guarda como texto
    brix = sesion.scalars(select(RangoReferencia).where(RangoReferencia.unidad == "°Brix")).one()
    assert (brix.minimo, brix.maximo) == (None, 5)


def test_planta_inexistente_va_al_reporte(sesion, datos, tmp_path):
    datos["Linea"].append(["CLIENTE A", "Planta Fantasma", "Línea 9"])   # fila 4 de Excel

    _, errores, _ = importar_maestros(sesion, escribir_planilla(tmp_path / "m.xlsx", datos))

    assert len(errores) == 1
    hoja, fila, motivo = errores[0]
    assert (hoja, fila) == ("Linea", 4)
    assert 'La planta "Planta Fantasma"' in motivo and "no existe" in motivo
    assert contar(sesion)["Linea"] == 2

    reporte = guardar_reporte(errores, tmp_path / "reporte.csv")
    with open(reporte, encoding="utf-8-sig", newline="") as archivo:
        filas = list(csv.reader(archivo, delimiter=";"))
    assert filas[0] == ["hoja", "fila", "motivo"]
    assert filas[1][:2] == ["Linea", "4"]


def test_codigo_repetido_o_vacio_no_se_carga(sesion, datos, tmp_path):
    datos["Equipo"] += [fila_equipo("JEX A", 5, "SUR-JEX-05"),   # filas 5 y 6: mismo código
                        fila_equipo("JEX B", 6, "SUR-JEX-05"),
                        fila_equipo("JEX C", 7, None)]           # fila 7: sin código

    _, errores, _ = importar_maestros(sesion, escribir_planilla(tmp_path / "m.xlsx", datos))

    assert [(hoja, fila) for hoja, fila, _ in errores] == [("Equipo", 5), ("Equipo", 6), ("Equipo", 7)]
    assert 'Hay 2 filas con el mismo codigo "SUR-JEX-05"' in errores[0][2]
    assert 'Falta "codigo"' in errores[2][2]
    assert contar(sesion)["Equipo"] == 3


def test_numero_vacio_no_se_carga(sesion, datos, tmp_path):
    datos["Equipo"].append(fila_equipo("JEX", None, "SUR-JEX-09"))

    _, errores, _ = importar_maestros(sesion, escribir_planilla(tmp_path / "m.xlsx", datos))

    assert len(errores) == 1
    assert 'Falta "numero"' in errores[0][2]


def test_estado_invalido_va_al_reporte(sesion, datos, tmp_path):
    datos["Equipo"][3][11] = "Roto"

    _, errores, _ = importar_maestros(sesion, escribir_planilla(tmp_path / "m.xlsx", datos))

    assert len(errores) == 1
    assert 'Estado "Roto" no válido' in errores[0][2]


def test_volumen_por_descarga_del_equipo(sesion, datos, tmp_path):
    datos["Equipo"][3][14] = 16              # SUR-JEX-01 (en la prueba da igual el tipo)
    datos["Equipo"][2][14] = 0               # NOR-BOE-02: 0 no es un volumen
    _, errores, _ = importar_maestros(sesion, escribir_planilla(tmp_path / "m.xlsx", datos))

    assert equipo_por_codigo(sesion, "SUR-JEX-01").volumen_descarga_l == 16
    assert equipo_por_codigo(sesion, "NOR-BOE-01").volumen_descarga_l is None     # vacío: a definir
    assert len(errores) == 1 and "volumen por descarga tiene que ser mayor que 0" in errores[0][2]


def test_destino_de_la_fase_pesada_y_genera_alerta(sesion, datos, tmp_path):
    datos["Equipo"][1] += ["recircula al BOE"]
    datos["Equipo"][2] += ["al río"]                    # no válido
    _, errores, _ = importar_maestros(sesion, escribir_planilla(tmp_path / "m.xlsx", datos))

    assert equipo_por_codigo(sesion, "NOR-BOE-01").destino_fase_pesada == "recircula al BOE"
    assert len(errores) == 1 and 'Destino de la fase pesada "al río" no válido' in errores[0][2]
    alertas = {r.variable: r.genera_alerta for r in sesion.scalars(select(RangoReferencia))}
    assert alertas == {"Eficiencia BOE": True, "°Brix emulsión": False}     # vacío = sí
    lados = {r.variable: r.lado_capacidad for r in sesion.scalars(select(RangoReferencia))}
    assert lados == {"Eficiencia BOE": "inferior", "°Brix emulsión": None}


def test_hijo_de_una_fila_con_error_tambien_falla(sesion, datos, tmp_path):
    datos["Equipo"][1][5] = "uno"   # n.º no numérico → el NOR-BOE-01 no se carga

    _, errores, _ = importar_maestros(sesion, escribir_planilla(tmp_path / "m.xlsx", datos))

    hojas = [hoja for hoja, _, _ in errores]
    assert hojas == ["Equipo", "PuntoMuestreo", "PuntoMuestreo"]
    assert "tiene que ser un número" in errores[0][2]
    assert 'El equipo "NOR-BOE-01" no existe' in errores[1][2]


def test_punto_de_muestreo_con_equipo_de_otra_planta_va_al_reporte(sesion, datos, tmp_path):
    datos["PuntoMuestreo"].append(["CLIENTE A", "Planta Norte", "SUR-JEX-01", "emulsión", "x"])

    _, errores, _ = importar_maestros(sesion, escribir_planilla(tmp_path / "m.xlsx", datos))

    assert len(errores) == 1
    assert 'es de la planta "Planta Sur", no de "Planta Norte"' in errores[0][2]


def test_texto_resumen():
    resumen = {"Cliente": {"creados": 2, "actualizados": 1}}
    texto = texto_resumen(resumen, [("Linea", 4, "x")], [], "reporte.csv")
    assert "2 creados" in texto and "1 actualizados" in texto
    assert "Errores: 1 · Avisos: 0 (detalle en reporte.csv)" in texto


def test_grupos_de_programa_mal_escritos_van_al_reporte(sesion, datos, tmp_path):
    datos["Planta"][1][23] = "≤ 9; 8–10"                                  # se pisan
    _, errores, _ = importar_maestros(sesion, escribir_planilla(tmp_path / "m.xlsx", datos))
    assert any("Grupos de programa" in e[2] and "se pisan" in e[2] for e in errores)


def test_linea_fruta_y_turno_provisorio(sesion, datos, tmp_path):
    """La hoja LineaFruta (opcional) carga la línea de fruta de cada eBOE por temporada y valida sus valores; la columna
    provisorio de Turno marca el turno único de día completo de una planta sin turnos definidos."""
    from core.models import LineaFrutaEboe
    datos["Turno"][0].append("provisorio")
    datos["Turno"].append(["CLIENTE B", "Planta Sur", "D", time(6, 0), time(5, 59), "sí"])
    datos["LineaFruta"] = [
        ["cliente", "planta", "equipo (codigo)", "temporada", "linea_fruta", "con_miniboe", "nota"],
        ["CLIENTE A", "Planta Norte", "NOR-BOE-01", 2030, "fruta chica", "sí", None],
        ["CLIENTE A", "Planta Norte", "NOR-BOE-02", 2030, "fruta grande", None, None],
        ["CLIENTE A", "Planta Norte", "NOR-BOE-02", 2031, "mediana", "no", None],          # no válida
        ["CLIENTE B", "Planta Sur", "NOR-BOE-01", 2031, "fruta chica", "no", None],       # equipo de otra planta
    ]
    resumen, errores, _ = importar_maestros(sesion, escribir_planilla(tmp_path / "m.xlsx", datos))
    assert resumen["LineaFruta"] == {"creados": 2, "actualizados": 0}
    assert [(hoja, fila) for hoja, fila, _ in errores] == [("LineaFruta", 4), ("LineaFruta", 5)]
    filas = {(l.equipo.codigo, l.temporada): (l.linea_fruta, l.con_miniboe) for l in sesion.scalars(
        select(LineaFrutaEboe))}
    assert filas == {("NOR-BOE-01", 2030): ("fruta chica", True), ("NOR-BOE-02", 2030): ("fruta grande", False)}
    sur = sesion.scalars(select(Planta).where(Planta.nombre == "Planta Sur")).one()
    sur.hora_inicio_dia = time(6, 0)
    assert [(t.nombre, t.provisorio) for t in sur.turnos] == [("D", True)]
    assert turno_de(sur, datetime(2030, 5, 1, 3, 0)).nombre == "D"
    norte = sesion.scalars(select(Planta).where(Planta.nombre == "Planta Norte")).one()
    assert {t.provisorio for t in norte.turnos} == {False}


def test_planilla_sin_hoja_linea_fruta_se_carga_igual(sesion, datos, tmp_path):
    resumen, errores, _ = importar_maestros(sesion, escribir_planilla(tmp_path / "m.xlsx", datos))
    assert errores == [] and "LineaFruta" not in resumen
