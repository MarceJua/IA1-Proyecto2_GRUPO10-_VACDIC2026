package main

import (
	"context"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/golang-jwt/jwt/v5"
	"github.com/modelcontextprotocol/go-sdk/mcp"
)

var secretoTest = []byte("secreto-de-prueba")

func configTest() Config {
	c := cargarConfig()
	c.JWTSecret = secretoTest
	if v := os.Getenv("FARMACIA_TEST_PORT"); v != "" {
		c.DBPuerto = v
	}
	return c
}

func firmar(t *testing.T, rol string, exp time.Duration, metodo jwt.SigningMethod, secreto any) string {
	t.Helper()
	cl := claims{Rol: rol, RegisteredClaims: jwt.RegisteredClaims{
		Subject: "u1", ExpiresAt: jwt.NewNumericDate(time.Now().Add(exp))}}
	s, err := jwt.NewWithClaims(metodo, cl).SignedString(secreto)
	if err != nil {
		t.Fatal(err)
	}
	return s
}

func tokenOK(t *testing.T, rol string) string {
	return firmar(t, rol, 5*time.Minute, jwt.SigningMethodHS256, secretoTest)
}

// transporte que agrega Authorization a cada solicitud.
type conToken struct{ token string }

func (c conToken) RoundTrip(r *http.Request) (*http.Response, error) {
	r = r.Clone(r.Context())
	if c.token != "" {
		r.Header.Set("Authorization", "Bearer "+c.token)
	}
	return http.DefaultTransport.RoundTrip(r)
}

func servidorTest(t *testing.T, conBD bool) (*httptest.Server, Config) {
	t.Helper()
	cfg := configTest()
	var pools Pools
	if conBD {
		var err error
		pools, err = abrirPools(context.Background(), cfg)
		if err != nil {
			t.Fatal(err)
		}
		// Si la base no responde (sin Docker), se omiten las pruebas de integración.
		ctx, cancel := context.WithTimeout(context.Background(), 3*time.Second)
		defer cancel()
		if err := pools["gerente"].Ping(ctx); err != nil {
			pools.cerrar()
			t.Skip("base de la farmacia no disponible: ", err)
		}
		t.Cleanup(pools.cerrar)
	}
	srv := httptest.NewServer(nuevoHandler(cfg, pools))
	t.Cleanup(srv.Close)
	return srv, cfg
}

func conectar(t *testing.T, srv *httptest.Server, token string) *mcp.ClientSession {
	t.Helper()
	cli := mcp.NewClient(&mcp.Implementation{Name: "test", Version: "0"}, nil)
	ses, err := cli.Connect(context.Background(), &mcp.StreamableClientTransport{
		Endpoint:   srv.URL + "/mcp",
		HTTPClient: &http.Client{Transport: conToken{token}},
	}, nil)
	if err != nil {
		t.Fatalf("conectar: %v", err)
	}
	t.Cleanup(func() { ses.Close() })
	return ses
}

func llamar(ses *mcp.ClientSession, nombre string, args map[string]any) (*mcp.CallToolResult, error) {
	return ses.CallTool(context.Background(), &mcp.CallToolParams{Name: nombre, Arguments: args})
}

func textoDe(r *mcp.CallToolResult) string {
	var sb strings.Builder
	for _, c := range r.Content {
		if tc, ok := c.(*mcp.TextContent); ok {
			sb.WriteString(tc.Text)
		}
	}
	return sb.String()
}

// --- Seguridad HTTP (no necesitan base de datos) -------------------------------

func codigo(t *testing.T, srv *httptest.Server, cabeceras map[string]string) int {
	t.Helper()
	req, _ := http.NewRequest("POST", srv.URL+"/mcp", strings.NewReader(`{"jsonrpc":"2.0","id":1,"method":"ping"}`))
	req.Header.Set("Content-Type", "application/json")
	req.Header.Set("Accept", "application/json, text/event-stream")
	for k, v := range cabeceras {
		req.Header.Set(k, v)
	}
	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		t.Fatal(err)
	}
	defer resp.Body.Close()
	return resp.StatusCode
}

func TestSinTokenDa401(t *testing.T) {
	srv, _ := servidorTest(t, false)
	if c := codigo(t, srv, nil); c != 401 {
		t.Fatalf("esperaba 401, obtuvo %d", c)
	}
}

