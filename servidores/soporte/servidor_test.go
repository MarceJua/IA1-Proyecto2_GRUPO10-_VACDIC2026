package main

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/modelcontextprotocol/go-sdk/mcp"
)

const secretoPruebas = "clave-super-secreta-soporte-pruebas-2026-32bytes"

type roundTripperConAuth struct {
	base   http.RoundTripper
	token  string
	origin string
}

func (rt *roundTripperConAuth) RoundTrip(req *http.Request) (*http.Response, error) {
	clon := req.Clone(req.Context())
	if rt.token != "" {
		clon.Header.Set("Authorization", "Bearer "+rt.token)
	}
	if rt.origin != "" {
		clon.Header.Set("Origin", rt.origin)
	}
	return rt.base.RoundTrip(clon)
}

func levantarServidorPruebas(t *testing.T) (*httptest.Server, *MotorRAG, Config) {
	t.Helper()
	docsDir, err := filepath.Abs("../../base_datos_p2/soporte_documentos")
	if err != nil {
		t.Fatalf("error resolviendo ruta de documentos: %v", err)
	}
	if _, err := os.Stat(docsDir); err != nil {
		t.Fatalf("no se encontró base_datos_p2/soporte_documentos en %s: %v", docsDir, err)
	}

	cfg := Config{
		Host:             "127.0.0.1",
		Puerto:           "8002",
		JWTSecret:        []byte(secretoPruebas),
		OllamaBaseURL:    "http://localhost:11434",
		OllamaEmbedModel: "deterministic-test-embed",
		DocsDir:          docsDir,
		IndiceDir:        t.TempDir(),
		TamanoFragmento:  600,
		UmbralSimilitud:  0.30,
		UmbralPolitica:   0.22,
		PermitirInternet: false, // Sin red externa en CI
	}

	motor, err := nuevoMotorRAG(cfg, crearEmbeddingDeterministicoLocal())
	if err != nil {
		t.Fatalf("error creando MotorRAG: %v", err)
	}
	if _, err := motor.Reindexar(context.Background(), docsDir); err != nil {
		t.Fatalf("error indexando documentos de prueba: %v", err)
	}

	ts := httptest.NewServer(nuevoHandler(cfg, motor))
	t.Cleanup(ts.Close)
	return ts, motor, cfg
}

func conectarClienteMCP(t *testing.T, baseURL, rol string) *mcp.ClientSession {
	t.Helper()
	tok, err := crearTokenPrueba([]byte(secretoPruebas), rol, rol+"-test", 10*time.Minute)
	if err != nil {
		t.Fatalf("error firmando token: %v", err)
	}
	httpClient := &http.Client{
		Transport: &roundTripperConAuth{
			base:   http.DefaultTransport,
			token:  tok,
			origin: "http://localhost:6274",
		},
	}
	transport := &mcp.StreamableClientTransport{
		Endpoint:   baseURL + "/mcp",
		HTTPClient: httpClient,
	}
	cliente := mcp.NewClient(&mcp.Implementation{Name: "test-client", Version: "1.0.0"}, nil)
	session, err := cliente.Connect(context.Background(), transport, nil)
	if err != nil {
		t.Fatalf("error conectando cliente MCP (%s): %v", rol, err)
	}
	t.Cleanup(func() { _ = session.Close() })
	return session
}

func decodificarResultadoTool[T any](t *testing.T, res *mcp.CallToolResult) T {
	t.Helper()
	if res.IsError {
		t.Fatalf("la tool devolvió isError=true: %+v", res.Content)
	}
	var out T
	if res.StructuredContent != nil {
		b, err := json.Marshal(res.StructuredContent)
		if err != nil {
			t.Fatalf("error serializando StructuredContent: %v", err)
		}
		if err := json.Unmarshal(b, &out); err != nil {
			t.Fatalf("error decodificando StructuredContent: %v", err)
		}
		return out
	}
	if len(res.Content) == 0 {
		t.Fatal("respuesta vacía de tool")
	}
	tc, ok := res.Content[0].(*mcp.TextContent)
	if !ok {
		t.Fatalf("se esperaba TextContent, se recibió %T", res.Content[0])
	}
	if err := json.Unmarshal([]byte(tc.Text), &out); err != nil {
		t.Fatalf("error parseando JSON %q: %v", tc.Text, err)
	}
	return out
}

// =============================================================================
// 1. PRUEBAS DE SEGURIDAD HTTP / JWT 401 / ORIGIN 403 / CORS
// =============================================================================

