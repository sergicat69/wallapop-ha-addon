FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir \
    "wallapop-mcp>=0.3.0" \
    "starlette>=0.40.0" \
    "uvicorn[standard]>=0.30.0" \
    "python-multipart>=0.0.9" \
    "pywebpush>=2.0.0" \
    "pillow>=10.0.0"

WORKDIR /app
COPY app /app/app
COPY CHANGELOG.md /app/CHANGELOG.md
COPY run.sh /run.sh
RUN chmod +x /run.sh

EXPOSE 8199
CMD ["/run.sh"]
