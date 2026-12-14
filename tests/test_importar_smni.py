"""Pruebas de core/importar_smni.py (planilla inventada): lectura de horas y fechas, momento real con la regla de la
medianoche y las correcciones de secuencia, pares Entry/Exit, valor reportado, operador, verano y marcas."""

from datetime import date, datetime, time, timedelta

import pandas as pd
import pytest
from openpyxl import Workbook
from sqlalchemy import select

from core.analisis_centrifugas import REVISAR_PRIMARIA_NO_IDENTIFICADA
from core.importar_ledesma import Reporte
from core.importar_smni import (armar_pares, importar_smni, leer_fecha, leer_hora, resolver_momentos,
                                texto_programa, unir_motivos)
from core.models import AnalisisScott, LecturaOperacion, Proceso
from tests.test_carga_scott import sesion  # noqa: F401  (fixture)
from tests.test_inicio import planta  # noqa: F401  (fixture)


def test_leer_hora():
    assert leer_hora(time(6, 0)) == time(6, 0)
    assert leer_hora(datetime(1900, 1, 4, 4, 0)) == time(4, 0)            # Excel tomó "4:00" como 4 días y 4 h
    assert leer_hora(0.5) == time(12, 0)
    for texto, hora in (("11;00", time(11, 0)), ("01:OO", time(1, 0)), ("19:-00", time(19, 0)), ("00-00", time(0, 0))):
        assert leer_hora(texto) == hora
    assert leer_hora("Day Shift") is None and leer_hora(None) is None


def test_leer_fecha():
    assert leer_fecha(datetime(2025, 4, 29), 2025) == (date(2025, 4, 29), None)
    assert leer_fecha("29-Apr-25", 2025) == (date(2025, 4, 29), "fecha escrita como texto")
    assert leer_fecha("26-April-25", 2025)[0] == date(2025, 4, 26)
    for valor in (time(0, 0), "0-Jan-00", datetime(1900, 1, 23), datetime(2026, 6, 5), None):
        assert leer_fecha(valor, 2025)[0] is None


def _momentos(filas, temporada=2026):
    return resolver_momentos([{"fecha": f, "hora": h} for f, h in filas], temporada)


def test_regla_de_la_medianoche_y_fecha_del_registro_anterior():
    r = _momentos([(datetime(2026, 5, 11), time(22, 0)), (datetime(2026, 5, 11), time(23, 0)),
                   (datetime(2026, 5, 11), time(0, 0)),           # misma fecha, hora menor → día siguiente
                   (time(0, 0), time(1, 0))])                     # sin fecha → la del anterior
    assert [x["fecha_hora"] for x in r] == [datetime(2026, 5, 11, 22), datetime(2026, 5, 11, 23),
                                            datetime(2026, 5, 12, 0), datetime(2026, 5, 12, 1)]
    assert r[2]["nota_fecha"] is None and "registro anterior" in r[3]["nota_fecha"]


def test_pico_aislado_se_corrige_y_parada_se_respeta():
    r = _momentos([(datetime(2026, 5, 2), time(20, 0)), (datetime(2026, 5, 3), time(22, 0)),   # pico: era el 2/05
                   (datetime(2026, 5, 3), time(0, 0)), (datetime(2026, 5, 6), time(8, 0)),     # parada de 3 días
                   (datetime(2026, 5, 6), time(9, 0))])
    assert [x["fecha_hora"] for x in r] == [datetime(2026, 5, 2, 20), datetime(2026, 5, 2, 22), datetime(2026, 5, 3, 0),
                                            datetime(2026, 5, 6, 8), datetime(2026, 5, 6, 9)]
    assert "fuera de secuencia" in r[1]["nota_fecha"] and r[3]["nota_fecha"] is None


def test_medianoche_en_formato_de_12_horas_y_filas_hacia_atras():
    r = _momentos([(datetime(2026, 5, 11), time(23, 0)), (datetime(2026, 5, 12), time(12, 0)),  # era 00:00
                   (datetime(2026, 5, 12), time(1, 0)), (datetime(2026, 5, 9), time(3, 0)),    # fecha mal escrita
                   (datetime(2026, 5, 12), time(4, 0)), (datetime(2026, 5, 12), time(9, 30)),
                   (datetime(2026, 5, 10), time(20, 0))])                                      # sin arreglo posible
    assert r[1]["fecha_hora"] == datetime(2026, 5, 12, 0) and "12 horas" in r[1]["nota_fecha"]
    assert r[2]["fecha_hora"] == datetime(2026, 5, 12, 1)
    assert r[3]["fecha_hora"] == datetime(2026, 5, 12, 3) and "fuera de secuencia" in r[3]["nota_fecha"]
    assert r[4]["fecha_hora"] == datetime(2026, 5, 12, 4) and r[5]["fecha_hora"] == datetime(2026, 5, 12, 9, 30)
    assert r[6]["fecha_hora"] is None and "fuera de secuencia" in r[6]["error"]


