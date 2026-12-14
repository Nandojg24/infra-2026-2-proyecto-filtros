# Conclusiones

## Lectura de las cifras

**La mejora algorítmica y la de localidad pesan más que los núcleos.** Con un
hilo, el gaussiano separable fusionado (182,149 ms) es 3,0 veces más rápido
que la forma directa de 5x5 (554,667 ms). Con 8 hilos, la directa tarda
129,283 ms y la separable fusionada 39,794 ms: la separable sigue siendo 3,2
veces más rápida a igual número de hilos. En estas mediciones, la directa con
8 hilos sí supera a la separable con uno (129 frente a 182 ms).

**La paralelización por filas ayuda hasta 4 hilos, pero no todos los filtros
escalan igual.** A 4 hilos, la eficiencia de `gaussiano`, Sobel y
`ecualizar` es 0,94, 1,07 y 0,83; `otsu` queda en 0,62 y la cadena en 0,77.
De 4 a 8 hilos, Sobel baja de $S=4{,}28$ a $S=3{,}95$ y su tiempo sube de
30,811 a 33,340 ms; `gris` y `ecualizar` también se ralentizan. El barrido
secuencial de Otsu representa $7{,}4 \times 10^{-5}$ del tiempo total, así
que no explica ese aplanamiento. La máquina tiene 6 núcleos físicos y 12
hilos lógicos, y las mediciones se hicieron en Ubuntu sobre WSL2; no se puede
atribuir el límite a un único recurso a partir de estos resultados.

**La reducción es donde la paralelización ingenua falla.** El histograma con
un arreglo compartido y `atomic` tarda 16,0 veces más que el privado con un
hilo. La versión compartida mejora hasta 4 hilos, pero a 8 sube de 60,6 a
90,4 ms. Con histogramas privados en la pila de cada hilo y una suma final de
256 enteros, el speedup llega a $S(8)=2{,}93$; a 8 hilos es 41,1 veces más
rápido que el compartido. Como la suma es entera, el resultado es idéntico
para cualquier número de hilos.

**La optimización de localidad reduce tiempo y memoria residente.** Fusionar
las dos pasadas del gaussiano con un anillo de cinco filas por hilo mejoró el
tiempo de 223,401 a 182,149 ms con un hilo, y de 115,724 a 39,794 ms con 8
hilos. Con 4 hilos, la eficiencia pasó de 0,52 a 0,94. En la corrida de
`/usr/bin/time -v`, el máximo RSS bajó de 168524 a 69588 KiB (58,7 % menos) y
los fallos menores de página de 680127 a 24826. El perfilador no midió
instrucciones ni fallos de caché, así que no se atribuye a esos eventos lo que
no se contó. La reducción de RSS es consistente con evitar el intermedio
completo de 128 MB.

**Más réplicas o más hilos.** En local, pasar de 1 a 4 trabajadores de 2 hilos
subió el throughput de 60,3 a 117,7 imágenes/s (1,95 veces, no 4). La
máquina ya estaba casi llena y cada motor pasó de 16 a 22 ms por imagen al
compartir L3 y memoria. Las imágenes de 1024x1024 son pequeñas: la cadena
tarda unos 16 ms con 2 hilos, y en ese tamaño un motor con más hilos rinde
cada vez menos (la eficiencia de la cadena con 8 hilos es 0,37). Conviene dar
más hilos a una réplica cuando cada imagen es grande y la réplica tiene
núcleos físicos libres en su nodo. Conviene poner más réplicas cuando el lote
tiene muchas imágenes independientes y cada réplica puede tener su propia
máquina (su caché y su ancho de banda), como en GKE con una réplica por nodo.

