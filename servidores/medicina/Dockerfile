FROM python:3.11-slim-trixie

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HOST=0.0.0.0 \
    PORT=8001

# Instalar SWI-Prolog 9.2+ (incluye soporte nativo para janus) y herramientas de compilación para janus-swi
RUN apt-get update && \
    apt-get install -y --no-install-recommends \
        swi-prolog-nox \
        build-essential \
        curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir --upgrade pip && \
    pip install --no-cache-dir -r requirements.txt

COPY conocimiento.pl prolog_engine.py auth.py bd_client.py server.py ./
COPY tests ./tests

EXPOSE 8001

HEALTHCHECK --interval=15s --timeout=5s --start-period=10s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8001/health || exit 1

CMD ["python", "server.py"]
