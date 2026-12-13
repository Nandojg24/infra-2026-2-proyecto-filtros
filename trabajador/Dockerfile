# Se construye desde la raíz del repositorio, porque el motor está en motor/:
#   docker build -f trabajador/Dockerfile .

# Etapa 1: compilar el motor y correr sus pruebas. La misma base que la
# imagen final, para que el binario encuentre las mismas bibliotecas.
FROM python:3.12-slim-bookworm AS motor
RUN apt-get update \
 && apt-get install -y --no-install-recommends g++ make \
 && rm -rf /var/lib/apt/lists/*
WORKDIR /src
COPY motor/ ./motor/
RUN make -C motor motor

# Etapa 2: Python con Flask y el binario del motor, sin compilador.
FROM python:3.12-slim-bookworm
RUN apt-get update \
 && apt-get install -y --no-install-recommends libgomp1 \
 && rm -rf /var/lib/apt/lists/*
WORKDIR /app
COPY trabajador/requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY --from=motor /src/motor/motor /usr/local/bin/motor
COPY trabajador/app.py .

# Sin privilegios: el trabajador solo escribe en /tmp.
RUN useradd --uid 10001 --no-create-home trabajador
USER 10001

ENV PYTHONUNBUFFERED=1 \
    OMP_NUM_THREADS=2 \
    ESCUCHAR=0.0.0.0
EXPOSE 8000
HEALTHCHECK --interval=5s --timeout=3s --retries=5 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/readyz', timeout=2).status == 200 else 1)"
CMD ["python", "app.py"]
