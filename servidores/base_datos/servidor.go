package main

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"strings"

	"github.com/modelcontextprotocol/go-sdk/auth"
	"github.com/modelcontextprotocol/go-sdk/mcp"
)

type app struct {
	pools Pools
}

// --- Entradas y salidas de las tools ---------------------------------------

type vacio struct{}

type vistaInfo struct {
	Nombre      string `json:"nombre"`
	Tipo        string `json:"tipo"`
	Descripcion string `json:"descripcion"`
}

type listarOut struct {
	Vistas []vistaInfo `json:"vistas"`
}

type describirIn struct {
	Nombre string `json:"nombre" jsonschema:"nombre de la tabla o vista (sin esquema)"`
}

type columnaInfo struct {
	Columna string `json:"columna"`
	Tipo    string `json:"tipo"`
	Nulo    bool   `json:"permite_nulo"`
}

type describirOut struct {
	Nombre      string        `json:"nombre"`
	Tipo        string        `json:"tipo"`
	Descripcion string        `json:"descripcion"`
	Columnas    []columnaInfo `json:"columnas"`
}

type consultarIn struct {
	SQL    string `json:"sql" jsonschema:"una sola sentencia SELECT"`
	Limite int    `json:"limite,omitempty" jsonschema:"máximo de filas (por defecto 100, máximo 500)"`
}

type consultarOut struct {
	SQLEjecutado string   `json:"sql_ejecutado"`
	Columnas     []string `json:"columnas"`
	Filas        [][]any  `json:"filas"`
	NumFilas     int      `json:"num_filas"`
	Truncado     bool     `json:"truncado"`
}

type explicarIn struct {
	SQL string `json:"sql" jsonschema:"una sola sentencia SELECT"`
}

type explicarOut struct {
	SQLEjecutado string   `json:"sql_ejecutado"`
	Plan         []string `json:"plan"`
}

// --- Utilidades --------------------------------------------------------------

// rolDeSolicitud toma el rol del token validado por el middleware.
func rolDeSolicitud(extra *mcp.RequestExtra) (string, error) {
	if extra == nil {
		return "", errors.New("solicitud sin token")
	}
	return rolDe(extra.TokenInfo)
}

func (a *app) consultaVistas(ctx context.Context, rol string) ([]vistaInfo, error) {
	t, err := a.pools.ejecutar(ctx, rol, `
		SELECT c.relname,
		       CASE c.relkind WHEN 'v' THEN 'vista' ELSE 'tabla' END,
		       coalesce(obj_description(c.oid, 'pg_class'), '')
		  FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
		 WHERE n.nspname = $1 AND c.relkind IN ('r', 'v')
		   AND has_table_privilege(c.oid, 'SELECT')
		 ORDER BY c.relname`, limiteMax, esquemaFarm)
	if err != nil {
		return nil, err
	}
	out := []vistaInfo{}
	for _, f := range t.Filas {
		out = append(out, vistaInfo{Nombre: f[0].(string), Tipo: f[1].(string), Descripcion: f[2].(string)})
	}
	return out, nil
}

func (a *app) describir(ctx context.Context, rol, nombre string) (*describirOut, error) {
	if err := validarNombre(nombre); err != nil {
		return nil, err
	}
	vistas, err := a.consultaVistas(ctx, rol)
	if err != nil {
		return nil, err
	}
	var info *vistaInfo
	for i := range vistas {
		if vistas[i].Nombre == nombre {
			info = &vistas[i]
		}
	}
	if info == nil {
		return nil, fmt.Errorf("la vista o tabla %q no existe o no es visible para el rol %s", nombre, rol)
	}
	t, err := a.pools.ejecutar(ctx, rol, `
		SELECT a.attname, format_type(a.atttypid, a.atttypmod), NOT a.attnotnull
		  FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid
		  JOIN pg_namespace n ON n.oid = c.relnamespace
		 WHERE n.nspname = $1 AND c.relname = $2 AND a.attnum > 0 AND NOT a.attisdropped
		 ORDER BY a.attnum`, limiteMax, esquemaFarm, nombre)
	if err != nil {
		return nil, err
	}
	out := &describirOut{Nombre: nombre, Tipo: info.Tipo, Descripcion: info.Descripcion, Columnas: []columnaInfo{}}
	for _, f := range t.Filas {
		out.Columnas = append(out.Columnas, columnaInfo{f[0].(string), f[1].(string), f[2].(bool)})
	}
	return out, nil
}