En GKE, una réplica obtuvo 23,81 imágenes/s y tres réplicas 23,31 imágenes/s,
frente a 60,33 y 117,74 imágenes/s en local con una y cuatro respectivamente.
El cambio en GKE fue de −2,1 %, a pesar de que la mediana del motor bajó de
38 a 32 ms; las tres réplicas procesaron 18, 18 y 28 imágenes. Al disponer de
una sola corrida por configuración y de entornos diferentes, no se puede
atribuir el resultado a una causa específica: haría falta repetir las
mediciones y separar los tiempos de red, cómputo y E/S.

## Qué se intentó y no funcionó

- **El histograma con `atomic`.** Es correcto, pero más lento que el
  secuencial con cualquier número de hilos. Se conserva
  (`histograma_compartido`) solo para la comparación.
- **El gaussiano de dos pasadas completas.** Fue la primera versión. Escalaba
  a $S(8) = 2{,}35$ y por eso se escogió para la optimización de localidad.
  Se conserva como `gaussiano_base` para repetir la medición del antes.
- **El análisis de C++ con SonarQube.** La idea era analizar también el motor
  pasando a Sonar la base de compilación (`compile_commands.json`). La edición
  Community del contenedor no trae el analizador de C/C++, así que el motor
  quedó cubierto con `-Wall -Wextra -Werror` en el flujo de Actions.
- **Medir justo después de un rollout.** En la prueba con kind, el Job lanzado
  apenas terminó `rollout status` vio 4 réplicas en vez de 3: la réplica vieja
  seguía atendiendo mientras terminaba. El flujo ahora espera a que solo
  queden las réplicas pedidas.

- **Desplegar en GKE con la configuración inicial.** La política institucional
  prohibía IP públicas en los nodos; se usaron nodos privados, IP alias y
  acceso DNS. El rollout inicialmente falló con `ImagePullBackOff` y un 403
  de Artifact Registry; el permiso de lectura de la cuenta de los nodos
  permitió recuperar las tres réplicas y completar las corridas en Actions.

## Límites encontrados

- **La medición se hizo en WSL2.** El hipervisor Microsoft y los 7,6 GiB que
  WSL2 expuso (frente a 16 GB físicos) forman parte del entorno medido. La
  planificación de la VM y la carga del equipo pueden variar entre corridas;
  la mediana de cuatro corridas atenúa el ruido, pero no lo elimina.
- **El lote del servicio es corto.** 64 imágenes de 1024x1024 se procesan en
  0,5 a 1 s, así que el arranque de las conexiones y la generación del primer
  archivo pesan en la cifra. Un lote más grande mediría mejor el régimen
  estable.
- **Un proceso por petición.** El trabajador lanza el binario del motor en
  cada petición y le pasa la imagen por un archivo en `/tmp`. Con imágenes de
  16 ms de cómputo, ese costo fijo (crear el proceso y escribir y leer 4 MB)
  no es despreciable. Mantener el motor vivo y pasarle las imágenes por una
  tubería lo quitaría, pero el enunciado permite el diseño simple y lo
  escogimos por eso.
- **Límite del perfilado.** Se usó `/usr/bin/time -v`, que es una de las
  herramientas aceptadas por el enunciado y reporta tiempo, uso de CPU,
  memoria residente y fallos de página, pero no ciclos ni fallos de caché. En
  WSL2, `perf stat` no encontró eventos de hardware compatibles.

## Qué haríamos distinto con más tiempo

- Repetir las mediciones en Linux nativo y compararlas con WSL2, para
  cuantificar el efecto de la virtualización y separar mejor sus variaciones
  del comportamiento del motor.
- Fusionar también las etapas de la cadena por bandas de filas (gris,
  gaussiano y Sobel sobre la misma banda, mientras está en caché), en vez de
  escribir una imagen completa de 16 MB entre etapa y etapa. Es la misma idea
  que funcionó dentro del gaussiano, llevada a la cadena.
- Medir el throughput variando `CONCURRENCIA` y `OMP_NUM_THREADS` con el mismo
  número total de núcleos (4 réplicas × 2 hilos contra 2 × 4 contra 1 × 8),
  para responder con datos cuándo conviene más hilos y cuándo más réplicas.
