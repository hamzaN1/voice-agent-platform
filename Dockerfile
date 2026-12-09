# Agent + dashboard image (Python). The same image runs `vap-agent` and the
# FastAPI dashboard; docker-compose picks the command.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
RUN apt-get update \
    && apt-get install -y --no-install-recommends libsndfile1 ffmpeg \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install .

COPY scripts ./scripts
ENV VAP_DATA_DIR=/app/data
CMD ["vap-agent"]
