package main

import (
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"net/url"
	"regexp"
	"strings"
	"time"
)

var consultaProhibidaInternetRe = regexp.MustCompile(
	`(?i)\b(precio|precios|cuesta|cuestan|vale|valen|costo|costos|tarifa|descuento|quetzal|quetzales|existencia|existencias|stock|inventario|disponibilidad|disponible|disponibles|sucursal|sucursales)\b`,
)

// ResultadoInternet es la salida estructurada de buscar_en_internet.
type ResultadoInternet struct {
	Permitido     bool   `json:"permitido"`
	FuenteExterna bool   `json:"fuente_externa"`
	Consulta      string `json:"consulta"`
	Resumen       string `json:"resumen"`
	URL           string `json:"url,omitempty"`
	Advertencia   string `json:"advertencia"`
}

func esConsultaPrecioOExistencia(consulta string) bool {
	normStr := normalizarTexto(consulta)
	return consultaProhibidaInternetRe.MatchString(normStr)
}

// buscarEnInternetExterno consulta una API pública gratuita (Wikipedia ES) solo para
// información general fuera del catálogo, rechazando estrictamente precios o existencias.
func buscarEnInternetExterno(ctx context.Context, consulta string, habilitado bool) ResultadoInternet {
	limpia := strings.TrimSpace(consulta)
	if limpia == "" {
		return ResultadoInternet{
			Permitido:     false,
			FuenteExterna: true,
			Consulta:      consulta,
			Resumen:       "La consulta no puede estar vacía.",
			Advertencia:   "Consulta inválida.",
		}
	}

	if esConsultaPrecioOExistencia(limpia) {
		return ResultadoInternet{
			Permitido:     false,
			FuenteExterna: true,
			Consulta:      limpia,
			Resumen:       "Consulta rechazada: buscar_en_internet nunca puede utilizarse para precios ni existencias. Use consultar_precio o la tarjeta de Base de Datos.",
			Advertencia:   "Bloqueado por política de integridad: los precios salen únicamente del catálogo oficial y las existencias de la base de datos.",
		}
	}

	advertencia := "FUENTE EXTERNA (Internet): esta información no proviene del catálogo ni de las políticas oficiales de Farmacias Robotín y no sustituye el criterio médico."
	if !habilitado {
		return ResultadoInternet{
			Permitido:     true,
			FuenteExterna: true,
			Consulta:      limpia,
			Resumen:       "La búsqueda externa está deshabilitada en este entorno.",
			Advertencia:   advertencia,
		}
	}

	client := &http.Client{Timeout: 8 * time.Second}
	apiURL := "https://es.wikipedia.org/w/api.php?action=opensearch&limit=1&namespace=0&format=json&search=" + url.QueryEscape(limpia)
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, apiURL, nil)
	if err != nil {
		return ResultadoInternet{
			Permitido:     true,
			FuenteExterna: true,
			Consulta:      limpia,
			Resumen:       "No fue posible preparar la consulta externa.",
			Advertencia:   advertencia,
		}
	}
	req.Header.Set("User-Agent", "RobotinSoporteMCP/1.0 (Proyecto Academico USAC)")

	resp, err := client.Do(req)
	if err != nil {
		return ResultadoInternet{
			Permitido:     true,
			FuenteExterna: true,
			Consulta:      limpia,
			Resumen:       fmt.Sprintf("No se pudo acceder a la fuente externa en este momento (%v). No lo sé.", err),
			Advertencia:   advertencia,
		}
	}
	defer resp.Body.Close()

	var opensearch []json.RawMessage
	if err := json.NewDecoder(resp.Body).Decode(&opensearch); err != nil || len(opensearch) < 4 {
		return ResultadoInternet{
			Permitido:     true,
			FuenteExterna: true,
			Consulta:      limpia,
			Resumen:       "No se encontró un resumen externo relevante para esa consulta.",
			Advertencia:   advertencia,
		}
	}

	var titulos, descripciones, enlaces []string
	_ = json.Unmarshal(opensearch[1], &titulos)
	_ = json.Unmarshal(opensearch[2], &descripciones)
	_ = json.Unmarshal(opensearch[3], &enlaces)

	if len(titulos) == 0 {
		return ResultadoInternet{
			Permitido:     true,
			FuenteExterna: true,
			Consulta:      limpia,
			Resumen:       "No se encontraron resultados externos generales para esa consulta.",
			Advertencia:   advertencia,
		}
	}

	resumen := titulos[0]
	if len(descripciones) > 0 && strings.TrimSpace(descripciones[0]) != "" {
		resumen = fmt.Sprintf("%s: %s", titulos[0], descripciones[0])
	}
	enlace := ""
	if len(enlaces) > 0 {
		enlace = enlaces[0]
	}
	return ResultadoInternet{
		Permitido:     true,
		FuenteExterna: true,
		Consulta:      limpia,
		Resumen:       resumen,
		URL:           enlace,
		Advertencia:   advertencia,
	}
}
