"""Qué análisis aplican a cada planta, según sus datos y sus parámetros (un único punto: las páginas no preguntan por
el nombre de la planta).

aplicabilidad() devuelve, por análisis, None si aplica o el motivo (texto para la pantalla) si no aplica. Ejemplo:
SMNI manda el resultado del laboratorio (sin mL ni gramos), no tiene PLC, no mide °Brix ni jugo concentrado y trabaja
en dos turnos: esas vistas se ocultan con su aviso.
"""

from sqlalchemy import exists, select
from sqlalchemy.orm import Session

from core.models import (AnalisisScott, Equipo, LecturaPLC, Linea, ParadaPlanta, Planta, PuntoMuestreo,
                         RegistroProduccion, Turno)

TITULACION = "titulacion"        # vistas de la titulación del laboratorio (gramaje, mL, dígitos, normalidad…)
PLC = "plc"                      # datos del PLC de los eBOE
JUGO = "jugo"                    # jugo concentrado (rendimiento de jugo, balance aceite–jugo)
BRIX = "brix"                    # °Brix de la emulsión (zonas °Brix–pH)
ANALISTA = "analista"            # quién analizó cada muestra (análisis por químico)
TURNO_T = "turno_t"              # el turno T (brecha del turno T)
PARADAS = "paradas"              # paradas de planta (hoja DT de SMNI)

MOTIVOS = {
    TITULACION: "No aplica a esta planta: el laboratorio manda el resultado (kg/MT o %), sin gramos, mL ni normalidad.",
    PLC: "No aplica a esta planta: no hay datos del PLC de los eBOE.",
    JUGO: "No aplica a esta planta: no hay jugo concentrado en el registro de producción.",
    BRIX: "No aplica a esta planta: no se mide el °Brix de la emulsión.",
    ANALISTA: "No aplica a esta planta: el laboratorio no registra quién analizó cada muestra.",
    TURNO_T: "No aplica a esta planta: no tiene turno T.",
    PARADAS: "No hay paradas cargadas para esta planta.",
}


def _scott(planta_id: int):
    """Condición: análisis de los eBOE de la planta (para usar con exists)."""
    return (select(AnalisisScott.id).join(AnalisisScott.punto_muestreo).join(PuntoMuestreo.equipo)
            .join(Equipo.linea).where(Linea.planta_id == planta_id))


def aplicabilidad(sesion: Session, planta_id: int) -> dict[str, str | None]:
    """{análisis: None si aplica, o el motivo si no} para TITULACION, PLC, JUGO, BRIX, ANALISTA, TURNO_T y PARADAS.

    Se decide por los datos cargados: alguna muestra titulada (con mL), alguna lectura del PLC, algún turno con jugo
    concentrado, alguna emulsión con °Brix, algún análisis con analista, un turno llamado "T" y alguna parada.
    """
    def hay(consulta) -> bool:
        return bool(sesion.scalar(select(exists(consulta))))

    base = _scott(planta_id)
    tiene = {
        TITULACION: hay(base.where(AnalisisScott.vol_ml.is_not(None))),
        PLC: hay(select(LecturaPLC.id).join(Equipo, LecturaPLC.equipo_id == Equipo.id)
                 .join(Linea, Equipo.linea_id == Linea.id).where(Linea.planta_id == planta_id)),
        JUGO: hay(select(RegistroProduccion.id).where(RegistroProduccion.planta_id == planta_id,
                                                      RegistroProduccion.jugo_conc_kg.is_not(None))),
        BRIX: hay(base.where(AnalisisScott.brix.is_not(None))),
        ANALISTA: hay(base.where(AnalisisScott.analista.is_not(None))),
        TURNO_T: hay(select(Turno.id).where(Turno.planta_id == planta_id, Turno.nombre == "T")),
        PARADAS: hay(select(ParadaPlanta.id).where(ParadaPlanta.planta_id == planta_id)),
    }
    if sesion.get(Planta, planta_id) is None:
        raise ValueError(f"No existe la planta {planta_id}.")
    return {clave: None if si else MOTIVOS[clave] for clave, si in tiene.items()}
