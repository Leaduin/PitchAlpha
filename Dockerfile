# Cuota Justa: imagen para Hugging Face Spaces (puerto 7860) o Render (puerto en $PORT).
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 \
    PORT=7860 HOME=/app CACHE_DIR=/app/cache DB_PATH=/app/data/data.db

# Usuario sin privilegios (Hugging Face exige uid 1000)
RUN useradd -m -u 1000 -d /app app
WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY --chown=app:app app ./app
COPY --chown=app:app README.md .
RUN mkdir -p /app/cache /app/data && chown -R app:app /app
USER app

EXPOSE 7860
HEALTHCHECK --interval=60s --timeout=10s --start-period=40s CMD python -c "import urllib.request,os;urllib.request.urlopen('http://127.0.0.1:%s/api/health'%os.environ.get('PORT','7860'))"
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT}"]
