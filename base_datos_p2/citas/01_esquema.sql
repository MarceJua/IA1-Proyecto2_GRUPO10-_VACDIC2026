-- Proyecto 2 · Robotín · Base de Citas · 01_esquema.sql
-- Tablas de servicios, horarios y citas (computadora del integrante 3).
-- Esta base no tiene llaves foráneas a la base de la farmacia: el cliente y la sucursal
-- se identifican con los ids que trae el token firmado por Robotín.
--   psql -U postgres -d citas -f 01_esquema.sql
--
-- Este script crea solo las tablas. El usuario robotin_citas, la restricción que evita
-- citas traslapadas y la seguridad por filas los escribe el grupo en su citas.sql.
SET client_encoding = 'UTF8';   -- los scripts están en UTF-8 (evita acentos dañados en Windows)

BEGIN;
DROP SCHEMA IF EXISTS agenda CASCADE;
CREATE SCHEMA agenda;
SET search_path = agenda, public;

CREATE TABLE servicio (
  servicio_id   text PRIMARY KEY,                 -- vacunacion, presion, asesoria...
  nombre        text NOT NULL,
  duracion_min  int  NOT NULL CHECK (duracion_min BETWEEN 5 AND 240),
  plazo_cancelacion_horas int NOT NULL DEFAULT 2 CHECK (plazo_cancelacion_horas >= 0)
);

CREATE TABLE horario_atencion (
  servicio_id      text NOT NULL REFERENCES servicio,
  sucursal_id      int  NOT NULL,                 -- id de la sucursal en la base de la farmacia
  sucursal_nombre  text NOT NULL,
  dia_semana       int  NOT NULL CHECK (dia_semana BETWEEN 1 AND 7),   -- 1 = lunes (ISO)
  hora_inicio      time NOT NULL,
  hora_fin         time NOT NULL CHECK (hora_fin > hora_inicio),
  calendario_google text NOT NULL,                -- id del calendario de la sucursal
  PRIMARY KEY (servicio_id, sucursal_id, dia_semana, hora_inicio)
);

CREATE TABLE cita (
  cita_id          bigserial PRIMARY KEY,
  cliente_id       int  NOT NULL,                 -- id del cliente que trae el token (sin llave foránea)
  sucursal_id      int  NOT NULL,
  servicio_id      text NOT NULL REFERENCES servicio,
  inicio           timestamptz NOT NULL,
  fin              timestamptz NOT NULL,
  estado           text NOT NULL DEFAULT 'activa' CHECK (estado IN ('activa', 'cancelada')),
  asistio          boolean,
  google_event_id  text UNIQUE,
  creada_en        timestamptz NOT NULL DEFAULT now(),
  creada_por       text NOT NULL CHECK (creada_por IN ('cliente', 'farmaceutico')),
  CHECK (fin > inicio)
);
CREATE INDEX ON cita (cliente_id, inicio);
COMMIT;
