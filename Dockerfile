# syntax=docker/dockerfile:1.19
FROM node:22-bookworm-slim AS frontend
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci
COPY index.html vite.config.ts tsconfig.json ./
COPY src/ ./src/
COPY public/ ./public/
RUN npm run build

FROM python:3.12-slim-bookworm AS runtime
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 POSTUP_SERVE_WEB=1 PORT=10000
COPY server/requirements.txt ./server/requirements.txt
RUN pip install --no-cache-dir -r server/requirements.txt
FROM runtime AS tests
COPY server/ ./server/
COPY --from=frontend /app/dist ./dist

FROM runtime AS production
COPY --exclude=**/test*.py --exclude=**/*_demo.py server/ ./server/
COPY --from=frontend /app/dist ./dist
RUN POSTUP_FIELD_KEYS="build-only" python server/manage.py collectstatic --noinput

ENV POSTUP_MODE=production
CMD ["sh", "-c", "python server/manage.py migrate --check && python server/manage.py security_gate --runtime && cd server && exec waitress-serve --listen=0.0.0.0:${PORT} --url-scheme=https --max-request-body-size=11534336 --inbuf-overflow=524288 postup.wsgi:application"]
