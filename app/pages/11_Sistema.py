"""Página Sistema: la mirada del sistema completo de recuperación de aceite (informe Brown 2023).

Usa la barra de filtros global. Una pestaña por análisis; solo se dibuja la abierta, cada gráfico tiene botón PNG,
cada tabla Excel y cada pestaña "Descargar todo".
- Volatilización: eficiencia eBOE (por turno y por día) y eficiencia de proceso (por día), en gráficos separados,
  contra la fase pesada específica o el rango de fase pesada de referencia (sin circularidad con la eficiencia).
- Efectos principales: modelo lineal con medias ajustadas (como Minitab), correlaciones y VIF de los factores, e
  interacción de la MTPH con la temporada o con el régimen de agua. Respuestas: eficiencia eBOE, aceite en salida o
  aceite captado por las primarias (por turno).
- Umbral de MTPH: respuesta por MTPH y regresión segmentada por temporada.
- Antes/después: un cambio de la bitácora (Carga diaria › Cambios operativos) y los KPI en los N días de producción
  antes y después, con su prueba.
- Equipos de trabajo: eficiencia del eBOE y de la primaria por operador, químico y turno (medias ajustadas por las
  condiciones de trabajo). Solo con mostrar_personas = sí y nunca en el modo presentación; anonimizado por defecto; no
  se exporta (sin PNG, Excel ni "Descargar todo").
- Emulsión: °Brix contra pH con las zonas del diagnóstico, dilución de la emulsión entre el BOE y las centrífugas y
  % de muestras sobre la mediana de la temporada (riesgo de volatilización).
- Fase pesada: caudal de fase pesada real (laboratorio) contra el requerido por el balance de aceite del licor;
  rango de fase pesada (gráfico Brown) por temporada, eBOE, día y turno; coherencia del muestreo del licor (indicador
  interno: no se usa en otros análisis y no se muestra en el modo presentación).
- Muestreo: representatividad de la muestra de salida (peso medio del fruto y frutos en 10 kg de la entrada contra la
  salida de la misma ronda, prueba pareada por temporada y eBOE, aviso con la tolerancia de calibre de la planta).
Solo muestra: la lógica está en core/fase_pesada.py, core/volatilizacion.py, core/efectos.py y core/muestreo.py.
"""

from datetime import timedelta

import pandas as pd
import streamlit as st

from cartel import cartel_modo_prueba
from core.analisis import filtrar, pares_con_emulsion
from core.analisis_centrifugas import filtrar_centrifugas, primarias_por_turno
from core.cambios_operativos import DIAS_POR_DEFECTO, antes_despues, texto_cambio
from core.db import crear_sesion
from core.efectos import (AYUDA_CAPTADO, CARGAS, EXPLICACION_MEDIA_AJUSTADA, NOMBRES, RESPUESTAS, captado_por_turno,
                          correlaciones, datos_por_turno, descomponer_por_mezcla, frase_quiebre, modelo_efectos,
                          modelo_interaccion,
                          orden_de_niveles, por_mtph, preparar_datos, segmentada_por_temporada)
from core.inicio import SIN_EMULSION
from core.emulsion import ZONAS, dilucion_por_turno, pct_sobre_mediana, resumen_dilucion, resumen_zonas, zonas
from core.estadistica import es_outlier_iqr
from core.fase_pesada import CLAVES_TURNO, mediana_por, tabla_fase_pesada, tabla_para_modelos
from core.formato import con_signo, numero, texto_p
from core.parametros import ParametrosIncompletos
from core.personas import (ACLARACION, AJUSTE_EBOE, AJUSTE_PRIMARIA, N_MINIMO, NOMBRES_GRUPO, UMBRAL_SESGO_PCT,
                           anonimizar, brecha_turno_t, con_quimico, conclusion_turno_t, datos_eboe, datos_primaria,
                           diferencias_por_quimico, lectura_por_quimico, medias_por_grupo, orden_turnos,
                           participacion_quimicos, quimico_por_turno, temporada_con_y_sin_quimico,
                           turno_por_temporada)
from core.muestreo import AVISO as AVISO_MUESTREO, ERROR_CARGA as ERROR_CARGA_MUESTREO, VARIABLES as VARIABLES_MUESTREO
from core.muestreo import diferencia_por_eboe, eficiencia_por_calibre, frase_muestreo, pares_calibre, prueba_pareada
from core.proceso import filtrar_produccion, turnos_sin_aprobar
from core.repetidas import sin_entradas_repetidas
from core.volatilizacion import (FRUTA_MINIMA_DIA, HIPOTESIS, RANGOS_FP, eficiencia_eboe_por_turno, eficiencias_por_dia,
                                 medias_por_rango)
from descargas import Descargas
from core.aplicabilidad import BRIX, PARADAS
from core.models import Planta
from core.paradas import (DIA_PARADA, VENTANA_SIN_PARADA, comparar_ventanas, eficiencia_en_ventanas, lectura_cip,
                          OTROS_TURNOS, SIN_PARADA, categorias_de_dias, categorias_de_turnos, comparar_con_paradas,
                          con_parada, del_periodo, eficiencia_por_turno, meses_con_paradas, solo_meses,
                          turno_de_la_parada, orden_turnos as orden_turnos_planta)
from filtros import (agrupacion_de_planta, aplica_planta, eficiencias_dia_planta, paradas_planta, tabla_planta, parametros_balance_o_nada, barra_filtros, cambios_planta, rango_planta, casilla_repetidas, centrifugas_planta, filtros_elegidos, motor,
                     mostrar_personas_planta, operadores_planta,
                     parametros_fase_pesada_planta, planta_elegida, produccion_con_borradores, produccion_planta,
                     tabla_emulsion_planta, tolerancia_calibre_planta, toneladas_planta,
                     umbral_paralelo_planta)
from graficos import (boxplot_temporadas, brix_contra_ph, curva_mtph, dispersion_por_temporada, efectos_principales,
                      grafico_interaccion, intervalos, intervalos_agrupados, lineas_en_el_tiempo)
from presentacion import en_presentacion

st.set_page_config(page_title="Sistema", layout="wide")
cartel_modo_prueba()
st.title("Sistema de recuperación de aceite")
COHERENCIA = "Coherencia del muestreo (licor)"
AYUDA_COHERENCIA = ("Caudal de fase pesada que explicaría el aceite medido en el licor. Si queda por debajo del real, la "
                    "muestra de licor sale más rica que el licor promedio (punto o momento de muestreo, dilución hasta "
                    "el tanque). Indicador interno, no es una pérdida.")
CIRCULARIDAD = ("El rango de fase pesada usa la eficiencia del mismo análisis, así que compararlo con la eficiencia daría "
                "una relación matemática: se muestra solo contra el gráfico Brown. Para comparar con la eficiencia "
                "(Volatilización) se usan el rango de referencia (eficiencia fija de la planta) y la fase pesada "
                "específica (m³/t).")
CON_COHERENCIA = not en_presentacion()     # indicador interno: no en el modo presentación
st.caption("Mirada del sistema completo: eBOE, emulsión, fase pesada y centrífugas (informe Brown 2023).")

datos = barra_filtros()
if filtros_elegidos() is None:      # la planta no tiene análisis: la barra ya lo avisó
    st.stop()


def aviso_n(cantidad: int, que: str) -> None:
    if cantidad < 3:
        st.warning(f"N < 3 en {que}: los valores no son representativos.")


def tabla_medianas(tabla: pd.DataFrame, claves: dict) -> pd.DataFrame:
    """Medianas de mediana_por() con nombres para la pantalla. claves: {columna: título}."""
    vista = tabla.rename(columns=claves)
    for columna in claves.values():
        if columna in ("Temporada", "eBOE"):
            vista[columna] = vista[columna].astype(str)
    return pd.DataFrame({**{t: vista[t] for t in claves.values()},
                         "Rango de fase pesada (%)": vista["rango_fp_pct"].map(lambda v: numero(v, 1)),
                         "Real (m³/h)": vista["real"].map(lambda v: numero(v, 2)),
                         "Requerido (m³/h)": vista["requerido"].map(lambda v: numero(v, 2)),
                         **({f"{COHERENCIA} (m³/h)": vista["coherente"].map(lambda v: numero(v, 2))}
                            if CON_COHERENCIA else {}),
                         "N análisis": vista["n"].map(lambda v: numero(v, 0) + (" ⚠️" if v < 3 else ""))})


