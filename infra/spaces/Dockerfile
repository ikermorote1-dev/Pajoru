# Pajoru in one container, in one file: for a Render free web service or a Hugging Face Docker Space.
#
# It downloads the code from GitHub, builds the web app, installs the API, loads real Binance data
# (checksums verified) and serves everything on $PORT (7860 when unset). Nothing else is needed.
#   Render: New → Web Service → this repository, language Docker, Dockerfile path infra/spaces/Dockerfile.
#   Hugging Face: a Space with the Docker SDK, with this file uploaded as `Dockerfile`.
# On a small instance the Desk polls more slowly by itself: never faster than twice the last answer.
#
# No accounts are created and no passwords are printed (build logs of a public Space are public).
# Visitors use Pajoru without signing in; they can create an account on the sign-in page.
# Optional Space secret: NEXUS_SECRET_KEY (64 hex characters). Without it a random key is made at each
# start, which signs everyone out when the Space restarts.

ARG REPO=https://github.com/ikermorote1-dev/Pajoru.git
ARG REF=claude/nexus-omega-platform-ivxf89

FROM node:22-bookworm-slim AS web
ARG REPO
ARG REF
RUN apt-get update && apt-get install -y --no-install-recommends git ca-certificates && rm -rf /var/lib/apt/lists/*
# Render builds from the repository, so its files are in the build context: use them. COPY changes with every
# commit, so a cached build can never serve old code. A Hugging Face Space has only this file in its context,
# so there the code is cloned instead.
COPY . /ctx
RUN if [ -f /ctx/frontend/package.json ] && [ -f /ctx/backend/pyproject.toml ]; then \
      mv /ctx /src; \
    else \
      rm -rf /ctx && git clone --depth 1 --branch "$REF" "$REPO" /src; \
    fi
WORKDIR /src/frontend
# the API runs in the same container; Hugging Face shows the app inside an iframe on huggingface.co
ENV NEXT_TELEMETRY_DISABLED=1 NEXUS_API_URL=http://127.0.0.1:8000 NEXUS_FRAME_ANCESTORS=https://huggingface.co
RUN npm ci --no-audit --no-fund && npm run build

FROM python:3.13-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1
RUN apt-get update && apt-get install -y --no-install-recommends ca-certificates curl && rm -rf /var/lib/apt/lists/*
COPY --from=web /usr/local/bin/node /usr/local/bin/node
# Spaces run the container as user 1000
RUN useradd --create-home --uid 1000 user
WORKDIR /home/user/app
COPY --from=web /src/backend ./backend
RUN pip install ./backend
COPY --from=web --chown=user /src/frontend/.next/standalone ./web
COPY --from=web --chown=user /src/frontend/.next/static ./web/.next/static
COPY --from=web --chown=user /src/frontend/public ./web/public
# WORKDIR is created as root: give the app folder (database, object store) to the user that runs it
RUN mkdir -p /home/user/app/data && chown -R user:user /home/user/app
USER user
ENV NEXUS_DATABASE_URL=sqlite:////home/user/app/data/pajoru.db \
    NEXUS_OBJECT_STORE_PATH=/home/user/app/data/objects \
    NEXUS_PUBLIC_READ=true \
    NEXUS_ENV=production \
    NEXUS_COOKIE_SECURE=true \
    NEXUS_API_URL=http://127.0.0.1:8000 \
    FORWARDED_ALLOW_IPS="*" \
    NODE_ENV=production NEXT_TELEMETRY_DISABLED=1
# Visitors reach the app through Hugging Face's proxy; trusting its X-Forwarded-For gives each visitor their
# own rate-limit budget instead of one budget shared by everyone. Only that proxy can reach this port.
# Demo data is loaded while the image is built, so the Space starts in seconds. The key used here is
# thrown away: seeding stores no accounts and nothing signed with it.
RUN NEXUS_SECRET_KEY=$(python -c "import secrets; print(secrets.token_hex(32))") \
    nexus demo --real --real-start 2025-01-01 \
      --symbols BTCUSDT ETHUSDT SOLUSDT BNBUSDT XRPUSDT DOGEUSDT LINKUSDT AVAXUSDT --no-users
EXPOSE 7860
CMD ["sh", "-c", "export NEXUS_SECRET_KEY=${NEXUS_SECRET_KEY:-$(python -c 'import secrets; print(secrets.token_hex(32))')}; nexus serve --host 127.0.0.1 --port 8000 & PORT=${PORT:-7860} HOSTNAME=0.0.0.0 exec node web/server.js"]
