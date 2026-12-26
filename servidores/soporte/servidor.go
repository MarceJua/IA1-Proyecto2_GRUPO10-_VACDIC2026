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

type appSoporte struct {
	cfg   Config
	motor *MotorRAG
}

// --- Entradas y salidas de las 5 tools de Soporte ---

type buscarProductoIn struct {
	Consulta string `json:"consulta" jsonschema:"Texto de búsqueda sobre producto, presentación, categoría o laboratorio"`
	K        int    `json:"k,omitempty" jsonschema:"Número máximo de resultados a devolver (por defecto 5)"`
}

type buscarProductoOut struct {
	Encontrado bool                `json:"encontrado"`
	Consulta   string              `json:"consulta"`
	Umbral     float32             `json:"umbral_similitud"`
	Resultados []ResultadoProducto `json:"resultados"`
	Mensaje    string              `json:"mensaje"`
}

type consultarPrecioIn struct {
	Producto     string `json:"producto" jsonschema:"Nombre del producto tal como se busca en el catálogo"`
	Presentacion string `json:"presentacion,omitempty" jsonschema:"Presentación específica opcional (ej. tabletas 400 mg x 20)"`
}

type consultarPrecioOut struct {
	Encontrado     bool   `json:"encontrado"`
	Producto       string `json:"producto,omitempty"`
	Presentacion   string `json:"presentacion,omitempty"`
	Categoria      string `json:"categoria,omitempty"`
	Laboratorio    string `json:"laboratorio,omitempty"`
	PrecioQ        string `json:"precio_q,omitempty"`
	RequiereReceta bool   `json:"requiere_receta,omitempty"`
	Fuente         string `json:"fuente,omitempty"`
	Mensaje        string `json:"mensaje"`
}

type consultarPoliticaIn struct {
	Pregunta string `json:"pregunta" jsonschema:"Pregunta sobre horarios, sucursales, devoluciones, receta, formas de pago, lealtad o entregas"`
}

type consultarPoliticaOut struct {
	Encontrado bool                `json:"encontrado"`
	Pregunta   string              `json:"pregunta"`
	Fragmentos []ResultadoPolitica `json:"fragmentos"`
	Mensaje    string              `json:"mensaje"`
}

type reindexarIn struct {
	Ruta string `json:"ruta,omitempty" jsonschema:"Ruta opcional a la carpeta con políticas .md y catalogo.csv (si se omite usa la carpeta configurada)"`
}

type reindexarOut struct {
	OK                    bool   `json:"ok"`
	DirectorioDocumentos  string `json:"directorio_documentos"`
	NumDocumentos         int    `json:"num_documentos"`
	NumFragmentos         int    `json:"num_fragmentos"`
	NumProductosCatalogo  int    `json:"num_productos_catalogo"`
	FechaUltimaIndexacion string `json:"fecha_ultima_indexacion"`
	Mensaje               string `json:"mensaje"`
}

type buscarInternetIn struct {
	Consulta string `json:"consulta" jsonschema:"Consulta de información general fuera del catálogo (nunca precios ni existencias)"`
}

func jsonBonito(v any) string {
	b, _ := json.MarshalIndent(v, "", "  ")
	return string(b)
}

func rolDeSolicitud(extra *mcp.RequestExtra) (string, error) {
	if extra == nil {
		return "", errors.New("solicitud sin token")
	}
	return rolDe(extra.TokenInfo)
}

