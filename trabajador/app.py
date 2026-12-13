"""Trabajador: expone el motor de filtros en C++ por HTTP.

Rutas:
  POST /procesar?filtros=gris,gaussiano,sobel,otsu   imagen en crudo -> imagen en crudo
  GET  /healthz                                       liveness: el proceso está vivo
  GET  /readyz                                        readiness: el motor está y responde

El cómputo lo hace el binario del motor; esta capa solo escribe la imagen a
un archivo temporal, lo llama y devuelve lo que escribió.
"""
import os
import socket
import subprocess
import tempfile
import threading
import time

from flask import Flask, Response, request

MOTOR = os.environ.get("MOTOR", "/usr/local/bin/motor")
FILTROS_DEFECTO = os.environ.get("FILTROS_DEFECTO", "gris,gaussiano,sobel,otsu")
FILTROS_CONOCIDOS = {"gris", "caja", "gaussiano", "gaussiano5x5", "sobel", "ecualizar", "otsu"}
# Cuántos motores corren a la vez en esta réplica. Con 1, cada petición
# tiene para sí los OMP_NUM_THREADS hilos de la réplica y X-Hilos dice la
# verdad; las demás esperan su turno sin quitarle núcleos.
MOTORES_SIMULTANEOS = int(os.environ.get("MOTORES_SIMULTANEOS", "1"))
LIMITE_SEGUNDOS = float(os.environ.get("LIMITE_SEGUNDOS", "120"))

app = Flask(__name__)
turno_motor = threading.Semaphore(MOTORES_SIMULTANEOS)
NOMBRE = socket.gethostname()


def hilos_omp():
    return os.environ.get("OMP_NUM_THREADS") or str(os.cpu_count() or 1)


def error(codigo, mensaje):
    return Response(mensaje + "\n", status=codigo, mimetype="text/plain")


def filtros_invalidos(filtros):
    """Devuelve el motivo del rechazo, o None si todos los filtros existen."""
    if not filtros:
        return "la cadena de filtros está vacía"
    desconocidos = [f for f in filtros if f not in FILTROS_CONOCIDOS]
    if desconocidos:
        return "filtro desconocido: " + ", ".join(desconocidos)
    return None


@app.post("/procesar")
def procesar():
    cadena = request.args.get("filtros", FILTROS_DEFECTO)
    filtros = [f for f in cadena.split(",") if f]
    motivo = filtros_invalidos(filtros)
    if motivo:
        return error(400, motivo)
    entrada = request.get_data()
    if not entrada:
        return error(400, "el cuerpo de la petición está vacío")

    with tempfile.TemporaryDirectory() as carpeta:
        ruta_entrada = os.path.join(carpeta, "entrada")
        ruta_salida = os.path.join(carpeta, "salida")
        with open(ruta_entrada, "wb") as f:
            f.write(entrada)
        with turno_motor:
            inicio = time.perf_counter()
            corrida = subprocess.run(
                [MOTOR, ",".join(filtros), ruta_entrada, ruta_salida],
                capture_output=True, text=True, timeout=LIMITE_SEGUNDOS, check=False,
            )
            milisegundos = (time.perf_counter() - inicio) * 1000.0
        # El motor sale con 1 cuando la entrada no sirve (imagen mal formada
        # o una cadena que no se puede aplicar a esos canales): es culpa de
        # la petición. Cualquier otra cosa es un fallo nuestro.
        if corrida.returncode == 1:
            return error(400, corrida.stderr.strip())
        if corrida.returncode != 0:
            return error(500, "el motor falló: " + corrida.stderr.strip())
        with open(ruta_salida, "rb") as f:
            salida = f.read()

    return Response(salida, status=200, mimetype="application/octet-stream", headers={
        "X-Tiempo-Ms": f"{milisegundos:.0f}",
        "X-Hilos": hilos_omp(),
        "X-Trabajador": NOMBRE,
    })


@app.get("/healthz")
def healthz():
    return "ok\n"


@app.get("/readyz")
def readyz():
    # Sin argumentos el motor imprime su uso y sale con 2: si eso pasa, el
    # binario está, carga sus bibliotecas y arranca.
    if not os.access(MOTOR, os.X_OK):
        return error(503, "no está el motor en " + MOTOR)
    try:
        corrida = subprocess.run([MOTOR], capture_output=True, text=True, timeout=5, check=False)
    except (OSError, subprocess.TimeoutExpired) as e:
        return error(503, f"el motor no responde: {e}")
    if corrida.returncode != 2 or "uso:" not in corrida.stderr:
        return error(503, "el motor no responde como se espera")
    return "listo\n"


if __name__ == "__main__":
    # El servidor de Flask con un hilo por petición: las sondas responden
    # aunque haya un motor corriendo, y el semáforo ordena los motores.
    # Por defecto escucha solo en la interfaz local; el Dockerfile abre
    # todas con ESCUCHAR=0.0.0.0, porque dentro del contenedor esa es la
    # única forma de que el Service o la red de Compose lo alcancen.
    app.run(host=os.environ.get("ESCUCHAR", "127.0.0.1"),
            port=int(os.environ.get("PUERTO", "8000")), threaded=True)
