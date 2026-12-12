FROM python:3.12-slim@sha256:191083cdf6c7bda8c76158983163ead5d5cf7b77cf3033e805bb0f5296f51b4b AS runtime
ENV PYTHONUNBUFFERED=1 HF_HOME=/cache/huggingface HF_HUB_DISABLE_IMPLICIT_TOKEN=1 \
    PYTHONPATH=/app/src
WORKDIR /app
COPY requirements.lock .
RUN pip install --no-cache-dir -r requirements.lock
COPY pyproject.toml ./
COPY src ./src
RUN pip install --no-deps .
COPY tests ./tests
COPY config ./config
RUN useradd --uid 10001 --create-home rag && mkdir /cache /data /output \
    && chown -R rag:rag /cache /data /output
USER rag
EXPOSE 8001
CMD ["velaria-rag", "server"]

FROM runtime AS evaluation
USER root
COPY requirements-evaluation.lock .
RUN pip install --no-cache-dir -c requirements.lock -r requirements-evaluation.lock
ENV RAGAS_DO_NOT_TRACK=true
USER rag