// nuevoServidorPorRol construye el servidor MCP con las capacidades exactas del rol.
// Solo el rol `gerente` recibe la tool `reindexar_catalogo`.
func (a *appSoporte) nuevoServidorPorRol(rolServidor string) *mcp.Server {
	s := mcp.NewServer(
		&mcp.Implementation{Name: "robotin-soporte", Version: "1.0.0"},
		&mcp.ServerOptions{
			Instructions: "Tarjeta de Soporte al Cliente (RAG sobre catálogo y políticas de Farmacias Robotín). " +
				"Cita siempre la fuente (documento y fila o sección). Nunca inventes precios ni existencias; si no está en el catálogo, responde 'no lo sé'.",
		},
	)

	validarRol := func(extra *mcp.RequestExtra) (string, error) {
		rol, err := rolDeSolicitud(extra)
		if err != nil {
			return "", err
		}
		if rol != rolServidor {
			return "", errors.New("el rol del token no coincide con la sesión")
		}
		return rol, nil
	}

	// 1. Tool buscar_producto (cliente, farmaceutico, gerente)
	mcp.AddTool(s, &mcp.Tool{
		Name:        "buscar_producto",
		Description: "Busca productos en el índice vectorial del catálogo. Devuelve nombre, presentación, precio exacto, fuente (documento y fila) y puntaje de similitud. Si ninguno supera el umbral, devuelve encontrado=false.",
	}, func(ctx context.Context, req *mcp.CallToolRequest, in buscarProductoIn) (*mcp.CallToolResult, buscarProductoOut, error) {
		if _, err := validarRol(req.Extra); err != nil {
			return nil, buscarProductoOut{}, err
		}
		k := in.K
		if k <= 0 {
			k = 5
		}
		resultados, encontrado, err := a.motor.BuscarProducto(ctx, in.Consulta, k)
		if err != nil {
			return nil, buscarProductoOut{}, err
		}
		msg := "Productos recuperados del catálogo indexado con cita de fuente."
		if !encontrado {
			resultados = []ResultadoProducto{}
			msg = "No se encontró información suficiente en el catálogo por encima del umbral de similitud; no lo sé."
		}
		return nil, buscarProductoOut{
			Encontrado: encontrado,
			Consulta:   in.Consulta,
			Umbral:     a.cfg.UmbralSimilitud,
			Resultados: resultados,
			Mensaje:    msg,
		}, nil
	})

	// 2. Tool consultar_precio (cliente, farmaceutico, gerente)
	mcp.AddTool(s, &mcp.Tool{
		Name:        "consultar_precio",
		Description: "Devuelve el precio exacto de un producto tal como aparece en catalogo.csv con su cita de fila. Si el producto o la presentación no existen en el catálogo, devuelve encontrado=false; nunca inventa ni aproxima precios.",
	}, func(_ context.Context, req *mcp.CallToolRequest, in consultarPrecioIn) (*mcp.CallToolResult, consultarPrecioOut, error) {
		if _, err := validarRol(req.Extra); err != nil {
			return nil, consultarPrecioOut{}, err
		}
		prod, encontrado, msg := a.motor.ConsultarPrecio(in.Producto, in.Presentacion)
		if !encontrado {
			return nil, consultarPrecioOut{
				Encontrado: false,
				Mensaje:    msg,
			}, nil
		}
		return nil, consultarPrecioOut{
			Encontrado:     true,
			Producto:       prod.Nombre,
			Presentacion:   prod.Presentacion,
			Categoria:      prod.Categoria,
			Laboratorio:    prod.Laboratorio,
			PrecioQ:        prod.PrecioQ,
			RequiereReceta: prod.RequiereReceta,
			Fuente:         prod.Fuente,
			Mensaje:        msg,
		}, nil
	})

	// 3. Tool consultar_politica (cliente, farmaceutico, gerente)
	mcp.AddTool(s, &mcp.Tool{
		Name:        "consultar_politica",
		Description: "Responde preguntas sobre políticas de la farmacia (horarios, sucursales, devoluciones, venta con receta, formas de pago, programa de lealtad y entregas) a partir de los documentos indexados, citando archivo y sección.",
	}, func(ctx context.Context, req *mcp.CallToolRequest, in consultarPoliticaIn) (*mcp.CallToolResult, consultarPoliticaOut, error) {
		if _, err := validarRol(req.Extra); err != nil {
			return nil, consultarPoliticaOut{}, err
		}
		frags, encontrado, err := a.motor.ConsultarPolitica(ctx, in.Pregunta, 4)
		if err != nil {
			return nil, consultarPoliticaOut{}, err
		}
		msg := "Fragmentos de políticas recuperados con cita de fuente."
		if !encontrado {
			frags = []ResultadoPolitica{}
			msg = "No encontré información sobre esa consulta en las políticas indexadas de la farmacia; no lo sé."
		}
		return nil, consultarPoliticaOut{
			Encontrado: encontrado,
			Pregunta:   in.Pregunta,
			Fragmentos: frags,
			Mensaje:    msg,
		}, nil
	})

	// 4. Tool reindexar_catalogo (SOLO gerente - modifica el índice)
	if rolServidor == "gerente" {
		mcp.AddTool(s, &mcp.Tool{
			Name:        "reindexar_catalogo",
			Description: "Vuelve a construir el índice vectorial con los documentos (.md y catalogo.csv) de la carpeta indicada y devuelve cuántos documentos y fragmentos indexó. Solo disponible para gerente; requiere confirmación del usuario.",
		}, func(ctx context.Context, req *mcp.CallToolRequest, in reindexarIn) (*mcp.CallToolResult, reindexarOut, error) {
			rol, err := validarRol(req.Extra)
			if err != nil {
				return nil, reindexarOut{}, err
			}
			if rol != "gerente" {
				return nil, reindexarOut{}, errors.New("solo el rol gerente puede reindexar el catálogo")
			}
			est, err := a.motor.Reindexar(ctx, in.Ruta)
			if err != nil {
				return nil, reindexarOut{}, err
			}
			return nil, reindexarOut{
				OK:                    true,
				DirectorioDocumentos:  est.DirectorioDocumentos,
				NumDocumentos:         est.NumDocumentos,
				NumFragmentos:         est.NumFragmentos,
				NumProductosCatalogo:  est.NumProductosCatalogo,
				FechaUltimaIndexacion: est.FechaUltimaIndexacion,
				Mensaje:               fmt.Sprintf("Índice reconstruido correctamente: %d documentos, %d fragmentos (%d productos en catálogo).", est.NumDocumentos, est.NumFragmentos, est.NumProductosCatalogo),
			}, nil
		})
	}

	// 5. Tool buscar_en_internet (cliente, farmaceutico, gerente — marcada como fuente externa, rechaza precios/existencias)
	mcp.AddTool(s, &mcp.Tool{
		Name:        "buscar_en_internet",
		Description: "Busca información general fuera del catálogo en una fuente externa (Wikipedia). Marca siempre la respuesta como fuente externa y rechaza estrictamente consultas sobre precios o existencias.",
	}, func(ctx context.Context, req *mcp.CallToolRequest, in buscarInternetIn) (*mcp.CallToolResult, ResultadoInternet, error) {
		if _, err := validarRol(req.Extra); err != nil {
			return nil, ResultadoInternet{}, err
		}
		res := buscarEnInternetExterno(ctx, in.Consulta, a.cfg.PermitirInternet)
		return nil, res, nil
	})

	// =========================================================================
	// 3 RESOURCES OBLIGATORIOS
	// =========================================================================

	// Resource 1: soporte://indice
	s.AddResource(&mcp.Resource{
		URI:         "soporte://indice",
		Name:        "indice",
		MIMEType:    "application/json",
		Description: "Estado del índice vectorial: fecha de última indexación, número de documentos y fragmentos, modelo de embeddings, tamaño de fragmento y umbral de similitud.",
	}, func(_ context.Context, req *mcp.ReadResourceRequest) (*mcp.ReadResourceResult, error) {
		if _, err := validarRol(req.Extra); err != nil {
			return nil, err
		}
		est := a.motor.Estado()
		resumen := map[string]any{
			"fecha_ultima_indexacion": est.FechaUltimaIndexacion,
			"directorio_documentos":   est.DirectorioDocumentos,
			"num_documentos":          est.NumDocumentos,
			"num_fragmentos":          est.NumFragmentos,
			"num_productos_catalogo":  est.NumProductosCatalogo,
			"modelo_embeddings":       est.ModeloEmbeddings,
			"tamano_fragmento":        est.TamanoFragmento,
			"umbral_similitud":        est.UmbralSimilitud,
			"umbral_politica":         est.UmbralPolitica,
		}
		return &mcp.ReadResourceResult{
			Contents: []*mcp.ResourceContents{
				{URI: req.Params.URI, MIMEType: "application/json", Text: jsonBonito(resumen)},
			},
		}, nil
	})

	// Resource 2: soporte://documentos
	s.AddResource(&mcp.Resource{
		URI:         "soporte://documentos",
		Name:        "documentos",
		MIMEType:    "application/json",
		Description: "Lista de documentos indexados (políticas .md y catalogo.csv) con su identificador y número de fragmentos.",
	}, func(_ context.Context, req *mcp.ReadResourceRequest) (*mcp.ReadResourceResult, error) {
		if _, err := validarRol(req.Extra); err != nil {
			return nil, err
		}
		est := a.motor.Estado()
		return &mcp.ReadResourceResult{
			Contents: []*mcp.ResourceContents{
				{URI: req.Params.URI, MIMEType: "application/json", Text: jsonBonito(map[string]any{"documentos": est.Documentos})},
			},
		}, nil
	})

	// Resource 3 (plantilla): soporte://documentos/{id}
	s.AddResourceTemplate(&mcp.ResourceTemplate{
		URITemplate: "soporte://documentos/{id}",
		Name:        "documento",
		MIMEType:    "text/plain",
		Description: "Contenido completo de un documento indexado para que el usuario pueda verificar la fuente citada.",
	}, func(_ context.Context, req *mcp.ReadResourceRequest) (*mcp.ReadResourceResult, error) {
		if _, err := validarRol(req.Extra); err != nil {
			return nil, err
		}
		docID := strings.TrimPrefix(req.Params.URI, "soporte://documentos/")
		_, raw, ok := a.motor.ObtenerDocumento(docID)
		if !ok {
			return nil, mcp.ResourceNotFoundError(req.Params.URI)
		}
		return &mcp.ReadResourceResult{
			Contents: []*mcp.ResourceContents{
				{URI: req.Params.URI, MIMEType: "text/plain", Text: raw},
			},
		}, nil
	})

	// =========================================================================
	// 2 PROMPTS OBLIGATORIOS
	// =========================================================================

	// Prompt 1: atencion_cliente(pregunta)
	s.AddPrompt(&mcp.Prompt{
		Name:        "atencion_cliente",
		Description: "Plantilla de atención al cliente: responder solo con lo recuperado del catálogo y políticas, citar la fuente de cada dato y decir 'no lo sé' cuando no haya información.",
		Arguments: []*mcp.PromptArgument{
			{Name: "pregunta", Description: "Consulta del usuario sobre productos, precios o políticas", Required: true},
		},
	}, func(_ context.Context, req *mcp.GetPromptRequest) (*mcp.GetPromptResult, error) {
		pregunta := req.Params.Arguments["pregunta"]
		msg := fmt.Sprintf(
			"Atiende la siguiente consulta de un usuario de Farmacias Robotín: %q.\n\n"+
				"Reglas estrictas:\n"+
				"1. Usa `consultar_precio` para precios exactos, `buscar_producto` para explorar el catálogo o `consultar_politica` para políticas de la farmacia.\n"+
				"2. Responde ÚNICAMENTE con los datos recuperados por las herramientas. NUNCA inventes precios, presentaciones ni políticas.\n"+
				"3. Cita obligatoriamente la fuente exacta (documento y fila o sección) de cada dato que menciones.\n"+
				"4. Si la herramienta devuelve encontrado=false o el producto/presentación no existe en el catálogo, responde claramente «no lo sé» o que no está en el catálogo.\n"+
				"5. Si el usuario da un dato falso (por ejemplo, un precio equivocado), corrígelo únicamente con el precio exacto y la fila del catálogo.",
			pregunta,
		)
		return &mcp.GetPromptResult{
			Messages: []*mcp.PromptMessage{
				{Role: "user", Content: &mcp.TextContent{Text: msg}},
			},
		}, nil
	})

	// Prompt 2: comparar_productos(producto_a, producto_b)
	s.AddPrompt(&mcp.Prompt{
		Name:        "comparar_productos",
		Description: "Compara presentación, categoría, laboratorio, receta y precio exacto de dos productos del catálogo, citando ambas fuentes.",
		Arguments: []*mcp.PromptArgument{
			{Name: "producto_a", Description: "Nombre del primer producto a comparar", Required: true},
			{Name: "producto_b", Description: "Nombre del segundo producto a comparar", Required: true},
		},
	}, func(_ context.Context, req *mcp.GetPromptRequest) (*mcp.GetPromptResult, error) {
		prodA := req.Params.Arguments["producto_a"]
		prodB := req.Params.Arguments["producto_b"]
		msg := fmt.Sprintf(
			"Compara los productos %q y %q usando el catálogo oficial de Farmacias Robotín:\n\n"+
				"1. Llama a `consultar_precio` y/o `buscar_producto` para ambos productos.\n"+
				"2. Presenta una tabla comparando presentación, categoría, laboratorio, si requiere receta y precio exacto en quetzales.\n"+
				"3. Cita explícitamente la fuente (documento y fila) de ambos productos.\n"+
				"4. Si alguno de los dos productos no está en el catálogo, indícalo claramente y no inventes ningún dato.",
			prodA, prodB,
		)
		return &mcp.GetPromptResult{
			Messages: []*mcp.PromptMessage{
				{Role: "user", Content: &mcp.TextContent{Text: msg}},
			},
		}, nil
	})

	return s
}

