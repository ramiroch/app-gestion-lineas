"""Exporta las figuras de un informe de temporada en inglés (para Word): un PNG por figura (1600×900, scale 2), un
Excel con los datos de cada figura (mismo nombre), indice.md y resumen_informe.json.

Uso:
    python scripts/exportar_informe.py --con-nombres        # SMNI, temporada 2026; nombres SOLO en 05 y 06
    python scripts/exportar_informe.py --planta LEDESMA --temporada 2025 --salida data/capturas/informe_x
    python scripts/exportar_informe.py --sin-png            # sin kaleido: guarda .plotly.json (pruebas)

Salida por defecto: data/capturas/informe_<planta>_<temporada>/ (data/ no se sube a GitHub).

Reglas:
- La temporada completa de los botones de la app (primer a último día con datos), sin los procesos fuera de las
  comparaciones (la fruta de verano de SMNI).
- Mismos datos y cálculos que la app y que scripts/exportar_reunion.py (Contexto, core/); acá solo se arman las figuras
  con títulos, ejes y leyendas en inglés y los colores de marca (eBOE 1 óxido, eBOE 2 naranja suave…).
- Las figuras que comparan eBOE van sin entradas repetidas (casilla de la app apagada).
- Nombres de operadores: solo con --con-nombres y solo en las figuras 05 y 06 (PERSONAS). Nunca en indice.md, en
  resumen_informe.json ni en otras figuras; sin el flag, anonimizados (Operador A, B… por cantidad de datos).
"""

import argparse
import json
import sys
import traceback
import warnings
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
from scipy import stats

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "scripts"))
sys.path.insert(0, str(RAIZ / "app"))
sys.path.insert(0, str(RAIZ))

import graficos as g  # noqa: E402
from exportar_reunion import (ALTO, ANCHO, COLORES_EBOE, ESCALA, GRIS_CLARO, GRIS_OSCURO, NARANJA,  # noqa: E402
                              OXIDO, VERDE, Contexto, Figura, estilizar, redondo)
from sqlalchemy import select  # noqa: E402

from core.analisis_centrifugas import PRIMARIA, PULIDORA, VARIABLES as VARIABLES_CEN  # noqa: E402
from core.consultas import rango_referencia  # noqa: E402
from core.db import crear_motor, crear_sesion  # noqa: E402
from core.exportar import excel_de_tablas, nombre_de_archivo  # noqa: E402
from core.factores import FRUTA_MINIMA_DIA  # noqa: E402
from core.fase_pesada import caudal_fp_balance  # noqa: E402
from core.inicio import temporadas_con_datos  # noqa: E402
from core.mensual import por_mes_y_eboe  # noqa: E402
from core.models import Planta  # noqa: E402
from core.paradas import (DIA_PARADA, SIN_MOTIVO, SIN_PARADA, VENTANA_SIN_PARADA, categorias_de_dias,  # noqa: E402
                          comparar_con_paradas, comparar_ventanas, con_parada, del_periodo, eficiencia_en_ventanas,
                          meses_con_paradas, orden_turnos, resumen_paradas, solo_meses, tabla_paradas,
                          turno_de_la_parada)
from core.personas import anonimizar, datos_eboe  # noqa: E402
from core.programa import combinaciones, etiqueta_de_programa, tipo_de_los_datos, valor_de_programa  # noqa: E402
from core.proceso import resumen_proceso  # noqa: E402
from core.repetidas import sin_entradas_repetidas  # noqa: E402
from core.volatilizacion import eficiencias_por_dia, media_ic  # noqa: E402

warnings.filterwarnings("ignore")

PERSONAS = ("05", "06")                 # las únicas figuras que pueden llevar nombres (--con-nombres)
N_MINIMO_OPERADOR = 20                  # operadores con menos pares quedan fuera del gráfico (van al Excel)
COLORES_TURNO = {"M": NARANJA, "T": OXIDO, "N": VERDE}
COLORES_EQUIPO = [VERDE, NARANJA, GRIS_OSCURO, OXIDO]
COLOR_PARADA = "#D9D9D9"
TURNOS_EN = {"M": "Morning (M)", "T": "Afternoon (T)", "N": "Night (N)"}
MOTIVOS_EN = {"CIP general": "General CIP", "limpieza de centrífugas": "Centrifuge cleaning",
              "fin de temporada": "End of season", "sin CIP": "Stop without CIP", SIN_MOTIVO: "No reason recorded"}
MESES_EN = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]
# Caudal de fase pesada requerido (pedido para el informe): licor a 0,9 %, eficiencia 88 %, 0,15 % de aceite en la
# fase pesada y sin agua de aspersores, a la MTPH media de cada eBOE.
REQUERIDO = {"omega_licor_pct": 0.9, "eficiencia_pct": 88.0, "omega_fp_pct": 0.15, "caudal_aspersores_lh": 0.0}


# ---------------------------------------------------------------- formato en inglés

def num(valor, decimales: int = 1) -> str:
    """Número con punto decimal y coma de miles (inglés); vacío → "–"."""
    if valor is None or pd.isna(valor):
        return "–"
    return f"{float(valor):,.{decimales}f}"


def texto_p_en(p) -> str:
    if p is None or pd.isna(p):
        return "p n/a (N < 3)"
    return "p < 0.001" if p < 0.001 else f"p = {p:.3f}"


def estilo(figura: go.Figure, titulo: str, subtitulo: str, alto: int = ALTO) -> go.Figure:
    """El estilo de la reunión (estilizar) con números en inglés."""
    return estilizar(figura, titulo, subtitulo, alto).update_layout(separators=".,")


def mes_en(fecha) -> str:
    return MESES_EN[pd.Timestamp(fecha).month - 1]


# ---------------------------------------------------------------- datos de la temporada

class Informe:
    """Los datos de una temporada, leídos con el Contexto de la reunión (las mismas funciones de core que la app)."""

    def __init__(self, ctx: Contexto, temporada: int):
        self.ctx, self.t = ctx, temporada
        if temporada not in ctx.temporadas:
            raise ValueError(f"La planta no tiene datos de la temporada {temporada}.")
        self.desde, self.hasta = ctx.temporadas[temporada]
        self.pares = ctx.de(ctx.pares, temporada)
        self.pares_comp = sin_entradas_repetidas(self.pares)
        self.fruta = ctx.de(ctx.fruta, temporada)
        self.emulsion = ctx.de(ctx.emulsion, temporada)
        self.produccion = ctx.produccion[temporada]
        valores = ctx.valores_cen()
        self.valores = ctx.de(valores, temporada) if not valores.empty else valores
        if not self.valores.empty:
            self.valores = self.valores[~self.valores["no_medible"]]
        self.tipo_programa = tipo_de_los_datos(self.pares["programa"].dropna().unique())
        self.paradas_todas = tabla_paradas(ctx.sesion, ctx.planta.id)
        self.paradas = del_periodo(self.paradas_todas, self.desde, self.hasta)
        self.resumen: dict = {}
        self._dias = None

    @property
    def periodo(self) -> str:
        return f"{self.desde:%d/%m/%Y}–{self.hasta:%d/%m/%Y}"

    def eboes(self, tabla: pd.DataFrame) -> list:
        return sorted(tabla["eboe"].dropna().unique())

    def dias(self) -> pd.DataFrame:
        """Por día de producción: aceite en fruta de entrada (ponderado por t), rendimiento (Σ aceite / Σ fruta) y
        eficiencia de proceso, como core.volatilizacion.eficiencias_por_dia (días ≥ FRUTA_MINIMA_DIA t)."""
        if self._dias is None:
            base = eficiencias_por_dia(self.pares, None, self.ctx.toneladas, self.produccion)
            del_dia = dict(list(self.produccion.groupby("fecha_produccion"))) if len(self.produccion) else {}
            entradas = {dia: resumen_proceso(sub, self.ctx.toneladas,
                                             del_dia.get(dia, self.produccion.iloc[0:0]))["totales"]["aceite_entrada"]
                        for dia, sub in self.pares.groupby("fecha_produccion")}
            self._dias = base.assign(aceite_entrada=base["fecha_produccion"].map(entradas))
        return self._dias


