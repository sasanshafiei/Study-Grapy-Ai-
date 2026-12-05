FROM python:3.11-slim

# AI1_REAL=1 adds the AI-1 real provider's dependencies (CPU torch, sentence-transformers, the Anthropic SDK,
# psycopg). The default (0) builds exactly the fixture image: same requirements, no model libraries.
ARG AI1_REAL=0
ARG TORCH_INDEX_URL=https://download.pytorch.org/whl/cpu

WORKDIR /app
COPY services/ai-service/requirements.txt services/ai-service/requirements-ai1.txt ./
RUN pip install --no-cache-dir -r requirements.txt \
    && if [ "$AI1_REAL" = "1" ]; then \
         pip install --no-cache-dir --index-url "$TORCH_INDEX_URL" torch==2.15.0 \
         && pip install --no-cache-dir -r requirements-ai1.txt; \
       fi

COPY services/ai-service/app ./app
COPY contracts/ai-service.openapi.yaml /contracts/
COPY contracts/fixtures/*.json /contracts/fixtures/

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--reload"]
