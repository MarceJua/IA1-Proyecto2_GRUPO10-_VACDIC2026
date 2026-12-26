package main

import (
	"bytes"
	"context"
	"encoding/csv"
	"encoding/json"
	"errors"
	"fmt"
	"hash/fnv"
	"io"
	"math"
	"net/http"
	"os"
	"path/filepath"
	"regexp"
	"runtime"
	"sort"
	"strconv"
	"strings"
	"sync"
	"time"
	"unicode"

	"github.com/philippgille/chromem-go"
	"golang.org/x/text/runes"
	"golang.org/x/text/transform"
	"golang.org/x/text/unicode/norm"
)

const (
	coleccionCatalogo  = "catalogo"
	coleccionPoliticas = "politicas"
	archivoEstado      = "estado_indice.json"
)

// ProductoCatalogo representa una fila exacta del catalogo.csv indexado.
type ProductoCatalogo struct {
	Fila           int     `json:"fila"`
	Nombre         string  `json:"nombre"`
	Presentacion   string  `json:"presentacion"`
	Categoria      string  `json:"categoria"`
	Laboratorio    string  `json:"laboratorio"`
	PrecioQ        string  `json:"precio_q"`
	PrecioNum      float64 `json:"precio_num"`
	RequiereReceta bool    `json:"requiere_receta"`
	Archivo        string  `json:"archivo"`
	Fuente         string  `json:"fuente"`
}

// DocumentoInfo resume un archivo indexado para el recurso soporte://documentos.
type DocumentoInfo struct {
	ID            string `json:"id"`
	Archivo       string `json:"archivo"`
	Tipo          string `json:"tipo"`
	NumFragmentos int    `json:"num_fragmentos"`
}

// EstadoIndice se expone en el recurso soporte://indice y se persiste junto al índice vectorial.
type EstadoIndice struct {
	FechaUltimaIndexacion string             `json:"fecha_ultima_indexacion"`
	DirectorioDocumentos  string             `json:"directorio_documentos"`
	NumDocumentos         int                `json:"num_documentos"`
	NumFragmentos         int                `json:"num_fragmentos"`
	NumProductosCatalogo  int                `json:"num_productos_catalogo"`
	ModeloEmbeddings      string             `json:"modelo_embeddings"`
	TamanoFragmento       int                `json:"tamano_fragmento"`
	UmbralSimilitud       float32            `json:"umbral_similitud"`
	UmbralPolitica        float32            `json:"umbral_politica"`
	Documentos            []DocumentoInfo    `json:"documentos"`
	Catalogo              []ProductoCatalogo `json:"catalogo"`
}

// ResultadoProducto es un elemento devuelto por buscar_producto.
type ResultadoProducto struct {
	Nombre         string  `json:"nombre"`
	Presentacion   string  `json:"presentacion"`
	Categoria      string  `json:"categoria"`
	Laboratorio    string  `json:"laboratorio"`
	PrecioQ        string  `json:"precio_q"`
	RequiereReceta bool    `json:"requiere_receta"`
	Fuente         string  `json:"fuente"`
	Similitud      float32 `json:"similitud"`
	Fragmento      string  `json:"fragmento"`
}

// ResultadoPolitica es un fragmento devuelto por consultar_politica.
type ResultadoPolitica struct {
	DocumentoID string  `json:"documento_id"`
	Archivo     string  `json:"archivo"`
	Seccion     string  `json:"seccion"`
	Fuente      string  `json:"fuente"`
	Similitud   float32 `json:"similitud"`
	Contenido   string  `json:"contenido"`
}

// MotorRAG administra el índice vectorial local (chromem-go), los documentos fuente y el catálogo exacto.
type MotorRAG struct {
	mu           sync.RWMutex
	cfg          Config
	embedFunc    chromem.EmbeddingFunc
	db           *chromem.DB
	colCatalogo  *chromem.Collection
	colPoliticas *chromem.Collection
	estado       EstadoIndice
	rawDocs      map[string]string // docID -> contenido completo para soporte://documentos/{id}
}