# ---------------------------------------------------------------- 01–03: histogramas con curva normal

def histograma_normal(grupos: dict, colores: dict, titulo_x: str, ancho_bin: float) -> tuple[go.Figure, pd.DataFrame]:
    """Histogramas superpuestos (conteos) con la curva normal de cada grupo (misma media y desvío, escalada al N y al
    ancho del bin) y una línea punteada en la media. Devuelve la figura y la tabla de N, media, desvío y mediana."""
    figura, filas = go.Figure(), []
    todos = pd.concat([s.dropna() for s in grupos.values()])
    inicio = np.floor(todos.min() / ancho_bin) * ancho_bin
    fin = np.ceil(todos.max() / ancho_bin) * ancho_bin
    x = np.linspace(inicio, fin, 300)
    for nombre, serie in grupos.items():
        valores = serie.dropna()
        if valores.empty:
            continue
        n, media, desvio = len(valores), float(valores.mean()), float(valores.std(ddof=1)) if len(valores) > 1 else 0.0
        color = colores[nombre]
        etiqueta = f"{nombre}: mean {num(media, 2)}, SD {num(desvio, 2)}, N = {num(n, 0)}"
        figura.add_histogram(x=valores, name=etiqueta, marker=dict(color=color, line=dict(color="white", width=1)),
                             opacity=0.55, xbins=dict(start=inicio, end=fin, size=ancho_bin), legendgroup=nombre)
        if desvio > 0:
            figura.add_scatter(x=x, y=stats.norm.pdf(x, media, desvio) * n * ancho_bin, mode="lines", name=nombre,
                               line=dict(color=color, width=3), showlegend=False, legendgroup=nombre,
                               hoverinfo="skip")
        figura.add_vline(x=media, line=dict(color=color, width=2, dash="dash"))
        filas.append({"group": nombre, "n": n, "mean": media, "sd": desvio, "median": float(valores.median()),
                      "p5": float(valores.quantile(0.05)), "p95": float(valores.quantile(0.95))})
    figura.update_layout(barmode="overlay", xaxis_title=titulo_x, yaxis_title="Number of samples", bargap=0.02,
                         legend=dict(orientation="v", x=0.99, xanchor="right", y=0.98, yanchor="top",
                                     bgcolor="rgba(255,255,255,0.85)"))
    return figura, pd.DataFrame(filas)


def _crudos(tabla: pd.DataFrame, columnas: list[str]) -> pd.DataFrame:
    """Datos por muestra para el Excel (nunca la columna del químico)."""
    return tabla[[c for c in columnas if c in tabla.columns]].copy()


def fig_01(inf: Informe) -> list[Figura]:
    entrada = inf.fruta[inf.fruta["lugar"] == "Entrada"]
    comparables = sin_entradas_repetidas(entrada)
    grupos = {f"eBOE {e}": comparables.loc[comparables["eboe"] == e, "aceite_fruta"] for e in inf.eboes(comparables)}
    figura, tabla = histograma_normal(grupos, COLORES_EBOE, "Oil in fruit, inlet (kg/MT)", 0.25)
    quitadas = len(entrada) - len(comparables)
    nota = f"; {quitadas} repeated inlet samples excluded" if quitadas else ""
    return [Figura("01", "Oil in fruit histogram by eBOE", f"{inf.periodo}; inlet samples{nota}",
                   f"N = {num(tabla['n'].sum(), 0)}", "Inlet oil content per sample with the normal curve of each eBOE.",
                   estilo(figura, "Oil in fruit by eBOE", f"Inlet samples, season {inf.t} ({inf.periodo}){nota}. "
                          "Bars: samples per 0.25 kg/MT; line: normal curve; dashed: mean"),
                   {"Summary": tabla, "Samples": _crudos(comparables, ["fecha_hora", "fecha_produccion", "turno", "eboe",
                                                                     "aceite_fruta"])})]


def fig_02(inf: Informe) -> list[Figura]:
    entrada = inf.fruta[inf.fruta["lugar"] == "Entrada"]
    turnos = [t for t in ("M", "T", "N") if t in set(entrada["turno"])]
    grupos = {TURNOS_EN[t]: entrada.loc[entrada["turno"] == t, "aceite_fruta"] for t in turnos}
    colores = {TURNOS_EN[t]: COLORES_TURNO[t] for t in turnos}
    figura, tabla = histograma_normal(grupos, colores, "Oil in fruit, inlet (kg/MT)", 0.25)
    return [Figura("02", "Oil in fruit histogram by shift", f"{inf.periodo}; inlet samples, all eBOE",
                   f"N = {num(tabla['n'].sum(), 0)}", "Inlet oil content per sample by shift.",
                   estilo(figura, "Oil in fruit by shift", f"Inlet samples of all eBOE, season {inf.t} ({inf.periodo}). "
                          "Bars: samples per 0.25 kg/MT; line: normal curve; dashed: mean"),
                   {"Summary": tabla, "Samples": _crudos(entrada, ["fecha_hora", "fecha_produccion", "turno", "eboe",
                                                                 "aceite_fruta"])})]


def fig_03(inf: Informe) -> list[Figura]:
    salida = inf.fruta[inf.fruta["lugar"] == "Salida"]
    grupos = {f"eBOE {e}": salida.loc[salida["eboe"] == e, "aceite_fruta"] for e in inf.eboes(salida)}
    figura, tabla = histograma_normal(grupos, COLORES_EBOE, "Residual oil in fruit, outlet (kg/MT)", 0.1)
    return [Figura("03", "Residual oil histogram by eBOE", f"{inf.periodo}; outlet samples",
                   f"N = {num(tabla['n'].sum(), 0)}", "Outlet (residual) oil per sample with the normal curve of each eBOE.",
                   estilo(figura, "Residual oil in fruit by eBOE", f"Outlet samples, season {inf.t} ({inf.periodo}). "
                          "Bars: samples per 0.1 kg/MT; line: normal curve; dashed: mean"),
                   {"Summary": tabla, "Samples": _crudos(salida, ["fecha_hora", "fecha_produccion", "turno", "eboe",
                                                                "aceite_fruta"])})]


# ---------------------------------------------------------------- 04: eficiencia por mes

