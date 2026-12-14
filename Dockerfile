FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends curl ffmpeg \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install -r requirements.txt

COPY . .

RUN mkdir -p /app/data /app/logs /app/data/workspace /app/data/artifacts \
    && chmod +x /app/scripts/docker-entrypoint.sh

EXPOSE 8020

ENTRYPOINT ["sh", "/app/scripts/docker-entrypoint.sh"]
CMD ["api"]