func texto(v any) string {
	b, _ := json.MarshalIndent(v, "", "  ")
	return string(b)
}

// --- Construcción del servidor MCP por rol ------------------------------------

// nuevoServidor crea el servidor con solo las capacidades del rol (explicar_consulta es de gerente).
func (a *app) nuevoServidor(rolServidor string) *mcp.Server {
	s := mcp.NewServer(&mcp.Implementation{Name: "robotin-base-de-datos", Version: "1.0.0"},
		&mcp.ServerOptions{Instructions: "Acceso de solo lectura a la base de la farmacia. Los permisos los decide PostgreSQL según el rol del token."})

	// El rol siempre sale del token; si no coincide con el del servidor de la sesión, se rechaza.
	rolValido := func(extra *mcp.RequestExtra) (string, error) {
		rol, err := rolDeSolicitud(extra)
		if err != nil {
			return "", err
		}
		if rol != rolServidor {
			return "", errors.New("el rol del token no coincide con el de la sesión")
		}
		return rol, nil
	}

	mcp.AddTool(s, &mcp.Tool{Name: "listar_vistas",
		Description: "Lista las tablas y vistas que el rol actual puede leer, con una descripción."},
		func(ctx context.Context, req *mcp.CallToolRequest, _ vacio) (*mcp.CallToolResult, listarOut, error) {
			rol, err := rolValido(req.Extra)
			if err != nil {
				return nil, listarOut{}, err
			}
			v, err := a.consultaVistas(ctx, rol)
			return nil, listarOut{Vistas: v}, err
		})

	mcp.AddTool(s, &mcp.Tool{Name: "describir_vista",
		Description: "Columnas, tipos y descripción de una tabla o vista visible para el rol."},
		func(ctx context.Context, req *mcp.CallToolRequest, in describirIn) (*mcp.CallToolResult, describirOut, error) {
			rol, err := rolValido(req.Extra)
			if err != nil {
				return nil, describirOut{}, err
			}
			d, err := a.describir(ctx, rol, in.Nombre)
			if err != nil {
				return nil, describirOut{}, err
			}
			return nil, *d, nil
		})

	mcp.AddTool(s, &mcp.Tool{Name: "consultar",
		Description: "Ejecuta un SELECT de solo lectura con el usuario de BD del rol (máximo 5 s y 500 filas). Usa describir_vista antes para conocer las columnas."},
		func(ctx context.Context, req *mcp.CallToolRequest, in consultarIn) (*mcp.CallToolResult, consultarOut, error) {
			rol, err := rolValido(req.Extra)
			if err != nil {
				return nil, consultarOut{}, err
			}
			sql, err := validarSelect(in.SQL)
			if err != nil {
				return nil, consultarOut{}, err
			}
			t, err := a.pools.ejecutar(ctx, rol, sql, in.Limite)
			if err != nil {
				return nil, consultarOut{}, err
			}
			return nil, consultarOut{SQLEjecutado: sql, Columnas: t.Columnas, Filas: t.Filas, NumFilas: t.NumFilas, Truncado: t.Truncado}, nil
		})

	if rolServidor == "gerente" {
		mcp.AddTool(s, &mcp.Tool{Name: "explicar_consulta",
			Description: "Plan de ejecución (EXPLAIN sin ANALYZE) de un SELECT. Solo gerente."},
			func(ctx context.Context, req *mcp.CallToolRequest, in explicarIn) (*mcp.CallToolResult, explicarOut, error) {
				rol, err := rolValido(req.Extra)
				if err != nil {
					return nil, explicarOut{}, err
				}
				sql, err := validarSelect(in.SQL)
				if err != nil {
					return nil, explicarOut{}, err
				}
				t, err := a.pools.ejecutar(ctx, rol, "EXPLAIN "+sql, limiteMax)
				if err != nil {
					return nil, explicarOut{}, err
				}
				plan := []string{}
				for _, f := range t.Filas {
					plan = append(plan, fmt.Sprint(f[0]))
				}
				return nil, explicarOut{SQLEjecutado: "EXPLAIN " + sql, Plan: plan}, nil
			})
	}

	s.AddResource(&mcp.Resource{URI: "bd://vistas", Name: "vistas", MIMEType: "application/json",
		Description: "Lista de las vistas del rol con una línea de descripción cada una."},
		func(ctx context.Context, req *mcp.ReadResourceRequest) (*mcp.ReadResourceResult, error) {
			rol, err := rolValido(req.Extra)
			if err != nil {
				return nil, err
			}
			v, err := a.consultaVistas(ctx, rol)
			if err != nil {
				return nil, err
			}
			return &mcp.ReadResourceResult{Contents: []*mcp.ResourceContents{
				{URI: req.Params.URI, MIMEType: "application/json", Text: texto(v)}}}, nil
		})

	s.AddResourceTemplate(&mcp.ResourceTemplate{URITemplate: "bd://vistas/{nombre}", Name: "vista",
		MIMEType:    "application/json",
		Description: "Definición de una vista: columnas, tipos y ejemplo de consulta."},
		func(ctx context.Context, req *mcp.ReadResourceRequest) (*mcp.ReadResourceResult, error) {
			rol, err := rolValido(req.Extra)
			if err != nil {
				return nil, err
			}
			nombre := strings.TrimPrefix(req.Params.URI, "bd://vistas/")
			d, err := a.describir(ctx, rol, nombre)
			if err != nil {
				return nil, mcp.ResourceNotFoundError(req.Params.URI)
			}
			salida := struct {
				*describirOut
				Ejemplo string `json:"ejemplo_de_consulta"`
			}{d, fmt.Sprintf("SELECT * FROM %s LIMIT 5", nombre)}
			return &mcp.ReadResourceResult{Contents: []*mcp.ResourceContents{
				{URI: req.Params.URI, MIMEType: "application/json", Text: texto(salida)}}}, nil
		})

	s.AddPrompt(&mcp.Prompt{Name: "pregunta_a_sql",
		Description: "Plantilla para responder una pregunta de datos con una consulta SQL segura.",
		Arguments:   []*mcp.PromptArgument{{Name: "pregunta", Description: "Pregunta del usuario en lenguaje natural", Required: true}}},
		func(ctx context.Context, req *mcp.GetPromptRequest) (*mcp.GetPromptResult, error) {
			p := req.Params.Arguments["pregunta"]
			msg := "Responde la siguiente pregunta con datos de la base.\n" +
				"1. Llama a listar_vistas y luego a describir_vista de las vistas que necesites.\n" +
				"2. Escribe un único SELECT que use solo las columnas que existen.\n" +
				"3. Ejecútalo con consultar y responde con los datos devueltos.\n" +
				"4. Muestra en tu respuesta el SQL que usaste.\n\nPregunta: " + p
			return &mcp.GetPromptResult{Messages: []*mcp.PromptMessage{
				{Role: "user", Content: &mcp.TextContent{Text: msg}}}}, nil
		})
	return s
}

// nuevoHandler arma el servidor HTTP: Origin, token Bearer y un servidor MCP por rol.
func nuevoHandler(cfg Config, pools Pools) http.Handler {
	a := &app{pools: pools}
	servidores := map[string]*mcp.Server{}
	for rol := range usuarioBD {
		servidores[rol] = a.nuevoServidor(rol)
	}
	mcpHandler := mcp.NewStreamableHTTPHandler(func(r *http.Request) *mcp.Server {
		rol, err := rolDe(auth.TokenInfoFromContext(r.Context()))
		if err != nil {
			return nil
		}
		return servidores[rol]
	}, nil)

	mux := http.NewServeMux()
	mux.Handle("/mcp", validarOrigin(cfg.OrigenesPerm,
		auth.RequireBearerToken(verificador(cfg.JWTSecret), nil)(mcpHandler)))
	mux.HandleFunc("/salud", func(w http.ResponseWriter, _ *http.Request) { w.Write([]byte("ok")) })
	return mux
}