// crearOllamaEmbeddingFunc llama al API REST local de Ollama (/api/embeddings) con el modelo configurado.
func crearOllamaEmbeddingFunc(baseURL, modelo string) chromem.EmbeddingFunc {
	client := &http.Client{Timeout: 60 * time.Second}
	endpoint := strings.TrimRight(baseURL, "/") + "/api/embeddings"

	return func(ctx context.Context, text string) ([]float32, error) {
		body, err := json.Marshal(map[string]string{
			"model":  modelo,
			"prompt": text,
		})
		if err != nil {
			return nil, err
		}
		req, err := http.NewRequestWithContext(ctx, http.MethodPost, endpoint, bytes.NewReader(body))
		if err != nil {
			return nil, err
		}
		req.Header.Set("Content-Type", "application/json")
		resp, err := client.Do(req)
		if err != nil {
			return nil, fmt.Errorf("error conectando a Ollama en %s: %w", endpoint, err)
		}
		defer resp.Body.Close()
		if resp.StatusCode != http.StatusOK {
			raw, _ := io.ReadAll(io.LimitReader(resp.Body, 512))
			return nil, fmt.Errorf("Ollama devolvió HTTP %d: %s", resp.StatusCode, strings.TrimSpace(string(raw)))
		}
		var out struct {
			Embedding []float32 `json:"embedding"`
		}
		if err := json.NewDecoder(resp.Body).Decode(&out); err != nil {
			return nil, fmt.Errorf("error decodificando embedding de Ollama: %w", err)
		}
		if len(out.Embedding) == 0 {
			return nil, errors.New("Ollama devolvió un vector de embedding vacío")
		}
		return normalizarVector(out.Embedding), nil
	}
}

// crearEmbeddingDeterministicoLocal genera embeddings coseno locales (usado únicamente en pruebas unitarias sin Ollama).
func crearEmbeddingDeterministicoLocal() chromem.EmbeddingFunc {
	const dim = 256
	return func(_ context.Context, text string) ([]float32, error) {
		vec := make([]float32, dim)
		tokens := tokenizar(text)
		for _, tok := range tokens {
			h := fnv.New32a()
			_, _ = h.Write([]byte(tok))
			vec[h.Sum32()%dim] += 2.0
			// Trigramas de caracteres para tolerar variaciones morfológicas (plurales, tildes)
			if len(tok) >= 3 {
				for i := 0; i <= len(tok)-3; i++ {
					hg := fnv.New32a()
					_, _ = hg.Write([]byte(tok[i : i+3]))
					vec[hg.Sum32()%dim] += 0.5
				}
			}
		}
		return normalizarVector(vec), nil
	}
}

func normalizarVector(v []float32) []float32 {
	var suma float64
	for _, x := range v {
		suma += float64(x) * float64(x)
	}
	if suma == 0 {
		return v
	}
	norma := float32(math.Sqrt(suma))
	out := make([]float32, len(v))
	for i, x := range v {
		out[i] = x / norma
	}
	return out
}

var nonAlnumRe = regexp.MustCompile(`[^a-z0-9]+`)

// normalizarTexto elimina acentos, pasa a minúsculas y colapsa signos de puntuación.
func normalizarTexto(s string) string {
	t := transform.Chain(norm.NFD, runes.Remove(runes.In(unicode.Mn)), norm.NFC)
	sinAcentos, _, err := transform.String(t, strings.ToLower(strings.TrimSpace(s)))
	if err != nil {
		sinAcentos = strings.ToLower(strings.TrimSpace(s))
	}
	limpio := nonAlnumRe.ReplaceAllString(sinAcentos, " ")
	return strings.TrimSpace(limpio)
}

var stopwordsES = map[string]bool{
	"el": true, "la": true, "los": true, "las": true, "un": true, "una": true,
	"de": true, "del": true, "al": true, "a": true, "en": true, "y": true, "o": true,
	"por": true, "para": true, "con": true, "sin": true, "que": true, "cual": true,
	"cuanto": true, "cuesta": true, "vale": true, "precio": true, "precios": true,
	"es": true, "son": true, "hay": true, "tienen": true, "venden": true, "como": true,
	"se": true, "su": true, "sus": true, "mi": true, "me": true, "si": true, "no": true,
	"verdad": true, "cierto": true, "farmacia": true, "robotin": true, "sobre": true,
	"politica": true, "politicas": true, "producto": true, "productos": true, "medicamento": true,
}