def pestana_fase_pesada(registro: Descargas) -> None:
    try:
        parametros = parametros_fase_pesada_planta(planta_elegida())
    except ParametrosIncompletos as error:
        st.warning(str(error))
        return
    st.caption(
        "**Requerido**: caudal de fase pesada que lleva el licor al aceite objetivo "
        f"({numero(parametros['omega_licor_objetivo_pct'], 2)} %), con el balance de aceite del licor: aceite removido "
        f"de la fruta (MTPH × entrada × eficiencia), agua de los aspersores "
        f"({numero(parametros['caudal_aspersores_lh'], 0)} L/h) y aceite en la fase pesada que vuelve "
        f"({numero(parametros['omega_fp_pct'], 2)} %). **Real**: caudal que carga el laboratorio del BOE. **Rango de "
        "fase pesada** = (real − requerido) / requerido × 100: negativo, entra menos fase pesada que la requerida "
        "(gráfico Brown). Por turno y por día, mediana de los análisis.")
    st.caption(CIRCULARIDAD)
    emulsion = filtrar(tabla_emulsion_planta(planta_elegida()), filtros_elegidos())
    tabla = tabla_fase_pesada(pares_con_emulsion(datos, emulsion), parametros)
    validos = tabla.dropna(subset=["rango_fp_pct"])
    if validos.empty:
        st.info("No hay pares con caudal de fase pesada y MTPH con estos filtros.")
        return
    validos = validos.assign(outlier=es_outlier_iqr(validos["rango_fp_pct"]))

    columnas = st.columns(4)
    columnas[0].metric("Rango de fase pesada", f"{numero(validos['rango_fp_pct'].median(), 1)} %",
                       border=True, help=f"Mediana de los análisis. N = {len(validos)} análisis.")
    tarjetas = [(columnas[1], "caudal_fase_pesada", "Real (laboratorio)", ""),
                (columnas[2], "requerido", "Requerido (balance)", "")]
    if CON_COHERENCIA:
        tarjetas.append((columnas[3], "coherente", COHERENCIA, AYUDA_COHERENCIA + " "))
    for columna, clave, titulo, ayuda in tarjetas:
        valores = validos[clave].dropna()
        columna.metric(titulo, f"{numero(valores.median(), 2)} m³/h" if len(valores) else "—", border=True,
                       help=f"{ayuda}Mediana de los análisis. N = {len(valores)}.")
    aviso_n(len(validos), "el período")
    st.caption(f"{numero(int(validos['outlier'].sum()), 0)} análisis con el rango fuera de los límites IQR: se marcan "
               "en la tabla de análisis, no se excluyen.")

    st.markdown("##### Por temporada")
    por_temporada = mediana_por(validos, ["temporada"])
    registro.tabla(tabla_medianas(por_temporada, {"temporada": "Temporada"}), "Fase pesada por temporada")
    figura = boxplot_temporadas(validos, "rango_fp_pct", "Rango de fase pesada (%)", "%", 1)
    abajo, arriba_eje = validos["rango_fp_pct"].quantile([0.01, 0.99])
    margen = (arriba_eje - abajo) * 0.05
    figura.update_yaxes(range=[abajo - margen, arriba_eje + margen])
    registro.grafico(figura, "Rango de fase pesada por temporada")
    afuera = int(((validos["rango_fp_pct"] < abajo) | (validos["rango_fp_pct"] > arriba_eje)).sum())
    st.caption(f"Eje recortado al percentil 1–99 para ver la caja: {numero(afuera, 0)} análisis quedan fuera del eje "
               "(siguen contados en las medianas; los valores muy altos aparecen cuando el requerido es muy chico).")

    st.markdown("##### Por temporada y eBOE")
    incluir = casilla_repetidas("sistema_fp_repetidas")
    por_eboe = sin_entradas_repetidas(validos, incluir)
    if not incluir:
        st.caption("Sin las entradas repetidas en varios eBOE (posible copia), como en el resto de las comparaciones "
                   "entre eBOE.")
    registro.tabla(tabla_medianas(mediana_por(por_eboe, ["temporada", "eboe"]),
                                  {"temporada": "Temporada", "eboe": "eBOE"}), "Fase pesada por temporada y eBOE")

    st.markdown("##### Por día de producción")
    dias = mediana_por(validos, ["fecha_produccion"])
    series = {"real": ("Real (laboratorio)", "n"), "requerido": ("Requerido (balance)", "n")}
    if CON_COHERENCIA:
        series["coherente"] = (COHERENCIA, "n")
    registro.grafico(lineas_en_el_tiempo(dias, "fecha_produccion", series, "Caudal de fase pesada (m³/h)", "m³/h"),
                     "Caudal de fase pesada por día")
    st.caption("Mediana de los análisis de cada día. Informativo: estos caudales no generan alertas.")

    with st.expander("Por turno"):
        turnos = mediana_por(validos, CLAVES_TURNO).assign(
            fecha_produccion=lambda d: d["fecha_produccion"].dt.strftime("%d/%m/%Y"))
        registro.tabla(tabla_medianas(turnos, {"fecha_produccion": "Día", "turno": "Turno"}), "Fase pesada por turno")
    with st.expander("Análisis"):
        registro.tabla(pd.DataFrame({
            "Fecha y hora": validos["fecha_hora"].dt.strftime("%d/%m/%Y %H:%M"), "Turno": validos["turno"],
            "eBOE": validos["eboe"], "MTPH": validos["tph"].map(lambda v: numero(v, 1)),
            "Entrada (kg/MT)": validos["aceite_fruta"].map(numero),
            "Eficiencia (%)": (validos["eficiencia_par"] * 100).map(lambda v: numero(v, 1)),
            "Licor (%)": validos["aceite_emulsion"].map(numero),
            "Real (m³/h)": validos["caudal_fase_pesada"].map(numero),
            "Requerido (m³/h)": validos["requerido"].map(numero),
            **({f"{COHERENCIA} (m³/h)": validos["coherente"].map(numero)} if CON_COHERENCIA else {}),
            "Rango (%)": validos["rango_fp_pct"].map(lambda v: numero(v, 1)),
            "Outlier (IQR)": validos["outlier"].map({True: "sí", False: ""}),
            "Entrada repetida": validos["entrada_repetida"].map({True: "sí", False: ""})}),
            "Fase pesada por análisis")


def tabla_por_rango(medias: pd.DataFrame, que: str, decimales: int = 1) -> pd.DataFrame:
    """Media, IC 95 % y N por temporada y rango (core.volatilizacion.medias_por_rango) para la pantalla."""
    return pd.DataFrame({
        "Temporada": medias["temporada"].astype(str), "Rango": medias["grupo"],
        f"N {que}": medias["n"].map(lambda v: numero(v, 0) + (" ⚠️" if v < 3 else "")),
        "Media (%)": medias["media"].map(lambda v: numero(v, decimales)),
        "IC 95 %": [f"{numero(a, decimales)} a {numero(b, decimales)}" if pd.notna(a) else "—"
                    for a, b in zip(medias["ic_inf"], medias["ic_sup"])]})


def sin_ic_chico(medias: pd.DataFrame) -> pd.DataFrame:
    """Para el gráfico: los rangos con N < 3 van como punto, sin intervalo (su IC es enorme y aplasta el resto)."""
    chicos = medias["n"] < 3
    return medias.assign(ic_inf=medias["ic_inf"].mask(chicos), ic_sup=medias["ic_sup"].mask(chicos))


def pestana_volatilizacion(registro: Descargas) -> None:
    try:
        parametros = parametros_fase_pesada_planta(planta_elegida())
    except ParametrosIncompletos as error:
        st.warning(str(error))
        return
    st.info(HIPOTESIS)
    st.caption("El rango de fase pesada de la pestaña Fase pesada usa la eficiencia del mismo análisis: compararlo con "
               "la eficiencia daría una relación matemática. Acá se usan dos variables sin esa circularidad: el rango "
               f"de referencia (con la eficiencia fija en {numero(parametros['eficiencia_ref_rango_pct'], 0)} %, "
               "parámetro de la planta) y la fase pesada específica (caudal real / MTPH).")
    variable = st.radio("Variable de fase pesada", list(RANGOS_FP), horizontal=True, key="sistema_vol_variable",
                        format_func=lambda v: f"{RANGOS_FP[v]['nombre']} ({RANGOS_FP[v]['unidad']})")
    rango = RANGOS_FP[variable]
    nombre, unidad, decimales = rango["nombre"], rango["unidad"], rango["decimales"]
    tabla = tabla_fase_pesada(pares_con_emulsion(datos, SIN_EMULSION), parametros)
    filtros, planta = filtros_elegidos(), planta_elegida()
    toneladas = toneladas_planta(planta)
    turnos = eficiencia_eboe_por_turno(tabla, variable)
    dias = eficiencias_por_dia(tabla, variable, toneladas, filtrar_produccion(produccion_planta(planta), filtros))
    if turnos.dropna(subset=["rango"]).empty:
        st.info("No hay pares con caudal de fase pesada y MTPH con estos filtros.")
        return
    st.caption(f"Rangos: {', '.join(rango['etiquetas'])} {unidad} (cada uno incluye su límite inferior). El valor de un "
               "turno o de un día es la mediana de sus análisis.")

    st.markdown("##### Eficiencia eBOE")
    izquierda, derecha = st.columns(2)
    registro.grafico(dispersion_por_temporada(dias, "valor", "eficiencia_eboe", nombre, "Eficiencia eBOE", unidad, "%",
                                              decimales, 1, n="n_pares"),
                     f"Eficiencia eBOE por día vs {nombre.lower()}", donde=izquierda)
    medias_eboe = medias_por_rango(turnos, "eficiencia", variable)
    if not medias_eboe.empty:
        registro.grafico(intervalos_agrupados(sin_ic_chico(medias_eboe), "Eficiencia eBOE (%)", "%", 1, f"{nombre} ({unidad})"),
                         f"Eficiencia eBOE por rango de {nombre.lower()}", donde=derecha)
    st.caption("Puntos: un día de producción (eficiencia de los eBOE juntos, ponderada por las toneladas aprobadas de "
               "cada turno; tenues con N < 3 pares). Intervalos: media e IC 95 % de los turnos de cada rango (cada "
               "turno, la media de sus pares). Los rangos con N < 3 van sin intervalo (⚠️ en la tabla).")
    registro.tabla(tabla_por_rango(medias_eboe, "turnos"), f"Eficiencia eBOE por rango de {nombre.lower()}")

    st.markdown("##### Eficiencia de proceso (rendimiento en tambor)")
    sin_aprobar = turnos_sin_aprobar(produccion_con_borradores(planta), filtros)
    if sin_aprobar:
        st.warning(f"{sin_aprobar} turno{'s' if sin_aprobar > 1 else ''} con producción en borrador: no entra"
                   f"{'n' if sin_aprobar > 1 else ''} hasta aprobarlo{'s' if sin_aprobar > 1 else ''}.")
    proceso = dias.dropna(subset=["eficiencia_proceso"])
    if proceso.empty:
        st.info("No hay días con producción aprobada (aceite envasado y al menos 60 t de fruta) con estos filtros.")
        return
    izquierda, derecha = st.columns(2)
    registro.grafico(dispersion_por_temporada(proceso, "valor", "eficiencia_proceso", nombre, "Eficiencia de proceso",
                                              unidad, "%", decimales, 1),
                     f"Eficiencia de proceso por día vs {nombre.lower()}", donde=izquierda)
    medias_proceso = medias_por_rango(proceso, "eficiencia_proceso", variable)
    if not medias_proceso.empty:
        registro.grafico(intervalos_agrupados(sin_ic_chico(medias_proceso), "Eficiencia de proceso (%)", "%", 1,
                                              f"{nombre} ({unidad})"),
                         f"Eficiencia de proceso por rango de {nombre.lower()}", donde=derecha)
    st.caption("Por día de producción, porque el envasado no coincide con el turno: Σ aceite envasado / Σ fruta de los "
               "turnos aprobados del día, sobre el aceite en fruta de entrada del día (como Análisis › Proceso). Los "
               "días con menos de 60 t no entran. Los rangos con N < 3 van sin intervalo (⚠️ en la tabla).")
    registro.tabla(tabla_por_rango(medias_proceso, "días"), f"Eficiencia de proceso por rango de {nombre.lower()}")
    with st.expander("Días"):
        marcados = proceso.assign(outlier=es_outlier_iqr(proceso["eficiencia_proceso"]))
        st.caption(f"{numero(int(marcados['outlier'].sum()), 0)} días fuera de los límites IQR: se marcan, no se "
                   "excluyen.")
        registro.tabla(pd.DataFrame({
            "Día": marcados["fecha_produccion"].dt.strftime("%d/%m/%Y"), "Temporada": marcados["temporada"].astype(str),
            f"{nombre} ({unidad})": marcados["valor"].map(lambda v: numero(v, decimales)), "Rango": marcados["rango"],
            "Fruta (t)": marcados["fruta_t"].map(lambda v: numero(v, 0)),
            "Eficiencia de proceso (%)": marcados["eficiencia_proceso"].map(lambda v: numero(v, 1)),
            "Outlier (IQR)": marcados["outlier"].map({True: "sí", False: ""})}), "Eficiencia de proceso por día")


