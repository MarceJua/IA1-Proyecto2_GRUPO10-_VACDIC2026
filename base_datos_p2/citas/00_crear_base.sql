-- Proyecto 2 · Robotín · Base de Citas
-- 00_crear_base.sql: crea la base de Citas (computadora del integrante 3). Ejecutar como superusuario:
--   psql -U postgres -f 00_crear_base.sql
SET client_encoding = 'UTF8';   -- los scripts están en UTF-8 (evita acentos dañados en Windows)
DROP DATABASE IF EXISTS citas;
CREATE DATABASE citas ENCODING 'UTF8' TEMPLATE template0;
