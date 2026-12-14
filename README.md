# Procesamiento de imágenes por lotes

Motor de filtros en C++ con OpenMP, un trabajador que lo expone por HTTP y un
despachador que reparte el lote entre varios trabajadores.

## Integrantes

| Nombre completo | Código | Correo institucional |
|---|---|---|
| Juan Manuel Mejia Hernandez | 202459732  | juan.m.mejia@correounivalle.edu.co  |
| Daniel Antonio Hoyos Ruiz       | 2459736  | daniel.antonio.hoyos@correo.univalle.edu.co|
| Nicolle Lopez Colonia       | 2259630  | nicolle.lopez@correounivalle.edu.co|
| Juan Fernando Jimenez Garcia        | 2459394 | juan.jimenez.garcia@correounivalle.edu.co |


El informe está en [`docs/`](docs/README.md).

## Correr el servicio en local

Requiere Docker con Compose. Desde la raíz del repositorio, una sola orden
construye las imágenes, levanta los trabajadores, genera el lote de 64
imágenes de 1024x1024 si no existe, lo procesa y agrega una fila a
`mediciones/servicio.csv`:

```console
$ docker compose -f deploy/local/docker-compose.yml up --build --scale trabajador=1 --exit-code-from despachador
$ docker compose -f deploy/local/docker-compose.yml up --build --scale trabajador=4 --exit-code-from despachador
```

Las salidas quedan en el volumen `filtros_lote` (`salida/`). Para empezar de
cero: `docker compose -f deploy/local/docker-compose.yml down -v`.

## Qué trae el repositorio

```
motor/            el motor en C++ con OpenMP
  src/            lectura y escritura de PPM y PGM, y los filtros
  tests/          pruebas de corrección y el comparador byte a byte
  bench/          arnés de medición y generador de la imagen de medición
trabajador/       capa HTTP sobre el motor
despachador/      reparto del lote
mediciones/       las tablas que alimentan el informe
deploy/local/     el servicio completo con Docker Compose
deploy/nube/      los manifiestos del clúster
docs/             el informe, en cuatro archivos más el índice
```

Los filtros del motor son `gris`, `caja`, `gaussiano` (separable), `sobel`,
`ecualizar` y `otsu`, cada uno en versión secuencial y paralela. Para las
mediciones están además `gaussiano5x5` (la forma directa) y `gaussiano_base`
(la separable antes de la optimización de localidad).

## Construir y correr el motor

```console
$ cd motor
$ make
g++ -std=c++17 -O2 -Wall -Wextra -fopenmp -Isrc -o motor src/main.cpp src/filtros.cpp src/imagen.cpp
g++ -std=c++17 -O2 -Wall -Wextra -fopenmp -Isrc -o comparar tests/comparar.cpp
g++ -std=c++17 -O2 -Wall -Wextra -fopenmp -Isrc -o generar bench/generar.cpp src/imagen.cpp
g++ -std=c++17 -O2 -Wall -Wextra -fopenmp -Isrc -o arnes bench/arnes.cpp src/filtros.cpp src/imagen.cpp
```

El motor recibe la cadena de filtros separados por comas, la imagen de entrada
y la de salida. Con `--secuencial` corre la versión de un hilo:

```console
$ ./motor gris tests/datos/entrada.ppm /tmp/salida.pgm
$ ./motor caja,caja tests/datos/entrada.ppm /tmp/suave.ppm --secuencial
```

La cadena del lote es `gris,gaussiano,sobel,otsu`: entra un PPM de color y
sale un PGM binario. Cada filtro necesita cierto número de canales y entrega
otro, así que el motor recorre la cadena llevando la cuenta y la rechaza antes
de aplicar nada cuando un filtro no va a recibir lo que necesita. `gris` pide
tres canales y devuelve uno; `sobel` y `otsu` piden uno; `caja` y `gaussiano`
trabajan con cualquiera de los dos; `ecualizar` pide uno.

## Las pruebas

```console
$ make test
Salida esperada, calculada aparte:
  ok    gris sobre la imagen de prueba
  ok    caja sobre la imagen de prueba
Filtros nuevos contra la referencia:
  ok    gaussiano paralelo sobre entrada
  ...
Paralelo contra secuencial, imagen de 512x509, con 1 y con 8 hilos:
  ok    gris idéntico al secuencial con 1 hilo(s)
  ...
  ok    cadena idéntico al secuencial con 8 hilo(s)
...
todas las pruebas pasaron
```

Las salidas esperadas de `tests/datos/` se calcularon con una implementación
aparte de las mismas definiciones (`tests/referencia.py` para los filtros
nuevos), así que una prueba que pasa dice que las dos coinciden. Un filtro nuevo se prueba igual: su salida paralela tiene que
ser idéntica byte a byte a la secuencial, y `comparar` es quien lo dice.

## Medir

La imagen de medición es de 4096x4096 y no se versiona: la escribe el
generador, que produce siempre el mismo archivo.

```console
$ ./generar /tmp/medicion.ppm 4096 4096
escrito /tmp/medicion.ppm: 4096x4096, 50331648 bytes de píxeles
```

El arnés cronometra solo la llamada al filtro, con la imagen ya en memoria, y
escribe una fila por repetición. El número de hilos sale de
`OMP_NUM_THREADS`; el resumen de la mediana descarta la primera corrida.

```console
$ OMP_NUM_THREADS=1 ./arnes gris /tmp/medicion.ppm 3 --encabezado
filtro,hilos,repeticion,milisegundos
gris,1,1,2.51226
gris,1,2,2.46808
gris,1,3,2.09325
gris con 1 hilo: mediana 2.28067 ms sobre 2 corridas
```

`bench/medir.sh` recorre 1, 2, 4 y 8 hilos para los filtros que se le pasen y
deja la tabla completa en `mediciones/motor.csv`:

```console
$ bash bench/medir.sh /tmp/medicion.ppm gris caja gaussiano sobel otsu cadena
escrito ../mediciones/motor.csv con 120 filas
$ python3 bench/resumen.py ../mediciones/motor.csv     # tablas T, S, E y gráfica
```

## Desplegar en GKE

La infraestructura se crea con `deploy/nube/infra.sh` y el despliegue lo hace
el flujo `.github/workflows/desplegar.yml` en cada push a `main`. Los pasos y
los secretos que necesita están en
[`docs/03-despliegue.md`](docs/03-despliegue.md).

## Análisis estático

```console
$ docker compose -f deploy/local/sonarqube.yml up -d servidor
$ SONAR_TOKEN=<token> docker compose -f deploy/local/sonarqube.yml run --rm escaner
```

## Convenciones que no cambian

De ellas depende que la comparación byte a byte signifique algo.

1. **Bordes por repetición del píxel más cercano.** La vecindad que se sale de
   la imagen usa el píxel del borde: las coordenadas se recortan a
   `[0, ancho-1]` y `[0, alto-1]`. No se rellena con ceros ni se recorta la
   salida.
2. **Acumulación en `double` y redondeo al final**, al entero más cercano con
   los empates hacia arriba, saturando a `[0, 255]`. Están en `redondear()`.
3. **Las reducciones son sobre enteros.** El histograma acumula contadores
   enteros y Otsu trabaja sobre el histograma, así que el resultado no depende
   del orden en que los hilos acumulen.
