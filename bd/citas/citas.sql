-- ============================================================================
-- Base de Datos de Citas - Proyecto 2: Robotín (Integrante 3)
-- ============================================================================

-- 1. Extensión necesaria para combinar igualdad (=) y traslape de rangos (&&)
CREATE EXTENSION IF NOT EXISTS btree_gist;

-- 2. Crear usuario de aplicación (no es dueño de tablas ni superusuario)
DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'robotin_citas') THEN
        CREATE ROLE robotin_citas LOGIN PASSWORD 'citas_dev_pass';
    END IF;
END
$$;

-- 3. Tablas
CREATE TABLE IF NOT EXISTS servicio (
    id SERIAL PRIMARY KEY,
    nombre TEXT NOT NULL UNIQUE,
    duracion_minutos INTEGER NOT NULL CHECK (duracion_minutos > 0),
    descripcion TEXT
);

CREATE TABLE IF NOT EXISTS horario_atencion (
    id SERIAL PRIMARY KEY,
    servicio_id INTEGER NOT NULL REFERENCES servicio(id) ON DELETE CASCADE,
    sucursal_id INTEGER NOT NULL,
    sucursal_nombre TEXT NOT NULL,
    -- 0 = Domingo, 1 = Lunes, ..., 6 = Sábado (estándar EXTRACT(DOW))
    dia_semana INTEGER NOT NULL CHECK (dia_semana BETWEEN 0 AND 6),
    hora_inicio TIME NOT NULL,
    hora_fin TIME NOT NULL,
    CHECK (hora_fin > hora_inicio),
    UNIQUE (servicio_id, sucursal_id, dia_semana, hora_inicio, hora_fin)
);

CREATE TABLE IF NOT EXISTS cita (
    id SERIAL PRIMARY KEY,
    cliente_id INTEGER NOT NULL,
    servicio_id INTEGER NOT NULL REFERENCES servicio(id),
    sucursal_id INTEGER NOT NULL,
    inicio TIMESTAMPTZ NOT NULL,
    fin TIMESTAMPTZ NOT NULL,
    estado TEXT NOT NULL DEFAULT 'confirmada'
        CHECK (estado IN ('confirmada', 'cancelada')),
    asistio BOOLEAN,
    google_event_id TEXT,
    creada_en TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    CHECK (fin > inicio),
    -- Restricción de exclusión: impide dos citas activas traslapadas en la misma sucursal
    CONSTRAINT no_doble_reserva EXCLUDE USING gist (
        sucursal_id WITH =,
        tstzrange(inicio, fin, '[)') WITH &&
    ) WHERE (estado = 'confirmada')
);

-- 4. Permisos de tabla para robotin_citas (solo lo estrictamente necesario)
REVOKE ALL ON ALL TABLES IN SCHEMA public FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO robotin_citas;
GRANT SELECT ON servicio, horario_atencion TO robotin_citas;
GRANT SELECT, INSERT, UPDATE ON cita TO robotin_citas;
GRANT USAGE, SELECT ON SEQUENCE cita_id_seq TO robotin_citas;

-- 5. Seguridad por Filas (Row-Level Security) en la tabla cita
ALTER TABLE cita ENABLE ROW LEVEL SECURITY;
ALTER TABLE cita FORCE ROW LEVEL SECURITY;

-- 5.1 Rol CLIENTE: solo lee, inserta y cancela (update) sus propias citas
CREATE POLICY cliente_select_propias ON cita
    FOR SELECT
    TO robotin_citas
    USING (
        current_setting('app.rol', true) = 'cliente'
        AND cliente_id = NULLIF(current_setting('app.cliente_id', true), '')::INTEGER
    );

CREATE POLICY cliente_insert_propias ON cita
    FOR INSERT
    TO robotin_citas
    WITH CHECK (
        current_setting('app.rol', true) = 'cliente'
        AND cliente_id = NULLIF(current_setting('app.cliente_id', true), '')::INTEGER
    );

CREATE POLICY cliente_update_propias ON cita
    FOR UPDATE
    TO robotin_citas
    USING (
        current_setting('app.rol', true) = 'cliente'
        AND cliente_id = NULLIF(current_setting('app.cliente_id', true), '')::INTEGER
    )
    WITH CHECK (
        current_setting('app.rol', true) = 'cliente'
        AND cliente_id = NULLIF(current_setting('app.cliente_id', true), '')::INTEGER
    );

-- 5.2 Rol FARMACÉUTICO: lee, agenda y actualiza citas únicamente de su sucursal
CREATE POLICY farmaceutico_select_sucursal ON cita
    FOR SELECT
    TO robotin_citas
    USING (
        current_setting('app.rol', true) = 'farmaceutico'
        AND sucursal_id = NULLIF(current_setting('app.sucursal_id', true), '')::INTEGER
    );

CREATE POLICY farmaceutico_insert_sucursal ON cita
    FOR INSERT
    TO robotin_citas
    WITH CHECK (
        current_setting('app.rol', true) = 'farmaceutico'
        AND sucursal_id = NULLIF(current_setting('app.sucursal_id', true), '')::INTEGER
    );

CREATE POLICY farmaceutico_update_sucursal ON cita
    FOR UPDATE
    TO robotin_citas
    USING (
        current_setting('app.rol', true) = 'farmaceutico'
        AND sucursal_id = NULLIF(current_setting('app.sucursal_id', true), '')::INTEGER
    )
    WITH CHECK (
        current_setting('app.rol', true) = 'farmaceutico'
        AND sucursal_id = NULLIF(current_setting('app.sucursal_id', true), '')::INTEGER
    );

-- 5.3 Rol GERENTE: solo lectura de todas las sucursales (sin INSERT ni UPDATE)
CREATE POLICY gerente_select_todas ON cita
    FOR SELECT
    TO robotin_citas
    USING (
        current_setting('app.rol', true) = 'gerente'
    );

-- 6. Datos semilla de servicios y horarios (al menos 2 sucursales)
INSERT INTO servicio (nombre, duracion_minutos, descripcion) VALUES
    ('Vacunación', 30, 'Aplicación de vacunas de temporada y esquema básico'),
    ('Toma de presión', 15, 'Medición de presión arterial y registro básico'),
    ('Asesoría farmacéutica', 30, 'Revisión de medicamentos y orientación de uso')
ON CONFLICT (nombre) DO NOTHING;

-- Horarios Lunes (1) a Sábado (6) de 08:00 a 17:00 para Sucursales 1 y 2
INSERT INTO horario_atencion (servicio_id, sucursal_id, sucursal_nombre, dia_semana, hora_inicio, hora_fin)
SELECT s.id, suc.id, suc.nombre, d.dia, TIME '08:00', TIME '17:00'
FROM servicio s
CROSS JOIN (VALUES (1, 'Sucursal Zona 10'), (2, 'Sucursal Zona 7')) AS suc(id, nombre)
CROSS JOIN generate_series(1, 6) AS d(dia)
ON CONFLICT DO NOTHING;
