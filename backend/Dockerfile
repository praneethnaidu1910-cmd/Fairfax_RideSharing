FROM python:3.11-slim AS build

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir --user -r requirements.txt

FROM python:3.11-slim

RUN useradd --create-home --uid 1000 --shell /usr/sbin/nologin appuser

WORKDIR /app

COPY --from=build /root/.local /home/appuser/.local
COPY . .
RUN chown -R appuser:appuser /app

USER appuser
ENV PATH=/home/appuser/.local/bin:$PATH \
    PYTHONUNBUFFERED=1

EXPOSE 8000

# DATABASE_URL (and ALLOWED_ORIGINS, if the frontend is served from a
# different origin) is passed in at deploy time -- never baked into the
# image. Migrations no longer run here: several API replicas starting at
# once would race each other against the same database, so they're a
# separate one-off `migrate` service in docker-compose.yml (and later a
# Kubernetes Job / ECS task) that runs once before the API containers come
# up.
HEALTHCHECK --interval=30s --timeout=3s --retries=3 \
  CMD python -c "import sys,urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/healthz').status == 200 else 1)" || exit 1

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
