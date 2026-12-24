FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
COPY pyproject.toml ./
COPY common/ common/
COPY ingestion/ ingestion/
COPY models/ models/
COPY repositories/ repositories/
COPY storage/ storage/
RUN python -m pip install --no-cache-dir . \
    && useradd --create-home --uid 10001 orders \
    && install -d -o orders -g orders /var/lib/sebi-orders
USER orders
CMD ["python", "-m", "ingestion.main"]