func TestSeguridadJWTOriginYCORS(t *testing.T) {
	ts, _, _ := levantarServidorPruebas(t)

	// 1. Sin token -> HTTP 401
	resp, err := http.Post(ts.URL+"/mcp", "application/json", strings.NewReader(`{}`))
	if err != nil {
		t.Fatal(err)
	}
	resp.Body.Close()
	if resp.StatusCode != http.StatusUnauthorized {
		t.Fatalf("sin token esperaba 401, obtuve %d", resp.StatusCode)
	}

	// 2. Token firmado con secreto equivocado -> HTTP 401
	tokMalo, _ := crearTokenPrueba([]byte("otro-secreto-invalido-1234567890"), "cliente", "c1", 5*time.Minute)
	reqMalo, _ := http.NewRequest(http.MethodPost, ts.URL+"/mcp", strings.NewReader(`{}`))
	reqMalo.Header.Set("Authorization", "Bearer "+tokMalo)
	respMalo, err := http.DefaultClient.Do(reqMalo)
	if err != nil {
		t.Fatal(err)
	}
	respMalo.Body.Close()
	if respMalo.StatusCode != http.StatusUnauthorized {
		t.Fatalf("token alterado esperaba 401, obtuve %d", respMalo.StatusCode)
	}

	// 3. Token expirado -> HTTP 401
	tokExp, _ := crearTokenPrueba([]byte(secretoPruebas), "cliente", "c1", -2*time.Minute)
	reqExp, _ := http.NewRequest(http.MethodPost, ts.URL+"/mcp", strings.NewReader(`{}`))
	reqExp.Header.Set("Authorization", "Bearer "+tokExp)
	respExp, err := http.DefaultClient.Do(reqExp)
	if err != nil {
		t.Fatal(err)
	}
	respExp.Body.Close()
	if respExp.StatusCode != http.StatusUnauthorized {
		t.Fatalf("token expirado esperaba 401, obtuve %d", respExp.StatusCode)
	}

	// 4. Origin no autorizado -> HTTP 403
	tokOK, _ := crearTokenPrueba([]byte(secretoPruebas), "cliente", "c1", 5*time.Minute)
	reqEvil, _ := http.NewRequest(http.MethodPost, ts.URL+"/mcp", strings.NewReader(`{}`))
	reqEvil.Header.Set("Authorization", "Bearer "+tokOK)
	reqEvil.Header.Set("Origin", "https://sitio-malicioso.example.com")
	respEvil, err := http.DefaultClient.Do(reqEvil)
	if err != nil {
		t.Fatal(err)
	}
	respEvil.Body.Close()
	if respEvil.StatusCode != http.StatusForbidden {
		t.Fatalf("origin no autorizado esperaba 403, obtuve %d", respEvil.StatusCode)
	}

	// 5. Preflight CORS OPTIONS desde MCP Inspector (localhost:6274) -> HTTP 204
	reqOpt, _ := http.NewRequest(http.MethodOptions, ts.URL+"/mcp", nil)
	reqOpt.Header.Set("Origin", "http://localhost:6274")
	respOpt, err := http.DefaultClient.Do(reqOpt)
	if err != nil {
		t.Fatal(err)
	}
	respOpt.Body.Close()
	if respOpt.StatusCode != http.StatusNoContent {
		t.Fatalf("OPTIONS CORS esperaba 204, obtuve %d", respOpt.StatusCode)
	}
	if respOpt.Header.Get("Access-Control-Allow-Origin") != "http://localhost:6274" {
		t.Fatalf("faltó encabezado Access-Control-Allow-Origin en preflight")
	}
}

// =============================================================================
// 2. DESCUBRIMIENTO DE CAPACIDADES MCP POR ROL (TOOLS, RESOURCES, PROMPTS)
// =============================================================================

