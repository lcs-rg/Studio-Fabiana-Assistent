FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HOST=0.0.0.0 \
    PORT=8000 \
    DATABASE_PATH=/data/salao_bot.db

WORKDIR /app

# Instala dependências Python sem cache
COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt

# Cria usuário não-root e volume de dados persistentes para o SQLite
RUN groupadd --system appuser \
    && useradd --system --gid appuser --no-create-home appuser \
    && mkdir -p /data \
    && chown -R appuser:appuser /data /app

COPY --chown=appuser:appuser salao.yaml /app/salao.yaml
COPY --chown=appuser:appuser salao_bot /app/salao_bot
COPY --chown=appuser:appuser scripts /app/scripts

VOLUME ["/data"]
EXPOSE 8000

USER appuser

CMD ["python", "scripts/rodar_servidor.py"]