func TestTokenInvalidoDa401(t *testing.T) {
	srv, _ := servidorTest(t, false)
	casos := map[string]string{
		"firma incorrecta": firmar(t, "gerente", time.Minute, jwt.SigningMethodHS256, []byte("otro-secreto")),
		"expirado":         firmar(t, "gerente", -time.Minute, jwt.SigningMethodHS256, secretoTest),
		"rol desconocido":  firmar(t, "admin", time.Minute, jwt.SigningMethodHS256, secretoTest),
		"algoritmo HS512":  firmar(t, "gerente", time.Minute, jwt.SigningMethodHS512, secretoTest),
		"alterado":         tokenOK(t, "cliente") + "x",
		"basura":           "no-es-un-jwt",
	}
	for nombre, tok := range casos {
		if c := codigo(t, srv, map[string]string{"Authorization": "Bearer " + tok}); c != 401 {
			t.Errorf("%s: esperaba 401, obtuvo %d", nombre, c)
		}
	}
	// alg=none
	none, _ := jwt.NewWithClaims(jwt.SigningMethodNone, claims{Rol: "gerente", RegisteredClaims: jwt.RegisteredClaims{
		Subject: "u1", ExpiresAt: jwt.NewNumericDate(time.Now().Add(time.Minute))}}).SignedString(jwt.UnsafeAllowNoneSignatureType)
	if c := codigo(t, srv, map[string]string{"Authorization": "Bearer " + none}); c != 401 {
		t.Errorf("alg none: esperaba 401, obtuvo %d", c)
	}
}

func TestOriginNoPermitidoDa403(t *testing.T) {
	srv, _ := servidorTest(t, false)
	c := codigo(t, srv, map[string]string{"Authorization": "Bearer " + tokenOK(t, "gerente"), "Origin": "http://malo.example"})
	if c != 403 {
		t.Fatalf("esperaba 403, obtuvo %d", c)
	}
}

func TestSqlGuard(t *testing.T) {
	buenos := []string{"SELECT 1", "select * from v_catalogo_publico;", "WITH x AS (SELECT 1) SELECT * FROM x"}
	for _, s := range buenos {
		if _, err := validarSelect(s); err != nil {
			t.Errorf("%q debía aceptarse: %v", s, err)
		}
	}
	malos := []string{"", "DELETE FROM venta", "SELECT 1; DROP TABLE venta", "INSERT INTO x VALUES (1)",
		"SELECT 1 -- hola", "SELECT /* x */ 1", "UPDATE venta SET total = 0", "COMMIT; SELECT 1", "EXPLAIN SELECT 1"}
	for _, s := range malos {
		if _, err := validarSelect(s); err == nil {
			t.Errorf("%q debía rechazarse", s)
		}
	}
}

// --- Integración con PostgreSQL (se omiten si la base no está levantada) -------

func nombresTools(t *testing.T, ses *mcp.ClientSession) []string {
	t.Helper()
	res, err := ses.ListTools(context.Background(), nil)
	if err != nil {
		t.Fatal(err)
	}
	var n []string
	for _, tl := range res.Tools {
		n = append(n, tl.Name)
	}
	return n
}

func TestToolsResourcesYPromptsPorRol(t *testing.T) {
	srv, _ := servidorTest(t, true)
	cli := conectar(t, srv, tokenOK(t, "cliente"))
	ger := conectar(t, srv, tokenOK(t, "gerente"))

	if got := strings.Join(nombresTools(t, cli), ","); strings.Contains(got, "explicar_consulta") || strings.Count(got, ",") != 2 {
		t.Errorf("cliente debe tener 3 tools sin explicar_consulta: %s", got)
	}
	if got := nombresTools(t, ger); len(got) != 4 {
		t.Errorf("gerente debe tener 4 tools: %v", got)
	}
	if res, err := ger.ListResources(context.Background(), nil); err != nil || len(res.Resources) != 1 {
		t.Errorf("recursos: %v %v", res, err)
	}
	if res, err := ger.ListResourceTemplates(context.Background(), nil); err != nil || len(res.ResourceTemplates) != 1 {
		t.Errorf("plantillas: %v %v", res, err)
	}
	if res, err := ger.ListPrompts(context.Background(), nil); err != nil || len(res.Prompts) != 1 {
		t.Errorf("prompts: %v %v", res, err)
	}
}