def parametros_modelos() -> dict | None:
    """{"balance": parámetros del balance de fase pesada o None, "agrupacion": grupos de programa y cortes de MTPH} de
    la planta para los modelos. Sin el balance, los modelos usan la fase pesada específica (caudal del laboratorio /
    MTPH) y se avisa; sin la agrupación, avisa y devuelve None (no hay modelo)."""
    try:
        agrupacion = agrupacion_de_planta(planta_elegida())
    except ParametrosIncompletos as error:
        st.warning(str(error))
        return None
    balance = parametros_balance_o_nada(planta_elegida())
    if balance is None:
        st.caption("La planta no tiene los parámetros del balance de fase pesada: el modelo usa la fase pesada "
                   "específica (caudal del laboratorio / MTPH); el rango de fase pesada no se calcula.")
    return {"balance": balance, "agrupacion": agrupacion}


def datos_para_modelo(parametros: dict, clave: str, respuesta: str) -> pd.DataFrame:
    """Pares (core.efectos.preparar_datos; sin las entradas repetidas salvo que se marque la casilla, porque el modelo
    compara eBOE) o, para el aceite captado, un registro por turno (las centrífugas, con la barra de filtros)."""
    pares = pares_con_emulsion(datos, SIN_EMULSION)
    if RESPUESTAS[respuesta]["por_turno"]:
        muestras, balance = centrifugas_planta(planta_elegida())
        if not balance.empty:
            muestras, balance = filtrar_centrifugas(muestras, filtros_elegidos()), filtrar_centrifugas(balance,
                                                                                                  filtros_elegidos())
        umbral = umbral_paralelo_planta(planta_elegida())
        modos = primarias_por_turno(muestras, umbral) if umbral is not None and not muestras.empty else None
        st.caption("Aceite captado = aceite de la fase liviana de las primarias en marcha (kg/h, balance de cada "
                   "muestreo sin los copiados; mediana de cada primaria en el turno, sumadas). En %: dividido por el "
                   "aceite removido por los eBOE (Σ MTPH × aceite en fruta de entrada × eficiencia, kg/h). En kg/MT: "
                   "dividido por la MTPH total de los eBOE. Un registro por turno.")
        turnos = datos_por_turno(preparar_datos(tabla_para_modelos(pares, parametros["balance"]),
                                                parametros["agrupacion"]),
                                 captado_por_turno(balance, modos), parametros["agrupacion"])
        if respuesta == "captado_pct" and not turnos.empty:
            mas_de_100 = int((turnos["captado_pct"] > 100).sum())
            st.caption(f"{numero(mas_de_100, 0)} de {numero(int(turnos['captado_pct'].notna().sum()), 0)} turnos con "
                       "más de 100 % captado (error de medición): se marcan, no se excluyen.")
        return turnos
    incluir = casilla_repetidas(f"{clave}_repetidas")
    if not incluir:
        pares = sin_entradas_repetidas(pares)
        st.caption("Sin las entradas repetidas en varios eBOE (posible copia): el modelo compara eBOE.")
    return preparar_datos(tabla_para_modelos(pares, parametros["balance"]), parametros["agrupacion"])


def elegir_respuesta(clave: str) -> str:
    """Eficiencia eBOE, aceite en salida o aceite captado por las primarias (en %, por defecto, o en kg/MT)."""
    opcion = st.radio("Respuesta", ["eficiencia_pct", "aceite_salida", "captado"], horizontal=True, key=clave,
                      format_func=lambda r: "Aceite captado por las primarias" if r == "captado" else
                      f"{RESPUESTAS[r]['nombre']} ({RESPUESTAS[r]['unidad']})")
    if opcion != "captado":
        return opcion
    medida = st.radio("Aceite captado", ["captado_pct", "captado_kg_mt"], horizontal=True, key=f"{clave}_captado",
                      format_func=lambda r: {"captado_pct": "% del aceite removido por los eBOE",
                                             "captado_kg_mt": "kg por tonelada de fruta"}[r])
    if medida == "captado_pct":
        st.caption(AYUDA_CAPTADO + " Más de 100 % no es físico: indica error de medición (se cuentan abajo y no se "
                   "borran).")
    return medida


def tabla_correlaciones(tabla: pd.DataFrame) -> pd.DataFrame:
    """Una fila por par de variables y una columna por temporada: "r (N)"."""
    vista = tabla.assign(par=tabla["x"] + " – " + tabla["y"],
                         valor=[("—" if pd.isna(r) else numero(r, 2)) + f" (N {numero(n, 0)})"
                                for r, n in zip(tabla["r"], tabla["n"])])
    return vista.pivot(index="par", columns="temporada", values="valor").reset_index().rename(columns={"par": "Variables"})


