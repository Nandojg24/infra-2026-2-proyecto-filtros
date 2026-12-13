# Despliegue

> Los bloques marcados **Pendiente** se llenan con la evidencia de la corrida
> en GKE: capturas, cifras de la nube, gasto y apagado.

## Contenedores

Los dos Dockerfile se construyen **desde la raíz del repositorio**
(`docker build -f trabajador/Dockerfile .`), no desde su carpeta como en el
ejemplo del enunciado. El motor está en `motor/` y las dos imágenes lo
necesitan: el trabajador para correr los filtros y el despachador para
generar el lote. `.dockerignore` deja entrar solo las fuentes que se copian.
Los binarios compilados en la máquina de desarrollo nunca entran a una
imagen.

### `trabajador/Dockerfile`

Tiene dos etapas, las dos sobre `python:3.12-slim-bookworm`, para que el
binario encuentre en la imagen final las mismas bibliotecas con las que se
enlazó:

1. **`motor`:** instala `g++` y `make` y compila `motor/motor` con el Makefile
   del repositorio, con las mismas banderas `-O2 -Wall -Wextra -fopenmp`.
2. **Final:** instala solo `libgomp1` (el runtime de OpenMP) y Flask, y copia
   el binario a `/usr/local/bin/motor` y `app.py`. El compilador no llega a
   la imagen final.

Además:
- Corre como usuario sin privilegios (uid 10001). Solo escribe en `/tmp`.
- `OMP_NUM_THREADS=2` por defecto. Compose y el ConfigMap lo pueden cambiar.
- `ESCUCHAR=0.0.0.0` abre el servidor a la red del contenedor. Fuera del
  contenedor, `app.py` escucha solo en `127.0.0.1` (ver el hallazgo de Sonar
  más abajo).
- `HEALTHCHECK` contra `/readyz`.

### `despachador/Dockerfile`

También tiene dos etapas:

1. **`generador`:** compila `motor/generar`.
2. **Final:** Python con solo la biblioteca estándar (el despachador no tiene
   dependencias), el generador y `despachador.py`.

Corre como uid 1000. `/datos` se crea con ese dueño para que el volumen nuevo
lo herede.

## Despliegue local con Docker Compose

Una sola orden, desde la raíz del repositorio:

```console
$ docker compose -f deploy/local/docker-compose.yml up --build --scale trabajador=4 --exit-code-from despachador
```

El despachador genera el lote si el volumen está vacío, espera a que alguna
réplica conteste `/readyz`, procesa las 64 imágenes, agrega su fila a
`mediciones/servicio.csv` y termina. `--exit-code-from` apaga entonces a los
trabajadores y devuelve el código de salida del despachador.

`deploy/local/docker-compose.yml`, comentado:

```yaml
name: filtros

services:
  trabajador:
    build:
      context: ../..                    # la raíz: el Dockerfile necesita motor/
      dockerfile: trabajador/Dockerfile
    image: filtros-trabajador:local
    # Sin "ports" ni "container_name": así --scale puede levantar N copias,
    # y todas responden al nombre "trabajador" en la red de Compose.
    environment:
      OMP_NUM_THREADS: "2"              # hilos del motor en cada réplica
      MOTORES_SIMULTANEOS: "1"          # un motor a la vez por réplica
    healthcheck:                        # sano = /readyz responde 200
      test: ["CMD", "python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/readyz', timeout=2)"]
      interval: 3s
      timeout: 3s
      retries: 10

  despachador:
    build:
      context: ../..
      dockerfile: despachador/Dockerfile
    image: filtros-despachador:local
    environment:
      URL_TRABAJADOR: "http://trabajador:8000"  # siempre el mismo nombre
      CONCURRENCIA: "8"                 # peticiones en vuelo
      FILTROS: "gris,gaussiano,sobel,otsu"
      ENTORNO: "local"                  # primera columna de servicio.csv
      IMAGENES: "64"                    # tamaño del lote si hay que generarlo
      TAMANO: "1024"
      DATOS: "/datos"
      REPORTE: "/mediciones/servicio.csv"
    volumes:
      - lote:/datos                     # el almacenamiento: solo aquí se monta
      - ../../mediciones:/mediciones    # la tabla versionada del repositorio
    depends_on:
      trabajador:
        condition: service_healthy      # no arranca hasta que haya una réplica lista

volumes:
  lote:
```

