# One container: Vite builds the React app, Django (gunicorn + WhiteNoise) serves
# both the API and the built files. Works on Render, Railway, Fly.io, Koyeb, etc.

FROM node:24-slim AS frontend
WORKDIR /app/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 DJANGO_DEBUG=0 PORT=8000
WORKDIR /app
COPY backend/requirements.txt backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt
COPY backend/ backend/
COPY --from=frontend /app/frontend/dist frontend/dist
RUN useradd --create-home app
USER app
WORKDIR /app/backend
EXPOSE 8000
# Threads let one worker wait on several upstream calls at once; one worker
# keeps the in-memory forecast cache shared by every request.
CMD gunicorn config.wsgi:application --bind 0.0.0.0:${PORT} --workers 1 --threads 8 --timeout 120