def pestana_efectos(registro: Descargas) -> None:
    parametros = parametros_modelos()
    if parametros is None:
        return
    respuesta = elegir_respuesta("sistema_efectos_respuesta")
    carga = st.radio("Factor de carga", list(CARGAS), horizontal=True, key="sistema_efectos_carga",
                     format_func=lambda c: {"mtph": "MTPH en rangos (por defecto)",
                                            "fp": "Fase pesada específica en rangos"}[c],
                     help="Nunca los dos juntos: dentro de una temporada pueden ser casi la misma variable (en 2026 "
                          "el caudal de fase pesada es casi constante, así que la fase pesada específica es casi 1/MTPH).")
    info = RESPUESTAS[respuesta]
    nombre, unidad, decimales = info["nombre"], info["unidad"], info["decimales"]
    base = datos_para_modelo(parametros, "sistema_efectos", respuesta)
    if base.empty:
        st.info("No hay datos para el modelo con estos filtros.")
        return

    st.markdown("##### Antes del modelo: correlaciones entre los factores numéricos")
    registro.tabla(tabla_correlaciones(correlaciones(base)), "Correlaciones entre factores")
    st.caption("r de Pearson dentro de cada temporada. Con |r| ≥ 0,7 dos variables son casi la misma: no entran juntas "
               "al modelo (por eso usa MTPH o fase pesada específica, nunca las dos).")

    resultado = modelo_efectos(base, respuesta, carga)
    if resultado["medias"] is None:
        st.info(f"No hay datos suficientes para el modelo (N = {resultado['n']}).")
        return
    vif = resultado["vif"]
    for fila in vif[vif["confundido"]].to_dict("records"):
        st.warning(f"**{fila['nombre']}** está confundido" + (
            f" con **{fila['confundido_con']}** (V de Cramér {numero(fila['v_cramer'], 2)})" if fila["confundido_con"]
            else "") + f": VIF {numero(fila['vif'], 1)} > 5. Sus efectos no se pueden separar bien.")
    with st.expander("VIF de cada factor"):
        registro.tabla(pd.DataFrame({"Factor": vif["nombre"], "gl": vif["gl"].map(lambda v: numero(v, 0)),
                                     "VIF": vif["vif"].map(lambda v: numero(v, 2)),
                                     "Confundido con": vif["confundido_con"].fillna("—")}), "VIF de los factores")
        st.caption("VIF = GVIF^(1/gl) (Fox y Monette): con un gl es el VIF de siempre. Más de 5: el factor está "
                   "confundido con otros.")

    st.markdown(f"##### Efectos principales · {nombre}")
    columnas = st.columns(3)
    columnas[0].metric("R²", f"{numero(resultado['r2'] * 100, 1)} %", border=True,
                       help="Parte de la variación de la respuesta que explica el modelo.")
    columnas[1].metric("R² ajustado", f"{numero(resultado['r2_ajustado'] * 100, 1)} %", border=True)
    columnas[2].metric("N", numero(resultado["n"], 0), border=True,
                       help="Registros con todos los datos del modelo (" +
                            ("turnos" if info["por_turno"] else "pares entrada/salida") + ").")
    st.caption(EXPLICACION_MEDIA_AJUSTADA)
    registro.grafico(efectos_principales(resultado["medias"], f"{nombre} ({unidad})", unidad, decimales),
                     f"Efectos principales - {nombre}")
    anova = resultado["anova"]
    registro.tabla(pd.DataFrame({"Factor": anova["nombre"], "gl": anova["gl"].map(lambda v: numero(v, 0)),
                                 "F": anova["f"].map(lambda v: numero(v, 1)), "p": anova["p"].map(texto_p)}),
                   f"ANOVA - {nombre}")
    st.caption(f"Modelo lineal con {', '.join(NOMBRES[f].lower() for f in resultado['factores'])}. ANOVA tipo II: el "
               "efecto de cada factor una vez que están los demás. La fase pesada " +
               ("no entra." if carga == "mtph" else "entra en lugar de la MTPH."))
    with st.expander("Medias ajustadas"):
        medias = resultado["medias"]
        registro.tabla(pd.DataFrame({
            "Factor": medias["nombre"], "Nivel": medias["nivel"],
            "N": medias["n"].map(lambda v: numero(v, 0) + (" ⚠️" if v < 3 else "")),
            f"Media ajustada ({unidad})": [numero(m, decimales) if e else "no estimable"
                                          for m, e in zip(medias["media"], medias["estimable"])],
            "IC 95 %": [f"{numero(a, decimales)} a {numero(b, decimales)}" if e else "—"
                        for a, b, e in zip(medias["ic_inf"], medias["ic_sup"], medias["estimable"])]}),
            f"Medias ajustadas - {nombre}")

    st.markdown("##### Interacción con la carga")
    opciones = ["temporada"] if carga == "fp" else ["temporada", "regimen"]
    por_defecto = 0 if base["temporada"].nunique() > 1 else len(opciones) - 1
    con = st.radio("Interacción con", opciones, index=por_defecto, horizontal=True, key="sistema_efectos_con",
                   format_func=lambda c: {"temporada": "Temporada",
                                          "regimen": "Régimen de agua (FP ≥ 0,8 m³/t o menos)"}[c])
    if base["temporada"].nunique() == 1:
        st.caption("Hay una sola temporada en el período. Para comparar temporadas (por ejemplo, si con agua suficiente "
                   "la eficiencia no cae con la MTPH), elegí en la barra un período que las incluya: «Personalizado» con "
                   "todas las fechas.")
    interaccion = modelo_interaccion(base, respuesta, carga, con)
    if interaccion["celdas"] is None:
        st.info("Hace falta más de un nivel de la carga y de " + ("temporada." if con == "temporada" else
                                                                  "régimen de agua."))
        return
    a = interaccion["a"]
    st.markdown(f"**{NOMBRES[a]} × {NOMBRES[con].lower()}: {texto_p(interaccion['p'])}** · "
                f"{'el efecto de la carga cambia' if interaccion['p'] < 0.05 else 'no hay evidencia de que cambie'} "
                f"según {NOMBRES[con].lower()} (N = {numero(interaccion['n'], 0)}).")
    celdas = interaccion["celdas"]
    registro.grafico(grafico_interaccion(celdas, NOMBRES[a], nombre, unidad, decimales,
                                         orden_de_niveles(a, celdas["a"].unique())),
                     f"Interacción {NOMBRES[a]} x {NOMBRES[con].lower()} - {nombre}")
    st.caption("Media ajustada de cada combinación, con los demás factores repartidos en partes iguales, e IC 95 %. "
               "Las combinaciones sin datos no se dibujan; las de N < 3 se ven tenues.")
    registro.tabla(pd.DataFrame({
        NOMBRES[con]: celdas["b"], NOMBRES[a]: celdas["a"],
        "N": celdas["n"].map(lambda v: numero(v, 0) + (" ⚠️" if 0 < v < 3 else "")),
        f"Media ajustada ({unidad})": [numero(m, decimales) if e else ("sin datos" if n == 0 else "no estimable")
                                      for m, e, n in zip(celdas["media"], celdas["estimable"], celdas["n"])],
        "IC 95 %": [f"{numero(x, decimales)} a {numero(y, decimales)}" if e else "—"
                    for x, y, e in zip(celdas["ic_inf"], celdas["ic_sup"], celdas["estimable"])]}),
        f"Interacción - {nombre}")
    if con == "temporada":
        mostrar_descomposicion(registro, interaccion, base.dropna(subset=[respuesta]), nombre, unidad, decimales)


def mostrar_descomposicion(registro: Descargas, interaccion: dict, base: pd.DataFrame, nombre: str, unidad: str,
                           decimales: int) -> None:
    """Diferencia entre dos temporadas separada en "por operar con otra mezcla de carga" y "a igual carga"
    (core.efectos.descomponer_por_mezcla)."""
    temporadas = orden_de_niveles("temporada", base["temporada"].dropna().unique())
    if len(temporadas) < 2:
        return
    carga = NOMBRES[interaccion["a"]]
    st.markdown(f"##### ¿Cuánto de la diferencia entre temporadas es por operar con otra mezcla de {carga}?")
    uno, dos = st.columns(2)
    elegida_base = uno.selectbox("Temporada de referencia", temporadas, index=len(temporadas) - 2,
                                 key="sistema_descomposicion_base")
    nueva = dos.selectbox("Temporada a explicar", temporadas, index=len(temporadas) - 1,
                          key="sistema_descomposicion_nueva")
    if elegida_base == nueva:
        st.info("Elegí dos temporadas distintas.")
        return
    resultado = descomponer_por_mezcla(interaccion, base, elegida_base, nueva)
    if resultado is None:
        st.info("No hay rangos de carga con datos en las dos temporadas.")
        return
    unidad_dif = "puntos" if unidad == "%" else unidad
    registro.tabla(pd.DataFrame({
        "": [f"{nombre} {elegida_base}", f"{nombre} {nueva}", f"{nueva} con la mezcla de {carga} de {elegida_base}",
             f"Diferencia {elegida_base} → {nueva}", f"· por operar con otra mezcla de {carga}",
             f"· a igual {carga}"],
        f"Valor ({unidad}; diferencias en {unidad_dif})": [numero(resultado[c], decimales) for c in (
            "media_base", "media_nueva", "nueva_con_mezcla_base")] + [
            ("+" if resultado[c] > 0 else "") + numero(resultado[c], decimales)
            for c in ("diferencia", "por_mezcla", "a_igual_carga")]}),
        f"Descomposición {elegida_base}-{nueva} - {nombre}")
    st.caption(f"Con las medias ajustadas de la interacción: la temporada {nueva} se repondera con las proporciones de "
               f"cada rango de {carga} de {elegida_base}. La parte por la mezcla es lo que cambia solo por operar con "
               f"otra distribución de {carga}; la otra parte es la diferencia a igual {carga}. Las dos suman la "
               f"diferencia total. N = {numero(resultado['n_base'], 0)} ({elegida_base}) y "
               f"{numero(resultado['n_nueva'], 0)} ({nueva}).")
    with st.expander(f"Proporciones y medias por rango de {carga}"):
        rangos = resultado["rangos"]
        registro.tabla(pd.DataFrame({
            carga: rangos["rango"],
            f"% {elegida_base}": (rangos["p_base"] * 100).map(lambda v: numero(v, 1)),
            f"% {nueva}": (rangos["p_nueva"] * 100).map(lambda v: numero(v, 1)),
            f"Media ajustada {elegida_base}": rangos["media_base"].map(lambda v: numero(v, decimales)),
            f"Media ajustada {nueva}": rangos["media_nueva"].map(lambda v: numero(v, decimales)),
            f"N {elegida_base}": rangos["n_base"].map(lambda v: numero(v, 0) + (" ⚠️" if v < 3 else "")),
            f"N {nueva}": rangos["n_nueva"].map(lambda v: numero(v, 0) + (" ⚠️" if v < 3 else ""))}),
            f"Proporciones por rango {elegida_base}-{nueva}")


def mostrar_quiebres(registro: Descargas, quiebres: pd.DataFrame, respuesta: str, titulo: str) -> None:
    """Frases y tabla de los quiebres por temporada (core.efectos.segmentada_por_temporada)."""
    for fila in quiebres.to_dict("records"):
        st.markdown("- " + frase_quiebre(fila, respuesta))
    unidad_pendiente = "puntos" if RESPUESTAS[respuesta]["unidad"] == "%" else RESPUESTAS[respuesta]["unidad"]
    registro.tabla(pd.DataFrame({
        "Temporada": quiebres["temporada"].astype(str), "Quiebre (MTPH)": quiebres["quiebre"].map(lambda v: numero(v, 0)),
        f"Pendiente antes ({unidad_pendiente}/MTPH)": quiebres["pendiente_antes"].map(lambda v: numero(v, 3)),
        f"Pendiente después ({unidad_pendiente}/MTPH)": quiebres["pendiente_despues"].map(lambda v: numero(v, 3)),
        "p del cambio": quiebres["p_cambio"].map(lambda v: "—" if pd.isna(v) else texto_p(v)),
        "p después": quiebres["p_despues"].map(lambda v: "—" if pd.isna(v) else texto_p(v)),
        "N": quiebres["n"].map(lambda v: numero(v, 0)), "N después": quiebres["n_despues"].map(lambda v: numero(v, 0))}),
        titulo)


