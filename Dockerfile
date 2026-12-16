FROM python:3.13-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
# pg_dump and psql are used for backups.
RUN apt-get update && apt-get install -y --no-install-recommends postgresql-client && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .
RUN SECRET_KEY=build DATABASE_PASSWORD=build python manage.py collectstatic --noinput \
 && useradd --create-home app && mkdir -p /data/uploads /backups && chown -R app /data /backups
USER app
EXPOSE 8000
CMD ["sh", "scripts/start.sh"]
