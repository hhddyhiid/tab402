# Tab402 — merchant API + dashboard
# Runs the pay-per-request server and the zero-build dashboard against a live SpendTab.
#
#   docker build -t tab402 .
#   docker run --rm -p 8402:8402 --env-file .env tab402
#
# The image needs no Foundry: contracts are already deployed and every address comes from .env.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    HOST=0.0.0.0 \
    PORT=8402

WORKDIR /app

COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY lib ./lib
COPY server ./server
COPY agent ./agent
COPY web ./web

# The server refuses to start with demo mode on a public address unless DEMO_ADMIN_TOKEN is set.
EXPOSE 8402

CMD ["python3", "server/app.py"]
