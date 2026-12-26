-- Proyecto 2 · Robotín · Base de Citas · 02_datos_ejemplo.sql
-- Servicios y horarios de ejemplo. Los ids de sucursal coinciden con la base de la farmacia
-- (1 Zona 1, 2 Zona 10, 3 Quetzaltenango, 4 Escuintla). Reemplace los ids de calendario por los suyos.
--   psql -U postgres -d citas -f 02_datos_ejemplo.sql
SET client_encoding = 'UTF8';   -- los scripts están en UTF-8 (evita acentos dañados en Windows)
BEGIN;
SET search_path = agenda, public;
TRUNCATE servicio, horario_atencion, cita RESTART IDENTITY CASCADE;
INSERT INTO servicio (servicio_id, nombre, duracion_min, plazo_cancelacion_horas) VALUES
 ('vacunacion', 'Vacunación',             20, 2),
 ('presion',    'Toma de presión',        10, 1),
 ('glucosa',    'Prueba de glucosa',      15, 1),
 ('asesoria',   'Asesoría farmacéutica',  30, 4);
-- Lunes a viernes de 8:00 a 17:00 y sábado de 9:00 a 13:00; la vacunación solo en Zona 1 y Quetzaltenango.
INSERT INTO horario_atencion (servicio_id, sucursal_id, sucursal_nombre, dia_semana, hora_inicio, hora_fin, calendario_google)
SELECT s.servicio_id, su.id, su.nombre, d,
       CASE WHEN d = 6 THEN time '09:00' ELSE time '08:00' END,
       CASE WHEN d = 6 THEN time '13:00' ELSE time '17:00' END,
       'REEMPLAZAR_calendario_' || su.id || '@group.calendar.google.com'
FROM servicio s
CROSS JOIN (VALUES (1, 'Zona 1'), (2, 'Zona 10'), (3, 'Quetzaltenango'), (4, 'Escuintla')) su(id, nombre)
CROSS JOIN generate_series(1, 6) d
WHERE s.servicio_id <> 'vacunacion' OR su.id IN (1, 3);
COMMIT;
SELECT servicio_id, count(*) AS horarios FROM agenda.horario_atencion GROUP BY 1 ORDER BY 1;
