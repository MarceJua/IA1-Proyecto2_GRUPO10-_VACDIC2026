// Servidor 2 MCP · Tarjeta de Soporte al Cliente (Go + RAG con Ollama y chromem-go).
// Expone Streamable HTTP en :8002/mcp con autenticación JWT HS256 y validación de Origin.
package main

import (
	"context"
	"flag"
	"fmt"
	"log"
	"net/http"
	"time"
)

func main() {
	reindexFlag := flag.Bool("reindexar", false, "Reindexa los documentos de soporte por línea de comandos y termina")
	rutaFlag := flag.String("ruta", "", "Carpeta de documentos (.md y catalogo.csv) para reindexar")
	tokenRolFlag := flag.String("token", "", "Genera un JWT HS256 de prueba para el rol indicado (cliente|farmaceutico|gerente) y termina")
	tokenHorasFlag := flag.Int("horas", 4, "Duración en horas del token de prueba generado con --token")
	flag.Parse()

	cfg := cargarConfig()

	// Utilidad opcional para generar tokens JWT de prueba (MCP Inspector)
	if *tokenRolFlag != "" {
		if len(cfg.JWTSecret) == 0 {
			log.Fatal("Defina JWT_SECRET en el entorno para firmar el token.")
		}
		tok, err := crearTokenPrueba(cfg.JWTSecret, *tokenRolFlag, *tokenRolFlag+"-inspector", time.Duration(*tokenHorasFlag)*time.Hour)
		if err != nil {
			log.Fatalf("error generando token: %v", err)
		}
		fmt.Println(tok)
		return
	}

	motor, err := nuevoMotorRAG(cfg, nil)
	if err != nil {
		log.Fatalf("error inicializando motor RAG: %v", err)
	}

	// Modo CLI para reindexar catálogo en calificación (PR2.pdf · Módulo 3)
	if *reindexFlag {
		ctx, cancel := context.WithTimeout(context.Background(), 3*time.Minute)
		defer cancel()
		est, err := motor.Reindexar(ctx, *rutaFlag)
		if err != nil {
			log.Fatalf("error reindexando catálogo: %v", err)
		}
		log.Printf("Reindexación completada: %d documentos, %d fragmentos (%d productos) desde %s",
			est.NumDocumentos, est.NumFragmentos, est.NumProductosCatalogo, est.DirectorioDocumentos)
		return
	}

	if len(cfg.JWTSecret) == 0 {
		log.Fatal("La variable de entorno JWT_SECRET es obligatoria.")
	}

	// Si el índice local está vacío al arrancar, construirlo automáticamente desde SOPORTE_DOCS_DIR
	if motor.Estado().NumFragmentos == 0 {
		log.Printf("Índice vectorial vacío; indexando documentos desde %s con Ollama (%s)...",
			cfg.DocsDir, cfg.OllamaEmbedModel)
		ctx, cancel := context.WithTimeout(context.Background(), 3*time.Minute)
		est, err := motor.Reindexar(ctx, cfg.DocsDir)
		cancel()
		if err != nil {
			log.Fatalf("no se pudo indexar automáticamente al arrancar: %v", err)
		}
		log.Printf("Índice inicial listo: %d documentos, %d fragmentos (%d productos)",
			est.NumDocumentos, est.NumFragmentos, est.NumProductosCatalogo)
	}

	addr := cfg.Host + ":" + cfg.Puerto
	srv := &http.Server{
		Addr:              addr,
		Handler:           nuevoHandler(cfg, motor),
		ReadHeaderTimeout: 10 * time.Second,
	}
	log.Printf("Servidor 2 MCP · Soporte escuchando en http://%s/mcp", addr)
	log.Fatal(srv.ListenAndServe())
}
