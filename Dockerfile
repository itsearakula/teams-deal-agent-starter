FROM python:3.12-slim

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends git && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml README.md LICENSE ./
COPY src ./src
COPY examples ./examples

RUN pip install --no-cache-dir .

ENV HOST=0.0.0.0 \
    PORT=3978 \
    LLM_MODE=gateway \
    LLM_BASE_URL=http://private-llm-gateway:8080/v1 \
    AUDIT_DB_PATH=/data/deal_agent.db \
    OUTBOX_DIR=/data/outbox

VOLUME ["/data"]
EXPOSE 3978

CMD ["teams-deal-agent"]