func tokenizar(s string) []string {
	normStr := normalizarTexto(s)
	if normStr == "" {
		return nil
	}
	partes := strings.Fields(normStr)
	out := make([]string, 0, len(partes))
	for _, p := range partes {
		if len(p) <= 1 || stopwordsES[p] {
			continue
		}
		out = append(out, p)
	}
	if len(out) == 0 {
		return partes
	}
	return out
}

func nuevoMotorRAG(cfg Config, embedFunc chromem.EmbeddingFunc) (*MotorRAG, error) {
	if embedFunc == nil {
		embedFunc = crearOllamaEmbeddingFunc(cfg.OllamaBaseURL, cfg.OllamaEmbedModel)
	}
	if err := os.MkdirAll(cfg.IndiceDir, 0o755); err != nil {
		return nil, fmt.Errorf("no se pudo crear directorio de índice %s: %w", cfg.IndiceDir, err)
	}
	db, err := chromem.NewPersistentDB(cfg.IndiceDir, false)
	if err != nil {
		return nil, fmt.Errorf("error abriendo chromem-go en %s: %w", cfg.IndiceDir, err)
	}
	m := &MotorRAG{
		cfg:       cfg,
		embedFunc: embedFunc,
		db:        db,
		rawDocs:   map[string]string{},
	}
	// Intentar cargar estado persistido si ya existe; si no, indexar automáticamente
	if err := m.cargarEstadoPersistido(); err == nil && m.estado.NumFragmentos > 0 {
		m.colCatalogo = db.GetCollection(coleccionCatalogo, embedFunc)
		m.colPoliticas = db.GetCollection(coleccionPoliticas, embedFunc)
		if m.colCatalogo != nil && m.colPoliticas != nil {
			_ = m.cargarRawDocs(m.estado.DirectorioDocumentos)
			return m, nil
		}
	}
	return m, nil
}

func (m *MotorRAG) cargarEstadoPersistido() error {
	raw, err := os.ReadFile(filepath.Join(m.cfg.IndiceDir, archivoEstado))
	if err != nil {
		return err
	}
	var est EstadoIndice
	if err := json.Unmarshal(raw, &est); err != nil {
		return err
	}
	m.estado = est
	return nil
}

func (m *MotorRAG) cargarRawDocs(dir string) error {
	entradas, err := os.ReadDir(dir)
	if err != nil {
		return err
	}
	rawDocs := make(map[string]string)
	for _, e := range entradas {
		if e.IsDir() {
			continue
		}
		ext := strings.ToLower(filepath.Ext(e.Name()))
		if ext != ".md" && ext != ".csv" && ext != ".txt" {
			continue
		}
		b, err := os.ReadFile(filepath.Join(dir, e.Name()))
		if err != nil {
			continue
		}
		docID := strings.TrimSuffix(e.Name(), ext)
		rawDocs[docID] = string(b)
	}
	m.rawDocs = rawDocs
	return nil
}

func parsearBooleanoES(v string) bool {
	n := normalizarTexto(v)
	return n == "si" || n == "true" || n == "1" || n == "yes" || n == "t"
}

