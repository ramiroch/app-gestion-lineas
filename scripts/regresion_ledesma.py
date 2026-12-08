"""Foto de regresión de una planta (LEDESMA por defecto): los números del informe de cierre y de la app, para comprobar
que un cambio (por ejemplo, sumar otra planta) no mueve ningún resultado.

Uso:
    python scripts/regresion_ledesma.py --guardar      # saca la foto → data/regresion/ledesma.json (no se sube)
    python scripts/regresion_ledesma.py                # la recalcula y muestra las diferencias contra la foto

Qué entra en la foto (todo con las funciones de la app, nada calculado aparte):
- resumen.json del informe de cierre (scripts/exportar_reunion.py, sin PNG y anonimizado).
- Tarjetas del Inicio de cada temporada (core.inicio.tarjetas_periodo, con los botones de temporada).
- Límites congelados vigentes (variable, ámbito, LC, LCS, LCI, σ, σ dentro y N).
- Alertas: cantidad por estado y por variable.
- Cantidad de registros de la planta por tabla (análisis Scott, centrífugas, producción, lecturas, cambios).
La prueba tests/test_regresion_ledesma.py compara la foto con lo recalculado (se saltea si no hay foto o base).
"""

import argparse
import importlib.util
import json
import math
import sys
import tempfile
from datetime import date
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ))

from sqlalchemy import func, select  # noqa: E402

from core.db import crear_motor, crear_sesion  # noqa: E402
from core.gestion_alertas import listar_alertas  # noqa: E402
from core.inicio import tarjetas_periodo, temporadas_con_datos  # noqa: E402
from core.models import (AnalisisScott, CambioOperativo, Equipo, LecturaOperacion, LimitesControl, Linea,  # noqa: E402
                         MuestraCentrifuga, Planta, PuntoMuestreo, RegistroProduccion)

RUTA_FOTO = RAIZ / "data" / "regresion" / "ledesma.json"
DECIMALES = 9            # los números se comparan redondeados a 9 decimales (ruido de punto flotante afuera)


def normalizar(valor):
    """Valor comparable y guardable en JSON: números redondeados, fechas como texto, dicts y listas recorridos."""
    if isinstance(valor, dict):
        return {str(k): normalizar(v) for k, v in valor.items()}
    if isinstance(valor, (list, tuple)):
        return [normalizar(v) for v in valor]
    if hasattr(valor, "item") and not isinstance(valor, (str, bytes)):      # números de numpy
        valor = valor.item()
    if isinstance(valor, bool) or valor is None or isinstance(valor, (int, str)):
        return valor
    if isinstance(valor, float):
        return None if math.isnan(valor) else round(valor, DECIMALES)
    return str(valor)


def _exportador():
    ruta = RAIZ / "scripts" / "exportar_reunion.py"
    especificacion = importlib.util.spec_from_file_location("exportar_reunion", ruta)
    modulo = importlib.util.module_from_spec(especificacion)
    especificacion.loader.exec_module(modulo)
    return modulo


def _conteos(sesion, planta_id: int) -> dict:
    equipos = select(Equipo.id).join(Linea).where(Linea.planta_id == planta_id)
    puntos = select(PuntoMuestreo.id).where(PuntoMuestreo.equipo_id.in_(equipos))
    contar = lambda consulta: sesion.scalar(select(func.count()).select_from(consulta.subquery()))   # noqa: E731
    return {"analisis_scott": contar(select(AnalisisScott.id).where(AnalisisScott.punto_muestreo_id.in_(puntos))),
            "muestras_centrifuga": contar(select(MuestraCentrifuga.id).where(MuestraCentrifuga.equipo_id.in_(equipos))),
            "lecturas_operacion": contar(select(LecturaOperacion.id).where(LecturaOperacion.equipo_id.in_(equipos))),
            "registros_produccion": contar(select(RegistroProduccion.id).where(RegistroProduccion.planta_id == planta_id)),
            "cambios_operativos": contar(select(CambioOperativo.id).where(CambioOperativo.planta_id == planta_id))}