def pestana_umbral(registro: Descargas) -> None:
    parametros = parametros_modelos()
    if parametros is None:
        return
    respuesta = elegir_respuesta("sistema_umbral_respuesta")
    info = RESPUESTAS[respuesta]
    nombre, unidad, decimales = info["nombre"], info["unidad"], info["decimales"]
    base = datos_para_modelo(parametros, "sistema_umbral", respuesta)
    if base.dropna(subset=["tph", respuesta]).empty:
        st.info("No hay datos con MTPH con estos filtros.")
        return
    ajustados, ajustada = segmentada_por_temporada(base, respuesta, ajustado=True)
    st.markdown("##### Ajustado por programa, aceite en fruta, calibre, mes, turno" +
                (" y eBOE" if not info["por_turno"] else ""))
    registro.grafico(curva_mtph(por_mtph(base.assign(_ajustada=ajustada), "_ajustada", por=None), ajustados,
                                f"{nombre} ajustada", unidad, decimales), f"{nombre} ajustada por MTPH")
    st.caption("Respuesta ajustada (residuo parcial): sin el efecto de los demás factores, estimado en el mismo modelo "
               "segmentado. Media e IC 95 % de cada MTPH (redondeada a la unidad), los eBOE juntos; tenues con N < 3. "
               "Línea punteada: el punto de quiebre de cada temporada.")
    mostrar_quiebres(registro, ajustados, respuesta, f"Quiebre de MTPH ajustado - {nombre}")
    st.caption("Regresión segmentada: se prueba cada MTPH entera de 10 a 18 como quiebre (con al menos 10 datos de "
               "cada lado) y se elige la de menor error. Los demás factores entran en el mismo modelo, así la pendiente "
               "no se confunde con ellos (por ejemplo, con programas más agresivos a más MTPH). p del cambio: ¿la "
               "pendiente cambia en el quiebre? p después: ¿por encima del quiebre la respuesta sube o baja?")
    with st.expander("Sin ajustar"):
        crudos, _ = segmentada_por_temporada(base, respuesta, ajustado=False)
        registro.grafico(curva_mtph(por_mtph(base, respuesta, por=None), crudos, nombre, unidad, decimales),
                         f"{nombre} por MTPH sin ajustar")
        mostrar_quiebres(registro, crudos, respuesta, f"Quiebre de MTPH sin ajustar - {nombre}")
    if not info["por_turno"]:
        with st.expander("Por eBOE"):
            tabla = por_mtph(base, respuesta, por="eboe")
            registro.tabla(pd.DataFrame({
                "Temporada": tabla["temporada"].astype(str), "eBOE": tabla["grupo"].astype(str),
                "MTPH": tabla["mtph"].map(lambda v: numero(v, 0)),
                "N": tabla["n"].map(lambda v: numero(v, 0) + (" ⚠️" if v < 3 else "")),
                f"Media ({unidad})": tabla["media"].map(lambda v: numero(v, decimales)),
                "IC 95 %": [f"{numero(x, decimales)} a {numero(y, decimales)}" if pd.notna(x) else "—"
                            for x, y in zip(tabla["ic_inf"], tabla["ic_sup"])]}), f"{nombre} por MTPH y eBOE")


def pestana_antes_despues(registro: Descargas) -> None:
    cambios = cambios_planta(planta_elegida())
    if cambios.empty:
        st.info("No hay cambios en la bitácora de la planta (se cargan en Carga diaria › Cambios operativos).")
        return
    cambios = cambios.sort_values("fecha_hora", ascending=False)
    textos = {int(i): texto_cambio(fila) for i, fila in zip(cambios["id"], cambios.to_dict("records"))}
    uno, dos = st.columns([3, 1])
    elegido = uno.selectbox("Cambio", list(textos), format_func=textos.get, key="sistema_cambio")
    dias = dos.number_input("Días antes y después", min_value=1, max_value=60, value=DIAS_POR_DEFECTO, step=1,
                            key="sistema_cambio_dias")
    fila = cambios[cambios["id"] == elegido].iloc[0]
    dia = fila["fecha_produccion"]
    with crear_sesion(motor()) as sesion:
        tabla = antes_despues(sesion, elegido, int(dias))
    st.caption(f"Antes: {dia - pd.Timedelta(days=dias):%d/%m/%Y} al {dia - pd.Timedelta(days=1):%d/%m/%Y}. Después: "
               f"{dia + pd.Timedelta(days=1):%d/%m/%Y} al {dia + pd.Timedelta(days=dias):%d/%m/%Y}. El día del cambio "
               f"({dia:%d/%m/%Y}) no entra en ninguno de los dos lados. Prueba: Welch si los dos lados son normales "
               "(Anderson-Darling), si no Mann-Whitney.")
    st.info("Una comparación antes/después no prueba la causa: en esos días pudieron cambiar otras cosas (fruta, "
            "programa, MTPH). Miralo junto con la bitácora y los gráficos de evolución.")

    def con(v, d, signo=False):
        if v is None or pd.isna(v):
            return "—"
        return ("+" if signo and v > 0 else "") + numero(v, d)

    registro.tabla(pd.DataFrame({
        "KPI": tabla["kpi"] + " (" + tabla["unidad"] + ")", "Ámbito": tabla["ambito"], "Por": tabla["por"],
        "Antes": [con(v, d) for v, d in zip(tabla["antes"], tabla["decimales"])],
        "Después": [con(v, d) for v, d in zip(tabla["despues"], tabla["decimales"])],
        "Diferencia": [con(v, d, True) for v, d in zip(tabla["diferencia"], tabla["decimales"])],
        "%": [con(v, 1, True) for v in tabla["pct"]],
        "N antes": [numero(n, 0) + (" ⚠️" if n < 3 else "") for n in tabla["n_antes"]],
        "N desp.": [numero(n, 0) + (" ⚠️" if n < 3 else "") for n in tabla["n_despues"]],
        "Prueba": tabla["prueba"].fillna("—"), "p": tabla["p"].map(lambda v: "—" if pd.isna(v) else texto_p(v))}),
        f"Antes y después del cambio del {fila['fecha_hora']:%d-%m-%Y}")
    st.caption("Por: qué se cuenta en el N (cada análisis, cada par entrada/salida, cada día de producción o cada "
               "turno). Si el cambio es de un eBOE, los KPI de los eBOE son solo de ese eBOE; los de la planta, de la "
               "planta. Rendimiento en tambor y eficiencia de proceso: por día, con la producción aprobada (días con al "
               "menos 60 t). Retorno de FP y aceite captado: por turno, desde las centrífugas.")


def pestana_emulsion(registro: Descargas) -> None:
    planta = planta_elegida()
    brix, ph = rango_planta(planta, "°Brix emulsión"), rango_planta(planta, "pH emulsión (aviso)")
    emulsion = filtrar(tabla_emulsion_planta(planta), filtros_elegidos())
    if emulsion.empty:
        st.info("No hay análisis de emulsión con estos filtros.")
        return
    st.markdown("##### °Brix contra pH de la emulsión")
    if aplica_planta(planta)[BRIX]:                 # la planta no mide el °Brix de la emulsión
        st.info(aplica_planta(planta)[BRIX])
    elif brix is None or brix["maximo"] is None or ph is None or ph["maximo"] is None:
        st.warning("Faltan en RangoReferencia el °Brix máximo de la emulsión o el aviso de pH (\"pH emulsión "
                   "(aviso)\"): sin ellos no se pueden marcar las zonas.")
    else:
        con_zona = zonas(emulsion, brix["maximo"], ph["maximo"])
        registro.grafico(brix_contra_ph(con_zona, brix["maximo"], ph["maximo"]), "Brix contra pH de la emulsión")
        st.caption(f"°Brix alto (> {numero(brix['maximo'], 1)}) con pH bajo: posible fruta rota en la mesa. °Brix "
                   f"alto con pH ≥ {numero(ph['maximo'], 1)}: ensuciamiento de la línea. pH > "
                   f"{numero(ph['maximo'], 1)}: riesgo en la separación (revisar la dureza del agua). Límites de "
                   f"RangoReferencia (aviso de pH: {ph['fuente'] or 'sin fuente'}). N = "
                   f"{numero(int(con_zona['zona'].notna().sum()), 0)} muestras con °Brix y pH.")
        resumen = resumen_zonas(con_zona, ["temporada", "eboe"])
        vista = resumen.assign(valor=[f"{numero(p, 1)} % ({numero(n, 0)})" for p, n in zip(resumen["pct"], resumen["n"])])
        vista = vista.pivot(index=["temporada", "eboe"], columns="zona", values="valor").reset_index()
        registro.tabla(vista.rename(columns={"temporada": "Temporada", "eboe": "eBOE"})[
            ["Temporada", "eBOE", *[z for z in ZONAS if z in vista]]].astype(str).fillna("—"),
            "Zonas de la emulsión por temporada y eBOE")
        st.caption("% de las muestras de cada temporada y eBOE (N entre paréntesis).")

    st.markdown("##### Dilución entre el BOE y las centrífugas")
    muestras, _ = centrifugas_planta(planta)
    if muestras.empty:
        st.info("La planta no tiene muestras de centrífugas.")
    else:
        muestras = filtrar_centrifugas(muestras, filtros_elegidos())
        turnos = dilucion_por_turno(muestras, emulsion, datos)
        if turnos.empty:
            st.info("No hay turnos con emulsión de las primarias y del laboratorio del BOE con estos filtros.")
        else:
            dias = turnos.groupby("fecha_produccion").agg(dilucion=("dilucion", "median"),
                                                          n=("dilucion", "size")).reset_index()
            registro.grafico(lineas_en_el_tiempo(dias, "fecha_produccion", {"dilucion": ("Dilución", "n")},
                                                 "Alimentación / BOE", "", 2), "Dilución de la emulsión por día")
            por_mes = resumen_dilucion(turnos, ["temporada", "mes"])
            registro.tabla(pd.DataFrame({
                "Temporada": por_mes["temporada"].astype(str), "Mes": por_mes["mes"],
                "Mediana": por_mes["mediana"].map(lambda v: numero(v, 2)),
                "% de turnos < 1": por_mes["pct_menor_1"].map(lambda v: numero(v, 0)),
                "N turnos": por_mes["n"].map(lambda v: numero(v, 0) + (" ⚠️" if v < 3 else "")),
                "Ponderada": por_mes["ponderada"].map({True: "sí", False: "no (algún turno sin caudal)"})}),
                "Dilución de la emulsión por mes")
            st.caption("Por turno: aceite en la emulsión de alimentación a las primarias (mediana, sin muestras "
                       "copiadas) / aceite en la emulsión del laboratorio del BOE (promedio de los eBOE, ponderado por "
                       "el caudal de fase pesada de cada eBOE; si a algún eBOE le falta el caudal, promedio simple). "
                       "Menos de 1: la emulsión llega más diluida a las centrífugas que como sale del BOE. En el "
                       "gráfico, la mediana de los turnos de cada día.")

    st.markdown("##### Muestras de emulsión por encima de la mediana de la temporada")
    por_mes = pct_sobre_mediana(emulsion, ["temporada", "mes"])
    por_eboe = pct_sobre_mediana(emulsion, ["temporada", "eboe"])
    izquierda, derecha = st.columns(2)
    for donde, tabla, clave, titulo in ((izquierda, por_mes, "mes", "Mes"), (derecha, por_eboe, "eboe", "eBOE")):
        registro.tabla(pd.DataFrame({
            "Temporada": tabla["temporada"].astype(str), titulo: tabla[clave].astype(str),
            "Mediana de la temporada (%)": tabla["mediana_temporada"].map(lambda v: numero(v, 2)),
            "% sobre la mediana": tabla["pct"].map(lambda v: numero(v, 0)),
            "N": tabla["n"].map(lambda v: numero(v, 0) + (" ⚠️" if v < 3 else ""))}),
            f"Emulsión sobre la mediana por {titulo.lower()}", donde=donde)
    st.caption("Indicador de riesgo de volatilización del informe 2023: más muestras por encima de la mediana de la "
               "temporada = licor más rico en aceite. Por definición, en toda la temporada es ~50 %; importa cómo se "
               "reparte entre meses y eBOE.")


