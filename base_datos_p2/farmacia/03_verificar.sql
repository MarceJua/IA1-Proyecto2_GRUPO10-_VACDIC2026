-- Proyecto 2 · Robotín · Base de la farmacia · 03_verificar.sql
-- Comprueba que la base quedó bien cargada. Cada fila debe decir OK.
--   psql -U postgres -d farmacia -f 03_verificar.sql
SET client_encoding = 'UTF8';   -- los scripts están en UTF-8 (evita acentos dañados en Windows)
SELECT prueba, esperado, obtenido, CASE WHEN esperado = obtenido THEN 'OK' ELSE 'FALLA' END AS resultado
FROM (VALUES
  ('ventas',            '6100',  (SELECT count(*)::text FROM farmacia.venta)),
  ('detalle_venta',     '8862',  (SELECT count(*)::text FROM farmacia.detalle_venta)),
  ('clientes',          '120',   (SELECT count(*)::text FROM farmacia.cliente)),
  ('productos',         '19',    (SELECT count(*)::text FROM farmacia.producto)),
  ('enfermedades',      '12',    (SELECT count(*)::text FROM farmacia.enfermedad)),
  ('cliente 15',        'Peter Parker',    (SELECT nombre FROM farmacia.cliente WHERE cliente_id = 15)),
  ('cliente 27',        'Victor von Doom', (SELECT nombre FROM farmacia.cliente WHERE cliente_id = 27)),
  ('acentos',           'Ácido acetilsalicílico', (SELECT nombre FROM farmacia.producto WHERE producto_id = 2)),
  ('cuentas que inician sesión', '5',
     (SELECT count(*)::text FROM farmacia.usuario_app u
       WHERE u.hash_contrasena = public.crypt(CASE u.rol WHEN 'gerente' THEN 'Gerente2026!'
                                                         WHEN 'farmaceutico' THEN 'Farmacia2026!'
                                                         ELSE 'Cliente2026!' END, u.hash_contrasena))),
  ('contraseña incorrecta', '0',
     (SELECT count(*)::text FROM farmacia.usuario_app u
       WHERE u.usuario = 'cliente15' AND u.hash_contrasena = public.crypt('otra', u.hash_contrasena)))
) t(prueba, esperado, obtenido);