def fig_04(inf: Informe) -> list[Figura]:
    tabla = por_mes_y_eboe(inf.pares_comp, "eficiencia_pct", inf.ctx.toneladas)
    tabla = tabla.assign(month=[f"{MESES_EN[m.month - 1]} {m.year}" for m in pd.PeriodIndex(tabla["mes"], freq="M")])
    orden = list(dict.fromkeys(tabla.sort_values("mes")["month"]))
    figura = go.Figure()
    for eboe, sub in tabla.groupby("eboe", sort=True):
        nombre = f"eBOE {eboe}"
        figura.add_bar(x=sub["month"], y=sub["valor"], name=nombre, marker_color=COLORES_EBOE.get(nombre),
                       text=[f"{num(v, 1)}<br><span style='font-size:13px'>N {num(n, 0)}</span>"
                             for v, n in zip(sub["valor"], sub["n"])],
                       textposition="inside", insidetextanchor="end", textfont=dict(color="white", size=16))
    objetivo = rango_referencia(inf.ctx.sesion, inf.ctx.planta.id, "Eficiencia eBOE")
    if objetivo and objetivo.get("minimo") is not None and objetivo.get("maximo") is not None:
        figura.add_hrect(y0=objetivo["minimo"], y1=objetivo["maximo"], fillcolor=VERDE, opacity=0.08, line_width=0)
        figura.add_annotation(text=f"Target {num(objetivo['minimo'], 0)}–{num(objetivo['maximo'], 0)} %", x=1,
                              xref="paper", xanchor="right", y=objetivo["maximo"], yanchor="bottom", showarrow=False,
                              font=dict(color=VERDE, size=14))
    figura.update_layout(barmode="group", yaxis_title="eBOE efficiency (%)", xaxis_title="",
                         xaxis=dict(categoryorder="array", categoryarray=orden))
    figura.update_yaxes(range=[0, 105])
    ponderada = bool(tabla["ponderada"].all())
    return [Figura("04", "eBOE efficiency by month and eBOE", f"{inf.periodo}; without repeated inlet samples",
                   f"N = {num(tabla['n'].sum(), 0)} pairs",
                   "Monthly eBOE efficiency, " + ("weighted by processed tonnes." if ponderada else
                                                  "weighted by tonnes where production data exists."),
                   estilo(figura, "eBOE efficiency by month",
                          f"Monthly mean weighted by processed tonnes; N = inlet/outlet pairs. Season {inf.t}"),
                   {"Monthly": tabla.drop(columns=["mes"]).rename(columns={"valor": "efficiency_pct"})})]


# ---------------------------------------------------------------- 05–06: operadores

def _por_operador(inf: Informe, columna: str, nombre: str, titulo_y: str, decimales: int) -> tuple:
    datos = datos_eboe(inf.pares_comp.assign(eboe=inf.pares_comp["eboe"].astype(str)), inf.ctx.operadores)
    if not inf.ctx.con_nombres:
        datos = anonimizar(datos, ["operador"])
    datos = datos.dropna(subset=["operador", "eficiencia_pct"])
    if datos.empty:
        raise ValueError("no hay operador del eBOE cargado en la temporada")
    datos = datos.assign(programa_valor=datos["programa"].map(lambda p: valor_de_programa(p, inf.tipo_programa)))
    filas = []
    for operador, sub in datos.groupby("operador"):
        ic = media_ic(sub["eficiencia_pct"])
        segunda = sub[columna].dropna()
        filas.append({"operator": operador, "n": ic["n"], "efficiency_mean_pct": ic["media"],
                      "ci_low": ic["ic_inf"], "ci_high": ic["ic_sup"], f"{nombre}_mean": segunda.mean(),
                      f"{nombre}_n": len(segunda),
                      **{f"pairs_eBOE_{e}": int((sub["eboe"] == e).sum()) for e in sorted(datos["eboe"].unique())}})
    tabla = pd.DataFrame(filas).sort_values("efficiency_mean_pct", ascending=False)
    en_grafico = tabla[tabla["n"] >= N_MINIMO_OPERADOR]
    if len(en_grafico) < 2:
        raise ValueError(f"menos de dos operadores con N ≥ {N_MINIMO_OPERADOR} pares")
    figura = make_subplots(rows=2, cols=1, shared_xaxes=True, vertical_spacing=0.08, row_heights=[0.6, 0.4])
    # Punto con IC (no barra): el eje no empieza en 0 y una barra cortada exageraría las diferencias.
    figura.add_scatter(row=1, col=1, x=en_grafico["operator"], y=en_grafico["efficiency_mean_pct"], mode="markers+text",
                       marker=dict(color=VERDE, size=16), name="eBOE efficiency", showlegend=False,
                       error_y=dict(type="data", symmetric=False,
                                    array=en_grafico["ci_high"] - en_grafico["efficiency_mean_pct"],
                                    arrayminus=en_grafico["efficiency_mean_pct"] - en_grafico["ci_low"], color=VERDE,
                                    thickness=2, width=10),
                       text=[f"{num(v, 1)} %" for v in en_grafico["efficiency_mean_pct"]], textposition="middle right",
                       textfont=dict(size=16))
    figura.add_bar(row=2, col=1, x=en_grafico["operator"], y=en_grafico[f"{nombre}_mean"], marker_color=NARANJA,
                   name=titulo_y, showlegend=False, text=[num(v, decimales) for v in en_grafico[f"{nombre}_mean"]],
                   textposition="inside", insidetextanchor="end", textfont=dict(color="white", size=15))
    for operador, n in zip(en_grafico["operator"], en_grafico["n"]):
        figura.add_annotation(x=operador, y=1.0, xref="x", yref="paper", yanchor="bottom", showarrow=False,
                              text=f"N {num(n, 0)}", font=dict(size=13, color=GRIS_OSCURO))
    bajo = en_grafico["ci_low"].fillna(en_grafico["efficiency_mean_pct"]).min()
    alto = en_grafico["ci_high"].fillna(en_grafico["efficiency_mean_pct"]).max()
    figura.update_yaxes(title_text="eBOE efficiency (%)", row=1, col=1, range=[np.floor(bajo - 1), np.ceil(alto + 1)])
    figura.update_yaxes(title_text=titulo_y, row=2, col=1)
    figura.update_xaxes(tickangle=-30, row=2, col=1)
    afuera = tabla[tabla["n"] < N_MINIMO_OPERADOR]
    return figura, tabla, en_grafico, afuera


def _figura_operador(inf: Informe, codigo: str, columna: str, nombre: str, titulo_y: str, decimales: int,
                     titulo: str) -> list[Figura]:
    figura, tabla, en_grafico, afuera = _por_operador(inf, columna, nombre, titulo_y, decimales)
    nota = (f"; {len(afuera)} operator{'s' if len(afuera) > 1 else ''} with fewer than {N_MINIMO_OPERADOR} pairs only in the Excel" if len(afuera)
            else "")
    anonimo = "" if inf.ctx.con_nombres else " Operators anonymised."
    return [Figura(codigo, titulo, f"{inf.periodo}; without repeated inlet samples; operators with N ≥ "
                   f"{N_MINIMO_OPERADOR}{nota}", f"N = {num(en_grafico['n'].sum(), 0)} pairs, {len(en_grafico)} operators",
                   "Simple means per pair (not adjusted for program, MTPH or fruit)." + anonimo,
                   estilo(figura, titulo, "Top: mean eBOE efficiency per pair with 95 % CI; bottom: "
                          f"{titulo_y[0].lower()}{titulo_y[1:]}. Raw means, not adjusted for working conditions{nota}.{anonimo}"),
                   {"By operator": tabla})]


def fig_05(inf: Informe) -> list[Figura]:
    return _figura_operador(inf, "05", "programa_valor", "program", "Average program", 1,
                            "eBOE efficiency by operator and average program")


def fig_06(inf: Informe) -> list[Figura]:
    return _figura_operador(inf, "06", "tph", "mtph", "Average MTPH", 1, "eBOE efficiency by operator and average MTPH")


