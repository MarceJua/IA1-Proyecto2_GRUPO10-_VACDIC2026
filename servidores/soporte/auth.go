package main

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"net/url"
	"regexp"
	"slices"
	"strings"
	"time"

	"github.com/golang-jwt/jwt/v5"
	"github.com/modelcontextprotocol/go-sdk/auth"
)

var rolesPermitidosSoporte = map[string]bool{
	"cliente":      true,
	"farmaceutico": true,
	"gerente":      true,
}

var tailscaleHostRe = regexp.MustCompile(`^100\.(6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.\d{1,3}\.\d{1,3}$`)

// claims sigue exactamente el contrato global de GEMINI.md.
type claims struct {
	Rol        string `json:"rol"`
	ClienteID  *int   `json:"cliente_id,omitempty"`
	SucursalID *int   `json:"sucursal_id,omitempty"`
	jwt.RegisteredClaims
}

// crearTokenPrueba firma un token HS256 para pruebas locales y MCP Inspector.
func crearTokenPrueba(secreto []byte, rol, sub string, ttl time.Duration) (string, error) {
	ahora := time.Now()
	c := claims{
		Rol: rol,
		RegisteredClaims: jwt.RegisteredClaims{
			Subject:   sub,
			IssuedAt:  jwt.NewNumericDate(ahora),
			ExpiresAt: jwt.NewNumericDate(ahora.Add(ttl)),
		},
	}
	if rol == "cliente" {
		cid := 15
		c.ClienteID = &cid
	}
	if rol == "farmaceutico" {
		sid := 2
		c.SucursalID = &sid
	}
	tok := jwt.NewWithClaims(jwt.SigningMethodHS256, c)
	return tok.SignedString(secreto)
}

// verificador valida el JWT HS256 del encabezado Authorization: Bearer <token>.
// Cualquier error retorna auth.ErrInvalidToken (HTTP 401).
func verificador(secreto []byte) auth.TokenVerifier {
	return func(_ context.Context, token string, _ *http.Request) (*auth.TokenInfo, error) {
		var c claims
		_, err := jwt.ParseWithClaims(
			token,
			&c,
			func(*jwt.Token) (any, error) { return secreto, nil },
			jwt.WithValidMethods([]string{"HS256"}),
			jwt.WithExpirationRequired(),
			jwt.WithLeeway(5*time.Second),
		)
		if err != nil {
			return nil, fmt.Errorf("%w: %v", auth.ErrInvalidToken, err)
		}
		rol := strings.ToLower(strings.TrimSpace(c.Rol))
		if !rolesPermitidosSoporte[rol] {
			return nil, fmt.Errorf("%w: rol no permitido", auth.ErrInvalidToken)
		}
		if strings.TrimSpace(c.Subject) == "" {
			return nil, fmt.Errorf("%w: falta sub", auth.ErrInvalidToken)
		}
		extra := map[string]any{"rol": rol}
		if c.ClienteID != nil {
			extra["cliente_id"] = *c.ClienteID
		}
		if c.SucursalID != nil {
			extra["sucursal_id"] = *c.SucursalID
		}
		return &auth.TokenInfo{
			Expiration: c.ExpiresAt.Time,
			UserID:     c.Subject,
			Extra:      extra,
		}, nil
	}
}

func rolDe(info *auth.TokenInfo) (string, error) {
	if info == nil {
		return "", errors.New("solicitud sin token válido")
	}
	rol, _ := info.Extra["rol"].(string)
	if !rolesPermitidosSoporte[rol] {
		return "", fmt.Errorf("rol %q no permitido", rol)
	}
	return rol, nil
}

func origenPermitido(origin string, extras []string) bool {
	if origin == "" {
		return true
	}
	limpio := strings.TrimRight(strings.TrimSpace(origin), "/")
	if slices.Contains(extras, limpio) {
		return true
	}
	u, err := url.Parse(limpio)
	if err != nil || (u.Scheme != "http" && u.Scheme != "https") || u.Hostname() == "" {
		return false
	}
	host := strings.ToLower(u.Hostname())
	if host == "localhost" || host == "127.0.0.1" || host == "::1" {
		return true
	}
	return tailscaleHostRe.MatchString(host)
}

func escribirJSONError(w http.ResponseWriter, status int, codigo, mensaje string) {
	w.Header().Set("Content-Type", "application/json; charset=utf-8")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(map[string]string{
		"codigo": codigo,
		"error":  mensaje,
	})
}

// middlewareSeguridadOriginCORS valida Origin (403 si no autorizado) y agrega
// encabezados CORS para que MCP Inspector en navegador pueda conectarse vía Streamable HTTP.
func middlewareSeguridadOriginCORS(extras []string, siguiente http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		origin := r.Header.Get("Origin")
		if !origenPermitido(origin, extras) {
			escribirJSONError(w, http.StatusForbidden, "ORIGIN_FORBIDDEN", "Origin no autorizado.")
			return
		}
		if origin != "" {
			w.Header().Set("Access-Control-Allow-Origin", origin)
			w.Header().Set("Access-Control-Allow-Methods", "GET, POST, DELETE, OPTIONS")
			w.Header().Set(
				"Access-Control-Allow-Headers",
				"Authorization, Content-Type, Accept, Mcp-Session-Id, Mcp-Protocol-Version, Last-Event-ID",
			)
			w.Header().Set("Access-Control-Expose-Headers", "Mcp-Session-Id")
			w.Header().Set("Vary", "Origin")
		}
		if r.Method == http.MethodOptions {
			w.WriteHeader(http.StatusNoContent)
			return
		}
		siguiente.ServeHTTP(w, r)
	})
}
