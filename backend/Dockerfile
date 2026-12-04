# Build from backend/:  docker build -t carsale-api backend
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
WORKDIR /srv
COPY pyproject.toml requirements.lock ./
COPY app app
# editable: configuration, prompts, tenants and data are resolved from the source layout
RUN pip install -c requirements.lock -e ".[scripts]"
COPY alembic.ini ./
COPY alembic alembic
COPY scripts/seed.py scripts/start.sh scripts/
COPY tenants tenants
COPY data/inventory.json data/images.json data/
# precomputed embeddings: seeding on start costs nothing and does not depend on the provider
COPY data/cache/embeddings.json data/cache/
# the SQLite file lives in data/
RUN useradd --create-home --uid 10001 app && chown -R app data
USER app
EXPOSE 8010
CMD ["sh", "scripts/start.sh"]