# ---------------------------------------------------------------- 07: emulsión por día

def porcentaje_sobre(valores: pd.Series, limite: float) -> float | None:
    valores = valores.dropna()
    return float((valores > limite).mean() * 100) if len(valores) else None


def fig_07(inf: Informe) -> list[Figura]:
    emulsion = inf.emulsion.dropna(subset=["aceite_emulsion"])
    if emulsion.empty:
        raise ValueError("sin muestras de emulsión en la temporada")
    diaria = (emulsion.groupby(["fecha_produccion", "eboe"])["aceite_emulsion"].agg(n="count", mean="mean")
              .reset_index())
    figura = go.Figure()
    figura.add_hrect(y0=0.8, y1=1.0, fillcolor=VERDE, opacity=0.08, line_width=0)
    figura.add_hline(y=1.0, line=dict(color=VERDE, width=2, dash="dash"),
                     annotation_text="1.0 %", annotation_position="top left", annotation_font_color=VERDE)
    textos = []
    for eboe, sub in diaria.groupby("eboe", sort=True):
        nombre = f"eBOE {eboe}"
        figura.add_scatter(x=sub["fecha_produccion"], y=sub["mean"], name=nombre, mode="lines+markers",
                           line=dict(color=COLORES_EBOE.get(nombre), width=2), marker=dict(size=6))
        textos.append(f"{nombre} {num(porcentaje_sobre(emulsion.loc[emulsion['eboe'] == eboe, 'aceite_emulsion'], 1.0), 0)} %")
    total = porcentaje_sobre(emulsion["aceite_emulsion"], 1.0)
    figura.update_layout(yaxis_title="Oil in emulsion (%, daily mean)", xaxis_title="Production day")
    subtitulo = (f"Samples above 1.0 %: {', '.join(textos)}; plant {num(total, 0)} %. Band: 0.8–1.0 %. "
                 f"N = {num(len(emulsion), 0)} samples, {num(diaria['fecha_produccion'].nunique(), 0)} days")
    resumen = pd.DataFrame([{"eboe": e, "n": int(s["aceite_emulsion"].count()), "mean": s["aceite_emulsion"].mean(),
                             "median": s["aceite_emulsion"].median(),
                             "pct_samples_above_1": porcentaje_sobre(s["aceite_emulsion"], 1.0)}
                            for e, s in emulsion.groupby("eboe")])
    return [Figura("07", "Emulsion by day and eBOE", inf.periodo, f"N = {num(len(emulsion), 0)} samples",
                   f"Daily mean oil in emulsion per eBOE; {num(total, 0)} % of samples above 1.0 %.",
                   estilo(figura, "Oil in emulsion by day", subtitulo),
                   {"Daily": diaria, "Summary": resumen})]


# ---------------------------------------------------------------- 08–09: burbujas

def _burbujas(inf: Informe, eboe: int, codigo: str) -> list[Figura]:
    combos = combinaciones(inf.pares_comp, tipo=inf.tipo_programa)
    combos = combos[combos["eboe"] == eboe]
    if combos.empty:
        raise ValueError(f"sin pares con programa y MTPH en el eBOE {eboe}")
    valor = {p: valor_de_programa(p, inf.tipo_programa) for p in combos["programa"].unique()}
    programas = sorted(valor, key=lambda p: (valor[p] is None, valor[p] or 0, p))
    escala_programas = sorted({float(v) for v in valor.values() if v is not None})
    tamano = 2 * combos["n"].max() / 55 ** 2
    figura = go.Figure()
    for programa in programas:
        sub = combos[combos["programa"] == programa]
        figura.add_scatter(x=sub["mtph"], y=sub["media"], mode="markers", name=str(programa).replace(",", "."),
                           marker=dict(size=sub["n"], sizemode="area", sizeref=tamano, sizemin=5,
                                       color=g._azul_de_programa(valor[programa], escala_programas, inf.tipo_programa),
                                       opacity=[0.85 if r else 0.25 for r in sub["representativa"]],
                                       line=dict(color="white", width=1)))
    figura.update_layout(xaxis_title="MTPH (rounded)", yaxis_title="eBOE efficiency (%, mean)",
                         legend=dict(title=dict(text="Program"), orientation="v", itemsizing="constant", x=1.01, xanchor="left", y=1,
                                     yanchor="top"), margin=dict(r=140))
    figura.update_xaxes(dtick=1)
    poco = int((~combos["representativa"]).sum())
    return [Figura(codigo, f"Efficiency vs MTPH by program, eBOE {eboe}", f"{inf.periodo}; without repeated inlet samples",
                   f"N = {num(combos['n'].sum(), 0)} pairs, {len(combos)} combinations",
                   "Mean eBOE efficiency per program and MTPH; bubble size = N.",
                   estilo(figura, f"Efficiency vs MTPH by program · eBOE {eboe}",
                          f"Colour: program; size: number of pairs (N = {num(combos['n'].sum(), 0)}). Faded: N < 3 "
                          f"({poco} combinations). Season {inf.t}"),
                   {"Combinations": combos.rename(columns={"media": "efficiency_mean_pct", "desvio": "sd",
                                                           "ic_inf": "ci_low", "ic_sup": "ci_high"})})]


def fig_08(inf: Informe) -> list[Figura]:
    return _burbujas(inf, 1, "08")


def fig_09(inf: Informe) -> list[Figura]:
    return _burbujas(inf, 2, "09")


# ---------------------------------------------------------------- 10–11: por día (producción)

def fig_10(inf: Informe) -> list[Figura]:
    dias = inf.dias().dropna(subset=["aceite_entrada", "rendimiento"])
    if len(dias) < 3:
        raise ValueError("menos de 3 días con producción aprobada y análisis de entrada")
    ajuste = stats.linregress(dias["aceite_entrada"], dias["rendimiento"])
    figura = go.Figure()
    figura.add_scatter(x=dias["aceite_entrada"], y=dias["rendimiento"], mode="markers", name="Production day",
                       marker=dict(color=VERDE, size=10, opacity=0.75, line=dict(color="white", width=1)))
    x = np.array([dias["aceite_entrada"].min(), dias["aceite_entrada"].max()])
    figura.add_scatter(x=x, y=ajuste.intercept + ajuste.slope * x, mode="lines", name="Linear fit",
                       line=dict(color=NARANJA, width=3))
    figura.update_layout(xaxis_title="Oil in fruit, inlet (kg/MT, daily mean weighted by tonnes)",
                         yaxis_title="Oil yield (kg/MT)")
    r2 = ajuste.rvalue ** 2
    lectura = (f"Yield = {num(ajuste.intercept, 2)} + {num(ajuste.slope, 2)} × oil in fruit; R² = {num(r2, 2)}, "
               f"{texto_p_en(ajuste.pvalue)}")
    return [Figura("10", "Oil content in fruit vs oil yield by day", f"{inf.periodo}; days ≥ {FRUTA_MINIMA_DIA} t",
                   f"N = {len(dias)} days", lectura + ".",
                   estilo(figura, "Oil in fruit vs oil yield by day",
                          f"Yield = packed oil / processed fruit (Yields, approved). {lectura}. N = {len(dias)} days "
                          f"with ≥ {FRUTA_MINIMA_DIA} t"),
                   {"Daily": dias[["fecha_produccion", "fruta_t", "aceite_entrada", "rendimiento", "eficiencia_proceso"]]
                    .rename(columns={"fruta_t": "fruit_t", "aceite_entrada": "oil_in_fruit_kg_mt",
                                     "rendimiento": "oil_yield_kg_mt", "eficiencia_proceso": "process_efficiency_pct"}),
                    "Fit": pd.DataFrame([{"intercept": ajuste.intercept, "slope": ajuste.slope, "r2": r2,
                                          "p": ajuste.pvalue, "n_days": len(dias)}])})]