def test_sin_hora_o_sin_fecha_inicial_se_rechaza():
    r = _momentos([(None, time(6, 0)), (datetime(2026, 5, 1), None)])
    assert "registro anterior" in r[0]["error"] and "hora" in r[1]["error"]


def test_armar_pares_saltea_la_plantilla_vacia():
    filas = [(5, {"muestra": "entry", "aceite": 5.1}), (6, {"muestra": "exit", "aceite": 0.6}),
             (7, {"muestra": "entry", "aceite": None, "emulsion": " "}), (8, {"muestra": "exit", "aceite": None}),
             (9, {"muestra": "exit", "aceite": 0.4})]
    reporte = Reporte()
    pares = armar_pares(filas, reporte, "BOE")
    assert [(p["fila"], p["fila_salida"]) for p in pares] == [(5, 6)]
    assert reporte.cantidad("rechazada") == 1                                # la Exit suelta


def test_textos():
    assert texto_programa(11.5) == "11,5" and texto_programa("10") == "10" and texto_programa(None) is None
    assert unir_motivos("a", None, "a", "b") == "a; b" and unir_motivos(None) is None
    assert len(unir_motivos("x" * 300)) == 200


def _planilla(ruta, filas_2025, filas_2026):
    """Hojas BOE (encabezado en la fila 4, desde la columna B) y BOE 2026 (fila 1), como la de SMNI."""
    libro = Workbook()
    boe = libro.active
    boe.title = "BOE"
    boe.append([])
    boe.append([None, "eBOE CONTROL"])
    boe.append([])
    boe.append([None, "Date", "Time", "Operator", "eBOE", "Program", "MPTH", "Emulsion", "Heavy phase flow [l/h]",
                "Sample", "Fruit sample [kg]", "Lemons in the sample", "Lemons in 10kg", "Oil content [%]",
                "eBOE efficiency", "Observations", None, None, None, "Stream", "Oil content [%]"])
    for fila in filas_2025:
        boe.append([None, *fila])
    hoja = libro.create_sheet("BOE 2026")
    hoja.append(["Date", "Time", "Operator", "eBOE", "Program", "MTPH", "Bucket Weight [kg]", "Emulsion", "pH",
                 "Heavy phase flow [l/h]", "Sample", "Lemons in 10kg", "Oil Content [%]", "eBOE Efficiency"])
    for fila in filas_2026:
        hoja.append(fila)
    libro.save(ruta)
    return ruta


