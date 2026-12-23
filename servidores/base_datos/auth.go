package main

import (
	"context"
	"errors"
	"fmt"
	"net/http"
	"slices"
	"time"

	"github.com/golang-jwt/jwt/v5"
	"github.com/modelcontextprotocol/go-sdk/auth"
)

// claims es el payload estándar del contrato JWT (GEMINI.md).
type claims struct {
	Rol        string `json:"rol"`
	ClienteID  *int   `json:"cliente_id,omitempty"`
	SucursalID *int   `json:"sucursal_id,omitempty"`
	jwt.RegisteredClaims
}

// verificador valida un JWT HS256 y devuelve la información del token.
// Cualquier fallo se reporta como auth.ErrInvalidToken (el middleware responde 401).
func verificador(secreto []byte) auth.TokenVerifier {
	return func(ctx context.Context, token string, _ *http.Request) (*auth.TokenInfo, error) {
		var c claims
		_, err := jwt.ParseWithClaims(token, &c, func(*jwt.Token) (any, error) { return secreto, nil },
			jwt.WithValidMethods([]string{"HS256"}),
			jwt.WithExpirationRequired(),
			jwt.WithLeeway(5*time.Second),
		)
		if err != nil {
			return nil, fmt.Errorf("%w: %v", auth.ErrInvalidToken, err)
		}
		if _, ok := usuarioBD[c.Rol]; !ok {
			return nil, fmt.Errorf("%w: rol no permitido", auth.ErrInvalidToken)
		}
		if c.Subject == "" {
			return nil, fmt.Errorf("%w: falta sub", auth.ErrInvalidToken)
		}
		extra := map[string]any{"rol": c.Rol}
		if c.ClienteID != nil {
			extra["cliente_id"] = *c.ClienteID
		}
		if c.SucursalID != nil {
			extra["sucursal_id"] = *c.SucursalID
		}
		return &auth.TokenInfo{Expiration: c.ExpiresAt.Time, UserID: c.Subject, Extra: extra}, nil
	}
}

// rolDe obtiene el rol del token ya validado. Nunca viene de un argumento del modelo.
func rolDe(info *auth.TokenInfo) (string, error) {
	if info == nil {
		return "", errors.New("sin token")
	}
	rol, _ := info.Extra["rol"].(string)
	if _, ok := usuarioBD[rol]; !ok {
		return "", errors.New("rol no permitido")
	}
	return rol, nil
}

// validarOrigin rechaza con 403 un encabezado Origin que no esté en la lista permitida.
// Si no hay Origin (clientes que no son navegador, como Robotín) la solicitud continúa.
func validarOrigin(permitidos []string, siguiente http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if o := r.Header.Get("Origin"); o != "" && !slices.Contains(permitidos, o) {
			http.Error(w, "Origin no permitido", http.StatusForbidden)
			return
		}
		siguiente.ServeHTTP(w, r)
	})
}