def fig_11(inf: Informe) -> list[Figura]:
    dias = inf.dias().dropna(subset=["eficiencia_proceso"])
    if dias.empty:
        raise ValueError("sin días con eficiencia de proceso")
    paradas = con_parada(inf.paradas)
    figura = go.Figure()
    for dia in pd.to_datetime(paradas["fecha_produccion"]):
        figura.add_vrect(x0=dia - pd.Timedelta(hours=12), x1=dia + pd.Timedelta(hours=12), fillcolor=COLOR_PARADA,
                         opacity=0.8, line_width=0, layer="below")
    fechas = pd.to_datetime(dias["fecha_produccion"])
    figura.add_scatter(x=fechas, y=dias["eficiencia_proceso"], mode="lines+markers",
                       name="Process efficiency", line=dict(color=VERDE, width=2), marker=dict(size=6))
    if len(paradas):          # muestra de la banda en la leyenda
        figura.add_scatter(x=[fechas.iloc[0]], y=[None], mode="markers", name="Day with stop",
                           marker=dict(symbol="square", size=14, color=COLOR_PARADA))
    mediana = float(dias["eficiencia_proceso"].median())
    figura.add_hline(y=mediana, line=dict(color=GRIS_OSCURO, width=1.5, dash="dot"),
                     annotation_text=f"Median {num(mediana, 1)} %", annotation_position="top left")
    figura.update_layout(yaxis_title="Total oil extraction efficiency (%)", xaxis_title="Production day",
                         xaxis_type="date")
    resumen = resumen_paradas(inf.paradas)
    tabla = dias[["fecha_produccion", "fruta_t", "aceite_entrada", "rendimiento", "eficiencia_proceso"]].merge(
        paradas[["fecha_produccion", "horas", "motivo"]].assign(
            fecha_produccion=pd.to_datetime(paradas["fecha_produccion"])),
        how="left", on="fecha_produccion")
    return [Figura("11", "Total oil extraction efficiency by day", f"{inf.periodo}; days ≥ {FRUTA_MINIMA_DIA} t",
                   f"N = {len(dias)} days; {resumen['dias']} days with stops ({num(resumen['horas'], 1)} h)",
                   f"Daily process efficiency (packed oil yield / inlet oil in fruit); median {num(mediana, 1)} %.",
                   estilo(figura, "Total oil extraction efficiency by day",
                          f"Oil yield / oil in fruit at the inlet, per day with ≥ {FRUTA_MINIMA_DIA} t. Grey: days with a "
                          f"stop ({resumen['dias']} days, {num(resumen['horas'], 1)} h). N = {len(dias)} days"),
                   {"Daily": tabla.assign(motivo=tabla["motivo"].map(lambda m: MOTIVOS_EN.get(m, m)))})]


# ---------------------------------------------------------------- 12: primaria por día

def fig_12(inf: Informe) -> list[Figura]:
    valores = inf.valores
    if valores.empty:
        raise ValueError("sin muestras de centrífugas en la temporada")
    primarias = valores[valores["tipo"] == PRIMARIA]
    paneles = [("caudal_emulsion", "Feed flow (L/h)", 0), ("aceite_emulsion", "Oil in feed emulsion (%)", 2),
               ("aceite_pesada", "Oil in heavy phase (%)", 2)]
    figura = make_subplots(rows=3, cols=1, shared_xaxes=True, vertical_spacing=0.05)
    equipos = sorted(primarias["equipo"].unique(), key=lambda e: (e != "GEA 750", e))
    tablas = []
    for fila, (variable, titulo, _) in enumerate(paneles, start=1):
        datos = primarias[primarias["variable"] == variable].assign(
            fecha_produccion=lambda d: pd.to_datetime(d["fecha_hora"]).map(lambda f: f.normalize()))
        diaria = datos.groupby(["fecha_produccion", "equipo"])["valor"].agg(n="count", mean="mean").reset_index()
        todos_los_dias = pd.date_range(primarias["fecha_hora"].min().normalize(), primarias["fecha_hora"].max().normalize())
        for k, equipo in enumerate(equipos):
            sub = diaria[diaria["equipo"] == equipo]
            if sub.empty:
                continue
            # todos los días: la línea se corta en los días sin muestras (no une días lejanos)
            sub = sub.set_index("fecha_produccion").reindex(todos_los_dias).rename_axis("fecha_produccion").reset_index()
            figura.add_scatter(row=fila, col=1, x=sub["fecha_produccion"], y=sub["mean"], mode="lines+markers",
                               name=equipo, legendgroup=equipo, showlegend=fila == 1,
                               line=dict(color=COLORES_EQUIPO[k % len(COLORES_EQUIPO)], width=2), marker=dict(size=5))
        figura.update_yaxes(title_text=titulo, row=fila, col=1, tickformat=",")
        tablas.append(diaria.assign(variable=variable))
    figura.update_xaxes(title_text="Day", row=3, col=1)
    tabla = pd.concat(tablas, ignore_index=True)
    n = primarias[primarias["variable"].isin([p[0] for p in paneles])].groupby("variable")["valor"].count()
    textos = ", ".join(f"{t.split(' (')[0].lower()} {num(n.get(v, 0), 0)}" for v, t, _ in paneles)
    return [Figura("12", "Primary centrifuge by day", f"{inf.periodo}; daily mean per centrifuge; copied and "
                   "invalid samples excluded", f"N samples: {textos}",
                   "Feed flow, oil in feed emulsion and oil in heavy phase of the primary centrifuges, daily means.",
                   estilo(figura, "Primary centrifuge by day",
                          f"Daily mean per centrifuge (copied and invalid samples excluded). N samples: {textos}",
                          alto=1100),
                   {"Daily": tabla})]


# ---------------------------------------------------------------- 13: efecto del CIP

def cip(inf: Informe) -> dict:
    """Eficiencia de proceso del día del CIP (contra días sin parada) y de ventanas de 2 y 4 turnos que empiezan en el
    turno del CIP (contra ventanas sin parada), en los meses con paradas (como Sistema › Paradas)."""
    ctx = inf.ctx
    paradas = del_periodo(inf.paradas_todas, inf.desde - timedelta(days=1), inf.hasta)
    if con_parada(paradas).empty:
        raise ValueError("no hubo paradas en la temporada")
    meses = meses_con_paradas(paradas)
    dias = solo_meses(eficiencias_por_dia(inf.pares, None, ctx.toneladas, inf.produccion), meses)
    por_dia = comparar_con_paradas(dias, categorias_de_dias(dias["fecha_produccion"], paradas), "eficiencia_proceso",
                                   SIN_PARADA, ["fecha_produccion"])
    con_turno = turno_de_la_parada(paradas, ctx.fruta["fecha_hora"], ctx.planta)
    orden = orden_turnos(ctx.planta)
    ventanas = {n: comparar_ventanas(solo_meses(eficiencia_en_ventanas(inf.pares, ctx.toneladas, inf.produccion,
                                                                       con_turno, orden, n), meses))
                for n in (1, 2, len(orden) * 2)}
    return {"por_dia": por_dia, "ventanas": ventanas, "turnos_por_dia": len(orden), "meses": meses}


