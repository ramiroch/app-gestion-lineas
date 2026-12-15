"""Parámetros de cálculo de una planta (blancos, factores y hora de inicio del día).

Los cálculos los piden con parametros_planta(): si falta alguno, se corta con un
error claro en lugar de calcular con un valor inventado.
"""

import math
import re
from datetime import time

from sqlalchemy.orm import Session

from core.models import Planta

DESCRIPCION_PARAMETROS = {
    "blanco_ml": "el blanco (mL)",
    "factor_aceite_fruta": "el factor de aceite en fruta",
    "factor_aceite_emulsion": "el factor de aceite en emulsión",
    "hora_inicio_dia": "la hora de inicio del día de producción",
    "blanco_centrifugas_ml": "el blanco de centrífugas (mL)",
    "umbral_paralelo_lh": "el umbral de primarias en paralelo (L/h)",
    "turnos_fin_episodio": "los turnos sin alerta que cierran un episodio",
    "turnos_para_alertar": "los turnos seguidos que crean una alerta",
    "sigma_alerta_inmediata": "los σ de alerta inmediata",
    "horas_rondas": "las horas de las rondas de Scott",
    "tolerancia_fp_verde_pct": "la tolerancia verde del caudal de fase pesada (%)",
    "tolerancia_fp_amarillo_pct": "la tolerancia amarilla del caudal de fase pesada (%)",
    "omega_licor_objetivo_pct": "el aceite objetivo en el licor (%)",
    "omega_fp_pct": "el aceite supuesto en la fase pesada que vuelve al eBOE (%)",
    "caudal_aspersores_lh": "el agua de los aspersores (L/h)",
    "eficiencia_ref_rango_pct": "la eficiencia de referencia del rango de fase pesada (%)",
    "tolerancia_calibre_pct": "la tolerancia de calibre entre entrada y salida (%)",
    "grupos_programa": "los grupos de programa",
    "cortes_mtph": "los cortes de MTPH",
    "cortes_mtph_justa": "los cortes de MTPH de la comparación justa",
}


def leer_horas_rondas(texto: str) -> list[time]:
    """"05:10, 07:10, 09:10" → [05:10, 07:10, 09:10] (separadas por coma o punto y coma, en el orden del día de
    producción). Error claro si alguna no es una hora o si está vacío."""
    partes = [p.strip() for p in str(texto or "").replace(";", ",").split(",") if p.strip()]
    if not partes:
        raise ValueError("Las horas de las rondas están vacías.")
    horas = []
    for parte in partes:
        try:
            horas.append(time.fromisoformat(parte if len(parte) > 4 else f"0{parte}"))
        except ValueError:
            raise ValueError(f'"{parte}" no es una hora (usá HH:MM, por ejemplo 05:10).') from None
    if len(set(horas)) != len(horas):
        raise ValueError("Las horas de las rondas tienen una repetida.")
    return horas


class ParametrosIncompletos(ValueError):
    """La planta no tiene definidos (o tiene mal) sus parámetros de cálculo."""


def _numero_de_texto(texto: str) -> float:
    """"9,5" → 9.5; "11" → 11.0. Error claro si no es un número."""
    try:
        return float(texto.strip().replace(",", "."))
    except ValueError:
        raise ValueError(f'"{texto.strip()}" no es un número.') from None


def leer_cortes_mtph(texto: str) -> list[float]:
    """"11, 13, 15" → [11.0, 13.0, 15.0]: límites de los rangos de MTPH (≤ 11, 11–13, 13–15, > 15).

    Separados por ";" o por coma y espacio (la coma sin espacio es la decimal: "11,5"). Tienen que ir de menor a mayor.
    """
    partes = [p for p in re.split(r";|,\s+", str(texto or "")) if p.strip()]
    if not partes:
        raise ValueError("Los cortes de MTPH están vacíos.")
    cortes = [_numero_de_texto(p) for p in partes]
    if any(b <= a for a, b in zip(cortes, cortes[1:])):
        raise ValueError(f"Los cortes de MTPH tienen que ir de menor a mayor (dice {texto}).")
    return cortes


def leer_programa(texto: str) -> tuple[str, float]:
    """"N3" → ("N", 3); "9,5" → ("número", 9.5)."""
    texto = texto.strip()
    if texto[:1].upper() == "N":
        return "N", _numero_de_texto(texto[1:])
    return "número", _numero_de_texto(texto)


