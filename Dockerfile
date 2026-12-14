# Atlas in a container: atlas serve, no browser, data in one volume.
#
#   docker build -t atlas .
#   docker run --rm -p 7777:7777 -v atlas-data:/home/atlas/.atlas atlas
#
# Point ATLAS_BASE_URL at a model runtime the container can reach, e.g.
#   -e ATLAS_BASE_URL=http://host.docker.internal:11434/v1
# Never publish this port to the internet without a VPN or auth proxy.

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    ATLAS_HOME=/home/atlas/.atlas \
    ATLAS_HOST=0.0.0.0

RUN useradd --create-home --uid 10001 atlas
WORKDIR /opt/atlas

COPY pyproject.toml version.py README.md LICENSE ./
COPY *.py ./
COPY web ./web
COPY skills ./skills
COPY docs ./docs

RUN pip install .

USER atlas
EXPOSE 7777
VOLUME ["/home/atlas/.atlas"]
CMD ["atlas", "serve", "--port", "7777"]