func nuevoHandler(cfg Config, motor *MotorRAG) http.Handler {
	a := &appSoporte{cfg: cfg, motor: motor}
	servidores := map[string]*mcp.Server{}
	for rol := range rolesPermitidosSoporte {
		servidores[rol] = a.nuevoServidorPorRol(rol)
	}

	mcpHandler := mcp.NewStreamableHTTPHandler(func(r *http.Request) *mcp.Server {
		rol, err := rolDe(auth.TokenInfoFromContext(r.Context()))
		if err != nil {
			return nil
		}
		return servidores[rol]
	}, nil)

	protegido := auth.RequireBearerToken(verificador(cfg.JWTSecret), nil)(mcpHandler)

	mux := http.NewServeMux()
	mux.Handle("/mcp", middlewareSeguridadOriginCORS(cfg.OrigenesExtras, protegido))
	mux.HandleFunc("/health", func(w http.ResponseWriter, _ *http.Request) {
		est := motor.Estado()
		w.Header().Set("Content-Type", "application/json; charset=utf-8")
		_ = json.NewEncoder(w).Encode(map[string]any{
			"status":         "ok",
			"servicio":       "soporte",
			"puerto":         cfg.Puerto,
			"num_documentos": est.NumDocumentos,
			"num_fragmentos": est.NumFragmentos,
		})
	})
	return mux
}