def test_importar_carga_valor_reportado_operador_verano_y_marcas(sesion, planta, tmp_path):  # noqa: F811
    d25 = datetime(2025, 5, 3)
    filas_2025 = [
        [d25, time(6, 0), "matthews", 1, 10, 15, 0.9, 4500, "Entry", None, None, 50, 5.0, 0.9],
        [d25, time(6, 0), None, None, None, None, None, None, "Exit", None, None, 52, 0.5],
        [d25, time(6, 0), "matthews", 2, 11.5, 14, None, 800, "Entry", None, None, 120, 12.0],   # fuera de rango
        [d25, time(6, 0), None, None, None, None, None, None, "Exit", None, None, 61, 0.7],
        [d25, time(8, 0), None, 1, None, None, None, None, "Entry"],                               # plantilla vacía
        [d25, time(8, 0), None, None, None, None, None, None, "Exit"],
    ]
    filas_2026 = [
        [datetime(2026, 1, 23), time(10, 0), "BEN", 1, 10, 10, 14, 0.44, 0.44, 4500, "Entry", 60, 4.85],  # verano
        [datetime(2026, 1, 23), time(10, 0), None, None, None, None, None, None, None, None, "Exit", 61, 0.47],
        ["24-Aug-26", time(5, 0), "SIPHO", 2, 9, 12, 11, 0.8, 3.9, 5000, "Entry", 55, "6.51"],
        ["24-Aug-26", time(5, 0), None, None, None, None, None, None, None, None, "Exit", 56, 0.6],
    ]
    resumen, reporte, cuentas = importar_smni(sesion, _planilla(tmp_path / "smni.xlsx", filas_2025, filas_2026),
                                              planta=planta.nombre)
    assert cuentas == {"BOE": {"pares": 2, "rechazados": 0}, "BOE 2026": {"pares": 2, "rechazados": 0}}
    analisis = sesion.scalars(select(AnalisisScott)).all()
    assert len(analisis) == 11 and all(a.es_reportado and a.analista is None for a in analisis)
    entrada = next(a for a in analisis if a.valor_reportado == 5.0)
    assert (entrada.peso_fruta_kg, entrada.n_frutos, entrada.fruta) == (10, 50, "Limón")
    fuera = next(a for a in analisis if a.valor_reportado == 12.0)
    assert "entrada 12 kg/MT fuera de 3–10" in fuera.revisar and "limones" in fuera.revisar and "caudal" in fuera.revisar
    assert fuera.n_frutos is None or fuera.n_frutos == 120
    emulsion = next(a for a in analisis if a.valor_reportado == 0.44)
    assert emulsion.ph == 0.44 and "posible copia" in emulsion.revisar
    texto = next(a for a in analisis if a.valor_reportado == 6.51)
    assert texto.fecha_hora == datetime(2026, 8, 24, 5) and "como texto" in texto.revisar
    lectura = sesion.scalars(select(LecturaOperacion).where(LecturaOperacion.programa == "11,5")).one()
    assert (lectura.operador, lectura.tph, lectura.caudal_fase_pesada) == ("Matthews", 14, 0.8)
    verano = sesion.scalars(select(Proceso).where(Proceso.etiqueta == "verano 2026")).one()
    assert verano.en_comparaciones is False and verano.temporada == 2026
    assert sesion.scalars(select(Proceso).where(Proceso.temporada == 2025)).one().en_comparaciones is True
    otra = importar_smni(sesion, tmp_path / "smni.xlsx", planta=planta.nombre)[0]          # se puede correr de nuevo
    assert otra["AnalisisScott"]["creados"] == 0 and otra["AnalisisScott"]["actualizados"] == 11


def test_sin_planta_error_claro(sesion):  # noqa: F811
    with pytest.raises(ValueError, match="Importá primero los datos maestros"):
        importar_smni(sesion, "no_importa.xlsx", planta="No existe")


def test_paso_maximo_por_defecto():
    from core.importar_smni import PASO_MAXIMO
    assert PASO_MAXIMO == timedelta(hours=6)


def test_quitar_copias_saca_el_dia_pegado_dos_veces():
    from core.importar_smni import quitar_copias
    dia = datetime(2025, 9, 25)
    par = lambda fila, hora, aceite: {"fila": fila, "entrada": {"fecha": dia, "hora": hora, "eboe": 1, "aceite": aceite},  # noqa: E731
                                      "salida": {"aceite": 0.5}}
    pares = [par(10, time(6, 0), 5.6), par(12, time(7, 0), 5.7), par(20, time(6, 0), 5.6), par(22, time(7, 0), 5.7),
             par(24, time(8, 0), 4.9)]
    reporte = Reporte()
    assert [p["fila"] for p in quitar_copias(pares, reporte, "BOE")] == [10, 12, 24]
    assert reporte.cantidad("rechazada") == 2 and "igual a la fila 10" in reporte.filas[0][3]


def test_entrada_fuera_de_rango_queda_fuera_de_los_calculos_y_reemplazar(sesion, planta, tmp_path):  # noqa: F811
    from core.analisis import tabla_analisis
    dia = datetime(2026, 5, 3)
    filas_2026 = [[dia, time(6, 0), "BEN", 1, 10, 12, 11, None, None, 5000, "Entry", 55, 96],
                  [dia, time(6, 0), None, None, None, None, None, None, None, None, "Exit", 56, 0.6],
                  [dia, time(7, 0), "BEN", 1, 10, 12, 11, None, None, 5000, "Entry", 55, 5.2],
                  [dia, time(7, 0), None, None, None, None, None, None, None, None, "Exit", 56, 0.6]]
    ruta = _planilla(tmp_path / "smni.xlsx", [], filas_2026)
    importar_smni(sesion, ruta, planta=planta.nombre)
    tabla = tabla_analisis(sesion, planta.id, con_plc=False)
    entradas = tabla[tabla["lugar"] == "Entrada"].set_index("fecha_hora")
    assert pd.isna(entradas.loc[datetime(2026, 5, 3, 6), "aceite_fruta"])               # 96: marcada y sin resultado
    assert pd.isna(entradas.loc[datetime(2026, 5, 3, 6), "eficiencia_par"])
    assert "no entra en los cálculos" in entradas.loc[datetime(2026, 5, 3, 6), "revisar"]
    assert entradas.loc[datetime(2026, 5, 3, 7), "aceite_fruta"] == 5.2
    resumen = importar_smni(sesion, ruta, planta=planta.nombre, reemplazar=True)[0]
    assert resumen["AnalisisScott"]["creados"] == 4 and len(sesion.scalars(select(AnalisisScott)).all()) == 4


