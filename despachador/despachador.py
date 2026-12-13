"""Despachador: reparte el lote entre los trabajadores y mide el throughput.

Lee las imágenes de <DATOS>/entrada, las manda a URL_TRABAJADOR con varias
peticiones en vuelo, escribe los resultados en <DATOS>/salida y agrega una
fila al reporte CSV. No sabe cuántos trabajadores hay ni dónde están: pide
siempre al mismo nombre y la red (DNS de Compose o el Service de Kubernetes)
escoge la réplica. El número de réplicas que reporta es el de nombres
distintos que vio en la cabecera X-Trabajador.

Si la carpeta de entrada está vacía, genera el lote con el generador del
motor, para que el servicio corra sin pasos manuales.

Todo se configura por variables de ambiente; ver CONFIG.
"""
import csv
import os
import statistics
import subprocess
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path


def entero(nombre, defecto):
    return int(os.environ.get(nombre, defecto))


CONFIG = {
    "url": os.environ.get("URL_TRABAJADOR", "http://trabajador:8000").rstrip("/"),
    "concurrencia": entero("CONCURRENCIA", "8"),
    "filtros": os.environ.get("FILTROS", "gris,gaussiano,sobel,otsu"),
    "datos": Path(os.environ.get("DATOS", "/datos")),
    "reporte": Path(os.environ.get("REPORTE", "/mediciones/servicio.csv")),
    "entorno": os.environ.get("ENTORNO", "local"),
    "imagenes": entero("IMAGENES", "64"),
    "tamano": entero("TAMANO", "1024"),
    "generador": os.environ.get("GENERADOR", "/usr/local/bin/generar"),
    "intentos": entero("INTENTOS", "3"),
    "espera_listo": entero("ESPERA_LISTO", "120"),
}

COLUMNAS = ["entorno", "trabajadores", "concurrencia", "imagenes", "segundos",
            "imagenes_por_segundo", "hilos_por_trabajador", "ms_motor_mediana"]


def registrar(mensaje):
    print(mensaje, flush=True)


def preparar_lote(entrada):
    entrada.mkdir(parents=True, exist_ok=True)
    existentes = sorted(entrada.glob("*.p[pg]m"))
    if existentes:
        return existentes
    n, lado = CONFIG["imagenes"], CONFIG["tamano"]
    registrar(f"entrada vacía: genero {n} imágenes de {lado}x{lado}")
    for i in range(n):
        subprocess.run([CONFIG["generador"], str(entrada / f"img{i:03d}.ppm"),
                        str(lado), str(lado), str(i)], check=True, capture_output=True)
    return sorted(entrada.glob("*.ppm"))


def esperar_trabajador():
    """Espera a que al menos una réplica conteste /readyz."""
    limite = time.monotonic() + CONFIG["espera_listo"]
    while time.monotonic() < limite:
        try:
            with urllib.request.urlopen(CONFIG["url"] + "/readyz", timeout=3) as r:
                if r.status == 200:
                    return
        except (urllib.error.URLError, OSError):
            pass
        time.sleep(1)
    sys.exit(f"el trabajador en {CONFIG['url']} no quedó listo en {CONFIG['espera_listo']} s")


def procesar(ruta, salida):
    """Manda una imagen y escribe el resultado. Reintenta los errores de red:
    una réplica que se reinicia no debe tumbar el lote entero."""
    cuerpo = ruta.read_bytes()
    url = f"{CONFIG['url']}/procesar?filtros={CONFIG['filtros']}"
    for intento in range(1, CONFIG["intentos"] + 1):
        peticion = urllib.request.Request(
            url, data=cuerpo, method="POST",
            headers={"Content-Type": "application/octet-stream"})
        try:
            with urllib.request.urlopen(peticion, timeout=300) as r:
                datos = r.read()
                (salida / (ruta.stem + ".pgm")).write_bytes(datos)
                return {
                    "ms": float(r.headers.get("X-Tiempo-Ms", "nan")),
                    "hilos": r.headers.get("X-Hilos", "?"),
                    "trabajador": r.headers.get("X-Trabajador", "?"),
                }
        except urllib.error.HTTPError as e:
            # Un 4xx no se arregla reintentando.
            if e.code < 500 or intento == CONFIG["intentos"]:
                raise RuntimeError(f"{ruta.name}: HTTP {e.code} {e.read().decode().strip()}")
        except (urllib.error.URLError, OSError) as e:
            if intento == CONFIG["intentos"]:
                raise RuntimeError(f"{ruta.name}: {e}")
        time.sleep(0.5 * intento)
    raise AssertionError("no se llega aquí")


def escribir_reporte(fila):
    reporte = CONFIG["reporte"]
    reporte.parent.mkdir(parents=True, exist_ok=True)
    nuevo = not reporte.exists() or reporte.stat().st_size == 0
    with open(reporte, "a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNAS, lineterminator="\n")
        if nuevo:
            w.writeheader()
        w.writerow(fila)


def main():
    entrada = CONFIG["datos"] / "entrada"
    salida = CONFIG["datos"] / "salida"
    salida.mkdir(parents=True, exist_ok=True)
    lote = preparar_lote(entrada)
    esperar_trabajador()
    registrar(f"lote de {len(lote)} imágenes a {CONFIG['url']}, "
              f"{CONFIG['concurrencia']} peticiones en vuelo, filtros {CONFIG['filtros']}")

    resultados, fallos = [], []
    inicio = time.perf_counter()
    with ThreadPoolExecutor(max_workers=CONFIG["concurrencia"]) as grupo:
        futuros = {grupo.submit(procesar, ruta, salida): ruta for ruta in lote}
        for futuro in as_completed(futuros):
            try:
                resultados.append(futuro.result())
            except RuntimeError as e:
                fallos.append(str(e))
                registrar(f"  falla {e}")
    segundos = time.perf_counter() - inicio

    if fallos:
        sys.exit(f"{len(fallos)} imágenes fallaron; no se escribe el reporte")

    por_trabajador = {}
    for r in resultados:
        por_trabajador[r["trabajador"]] = por_trabajador.get(r["trabajador"], 0) + 1
    hilos = sorted({r["hilos"] for r in resultados})
    fila = {
        "entorno": CONFIG["entorno"],
        "trabajadores": len(por_trabajador),
        "concurrencia": CONFIG["concurrencia"],
        "imagenes": len(resultados),
        "segundos": f"{segundos:.3f}",
        "imagenes_por_segundo": f"{len(resultados) / segundos:.2f}",
        "hilos_por_trabajador": "/".join(hilos),
        "ms_motor_mediana": f"{statistics.median(r['ms'] for r in resultados):.0f}",
    }
    registrar("reparto por réplica: " + ", ".join(
        f"{k}={v}" for k, v in sorted(por_trabajador.items())))
    registrar(f"{fila['imagenes']} imágenes en {fila['segundos']} s: "
              f"{fila['imagenes_por_segundo']} imágenes/s con {fila['trabajadores']} "
              f"trabajador(es) de {fila['hilos_por_trabajador']} hilo(s)")
    escribir_reporte(fila)
    # También en el registro, para recuperarla de un Job sin montar nada.
    registrar("CSV " + ",".join(str(fila[c]) for c in COLUMNAS))


if __name__ == "__main__":
    main()