def leer_grupos_programa(texto: str) -> list[dict]:
    """"N0–N3; N4–N5; N6–N9" o "≤ 9; 9,5–10,5; ≥ 11" → [{etiqueta, tipo, desde, hasta}], en orden.

    Grupos separados por ";": "a–b" (o "a-b"), "≤ a" o "≥ a". tipo: "N" (programas N0–N9) o "número" (programas
    numéricos, como los de limón); todos los grupos son del mismo tipo (nunca se mezclan). desde/hasta inclusive
    (−∞ y ∞ en "≤" y "≥"). La etiqueta es el texto del grupo tal cual (es lo que se muestra). Los grupos no se pueden
    pisar y van de menor a mayor.
    """
    grupos = []
    for parte in [p.strip() for p in str(texto or "").split(";") if p.strip()]:
        if parte[0] in "≤≥":
            tipo, valor = leer_programa(parte[1:])
            desde, hasta = (-math.inf, valor) if parte[0] == "≤" else (valor, math.inf)
        else:
            extremos = re.split(r"\s*[–-]\s*", parte)
            if len(extremos) != 2:
                raise ValueError(f'Grupo de programa "{parte}" no válido: usá "a–b", "≤ a" o "≥ a".')
            (tipo, desde), (tipo_hasta, hasta) = (leer_programa(e) for e in extremos)
            if tipo != tipo_hasta or hasta < desde:
                raise ValueError(f'Grupo de programa "{parte}" no válido.')
        grupos.append({"etiqueta": parte, "tipo": tipo, "desde": desde, "hasta": hasta})
    if not grupos:
        raise ValueError("Los grupos de programa están vacíos.")
    if len({g["tipo"] for g in grupos}) > 1:
        raise ValueError("Los grupos de programa mezclan programas N y numéricos.")
    if any(b["desde"] <= a["hasta"] for a, b in zip(grupos, grupos[1:])):
        raise ValueError(f"Los grupos de programa se pisan o no van de menor a mayor (dice {texto}).")
    return grupos


def _texto_numero(valor: float) -> str:
    """11.0 → "11"; 9.5 → "9,5" (coma decimal, sin ceros de más)."""
    return f"{valor:g}".replace(".", ",")


def etiquetas_mtph(cortes: list[float]) -> list[str]:
    """[11, 13, 15] → ["≤ 11", "11–13", "13–15", "> 15"]: un rango por tramo; cada uno incluye su límite superior."""
    textos = [_texto_numero(c) for c in cortes]
    return [f"≤ {textos[0]}"] + [f"{a}–{b}" for a, b in zip(textos, textos[1:])] + [f"> {textos[-1]}"]


def rango_mtph_de(mtph, cortes: list[float]) -> str | None:
    """Rango de MTPH (etiquetas_mtph) de un valor; None si falta. Cada rango incluye su límite superior (12 con
    cortes 11, 12 va en "11–12")."""
    try:
        valor = float(mtph)
    except (TypeError, ValueError):
        return None
    if math.isnan(valor):
        return None
    etiquetas = etiquetas_mtph(cortes)
    return next((e for e, c in zip(etiquetas, cortes) if valor <= c), etiquetas[-1])


def grupo_de_programa(programa, grupos: list[dict]) -> str | None:
    """Grupo (etiqueta de leer_grupos_programa) de un programa anotado: "N4" con grupos N, "11,5" con grupos
    numéricos. None si falta, si es de otro tipo (un programa numérico de prueba en una planta de programas N: nunca se
    convierten) o si no cae en ningún grupo."""
    if programa is None or (isinstance(programa, float) and math.isnan(programa)) or not str(programa).strip():
        return None
    try:
        tipo, valor = leer_programa(str(programa))
    except ValueError:
        return None
    return next((g["etiqueta"] for g in grupos if g["tipo"] == tipo and g["desde"] <= valor <= g["hasta"]), None)


def clave_de_rango(etiqueta: str) -> tuple:
    """Clave para ordenar etiquetas de rangos por su valor: "≤ 9" < "9,5–10,5" < "≥ 11"; "≤ 11" < "11–12" < "> 14";
    "N0–N3" < "N4–N5". Lo que no se puede leer va al final, en orden alfabético."""
    texto = str(etiqueta).strip()
    lado = 1
    if texto[:1] in "≤<":
        lado, texto = 0, texto[1:]
    elif texto[:1] in "≥>":
        lado, texto = 2, texto[1:]
    primero = re.split(r"\s*[–-]\s*", texto.strip())[0]
    try:
        return (0, leer_programa(primero)[1], lado, "")
    except ValueError:
        return (1, 0.0, 0, str(etiqueta))


def cortes_justa_planta(planta: Planta) -> list[float]:
    """Cortes de MTPH de la comparación justa entre eBOE de la planta (cortes_mtph_justa, con leer_cortes_mtph). Error
    claro (ParametrosIncompletos) si falta o está mal escrito."""
    texto = validar_parametros(planta, ["cortes_mtph_justa"])["cortes_mtph_justa"]
    try:
        return leer_cortes_mtph(texto)
    except ValueError as error:
        raise ParametrosIncompletos(f'La planta "{planta.nombre}": {error}') from None


def agrupacion_planta(planta: Planta) -> dict:
    """{"grupos_programa": leer_grupos_programa(...), "cortes_mtph": leer_cortes_mtph(...)} de la planta, para los
    modelos (core.efectos, core.personas). Error claro (ParametrosIncompletos) si falta alguno o está mal escrito."""
    valores = validar_parametros(planta, ["grupos_programa", "cortes_mtph"])
    try:
        return {"grupos_programa": leer_grupos_programa(valores["grupos_programa"]),
                "cortes_mtph": leer_cortes_mtph(valores["cortes_mtph"])}
    except ValueError as error:
        raise ParametrosIncompletos(f'La planta "{planta.nombre}": {error}') from None


