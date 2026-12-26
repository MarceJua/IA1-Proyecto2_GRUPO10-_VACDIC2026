# Guía Técnica de Red Privada — Tailscale (Grupo 10 · Proyecto 2: Robotín)

Esta guía documenta el procedimiento para interconectar las 4 computadoras del **Grupo 10** mediante una red privada virtual (VPN mesh) con **Tailscale**, de modo que **Robotín** (`int4-robotin`) pueda consumir los 5 servidores MCP expuestos sobre **Streamable HTTP (`/mcp`)** y los servicios de base de datos sin exponer puertos al internet público.

> **Seguridad de credenciales:** Nunca incluyas contraseñas, tokens JWT, archivos `.env` ni _Tailscale Auth Keys_ reales en este documento ni en ningún archivo versionado del repositorio. Las Auth Keys o invitaciones a la tailnet deben compartirse exclusivamente por un canal privado del grupo y expirar tras el registro.

---

## 1. Tabla de Nodos del Grupo 10

| Hostname Tailscale  | Responsable    | Servicios / Puertos Expuestos                                                       | IP Tailscale    | Sistema Operativo | Estado    |
| :------------------ | :------------- | :---------------------------------------------------------------------------------- | :-------------- | :---------------- | :-------- |
| `int1-conocimiento` | Rebeca         | `:8001` (Medicina MCP), `:8002` (Soporte MCP)                                       | 100.123.124.123 | Windows           | Conectado |
| `int2-datos`        | Kevin          | `:8003` (Marketing MCP), `:8004` (Base de Datos MCP), `:5432` (PostgreSQL Farmacia) | 100.123.155.88  | Windows           | Conectado |
| `int3-citas`        | Carlos         | `:8005` (Citas MCP), `:5432` (PostgreSQL Citas)                                     | 100.99.118.112  | Windows           | Conectado |
| `int4-robotin`      | Marcelo Juárez | Cliente Robotín (LangGraph + UI)                                                    | 100.84.181.81   | Linux             | Conectado |

> **Nota sobre puertos PostgreSQL:** Si el contenedor de PostgreSQL se mapea a un puerto alterno en el host (por ejemplo `5434:5432` en Citas), documenta el puerto efectivo al actualizar esta tabla.

---

## 2. Requisitos Previos

1. Aceptar la invitación a la **tailnet** del Grupo 10 (o solicitar un enlace de invitación al coordinador de la red).
2. Contar con privilegios de administrador (`sudo` en Linux o Administrador en Windows) para instalar el servicio de Tailscale.
3. Tener los servicios correspondientes levantados con Docker escuchando en `0.0.0.0:<puerto>` (o específicamente en la interfaz de Tailscale) para permitir conexiones desde la tailnet.

---

## 3. Unión a la Red en Linux

### 3.1 Instalación

Ejecuta el instalador oficial de Tailscale:

```bash
curl -fsSL https://tailscale.com/install.sh | sh
```

Verifica que el servicio `tailscaled` esté activo:

```bash
sudo systemctl enable --now tailscaled
sudo systemctl status tailscaled --no-pager
```

### 3.2 Autenticación y asignación de hostname

Sustituye `<hostname-del-nodo>` por el nombre asignado en la tabla de la sección 1 (por ejemplo `int1-conocimiento`, `int2-datos`, `int3-citas` o `int4-robotin`):

```bash
sudo tailscale up --hostname=<hostname-del-nodo>
```

El comando imprimirá una URL de autenticación. Ábrela en el navegador e inicia sesión con la cuenta invitada a la tailnet del grupo.

> Si el firewall local (`ufw`) está habilitado, permite tráfico entrante únicamente desde la interfaz `tailscale0`:
>
> ```bash
> sudo ufw allow in on tailscale0
> ```

---

## 4. Unión a la Red en Windows

### 4.1 Instalación

1. Descarga e instala el cliente oficial desde [https://tailscale.com/download/windows](https://tailscale.com/download/windows), o instala con `winget` en PowerShell (como Administrador):
   ```powershell
   winget install --id Tailscale.Tailscale --exact
   ```
2. Abre la aplicación **Tailscale** desde el menú Inicio y haz clic en **Log in** en el ícono de la bandeja del sistema.
3. Inicia sesión con la cuenta invitada a la tailnet del grupo.

### 4.2 Asignación de hostname

En PowerShell (como Administrador), asigna el hostname oficial del nodo según la tabla de la sección 1:

```powershell
tailscale set --hostname=<hostname-del-nodo>
```

### 4.3 Firewall de Windows (puertos de los servidores MCP)

Si otro nodo de la tailnet no alcanza los puertos locales en Windows, verifica que **Windows Defender Firewall** permita tráfico entrante en el perfil **Private** (o para el rango `100.64.0.0/10` de Tailscale) en los puertos que correspondan a tu nodo. Ejemplo para `int1-conocimiento` (puertos `8001` y `8002`):

```powershell
New-NetFirewallRule -DisplayName "Robotin MCP Int1 (Tailscale)" `
  -Direction Inbound -Action Allow -Protocol TCP `
  -LocalPort 8001,8002 -RemoteAddress 100.64.0.0/10
```

---

## 5. Verificación de Conectividad

Una vez conectado tu equipo, ejecuta las siguientes comprobaciones:

### 5.1 Consultar IP propia y estado de la tailnet

```bash
# Mostrar IPv4 asignada por Tailscale
tailscale ip -4

# Listar todos los nodos visibles y su estado (direct / relay)
tailscale status
```

Comparte tu IP Tailscale (`100.x.x.x`) con el equipo para actualizar la tabla de la sección 1.

### 5.2 Pruebas de ping entre nodos

Prueba primero a nivel de Tailscale y luego con `ping` ICMP estándar hacia la IP de `int4-robotin` (o hacia otro nodo conectado):

```bash
# Ping a través del plano de control/datos de Tailscale
tailscale ping 100.84.181.81

# Ping ICMP estándar (Linux)
ping -c 4 100.84.181.81
```

En Windows (PowerShell):

```powershell
tailscale ping 100.84.181.81
ping -n 4 100.84.181.81
```

### 5.3 Verificación de endpoints MCP (contrato de seguridad 401)

Desde `int4-robotin`, comprueba que cada servidor responda por red y rechace con **HTTP 401** cualquier solicitud sin token JWT (según el contrato de `GEMINI.md`):

```bash
curl -i "http://<IP_TAILSCALE>:<PUERTO>/mcp"
```

Una respuesta `HTTP/1.1 401 Unauthorized` confirma que el puerto es alcanzable sobre Tailscale y que la capa de autenticación JWT está activa.

---

## 6. Configuración de Variables de Entorno para Robotín

Robotín lee las URLs de los 5 servidores MCP desde [`robotin/servers.yaml`](../robotin/servers.yaml) sin IPs quemadas en el código. En la máquina `int4-robotin`, crea un archivo `.env` local (ignorado por Git) con las IPs reales de Tailscale:

```dotenv
# Archivo .env local — NO subir al repositorio
TAILSCALE_INT1_IP=<IP_TAILSCALE_INT1>
TAILSCALE_INT2_IP=<IP_TAILSCALE_INT2>
TAILSCALE_INT3_IP=<IP_TAILSCALE_INT3>
```

Para pruebas locales en una sola computadora, basta con omitir estas variables: `robotin/servers.yaml` utilizará automáticamente `localhost` como valor por defecto.