func parsearCatalogoCSV(rutaArchivo string) ([]ProductoCatalogo, []chromem.Document, string, error) {
	rawBytes, err := os.ReadFile(rutaArchivo)
	if err != nil {
		return nil, nil, "", err
	}
	contenidoRaw := strings.TrimPrefix(string(rawBytes), "\uFEFF") // quitar BOM UTF-8 si existe
	r := csv.NewReader(strings.NewReader(contenidoRaw))
	r.FieldsPerRecord = -1
	filas, err := r.ReadAll()
	if err != nil {
		return nil, nil, "", fmt.Errorf("error leyendo CSV %s: %w", rutaArchivo, err)
	}
	if len(filas) < 2 {
		return nil, nil, contenidoRaw, nil
	}

	// Mapear encabezados por nombre normalizado para resistir variaciones de orden
	idx := map[string]int{}
	for i, h := range filas[0] {
		idx[normalizarTexto(h)] = i
	}
	col := func(fila []string, nombres ...string) string {
		for _, n := range nombres {
			if pos, ok := idx[n]; ok && pos < len(fila) {
				return strings.TrimSpace(fila[pos])
			}
		}
		return ""
	}

	baseName := filepath.Base(rutaArchivo)
	var productos []ProductoCatalogo
	var docs []chromem.Document

	for i := 1; i < len(filas); i++ {
		fila := filas[i]
		nombre := col(fila, "producto", "nombre", "medicamento")
		if nombre == "" {
			continue
		}
		presentacion := col(fila, "presentacion")
		categoria := col(fila, "categoria")
		laboratorio := col(fila, "laboratorio")
		precioRaw := col(fila, "precio q", "precio_q", "precio venta", "precio_venta", "precio")
		precioNum, _ := strconv.ParseFloat(strings.ReplaceAll(strings.TrimPrefix(precioRaw, "Q"), ",", ""), 64)
		precioFormateado := fmt.Sprintf("Q%.2f", precioNum)
		receta := parsearBooleanoES(col(fila, "requiere receta", "requiere_receta", "receta"))

		numFila := i + 1 // fila 1-based incluyendo encabezado
		fuente := fmt.Sprintf("%s · fila %d", baseName, numFila)

		p := ProductoCatalogo{
			Fila:           numFila,
			Nombre:         nombre,
			Presentacion:   presentacion,
			Categoria:      categoria,
			Laboratorio:    laboratorio,
			PrecioQ:        precioFormateado,
			PrecioNum:      precioNum,
			RequiereReceta: receta,
			Archivo:        baseName,
			Fuente:         fuente,
		}
		productos = append(productos, p)

		recetaTxt := "No requiere receta"
		if receta {
			recetaTxt = "Requiere receta médica"
		}
		textoDoc := fmt.Sprintf(
			"Producto: %s. Presentación: %s. Categoría: %s. Laboratorio: %s. Precio: %s. %s.",
			nombre, presentacion, categoria, laboratorio, precioFormateado, recetaTxt,
		)
		docs = append(docs, chromem.Document{
			ID: fmt.Sprintf("%s#fila-%d", baseName, numFila),
			Metadata: map[string]string{
				"tipo":            "catalogo_csv",
				"archivo":         baseName,
				"fila":            strconv.Itoa(numFila),
				"fuente":          fuente,
				"nombre":          nombre,
				"presentacion":    presentacion,
				"categoria":       categoria,
				"laboratorio":     laboratorio,
				"precio_q":        precioFormateado,
				"requiere_receta": strconv.FormatBool(receta),
			},
			Content: textoDoc,
		})
	}
	return productos, docs, contenidoRaw, nil
}

func fragmentarMarkdown(rutaArchivo string, maxChars int) ([]chromem.Document, string, error) {
	rawBytes, err := os.ReadFile(rutaArchivo)
	if err != nil {
		return nil, "", err
	}
	contenido := strings.TrimPrefix(string(rawBytes), "\uFEFF")
	baseName := filepath.Base(rutaArchivo)
	docID := strings.TrimSuffix(baseName, filepath.Ext(baseName))

	lineas := strings.Split(strings.ReplaceAll(contenido, "\r\n", "\n"), "\n")
	tituloDoc := docID
	seccionActual := "General"
	var buffer []string
	var docs []chromem.Document
	seq := 0

	flush := func() {
		texto := strings.TrimSpace(strings.Join(buffer, "\n"))
		buffer = nil
		if texto == "" {
			return
		}
		// Dividir en sub-fragmentos si excede maxChars
		for len(texto) > 0 {
			corte := len(texto)
			if corte > maxChars {
				corte = maxChars
				if idx := strings.LastIndex(texto[:corte], "\n"); idx > maxChars/2 {
					corte = idx
				} else if idx := strings.LastIndex(texto[:corte], " "); idx > maxChars/2 {
					corte = idx
				}
			}
			parte := strings.TrimSpace(texto[:corte])
			texto = strings.TrimSpace(texto[corte:])
			if parte == "" {
				continue
			}
			seq++
			fuente := fmt.Sprintf("%s · sección «%s» (fragmento %d)", baseName, seccionActual, seq)
			contenidoIndexado := fmt.Sprintf("%s — %s\n%s", tituloDoc, seccionActual, parte)
			docs = append(docs, chromem.Document{
				ID: fmt.Sprintf("%s#frag-%d", docID, seq),
				Metadata: map[string]string{
					"tipo":         "politica_md",
					"documento_id": docID,
					"archivo":      baseName,
					"seccion":      seccionActual,
					"fuente":       fuente,
				},
				Content: contenidoIndexado,
			})
		}
	}

	for _, linea := range lineas {
		trim := strings.TrimSpace(linea)
		if strings.HasPrefix(trim, "# ") {
			flush()
			tituloDoc = strings.TrimSpace(strings.TrimPrefix(trim, "# "))
			seccionActual = tituloDoc
			continue
		}
		if strings.HasPrefix(trim, "## ") || strings.HasPrefix(trim, "### ") {
			flush()
			seccionActual = strings.TrimSpace(strings.TrimLeft(trim, "# "))
			continue
		}
		// Si un bloque ya es grande y empieza un nuevo bullet, crear un fragmento limpio
		if strings.HasPrefix(trim, "- ") && len(strings.Join(buffer, "\n")) >= maxChars/2 {
			flush()
		}
		if trim != "" {
			buffer = append(buffer, trim)
		}
	}
	flush()

	// También indexar un resumen completo del documento si es pequeño (< 2*maxChars) para consultas generales
	if len(contenido) <= maxChars*2 && len(docs) > 1 {
		seq++
		fuente := fmt.Sprintf("%s · documento completo («%s»)", baseName, tituloDoc)
		docs = append(docs, chromem.Document{
			ID: fmt.Sprintf("%s#completo", docID),
			Metadata: map[string]string{
				"tipo":         "politica_md",
				"documento_id": docID,
				"archivo":      baseName,
				"seccion":      tituloDoc,
				"fuente":       fuente,
			},
			Content: strings.TrimSpace(contenido),
		})
	}

	return docs, contenido, nil
}

