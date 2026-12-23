-- ============================================================================
-- Base de la Farmacia - roles.sql - Proyecto 2: Robotín (Integrante 2)
-- Capa 3 de seguridad: usuarios por rol, vistas y GRANT/REVOKE (solo lectura).
--
-- Ejecutar DESPUÉS de base_datos_p2/farmacia/01_esquema.sql y 02_datos_ejemplo.sql,
-- como superusuario/dueño de la base (el dueño de las tablas es postgres):
--   psql -U postgres -d farmacia -v ON_ERROR_STOP=1 -f bd/farmacia/roles.sql
-- Es idempotente: se puede volver a ejecutar (también tras recargar el esquema).
--
-- Matriz de permisos:
--   robotin_cliente       -> solo v_catalogo_publico
--   robotin_farmaceutico  -> v_catalogo_completo, v_inventario_actual y tablas
--                            clínicas/no sensibles (sin ventas, clientes ni costos)
--   robotin_gerente       -> todo en solo lectura (excepto usuario_app)
--   robotin_auth          -> solo usuario_app (inicio de sesión de Robotín)
-- Ningún rol es dueño de objetos ni superusuario. Contraseñas de desarrollo:
-- cámbielas con ALTER ROLE antes de abrir el puerto a la red del grupo.
-- ============================================================================
SET client_encoding = 'UTF8';

-- 1. Usuarios (LOGIN, sin privilegios especiales)
DO $$
DECLARE
  r record;
BEGIN
  FOR r IN SELECT * FROM (VALUES
      ('robotin_cliente',      'cliente_dev_pass'),
      ('robotin_farmaceutico', 'farmaceutico_dev_pass'),
      ('robotin_gerente',      'gerente_dev_pass'),
      ('robotin_auth',         'auth_dev_pass')
    ) AS t(rol, pass)
  LOOP
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = r.rol) THEN
      EXECUTE format('CREATE ROLE %I LOGIN PASSWORD %L', r.rol, r.pass);
    END IF;
    EXECUTE format('ALTER ROLE %I NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS', r.rol);
    -- Defensa en profundidad: sesiones de solo lectura, con tiempo máximo y esquema por defecto
    EXECUTE format('ALTER ROLE %I SET default_transaction_read_only = on', r.rol);
    EXECUTE format('ALTER ROLE %I SET statement_timeout = ''5s''', r.rol);
    EXECUTE format('ALTER ROLE %I SET search_path = farmacia, public', r.rol);
  END LOOP;
END
$$;

-- 2. Vistas (las crea el dueño; los roles solo reciben SELECT sobre ellas)
SET search_path = farmacia, public;

-- Catálogo público: producto, presentación, precio y disponibilidad (sí/no).
-- No expone costo, existencias exactas ni si requiere receta.
CREATE OR REPLACE VIEW v_catalogo_publico AS
SELECT p.producto_id,
       p.nombre,
       p.presentacion,
       p.precio_venta,
       EXISTS (
         SELECT 1
           FROM (SELECT DISTINCT ON (i.sucursal_id) i.existencias
                   FROM inventario i
                  WHERE i.producto_id = p.producto_id
                  ORDER BY i.sucursal_id, i.fecha DESC) ult
          WHERE ult.existencias > 0
       ) AS disponible
  FROM producto p;
COMMENT ON VIEW v_catalogo_publico IS 'Catálogo público: producto, presentación, precio de venta y disponibilidad (sí/no).';

-- Catálogo completo para el farmacéutico: incluye principio activo, laboratorio y receta, sin costo.
CREATE OR REPLACE VIEW v_catalogo_completo AS
SELECT p.producto_id,
       p.nombre,
       p.principio_activo,
       l.nombre AS laboratorio,
       l.tipo   AS tipo_laboratorio,
       p.presentacion,
       p.categoria,
       p.precio_venta,
       p.requiere_receta
  FROM producto p
  JOIN laboratorio l USING (laboratorio_id);
COMMENT ON VIEW v_catalogo_completo IS 'Catálogo completo (sin costo): principio activo, laboratorio, categoría, precio y receta.';

-- Inventario más reciente por producto y sucursal.
CREATE OR REPLACE VIEW v_inventario_actual AS
SELECT DISTINCT ON (i.producto_id, i.sucursal_id)
       i.producto_id,
       p.nombre AS producto,
       i.sucursal_id,
       s.nombre AS sucursal,
       i.existencias,
       i.fecha
  FROM inventario i
  JOIN producto p USING (producto_id)
  JOIN sucursal s USING (sucursal_id)
 ORDER BY i.producto_id, i.sucursal_id, i.fecha DESC;
COMMENT ON VIEW v_inventario_actual IS 'Existencias más recientes por producto y sucursal.';

-- 3. Cerrar todo y conceder solo lo necesario
DO $$
BEGIN
  EXECUTE format('REVOKE ALL ON DATABASE %I FROM PUBLIC', current_database());
  EXECUTE format('GRANT CONNECT ON DATABASE %I TO robotin_cliente, robotin_farmaceutico, robotin_gerente, robotin_auth', current_database());
END
$$;

REVOKE ALL ON SCHEMA farmacia FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA farmacia FROM PUBLIC;
REVOKE ALL ON ALL SEQUENCES IN SCHEMA farmacia FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA farmacia
  FROM robotin_cliente, robotin_farmaceutico, robotin_gerente, robotin_auth;
REVOKE ALL ON ALL SEQUENCES IN SCHEMA farmacia
  FROM robotin_cliente, robotin_farmaceutico, robotin_gerente, robotin_auth;
REVOKE CREATE ON SCHEMA public FROM PUBLIC;

GRANT USAGE ON SCHEMA farmacia
  TO robotin_cliente, robotin_farmaceutico, robotin_gerente, robotin_auth;

-- Cliente: solo el catálogo público
GRANT SELECT ON v_catalogo_publico TO robotin_cliente;

-- Farmacéutico: catálogo completo, inventario y datos clínicos; sin ventas, clientes ni costos
GRANT SELECT ON v_catalogo_publico, v_catalogo_completo, v_inventario_actual
  TO robotin_farmaceutico;
GRANT SELECT ON sucursal, enfermedad, producto_enfermedad
  TO robotin_farmaceutico;

-- Gerente: todo en solo lectura, salvo las cuentas de Robotín (hash de contraseñas)
GRANT SELECT ON
  laboratorio, producto, sucursal, inventario, cliente, venta, detalle_venta,
  evento_sucursal, abastecimiento, promocion, reporte_epidemiologico,
  enfermedad, producto_enfermedad,
  v_catalogo_publico, v_catalogo_completo, v_inventario_actual
  TO robotin_gerente;

-- Inicio de sesión de Robotín: solo la tabla de cuentas
GRANT SELECT ON usuario_app TO robotin_auth;
