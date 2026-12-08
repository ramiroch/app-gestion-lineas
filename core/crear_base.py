"""Crea las tablas de la base de datos, agrega las columnas nuevas de las que ya existen y hace opcionales las que
el modelo ahora acepta vacías.

Uso (desde la carpeta del proyecto):  python -m core.crear_base
Hacé una copia de data/app.db antes, por las dudas.
"""

from sqlalchemy import Engine, MetaData, inspect, text

from core.db import crear_motor, ruta_base
from core.models import Base


def crear_tablas(motor: Engine) -> None:
    """Crea todas las tablas definidas en core/models.py.

    Las tablas que ya existen no se modifican (no se borran datos).
    """
    Base.metadata.create_all(motor)


def agregar_columnas_nuevas(motor: Engine) -> list[str]:
    """Agrega a las tablas existentes las columnas de core/models.py que todavía no tienen.

    Usa ALTER TABLE … ADD COLUMN (SQL estándar: sirve en SQLite y en PostgreSQL). Solo agrega
    columnas opcionales: quedan vacías en las filas que ya estaban. Devuelve "tabla.columna" de
    cada columna agregada. Da error si falta una columna obligatoria (esa necesita un valor).
    """
    inspector = inspect(motor)
    existentes = set(inspector.get_table_names())
    nuevas = []
    for tabla in Base.metadata.sorted_tables:
        if tabla.name not in existentes:
            continue
        en_base = {columna["name"] for columna in inspector.get_columns(tabla.name)}
        for columna in tabla.columns:
            if columna.name in en_base:
                continue
            if not columna.nullable:
                raise ValueError(f'La columna obligatoria "{tabla.name}.{columna.name}" no está en la base: '
                                 "no se puede agregar sola (las filas existentes no tendrían valor).")
            nuevas.append(columna)
    with motor.begin() as conexion:
        for columna in nuevas:
            tipo = columna.type.compile(dialect=motor.dialect)
            conexion.execute(text(f"ALTER TABLE {columna.table.name} ADD COLUMN {columna.name} {tipo}"))
    return [f"{columna.table.name}.{columna.name}" for columna in nuevas]


def columnas_a_hacer_opcionales(motor: Engine) -> dict[str, list[str]]:
    """{tabla: [columnas]} de las tablas existentes que en la base son obligatorias (NOT NULL) y en core/models.py
    ahora aceptan vacío (por ejemplo, los crudos de AnalisisScott cuando la planta manda el valor reportado)."""
    inspector = inspect(motor)
    existentes = set(inspector.get_table_names())
    resultado = {}
    for tabla in Base.metadata.sorted_tables:
        if tabla.name not in existentes:
            continue
        en_base = {c["name"]: c["nullable"] for c in inspector.get_columns(tabla.name)}
        columnas = [c.name for c in tabla.columns if c.nullable and not c.primary_key and en_base.get(c.name) is False]
        if columnas:
            resultado[tabla.name] = columnas
    return resultado


def hacer_opcionales(motor: Engine) -> list[str]:
    """Hace opcionales en la base las columnas de columnas_a_hacer_opcionales(), sin perder datos.

    PostgreSQL: ALTER TABLE … ALTER COLUMN … DROP NOT NULL. SQLite no tiene esa instrucción: se crea la tabla con la
    definición de core/models.py con otro nombre, se copian las filas (columnas en común), se borra la vieja y se
    renombra la nueva (todo en una transacción). Devuelve "tabla.columna" de cada columna cambiada.
    """
    cambios = columnas_a_hacer_opcionales(motor)
    with motor.begin() as conexion:
        for nombre, columnas in cambios.items():
            if motor.dialect.name != "sqlite":
                for columna in columnas:
                    conexion.execute(text(f"ALTER TABLE {nombre} ALTER COLUMN {columna} DROP NOT NULL"))
                continue
            tabla = Base.metadata.tables[nombre]
            en_base = {c["name"] for c in inspect(conexion).get_columns(nombre)}
            comunes = ", ".join(c.name for c in tabla.columns if c.name in en_base)
            definiciones = MetaData()       # con las demás tablas, para que las claves foráneas encuentren su tabla
            for otra in Base.metadata.sorted_tables:
                if otra.name != nombre:
                    otra.to_metadata(definiciones)
            nueva = tabla.to_metadata(definiciones, name=f"{nombre}__nueva")
            nueva.create(conexion)
            conexion.execute(text(f"INSERT INTO {nombre}__nueva ({comunes}) SELECT {comunes} FROM {nombre}"))
            conexion.execute(text(f"DROP TABLE {nombre}"))
            conexion.execute(text(f"ALTER TABLE {nombre}__nueva RENAME TO {nombre}"))
    return [f"{tabla}.{columna}" for tabla, columnas in cambios.items() for columna in columnas]


if __name__ == "__main__":
    motor = crear_motor()
    agregadas = agregar_columnas_nuevas(motor)
    opcionales = hacer_opcionales(motor)
    crear_tablas(motor)
    print(f"Tablas creadas en {ruta_base()}")
    print(f"Columnas agregadas: {', '.join(agregadas)}" if agregadas else "No había columnas nuevas.")
    print(f"Columnas que ahora aceptan vacío: {', '.join(opcionales)}" if opcionales else
          "No había columnas para hacer opcionales.")