PERSONAS = "Equipos de trabajo"
AGRUPACIONES_EBOE = {"Operador de eBOE": ["operador"], "Químico": ["analista"], "Turno": ["turno"],
                     "Operador × turno": ["operador", "turno"], "Químico × operador": ["analista", "operador"]}
AGRUPACIONES_PRIMARIA = {"Operador de centrífugas": ["operador_centrifugas"], "Químico": ["analista"],
                         "Turno": ["turno"], "Químico × operador": ["analista", "operador_centrifugas"]}


def bloque_personas(datos: pd.DataFrame, agrupaciones: dict, ajuste: list[str], clave: str, titulo: str,
                    condiciones: str) -> None:
    """Medias ajustadas por grupo, con su gráfico y su tabla. Nada se registra en Descargas: no se exporta. El gráfico
    va sin la barra de Plotly (que tiene su propio botón de descarga) y la tabla con st.table (sin descarga)."""
    eleccion = st.radio("Agrupar por", list(agrupaciones), horizontal=True, key=clave)
    grupo = agrupaciones[eleccion]
    resultado = medias_por_grupo(datos, "eficiencia_pct", grupo, ajuste)
    medias = resultado["medias"]
    if medias.empty:
        st.info(f"No hay al menos dos grupos con N ≥ {N_MINIMO} con estos filtros.")
        return
    if grupo == ["turno"]:
        medias = medias.set_index("grupo").loc[orden_turnos(medias["grupo"])].reset_index()
    medias = medias[medias["estimable"]]
    if medias.empty:
        st.info("Las medias ajustadas no se pueden estimar: los grupos están confundidos con las condiciones de trabajo "
                "(por ejemplo, cada operador siempre en el mismo eBOE).")
        return
    st.plotly_chart(intervalos(medias, f"{titulo} (%)", "%", 1, titulo_x=eleccion, titulo="Media ajustada e IC del 95 %"),
                    width="stretch", config={"displayModeBar": False})
    st.table(pd.DataFrame({eleccion: medias["grupo"], "N": medias["n"].map(lambda v: numero(v, 0)),
                           "Media ajustada (%)": medias["media"].map(lambda v: numero(v, 1)),
                           "IC 95 %": [f"{numero(a, 1)} a {numero(b, 1)}" for a, b in
                                       zip(medias["ic_inf"], medias["ic_sup"])]}).set_index(eleccion))
    st.caption(f"Ajustado por {condiciones}. N = {numero(resultado['n'], 0)}; R² del modelo "
               f"{numero(resultado['r2'] * 100, 1)} %. Solo grupos con N ≥ {N_MINIMO}"
               + (f" ({resultado['excluidos']} con menos datos no se muestran)." if resultado["excluidos"] else "."))


def tabla_turno_por_temporada(datos: pd.DataFrame, ajuste: list[str]) -> None:
    """Media ajustada por turno dentro de cada temporada: "media (N)", una fila por temporada (st.table)."""
    tabla = turno_por_temporada(datos, "eficiencia_pct", ajuste)
    tabla = tabla[tabla["estimable"]]
    if tabla.empty:
        st.caption("Sin datos suficientes por turno y temporada.")
        return
    tabla = tabla.assign(valor=[f"{numero(m, 1)} % (N {numero(n, 0)})" for m, n in zip(tabla["media"], tabla["n"])])
    vista = tabla.pivot(index="temporada", columns="turno", values="valor")
    st.table(vista[[t for t in orden_turnos(vista.columns)]].rename_axis(index="Temporada", columns=None))


def tabla_brecha_turno(datos: pd.DataFrame, ajuste: list[str]) -> None:
    """Medias ajustadas por turno y temporada con el químico en el modelo, la brecha del T sin y con el químico y la
    frase de conclusión (st.table, no se exporta)."""
    muestra = con_quimico(datos, "eficiencia_pct")
    brechas = brecha_turno_t(datos, "eficiencia_pct", ajuste)
    if brechas.empty:
        st.caption("Sin datos suficientes con químico por turno y temporada.")
        return
    medias = turno_por_temporada(muestra, "eficiencia_pct", [*ajuste, "analista"])
    medias = medias[medias["estimable"]].assign(valor=lambda t: [f"{numero(m, 1)} % (N {numero(n, 0)})"
                                                                 for m, n in zip(t["media"], t["n"])])
    vista = medias.pivot(index="temporada", columns="turno", values="valor") if len(medias) else pd.DataFrame(
        index=brechas["temporada"])
    vista = vista[[t for t in orden_turnos(vista.columns)]]
    for sufijo, titulo in (("sin", "Brecha del T sin químico"), ("con", "Brecha del T con químico")):
        vista[titulo] = [f"{con_signo(b)} puntos ({texto_p(p)})" if pd.notna(b) else "no estimable"
                         for b, p in zip(brechas.set_index("temporada").reindex(vista.index)[f"brecha_{sufijo}"],
                                         brechas.set_index("temporada").reindex(vista.index)[f"p_{sufijo}"])]
    st.table(vista.rename_axis(index="Temporada", columns=None))
    st.markdown(f"**{conclusion_turno_t(brechas)}**")


