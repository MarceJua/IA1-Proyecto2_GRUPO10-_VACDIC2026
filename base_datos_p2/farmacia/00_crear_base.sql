-- Proyecto 2 · Robotín · Laboratorio IA 1 · Diciembre 2026
-- 00_crear_base.sql: crea la base de la farmacia (computadora del integrante 2). Ejecutar como superusuario:
--   psql -U postgres -f 00_crear_base.sql
SET client_encoding = 'UTF8';   -- los scripts están en UTF-8 (evita acentos dañados en Windows)
DROP DATABASE IF EXISTS farmacia;
CREATE DATABASE farmacia ENCODING 'UTF8' TEMPLATE template0;
