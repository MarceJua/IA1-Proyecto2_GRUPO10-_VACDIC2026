// Servidor 4 · Base de datos (MCP, Streamable HTTP en :8004/mcp). Acceso de solo lectura a la
// base de la farmacia: un grupo de conexiones por rol (usuarios de roles.sql).
package main

import (
	"context"
	"log"
	"net/http"
	"time"
)

func main() {
	cfg := cargarConfig()
	pools, err := abrirPools(context.Background(), cfg)
	if err != nil {
		log.Fatalf("base de datos: %v", err)
	}
	defer pools.cerrar()

	srv := &http.Server{
		Addr:              ":" + cfg.Puerto,
		Handler:           nuevoHandler(cfg, pools),
		ReadHeaderTimeout: 10 * time.Second,
	}
	log.Printf("servidor base_datos escuchando en :%s/mcp", cfg.Puerto)
	log.Fatal(srv.ListenAndServe())
}
