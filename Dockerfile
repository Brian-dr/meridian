FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

RUN apt-get update \
    && apt-get install -y --no-install-recommends openssh-client ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY app.py collector.py host_metrics.py registry.py auth.py ./
COPY static ./static
COPY config ./config

RUN python3 -m compileall -q app.py collector.py host_metrics.py registry.py auth.py \
    && mkdir -p /app/data

VOLUME ["/app/data"]
EXPOSE 8799

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
    CMD python3 -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8799/api/health')"

CMD ["python3", "app.py", "--host", "0.0.0.0", "--port", "8799"]
