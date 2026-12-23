# Proyecto 2 · Robotín · Material inicial

| Carpeta | Qué trae | Quién lo usa |
|---|---|---|
| `farmacia/` | Base de la farmacia: esquema, datos limpios, verificación y `docker-compose.yml` | Integrante 2 (servidor de Base de datos); Robotín para el inicio de sesión; Fase 2 |
| `citas/` | Base de Citas: esquema, datos, verificación y `docker-compose.yml` | Integrante 3 (servidor de Citas) |
| `practica/` | CSV **sucios** de práctica: producto, cliente, sucursal, venta y detalle_venta | Todos, para el módulo de limpieza de la Fase 2 |
| `soporte_documentos/` | Políticas de la farmacia (.md) y `catalogo.csv` | Integrante 1 (RAG de Soporte) |

Cada base se puede levantar con Docker (recomendado) o con un PostgreSQL 16 instalado.

## Opción A · Con Docker (recomendado)

```bash
cd farmacia            # o cd citas
docker compose up -d
docker compose logs -f # al final debe aparecer la tabla de 03_verificar.sql con todas las filas en OK
```

| Base | Puerto en su computadora | Usuario / contraseña | Base |
|---|---|---|---|
| farmacia | 5433 | postgres / postgres | farmacia |
| citas | 5434 | postgres / postgres | citas |

- Los scripts se cargan solo la primera vez. Para empezar de cero: `docker compose down -v` y luego `docker compose up -d`.
- Para entrar con psql: `docker exec -it robotin-farmacia psql -U postgres -d farmacia` (o `robotin-citas` y `citas`).
- Cambien la contraseña de `postgres` en el `docker-compose.yml` antes de abrir el puerto a la red del grupo.

## Opción B · Con PostgreSQL instalado

Necesitan PostgreSQL 16 (o más reciente) y `psql`.

### Base de la farmacia (integrante 2)

```bash
cd farmacia
psql -U postgres -f 00_crear_base.sql
psql -U postgres -d farmacia -f 01_esquema.sql
psql -U postgres -d farmacia -f 02_datos_ejemplo.sql
psql -U postgres -d farmacia -f 03_verificar.sql
```

`02_datos_ejemplo.sql` muestra 6,100 ventas, 8,862 líneas de detalle, 120 clientes, 19 productos y 12 enfermedades, de junio de 2025 a noviembre de 2026. `03_verificar.sql` debe mostrar 10 filas con OK.

### Base de Citas (integrante 3)

```bash
cd citas
psql -U postgres -f 00_crear_base.sql
psql -U postgres -d citas -f 01_esquema.sql
psql -U postgres -d citas -f 02_datos_ejemplo.sql
psql -U postgres -d citas -f 03_verificar.sql
```

`03_verificar.sql` debe mostrar 4 filas con OK.

En la tabla `agenda.horario_atencion`, reemplacen los valores `REEMPLAZAR_calendario_N@group.calendar.google.com` por los ids de los calendarios de Google del grupo, uno por sucursal.

## Datos de práctica (`practica/`)

Son los mismos datos de la base, exportados a CSV con **errores a propósito**. El módulo de limpieza de la Fase 2 debe detectarlos, corregirlos o descartarlos y dejar un reporte de calidad. Algunos tipos de error, sin decir dónde:

- valores vacíos y filas duplicadas;
- fechas escritas en formatos distintos;
- cantidades y precios imposibles;
- el mismo laboratorio, género o valor booleano escrito de varias formas.

Los CSV están en UTF-8 con separador coma. En pandas: `pd.read_csv("practica/venta.csv")`. Si los abren en Excel, usen Datos > Desde texto/CSV y elijan UTF-8.

En la calificación, el tutor entrega datos nuevos y **limpios** con la misma estructura: el código de limpieza no debe dañar datos válidos.

## Documentos de Soporte (`soporte_documentos/`)

Seis políticas en Markdown (horarios, devoluciones, venta con receta, formas de pago, programa de lealtad y entregas) y `catalogo.csv` con los productos, precios y si requieren receta. Son los documentos que indexa el RAG de Soporte. En la calificación pueden llegar documentos nuevos: `reindexar_catalogo` debe poder volver a indexarlos.

## Qué contiene cada base

Los datos son ficticios. Mezclan nombres comunes con nombres del universo Marvel: hay clientes como Peter Parker o Victor von Doom, laboratorios como Stark Industries Farma u Oscorp, medicamentos como el Suero Antigamma o la Latverina, y enfermedades como la fiebre gamma o la fiebre de Doom.


- **farmacia** (esquema `farmacia`):
  - laboratorio, producto, sucursal e inventario.
  - enfermedad y producto_enfermedad: síntomas de cada enfermedad y qué productos se indican para ella.
  - cliente, venta y detalle_venta.
  - evento_sucursal, abastecimiento, promocion y reporte_epidemiologico.
  - usuario_app, con las cuentas de Robotín y su contraseña en bcrypt.
- **citas** (esquema `agenda`): servicio, horario_atencion y cita.
  - Las sucursales de la tabla horario_atencion son las mismas que las de la farmacia: 1 Zona 1, 2 Zona 10, 3 Quetzaltenango y 4 Escuintla.
  - La tabla cita empieza vacía.

Cuentas de ejemplo para probar el inicio de sesión:

| Usuario | Contraseña | Rol |
|---|---|---|
| gerente | Gerente2026! | gerente |
| farm.zona1, farm.zona10 | Farmacia2026! | farmacéutico |
| cliente15 (Peter Parker), cliente27 (Victor von Doom) | Cliente2026! | cliente |

## Lo que escribe el grupo

Estos scripts solo crean las tablas y los datos. Según el enunciado, el grupo debe escribir y versionar dos scripts más:

- **roles.sql** (base de la farmacia):
  - Los usuarios robotin_cliente, robotin_farmaceutico, robotin_gerente y robotin_auth.
  - Las vistas de cada rol.
  - GRANT y REVOKE, con solo lectura.
- **citas.sql** (base de Citas):
  - El usuario robotin_citas.
  - La restricción que impide dos citas activas traslapadas en la misma sucursal.
  - La seguridad por filas, para que un cliente solo vea y cancele sus citas y un farmacéutico solo las de su sucursal.

Robotín y los servidores nunca se conectan como `postgres`.

## En Windows (PowerShell)

Antes de los comandos, desde la carpeta `base_datos_robotin`:

```powershell
$env:Path += ";C:\Program Files\PostgreSQL\16\bin"   # cambien 16 por su versión
$env:PGCLIENTENCODING = "UTF8"
chcp 65001
```

Después usen los mismos comandos de arriba. psql pide la contraseña de `postgres` en cada comando; para no escribirla cada vez: `$env:PGPASSWORD = "su_contraseña"`.

## Notas

- Los scripts fijan la codificación UTF-8 por su cuenta, así que los acentos se guardan bien aunque la consola los muestre raros. La prueba «acentos» de `03_verificar.sql` lo comprueba.
- Si `00_crear_base.sql` falla porque la base «is being accessed by other users», cierren pgAdmin u otras conexiones a esa base y vuelvan a ejecutarlo.
- `02_datos_ejemplo.sql` de la farmacia usa `COPY ... FROM stdin`. Por eso hay que ejecutarlo con `psql`, no desde la ventana de consultas de pgAdmin.
- Los scripts se pueden volver a ejecutar: `00_crear_base.sql` borra y vuelve a crear la base.
