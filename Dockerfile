FROM node:22-alpine AS web
WORKDIR /web
COPY webapp/package.json webapp/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY webapp/ ./
RUN npm run build

FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 HOST=0.0.0.0 PORT=8110 DATA_DIR=/data
WORKDIR /srv
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt \
    && useradd -u 10001 -m bot && mkdir /data && chown bot /data
COPY app ./app
COPY reports ./reports
COPY --from=web /web/dist ./webapp/dist
USER bot
EXPOSE 8110
HEALTHCHECK --interval=60s --timeout=5s --start-period=20s \
    CMD ["python", "-c", "from urllib import request; request.urlopen('http://127.0.0.1:8110/healthz', timeout=4)"]
CMD ["python", "-m", "app.main"]