## Despliegue en GKE

### Infraestructura: `deploy/nube/infra.sh`

El clúster, el registro de imágenes, la cuenta de servicio del despliegue y la
federación de identidades se crean con órdenes `gcloud` versionadas, no desde
la consola web:

```console
$ bash deploy/nube/infra.sh crear  <proyecto> <dueño/repositorio>
$ bash deploy/nube/infra.sh estado <proyecto>
$ bash deploy/nube/infra.sh borrar <proyecto>
```

El script no lleva escrito ningún proyecto ni cuenta. Todo llega por
argumentos, y al final imprime los valores de los secretos que necesita el
flujo. Crea lo siguiente:

- **Un clúster zonal Standard** (`us-central1-a`) con 3 nodos `e2-standard-4`
  (4 vCPU y 16 GB cada uno). Es zonal porque la tarifa de gestión del primer
  clúster zonal la cubre el nivel gratuito, y el gasto queda en los nodos.
  Son tres nodos para que cada réplica del trabajador tenga su nodo.
- **Un repositorio Docker en Artifact Registry** (`us-central1`).
- **La cuenta de servicio `despliegue-github`**, con solo
  `artifactregistry.writer` sobre ese repositorio y `container.developer` en
  el proyecto.
- **Un pool de Workload Identity** con un proveedor OIDC que confía en
  `token.actions.githubusercontent.com`, con la condición
  `assertion.repository == '<dueño/repositorio>'`: solo los tokens del fork
  sirven.

### Manifiestos: `deploy/nube/`

| Archivo | Objeto | Qué declara |
|---|---|---|
| `00-configmap.yaml` | ConfigMap `filtros` | `OMP_NUM_THREADS`, `FILTROS_DEFECTO`, `FILTROS`, `CONCURRENCIA`, `URL_TRABAJADOR`, `ENTORNO`, tamaño del lote |
| `10-almacenamiento.yaml` | PersistentVolumeClaim `lote` | 2 GiB, `ReadWriteOnce`, la clase por defecto (`standard-rwo` en GKE) |
| `20-trabajador.yaml` | Deployment + Service `trabajador` | 3 réplicas, sondas, requests y limits, antiafinidad por nodo; Service `ClusterIP` en el puerto 8000 |
| `30-despachador-job.yaml` | Job `despachador` | Monta el PVC en `/datos`, lee el ConfigMap y termina al acabar el lote |

Las imágenes en los manifiestos son los marcadores `IMAGEN_TRABAJADOR` e
`IMAGEN_DESPACHADOR`. `deploy/nube/renderizar.sh` los reemplaza por la imagen
publicada con la etiqueta del commit (`…/trabajador:<sha>`) y **rechaza
`latest`** o una imagen sin etiqueta. Así el registro y el proyecto no quedan
escritos en el repositorio.

**Sondas del trabajador.**
- **Liveness:** `GET /healthz` cada 10 s, 3 fallos seguidos reinician el pod.
- **Readiness:** `GET /readyz` cada 5 s, 2 fallos lo sacan del Service.

La readiness corre el binario del motor. Si la imagen quedara sin motor, o con
uno que no carga sus bibliotecas, el pod nunca recibe tráfico y el rollout no
termina.

**Requests y limits.**

| Contenedor | CPU req = lim | Memoria req = lim | Disco efímero req / lim | Por qué |
|---|---|---|---|---|
| trabajador | 2 | 512 Mi | 256 Mi / 1 Gi | 2 CPU porque `OMP_NUM_THREADS=2`. Con requests igual a limits el pod es QoS **Guaranteed**: tiene esos 2 núcleos reservados y no se le dan más aunque el nodo esté libre. Así una medición con 3 réplicas son exactamente 6 núcleos, y la comparación con 1 réplica se puede leer. 512 Mi alcanza de sobra: Flask ocupa unos 60 MB y una imagen de 1024x1024 en color son 3 MB, más su salida y los buffers del gaussiano. El disco efímero es `/tmp`, con la entrada y la salida de cada petición. |
| despachador | 0,5 / 1 | 256 Mi / 512 Mi | 64 Mi / 256 Mi | Casi todo el tiempo espera respuestas de red. Leer y escribir archivos de 3 MB y mantener 8 peticiones en vuelo no necesita más de medio núcleo. |