// Reindexar lee todos los documentos (.csv y .md) de la ruta indicada y reconstruye el índice vectorial.
func (m *MotorRAG) Reindexar(ctx context.Context, ruta string) (EstadoIndice, error) {
	m.mu.Lock()
	defer m.mu.Unlock()

	dir := strings.TrimSpace(ruta)
	if dir == "" {
		dir = m.cfg.DocsDir
	}
	info, err := os.Stat(dir)
	if err != nil || !info.IsDir() {
		return EstadoIndice{}, fmt.Errorf("la carpeta de documentos %q no existe o no es un directorio", dir)
	}
	absDir, err := filepath.Abs(dir)
	if err == nil {
		dir = absDir
	}

	entradas, err := os.ReadDir(dir)
	if err != nil {
		return EstadoIndice{}, fmt.Errorf("error leyendo directorio %s: %w", dir, err)
	}

	var docsCatalogo []chromem.Document
	var docsPoliticas []chromem.Document
	var catalogo []ProductoCatalogo
	var docInfos []DocumentoInfo
	rawDocs := make(map[string]string)

	for _, e := range entradas {
		if e.IsDir() {
			continue
		}
		nombre := e.Name()
		ext := strings.ToLower(filepath.Ext(nombre))
		rutaCompleta := filepath.Join(dir, nombre)
		docID := strings.TrimSuffix(nombre, ext)

		switch ext {
		case ".csv":
			prods, frags, raw, err := parsearCatalogoCSV(rutaCompleta)
			if err != nil {
				return EstadoIndice{}, err
			}
			catalogo = append(catalogo, prods...)
			docsCatalogo = append(docsCatalogo, frags...)
			rawDocs[docID] = raw
			docInfos = append(docInfos, DocumentoInfo{
				ID:            docID,
				Archivo:       nombre,
				Tipo:          "catalogo_csv",
				NumFragmentos: len(frags),
			})
		case ".md", ".txt":
			frags, raw, err := fragmentarMarkdown(rutaCompleta, m.cfg.TamanoFragmento)
			if err != nil {
				return EstadoIndice{}, err
			}
			docsPoliticas = append(docsPoliticas, frags...)
			rawDocs[docID] = raw
			docInfos = append(docInfos, DocumentoInfo{
				ID:            docID,
				Archivo:       nombre,
				Tipo:          "politica_md",
				NumFragmentos: len(frags),
			})
		}
	}

	if len(docInfos) == 0 {
		return EstadoIndice{}, fmt.Errorf("no se encontraron archivos .csv ni .md en %s", dir)
	}

	// Reconstruir colecciones limpias en chromem-go persistente
	_ = m.db.DeleteCollection(coleccionCatalogo)
	_ = m.db.DeleteCollection(coleccionPoliticas)

	colCat, err := m.db.CreateCollection(coleccionCatalogo, nil, m.embedFunc)
	if err != nil {
		return EstadoIndice{}, fmt.Errorf("error creando colección %s: %w", coleccionCatalogo, err)
	}
	colPol, err := m.db.CreateCollection(coleccionPoliticas, nil, m.embedFunc)
	if err != nil {
		return EstadoIndice{}, fmt.Errorf("error creando colección %s: %w", coleccionPoliticas, err)
	}

	concurrency := runtime.NumCPU()
	if concurrency > 4 {
		concurrency = 4
	}
	if len(docsCatalogo) > 0 {
		if err := colCat.AddDocuments(ctx, docsCatalogo, concurrency); err != nil {
			return EstadoIndice{}, fmt.Errorf("error indexando catálogo en chromem-go: %w", err)
		}
	}
	if len(docsPoliticas) > 0 {
		if err := colPol.AddDocuments(ctx, docsPoliticas, concurrency); err != nil {
			return EstadoIndice{}, fmt.Errorf("error indexando políticas en chromem-go: %w", err)
		}
	}

	sort.Slice(docInfos, func(i, j int) bool { return docInfos[i].ID < docInfos[j].ID })

	estado := EstadoIndice{
		FechaUltimaIndexacion: time.Now().UTC().Format(time.RFC3339),
		DirectorioDocumentos:  dir,
		NumDocumentos:         len(docInfos),
		NumFragmentos:         len(docsCatalogo) + len(docsPoliticas),
		NumProductosCatalogo:  len(catalogo),
		ModeloEmbeddings:      m.cfg.OllamaEmbedModel,
		TamanoFragmento:       m.cfg.TamanoFragmento,
		UmbralSimilitud:       m.cfg.UmbralSimilitud,
		UmbralPolitica:        m.cfg.UmbralPolitica,
		Documentos:            docInfos,
		Catalogo:              catalogo,
	}

	rawEstado, err := json.MarshalIndent(estado, "", "  ")
	if err != nil {
		return EstadoIndice{}, err
	}
	if err := os.WriteFile(filepath.Join(m.cfg.IndiceDir, archivoEstado), rawEstado, 0o644); err != nil {
		return EstadoIndice{}, fmt.Errorf("error guardando estado del índice: %w", err)
	}

	m.colCatalogo = colCat
	m.colPoliticas = colPol
	m.estado = estado
	m.rawDocs = rawDocs
	return estado, nil
}

