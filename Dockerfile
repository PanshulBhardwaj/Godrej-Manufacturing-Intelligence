# One image: the built screens and the API that serves them.
FROM node:22-alpine AS web
WORKDIR /web
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim
WORKDIR /srv/backend
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 ENVIRONMENT=production LOG_FORMAT=json \
    AUTO_CREATE_TABLES=false AUTO_SEED_DEMO=false STATIC_DIR=/srv/web UPLOAD_DIR=/data/uploads BACKUP_DIR=/data/backups
COPY backend/requirements.lock .
RUN pip install --no-cache-dir -r requirements.lock
COPY backend/ ./
COPY --from=web /web/dist /srv/web
RUN groupadd --gid 10001 app && useradd --system --uid 10001 --gid 10001 app
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=60s CMD ["python", "-c", "import os,urllib.request as u; u.urlopen('http://127.0.0.1:' + os.environ.get('PORT', '8000') + '/api/health/ready', timeout=4)"]
# One process on purpose: the schedules run inside it.
CMD ["sh", "scripts/start-production.sh"]