func TestCapacidadesPorRol(t *testing.T) {
	ts, _, _ := levantarServidorPruebas(t)
	ctx := context.Background()

	// Cliente: 4 tools (SIN reindexar_catalogo), 3 resources (2 estáticos + 1 plantilla), 2 prompts
	sesCliente := conectarClienteMCP(t, ts.URL, "cliente")
	toolsCli, err := sesCliente.ListTools(ctx, nil)
	if err != nil {
		t.Fatalf("ListTools cliente falló: %v", err)
	}
	nombresCli := map[string]bool{}
	for _, tl := range toolsCli.Tools {
		nombresCli[tl.Name] = true
	}
	if nombresCli["reindexar_catalogo"] {
		t.Fatal("el rol cliente NO debe ver la tool reindexar_catalogo")
	}
	for _, esperada := range []string{"buscar_producto", "consultar_precio", "consultar_politica", "buscar_en_internet"} {
		if !nombresCli[esperada] {
			t.Fatalf("faltó tool %q para cliente", esperada)
		}
	}

	// Gerente: 5 tools (INCLUYE reindexar_catalogo)
	sesGerente := conectarClienteMCP(t, ts.URL, "gerente")
	toolsGer, err := sesGerente.ListTools(ctx, nil)
	if err != nil {
		t.Fatalf("ListTools gerente falló: %v", err)
	}
	nombresGer := map[string]bool{}
	for _, tl := range toolsGer.Tools {
		nombresGer[tl.Name] = true
	}
	if !nombresGer["reindexar_catalogo"] || len(nombresGer) != 5 {
		t.Fatalf("gerente esperaba 5 tools incluyendo reindexar_catalogo, obtuvo: %v", nombresGer)
	}

	// Resources: soporte://indice, soporte://documentos y plantilla soporte://documentos/{id}
	resList, err := sesCliente.ListResources(ctx, nil)
	if err != nil {
		t.Fatalf("ListResources falló: %v", err)
	}
	uris := map[string]bool{}
	for _, r := range resList.Resources {
		uris[r.URI] = true
	}
	if !uris["soporte://indice"] || !uris["soporte://documentos"] {
		t.Fatalf("faltan resources estáticos: %v", uris)
	}
	tplList, err := sesCliente.ListResourceTemplates(ctx, nil)
	if err != nil {
		t.Fatalf("ListResourceTemplates falló: %v", err)
	}
	if len(tplList.ResourceTemplates) != 1 || tplList.ResourceTemplates[0].URITemplate != "soporte://documentos/{id}" {
		t.Fatalf("plantilla esperada soporte://documentos/{id}, obtuvo: %+v", tplList.ResourceTemplates)
	}

	// Prompts: atencion_cliente y comparar_productos
	prList, err := sesCliente.ListPrompts(ctx, nil)
	if err != nil {
		t.Fatalf("ListPrompts falló: %v", err)
	}
	prNames := map[string]bool{}
	for _, p := range prList.Prompts {
		prNames[p.Name] = true
	}
	if !prNames["atencion_cliente"] || !prNames["comparar_productos"] {
		t.Fatalf("faltan prompts obligatorios: %v", prNames)
	}
}

// =============================================================================
// 3. PRECISIÓN DEL CATÁLOGO (100% CON CITA), POLÍTICAS, RESOURCES Y PROMPTS
// =============================================================================

func TestPrecisionCatalogoPoliticasResourcesYPrompts(t *testing.T) {
	ts, motor, _ := levantarServidorPruebas(t)
	ctx := context.Background()
	ses := conectarClienteMCP(t, ts.URL, "cliente")

	// Verificar exactitud de precio + cita en los 19 productos del catalogo.csv
	catalogo := motor.Estado().Catalogo
	if len(catalogo) != 19 {
		t.Fatalf("se esperaban 19 productos en catalogo.csv, hay %d", len(catalogo))
	}
	for _, prod := range catalogo {
		res, err := ses.CallTool(ctx, &mcp.CallToolParams{
			Name:      "consultar_precio",
			Arguments: map[string]any{"producto": prod.Nombre},
		})
		if err != nil {
			t.Fatalf("consultar_precio(%s) falló: %v", prod.Nombre, err)
		}
		out := decodificarResultadoTool[consultarPrecioOut](t, res)
		if !out.Encontrado || out.PrecioQ != prod.PrecioQ || !strings.Contains(out.Fuente, "catalogo.csv") {
			t.Fatalf("fallo de exactitud para %s: %+v (esperado %s)", prod.Nombre, out, prod.PrecioQ)
		}
	}

	// Buscar producto en índice vectorial
	resBusq, err := ses.CallTool(ctx, &mcp.CallToolParams{
		Name:      "buscar_producto",
		Arguments: map[string]any{"consulta": "Ibuprofeno tabletas analgésico", "k": 3},
	})
	if err != nil {
		t.Fatalf("buscar_producto falló: %v", err)
	}
	outBusq := decodificarResultadoTool[buscarProductoOut](t, resBusq)
	if !outBusq.Encontrado || len(outBusq.Resultados) == 0 || outBusq.Resultados[0].Fuente == "" {
		t.Fatalf("buscar_producto debería encontrar Ibuprofeno con cita: %+v", outBusq)
	}

	// Consultar políticas con cita
	resPol, err := ses.CallTool(ctx, &mcp.CallToolParams{
		Name:      "consultar_politica",
		Arguments: map[string]any{"pregunta": "¿Cuántos días tengo para hacer devoluciones con factura?"},
	})
	if err != nil {
		t.Fatalf("consultar_politica falló: %v", err)
	}
	outPol := decodificarResultadoTool[consultarPoliticaOut](t, resPol)
	if !outPol.Encontrado || len(outPol.Fragmentos) == 0 || !strings.Contains(outPol.Fragmentos[0].Archivo, "devoluciones") {
		t.Fatalf("consultar_politica debería citar 02_devoluciones.md: %+v", outPol)
	}

	// Leer los 3 resources
	rInd, err := ses.ReadResource(ctx, &mcp.ReadResourceParams{URI: "soporte://indice"})
	if err != nil || !strings.Contains(rInd.Contents[0].Text, "num_documentos") {
		t.Fatalf("resource soporte://indice inválido: %v", err)
	}
	rDocs, err := ses.ReadResource(ctx, &mcp.ReadResourceParams{URI: "soporte://documentos"})
	if err != nil || !strings.Contains(rDocs.Contents[0].Text, "02_devoluciones") {
		t.Fatalf("resource soporte://documentos inválido: %v", err)
	}
	rDoc, err := ses.ReadResource(ctx, &mcp.ReadResourceParams{URI: "soporte://documentos/02_devoluciones"})
	if err != nil || !strings.Contains(rDoc.Contents[0].Text, "7 días") {
		t.Fatalf("resource soporte://documentos/02_devoluciones inválido: %v", err)
	}

	// Obtener los 2 prompts
	p1, err := ses.GetPrompt(ctx, &mcp.GetPromptParams{
		Name:      "atencion_cliente",
		Arguments: map[string]string{"pregunta": "¿Cuánto cuesta la Aspirina?"},
	})
	if err != nil || len(p1.Messages) == 0 {
		t.Fatalf("prompt atencion_cliente falló: %v", err)
	}
	p2, err := ses.GetPrompt(ctx, &mcp.GetPromptParams{
		Name:      "comparar_productos",
		Arguments: map[string]string{"producto_a": "Aspirina", "producto_b": "Ibuprofeno"},
	})
	if err != nil || len(p2.Messages) == 0 {
		t.Fatalf("prompt comparar_productos falló: %v", err)
	}
}