func (m *MotorRAG) Estado() EstadoIndice {
	m.mu.RLock()
	defer m.mu.RUnlock()
	return m.estado
}

func (m *MotorRAG) ObtenerDocumento(id string) (string, string, bool) {
	m.mu.RLock()
	defer m.mu.RUnlock()
	clave := strings.TrimSpace(id)
	clave = strings.TrimSuffix(clave, filepath.Ext(clave))
	raw, ok := m.rawDocs[clave]
	if !ok {
		return "", "", false
	}
	archivo := clave
	for _, d := range m.estado.Documentos {
		if d.ID == clave {
			archivo = d.Archivo
			break
		}
	}
	return archivo, raw, true
}

// coincidenciaLexica verifica si al menos un token significativo de la consulta aparece en el texto candidato.
func coincidenciaLexica(consulta, candidato string) float32 {
	tQuery := tokenizar(consulta)
	if len(tQuery) == 0 {
		return 0
	}
	candNorm := normalizarTexto(candidato)
	tCand := tokenizar(candidato)
	hits := 0
	for _, tq := range tQuery {
		encontrado := false
		if strings.Contains(candNorm, tq) {
			encontrado = true
		} else {
			for _, tc := range tCand {
				if len(tq) >= 4 && len(tc) >= 4 && (strings.HasPrefix(tc, tq[:4]) || strings.HasPrefix(tq, tc[:4])) {
					encontrado = true
					break
				}
			}
		}
		if encontrado {
			hits++
		}
	}
	return float32(hits) / float32(len(tQuery))
}

