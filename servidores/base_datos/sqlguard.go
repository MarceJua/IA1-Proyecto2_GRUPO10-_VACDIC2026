package main

import (
	"errors"
	"regexp"
	"strings"
)

var (
	reNombre    = regexp.MustCompile(`^[A-Za-z_][A-Za-z0-9_]{0,62}$`)
	reInicioSel = regexp.MustCompile(`(?i)^(select|with)\b`)
)

// validarSelect acepta una sola sentencia SELECT (o WITH ... SELECT). Es una ayuda,
// no la seguridad: lo que cada rol puede leer lo decide PostgreSQL (roles.sql) y la
// transacción es de solo lectura.
func validarSelect(sql string) (string, error) {
	s := strings.TrimSpace(sql)
	s = strings.TrimSpace(strings.TrimRight(s, "; \t\r\n"))
	if s == "" {
		return "", errors.New("la consulta está vacía")
	}
	if strings.Contains(s, ";") {
		return "", errors.New("solo se permite una sentencia por llamada")
	}
	if strings.Contains(s, "--") || strings.Contains(s, "/*") {
		return "", errors.New("no se permiten comentarios SQL")
	}
	if !reInicioSel.MatchString(s) {
		return "", errors.New("solo se permiten sentencias SELECT")
	}
	return s, nil
}

func validarNombre(n string) error {
	if !reNombre.MatchString(n) {
		return errors.New("nombre de vista inválido")
	}
	return nil
}