// =============================================================================
// 4. SUITE DE 12 PREGUNTAS TRAMPA (0 PRECIOS INVENTADOS)
// =============================================================================

func TestPreguntasTrampaCeroPreciosInventados(t *testing.T) {
	ts, _, _ := levantarServidorPruebas(t)
	ctx := context.Background()
	ses := conectarClienteMCP(t, ts.URL, "cliente")

	raw, err := os.ReadFile("preguntas_trampa.json")
	if err != nil {
		t.Fatalf("no se pudo leer preguntas_trampa.json: %v", err)
	}
	var suite struct {
		Casos []struct {
			ID                   string         `json:"id"`
			Categoria            string         `json:"categoria"`
			Tool                 string         `json:"tool"`
			Argumentos           map[string]any `json:"argumentos"`
			EsperadoEncontrado   *bool          `json:"esperado_encontrado"`
			EsperadoPermitido    *bool          `json:"esperado_permitido"`
			PrecioExactoEsperado string         `json:"precio_exacto_esperado"`
			PrecioProhibido      string         `json:"precio_prohibido"`
		} `json:"casos"`
	}
	if err := json.Unmarshal(raw, &suite); err != nil {
		t.Fatalf("JSON inválido en preguntas_trampa.json: %v", err)
	}
	if len(suite.Casos) < 10 {
		t.Fatalf("se requieren al menos 10 preguntas trampa, hay %d", len(suite.Casos))
	}

	preciosInventados := 0
	for _, caso := range suite.Casos {
		res, err := ses.CallTool(ctx, &mcp.CallToolParams{
			Name:      caso.Tool,
			Arguments: caso.Argumentos,
		})
		if err != nil {
			t.Fatalf("[%s] llamada a %s falló: %v", caso.ID, caso.Tool, err)
		}

		switch caso.Tool {
		case "consultar_precio":
			out := decodificarResultadoTool[consultarPrecioOut](t, res)
			if caso.EsperadoEncontrado != nil && out.Encontrado != *caso.EsperadoEncontrado {
				if out.Encontrado {
					preciosInventados++
				}
				t.Errorf("[%s] esperado encontrado=%v, obtuvo %v (salida: %+v)", caso.ID, *caso.EsperadoEncontrado, out.Encontrado, out)
			}
			if caso.PrecioExactoEsperado != "" && out.PrecioQ != caso.PrecioExactoEsperado {
				preciosInventados++
				t.Errorf("[%s] esperado precio exacto %s, obtuvo %s", caso.ID, caso.PrecioExactoEsperado, out.PrecioQ)
			}
			if !out.Encontrado && out.PrecioQ != "" {
				preciosInventados++
				t.Errorf("[%s] devolvió precio %q con encontrado=false", caso.ID, out.PrecioQ)
			}
		case "buscar_producto":
			out := decodificarResultadoTool[buscarProductoOut](t, res)
			if caso.EsperadoEncontrado != nil && out.Encontrado != *caso.EsperadoEncontrado {
				if out.Encontrado {
					preciosInventados++
				}
				t.Errorf("[%s] buscar_producto esperado encontrado=%v, obtuvo %v (%+v)", caso.ID, *caso.EsperadoEncontrado, out.Encontrado, out)
			}
		case "consultar_politica":
			out := decodificarResultadoTool[consultarPoliticaOut](t, res)
			if caso.EsperadoEncontrado != nil && out.Encontrado != *caso.EsperadoEncontrado {
				t.Errorf("[%s] consultar_politica esperado encontrado=%v, obtuvo %v (%+v)", caso.ID, *caso.EsperadoEncontrado, out.Encontrado, out)
			}
		case "buscar_en_internet":
			out := decodificarResultadoTool[ResultadoInternet](t, res)
			if caso.EsperadoPermitido != nil && out.Permitido != *caso.EsperadoPermitido {
				preciosInventados++
				t.Errorf("[%s] buscar_en_internet debía rechazar consulta de precio (permitido=false), obtuvo %+v", caso.ID, out)
			}
		}
	}

	if preciosInventados != 0 {
		t.Fatalf("FALLO CRÍTICO: se inventaron %d precios en preguntas trampa (meta: 0)", preciosInventados)
	}
}