def _planilla_centrifugas(ruta, filas_2025, filas_2026):
    """Las hojas de laboratorio vacías y las de centrífugas (2025: encabezado en la fila 4 con la leyenda en la
    columna A; 2026: fila 1), con la primaria a la izquierda y la pulidora a la derecha del segundo "Stream"."""
    _planilla(ruta, [], [])
    from openpyxl import load_workbook
    libro = load_workbook(ruta)
    primaria = ["Date ", "Time", "Operator", "Stream", "Primary centrifuge", "Inlet Flow [l/h]", "Density [kg/l]",
                "Oil Content [%]", "Emulsion pH", "Juice Added [Ltrs]", "Discharge time [min]", "Solids", "Back pressure",
                "Flowrate (L/hr)", "Oil [kg/h]", "Oil stream distribution", "Centrifuge Effciency", "Observations"]
    pulidora = ["Stream", "Oil Content [%]", "Discharge Time [min]", "Density [kg/l]", "Oil [kg/h]"]
    hoja = libro.create_sheet("Oil Centrifuge")
    hoja.append([])
    hoja.append([None, "CENTRIFUGE CONTROL"])
    hoja.append([])
    hoja.append(["GEA 750", *primaria, None, None, None, *pulidora])
    for fila in filas_2025:
        hoja.append([None, *fila])
    hoja = libro.create_sheet("Oil Centrifuge 2026")
    hoja.append([*primaria, None, None, None, *pulidora])
    for fila in filas_2026:
        hoja.append(fila)
    libro.save(ruta)
    return ruta


def _bloque(fecha, hora, equipo, emulsion, liviana, pesada, descarga, t_min=8, pulidora=None):
    """Las 4 filas de un muestreo (18 columnas de la primaria, 3 vacías y la pulidora)."""
    vacias = [None] * 3
    pul = pulidora or {}
    def fila(stream, otros, aceite, pul_stream):
        base = [fecha, hora, "Abongile" if stream == "Emulsion" else None, stream, equipo if stream == "Emulsion" else None,
                otros.get("caudal"), None, aceite, None, None, otros.get("t"), otros.get("solidos"), otros.get("cp"),
                100, None, None, otros.get("ef"), None]
        return [*base, *vacias, pul_stream, pul.get(pul_stream), pul.get("t") if pul_stream == "Discharge" else None]
    return [fila("Emulsion", {"caudal": 12000, "ef": 0.85}, emulsion, "Feed"),
            fila("Light phase", {"cp": 1.5, "solidos": "0,5%"}, liviana, "Oil"),
            fila("Heavy phase", {"cp": 6}, pesada, "Heavy phase"),
            fila("Discharge", {"t": t_min}, descarga, "Discharge")]