def pestana_personas(registro: Descargas) -> None:
    st.info(ACLARACION)
    st.caption("Esta pestaña no se exporta (ni PNG, ni Excel, ni «Descargar todo») y no aparece en el modo "
               "presentación. Se ve solo si la planta tiene mostrar_personas = sí.")
    anonimo = st.toggle("Anonimizar", value=True, key="sistema_personas_anonimizar",
                        help="Operador A, B, C… y Químico A, B… por cantidad de datos (A = el que tiene más).")
    parametros = parametros_modelos()
    if parametros is None:
        return
    operadores, personas = operadores_planta(planta_elegida())
    pares = sin_entradas_repetidas(pares_con_emulsion(datos, SIN_EMULSION))
    eboe = datos_eboe(preparar_datos(tabla_para_modelos(pares, parametros["balance"]), parametros["agrupacion"]),
                      operadores)
    _, balance = centrifugas_planta(planta_elegida())
    if not balance.empty:
        balance = filtrar_centrifugas(balance, filtros_elegidos())
    primaria = datos_primaria(balance, personas) if not balance.empty else pd.DataFrame()
    if anonimo:
        eboe = anonimizar(eboe, ["operador", "analista"])
        if not primaria.empty:
            primaria = anonimizar(primaria, ["analista", "operador_centrifugas"])

    st.markdown("##### Eficiencia eBOE")
    bloque_personas(eboe, AGRUPACIONES_EBOE, AJUSTE_EBOE, "sistema_personas_eboe", "Eficiencia eBOE",
                    "eBOE, programa, MTPH, temporada y turno (si no es lo que se agrupa); sin entradas repetidas")
    st.markdown("###### Turno por temporada (eBOE)")
    tabla_turno_por_temporada(eboe, AJUSTE_EBOE)
    st.caption("Media ajustada de cada turno dentro de su temporada (eBOE, programa y MTPH), con N.")

    st.markdown("##### Lectura de los químicos: aceite en fruta de entrada y de salida")
    lectura = lectura_por_quimico(eboe)
    if lectura.empty:
        st.caption(f"Hacen falta al menos dos químicos con N ≥ {N_MINIMO}.")
    else:
        st.table(pd.DataFrame({
            "Químico": lectura["quimico"], "N": lectura["n"].map(lambda v: numero(v, 0)),
            **{f"{lugar}: diferencia (kg/MT)": [
                ("—" if pd.isna(d) else ("+" if d > 0 else "") + numero(d, 2) + f" ({numero(pct, 1)} %)")
                + ("" if pd.isna(p) else f" · {texto_p(p)}")
                for d, pct, p in zip(lectura[f"dif_{clave}"], lectura[f"pct_{clave}"], lectura[f"p_{clave}"])]
               for lugar, clave in (("Entrada", "entrada"), ("Salida", "salida"))},
            "Lectura": lectura["lectura"]}).set_index("Químico"))
        st.caption("Diferencia de cada químico contra la lectura mediana de los químicos, con la misma fruta: modelo "
                   "ajustado por eBOE, programa, MTPH y semana de producción. Una diferencia significativa (p < 0,05) "
                   f"y de al menos {numero(UMBRAL_SESGO_PCT, 0)} % en la entrada o en la salida es un posible sesgo de "
                   "medición, no desempeño: la fruta y la operación son las mismas. Conviene revisarlo con el "
                   "laboratorio (técnica, normalidad, muestreo).")

    st.markdown("##### Químico y turno")
    st.markdown("###### Pares de cada turno medidos por cada químico (%)")
    cruce = quimico_por_turno(eboe)
    if cruce.empty:
        st.caption("Los pares no tienen químico con estos filtros.")
    else:
        vista = cruce.assign(valor=[f"{numero(p, 0)} %" for p in cruce["pct"]]).pivot(
            index=["temporada", "turno"], columns="analista", values="valor").fillna("—")
        vista = vista.reindex(sorted(vista.index, key=lambda i: (i[0], orden_turnos(["M", "T", "N"]).index(i[1])
                                                                  if i[1] in ("M", "T", "N") else 9)))
        st.table(vista.rename_axis(index=["Temporada", "Turno"], columns=None))
        st.caption("% sobre los pares con químico de cada turno y temporada (cada fila suma 100 %).")
    st.markdown("###### Turno con el químico en el modelo (eBOE)")
    tabla_brecha_turno(eboe, AJUSTE_EBOE)
    st.caption("Medias ajustadas por eBOE, programa, MTPH y químico. Brecha del T = media del T − promedio de los "
               "otros turnos, sin y con el químico en el modelo, con la misma muestra (químicos con N ≥ "
               f"{N_MINIMO} en la temporada). Si con el químico la brecha deja de ser significativa o se reduce a "
               "menos de la mitad, se explica por quién midió.")

    st.markdown("###### Participación de cada químico y eficiencia eBOE por temporada")
    participacion = participacion_quimicos(eboe)
    sesgo = set(lectura.loc[lectura["lectura"].str.startswith("posible sesgo"), "quimico"]) if not lectura.empty else set()
    temporadas = temporada_con_y_sin_quimico(eboe, "eficiencia_pct", AJUSTE_EBOE)
    if participacion.empty or temporadas.empty:
        st.caption("Sin datos suficientes con químico por temporada.")
    else:
        vista = participacion.assign(valor=[f"{numero(p, 0)} %" for p in participacion["pct"]]).pivot(
            index="temporada", columns="analista", values="valor").fillna("—")
        vista.columns = [f"{q} ⚠" if q in sesgo else q for q in vista.columns]
        indice = temporadas.set_index("temporada").reindex(vista.index)
        vista["Eficiencia eBOE sin químico"] = [numero(v, 1) + " %" if pd.notna(v) else "—" for v in indice["media_sin"]]
        vista["Con químico"] = [numero(v, 1) + " %" if pd.notna(v) else "no estimable" for v in indice["media_con"]]
        vista["N"] = [numero(v, 0) if pd.notna(v) else "—" for v in indice["n"]]
        st.table(vista.rename_axis(index="Temporada", columns=None))
        frases = []
        for fila in diferencias_por_quimico(temporadas).itertuples():
            if pd.isna(fila.por_quimico):
                frases.append(f"{fila.base} → {fila.nueva}: no se puede separar la parte del químico.")
            else:
                frases.append(f"{fila.base} → {fila.nueva}: la eficiencia eBOE ajustada cambia "
                              f"{con_signo(fila.dif_sin)} puntos; con el mismo químico, {con_signo(fila.dif_con)}. "
                              f"Hasta {con_signo(fila.por_quimico)} puntos podrían venir de quién midió.")
        st.markdown("\n".join(f"- {f}" for f in frases))
        st.caption("% de los pares de la temporada medidos por cada químico (⚠ = posible sesgo de medición en la "
                   "tabla de lectura). Eficiencia ajustada por eBOE, programa, MTPH y turno, sin y con el químico en "
                   "el modelo, con la misma muestra.")

    st.markdown("##### Eficiencia de la centrífuga primaria")
    if primaria.empty:
        st.info("No hay balances de las primarias con estos filtros.")
        return
    bloque_personas(primaria, AGRUPACIONES_PRIMARIA, AJUSTE_PRIMARIA, "sistema_personas_primaria",
                    "Eficiencia de la primaria",
                    "equipo, temporada, turno, químico y aceite en la emulsión de alimentación (si no es lo que se "
                    "agrupa); sin muestreos copiados ni fuera de rango físico")
    st.markdown("###### Turno por temporada (primaria)")
    tabla_turno_por_temporada(primaria, AJUSTE_PRIMARIA)
    st.caption("Media ajustada de cada turno dentro de su temporada (equipo, químico y aceite en la emulsión), con N.")
    st.markdown("###### Turno con el químico en el modelo (primaria)")
    tabla_brecha_turno(primaria, AJUSTE_PRIMARIA)
    st.caption("Medias ajustadas por equipo, aceite en la emulsión y químico; brecha del T sin y con el químico, con "
               "la misma muestra.")


def tabla_pareada(tabla: pd.DataFrame, variable: str, tolerancia: float | None) -> pd.DataFrame:
    """prueba_pareada() con nombres para la pantalla."""
    _, unidad, _, _, decimales = VARIABLES_MUESTREO[variable]
    vista = {"Temporada": tabla["temporada"].astype(str), "eBOE": tabla["eboe"].astype(str),
             "N rondas": tabla["n"].map(lambda v: numero(v, 0) + (" ⚠️" if v < 3 else "")),
             f"Entrada ({unidad})": tabla["media_entrada"].map(lambda v: numero(v, decimales)),
             f"Salida ({unidad})": tabla["media_salida"].map(lambda v: numero(v, decimales)),
             f"Diferencia ({unidad})": tabla["dif"].map(lambda v: con_signo(v, decimales)),
             "Diferencia (%)": tabla["dif_pct"].map(lambda v: con_signo(v, 1)),
             "Prueba": tabla["prueba"].fillna("—"), "p": tabla["p"].map(lambda v: "—" if pd.isna(v) else texto_p(v))}
    if tolerancia is not None:
        vista[f"% rondas fuera de ±{numero(tolerancia, 1)} %"] = tabla["pct_fuera"].map(lambda v: numero(v, 0))
        vista["Aviso"] = tabla["no_comparable"].map({True: "⚠️ pueden no ser comparables", False: ""})
    return pd.DataFrame(vista)


def tabla_cruce(tabla: pd.DataFrame, nombre_base: str) -> pd.DataFrame:
    """Tabla de core.paradas.comparar_con_paradas para la pantalla."""
    return pd.DataFrame({
        "Categoría": tabla["categoria"], "Motivo": tabla["motivo"],
        "N": tabla["n"].map(lambda v: numero(v, 0) + (" ⚠️" if v < 3 else "")),
        "Mediana (%)": tabla["mediana"].map(lambda v: numero(v, 1)),
        f"Diferencia con {nombre_base} (puntos)": tabla["diferencia"].map(lambda v: con_signo(v, 1)),
        "p (Mann-Whitney)": tabla["p"].map(lambda p: texto_p(p) if pd.notna(p) else "—")})


def bloque_perdida_o_envasado(pares, toneladas, produccion, con_turno, orden, meses, por_dia: pd.DataFrame,
                              registro: Descargas) -> None:
    """¿La caída del turno de la parada es pérdida o aceite que queda en los tanques y se envasa después? Eficiencia
    de proceso de ventanas de 1 a 4 turnos que empiezan en el de la parada, contra ventanas sin parada."""
    st.markdown("##### ¿Pérdida o aceite que se envasa después?")
    filas, ventanas_dos = [], None
    for n in (1, 2, 3, 4):
        ventanas = eficiencia_en_ventanas(pares, toneladas, produccion, con_turno, orden, n)
        if meses is not None:
            ventanas = solo_meses(ventanas, meses)
        comparacion = comparar_ventanas(ventanas)
        if n == 2:
            ventanas_dos = comparacion
        filas += [{"Turnos juntos": {1: "solo el de la parada", 2: "parada + siguiente"}.get(n, f"parada + {n - 1}"),
                   **fila} for fila in comparacion.to_dict("records")]
    tabla = pd.DataFrame(filas)
    registro.tabla(pd.DataFrame({
        "Turnos juntos": tabla["Turnos juntos"], "Motivo": tabla["motivo"],
        "N": tabla["n"].map(lambda v: numero(v, 0) + (" ⚠️" if v < 3 else "")),
        "Eficiencia de proceso (%)": tabla["mediana"].map(lambda v: numero(v, 1)),
        "Diferencia con sin parada (puntos)": tabla["diferencia"].map(lambda v: con_signo(v, 1)),
        "p (Mann-Whitney)": tabla["p"].map(lambda p: texto_p(p) if pd.notna(p) else "—")}),
        "Eficiencia de proceso en ventanas de turnos y paradas")
    st.caption("Ventanas de turnos seguidos que empiezan en el turno de la parada (Σ aceite envasado / Σ fruta de los "
               "turnos juntos, sobre el aceite en fruta de entrada ponderado), contra ventanas del mismo largo sin "
               "ninguna parada. Si el aceite queda en los tanques y se envasa después, la caída del turno de la "
               "parada desaparece al sumar los turnos siguientes.")
    for motivo in [m for m in ventanas_dos["motivo"] if m != VENTANA_SIN_PARADA]:
        dia = por_dia[(por_dia["categoria"] == DIA_PARADA) & (por_dia["motivo"] == motivo)]
        dos = ventanas_dos[ventanas_dos["motivo"] == motivo]
        if dia.empty or dos.empty:
            continue
        st.markdown(f"**{motivo}.** {lectura_cip(dia.iloc[0].to_dict(), dos.iloc[0].to_dict())}")


