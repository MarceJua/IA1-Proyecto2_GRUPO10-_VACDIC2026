package main

import (
	"os"
	"strings"
)

// Config agrupa la configuración leída del entorno. Nada de IPs ni claves en el código.
type Config struct {
	Puerto          string
	JWTSecret       []byte
	OrigenesPerm    []string
	DBHost          string
	DBPuerto        string
	DBNombre        string
	PasswordsPorRol map[string]string // rol de Robotín -> contraseña del usuario de BD
}

// usuarioBD asocia cada rol de Robotín con su usuario de PostgreSQL (roles.sql).
var usuarioBD = map[string]string{
	"cliente":      "robotin_cliente",
	"farmaceutico": "robotin_farmaceutico",
	"gerente":      "robotin_gerente",
}

func env(clave, defecto string) string {
	if v := strings.TrimSpace(os.Getenv(clave)); v != "" {
		return v
	}
	return defecto
}

func cargarConfig() Config {
	origenes := strings.Split(env("ALLOWED_ORIGINS",
		"http://localhost,http://127.0.0.1,http://localhost:6274,http://127.0.0.1:6274"), ",")
	for i := range origenes {
		origenes[i] = strings.TrimSpace(origenes[i])
	}
	return Config{
		Puerto:       env("PORT", "8004"),
		JWTSecret:    []byte(env("JWT_SECRET", "cambia_este_secreto_compartido_en_equipo")),
		OrigenesPerm: origenes,
		DBHost:       env("FARMACIA_DB_HOST", "localhost"),
		DBPuerto:     env("FARMACIA_DB_PORT", "5433"),
		DBNombre:     env("FARMACIA_DB_NAME", "farmacia"),
		PasswordsPorRol: map[string]string{
			"cliente":      env("DB_CLIENTE_PASS", "cliente_dev_pass"),
			"farmaceutico": env("DB_FARMACEUTICO_PASS", "farmaceutico_dev_pass"),
			"gerente":      env("DB_GERENTE_PASS", "gerente_dev_pass"),
		},
	}
}
