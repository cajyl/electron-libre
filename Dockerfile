FROM python:3.12-slim

# HOME dans /tmp : le conteneur peut tourner sous l'utilisateur de la machine (PUID et PGID, docker-compose.yml),
# qui n'a pas de dossier personnel dans l'image
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 CHARGEPLAN_CONFIG=/config/config.yaml HOME=/tmp
WORKDIR /app
# dépendances figées avec leurs empreintes (requirements.lock, `uv pip compile --generate-hashes`) : une version
# piégée publiée demain sur PyPI n'entre pas dans l'image
COPY requirements.lock requirements-build.lock ./
RUN pip install --no-cache-dir --require-hashes -r requirements.lock -r requirements-build.lock
COPY pyproject.toml README.md ./
COPY chargeplan ./chargeplan
COPY profiles ./profiles
RUN pip install --no-cache-dir --no-deps --no-build-isolation . && useradd -u 1000 -m cp && mkdir -p /data /config && chown cp /data /config
USER cp
VOLUME ["/data"]
EXPOSE 8080
ENTRYPOINT ["chargeplan"]
CMD ["serve"]
