FROM golang:1.25-bookworm AS builder

WORKDIR /src
COPY go.mod go.sum ./
RUN go mod download

COPY *.go ./
RUN CGO_ENABLED=0 GOOS=linux go build -o /out/soporte .

FROM debian:bookworm-slim

RUN apt-get update && \
    apt-get install -y --no-install-recommends ca-certificates curl && \
    rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY --from=builder /out/soporte /app/soporte
COPY preguntas_trampa.json /app/preguntas_trampa.json

ENV HOST=0.0.0.0 \
    PORT=8002 \
    SOPORTE_DOCS_DIR=/datos/soporte_documentos \
    INDICE_DIR=/app/indice_vectorial \
    OLLAMA_BASE_URL=http://host.docker.internal:11434 \
    OLLAMA_EMBED_MODEL=nomic-embed-text

EXPOSE 8002

HEALTHCHECK --interval=15s --timeout=5s --start-period=20s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8002/health || exit 1

ENTRYPOINT ["/app/soporte"]