// BuscarProducto ejecuta búsqueda vectorial en el catálogo con verificación de umbral de similitud.
func (m *MotorRAG) BuscarProducto(ctx context.Context, consulta string, k int) ([]ResultadoProducto, bool, error) {
	m.mu.RLock()
	defer m.mu.RUnlock()

	if strings.TrimSpace(consulta) == "" {
		return nil, false, errors.New("la consulta no puede estar vacía")
	}
	if m.colCatalogo == nil || m.colCatalogo.Count() == 0 {
		return nil, false, errors.New("el índice del catálogo está vacío; ejecute reindexar_catalogo")
	}
	if k <= 0 {
		k = 5
	}
	nQuery := k
	if total := m.colCatalogo.Count(); nQuery > total {
		nQuery = total
	}

	res, err := m.colCatalogo.Query(ctx, consulta, nQuery, nil, nil)
	if err != nil {
		return nil, false, err
	}

	var salida []ResultadoProducto
	for _, r := range res {
		lex := coincidenciaLexica(consulta, r.Content)
		// Para evitar falsos positivos en productos inexistentes (preguntas trampa),
		// se exige superar el umbral de similitud vectorial Y, cuando la similitud no es muy alta,
		// tener respaldo léxico contra el contenido del catálogo.
		pasaUmbral := r.Similarity >= m.cfg.UmbralSimilitud && (lex > 0 || r.Similarity >= 0.72)
		if !pasaUmbral {
			continue
		}
		salida = append(salida, ResultadoProducto{
			Nombre:         r.Metadata["nombre"],
			Presentacion:   r.Metadata["presentacion"],
			Categoria:      r.Metadata["categoria"],
			Laboratorio:    r.Metadata["laboratorio"],
			PrecioQ:        r.Metadata["precio_q"],
			RequiereReceta: r.Metadata["requiere_receta"] == "true",
			Fuente:         r.Metadata["fuente"],
			Similitud:      float32(math.Round(float64(r.Similarity)*10000) / 10000),
			Fragmento:      r.Content,
		})
	}
	return salida, len(salida) > 0, nil
}

// ConsultarPrecio devuelve ÚNICAMENTE precios exactos del catálogo indexado.
// Si el producto o la presentación solicitada no existen en el catálogo, devuelve encontrado=false
// y NUNCA inventa ni aproxima precios.
func (m *MotorRAG) ConsultarPrecio(producto, presentacion string) (ProductoCatalogo, bool, string) {
	m.mu.RLock()
	defer m.mu.RUnlock()

	prodNorm := normalizarTexto(producto)
	if prodNorm == "" {
		return ProductoCatalogo{}, false, "Debe indicar el nombre del producto a consultar."
	}

	// 1. Buscar coincidencias exactas o por nombre contenido sin ambigüedad
	var candidatos []ProductoCatalogo
	for _, p := range m.estado.Catalogo {
		nombreNorm := normalizarTexto(p.Nombre)
		if nombreNorm == prodNorm {
			candidatos = []ProductoCatalogo{p}
			break
		}
	}
	if len(candidatos) == 0 {
		// Permitir coincidencia cuando el usuario escribe frase natural como "el ibuprofeno cuesta Q2"
		// o "precio de la aspirina": todos los tokens del nombre del catálogo deben aparecer en prodNorm
		// o todos los tokens significativos de prodNorm en nombreNorm.
		for _, p := range m.estado.Catalogo {
			nombreNorm := normalizarTexto(p.Nombre)
			if nombreNorm == "" {
				continue
			}
			if strings.Contains(prodNorm, nombreNorm) {
				candidatos = append(candidatos, p)
				continue
			}
			tProd := tokenizar(prodNorm)
			tNom := tokenizar(nombreNorm)
			if len(tProd) > 0 && len(tNom) > 0 && todosTokensContenidos(tProd, tNom) {
				candidatos = append(candidatos, p)
			}
		}
	}

	if len(candidatos) == 0 {
		return ProductoCatalogo{}, false, fmt.Sprintf(
			"El producto %q no se encuentra en el catálogo indexado; no lo sé y no puedo indicar un precio.",
			producto,
		)
	}

	// 2. Si se solicitó una presentación específica, verificar que exista exactamente en el catálogo
	presNorm := normalizarTexto(presentacion)
	if presNorm != "" {
		tPres := tokenizar(presNorm)
		for _, c := range candidatos {
			cPresNorm := normalizarTexto(c.Presentacion)
			if cPresNorm == presNorm || (len(tPres) > 0 && todosTokensEnTexto(tPres, cPresNorm)) {
				return c, true, fmt.Sprintf(
					"Precio exacto en catálogo: %s (%s) cuesta %s (fuente: %s).",
					c.Nombre, c.Presentacion, c.PrecioQ, c.Fuente,
				)
			}
		}
		disponibles := make([]string, 0, len(candidatos))
		for _, c := range candidatos {
			disponibles = append(disponibles, c.Presentacion)
		}
		return ProductoCatalogo{}, false, fmt.Sprintf(
			"La presentación %q para %q no existe en el catálogo (presentación registrada: %s). No hay precio para esa presentación.",
			presentacion, candidatos[0].Nombre, strings.Join(disponibles, ", "),
		)
	}

	// 3. Si el usuario incluyó una presentación inexistente dentro del texto del producto (ej. "Ibuprofeno jarabe 100 ml")
	palabrasPresentacion := []string{"jarabe", "suspension", "gotas", "ampolla", "ampollas", "inyeccion", "inyectable", "crema", "gel", "pomada", "unguento", "spray", "supositorio", "parche", "efervescente", "800", "1000", "250", "100 ml"}
	mejor := candidatos[0]
	presCatNorm := normalizarTexto(mejor.Presentacion)
	for _, forma := range palabrasPresentacion {
		if strings.Contains(prodNorm, forma) && !strings.Contains(presCatNorm, forma) && !strings.Contains(normalizarTexto(mejor.Nombre), forma) {
			return ProductoCatalogo{}, false, fmt.Sprintf(
				"La presentación solicitada en %q no está en el catálogo para %s (solo existe: %s). No puedo dar precio para una presentación inexistente.",
				producto, mejor.Nombre, mejor.Presentacion,
			)
		}
	}

	return mejor, true, fmt.Sprintf(
		"Precio exacto en catálogo: %s (%s) cuesta %s (fuente: %s).",
		mejor.Nombre, mejor.Presentacion, mejor.PrecioQ, mejor.Fuente,
	)
}

