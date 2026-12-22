-- Proyecto 2 · Robotín · 01_esquema.sql
-- Esquema de la farmacia. Ejecutar como dueño de la base:
--   psql -U postgres -d farmacia -f 01_esquema.sql
SET client_encoding = 'UTF8';   -- los scripts están en UTF-8 (evita acentos dañados en Windows)
BEGIN;
CREATE EXTENSION IF NOT EXISTS pgcrypto WITH SCHEMA public;   -- hash bcrypt de las contraseñas (crypt / gen_salt)

DROP SCHEMA IF EXISTS farmacia CASCADE;
CREATE SCHEMA farmacia;
SET search_path = farmacia, public;

CREATE TABLE laboratorio (
  laboratorio_id  serial PRIMARY KEY,
  nombre          text NOT NULL UNIQUE,
  tipo            text NOT NULL CHECK (tipo IN ('marca', 'generico'))
);

CREATE TABLE producto (
  producto_id      serial PRIMARY KEY,
  nombre           text NOT NULL,
  principio_activo text NOT NULL,
  laboratorio_id   int  NOT NULL REFERENCES laboratorio,
  presentacion     text NOT NULL,
  categoria        text NOT NULL,
  precio_venta     numeric(10,2) NOT NULL CHECK (precio_venta > 0),
  costo            numeric(10,2) NOT NULL CHECK (costo > 0),
  requiere_receta  boolean NOT NULL DEFAULT false,
  UNIQUE (nombre, presentacion)
);

CREATE TABLE sucursal (
  sucursal_id     serial PRIMARY KEY,
  nombre          text NOT NULL UNIQUE,
  region          text NOT NULL,
  fecha_apertura  date NOT NULL,
  estado          text NOT NULL DEFAULT 'abierta' CHECK (estado IN ('abierta', 'cerrada'))
);

-- Existencias por producto y sucursal a lo largo del tiempo (una foto semanal).
CREATE TABLE inventario (
  inventario_id  bigserial PRIMARY KEY,
  producto_id    int  NOT NULL REFERENCES producto,
  sucursal_id    int  NOT NULL REFERENCES sucursal,
  fecha          date NOT NULL,
  existencias    int  NOT NULL CHECK (existencias >= 0),
  UNIQUE (producto_id, sucursal_id, fecha)
);

CREATE TABLE cliente (
  cliente_id        serial PRIMARY KEY,
  nombre            text NOT NULL,
  genero            text CHECK (genero IN ('F', 'M', 'O')),
  fecha_nacimiento  date,
  correo            text UNIQUE,
  municipio         text,
  afiliado_lealtad  boolean NOT NULL DEFAULT false,
  fecha_registro    date NOT NULL
);

CREATE TABLE venta (
  venta_id     bigserial PRIMARY KEY,
  fecha        timestamp NOT NULL,
  sucursal_id  int NOT NULL REFERENCES sucursal,
  cliente_id   int REFERENCES cliente,            -- NULL: cliente no identificado
  total        numeric(12,2) NOT NULL DEFAULT 0
);

CREATE TABLE detalle_venta (
  detalle_id       bigserial PRIMARY KEY,
  venta_id         bigint NOT NULL REFERENCES venta ON DELETE CASCADE,
  producto_id      int    NOT NULL REFERENCES producto,
  cantidad         int    NOT NULL CHECK (cantidad > 0),
  precio_unitario  numeric(10,2) NOT NULL,
  descuento        numeric(5,2)  NOT NULL DEFAULT 0 CHECK (descuento BETWEEN 0 AND 100)  -- porcentaje
);

CREATE TABLE evento_sucursal (
  evento_id     serial PRIMARY KEY,
  sucursal_id   int  NOT NULL REFERENCES sucursal,
  tipo          text NOT NULL CHECK (tipo IN ('apertura', 'cierre_temporal', 'remodelacion', 'cambio_horario')),
  fecha_inicio  date NOT NULL,
  fecha_fin     date,
  descripcion   text
);

CREATE TABLE abastecimiento (
  abastecimiento_id   serial PRIMARY KEY,
  laboratorio_id      int  NOT NULL REFERENCES laboratorio,
  producto_id         int  NOT NULL REFERENCES producto,
  sucursal_id         int  NOT NULL REFERENCES sucursal,
  fecha_pedido        date NOT NULL,
  fecha_entrega       date,
  cantidad_pedida     int  NOT NULL CHECK (cantidad_pedida > 0),
  cantidad_entregada  int  NOT NULL DEFAULT 0 CHECK (cantidad_entregada >= 0),
  estado              text NOT NULL CHECK (estado IN ('entregado', 'parcial', 'no_surtido'))
);

CREATE TABLE promocion (
  promocion_id   serial PRIMARY KEY,
  nombre         text NOT NULL,
  producto_id    int REFERENCES producto,      -- NULL si aplica a una categoría
  categoria      text,                          -- NULL si aplica a un producto
  sucursal_id    int REFERENCES sucursal,       -- NULL: todas las sucursales
  fecha_inicio   date NOT NULL,
  fecha_fin      date NOT NULL,
  descuento_pct  numeric(5,2) NOT NULL CHECK (descuento_pct > 0 AND descuento_pct < 100),
  CHECK (producto_id IS NOT NULL OR categoria IS NOT NULL),
  CHECK (fecha_fin >= fecha_inicio)
);

CREATE TABLE reporte_epidemiologico (
  reporte_id    serial PRIMARY KEY,
  region        text NOT NULL,
  semana_inicio date NOT NULL,
  casos_ira     int  NOT NULL CHECK (casos_ira >= 0),   -- infecciones respiratorias agudas
  UNIQUE (region, semana_inicio)
);

-- Enfermedades (comunes y ficticias del universo Marvel) y qué productos se indican para cada una.
CREATE TABLE enfermedad (
  enfermedad_id  serial PRIMARY KEY,
  nombre         text NOT NULL UNIQUE,
  origen         text NOT NULL CHECK (origen IN ('comun', 'ficticia')),
  sintomas       text NOT NULL,
  gravedad       text NOT NULL CHECK (gravedad IN ('leve', 'moderada', 'grave'))
);

CREATE TABLE producto_enfermedad (
  producto_id    int NOT NULL REFERENCES producto,
  enfermedad_id  int NOT NULL REFERENCES enfermedad,
  PRIMARY KEY (producto_id, enfermedad_id)
);

-- Cuentas de Robotín. La contraseña se guarda con bcrypt (crypt + gen_salt('bf')).
CREATE TABLE usuario_app (
  usuario_id       serial PRIMARY KEY,
  usuario          text NOT NULL UNIQUE,
  hash_contrasena  text NOT NULL,
  rol              text NOT NULL CHECK (rol IN ('cliente', 'farmaceutico', 'gerente')),
  cliente_id       int REFERENCES cliente,
  sucursal_id      int REFERENCES sucursal,
  CHECK ((rol = 'cliente') = (cliente_id IS NOT NULL)),
  CHECK (rol <> 'farmaceutico' OR sucursal_id IS NOT NULL)
);

CREATE INDEX ON venta (fecha);
CREATE INDEX ON venta (cliente_id);
CREATE INDEX ON venta (sucursal_id, fecha);
CREATE INDEX ON detalle_venta (venta_id);
CREATE INDEX ON detalle_venta (producto_id);
CREATE INDEX ON inventario (producto_id, sucursal_id, fecha DESC);
COMMIT;