def _limites(sesion, planta_id: int) -> list[dict]:
    equipos = {e.id: e.codigo for e in sesion.scalars(select(Equipo).join(Linea).where(Linea.planta_id == planta_id))}
    filas = sesion.scalars(select(LimitesControl).where(LimitesControl.vigente.is_(True)).where(
        (LimitesControl.planta_id == planta_id) | LimitesControl.equipo_id.in_(list(equipos)))).all()
    return sorted(({"variable": l.variable, "ambito": equipos.get(l.equipo_id, "planta"), "fruta": l.fruta,
                    "tipo": l.tipo_carta, "base": f"{l.base_desde}–{l.base_hasta}", "n": l.n, "lc": l.lc,
                    "lcs": l.lcs, "lci": l.lci, "sigma": l.sigma, "sigma_dentro": l.sigma_dentro,
                    "reglas_alerta": l.reglas_alerta, "reglas_marca": l.reglas_marca} for l in filas),
                  key=lambda f: (f["variable"], f["ambito"], f["fruta"] or ""))


def foto(sesion, planta: Planta) -> dict:
    """Los números de la planta que no tienen que cambiar (ver el docstring del módulo), normalizados."""
    exportador = _exportador()
    with tempfile.TemporaryDirectory() as carpeta:
        exportador.exportar(sesion, planta, Path(carpeta), con_nombres=False, png=False, avisar=lambda *_: None)
        resumen = json.loads((Path(carpeta) / "resumen.json").read_text(encoding="utf-8"))
    tarjetas = {str(t): tarjetas_periodo(sesion, planta, desde, hasta)
                for t, (desde, hasta) in temporadas_con_datos(sesion, planta).items()}
    alertas = listar_alertas(sesion, planta.id, estados=None)
    return normalizar({
        "planta": planta.nombre, "resumen_reunion": resumen, "tarjetas_inicio": tarjetas,
        "limites_vigentes": _limites(sesion, planta.id),
        "alertas": {"total": len(alertas), "por_estado": alertas["estado"].value_counts().sort_index().to_dict(),
                    "por_variable": alertas["variable"].value_counts().sort_index().to_dict()},
        "conteos": _conteos(sesion, planta.id)})


def diferencias(guardada, actual, camino: str = "") -> list[str]:
    """Lista de diferencias "camino: antes → ahora" entre dos fotos (vacía si son iguales)."""
    if isinstance(guardada, dict) and isinstance(actual, dict):
        salida = []
        for clave in sorted(set(guardada) | set(actual)):
            if clave not in actual:
                salida.append(f"{camino}/{clave}: falta ahora")
            elif clave not in guardada:
                salida.append(f"{camino}/{clave}: nuevo ({actual[clave]!r})")
            else:
                salida += diferencias(guardada[clave], actual[clave], f"{camino}/{clave}")
        return salida
    if isinstance(guardada, list) and isinstance(actual, list) and len(guardada) == len(actual):
        return [d for k, (a, b) in enumerate(zip(guardada, actual)) for d in diferencias(a, b, f"{camino}[{k}]")]
    return [] if guardada == actual else [f"{camino}: {guardada!r} → {actual!r}"]


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="Foto de regresión de una planta.")
    parser.add_argument("--planta", default="LEDESMA")
    parser.add_argument("--guardar", action="store_true", help="guarda la foto (si no, compara contra la guardada)")
    parser.add_argument("--foto", default=str(RUTA_FOTO))
    args = parser.parse_args()
    with crear_sesion(crear_motor()) as sesion:
        planta = sesion.scalars(select(Planta).where(Planta.nombre == args.planta)).one()
        actual = foto(sesion, planta)
    ruta = Path(args.foto)
    if args.guardar:
        ruta.parent.mkdir(parents=True, exist_ok=True)
        ruta.write_text(json.dumps({"guardada": str(date.today()), "foto": actual}, ensure_ascii=False, indent=1),
                        encoding="utf-8")
        print(f"Foto guardada en {ruta}")
        return
    guardada = json.loads(ruta.read_text(encoding="utf-8"))["foto"]
    cambios = diferencias(guardada, actual)
    print("Sin diferencias." if not cambios else f"{len(cambios)} diferencias:\n" + "\n".join(cambios))
    sys.exit(1 if cambios else 0)


if __name__ == "__main__":
    main()