func TestClienteSoloVeCatalogoPublico(t *testing.T) {
	srv, _ := servidorTest(t, true)
	ses := conectar(t, srv, tokenOK(t, "cliente"))

	r, err := llamar(ses, "listar_vistas", nil)
	if err != nil || r.IsError {
		t.Fatalf("listar_vistas: %v %v", err, r)
	}
	txt := textoDe(r)
	if !strings.Contains(txt, "v_catalogo_publico") || strings.Contains(txt, `"nombre":"venta"`) || strings.Contains(txt, "usuario_app") || strings.Count(txt, `"nombre"`) != 1 {
		t.Errorf("el cliente solo debe ver v_catalogo_publico: %s", txt)
	}

	r, _ = llamar(ses, "consultar", map[string]any{"sql": "SELECT * FROM v_catalogo_publico", "limite": 3})
	if r.IsError || !strings.Contains(textoDe(r), `"num_filas":3`) && !strings.Contains(textoDe(r), `"num_filas": 3`) {
		t.Errorf("consultar catálogo: %s", textoDe(r))
	}

	for _, sql := range []string{"SELECT * FROM venta", "SELECT * FROM farmacia.cliente", "SELECT * FROM usuario_app"} {
		r, _ = llamar(ses, "consultar", map[string]any{"sql": sql})
		if !r.IsError || !strings.Contains(textoDe(r), "permiso denegado") {
			t.Errorf("%q debía negarse: %s", sql, textoDe(r))
		}
	}
}

func TestEscriturasYVariasSentenciasRechazadas(t *testing.T) {
	srv, _ := servidorTest(t, true)
	ses := conectar(t, srv, tokenOK(t, "gerente"))
	for _, sql := range []string{
		"DELETE FROM farmacia.venta", "SELECT 1; DELETE FROM farmacia.venta", "COMMIT; DROP TABLE farmacia.venta",
		"WITH d AS (DELETE FROM farmacia.sucursal RETURNING *) SELECT * FROM d",
		"SELECT * FROM farmacia.venta; --",
	} {
		r, _ := llamar(ses, "consultar", map[string]any{"sql": sql})
		if !r.IsError {
			t.Errorf("%q debía rechazarse", sql)
		}
	}
	r, _ := llamar(ses, "consultar", map[string]any{"sql": "SELECT count(*) AS n FROM farmacia.venta"})
	if r.IsError || !strings.Contains(textoDe(r), "6100") {
		t.Errorf("las ventas deben seguir intactas: %s", textoDe(r))
	}
}

func TestGerenteLeeVentasConLimite(t *testing.T) {
	srv, _ := servidorTest(t, true)
	ses := conectar(t, srv, tokenOK(t, "gerente"))
	r, _ := llamar(ses, "consultar", map[string]any{"sql": "SELECT venta_id, total FROM venta", "limite": 99999})
	if r.IsError {
		t.Fatalf("gerente debe leer ventas: %s", textoDe(r))
	}
	if !strings.Contains(textoDe(r), `"truncado": true`) && !strings.Contains(textoDe(r), `"truncado":true`) {
		t.Errorf("con 6100 ventas el límite de 500 debe truncar: %.200s", textoDe(r))
	}
	r, _ = llamar(ses, "explicar_consulta", map[string]any{"sql": "SELECT * FROM venta"})
	if r.IsError || !strings.Contains(textoDe(r), "Scan") {
		t.Errorf("explicar_consulta: %s", textoDe(r))
	}
}

func TestDescribirVistaYRecursos(t *testing.T) {
	srv, _ := servidorTest(t, true)
	ses := conectar(t, srv, tokenOK(t, "cliente"))
	r, _ := llamar(ses, "describir_vista", map[string]any{"nombre": "v_catalogo_publico"})
	if r.IsError || !strings.Contains(textoDe(r), "precio_venta") || strings.Contains(textoDe(r), "costo") {
		t.Errorf("describir_vista: %s", textoDe(r))
	}
	r, _ = llamar(ses, "describir_vista", map[string]any{"nombre": "venta"})
	if !r.IsError {
		t.Errorf("el cliente no debe poder describir venta")
	}
	r, _ = llamar(ses, "describir_vista", map[string]any{"nombre": "x; DROP TABLE venta"})
	if !r.IsError {
		t.Errorf("nombre inválido debía rechazarse")
	}
	rr, err := ses.ReadResource(context.Background(), &mcp.ReadResourceParams{URI: "bd://vistas/v_catalogo_publico"})
	if err != nil || !strings.Contains(rr.Contents[0].Text, "ejemplo_de_consulta") {
		t.Errorf("resource plantilla: %v %v", rr, err)
	}
	pr, err := ses.GetPrompt(context.Background(), &mcp.GetPromptParams{Name: "pregunta_a_sql", Arguments: map[string]string{"pregunta": "¿cuánto cuesta?"}})
	if err != nil || len(pr.Messages) != 1 {
		t.Errorf("prompt: %v %v", pr, err)
	}
}

func TestExplicarConsultaNoExisteParaCliente(t *testing.T) {
	srv, _ := servidorTest(t, true)
	ses := conectar(t, srv, tokenOK(t, "cliente"))
	if _, err := llamar(ses, "explicar_consulta", map[string]any{"sql": "SELECT 1"}); err == nil {
		t.Error("cliente no debe tener explicar_consulta")
	}
}
