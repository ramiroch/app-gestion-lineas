"""Importa la planilla de SMNI (San Miguel Natural Ingredients, limón): "Oil Extraction Control - Production 1".

Detalle en docs/mapeo_smni.md. Hojas de laboratorio (HOJAS_LABORATORIO): BOE (2025, encabezado en la fila 4) y
BOE 2026 (fila 1).
- Pares de filas por eBOE y hora: Entry (eBOE, programa, MTPH, emulsión, pH, caudal de fase pesada, limones en 10 kg
  y aceite) y Exit (aceite y limones). Cada Entry carga el análisis de fruta entrada, el de emulsión y la lectura de
  operación del eBOE; cada Exit, el de fruta salida.
- El aceite viene calculado (kg/MT en fruta, % en emulsión): se guarda en AnalisisScott.valor_reportado, sin crudos
  ("valor reportado"). La eficiencia la calcula la app.
- "Operator" = operador del eBOE → LecturaOperacion.operador. El analista no se registra (queda vacío).
- Caudal de fase pesada: L/h en la planilla → m³/h (÷ 1000). Limones en 10 kg → peso_fruta_kg = 10 y n_frutos.
- Fecha real (resolver_momentos): la fecha de la fila si da un paso normal desde el registro anterior (se muestrea
  cada 1–2 h); una celda sin fecha válida (solo hora, texto ilegible, año de otra temporada, 1900…) o corrida un día
  toma la del registro anterior, con la regla de LEDESMA (si la hora retrocede y la fecha no avanzó, +1 día), y se
  marca; una medianoche o una tarde escrita en formato de 12 horas se corrige si es la única que encaja (marcada).
- Fruta de verano (ene–feb de la hoja 2026): proceso "verano 2026" fuera de las comparaciones (en_comparaciones = no).
- Fuera de rango (LIMITES_REVISAR): se marca en revisar, no se borra. La entrada fuera de 3–10 kg/MT además queda
  fuera de los cálculos (core.analisis.FUERA_DE_LOS_CALCULOS).
- Pares copiados (misma fecha, hora, eBOE y valores que uno anterior, por ejemplo un día pegado dos veces): se
  rechazan antes de armar las fechas (quitar_copias).
- Filas vacías de la plantilla (sin aceite ni emulsión): se saltean.
- Se puede correr muchas veces: lo que ya existe (por su clave) se actualiza; con solo_nuevos no se toca (las
  diferencias van al reporte). Un dato corregido en la app no se pisa.

Uso (desde la carpeta del proyecto):
    python -m core.importar_smni --simular          # arma el reporte sin guardar
    python -m core.importar_smni                    # carga (o actualiza)
"""

import argparse
import re
from datetime import date, datetime, time, timedelta
from pathlib import Path

from openpyxl import load_workbook
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from core.analisis import FUERA_DE_LOS_CALCULOS
from core.analisis_centrifugas import REVISAR_PRIMARIA_NO_IDENTIFICADA
from core.crear_base import crear_tablas
from core.db import crear_motor, crear_sesion
from core.cambios import claves_protegidas
from core.importar_ledesma import TABLA_CAMBIO, Reporte, _Cargador, normalizar_texto
from core.models import (AnalisisScott, LecturaOperacion, MuestraCentrifuga, ParadaPlanta, Planta, RegistroProduccion,
                         texto_origen)

CARPETA_DATOS = Path(__file__).resolve().parent.parent / "data"
RUTA_EXCEL = CARPETA_DATOS / "historico" / "Oil Extraction Control - Production 1 (actualizado).xlsx"
RUTA_REPORTE = CARPETA_DATOS / "reporte_importacion_smni.csv"
PLANTA = "San Miguel Natural Ingredients"
CARGADO_POR = "importar_smni"
FRUTA = "Limón"
HOJAS_LABORATORIO = {"BOE": 2025, "BOE 2026": 2026}       # hoja → temporada
HOJAS_CENTRIFUGAS = {"Oil Centrifuge": 2025, "Oil Centrifuge 2026": 2026}
RUTA_REFERENCIAS = CARPETA_DATOS / "referencias_centrifugas_smni.csv"
RUTA_REFERENCIAS_YIELDS = CARPETA_DATOS / "referencias_yields_smni.csv"
TURNOS_YIELDS = {"Morning": "M", "Night": "N"}          # "No Production" se cuenta y no se carga
SIN_PRODUCCION = "No Production"
# Columna CIP de la hoja DT → motivo de la parada (models.MOTIVOS_PARADA).
MOTIVOS_DT = {"YES": "CIP general", "CENTRIFUGE": "limpieza de centrífugas", "END SEASON": "fin de temporada",
              "NO": "sin CIP"}
# Filas de un muestreo de centrífuga (columna Stream) → fase; a la derecha, el bloque de la pulidora.
FASES_PRIMARIA = {"Emulsion": "emulsion", "Light phase": "fase_liviana", "Heavy phase": "fase_pesada",
                  "Discharge": "descarga"}
FASES_PULIDORA = {"Feed": "emulsion", "Oil": "fase_liviana", "Heavy phase": "fase_pesada", "Discharge": "descarga"}
# Texto de "Primary centrifuge" → código del equipo (en minúsculas y sin espacios); "449" es un error de tipeo.
PRIMARIAS = {"gea750": "SMN-CEN-01", "alfalaval450": "SMN-CEN-02", "alfalaval449": "SMN-CEN-02"}
PULIDORA = "SMN-PUL-01"
PRIMARIA_PRINCIPAL = "SMN-CEN-01"      # la GEA 750: lleva los muestreos de primaria no identificada (para los totales)
# Encabezado de las hojas de centrífugas → nombre interno (primaria, a la izquierda del segundo "Stream").
COLUMNAS_CENTRIFUGA = {"date": "fecha", "time": "hora", "operator": "operador", "stream": "fase",
                       "primary centrifuge": "equipo", "inlet flow [l/h]": "caudal", "oil content [%]": "aceite",
                       "discharge time [min]": "t_min", "solids": "solidos", "back pressure": "cp",
                       "centrifuge effciency": "eficiencia", "observations": "observaciones"}
COLUMNAS_PULIDORA = {"stream": "fase", "oil content [%]": "aceite", "discharge time [min]": "t_min",
                     "observations": "observaciones"}
VERANO = {"temporada": 2026, "meses": (1, 2), "etiqueta": "verano 2026", "numero": 0}
PESO_MUESTRA_LIMONES_KG = 10                              # "Lemons in 10kg": frutos en una muestra de 10 kg
LIMITES_REVISAR = {"entrada": (3, 10), "salida": (0.1, 2.5), "limones": (40, 100)}   # fuera: se marca
CAUDAL_FP_MINIMO_LH = 1000                                # caudal de fase pesada menor: se marca
PASO_MAXIMO = timedelta(hours=6)                          # entre dos registros seguidos (se muestrea cada 1–2 h)
LARGO_REVISAR = 200                                       # largo de AnalisisScott.revisar
# Encabezado de la planilla (en minúsculas, sin espacios de más) → nombre interno. Si un nombre se repite (la tabla
# del miniBOE de la derecha), vale el de más a la izquierda.
COLUMNAS_LABORATORIO = {
    "date": "fecha", "time": "hora", "operator": "operador", "eboe": "eboe", "program": "programa", "mpth": "tph",
    "mtph": "tph", "emulsion": "emulsion", "ph": "ph", "heavy phase flow [l/h]": "caudal_lh", "sample": "muestra",
    "lemons in 10kg": "limones", "oil content [%]": "aceite", "observations": "observaciones",
}
FORMATOS_FECHA_TEXTO = ("%d-%b-%y", "%d-%B-%y", "%d-%b-%Y", "%d-%B-%Y", "%d/%m/%Y", "%Y-%m-%d")