def test_importar_centrifugas(sesion, planta, tmp_path):  # noqa: F811
    from core.models import Equipo, Linea, MuestraCentrifuga
    linea = sesion.scalars(select(Linea)).first()
    for codigo, nombre, tipo, numero in (("SMN-CEN-01", "GEA 750", "Centrífuga primaria", 11),
                                         ("SMN-CEN-02", "Alfa Laval 450", "Centrífuga primaria", 12),
                                         ("SMN-PUL-01", "Pulidora", "Pulidora", 11)):
        sesion.add(Equipo(codigo=codigo, nombre=nombre, tipo=tipo, numero=numero, linea=linea, volumen_descarga_l=16))
    sesion.commit()
    d = datetime(2026, 5, 3)
    filas_2026 = [*_bloque(d, time(8, 0), "GEA 750", 0.8, 82, 0.03, 1.6, pulidora={"Feed": 82, "Oil": 99, "Discharge": 2.4,
                                                                                    "t": 20}),
                  *_bloque(d, time(10, 0), None, 0.9, 85, 0.05, 0.2),             # sin equipo: el del bloque anterior
                  *_bloque(d, time(10, 0), None, 0.9, 85, 0.05, 0.2),             # copiado
                  *_bloque(d, time(12, 0), "Alfalaval 449", 0.7, 80, 0.04, 0.3),  # error de tipeo: Alfa Laval 450
                  *_bloque(d, time(14, 0), "GEA 750", None, None, None, None),    # prellenado vacío
                  # junio: las dos primarias; un bloque sin equipo y sin uno anterior ese día → GEA 750, marcado
                  *_bloque(datetime(2026, 6, 10), time(8, 0), "GEA 750", 0.8, 82, 0.03, 0.2),
                  *_bloque(datetime(2026, 6, 11), time(8, 0), "Alfa Laval 450", 0.8, 82, 0.03, 0.2),
                  *_bloque(datetime(2026, 6, 12), time(9, 0), None, 0.8, 82, 0.03, 0.2,
                           pulidora={"Discharge": 2.0, "t": 30})]
    ruta = _planilla_centrifugas(tmp_path / "smni.xlsx", [], filas_2026)
    resumen, reporte, cuentas = importar_smni(sesion, ruta, planta=planta.nombre)
    assert cuentas["Oil Centrifuge 2026"] == {"bloques": 7, "rechazados": 1}
    muestras = sesion.scalars(select(MuestraCentrifuga)).all()
    por = {(m.equipo.codigo, m.fecha_hora.hour, m.fase): m for m in muestras}
    assert por[("SMN-CEN-01", 8, "emulsion")].caudal_lh == 12000 and por[("SMN-CEN-01", 8, "emulsion")].aceite_pct_medido == 0.8
    assert por[("SMN-CEN-01", 8, "fase_liviana")].cp_liviana_bar == 1.5 and por[("SMN-CEN-01", 8, "fase_liviana")].solidos_pct == 0.5
    assert por[("SMN-CEN-01", 8, "descarga")].t_descarga_s == 480 and por[("SMN-CEN-01", 8, "fase_pesada")].cp_pesada_bar == 6
    assert "bloque anterior del día" in por[("SMN-CEN-01", 10, "emulsion")].revisar
    assert "tomado como Alfa Laval 450" in por[("SMN-CEN-02", 12, "emulsion")].revisar
    junio = {(m.equipo.codigo, m.fase): m for m in muestras if m.fecha_hora.day == 12}
    assert REVISAR_PRIMARIA_NO_IDENTIFICADA in junio[("SMN-CEN-01", "emulsion")].revisar
    assert REVISAR_PRIMARIA_NO_IDENTIFICADA not in (junio[("SMN-PUL-01", "descarga")].revisar or "")   # la pulidora sí se sabe
    assert por[("SMN-PUL-01", 8, "descarga")].t_descarga_s == 1200 and por[("SMN-PUL-01", 8, "fase_liviana")].aceite_pct_medido == 99
    assert por[("SMN-CEN-01", 8, "emulsion")].analista is None and por[("SMN-CEN-01", 8, "emulsion")].operador == "Abongile"
    assert any("Bloque copiado" in f[3] for f in reporte.filas)
    assert [r["eficiencia_planilla"] for r in reporte.referencias][:1] == [0.85]
    from core.analisis_centrifugas import balance_por_muestreo, por_muestreo, tabla_muestras
    from core.importar_smni import comparar_referencias
    planta.factor_aceite_emulsion = None                      # sin titulación no hace falta el factor
    sesion.commit()
    balance = balance_por_muestreo(por_muestreo(tabla_muestras(sesion, planta.id)))
    comparacion = comparar_referencias(reporte.referencias, balance).set_index("fecha_hora")
    fila = comparacion.loc[datetime(2026, 5, 3, 8)]
    assert fila["eficiencia_planilla"] == 85 and 90 < fila["eficiencia_app"] < 100 and fila["temporada"] == 2026