def parametros_planta(sesion: Session, planta_id: int, requeridos: list[str] | None = None) -> dict:
    """Devuelve los parámetros de cálculo de la planta (todos, o solo los `requeridos`).

    Unidades: blancos en mL; umbral en L/h; factores sin unidad (fórmula de la técnica Scott:
    resultado = (mL − blanco) × N × factor / g); hora como datetime.time.
    Da ParametrosIncompletos si falta alguno, si un blanco es negativo o si un
    factor o el umbral no es mayor que 0.
    """
    planta = sesion.get(Planta, planta_id)
    if planta is None:
        raise ValueError(f"No existe la planta con id {planta_id}.")
    return validar_parametros(planta, requeridos)


def validar_parametros(planta: Planta, requeridos: list[str] | None = None) -> dict:
    """Igual que parametros_planta(), pero con la planta ya leída de la base.

    requeridos: nombres de los parámetros que necesita el cálculo (por ejemplo
    ["hora_inicio_dia"]). Si es None, se exigen todos.
    """
    requeridos = list(DESCRIPCION_PARAMETROS) if requeridos is None else requeridos
    desconocidos = [p for p in requeridos if p not in DESCRIPCION_PARAMETROS]
    if desconocidos:
        raise ValueError(f"Parámetro desconocido: {', '.join(desconocidos)}.")
    valores = {parametro: getattr(planta, parametro) for parametro in requeridos}

    faltan = [DESCRIPCION_PARAMETROS[p] for p, valor in valores.items() if valor is None]
    if faltan:
        definido = "definido" if len(faltan) == 1 else "definidos"
        completar = "Completalo" if len(faltan) == 1 else "Completalos"
        raise ParametrosIncompletos(
            f'La planta "{planta.nombre}" no tiene {definido} {_enumerar(faltan)}. {completar} '
            "en la hoja Planta de data/maestros_clientes.xlsx y volvé a importar.")

    for blanco in ("blanco_ml", "blanco_centrifugas_ml"):
        if valores.get(blanco, 0) < 0:
            raise ParametrosIncompletos(f'La planta "{planta.nombre}" tiene {DESCRIPCION_PARAMETROS[blanco]} '
                                        f"negativo ({valores[blanco]} mL).")
    for factor in ("factor_aceite_fruta", "factor_aceite_emulsion", "umbral_paralelo_lh", "turnos_fin_episodio",
                   "turnos_para_alertar", "sigma_alerta_inmediata", "tolerancia_fp_verde_pct",
                   "tolerancia_fp_amarillo_pct", "omega_licor_objetivo_pct", "tolerancia_calibre_pct"):
        if factor in valores and valores[factor] <= 0:
            raise ParametrosIncompletos(f'La planta "{planta.nombre}" tiene '
                                        f"{DESCRIPCION_PARAMETROS[factor]} en {valores[factor]}: "
                                        "tiene que ser mayor que 0.")
    for no_negativo in ("omega_fp_pct", "caudal_aspersores_lh"):
        if valores.get(no_negativo, 0) < 0:
            raise ParametrosIncompletos(f'La planta "{planta.nombre}" tiene {DESCRIPCION_PARAMETROS[no_negativo]} '
                                        f"negativo ({valores[no_negativo]}).")
    if "eficiencia_ref_rango_pct" in valores and not 0 < valores["eficiencia_ref_rango_pct"] < 100:
        raise ParametrosIncompletos(f'La planta "{planta.nombre}" tiene '
                                    f'{DESCRIPCION_PARAMETROS["eficiencia_ref_rango_pct"]} en '
                                    f'{valores["eficiencia_ref_rango_pct"]}: tiene que estar entre 0 y 100.')
    if {"omega_licor_objetivo_pct", "omega_fp_pct"} <= set(valores) and \
            valores["omega_licor_objetivo_pct"] <= valores["omega_fp_pct"]:
        raise ParametrosIncompletos(f'La planta "{planta.nombre}" tiene el aceite objetivo en el licor menor o igual '
                                    "que el aceite en la fase pesada: el balance de fase pesada no se puede calcular.")
    if {"tolerancia_fp_verde_pct", "tolerancia_fp_amarillo_pct"} <= set(valores) and \
            valores["tolerancia_fp_verde_pct"] >= valores["tolerancia_fp_amarillo_pct"]:
        raise ParametrosIncompletos(f'La planta "{planta.nombre}" tiene la tolerancia verde del caudal de fase pesada '
                                    "mayor o igual que la amarilla.")
    if "horas_rondas" in valores:
        try:
            leer_horas_rondas(valores["horas_rondas"])
        except ValueError as error:
            raise ParametrosIncompletos(f'La planta "{planta.nombre}" tiene mal {DESCRIPCION_PARAMETROS["horas_rondas"]}: '
                                        f"{error}") from None
    return valores


def _enumerar(elementos: list[str]) -> str:
    """["a", "b", "c"] → "a, b y c"."""
    if len(elementos) == 1:
        return elementos[0]
    return ", ".join(elementos[:-1]) + " y " + elementos[-1]