def pestana_paradas(registro: Descargas) -> None:
    st.caption("Eficiencia de los días y turnos con parada contra los que no tuvieron (medianas, N y Mann-Whitney). "
               "El registro de paradas trae el día y las horas, no la hora: el turno de la parada se infiere del hueco "
               "más largo entre muestras del laboratorio ese día (en la parada no se muestrea); si no se distingue del "
               "paso normal del muestreo, queda «no identificado» y esa parada no entra en la comparación por turno.")
    planta_id = planta_elegida()
    with crear_sesion(motor()) as sesion:
        planta = sesion.get(Planta, planta_id)
        list(planta.turnos)
        sesion.expunge(planta)
    todas = paradas_planta(planta_id)
    filtros = filtros_elegidos()
    paradas = del_periodo(todas, filtros.desde - timedelta(days=1) if filtros.desde else None, filtros.hasta)   # la del día anterior: su siguiente
    if con_parada(paradas).empty:
        st.info("No hubo paradas en el período.")
        return
    pares = pares_con_emulsion(datos, SIN_EMULSION)
    produccion = filtrar_produccion(produccion_planta(planta_id), filtros)
    toneladas = toneladas_planta(planta_id)
    dias = eficiencias_dia_planta(planta_id, filtros)
    turnos = eficiencia_por_turno(pares, toneladas, produccion)
    solo = st.checkbox("Solo los meses con paradas", value=True, key="sistema_paradas_meses",
                       help="La fruta y la época cambian en la temporada: se comparan los días y turnos de los mismos "
                            "meses en que hubo paradas.")
    if solo:
        meses = meses_con_paradas(paradas)
        dias, turnos = solo_meses(dias, meses), solo_meses(turnos, meses)
    con_turno = turno_de_la_parada(paradas, tabla_planta(planta_id)["fecha_hora"], planta)
    orden = orden_turnos_planta(planta)

    st.markdown("##### Turno de la parada (inferido)")
    inferidos = con_turno.groupby(["motivo", "turno"]).size().unstack(fill_value=0)
    registro.tabla(inferidos.reset_index().rename(columns={"motivo": "Motivo"}), "Turno de la parada por motivo")
    st.caption("Paradas por motivo y turno inferido. Las cortas (por ejemplo, una limpieza de centrífugas de 1–2 h) "
               "suelen dejar un hueco que no se distingue del muestreo normal: quedan «no identificado».")

    for titulo, valores, categorias, base, claves, nombre_base in (
            ("Por turno", turnos, categorias_de_turnos(turnos, con_turno, orden), OTROS_TURNOS,
             ["fecha_produccion", "turno"], "los turnos sin parada"),
            ("Por día", dias, categorias_de_dias(dias["fecha_produccion"], paradas), SIN_PARADA,
             ["fecha_produccion"], "los días sin parada")):
        st.markdown(f"##### {titulo}")
        for columna, nombre in (("eficiencia_proceso", "Eficiencia de proceso"), ("eficiencia_eboe", "Eficiencia eBOE")):
            tabla = comparar_con_paradas(valores, categorias, columna, base, claves)
            st.markdown(f"**{nombre}**")
            registro.tabla(tabla_cruce(tabla, nombre_base), f"{nombre} {titulo.lower()} y paradas")
            if tabla.loc[tabla["categoria"] == base, "n"].iloc[0] < 3:
                st.warning(f"Hay menos de 3 en {nombre_base}: la comparación no es representativa.")
    bloque_perdida_o_envasado(pares, toneladas, produccion, con_turno, orden, meses if solo else None,
                              comparar_con_paradas(dias, categorias_de_dias(dias["fecha_produccion"], paradas),
                                                   "eficiencia_proceso", SIN_PARADA, ["fecha_produccion"]), registro)
    st.caption("Eficiencia de proceso = rendimiento de aceite envasado / aceite en fruta de entrada (por turno: el "
               "registro de producción del turno; por día: los días con "
               f"{numero(FRUTA_MINIMA_DIA, 0)} t o más). Turno siguiente: el que sigue al de la parada; día siguiente: "
               "el posterior a una parada que no tuvo la suya (si casi todos los días tienen parada, quedan pocos).")


def pestana_muestreo(registro: Descargas) -> None:
    tolerancia = tolerancia_calibre_planta(planta_elegida())
    incluir = casilla_repetidas("sistema_muestreo_repetidas")
    pares = sin_entradas_repetidas(pares_calibre(datos), incluir)
    if pares.empty:
        st.info("No hay rondas con el peso y el n.º de frutos de la entrada y de la salida con estos filtros.")
        return
    st.caption("El eBOE no cambia el tamaño de la fruta: la muestra de salida de una ronda debería traer fruta del "
               "mismo peso medio que la de entrada. Si la salida trae fruta más grande, tiene menos cáscara por kilo y "
               "su aceite en kg/MT sale más bajo aunque el eBOE haya trabajado igual (y al revés). Peso medio del fruto "
               "= peso de la muestra × 1000 / n.º de frutos.")
    if tolerancia is None:
        st.info("La tolerancia de calibre de la planta (tolerancia_calibre_pct) está a definir: se muestran las "
                "diferencias sin aviso. Se completa en la hoja Planta de data/maestros_clientes.xlsx.")
    peso = prueba_pareada(pares, "peso", tolerancia)
    st.markdown(f"**{frase_muestreo(peso, tolerancia)}**")
    if peso["no_comparable"].fillna(False).astype(bool).any():
        st.warning(f"{AVISO_MUESTREO}: revisar cómo se toma la muestra de salida (punto, momento y si se eligen frutos).")

    st.markdown("##### Diferencia de peso medio del fruto, salida contra entrada")
    diferencias = diferencia_por_eboe(pares)
    if not diferencias.empty:
        figura = intervalos_agrupados(diferencias.assign(grupo="eBOE " + diferencias["grupo"]),
                                      "Salida − entrada (% del peso de entrada)", "%", 1, "eBOE")
        figura.add_hline(y=0, line_color="#888888")
        if tolerancia is not None:
            figura.add_hrect(y0=-tolerancia, y1=tolerancia, fillcolor="#2E7D32", opacity=0.08, line_width=0)
        registro.grafico(figura, "Diferencia de calibre salida contra entrada")
        st.caption("Media de las rondas con IC 95 %" + (f"; banda: ±{numero(tolerancia, 1)} % (tolerancia de la "
                                                          "planta)" if tolerancia is not None else "") +
                   ". Arriba de 0: la fruta de la salida es más grande.")
    registro.tabla(tabla_pareada(peso, "peso", tolerancia), "Peso medio del fruto entrada y salida")
    st.caption("Por temporada y eBOE, con las rondas que tienen las dos muestras. Diferencia = salida − entrada de cada "
               "ronda, promediada; % sobre el peso de entrada. Prueba pareada: t si las diferencias son normales "
               "(Anderson-Darling), si no Wilcoxon de rangos con signo.")
    with st.expander("Frutos en 10 kg"):
        registro.tabla(tabla_pareada(prueba_pareada(pares, "frutos", tolerancia), "frutos", tolerancia),
                       "Frutos en 10 kg entrada y salida")
        st.caption("Lo mismo con los frutos en 10 kg (n.º de frutos × 10 / peso de la muestra): más frutos, fruta más "
                   "chica.")
    errores = int(pares["error_carga"].sum())
    if errores:
        st.caption(f"{numero(errores, 0)} rondas con {ERROR_CARGA_MUESTREO}: marcadas, fuera de la prueba y de los "
                   "gráficos.")

    if tolerancia is not None:
        st.markdown("##### Eficiencia eBOE según el calibre de la salida")
        eficiencias = eficiencia_por_calibre(pares, tolerancia)
        if eficiencias.empty:
            st.info("No hay rondas suficientes en cada grupo para comparar.")
        else:
            registro.grafico(intervalos_agrupados(eficiencias, "Eficiencia eBOE (%)", "%", 1,
                                                  "Fruta de la salida contra la de entrada"),
                             "Eficiencia eBOE según el calibre de la salida")
            st.caption(f"Rondas con la fruta de la salida más chica (< −{numero(tolerancia, 1)} %), comparable o más "
                       f"grande (> +{numero(tolerancia, 1)} %) que la de entrada; promedio simple de las rondas con IC "
                       "95 %. Es una comparación entre rondas, no prueba la causa: si las rondas con la salida más "
                       "grande dan más eficiencia, parte de esa eficiencia puede venir de la muestra y no del eBOE.")


PESTANAS = {"Volatilización": pestana_volatilizacion, "Efectos principales": pestana_efectos,
            "Umbral de MTPH": pestana_umbral, "Antes/después": pestana_antes_despues,
            "Emulsión": pestana_emulsion, "Fase pesada": pestana_fase_pesada, "Muestreo": pestana_muestreo}
if not aplica_planta(planta_elegida())[PARADAS]:
    PESTANAS["Paradas"] = pestana_paradas
if mostrar_personas_planta(planta_elegida()) and not en_presentacion():
    PESTANAS[PERSONAS] = pestana_personas
# Con key y on_change, cada pestaña sabe si está abierta (.open): solo se dibuja la abierta.
# bind="query-params": la pestaña queda en la URL (?pestana_sistema=Fase+pesada) y se puede compartir el enlace.
for (nombre, dibujar), pestana in zip(PESTANAS.items(), st.tabs(list(PESTANAS), key="pestana_sistema",
                                                                    on_change="rerun", bind="query-params")):
    if pestana.open:
        with pestana:
            arriba = st.container()
            registro = Descargas(nombre)
            dibujar(registro)
            if nombre != PERSONAS:                 # los análisis por persona no se exportan
                registro.boton_todo(arriba)