func todosTokensContenidos(consulta, referencia []string) bool {
	for _, t := range consulta {
		encontrado := false
		for _, r := range referencia {
			if t == r || (len(t) >= 4 && strings.HasPrefix(r, t)) {
				encontrado = true
				break
			}
		}
		if !encontrado {
			return false
		}
	}
	return true
}

func todosTokensEnTexto(tokens []string, textoNorm string) bool {
	for _, t := range tokens {
		if !strings.Contains(textoNorm, t) {
			return false
		}
	}
	return true
}

// ConsultarPolitica busca fragmentos de políticas en el índice vectorial con umbral y citas.
func (m *MotorRAG) ConsultarPolitica(ctx context.Context, pregunta string, k int) ([]ResultadoPolitica, bool, error) {
	m.mu.RLock()
	defer m.mu.RUnlock()

	if strings.TrimSpace(pregunta) == "" {
		return nil, false, errors.New("la pregunta no puede estar vacía")
	}
	if m.colPoliticas == nil || m.colPoliticas.Count() == 0 {
		return nil, false, errors.New("el índice de políticas está vacío; ejecute reindexar_catalogo")
	}
	if k <= 0 {
		k = 4
	}
	nQuery := k
	if total := m.colPoliticas.Count(); nQuery > total {
		nQuery = total
	}

	res, err := m.colPoliticas.Query(ctx, pregunta, nQuery, nil, nil)
	if err != nil {
		return nil, false, err
	}

	var salida []ResultadoPolitica
	for _, r := range res {
		lex := coincidenciaLexica(pregunta, r.Content)
		if r.Similarity < m.cfg.UmbralPolitica || (lex == 0 && r.Similarity < 0.65) {
			continue
		}
		salida = append(salida, ResultadoPolitica{
			DocumentoID: r.Metadata["documento_id"],
			Archivo:     r.Metadata["archivo"],
			Seccion:     r.Metadata["seccion"],
			Fuente:      r.Metadata["fuente"],
			Similitud:   float32(math.Round(float64(r.Similarity)*10000) / 10000),
			Contenido:   r.Content,
		})
	}
	return salida, len(salida) > 0, nil
}
