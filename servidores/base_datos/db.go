package main

import (
	"context"
	"database/sql/driver"
	"errors"
	"fmt"
	"net/url"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgconn"
	"github.com/jackc/pgx/v5/pgxpool"
)

const (
	tiempoMax   = 5 * time.Second
	limiteMax   = 500
	limiteDef   = 100
	esquemaFarm = "farmacia"
)

// Pools mantiene un grupo de conexiones por usuario de BD (uno por rol).
type Pools map[string]*pgxpool.Pool

func abrirPools(ctx context.Context, cfg Config) (Pools, error) {
	p := Pools{}
	for rol, usuario := range usuarioBD {
		dsn := fmt.Sprintf("postgres://%s:%s@%s:%s/%s?pool_max_conns=5",
			usuario, url.QueryEscape(cfg.PasswordsPorRol[rol]), cfg.DBHost, cfg.DBPuerto, cfg.DBNombre)
		pc, err := pgxpool.ParseConfig(dsn)
		if err != nil {
			return nil, errors.New("configuración de base de datos inválida")
		}
		pool, err := pgxpool.NewWithConfig(ctx, pc)
		if err != nil {
			return nil, errors.New("no se pudo crear el grupo de conexiones")
		}
		p[rol] = pool
	}
	return p, nil
}

func (p Pools) cerrar() {
	for _, pool := range p {
		pool.Close()
	}
}

// Tabla es el resultado de una consulta: nombres de columnas y filas.
type Tabla struct {
	Columnas []string `json:"columnas"`
	Filas    [][]any  `json:"filas"`
	NumFilas int      `json:"num_filas"`
	Truncado bool     `json:"truncado"`
}

// ejecutar corre una consulta en una transacción de solo lectura, con tiempo máximo y límite de filas.
func (p Pools) ejecutar(ctx context.Context, rol, sql string, limite int, args ...any) (*Tabla, error) {
	pool, ok := p[rol]
	if !ok {
		return nil, errors.New("rol sin conexión a la base de datos")
	}
	if limite <= 0 {
		limite = limiteDef
	}
	if limite > limiteMax {
		limite = limiteMax
	}
	ctx, cancel := context.WithTimeout(ctx, tiempoMax)
	defer cancel()

	tx, err := pool.BeginTx(ctx, pgx.TxOptions{AccessMode: pgx.ReadOnly})
	if err != nil {
		return nil, errorAmigable(err)
	}
	defer tx.Rollback(context.Background())

	rows, err := tx.Query(ctx, sql, args...)
	if err != nil {
		return nil, errorAmigable(err)
	}
	defer rows.Close()

	t := &Tabla{Filas: [][]any{}}
	for _, fd := range rows.FieldDescriptions() {
		t.Columnas = append(t.Columnas, fd.Name)
	}
	for rows.Next() {
		if len(t.Filas) >= limite {
			t.Truncado = true
			break
		}
		vals, err := rows.Values()
		if err != nil {
			return nil, errorAmigable(err)
		}
		for i, v := range vals {
			vals[i] = aJSON(v)
		}
		t.Filas = append(t.Filas, vals)
	}
	if err := rows.Err(); err != nil {
		return nil, errorAmigable(err)
	}
	t.NumFilas = len(t.Filas)
	return t, nil
}

// aJSON convierte tipos de pgx (numeric, etc.) en valores serializables.
func aJSON(v any) any {
	if vv, ok := v.(driver.Valuer); ok {
		if out, err := vv.Value(); err == nil {
			return out
		}
	}
	return v
}

// errorAmigable devuelve un mensaje claro sin exponer la cadena de conexión.
func errorAmigable(err error) error {
	var pgErr *pgconn.PgError
	if errors.As(err, &pgErr) {
		switch pgErr.Code {
		case "42501":
			return errors.New("permiso denegado: el rol actual no puede leer ese objeto")
		case "57014":
			return errors.New("la consulta superó el tiempo máximo de 5 segundos")
		case "25006":
			return errors.New("transacción de solo lectura: no se permiten escrituras")
		}
		return fmt.Errorf("error de PostgreSQL (%s): %s", pgErr.Code, pgErr.Message)
	}
	if errors.Is(err, context.DeadlineExceeded) {
		return errors.New("la consulta superó el tiempo máximo de 5 segundos")
	}
	return errors.New("error al consultar la base de datos")
}
