FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 CHARGEPLAN_CONFIG=/config/config.yaml
WORKDIR /app
# dépendances figées avec leurs empreintes (requirements.lock, `uv pip compile --generate-hashes`) : une version
# piégée publiée demain sur PyPI n'entre pas dans l'image
COPY requirements.lock ./
RUN pip install --no-cache-dir --require-hashes -r requirements.lock
COPY pyproject.toml README.md ./
COPY chargeplan ./chargeplan
COPY profiles ./profiles
RUN pip install --no-cache-dir --no-deps . && useradd -u 1000 -m cp && mkdir -p /data /config && chown cp /data /config
USER cp
VOLUME ["/data"]
EXPOSE 8080
ENTRYPOINT ["chargeplan"]
CMD ["serve"]