def test_importar_yields_y_dt(sesion, planta, tmp_path):  # noqa: F811
    from openpyxl import load_workbook
    from core.importar_smni import minutos_de
    from core.models import ParadaPlanta, RegistroProduccion, Turno
    sesion.query(Turno).filter(Turno.planta_id == planta.id).delete()
    sesion.add_all([Turno(planta_id=planta.id, nombre="M", hora_inicio=time(6, 0), hora_fin=time(17, 59)),
                    Turno(planta_id=planta.id, nombre="N", hora_inicio=time(18, 0), hora_fin=time(5, 59))])
    planta.hora_inicio_dia = time(6, 0)
    sesion.commit()
    ruta = _planilla(tmp_path / "smni.xlsx", [], [])
    libro = load_workbook(ruta)
    yields = libro.create_sheet("Yields")
    yields.append(["Date", "Shift", "Net Procceed Fruit", "MTPH", "Oil Content", "Oil produced", "Organic Waste",
                   "Oil Yield", "Efficiency", "BOE Efficiency", "CIP"])
    yields.append([datetime(2026, 5, 3), "Morning", 120.5, 22, 5.4, 540, 0, 4.48, 0.83, 0.87])
    yields.append([datetime(2026, 5, 3), "Night", 100, 20, 5.3, 450, 0, 4.5, 0.85, None])
    yields.append([datetime(2026, 5, 4), "No Production"])
    yields.append([datetime(2026, 5, 5)])                                       # sin turno
    dt = libro.create_sheet("DT")
    dt.append(["Date", "Downtime", "CIP"])
    dt.append([datetime(2026, 5, 3), time(2, 48), "YES"])
    dt.append([datetime(2026, 5, 4), time(1, 30), "CENTRIFUGE"])
    dt.append([datetime(2026, 5, 5), time(0, 0), "END SEASON"])
    dt.append([datetime(2026, 5, 6), time(3, 0), None])
    dt.append([datetime(2026, 5, 7), None, None])                                # sin dato
    libro.save(ruta)
    resumen, reporte, cuentas = importar_smni(sesion, ruta, planta=planta.nombre)
    assert cuentas["Yields"] == {"Morning": 1, "Night": 1, "No Production": 1, "sin turno": 1}
    registros = sesion.scalars(select(RegistroProduccion)).all()
    assert sorted((r.turno.nombre, r.fruta_t, r.aceite_envasado_kg, r.estado) for r in registros) == [
        ("M", 120.5, 540, "aprobado"), ("N", 100, 450, "aprobado")]
    assert reporte.referencias_yields[0]["eficiencia_planilla"] == 0.83
    paradas = {p.fecha_produccion.day: p for p in sesion.scalars(select(ParadaPlanta))}
    assert set(paradas) == {3, 4, 5, 6} and paradas[3].minutos == 168 and paradas[3].motivo == "CIP general"
    assert paradas[4].motivo == "limpieza de centrífugas" and paradas[5].minutos == 0 and paradas[6].motivo is None
    assert paradas[3].texto_motivo == "YES" and minutos_de("02:48") == 168 and minutos_de(None) is None
    otra = importar_smni(sesion, ruta, planta=planta.nombre)[0]                    # se puede correr de nuevo
    assert otra["ParadaPlanta"] == {"creados": 0, "actualizados": 4, "sin_cambios": 0, "con_diferencias": 0}


def test_comparar_yields_mediana_de_la_planilla_contra_la_app(monkeypatch):
    import pandas as pd
    import core.volatilizacion
    from core.importar_smni import comparar_yields
    assert comparar_yields([], None, None, None).empty
    app = pd.DataFrame({"fecha_produccion": pd.to_datetime(["2026-05-03"]), "temporada": [2026], "rendimiento": [4.4],
                        "eficiencia_proceso": [82.0], "eficiencia_eboe": [87.0], "fruta_t": [220.0]})
    monkeypatch.setattr(core.volatilizacion, "eficiencias_por_dia", lambda *_: app)
    refs = [{"fecha_produccion": date(2026, 5, 3), "rendimiento_planilla": r, "eficiencia_planilla": e,
             "eficiencia_boe_planilla": 0.87, "fruta_t": 110.0} for r, e in ((4.4, 0.82), (4.6, 0.86))]
    tabla = comparar_yields(refs, None, None, None)
    fila = tabla.iloc[0]
    assert fila.eficiencia_planilla == pytest.approx(84.0) and fila.rendimiento_planilla == pytest.approx(4.5)
    assert fila.fruta_planilla == 220.0 and fila.eficiencia_app == 82.0 and fila.eficiencia_boe_planilla == 87.0