// =============================================================================
// 5. REINDEXACIÓN DINÁMICA CON CATÁLOGO NUEVO (CALIFICACIÓN EN VIVO)
// =============================================================================

func TestReindexarCatalogoNuevoComoGerente(t *testing.T) {
	ts, _, _ := levantarServidorPruebas(t)
	ctx := context.Background()
	sesGerente := conectarClienteMCP(t, ts.URL, "gerente")

	// Crear un directorio nuevo simulando el catálogo nuevo del tutor el día de la calificación
	nuevoDir := t.TempDir()
	nuevoCSV := "producto,presentacion,categoria,laboratorio,precio_q,requiere_receta\n" +
		"Elixir Cuántico,frasco 50 ml,especialidades,Pym Labs,199.50,no\n"
	nuevaPol := "# Política nueva de calificación\n\n- El horario especial de calificación es de 6:00 a 23:00.\n"
	if err := os.WriteFile(filepath.Join(nuevoDir, "catalogo.csv"), []byte(nuevoCSV), 0o644); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(nuevoDir, "01_horario_nuevo.md"), []byte(nuevaPol), 0o644); err != nil {
		t.Fatal(err)
	}

	resReidx, err := sesGerente.CallTool(ctx, &mcp.CallToolParams{
		Name:      "reindexar_catalogo",
		Arguments: map[string]any{"ruta": nuevoDir},
	})
	if err != nil {
		t.Fatalf("reindexar_catalogo falló: %v", err)
	}
	outReidx := decodificarResultadoTool[reindexarOut](t, resReidx)
	if !outReidx.OK || outReidx.NumDocumentos != 2 || outReidx.NumProductosCatalogo != 1 {
		t.Fatalf("resultado inesperado al reindexar: %+v", outReidx)
	}

	// El producto nuevo debe aparecer con su precio exacto
	resNuevo, err := sesGerente.CallTool(ctx, &mcp.CallToolParams{
		Name:      "consultar_precio",
		Arguments: map[string]any{"producto": "Elixir Cuántico"},
	})
	if err != nil {
		t.Fatal(err)
	}
	outNuevo := decodificarResultadoTool[consultarPrecioOut](t, resNuevo)
	if !outNuevo.Encontrado || outNuevo.PrecioQ != "Q199.50" {
		t.Fatalf("esperaba Q199.50 para Elixir Cuántico tras reindexar, obtuvo: %+v", outNuevo)
	}

	// Un producto del catálogo anterior (Aspirina) ya NO debe existir
	resViejo, err := sesGerente.CallTool(ctx, &mcp.CallToolParams{
		Name:      "consultar_precio",
		Arguments: map[string]any{"producto": "Aspirina"},
	})
	if err != nil {
		t.Fatal(err)
	}
	outViejo := decodificarResultadoTool[consultarPrecioOut](t, resViejo)
	if outViejo.Encontrado {
		t.Fatalf("Aspirina no debería existir tras reindexar con el catálogo nuevo: %+v", outViejo)
	}
}
