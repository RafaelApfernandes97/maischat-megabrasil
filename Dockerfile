FROM python:3.12-slim

# Boas práticas para containers Python
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    LOG_LEVEL=INFO \
    WEBHOOK_LOG_FILE=logs/webhook.log \
    WEBHOOK_STORE_FILE=data/processed_webhooks.json

WORKDIR /app

# O serviço usa apenas a biblioteca padrão do Python (sem requirements.txt).
# Copiamos o código da aplicação.
COPY . .

# Diretórios usados em runtime (logs e store de deduplicação).
# Em produção, monte um volume em /app/data para persistir a deduplicação
# entre deploys/reinícios.
RUN mkdir -p logs data

# Porta padrão do webhook_server.py
EXPOSE 8080

# Healthcheck usando o endpoint /health (apenas stdlib)
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8080/health', timeout=3).status==200 else 1)"

CMD ["python", "webhook_server.py", "--host", "0.0.0.0", "--port", "8080"]
