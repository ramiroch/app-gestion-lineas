"""Pruebas de core/crear_base.py: columnas nuevas y columnas que pasan a aceptar vacío, sin perder datos."""

from sqlalchemy import Column, Float, Integer, MetaData, String, Table, create_engine, inspect, text

from core.crear_base import agregar_columnas_nuevas, columnas_a_hacer_opcionales, crear_tablas, hacer_opcionales


def _base_vieja(tmp_path):
    """Una base con la tabla analisis_scott como era antes (crudos obligatorios, sin valor_reportado) y una fila."""
    motor = create_engine(f"sqlite:///{tmp_path / 'vieja.db'}")
    vieja = MetaData()
    Table("analisis_scott", vieja, Column("id", Integer, primary_key=True),
          Column("punto_muestreo_id", Integer, nullable=False), Column("fecha_hora", String, nullable=False),
          Column("proceso_id", Integer, nullable=False), Column("analista", String(100), nullable=False),
          Column("peso_muestra_g", Float, nullable=False), Column("vol_ml", Float, nullable=False),
          Column("blanco_ml", Float, nullable=False), Column("normalidad", Float, nullable=False),
          Column("cargado_por", String(100), nullable=False), Column("cargado_en", String, nullable=False))
    vieja.create_all(motor)
    with motor.begin() as conexion:
        conexion.execute(text("INSERT INTO analisis_scott VALUES (1, 7, '2026-07-01 06:10:00', 3, 'Ana', 20.0, 1.5, "
                              "0.2, 0.1, 'prueba', '2026-07-01 06:15:00')"))
    return motor


def test_crudos_pasan_a_opcionales_sin_perder_datos(tmp_path):
    motor = _base_vieja(tmp_path)
    assert "valor_reportado" in [c for c in agregar_columnas_nuevas(motor) if c.startswith("analisis_scott.")
                                 for c in [c.split(".")[1]]]
    assert set(columnas_a_hacer_opcionales(motor)["analisis_scott"]) == {
        "analista", "peso_muestra_g", "vol_ml", "blanco_ml", "normalidad"}
    assert len(hacer_opcionales(motor)) == 5
    crear_tablas(motor)
    columnas = {c["name"]: c["nullable"] for c in inspect(motor).get_columns("analisis_scott")}
    assert columnas["vol_ml"] and columnas["analista"] and not columnas["punto_muestreo_id"]
    with motor.connect() as conexion:
        fila = conexion.execute(text("SELECT analista, vol_ml, valor_reportado FROM analisis_scott")).one()
    assert tuple(fila) == ("Ana", 1.5, None)
    assert columnas_a_hacer_opcionales(motor) == {} and hacer_opcionales(motor) == []     # se puede correr de nuevo
    with motor.begin() as conexion:                                                          # y acepta un reportado
        conexion.execute(text("INSERT INTO analisis_scott (punto_muestreo_id, fecha_hora, proceso_id, valor_reportado, "
                              "cargado_por, cargado_en) VALUES (8, '2026-07-01 06:10:00', 3, 5.4, 'imp', 'x')"))