Con 3 nodos de 4 vCPU (unos 3,9 asignables cada uno), cada nodo tiene una
réplica de 2 CPU y queda espacio para el despachador y los pods del sistema.
La antiafinidad preferida reparte las réplicas una por nodo, para que no
compitan por el ancho de banda de memoria de la misma máquina.

**Seguridad.** Los dos pods corren sin root (`runAsNonRoot`) y sin el token de
la cuenta de servicio montado (`automountServiceAccountToken: false`). Ninguno
habla con la API de Kubernetes.

### Prueba local de los manifiestos

Antes de gastar crédito, los manifiestos se aplicaron en un clúster local con
[kind](https://kind.sigs.k8s.io/), con los mismos pasos del flujo de Actions:
renderizar, aplicar, `rollout status`, borrar el Job, aplicar el Job y
`kubectl wait --for=condition=complete`. El rollout terminó con las tres
réplicas listas (las sondas funcionan), y el Job corrió el lote completo con
3 y con 1 réplica. El Service repartió 22, 21 y 21 imágenes entre las tres.

Esa prueba encontró un problema real. Justo después de un rollout, la réplica
vieja que está terminando todavía atiende conexiones, y el despachador contó
4 réplicas en vez de 3. El flujo ahora espera a que solo queden `REPLICAS`
pods antes de lanzar el Job.

## Flujo de GitHub Actions: `.github/workflows/desplegar.yml`

Corre en cada push a `main` y también a mano (`workflow_dispatch`), con un
parámetro `replicas` para medir con 1 y con 3 réplicas sin aplicar nada desde
la terminal.

| Paso | Qué hace |
|---|---|
| **Job `probar`** | |
| Compilar el motor | `make -C motor all` con `-Wall -Wextra -Werror`: cualquier aviso falla el flujo |
| Pruebas | `make -C motor test`: referencia y comparación byte a byte paralelo/secuencial con 1 y 8 hilos |
| Sintaxis de Python | `py_compile` del trabajador, el despachador y la referencia |
| **Job `desplegar`** (necesita `probar`) | |
| Autenticarse | `google-github-actions/auth@v2` con Workload Identity Federation |
| Publicar imágenes | `docker build` de las dos imágenes y `docker push` a Artifact Registry con la etiqueta `${{ github.sha }}` |
| Credenciales del clúster | `google-github-actions/get-gke-credentials@v2` |
| Aplicar | `renderizar.sh` con las imágenes del commit, `kubectl apply` del ConfigMap, el PVC, el Deployment y el Service, `kubectl scale` a `replicas`, `kubectl rollout status --timeout=300s`, y la espera a que salgan las réplicas viejas |
| Correr el lote | Borra el Job anterior (un Job no se puede modificar), aplica el nuevo, espera `condition=complete` y guarda el registro del despachador y su fila CSV como artefacto de la corrida |

El job `desplegar` solo corre si el repositorio tiene la variable
`GCP_PROYECTO`. Mientras no la tiene (o después de apagar el clúster) el flujo
solo compila y prueba.

### Autenticación: Workload Identity Federation

Usamos **federación de identidades**, no una llave de cuenta de servicio.
GitHub emite para cada corrida un token OIDC firmado que dice de qué
repositorio y rama viene (`permissions: id-token: write`). El proveedor de
Google Cloud lo acepta solo si `repository` es el fork, y lo cambia por
credenciales de la cuenta `despliegue-github` que duran una hora.

Lo escogimos por tres razones:
- No hay ninguna llave de larga vida que guardar, rotar o filtrar por
  accidente. Una llave JSON en los secretos sirve para siempre a quien la
  obtenga, desde cualquier lugar.
- La condición por repositorio hace que un token de otro repositorio no sirva
  aunque alguien copie el flujo.
- Los dos "secretos" del flujo (`WIF_PROVIDER` y `GCP_SA`) no son credenciales.
  Son nombres de recursos, y sin un token de GitHub válido no sirven de nada.

Ninguna credencial está en el repositorio. El proyecto llega como variable
(`vars.GCP_PROYECTO`) y el proveedor y la cuenta como secretos.

### Evidencia del rollout

> **Pendiente:** captura de la corrida de Actions que aplicó los manifiestos,
> con el registro de `kubectl rollout status`, la imagen desplegada
> (`…/trabajador:<sha>`) y `kubectl get pods -o wide` con las tres réplicas en
> nodos distintos.

## Calidad de código con SonarQube

SonarQube corre **como contenedor** (`deploy/local/sonarqube.yml`, imagen
`sonarqube:community`). El análisis lo hace el contenedor oficial
`sonarsource/sonar-scanner-cli` con la configuración de
`sonar-project.properties`:

```console
$ docker compose -f deploy/local/sonarqube.yml up -d servidor
$ SONAR_TOKEN=<token> docker compose -f deploy/local/sonarqube.yml run --rm escaner
```

El token se pasa por el ambiente y no está en ningún archivo.
`sonar-project.properties` analiza `motor/src`, `motor/bench`, `trabajador`,
`despachador`, `deploy` y `.github`, con `motor/tests` como pruebas. La edición
Community (26.12) no trae el analizador de C/C++. Analiza Python, Dockerfile,
manifiestos de Kubernetes, YAML y la búsqueda de secretos. El motor queda
cubierto por `-Wall -Wextra -Werror` en el flujo.

El primer análisis encontró **7 hallazgos**:

| Severidad | Regla | Dónde | Hallazgo |
|---|---|---|---|
| Blocker | `python:S8392` | `trabajador/app.py` | La aplicación escucha en todas las interfaces |
| Critical | `python:S4502` | `trabajador/app.py` | Protección CSRF deshabilitada |
| Major | `kubernetes:S6865` | `20-trabajador.yaml` | Token de la cuenta de servicio montado sin RBAC |
| Major | `kubernetes:S6865` | `30-despachador-job.yaml` | Ídem |
| Major | `kubernetes:S6897` | `20-trabajador.yaml` | Sin request de almacenamiento efímero |
| Major | `kubernetes:S6897` | `30-despachador-job.yaml` | Ídem |
| Major | `kubernetes:S6870` | `30-despachador-job.yaml` | Sin límite de almacenamiento efímero |

Después de las correcciones, el segundo análisis quedó con **0 hallazgos
abiertos** y el quality gate en **OK**.

### Hallazgo 1: el servidor escuchaba en todas las interfaces (`python:S8392`)

Antes, `trabajador/app.py`:

```python
app.run(host="0.0.0.0", port=int(os.environ.get("PUERTO", "8000")), threaded=True)
```

Si alguien corre `python app.py` fuera de un contenedor (por ejemplo para
probarlo en su máquina), el motor queda expuesto a toda la red local sin
autenticación. Después, el valor por defecto es solo la interfaz local, y el
Dockerfile abre todas de forma explícita, porque dentro del contenedor es la
única manera de que la red de Compose o el Service lo alcancen:

```python
app.run(host=os.environ.get("ESCUCHAR", "127.0.0.1"),
        port=int(os.environ.get("PUERTO", "8000")), threaded=True)
```

```dockerfile
ENV PYTHONUNBUFFERED=1 \
    OMP_NUM_THREADS=2 \
    ESCUCHAR=0.0.0.0
```

### Hallazgo 2: token de la API de Kubernetes montado sin necesidad (`kubernetes:S6865`)

Antes, los dos pods montaban el token de la cuenta de servicio `default` en
`/var/run/secrets/kubernetes.io/serviceaccount`, que es lo que hace Kubernetes
si no se dice nada:

```yaml
    spec:
      securityContext:
        runAsNonRoot: true
        runAsUser: 10001
```

Ni el trabajador ni el despachador hablan con la API de Kubernetes. El token
solo le serviría a alguien que tomara control del contenedor (el trabajador
procesa bytes que llegan de la red). Después:

```yaml
    spec:
      # El trabajador no habla con la API de Kubernetes: sin el token de la
      # cuenta de servicio montado, un contenedor comprometido no lo tiene.
      automountServiceAccountToken: false
      securityContext:
        runAsNonRoot: true
        runAsUser: 10001
```

### Hallazgo 3: sin requests ni limits de almacenamiento efímero (`kubernetes:S6897`, `S6870`)

Antes, los contenedores declaraban CPU y memoria, pero no disco:

```yaml
          resources:
            requests:
              cpu: "2"
              memory: 512Mi
            limits:
              cpu: "2"
              memory: 512Mi
```

El trabajador escribe la entrada y la salida de cada petición en `/tmp`, que
es disco efímero del nodo. Sin límite, una petición enorme o una fuga de
archivos temporales podría llenar el disco del nodo y afectar a los otros
pods. Después:

```yaml
          resources:
            requests:
              cpu: "2"
              memory: 512Mi
              ephemeral-storage: 256Mi
            limits:
              cpu: "2"
              memory: 512Mi
              ephemeral-storage: 1Gi
```

### Hallazgo revisado y no corregido: CSRF (`python:S4502`)

Sonar marca que la aplicación Flask no tiene protección CSRF. CSRF es un
ataque en el que un sitio malicioso hace que el navegador de una víctima envíe
una petición reutilizando su sesión autenticada (sus cookies). El trabajador
no tiene cookies, sesiones, formularios ni usuarios. Lo llama solo el
despachador, desde dentro de la red de Compose o del clúster (Service
`ClusterIP`), con un cuerpo `application/octet-stream`. No hay sesión que
reutilizar, así que el hallazgo se marcó en SonarQube como falso positivo con
esa justificación.

> **Pendiente:** captura del tablero de SonarQube con el proyecto
> `infra-filtros` (quality gate OK, 0 hallazgos abiertos) y de la lista de
> hallazgos cerrados.

## Throughput del servicio

Lote de 64 imágenes de 1024x1024 con la cadena `gris,gaussiano,sobel,otsu`,
`CONCURRENCIA=8` y 2 hilos por trabajador. Lo escribe el despachador en
`mediciones/servicio.csv`.

| Entorno | Trabajadores | Hilos por trabajador | CPU total | Segundos | Imágenes/s |
|---|---:|---:|---:|---:|---:|
| Local (Compose) | 1 | 2 | 2 | 1.061 | 60.33 |
| Local (Compose) | 4 | 2 | 8 | 0.544 | 117.74 |
| GKE | 1 | 2 | 2 | **Pendiente** | **Pendiente** |
| GKE | 3 | 2 | 6 | **Pendiente** | **Pendiente** |

`servicio.csv` tiene, además de las columnas que pide el enunciado
(`entorno, trabajadores, concurrencia, imagenes, segundos`), tres más:
`imagenes_por_segundo`, `hilos_por_trabajador` (de `X-Hilos`) y
`ms_motor_mediana` (de `X-Tiempo-Ms`). Agregamos esas tres porque sin ellas
una fila no dice con cuánta máquina se midió ni cuánto del tiempo fue cómputo.
`trabajadores` no es un parámetro: es el número de réplicas distintas que el
despachador vio responder.

Con 4 trabajadores en local el throughput sube 1,95 veces, no 4. La máquina
tiene 6 núcleos físicos (12 hilos), y 4 réplicas de 2 hilos más el despachador
y Docker ya la ocupan. Además, la mediana del motor sube de 16 a 22 ms por
imagen: con 4 motores a la vez, cada uno tiene menos caché L3 y menos ancho
de banda de memoria. El reparto no crea capacidad nueva. Lo que se gana es
usar núcleos que con una réplica de 2 hilos estaban ociosos.

## Gasto del crédito y apagado

> **Pendiente:** gasto tomado del tablero de facturación del proyecto (captura)
> y evidencia del apagado:
>
> ```console
> $ bash deploy/nube/infra.sh borrar <proyecto>
> ```
>
> con la salida de `gcloud container clusters list` vacía al final.
