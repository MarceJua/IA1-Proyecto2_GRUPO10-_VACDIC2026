package main

import (
	"os"
	"path/filepath"
	"strconv"
	"strings"
)

// Config centraliza la configuración del Servidor 2 · Soporte (RAG) vía variables de entorno.
type Config struct {
	Host              string
	Puerto            string
	JWTSecret         []byte
	OllamaBaseURL     string
	OllamaEmbedModel  string
	DocsDir           string
	IndiceDir         string
	TamanoFragmento   int
	UmbralSimilitud   float32
	UmbralPolitica    float32
	OrigenesExtras    []string
	PermitirInternet  bool
}

func envStr(clave, defecto string) string {
	if v := strings.TrimSpace(os.Getenv(clave)); v != "" {
		return v
	}
	return defecto
}

func envInt(clave string, defecto int) int {
	if v := strings.TrimSpace(os.Getenv(clave)); v != "" {
		if n, err := strconv.Atoi(v); err == nil && n > 0 {
			return n
		}
	}
	return defecto
}

func envFloat32(clave string, defecto float32) float32 {
	if v := strings.TrimSpace(os.Getenv(clave)); v != "" {
		if f, err := strconv.ParseFloat(v, 32); err == nil && f >= 0 && f <= 1 {
			return float32(f)
		}
	}
	return defecto
}

func resolverDocsDirDefecto() string {
	candidatos := []string{
		"/datos/soporte_documentos",
		"../../base_datos_p2/soporte_documentos",
		"./soporte_documentos",
	}
	for _, c := range candidatos {
		if info, err := os.Stat(c); err == nil && info.IsDir() {
			if abs, err := filepath.Abs(c); err == nil {
				return abs
			}
			return c
		}
	}
	return "../../base_datos_p2/soporte_documentos"
}

func cargarConfig() Config {
	var origenes []string
	if raw := strings.TrimSpace(os.Getenv("ALLOWED_ORIGINS")); raw != "" {
		for _, o := range strings.Split(raw, ",") {
			if limpio := strings.TrimRight(strings.TrimSpace(o), "/"); limpio != "" {
				origenes = append(origenes, limpio)
			}
		}
	}
	return Config{
		Host:             envStr("HOST", "0.0.0.0"),
		Puerto:           envStr("PORT", "8002"),
		JWTSecret:        []byte(strings.TrimSpace(os.Getenv("JWT_SECRET"))),
		OllamaBaseURL:    strings.TrimRight(envStr("OLLAMA_BASE_URL", "http://localhost:11434"), "/"),
		OllamaEmbedModel: envStr("OLLAMA_EMBED_MODEL", "nomic-embed-text"),
		DocsDir:          envStr("SOPORTE_DOCS_DIR", resolverDocsDirDefecto()),
		IndiceDir:        envStr("INDICE_DIR", "./indice_vectorial"),
		TamanoFragmento:  envInt("TAMANO_FRAGMENTO", 600),
		UmbralSimilitud:  envFloat32("UMBRAL_SIMILITUD", 0.52),
		UmbralPolitica:   envFloat32("UMBRAL_POLITICA", 0.45),
		OrigenesExtras:   origenes,
		PermitirInternet: strings.ToLower(envStr("PERMITIR_INTERNET", "true")) != "false",
	}
}