def fig_13(inf: Informe) -> list[Figura]:
    datos = cip(inf)
    motivo = "CIP general"
    dia = datos["por_dia"]
    base_dia = dia[dia["categoria"] == SIN_PARADA].iloc[0]
    cip_dia = dia[(dia["categoria"] == DIA_PARADA) & (dia["motivo"] == motivo)]
    if cip_dia.empty:
        raise ValueError("no hay días con CIP general con eficiencia de proceso")
    largo = max(datos["ventanas"])
    grupos = [("Day of CIP", cip_dia.iloc[0], base_dia, "days without stop")]
    nombres = {2: "CIP shift + next shift", largo: f"CIP shift + {largo - 1} next (≈ 2 days)"}
    for n in (2, largo):
        comparacion = datos["ventanas"][n]
        fila = comparacion[comparacion["motivo"] == motivo]
        if fila.empty:
            continue
        grupos.append((nombres[n], fila.iloc[0], comparacion[comparacion["motivo"] == VENTANA_SIN_PARADA].iloc[0],
                       f"{n}-shift windows without stop"))
    filas = []
    figura = go.Figure()
    for etiqueta, con, sin, nombre_sin in grupos:
        filas += [{"window": etiqueta, "group": "General CIP", "n": int(con["n"]), "median_pct": con["mediana"],
                   "difference_points": con["diferencia"], "p_mann_whitney": con["p"]},
                  {"window": etiqueta, "group": f"Without stop ({nombre_sin})", "n": int(sin["n"]),
                   "median_pct": sin["mediana"], "difference_points": None, "p_mann_whitney": None}]
    tabla = pd.DataFrame(filas)
    orden = [g_[0] for g_ in grupos]
    for grupo, color, nombre in (("General CIP", OXIDO, "General CIP"), ("Without", VERDE, "Without stop")):
        sub = tabla[tabla["group"].str.startswith(grupo)].set_index("window").reindex(orden)
        figura.add_bar(x=orden, y=sub["median_pct"], name=nombre, marker_color=color,
                       text=[f"{num(v, 1)} %<br><span style='font-size:13px'>N {num(n, 0)}</span>"
                             for v, n in zip(sub["median_pct"], sub["n"])],
                       textposition="inside", insidetextanchor="end", textfont=dict(color="white", size=17))
    for etiqueta, con, _, _ in grupos:
        figura.add_annotation(x=etiqueta, y=100, yanchor="bottom", showarrow=False, font=dict(size=15, color=GRIS_OSCURO),
                              text=f"{'+' if con['diferencia'] >= 0 else '−'}{num(abs(con['diferencia']), 1)} points · "
                                   f"{texto_p_en(con['p'])}")
    figura.update_layout(barmode="group", yaxis_title="Process efficiency (%, median)", xaxis_title="")
    figura.update_yaxes(range=[0, 108])
    meses = ", ".join(MESES_EN[m - 1] for _, m in sorted(datos["meses"]))
    return [Figura("13", "CIP effect on process efficiency", f"{inf.periodo}; months with stops ({meses})",
                   "; ".join(f"{e}: CIP {int(c['n'])} vs {int(s['n'])}" for e, c, s, _ in grupos),
                   "The drop remains over the whole CIP day and over the CIP shift plus the next one, so it is not "
                   "oil packed in the following shift; over two days it gets smaller.",
                   estilo(figura, "CIP effect on process efficiency",
                          f"Median process efficiency of the CIP day and of windows starting at the CIP shift vs the same "
                          f"windows without any stop; Mann-Whitney. Months with stops ({meses}), season {inf.t}"),
                   {"Comparison": tabla})]


FIGURAS = [fig_01, fig_02, fig_03, fig_04, fig_05, fig_06, fig_07, fig_08, fig_09, fig_10, fig_11, fig_12, fig_13]


# ---------------------------------------------------------------- resumen_informe.json

def _media_mediana(serie: pd.Series, decimales: int = 2) -> dict:
    valores = serie.dropna()
    return {"media": redondo(valores.mean(), decimales) if len(valores) else None,
            "mediana": redondo(valores.median(), decimales) if len(valores) else None, "n": int(len(valores))}


def _mediana(serie: pd.Series, decimales: int = 2):
    valores = serie.dropna()
    return redondo(valores.median(), decimales) if len(valores) else None


def _cen(valores: pd.DataFrame, variable: str, equipo: str | None = None, tipo: str | None = None) -> pd.Series:
    datos = valores[valores["variable"] == variable]
    if equipo is not None:
        datos = datos[datos["equipo"] == equipo]
    if tipo is not None:
        datos = datos[datos["tipo"] == tipo]
    return datos["valor"]


