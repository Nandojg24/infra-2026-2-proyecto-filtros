# Se construye desde la raíz del repositorio, porque el generador del lote
# está en motor/bench/:
#   docker build -f despachador/Dockerfile .

# Etapa 1: el generador, que crea el lote cuando la entrada está vacía.
FROM python:3.12-slim-bookworm AS generador
RUN apt-get update \
 && apt-get install -y --no-install-recommends g++ make \
 && rm -rf /var/lib/apt/lists/*
WORKDIR /src
COPY motor/ ./motor/
RUN make -C motor generar

# Etapa 2: solo Python con su biblioteca estándar; no hace falta nada más.
FROM python:3.12-slim-bookworm
RUN apt-get update \
 && apt-get install -y --no-install-recommends libgomp1 \
 && rm -rf /var/lib/apt/lists/*
COPY --from=generador /src/motor/generar /usr/local/bin/generar
WORKDIR /app
COPY despachador/despachador.py .
# Sin privilegios. El uid 1000 es el del usuario habitual del anfitrión, así
# que puede escribir en mediciones/ cuando Compose la monta; /datos se crea
# con ese dueño para que el volumen nuevo lo herede.
RUN useradd --uid 1000 --no-create-home despachador \
 && mkdir -p /datos /mediciones && chown 1000:1000 /datos /mediciones
USER 1000
ENV PYTHONUNBUFFERED=1
CMD ["python", "despachador.py"]
