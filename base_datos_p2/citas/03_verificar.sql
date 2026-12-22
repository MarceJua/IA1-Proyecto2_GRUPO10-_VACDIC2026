-- Proyecto 2 · Robotín · Base de Citas · 03_verificar.sql
-- Comprueba que la base quedó bien cargada. Cada fila debe decir OK.
--   psql -U postgres -d citas -f 03_verificar.sql
SET client_encoding = 'UTF8';   -- los scripts están en UTF-8 (evita acentos dañados en Windows)
SELECT prueba, esperado, obtenido, CASE WHEN esperado = obtenido THEN 'OK' ELSE 'FALLA' END AS resultado
FROM (VALUES
  ('servicios',  '4',  (SELECT count(*)::text FROM agenda.servicio)),
  ('horarios',   '84', (SELECT count(*)::text FROM agenda.horario_atencion)),
  ('citas',      '0',  (SELECT count(*)::text FROM agenda.cita)),
  ('acentos',    'Vacunación', (SELECT nombre FROM agenda.servicio WHERE servicio_id = 'vacunacion'))
) t(prueba, esperado, obtenido);