def resumen_informe(inf: Informe) -> dict:
    """Los números del informe (sin nombres de personas). Totales como Análisis › Proceso (ponderados por t)."""
    ctx = inf.ctx
    totales = resumen_proceso(inf.pares, ctx.toneladas, inf.produccion)
    tot, por_eboe = totales["totales"], {e["eboe"]: e for e in totales["eboes"]}
    paradas = resumen_paradas(inf.paradas)
    resumen = {"planta": ctx.planta.nombre, "temporada": inf.t, "periodo": [str(inf.desde), str(inf.hasta)],
               "notas": ["Medias ponderadas por toneladas aprobadas donde dice 'ponderada'; el resto, simples.",
                         "Sin la fruta de verano (proceso fuera de las comparaciones).",
                         "Entrada, salida y eficiencia por eBOE: todos los pares (las figuras que comparan eBOE van sin "
                         "entradas repetidas)."]}
    resumen["planta_totales"] = {
        "fruta_procesada_t": redondo(tot["fruta_t"], 1), "aceite_producido_kg": redondo(tot["aceite_envasado_kg"], 1),
        "rendimiento_kg_mt": redondo(tot["rendimiento"], 3), "eficiencia_proceso_pct": redondo(tot["eficiencia_proceso"], 2),
        "aceite_en_fruta_entrada_kg_mt_ponderada": redondo(tot["aceite_entrada"], 3),
        "n_turnos_produccion": tot["n_turnos"],
        "horas_sin_procesar": redondo(paradas["horas"], 1), "dias_con_parada": paradas["dias"],
        "horas_sin_procesar_por_motivo": [{"motivo": p["motivo"], "motivo_en": MOTIVOS_EN.get(p["motivo"], p["motivo"]),
                                           "dias": int(p["dias"]), "horas": redondo(p["horas"], 1)}
                                          for p in paradas["por_motivo"]]}
    resumen["eficiencia_eboe_planta_pct"] = {"valor": redondo(tot["eficiencia"], 2), "ponderada": tot["ponderada"],
                                             "n_pares": tot["n_pares"]}

    entrada = inf.fruta[inf.fruta["lugar"] == "Entrada"]
    salida = inf.fruta[inf.fruta["lugar"] == "Salida"]
    eboes = {}
    for e in inf.eboes(inf.pares):
        pares = inf.pares[inf.pares["eboe"] == e]
        emulsion = inf.emulsion[inf.emulsion["eboe"] == e]["aceite_emulsion"]
        programas = pares["programa"].map(lambda p: valor_de_programa(p, inf.tipo_programa))
        eboes[f"eBOE {e}"] = {
            "aceite_entrada_kg_mt": {**_media_mediana(entrada.loc[entrada["eboe"] == e, "aceite_fruta"]),
                                     "media_ponderada": redondo(por_eboe[e]["aceite_entrada"], 3)},
            "aceite_salida_kg_mt": {**_media_mediana(salida.loc[salida["eboe"] == e, "aceite_fruta"]),
                                    "media_ponderada": redondo(por_eboe[e]["aceite_salida"], 3)},
            "eficiencia_eboe_pct": {"media_ponderada": redondo(por_eboe[e]["eficiencia"], 2),
                                    **_media_mediana(pares["eficiencia_pct"])},
            "mtph_media": redondo(pares["tph"].mean(), 2),
            "programa_medio": redondo(programas.mean(), 2),
            "aceite_emulsion_pct": {**_media_mediana(emulsion, 3),
                                    "pct_muestras_sobre_1": redondo(porcentaje_sobre(emulsion, 1.0), 1)},
            "retorno_fase_pesada_lh_media": redondo(pares["caudal_fase_pesada"].mean() * 1000, 0)
            if pares["caudal_fase_pesada"].notna().any() else None}
    resumen["por_eboe"] = eboes

    # Comparación con la temporada anterior (mismos cálculos, ponderados por t)
    anterior = inf.t - 1
    if anterior in ctx.temporadas:
        previo = {e["eboe"]: e for e in resumen_proceso(ctx.de(ctx.pares, anterior), ctx.toneladas,
                                                         ctx.produccion[anterior])["eboes"]}
        comparacion = {}
        for e in sorted(set(previo) | set(por_eboe)):
            fila = {}
            for clave, nombre, dec in (("aceite_entrada", "aceite_entrada_kg_mt", 3),
                                       ("aceite_salida", "aceite_salida_kg_mt", 3), ("eficiencia", "eficiencia_pct", 2)):
                a, b = previo.get(e, {}).get(clave), por_eboe.get(e, {}).get(clave)
                fila[nombre] = {str(anterior): redondo(a, dec), str(inf.t): redondo(b, dec),
                                "diferencia": redondo(b - a, dec) if a is not None and b is not None else None}
            comparacion[f"eBOE {e}"] = fila
        resumen["comparacion_temporada_anterior"] = {"nota": "Medias ponderadas por t (como Análisis › Proceso).",
                                                     **comparacion}

    # Caudal de fase pesada requerido para el licor a 0,9 %
    requerido = {"supuestos": {**REQUERIDO, "nota": "removido = aceite en fruta de entrada (media ponderada) × "
                               "eficiencia; MTPH media de cada eBOE; core.fase_pesada.caudal_fp_balance"}}
    for e in inf.eboes(inf.pares):
        mtph, entrada_e = inf.pares.loc[inf.pares["eboe"] == e, "tph"].mean(), por_eboe[e]["aceite_entrada"]
        if pd.isna(mtph) or entrada_e is None:
            continue
        removido = entrada_e * REQUERIDO["eficiencia_pct"] / 100
        caudal = caudal_fp_balance(mtph, removido, REQUERIDO["omega_licor_pct"], REQUERIDO["omega_fp_pct"],
                                   REQUERIDO["caudal_aspersores_lh"]) * 1000
        requerido[f"eBOE {e}"] = {"mtph_media": redondo(mtph, 2), "aceite_entrada_kg_mt": redondo(entrada_e, 3),
                                  "aceite_removido_kg_mt": redondo(removido, 3), "caudal_requerido_lh": redondo(caudal, 0),
                                  "caudal_real_medio_lh": eboes[f"eBOE {e}"]["retorno_fase_pesada_lh_media"]}
    resumen["fase_pesada_requerida_licor_0_9"] = requerido

    resumen["centrifugas_mensual"] = centrifugas_mensual(inf)
    resumen["flowsheet"] = flowsheet(inf, tot)
    try:
        datos = cip(inf)
        resumen["cip"] = {"dia": datos["por_dia"].to_dict("records"),
                          **{f"ventana_{n}_turnos": v.to_dict("records") for n, v in datos["ventanas"].items()}}
    except ValueError as error:
        resumen["cip"] = f"no calculado: {error}"
    return resumen


def centrifugas_mensual(inf: Informe) -> list[dict]:
    """Por mes: medias de las primarias (todas juntas), de la pulidora y el pH de la emulsión del BOE (el laboratorio
    de centrífugas no mide pH)."""
    valores = inf.valores
    if valores.empty:
        return []
    valores = valores.assign(mes=pd.to_datetime(valores["fecha_hora"]).dt.to_period("M"))
    emulsion = inf.emulsion.assign(mes=pd.to_datetime(inf.emulsion["fecha_produccion"]).dt.to_period("M"))
    columnas = [("alimentacion_lh", "caudal_emulsion", PRIMARIA, 0), ("fase_pesada_aceite_pct", "aceite_pesada", PRIMARIA, 3),
                ("cp_pesada_bar", "cp_pesada", PRIMARIA, 2), ("emulsion_aceite_pct", "aceite_emulsion", PRIMARIA, 3),
                ("fase_liviana_aceite_pct", "aceite_liviana", PRIMARIA, 2), ("cp_liviana_bar", "cp_liviana", PRIMARIA, 2),
                ("descarga_primaria_aceite_pct", "aceite_descarga", PRIMARIA, 3),
                ("descarga_primaria_tiempo_s", "t_descarga", PRIMARIA, 1),
                ("descarga_pulidora_aceite_pct", "aceite_descarga", PULIDORA, 3),
                ("descarga_pulidora_tiempo_s", "t_descarga", PULIDORA, 1),
                ("eficiencia_primaria_pct", "eficiencia", PRIMARIA, 2)]
    filas = []
    for mes, sub in valores.groupby("mes", sort=True):
        fila = {"mes": f"{MESES_EN[mes.month - 1]} {mes.year}",
                "primarias": sorted(sub.loc[sub["tipo"] == PRIMARIA, "equipo"].unique().tolist())}
        for clave, variable, tipo, dec in columnas:
            serie = _cen(sub, variable, tipo=tipo)
            fila[clave] = redondo(serie.mean(), dec) if len(serie) else None
            fila[f"{clave}_n"] = int(len(serie))
        ph = emulsion.loc[emulsion["mes"] == mes, "ph"].dropna()
        fila["ph_emulsion_boe"] = redondo(ph.mean(), 2) if len(ph) else None
        fila["ph_emulsion_boe_n"] = int(len(ph))
        filas.append(fila)
    return filas


