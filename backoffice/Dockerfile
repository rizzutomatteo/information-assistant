FROM python:3.12-slim@sha256:191083cdf6c7bda8c76158983163ead5d5cf7b77cf3033e805bb0f5296f51b4b AS runtime
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 HOME=/tmp \
    VELARIA_SEGRETI=/segreti BACKOFFICE_DATA=/data TZ=Europe/Rome
WORKDIR /app
COPY requirements.txt requirements.lock ./
RUN pip install --no-cache-dir -r requirements.lock
COPY *.py ./
COPY pyproject.toml ./
COPY pagine ./pagine
COPY statico ./statico
COPY --from=tema_velaria /tema.css /logo.svg ./tema/
COPY --from=tema_velaria /font/jakarta-latin.woff2 /font/jakarta-latin-ext.woff2 ./tema/font/
RUN useradd --uid 10004 --create-home backoffice
USER backoffice
EXPOSE 8005
CMD ["uvicorn", "server:app", "--host", "0.0.0.0", "--port", "8005", "--no-access-log"]

FROM runtime AS test
USER root
RUN pip install --no-cache-dir pytest==9.2.0 ruff==0.17.6
COPY tests ./tests
ENV RUFF_CACHE_DIR=/tmp/ruff PYTEST_ADDOPTS="-o cache_dir=/tmp/pytest"
USER backoffice
CMD ["pytest", "-q"]