class ErrorFila(Exception):
    """Problema en una fila. El mensaje es el motivo que va al reporte."""


# ---------------------------------------------------------------- lectura (funciones puras)

def numero(valor) -> float | None:
    """Número de una celda: 5.4, "6.51", "6,51", "0,5%" → float; vacío, " " o "-" → None. ErrorFila si es otro texto."""
    if valor is None or isinstance(valor, bool):
        return None
    if isinstance(valor, (int, float)):
        return float(valor)
    texto = str(valor).strip().removesuffix("%").strip()
    if texto in ("", "-"):
        return None
    try:
        return float(texto.replace(",", "."))
    except ValueError:
        raise ErrorFila(f'"{texto}" no es un número.') from None


def leer_hora(valor) -> time | None:
    """Hora de una celda: hora de Excel; fecha y hora con el año 1900 (Excel tomó "4:00" como 4 días y 4 h: vale la
    hora); fracción de día; texto "11:00", "11;00", "6.00", "00-00", "01:OO" (letra O), "19:-00". None si está vacía o
    no es una hora."""
    if isinstance(valor, datetime):
        return valor.time()
    if isinstance(valor, time):
        return valor
    if isinstance(valor, (int, float)) and not isinstance(valor, bool) and 0 <= valor < 1:
        minutos = round(valor * 24 * 60)
        return time(minutos // 60 % 24, minutos % 60)
    texto = str(valor or "").strip().upper().replace("O", "0")
    coincide = re.fullmatch(r"(\d{1,2})\s*[^\d]{1,3}\s*(\d{2})(?:[.:]\d{2})?", texto)
    if coincide and int(coincide.group(1)) < 24 and int(coincide.group(2)) < 60:
        return time(int(coincide.group(1)), int(coincide.group(2)))
    return None


def leer_fecha(valor, temporada: int) -> tuple[date | None, str | None]:
    """(fecha, nota) de una celda de fecha de la hoja de la temporada.

    Fecha de Excel del año de la temporada → (fecha, None). Texto que se puede leer ("29-Apr-25", "26-April-25",
    "24-Aug-26") y es de la temporada → (fecha, "fecha escrita como texto"). Cualquier otra cosa (vacía, solo hora,
    "0-Jan-00", año 1900 u otra temporada) → (None, motivo): se usa la del registro anterior.
    """
    if isinstance(valor, datetime):
        if valor.year == temporada:
            return valor.date(), None
        return None, f"fecha {valor:%d/%m/%Y} fuera de la temporada {temporada}"
    if isinstance(valor, date):
        return (valor, None) if valor.year == temporada else (None, f"fecha {valor:%d/%m/%Y} fuera de la temporada")
    if isinstance(valor, time) or valor is None:
        return None, "celda de fecha vacía o con solo la hora"
    texto = str(valor).strip()
    for formato in FORMATOS_FECHA_TEXTO:
        try:
            leida = datetime.strptime(texto, formato).date()
        except ValueError:
            continue
        if leida.year == temporada:
            return leida, "fecha escrita como texto"
        return None, f'fecha "{texto}" fuera de la temporada {temporada}'
    return None, f'fecha "{texto}" no válida'


def _momento_siguiente(anterior: datetime, hora: time) -> datetime:
    """La primera vez que se da esa hora desde el registro anterior: el mismo día, o el siguiente si la hora retrocede
    (regla de la medianoche)."""
    dia = anterior.date() + timedelta(days=1 if hora < anterior.time() else 0)
    return datetime.combine(dia, hora)


def resolver_momentos(filas: list[dict], temporada: int, paso_maximo: timedelta = PASO_MAXIMO) -> list[dict]:
    """Agrega a cada fila (en el orden de la planilla) fecha_hora y nota_fecha, o error si no se puede armar.

    Cada fila trae "fecha" y "hora" crudas (leer_fecha, leer_hora). Se muestrea cada 1–2 h: un paso de 0 a
    paso_maximo desde el registro anterior es normal. Criterio de mínimas correcciones: se confía en la fecha escrita y
    se corrige solo la fila que no encaja.
    - Sin fecha válida: la del registro anterior, con la regla de LEDESMA (si la hora retrocede, el día siguiente).
    - Paso normal: se usa la escrita.
    - Salto hacia adelante mayor que paso_maximo: si la ronda siguiente (la próxima con otra fecha y hora escritas)
      vuelve a un momento entre el registro anterior y esta fila, esta fila es un pico aislado y se corrige (abajo);
      si no, es una parada de planta y se respeta.
    - Hacia atrás: regla de la medianoche (misma fecha, hora menor → día siguiente); si no alcanza, se corrige.
    Corregir: la fecha del registro anterior con la regla de la medianoche si da un paso normal; si no, la hora en
    formato de 12 horas (12:00 → 00:00, 1:00 → 13:00) si da un paso normal; si no, se rechaza (fuera de secuencia).
    Sin hora, o sin fecha y sin registro anterior: error (la fila se rechaza). Toda corrección va en nota_fecha.
    """
    leidas = []
    for fila in filas:
        hora = leer_hora(fila["hora"])
        fecha, nota = leer_fecha(fila["fecha"], temporada)
        escrita = datetime.combine(fecha, hora) if fecha is not None and hora is not None else None
        leidas.append((hora, fecha, nota, escrita))
    anterior = None
    normal = lambda momento: timedelta(0) <= momento - anterior <= paso_maximo      # noqa: E731
    for i, (fila, (hora, fecha, nota, escrita)) in enumerate(zip(filas, leidas)):
        fila["nota_fecha"], fila["error"], fila["fecha_hora"] = None, None, None
        if hora is None:
            fila["error"] = f'hora "{fila["hora"]}" no válida'
            continue
        if anterior is None:
            if escrita is None:
                fila["error"] = f"{nota} y no hay un registro anterior del que tomar la fecha"
                continue
            momento, corregir = escrita, False
        elif escrita is None:
            momento = _momento_siguiente(anterior, hora)
            nota = f"{nota}: se toma la del registro anterior" + (
                " (+1 día: pasó la medianoche)" if momento.date() != anterior.date() else "")
            corregir = False
        elif normal(escrita):
            momento, corregir = escrita, False
        elif escrita > anterior:
            siguiente = next((l[3] for l in leidas[i + 1:] if l[3] is not None and l[3] != escrita), None)
            corregir = siguiente is not None and anterior <= siguiente < escrita   # pico aislado; si no, parada
            momento = escrita
        else:
            medianoche = escrita + timedelta(days=1)
            if fecha == anterior.date() and hora < anterior.time() and normal(medianoche):
                momento, corregir = medianoche, False
            else:
                corregir = True
        if corregir:
            siguiente = _momento_siguiente(anterior, hora)
            doce = _momento_siguiente(anterior, time((hora.hour + 12) % 24, hora.minute))
            if normal(siguiente):
                momento = siguiente
                nota = f"fecha {fecha:%d/%m/%Y} fuera de secuencia: se toma la del registro anterior"
            elif normal(doce):
                momento = doce
                nota = (f"hora {hora:%H:%M} del {fecha:%d/%m/%Y} fuera de secuencia: se toma como {doce:%H:%M} del "
                        f"{doce:%d/%m/%Y} (formato de 12 horas)")
            else:
                fila["error"] = (f"fecha y hora fuera de secuencia ({escrita:%d/%m/%Y %H:%M} después de "
                                 f"{anterior:%d/%m/%Y %H:%M})")
                continue
        fila["fecha_hora"], fila["nota_fecha"] = momento, nota
        anterior = momento
    return filas


def leer_hoja_laboratorio(hoja) -> list[tuple[int, dict]]:
    """[(número de fila del Excel, {nombre interno: valor})] de las filas debajo del encabezado (la fila que tiene
    "Date" y "Sample"). Error claro si no lo encuentra."""
    filas = hoja.iter_rows(values_only=True)
    for numero_fila, fila in enumerate(filas, start=1):
        textos = [str(c).strip().lower() if c is not None else "" for c in fila]
        if "date" in textos and "sample" in textos:
            break
    else:
        raise ValueError(f'La hoja "{hoja.title}" no tiene el encabezado (Date … Sample).')
    posiciones = {}
    for i, texto in enumerate(textos):
        nombre = COLUMNAS_LABORATORIO.get(" ".join(texto.split()))
        if nombre and nombre not in posiciones:
            posiciones[nombre] = i
    resultado = []
    for desplazamiento, fila in enumerate(filas, start=1):
        datos = {nombre: (fila[i] if i < len(fila) else None) for nombre, i in posiciones.items()}
        if isinstance(datos.get("muestra"), str):
            datos["muestra"] = datos["muestra"].strip().lower()
        resultado.append((numero_fila + desplazamiento, datos))
    return resultado


def armar_pares(filas: list[tuple[int, dict]], reporte: Reporte, hoja: str) -> list[dict]:
    """Junta cada fila Entry con la Exit que la sigue: [{fila, entrada, salida (o None), fila_salida}]. Las filas
    vacías de la plantilla (sin aceite ni emulsión en el par) se saltean; una Exit suelta va al reporte."""
    pares, i = [], 0
    while i < len(filas):
        numero_fila, datos = filas[i]
        if datos.get("muestra") == "entry":
            siguiente = filas[i + 1] if i + 1 < len(filas) else (None, {})
            salida = siguiente[1] if siguiente[1].get("muestra") == "exit" else None
            i += 2 if salida is not None else 1
            if all(_vacio(v) for v in (datos.get("aceite"), datos.get("emulsion"), (salida or {}).get("aceite"))):
                continue
            pares.append({"fila": numero_fila, "entrada": datos, "salida": salida,
                          "fila_salida": siguiente[0] if salida is not None else None})
            continue
        if datos.get("muestra") == "exit" and not _vacio(datos.get("aceite")):
            reporte.agregar(hoja, numero_fila, "rechazada", "Fila Exit sin la Entry de arriba: no se carga.")
        i += 1
    return pares


def quitar_copias(pares: list[dict], reporte: Reporte, hoja: str) -> list[dict]:
    """Saca los pares copiados: misma fecha y hora escritas, mismo eBOE y los mismos valores (aceite de entrada y de
    salida, emulsión) que un par anterior de la hoja (por ejemplo, un día pegado dos veces). Van al reporte como
    rechazados, antes de armar las fechas (si quedaran, correrían un día todo lo que sigue)."""
    vistos, resultado = {}, []
    for par in pares:
        e, s = par["entrada"], par["salida"] or {}
        clave = tuple(str(v) for v in (e.get("fecha"), e.get("hora"), e.get("eboe"), e.get("aceite"), s.get("aceite"),
                                       e.get("emulsion")))
        if clave in vistos:
            reporte.agregar(hoja, par["fila"], "rechazada", f"Fila copiada: igual a la fila {vistos[clave]} (misma fecha, "
                                                            "hora, eBOE y valores).")
            continue
        vistos[clave] = par["fila"]
        resultado.append(par)
    return resultado


def _vacio(valor) -> bool:
    return valor is None or (isinstance(valor, str) and not valor.strip())


def texto_programa(valor) -> str | None:
    """Programa numérico de limón como texto con coma decimal: 10 → "10", 11.5 → "11,5". Nunca se convierte a N."""
    valor = numero(valor)
    if valor is None:
        return None
    return f"{valor:g}".replace(".", ",")


def unir_motivos(*motivos) -> str | None:
    """Motivos para revisar separados por "; ", sin repetir, hasta LARGO_REVISAR caracteres."""
    texto = "; ".join(dict.fromkeys(m for m in motivos if m))
    return (texto[:LARGO_REVISAR - 1] + "…" if len(texto) > LARGO_REVISAR else texto) or None


def fuera_de(valor: float | None, limites: tuple[float, float], que: str, unidad: str = "") -> str | None:
    """Motivo "entrada 12,3 kg/MT fuera de 3–10" o None si está dentro (o vacío)."""
    if valor is None or limites[0] <= valor <= limites[1]:
        return None
    return (f"{que} {valor:g}{' ' + unidad if unidad else ''} fuera de {limites[0]:g}–{limites[1]:g}"
            .replace(".", ","))


# ---------------------------------------------------------------- carga

def _puntos(planta: Planta) -> dict:
    """{número de eBOE: {"equipo", "entrada", "salida", "emulsion"}} de los eBOE (tipo "BOE") de la planta."""
    mapa = {}
    for linea in planta.lineas:
        for equipo in linea.equipos:
            if equipo.tipo == "BOE":
                puntos = {p.tipo: p for p in equipo.puntos_muestreo}
                mapa[equipo.numero] = {"equipo": equipo, "entrada": puntos.get("fruta entrada"),
                                       "salida": puntos.get("fruta salida"), "emulsion": puntos.get("emulsión")}
    return mapa


def _proceso(cargador: _Cargador, temporada: int, momento: datetime):
    """Proceso 1 de la temporada, o el de la fruta de verano (fuera de las comparaciones)."""
    if temporada == VERANO["temporada"] and momento.month in VERANO["meses"]:
        proceso = cargador.proceso(temporada, VERANO["numero"])
        proceso.etiqueta, proceso.en_comparaciones = VERANO["etiqueta"], False
        return proceso
    proceso = cargador.proceso(temporada, 1)
    if proceso.en_comparaciones is None:
        proceso.en_comparaciones = True
    return proceso


def _guardar(cargador: _Cargador, reporte: Reporte, hoja: str, fila: int, tabla: str, existentes: dict, clave,
             modelo, campos: dict, que: str, vistas: dict) -> None:
    """Guarda un registro (cargador.guardar); repetido en la misma planilla, corregido en la app o rechazado por el
    modelo, va al reporte."""
    if (tabla, clave) in vistas:                  # la clave de un análisis y la de una lectura pueden coincidir
        reporte.agregar(hoja, fila, "rechazada", f"{que} repetido: ya hay uno del mismo eBOE a la misma hora "
                                                 f"(fila {vistas[(tabla, clave)]}).")
        return
    vistas[(tabla, clave)] = fila
    if (TABLA_CAMBIO.get(tabla), clave) in cargador.protegidas:
        reporte.agregar(hoja, fila, "corregido en la app", f"No se toca el {que}: tiene historial de cambios en la app.")
        return
    try:
        cargador.guardar(tabla, existentes, clave, modelo, campos)
    except ValueError as error:
        reporte.agregar(hoja, fila, "rechazada", f"No se carga el {que}: {error}")


def _cargar_par(par: dict, hoja: str, archivo: str, temporada: int, puntos: dict, cargador: _Cargador,
                reporte: Reporte, vistas: dict) -> None:
    entrada, salida = par["entrada"], par["salida"] or {}
    numero_eboe = numero(entrada.get("eboe"))
    if numero_eboe is None or int(numero_eboe) not in puntos:
        raise ErrorFila(f'eBOE "{entrada.get("eboe")}" no existe en los datos maestros de la planta.')
    eboe = puntos[int(numero_eboe)]
    momento = par["fecha_hora"]
    proceso = _proceso(cargador, temporada, momento)
    notas = []

    def leido(datos, clave):
        try:
            return numero(datos.get(clave))
        except ErrorFila as error:
            notas.append(f"{clave}: {error} → vacío.")
            return None

    aceite_entrada, aceite_salida = leido(entrada, "aceite"), leido(salida, "aceite")
    emulsion, ph, caudal_lh = leido(entrada, "emulsion"), leido(entrada, "ph"), leido(entrada, "caudal_lh")
    for nombre, valor in (("aceite de entrada", aceite_entrada), ("aceite de salida", aceite_salida)):
        if valor == 0:
            notas.append(f"{nombre} 0 → vacío (no medido).")
    aceite_entrada, aceite_salida = aceite_entrada or None, aceite_salida or None
    marca_fecha = f"fecha: {par['nota_fecha']}" if par["nota_fecha"] else None
    comunes = {"fecha_hora": momento, "proceso_id": proceso.id, "analista": None, "fruta": FRUTA,
               "cargado_por": CARGADO_POR}

    def calibre(datos, que):
        """(peso_fruta_kg, n_frutos, motivo) de los limones en 10 kg."""
        limones = leido(datos, "limones")
        motivo = fuera_de(limones, LIMITES_REVISAR["limones"], f"limones en 10 kg ({que})")
        if limones is None or limones <= 0 or limones != round(limones):
            return None, None, motivo
        return PESO_MUESTRA_LIMONES_KG, int(limones), motivo

    fruta = (("entrada", eboe["entrada"], entrada, aceite_entrada, par["fila"]),
             ("salida", eboe["salida"], salida, aceite_salida, par["fila_salida"]))
    for lugar, punto, datos, aceite, fila in fruta:
        if aceite is None:
            continue
        peso, frutos, motivo_calibre = calibre(datos, lugar)
        fuera = fuera_de(aceite, LIMITES_REVISAR[lugar], lugar, "kg/MT")
        if fuera and lugar == "entrada":              # la entrada fuera de 3–10 no entra en los cálculos
            fuera = f"{fuera} ({FUERA_DE_LOS_CALCULOS})"
        motivos = [marca_fecha, fuera, motivo_calibre]
        if lugar == "entrada" and caudal_lh is not None and caudal_lh < CAUDAL_FP_MINIMO_LH:
            motivos.append(f"caudal de fase pesada {caudal_lh:g} L/h (< {CAUDAL_FP_MINIMO_LH})")
        campos = comunes | {"punto_muestreo_id": punto.id, "valor_reportado": aceite, "peso_fruta_kg": peso,
                            "n_frutos": frutos, "observaciones": _texto(datos.get("observaciones")),
                            "revisar": unir_motivos(*motivos), "origen": texto_origen(archivo, hoja, fila)}
        _guardar(cargador, reporte, hoja, fila, "AnalisisScott", cargador.analisis, (punto.id, momento),
                 AnalisisScott, campos, f"análisis de fruta {lugar}", vistas)
    if aceite_entrada is not None and aceite_salida is None:
        reporte.agregar(hoja, par["fila"], "aviso", "Entrada sin el aceite de salida: el par no tiene eficiencia.")

    if emulsion is not None:
        if ph is not None and not 0 <= ph <= 14:
            notas.append(f"pH {ph:g} fuera de 0–14 → vacío.")
            ph = None
        motivos = [marca_fecha]
        if ph is not None and ph == emulsion:
            motivos.append("pH igual al aceite en emulsión (posible copia)")
        campos = comunes | {"punto_muestreo_id": eboe["emulsion"].id, "valor_reportado": emulsion, "ph": ph,
                            "revisar": unir_motivos(*motivos), "origen": texto_origen(archivo, hoja, par["fila"])}
        _guardar(cargador, reporte, hoja, par["fila"], "AnalisisScott", cargador.analisis,
                 (eboe["emulsion"].id, momento), AnalisisScott, campos, "análisis de emulsión", vistas)

    programa, tph = texto_programa(entrada.get("programa")) if not _vacio(entrada.get("programa")) else None, \
        leido(entrada, "tph")
    if programa is not None or tph is not None or caudal_lh is not None:
        campos = {"equipo_id": eboe["equipo"].id, "fecha_hora": momento,
                  "operador": normalizar_texto(_texto(entrada.get("operador")), nombre_propio=True),
                  "programa": programa, "tph": tph,
                  "caudal_fase_pesada": None if caudal_lh is None else caudal_lh / 1000,
                  "cargado_por": CARGADO_POR, "origen": texto_origen(archivo, hoja, par["fila"])}
        _guardar(cargador, reporte, hoja, par["fila"], "LecturaOperacion", cargador.lecturas,
                 (eboe["equipo"].id, momento), LecturaOperacion, campos, "lectura de operación", vistas)
    if notas:
        reporte.agregar(hoja, par["fila"], "corregida", " ".join(notas))
    if marca_fecha:
        reporte.agregar(hoja, par["fila"], "corregida", f"Fecha {momento:%d/%m/%Y %H:%M}: {par['nota_fecha']}.")


def _texto(valor) -> str | None:
    if valor is None:
        return None
    texto = " ".join(str(valor).split())
    return texto or None


def importar_laboratorio(libro, archivo: str, planta: Planta, cargador: _Cargador, reporte: Reporte) -> dict:
    """Carga las hojas de laboratorio. Devuelve {hoja: {"pares": n, "rechazados": n}}."""
    puntos = _puntos(planta)
    if not puntos:
        raise ValueError(f'La planta "{planta.nombre}" no tiene eBOE con puntos de muestreo (hoja PuntoMuestreo).')
    cuentas = {}
    for hoja, temporada in HOJAS_LABORATORIO.items():
        pares = quitar_copias(armar_pares(leer_hoja_laboratorio(libro[hoja]), reporte, hoja), reporte, hoja)
        fechas = resolver_momentos([{"fecha": p["entrada"].get("fecha"), "hora": p["entrada"].get("hora")}
                                    for p in pares], temporada)
        vistas, rechazados = {}, 0
        for par, fecha in zip(pares, fechas):
            if fecha["error"]:
                reporte.agregar(hoja, par["fila"], "rechazada", f"Sin fecha y hora: {fecha['error']}.")
                rechazados += 1
                continue
            par["fecha_hora"], par["nota_fecha"] = fecha["fecha_hora"], fecha["nota_fecha"]
            try:
                _cargar_par(par, hoja, archivo, temporada, puntos, cargador, reporte, vistas)
            except ErrorFila as error:
                reporte.agregar(hoja, par["fila"], "rechazada", str(error))
                rechazados += 1
        cuentas[hoja] = {"pares": len(pares), "rechazados": rechazados}
    return cuentas


def borrar_importados(sesion: Session, planta: Planta) -> int:
    """Borra los análisis y lecturas de la planta que cargó este importador (cargado_por = CARGADO_POR), salvo los que
    tienen historial de cambios en la app. Para volver a importar cuando cambia la regla de fechas (--reemplazar):
    una reimportación común no saca los registros que quedaron con otra fecha. Devuelve cuántos borró."""
    protegidas = {clave for tabla, clave in claves_protegidas(sesion)}
    puntos = [p.id for linea in planta.lineas for e in linea.equipos for p in e.puntos_muestreo]
    equipos = [e.id for linea in planta.lineas for e in linea.equipos]
    borrados = 0
    for modelo, columna, ids in ((AnalisisScott, AnalisisScott.punto_muestreo_id, puntos),
                                 (LecturaOperacion, LecturaOperacion.equipo_id, equipos),
                                 (MuestraCentrifuga, MuestraCentrifuga.equipo_id, equipos),
                                 (ParadaPlanta, ParadaPlanta.planta_id, [planta.id])):
        candidatos = sesion.scalars(select(modelo).where(columna.in_(ids), modelo.cargado_por == CARGADO_POR)).all()
        quedan = [r.id for r in candidatos if (getattr(r, columna.key), getattr(r, "fecha_hora", None)) not in protegidas]
        if quedan:
            sesion.execute(delete(modelo).where(modelo.id.in_(quedan)))
            borrados += len(quedan)
    sesion.flush()
    return borrados


# ---------------------------------------------------------------- centrífugas

def guardar_referencias(referencias: list[dict], ruta: Path = RUTA_REFERENCIAS):
    """Compara las referencias de la planilla con el balance de la app (de la base, ya cargada) y las guarda en un CSV
    (separador ";"). Devuelve la tabla (comparar_referencias)."""
    from core.analisis_centrifugas import balance_por_muestreo, por_muestreo, tabla_muestras
    with crear_sesion(crear_motor()) as sesion:
        planta = sesion.scalars(select(Planta).where(Planta.nombre == PLANTA)).one()
        balance = balance_por_muestreo(por_muestreo(tabla_muestras(sesion, planta.id)))
    tabla = comparar_referencias(referencias, balance)
    tabla.to_csv(ruta, sep=";", index=False, encoding="utf-8-sig", decimal=",")
    return tabla


def texto_referencias(tabla) -> str:
    """Resumen por temporada y equipo: mediana de la eficiencia de la planilla y de la app y mediana de la diferencia."""
    if tabla.empty:
        return "Sin referencias de la planilla."
    con_ambas = tabla.dropna(subset=["eficiencia_planilla", "eficiencia_app"])
    lineas = [f"Referencias de la planilla contra la app (detalle en {RUTA_REFERENCIAS}):"]
    for (temporada, codigo), sub in con_ambas.groupby(["temporada", "codigo"]):
        lineas.append(f"  {temporada} {codigo}: N {len(sub)} · eficiencia mediana planilla {sub['eficiencia_planilla'].median():.2f} %"
                      f" / app {sub['eficiencia_app'].median():.2f} % · diferencia mediana {sub['dif_eficiencia'].median():+.2f}"
                      f" · caudal liviana {sub['dif_caudal_liviana'].median():+.1f} L/h · pesada {sub['dif_caudal_pesada'].median():+.1f} L/h")
    return "\n".join(lineas)

def leer_hoja_centrifugas(hoja) -> list[tuple[int, dict, dict]]:
    """[(fila del Excel, datos de la primaria, datos de la pulidora)] debajo del encabezado (la fila con "Date" y
    "Stream"). La primaria usa las columnas a la izquierda del segundo "Stream"; la pulidora, las de su derecha."""
    filas = hoja.iter_rows(values_only=True)
    for numero_fila, fila in enumerate(filas, start=1):
        textos = [" ".join(str(c).split()).lower() if c is not None else "" for c in fila]
        if "date" in textos and textos.count("stream") >= 1:
            break
    else:
        raise ValueError(f'La hoja "{hoja.title}" no tiene el encabezado (Date … Stream).')
    corte = [i for i, t in enumerate(textos) if t == "stream"][1:2] or [len(textos)]
    izquierda = {COLUMNAS_CENTRIFUGA[t]: i for i, t in reversed(list(enumerate(textos[:corte[0]])))
                 if t in COLUMNAS_CENTRIFUGA}
    derecha = {COLUMNAS_PULIDORA[t]: corte[0] + i for i, t in reversed(list(enumerate(textos[corte[0]:])))
               if t in COLUMNAS_PULIDORA}
    leer = lambda fila, columnas: {n: (fila[i] if i < len(fila) else None) for n, i in columnas.items()}   # noqa: E731
    return [(numero_fila + k, leer(f, izquierda), leer(f, derecha)) for k, f in enumerate(filas, start=1)]


def armar_bloques(filas: list) -> list[dict]:
    """Bloques de 4 filas (Emulsion, Light phase, Heavy phase, Discharge): [{fila, primaria: {fase: datos},
    pulidora: {fase: datos}, filas: {fase: número}}]. Solo los bloques con algún aceite anotado (primaria o pulidora):
    la planilla trae muchos bloques prellenados (tiempo de descarga, densidad, caudal de descarga) sin muestras."""
    bloques, i = [], 0
    while i < len(filas):
        _, datos, _ = filas[i]
        if str(datos.get("fase") or "").strip() != "Emulsion":
            i += 1
            continue
        grupo = filas[i:i + 4]
        primaria = {FASES_PRIMARIA.get(str(d.get("fase") or "").strip()): d for _, d, _ in grupo}
        pulidora = {FASES_PULIDORA.get(str(p.get("fase") or "").strip()): p for _, _, p in grupo}
        primaria.pop(None, None)
        pulidora.pop(None, None)
        con_dato = lambda d, claves: any(not _vacio(d.get(c)) for c in claves)     # noqa: E731
        if any(con_dato(d, ("aceite",)) for d in [*primaria.values(), *pulidora.values()]):
            bloques.append({"fila": grupo[0][0], "primaria": primaria, "pulidora": pulidora,
                            "filas": {FASES_PRIMARIA.get(str(d.get("fase") or "").strip()): n for n, d, _ in grupo}})
        i += 4
    return bloques


def codigo_primaria(texto) -> str | None:
    """"GEA 750" → SMN-CEN-01; "Alfalaval 450" (o 449, error de tipeo) → SMN-CEN-02; vacío u otro → None."""
    return PRIMARIAS.get("".join(str(texto or "").split()).lower())


def _equipos_asumidos(bloques: list[dict]) -> dict:
    """{(año, mes): código} de los meses en que se anotó una sola primaria (para los bloques sin equipo)."""
    por_mes = {}
    for b in bloques:
        codigo = codigo_primaria(b["primaria"].get("emulsion", {}).get("equipo"))
        if codigo and b.get("fecha_hora"):
            por_mes.setdefault((b["fecha_hora"].year, b["fecha_hora"].month), set()).add(codigo)
    return {mes: next(iter(c)) for mes, c in por_mes.items() if len(c) == 1}


def importar_centrifugas(libro, archivo: str, planta: Planta, cargador: _Cargador, reporte: Reporte,
                         sesion: Session) -> tuple[dict, list[dict]]:
    """Carga las hojas de centrífugas: una MuestraCentrifuga por fase de cada bloque con dato (primaria y pulidora),
    con el aceite reportado en aceite_pct_medido (no es un "valor pegado": no se invalida), caudal de emulsión,
    CP de cada fase, sólidos y tiempo de descarga (min × 60). Los caudales, densidades, kg/h y eficiencias de la
    planilla no se guardan (la app los recalcula): van en las referencias. Fechas: resolver_momentos y quitar copias,
    como el laboratorio. Devuelve ({hoja: {"bloques", "rechazados"}}, referencias por muestreo)."""
    hojas = {h: t for h, t in HOJAS_CENTRIFUGAS.items() if h in libro.sheetnames}
    if not hojas:                                                     # planilla sin las hojas de centrífugas
        return {}, []
    equipos = {e.codigo: e for linea in planta.lineas for e in linea.equipos}
    if PULIDORA not in equipos or not all(c in equipos for c in set(PRIMARIAS.values())):
        raise ValueError("Faltan las centrífugas de SMNI en los maestros (SMN-CEN-01, SMN-CEN-02 y SMN-PUL-01).")
    existentes = {(m.equipo_id, m.fecha_hora, m.fase): m for m in sesion.scalars(select(MuestraCentrifuga).where(
        MuestraCentrifuga.equipo_id.in_([e.id for e in equipos.values()])))}
    cuentas, referencias, creadas = {}, [], {}                # creadas: (equipo, momento, fase) → fila de esta carga
    for hoja, temporada in hojas.items():
        bloques = armar_bloques(leer_hoja_centrifugas(libro[hoja]))
        vistos, unicos = {}, []
        for b in bloques:                                            # bloques copiados (mismo día, hora y valores)
            e = b["primaria"].get("emulsion", {})
            clave = (str(e.get("fecha")), str(e.get("hora")), str(e.get("equipo")),
                     *(str(b["primaria"].get(f, {}).get("aceite")) for f in FASES_PRIMARIA.values()))
            if clave in vistos:
                reporte.agregar(hoja, b["fila"], "rechazada", f"Bloque copiado: igual al de la fila {vistos[clave]}.")
                continue
            vistos[clave] = b["fila"]
            unicos.append(b)
        momentos = resolver_momentos([{"fecha": b["primaria"].get("emulsion", {}).get("fecha"),
                                       "hora": b["primaria"].get("emulsion", {}).get("hora")} for b in unicos], temporada)
        rechazados = len(bloques) - len(unicos)
        validos = []
        for b, m in zip(unicos, momentos):
            if m["error"]:
                reporte.agregar(hoja, b["fila"], "rechazada", f"Sin fecha y hora: {m['error']}.")
                rechazados += 1
                continue
            b["fecha_hora"], b["nota_fecha"] = m["fecha_hora"], m["nota_fecha"]
            validos.append(b)
        asumidos = _equipos_asumidos(validos)
        anterior = (None, None)                     # (día, código) del último bloque con la primaria anotada
        for b in validos:
            codigo = codigo_primaria(b["primaria"].get("emulsion", {}).get("equipo"))
            if codigo:
                anterior = (b["fecha_hora"].date(), codigo)
            elif anterior[0] == b["fecha_hora"].date():
                b["equipo_anterior"] = anterior[1]   # el operario la anota en el primer bloque y no la repite
        for b in validos:
            rechazados += not _cargar_bloque(b, hoja, archivo, temporada, equipos, asumidos, cargador, reporte,
                                             existentes, referencias, creadas)
        cuentas[hoja] = {"bloques": len(bloques), "rechazados": rechazados}
    return cuentas, referencias


def _cargar_bloque(b: dict, hoja: str, archivo: str, temporada: int, equipos: dict, asumidos: dict,
                   cargador: _Cargador, reporte: Reporte, existentes: dict, referencias: list, creadas: dict) -> bool:
    """Carga las muestras de un bloque. False si se rechaza (primaria sin equipo y sin uno asumible)."""
    momento, proceso = b["fecha_hora"], _proceso(cargador, temporada, b["fecha_hora"])
    emulsion = b["primaria"].get("emulsion", {})
    marcas = [f"fecha: {b['nota_fecha']}" if b["nota_fecha"] else None]      # de todas las muestras del bloque
    de_primaria = []                                 # solo de las muestras de la primaria (qué equipo era)
    texto_equipo = emulsion.get("equipo")
    codigo = codigo_primaria(texto_equipo)
    if codigo and "449" in str(texto_equipo):
        de_primaria.append(f'equipo "{texto_equipo}" tomado como Alfa Laval 450')
    primaria_con_datos = any(not _vacio(d.get(c)) for d in b["primaria"].values() for c in ("aceite", "caudal"))
    if codigo is None and primaria_con_datos and b.get("equipo_anterior"):
        codigo = b["equipo_anterior"]
        de_primaria.append(f"primaria no indicada, se toma la del bloque anterior del día ({equipos[codigo].nombre})")
    elif codigo is None and primaria_con_datos:
        codigo = asumidos.get((momento.year, momento.month))
        if codigo is None:
            codigo = PRIMARIA_PRINCIPAL
            de_primaria.append(REVISAR_PRIMARIA_NO_IDENTIFICADA)
            reporte.agregar(hoja, b["fila"], "aviso", "Primaria no indicada y ese mes se usaron las dos: se carga en la "
                                                      "GEA 750 para el total de las primarias, fuera de las comparaciones "
                                                      "entre equipos.")
        else:
            de_primaria.append(f"primaria no indicada, asumida {equipos[codigo].nombre} (la única de ese mes)")
    notas = []

    def num(datos, clave):
        try:
            return numero(datos.get(clave))
        except ErrorFila as error:
            notas.append(f"{clave}: {error} → vacío.")
            return None

    def guardar(codigo_equipo, fase, campos, fila):
        equipo = equipos[codigo_equipo]
        clave = (equipo.id, momento, fase)
        propias = de_primaria if codigo_equipo != PULIDORA else []
        campos = {"equipo_id": equipo.id, "fecha_hora": momento, "fase": fase, "proceso_id": proceso.id, "fruta": FRUTA,
                  "analista": None, "cargado_por": CARGADO_POR, "revisar": unir_motivos(*marcas, *propias),
                  "origen": texto_origen(archivo, hoja, fila), **campos}
        try:
            nueva = MuestraCentrifuga(**campos)
        except ValueError as error:
            reporte.agregar(hoja, fila, "rechazada", f"No se carga la muestra de {fase}: {error}")
            return
        if clave in creadas:
            reporte.agregar(hoja, fila, "rechazada", f"Muestra de {fase} repetida: ya hay una del mismo equipo a la "
                                                     f"misma hora (fila {creadas[clave]}).")
            return
        creadas[clave] = fila
        if clave in existentes:
            for k, v in campos.items():
                setattr(existentes[clave], k, v)
            cargador.resumen["MuestraCentrifuga"]["actualizados"] += 1
        else:
            cargador.sesion.add(nueva)
            existentes[clave] = nueva
            cargador.resumen["MuestraCentrifuga"]["creados"] += 1

    if codigo is not None:
        for fase, d in b["primaria"].items():
            campos = {"operador": normalizar_texto(_texto(emulsion.get("operador")), nombre_propio=True),
                      "aceite_pct_medido": num(d, "aceite"), "solidos_pct": num(d, "solidos"),
                      "observacion": _texto(d.get("observaciones"))}
            if fase == "emulsion":
                campos["caudal_lh"] = num(d, "caudal")
            if fase == "fase_liviana":
                campos["cp_liviana_bar"] = num(d, "cp")
            if fase == "fase_pesada":
                campos["cp_pesada_bar"] = num(d, "cp")
            if fase == "descarga":
                t_min = num(d, "t_min")
                campos["t_descarga_s"] = None if t_min is None else t_min * 60
            if all(v is None for k, v in campos.items() if k not in ("operador", "observacion")):
                continue
            guardar(codigo, fase, campos, b["filas"].get(fase, b["fila"]))
        liviana, pesada = b["primaria"].get("fase_liviana", {}), b["primaria"].get("fase_pesada", {})
        referencias.append({"hoja": hoja, "fila": b["fila"], "codigo": codigo, "fecha_hora": momento,
                            "eficiencia_planilla": num(emulsion, "eficiencia"),
                            "caudal_liviana_planilla": num(liviana, "caudal"), "caudal_pesada_planilla": num(pesada, "caudal")})
    for fase, d in b["pulidora"].items():
        aceite, t_min = num(d, "aceite"), num(d, "t_min")
        if aceite is None and t_min is None:
            continue
        guardar(PULIDORA, fase, {"operador": normalizar_texto(_texto(emulsion.get("operador")), nombre_propio=True),
                                 "aceite_pct_medido": aceite, "t_descarga_s": None if t_min is None else t_min * 60,
                                 "observacion": _texto(d.get("observaciones"))}, b["filas"].get(fase, b["fila"]))
    if notas:
        reporte.agregar(hoja, b["fila"], "corregida", " ".join(notas))
    if b["nota_fecha"]:
        reporte.agregar(hoja, b["fila"], "corregida", f"Fecha {momento:%d/%m/%Y %H:%M}: {b['nota_fecha']}.")
    return codigo is not None or not primaria_con_datos


def comparar_referencias(referencias: list[dict], balance) -> "pd.DataFrame":
    """Eficiencia y caudales de fase liviana y pesada de la planilla contra los de la app (balance_por_muestreo), por
    muestreo de la primaria. Columnas: codigo, fecha_hora, temporada, de la planilla (…_planilla, eficiencia en %) y de
    la app (eficiencia_app, caudal_liviana_app, caudal_pesada_app) y las diferencias app − planilla."""
    import pandas as pd
    refs = pd.DataFrame(referencias)
    if refs.empty:
        return refs
    refs["eficiencia_planilla"] = refs["eficiencia_planilla"] * 100
    app = balance[["codigo", "fecha_hora", "eficiencia_pct", "caudal_liviana", "caudal_pesada"]].rename(columns={
        "eficiencia_pct": "eficiencia_app", "caudal_liviana": "caudal_liviana_app", "caudal_pesada": "caudal_pesada_app"})
    tabla = refs.merge(app, on=["codigo", "fecha_hora"], how="left")
    tabla["temporada"] = tabla["fecha_hora"].dt.year
    for que in ("eficiencia", "caudal_liviana", "caudal_pesada"):
        tabla[f"dif_{que}"] = tabla[f"{que}_app"] - tabla[f"{que}_planilla"]
    return tabla


# ---------------------------------------------------------------- producción (Yields) y paradas (DT)

def _filas_con_encabezado(hoja, primera: str) -> list[tuple[int, dict]]:
    """[(fila del Excel, {encabezado: valor})] de una hoja con el encabezado en la primera fila que empieza con
    `primera` (por ejemplo "Date")."""
    filas = hoja.iter_rows(values_only=True)
    for numero_fila, fila in enumerate(filas, start=1):
        if fila and str(fila[0] or "").strip() == primera:
            encabezado = [str(c).strip() if c is not None else "" for c in fila]
            break
    else:
        raise ValueError(f'La hoja "{hoja.title}" no tiene el encabezado ({primera} …).')
    return [(numero_fila + k, dict(zip(encabezado, f))) for k, f in enumerate(filas, start=1)]


def importar_yields(libro, archivo: str, planta: Planta, cargador: _Cargador, reporte: Reporte) -> tuple[dict, list]:
    """Hoja Yields → RegistroProduccion (aprobado, origen importación): fecha = día de producción, Morning = M,
    Night = N, "Net Procceed Fruit" → fruta_t (t) y "Oil produced" → aceite_envasado_kg. "No Production" y las filas sin
    turno se cuentan y no se cargan. MTPH, aceite en fruta, rendimiento, eficiencia y "BOE Efficiency" de la planilla no
    se guardan (la app los calcula): van a las referencias. Devuelve ({turno de la planilla: filas}, referencias)."""
    if "Yields" not in libro.sheetnames:
        return {}, []
    turnos = {t.nombre: t for t in planta.turnos}
    cuentas, referencias = {}, []
    for fila, datos in _filas_con_encabezado(libro["Yields"], "Date"):
        fecha, turno_texto = datos.get("Date"), _texto(datos.get("Shift"))
        if not isinstance(fecha, datetime):
            continue
        cuentas[turno_texto or "sin turno"] = cuentas.get(turno_texto or "sin turno", 0) + 1
        if turno_texto not in TURNOS_YIELDS:
            continue
        turno = turnos.get(TURNOS_YIELDS[turno_texto])
        if turno is None:
            raise ValueError(f'La planta no tiene el turno "{TURNOS_YIELDS[turno_texto]}" (hoja Turno de los maestros).')
        try:
            fruta, aceite = numero(datos.get("Net Procceed Fruit")), numero(datos.get("Oil produced"))
        except ErrorFila as error:
            reporte.agregar("Yields", fila, "rechazada", str(error))
            continue
        proceso = _proceso(cargador, fecha.year, fecha)
        campos = {"planta_id": planta.id, "fecha_produccion": fecha.date(), "turno_id": turno.id, "proceso_id": proceso.id,
                  "fruta_t": fruta, "aceite_envasado_kg": aceite, "estado": "aprobado", "origen_carga": "importación",
                  "cargado_por": CARGADO_POR, "origen": texto_origen(archivo, "Yields", fila)}
        clave = (fecha.date(), turno.id, proceso.id)
        existente = cargador.registros.get(clave)
        if existente is not None and (existente.id in cargador.produccion_con_cambios
                                      or existente.origen_carga == "app"):
            reporte.agregar("Yields", fila, "corregido en la app", "No se toca: cargado o corregido en la app.")
        else:
            try:
                cargador.guardar("RegistroProduccion", cargador.registros, clave, RegistroProduccion, campos)
            except ValueError as error:
                reporte.agregar("Yields", fila, "rechazada", f"No se carga el registro: {error}")
        referencias.append({"fecha_produccion": fecha.date(), "turno": turno.nombre, "fruta_t": fruta,
                            "aceite_kg": aceite, **{clave: _numero_o_nada(datos.get(columna)) for clave, columna in (
                                ("mtph_planilla", "MTPH"), ("aceite_fruta_planilla", "Oil Content"),
                                ("rendimiento_planilla", "Oil Yield"), ("eficiencia_planilla", "Efficiency"),
                                ("eficiencia_boe_planilla", "BOE Efficiency"))}})
    return cuentas, referencias


def guardar_referencias_yields(referencias: list[dict], ruta: Path = RUTA_REFERENCIAS_YIELDS):
    """comparar_yields() con los datos ya cargados (laboratorio y producción aprobada de la planta), en un CSV."""
    from core.analisis import pares_con_emulsion, tabla_analisis
    from core.produccion import tabla_produccion, toneladas_por_turno
    import pandas as pd
    with crear_sesion(crear_motor()) as sesion:
        planta = sesion.scalars(select(Planta).where(Planta.nombre == PLANTA)).one()
        pares = pares_con_emulsion(tabla_analisis(sesion, planta.id, con_plc=False),
                                   pd.DataFrame(columns=["eboe", "fecha_hora", "aceite_emulsion"]))
        tabla = comparar_yields(referencias, pares, toneladas_por_turno(sesion, planta.id),
                                tabla_produccion(sesion, planta.id))
    tabla.to_csv(ruta, sep=";", index=False, encoding="utf-8-sig", decimal=",")
    return tabla


def _numero_o_nada(valor) -> float | None:
    try:
        return numero(valor)
    except ErrorFila:
        return None


def minutos_de(valor) -> float | None:
    """Tiempo sin procesar de la hoja DT (hh:mm) en minutos: 02:48 → 168; vacío → None."""
    if isinstance(valor, time):
        return valor.hour * 60 + valor.minute
    if isinstance(valor, datetime):
        return valor.hour * 60 + valor.minute
    hora = leer_hora(valor)
    return None if hora is None else hora.hour * 60 + hora.minute


def importar_dt(libro, archivo: str, planta: Planta, sesion: Session, resumen: dict, reporte: Reporte) -> dict:
    """Hoja DT → ParadaPlanta (una por día de producción): "Downtime" (hh:mm) → minutos y "CIP" → motivo
    (MOTIVOS_DT; el texto original va en texto_motivo). Los días sin tiempo ni motivo no se cargan. Devuelve
    {motivo: días}."""
    if "DT" not in libro.sheetnames:
        return {}
    existentes = {p.fecha_produccion: p for p in sesion.scalars(select(ParadaPlanta).where(
        ParadaPlanta.planta_id == planta.id))}
    cuentas = {}
    for fila, datos in _filas_con_encabezado(libro["DT"], "Date"):
        fecha = datos.get("Date")
        minutos, texto = minutos_de(datos.get("Downtime")), _texto(datos.get("CIP"))
        if not isinstance(fecha, datetime) or (minutos is None and texto is None):
            continue
        motivo = MOTIVOS_DT.get((texto or "").upper())
        if texto and motivo is None:
            reporte.agregar("DT", fila, "aviso", f'Motivo "{texto}" desconocido: se guarda el texto, sin motivo.')
        campos = {"planta_id": planta.id, "fecha_produccion": fecha.date(), "minutos": minutos, "motivo": motivo,
                  "texto_motivo": texto, "cargado_por": CARGADO_POR, "origen": texto_origen(archivo, "DT", fila)}
        cuentas[motivo or "sin motivo"] = cuentas.get(motivo or "sin motivo", 0) + 1
        if fecha.date() in existentes:
            for k, v in campos.items():
                setattr(existentes[fecha.date()], k, v)
            resumen["ParadaPlanta"]["actualizados"] += 1
        else:
            existentes[fecha.date()] = ParadaPlanta(**campos)
            sesion.add(existentes[fecha.date()])
            resumen["ParadaPlanta"]["creados"] += 1
    return cuentas


def comparar_yields(referencias: list[dict], pares, toneladas, produccion) -> "pd.DataFrame":
    """Por día de producción: rendimiento (kg/MT) y eficiencia de proceso (%) de la app (core.volatilizacion.
    eficiencias_por_dia, la misma definición que LEDESMA: Σ aceite / Σ fruta de los turnos aprobados del día sobre el
    aceite en fruta de entrada ponderado del día; días ≥ 60 t) contra los de la planilla (mediana de sus turnos del
    día: "Oil Yield", "Efficiency" en % y "BOE Efficiency" en %)."""
    import pandas as pd
    from core.volatilizacion import eficiencias_por_dia
    refs = pd.DataFrame(referencias)
    if refs.empty:
        return refs
    planilla = refs.groupby("fecha_produccion", as_index=False).agg(
        rendimiento_planilla=("rendimiento_planilla", "median"), eficiencia_planilla=("eficiencia_planilla", "median"),
        eficiencia_boe_planilla=("eficiencia_boe_planilla", "median"), fruta_planilla=("fruta_t", "sum"))
    for columna in ("eficiencia_planilla", "eficiencia_boe_planilla"):
        planilla[columna] = planilla[columna] * 100
    planilla["fecha_produccion"] = pd.to_datetime(planilla["fecha_produccion"])
    app = eficiencias_por_dia(pares, None, toneladas, produccion)[
        ["fecha_produccion", "temporada", "rendimiento", "eficiencia_proceso", "eficiencia_eboe", "fruta_t"]]
    return planilla.merge(app.rename(columns={"rendimiento": "rendimiento_app", "eficiencia_proceso": "eficiencia_app",
                                              "eficiencia_eboe": "eficiencia_eboe_app"}), on="fecha_produccion", how="left")


def importar_smni(sesion: Session, ruta: Path = RUTA_EXCEL, planta: str = PLANTA, solo_nuevos: bool = False,
                  guardar: bool = True, reemplazar: bool = False) -> tuple[dict, Reporte, dict]:
    """Carga la planilla de SMNI. Devuelve (resumen por tabla, reporte, cuentas por hoja). Todo se guarda junto al
    final; guardar=False arma todo y deshace (--simular). reemplazar=True: antes borra lo que cargó este importador
    (borrar_importados)."""
    la_planta = sesion.scalars(select(Planta).where(Planta.nombre == planta)).one_or_none()
    if la_planta is None:
        raise ValueError(f'No existe la planta "{planta}". Importá primero los datos maestros '
                         "(python -m core.importar_maestros).")
    if not la_planta.turnos:
        raise ValueError(f'La planta "{planta}" no tiene turnos cargados (hoja Turno de los maestros).')
    ruta = Path(ruta)
    libro = load_workbook(ruta, data_only=True, read_only=True)
    reporte = Reporte()
    if reemplazar:
        borrados = borrar_importados(sesion, la_planta)
        sesion.expire_all()
        reporte.agregar("—", 0, "aviso", f"--reemplazar: se borraron {borrados} registros cargados antes por el importador.")
    resumen = {tabla: {"creados": 0, "actualizados": 0, "sin_cambios": 0, "con_diferencias": 0}
               for tabla in ("Proceso", "AnalisisScott", "LecturaOperacion", "RegistroProduccion", "MuestraCentrifuga",
                             "ParadaPlanta")}
    cargador = _Cargador(sesion, la_planta, resumen, reporte, solo_nuevos)
    cuentas = importar_laboratorio(libro, ruta.name, la_planta, cargador, reporte)
    cuentas_cen, referencias = importar_centrifugas(libro, ruta.name, la_planta, cargador, reporte, sesion)
    cuentas |= cuentas_cen
    reporte.referencias = referencias
    cuentas_yields, reporte.referencias_yields = importar_yields(libro, ruta.name, la_planta, cargador, reporte)
    cuentas_dt = importar_dt(libro, ruta.name, la_planta, sesion, resumen, reporte)
    if "Yields" in libro.sheetnames:
        cuentas["Yields"] = cuentas_yields
    if "DT" in libro.sheetnames:
        cuentas["DT"] = cuentas_dt
    if guardar:
        sesion.commit()
    else:
        sesion.rollback()
    return resumen, reporte, cuentas


def texto_resumen(resumen: dict, reporte: Reporte, cuentas: dict, simulado: bool = False) -> str:
    lineas = [f"Importación de SMNI{' (SIMULACIÓN: no se guardó nada)' if simulado else ''}"]
    for hoja, c in cuentas.items():
        if hoja in ("Yields", "DT"):
            lineas.append(f"  {hoja}: " + ", ".join(f"{k} {v}" for k, v in c.items()))
            continue
        lineas.append(f"  {hoja}: {c.get('pares', c.get('bloques'))} {'pares' if 'pares' in c else 'bloques'} con datos, "
                      f"{c['rechazados']} rechazados")
    for tabla, c in resumen.items():
        lineas.append(f"  {tabla + ':':<20}{c['creados']:>6} creados, {c['actualizados']:>6} actualizados"
                      + (f", {c['sin_cambios']} sin cambios, {c['con_diferencias']} con diferencias (no se aplican)"
                         if c["sin_cambios"] or c["con_diferencias"] else ""))
    lineas.append("  Reporte: " + " · ".join(f"{reporte.cantidad(t)} {t}s" for t in Reporte.TIPOS)
                  + f" (detalle en {RUTA_REPORTE})")
    return "\n".join(lineas)


if __name__ == "__main__":
    argumentos = argparse.ArgumentParser(description="Importa la planilla de SMNI (laboratorio eBOE).")
    argumentos.add_argument("--archivo", default=RUTA_EXCEL, help="planilla a importar")
    argumentos.add_argument("--solo-nuevos", action="store_true", help="no toca lo ya cargado (muestra diferencias)")
    argumentos.add_argument("--simular", action="store_true", help="arma el reporte sin guardar nada")
    argumentos.add_argument("--reemplazar", action="store_true",
                            help="borra lo que cargó antes este importador (salvo lo corregido en la app) y vuelve a cargar")
    opciones = argumentos.parse_args()
    motor = crear_motor()
    crear_tablas(motor)
    with crear_sesion(motor) as sesion:
        resumen, reporte, cuentas = importar_smni(sesion, opciones.archivo, solo_nuevos=opciones.solo_nuevos,
                                                  guardar=not opciones.simular, reemplazar=opciones.reemplazar)
    reporte.guardar(RUTA_REPORTE)
    print(texto_resumen(resumen, reporte, cuentas, simulado=opciones.simular))
    if not opciones.simular:
        print(texto_referencias(guardar_referencias(reporte.referencias)))
        guardar_referencias_yields(reporte.referencias_yields)
        print(f"Yields contra la app por día: {RUTA_REFERENCIAS_YIELDS}")