def flowsheet(inf: Informe, tot: dict) -> dict:
    """Valores de la temporada para el diagrama (medianas por muestra o par; los de planta, totales)."""
    valores = inf.valores
    bloque = {"nota": "Medianas de la temporada por muestra (eficiencia eBOE: por par); planta: totales."}
    for e in inf.eboes(inf.pares):
        pares = inf.pares[inf.pares["eboe"] == e]
        emulsion = inf.emulsion[inf.emulsion["eboe"] == e]
        programa = _mediana(pares["programa"].map(lambda p: valor_de_programa(p, inf.tipo_programa)), 1)
        bloque[f"BOE {e}"] = {
            "mtph": _mediana(pares["tph"], 1),
            "programa": etiqueta_de_programa(programa, inf.tipo_programa) if programa is not None else None,
            "aceite_entrada_kg_mt": _mediana(pares["aceite_fruta"]),
            "aceite_salida_kg_mt": _mediana(pares["aceite_salida"]),
            "eficiencia_pct": _mediana(pares["eficiencia_pct"], 1),
            "aceite_emulsion_pct": _mediana(emulsion["aceite_emulsion"], 3),
            "ph_emulsion": _mediana(emulsion["ph"], 2),
            "caudal_fase_pesada_lh": redondo(pares["caudal_fase_pesada"].median() * 1000, 0)
            if pares["caudal_fase_pesada"].notna().any() else None}
    if not valores.empty:
        bloque["tanque_emulsion"] = {"aceite_pct": _mediana(_cen(valores, "aceite_emulsion", tipo=PRIMARIA), 3)}
        primaria = "GEA 750" if (valores["equipo"] == "GEA 750").any() else None
        if primaria:
            bloque[primaria] = {clave: _mediana(_cen(valores, variable, equipo=primaria), dec) for clave, variable, dec in (
                ("alimentacion_lh", "caudal_emulsion", 0), ("fase_liviana_aceite_pct", "aceite_liviana", 2),
                ("fase_pesada_aceite_pct", "aceite_pesada", 3), ("descarga_aceite_pct", "aceite_descarga", 3),
                ("descarga_tiempo_s", "t_descarga", 1), ("cp_liviana_bar", "cp_liviana", 2),
                ("cp_pesada_bar", "cp_pesada", 2), ("eficiencia_pct", "eficiencia", 2))}
        pulidora = valores[valores["tipo"] == PULIDORA]
        if not pulidora.empty:
            bloque["pulidora"] = {"descarga_aceite_pct": _mediana(_cen(pulidora, "aceite_descarga"), 3),
                                  "descarga_tiempo_s": _mediana(_cen(pulidora, "t_descarga"), 1)}
    bloque["planta"] = {"fruta_t": redondo(tot["fruta_t"], 1), "aceite_kg": redondo(tot["aceite_envasado_kg"], 1),
                        "rendimiento_kg_mt": redondo(tot["rendimiento"], 3),
                        "eficiencia_proceso_pct": redondo(tot["eficiencia_proceso"], 2)}
    unidades = {v: u for v, (_, u) in VARIABLES_CEN.items()}
    bloque["unidades_centrifugas"] = {"t_descarga": unidades.get("t_descarga"), "cp": unidades.get("cp_pesada")}
    return bloque


# ---------------------------------------------------------------- salida

def _guardar(figura: Figura, carpeta: Path, png: bool) -> None:
    nombre = f"{figura.codigo}_{nombre_de_archivo(figura.titulo)}"
    if png:
        destino = carpeta / f"{nombre}.png"
        figura.figura.write_image(destino, width=figura.figura.layout.width or ANCHO,
                                  height=figura.figura.layout.height or ALTO, scale=ESCALA)
    else:
        destino = carpeta / f"{nombre}.plotly.json"
        destino.write_text(figura.figura.to_json(), encoding="utf-8")
    figura.archivos.append(destino.name)
    tablas = figura.tabla if isinstance(figura.tabla, dict) else {figura.titulo: figura.tabla}
    tablas = {k: v for k, v in tablas.items() if v is not None and not v.empty}
    if tablas:
        destino = carpeta / f"{nombre}.xlsx"
        destino.write_bytes(excel_de_tablas(tablas))
        figura.archivos.append(destino.name)


def indice_md(inf: Informe, figuras: list[Figura]) -> str:
    lineas = [f"# Informe {inf.ctx.planta.nombre} · temporada {inf.t}", "",
              f"Generado el {date.today():%d/%m/%Y} con `scripts/exportar_informe.py`"
              + (" (con nombres en 05 y 06)." if inf.ctx.con_nombres else " (anonimizado)."), "",
              f"Período: {inf.periodo}, sin la fruta de verano.", "",
              "| N.º | Title | Filter | N | Reading | Files |", "|---|---|---|---|---|---|"]
    celda = lambda x: str(x).replace("|", "/").replace("\n", " ")  # noqa: E731
    for f in figuras:
        if f.motivo is None:
            lineas.append("| " + " | ".join(celda(x) for x in (f.codigo, f.titulo, f.filtro, f.n, f.frase,
                                                               ", ".join(f.archivos))) + " |")
    no_hechas = [f for f in figuras if f.motivo is not None]
    if no_hechas:
        lineas += ["", "## No generadas", "", "| N.º | Título | Motivo |", "|---|---|---|"]
        lineas += [f"| {f.codigo} | {celda(f.titulo)} | {celda(f.motivo)} |" for f in no_hechas]
    return "\n".join(lineas) + "\n"


def exportar(sesion, planta: Planta, temporada: int, carpeta: Path, con_nombres: bool = False, png: bool = True,
             avisar=print) -> list[Figura]:
    carpeta.mkdir(parents=True, exist_ok=True)
    ctx = Contexto(sesion, planta, con_nombres, (date(temporada, 1, 1), date(temporada, 1, 1)))
    inf = Informe(ctx, temporada)
    if png:
        import kaleido
        kaleido.start_sync_server(silence_warnings=True)
    figuras = []
    for funcion in FIGURAS:
        codigo = funcion.__name__.removeprefix("fig_")
        try:
            nuevas = funcion(inf)
        except Exception as error:                      # una figura que falla no corta las demás
            motivo = f"{type(error).__name__}: {error}"
            avisar(f"  {codigo}: no generada ({motivo})")
            if not isinstance(error, (ValueError, KeyError)):
                avisar(traceback.format_exc(limit=3))
            figuras.append(Figura(codigo, (funcion.__doc__ or codigo).strip(), motivo=motivo))
            continue
        for figura in nuevas:
            _guardar(figura, carpeta, png)
            avisar(f"  {figura.codigo}: {figura.titulo}")
            figuras.append(figura)
    (carpeta / "indice.md").write_text(indice_md(inf, figuras), encoding="utf-8")
    (carpeta / "resumen_informe.json").write_text(
        json.dumps(resumen_informe(inf), ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    return figuras


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Exporta las figuras de un informe de temporada en inglés.")
    parser.add_argument("--planta", default="San Miguel Natural Ingredients")
    parser.add_argument("--temporada", type=int, help="por defecto, la última con datos")
    parser.add_argument("--con-nombres", action="store_true", help="nombres de operadores en 05 y 06 (si no, anonimizados)")
    parser.add_argument("--sin-png", action="store_true", help="sin kaleido: guarda cada figura como .plotly.json")
    parser.add_argument("--salida", help="carpeta de salida (por defecto data/capturas/informe_<planta>_<temporada>)")
    args = parser.parse_args()
    with crear_sesion(crear_motor()) as sesion:
        planta = sesion.scalars(select(Planta).where(Planta.nombre == args.planta)).one_or_none()
        if planta is None:
            sys.exit(f'No existe la planta "{args.planta}".')
        temporada = args.temporada or max(temporadas_con_datos(sesion, planta))
        sigla = nombre_de_archivo(args.planta).lower()
        carpeta = Path(args.salida) if args.salida else RAIZ / "data" / "capturas" / f"informe_{sigla}_{temporada}"
        print(f"Exportando a {carpeta}")
        figuras = exportar(sesion, planta, temporada, carpeta, args.con_nombres, not args.sin_png)
    hechas = sum(f.motivo is None for f in figuras)
    print(f"Listo: {hechas} figuras generadas, {len(figuras) - hechas} no generadas. Ver {carpeta / 'indice.md'}")


if __name__ == "__main__":
    main()
