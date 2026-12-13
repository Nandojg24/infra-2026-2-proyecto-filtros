# Arquitectura del servicio

El servicio aplica la cadena `gris → gaussiano → sobel → otsu` a un lote de
imágenes PPM y deja las salidas PGM binarias. Tiene tres componentes, cada uno
en su contenedor, y el único parámetro que cambia entre una medición y otra es
el número de réplicas del trabajador.

## Componentes

| Componente | Qué hace | Imagen | Se replica |
|---|---|---|---|
| **Trabajador** | Recibe una imagen por HTTP, corre el motor en C++ con la cadena pedida y devuelve el resultado. No guarda nada entre peticiones. | `trabajador/Dockerfile`: Python 3.12 + Flask + el binario `motor` compilado en la primera etapa | Sí |
| **Despachador** | Lee el lote de `entrada/`, mantiene varias peticiones en vuelo hacia `http://trabajador:8000`, escribe las salidas en `salida/` y reporta el throughput. | `despachador/Dockerfile`: Python 3.12 con solo la biblioteca estándar + el generador del lote | No (1 réplica; Job en Kubernetes) |
| **Almacenamiento** | `entrada/` y `salida/`. Un volumen de Compose (`lote`) en local y un PersistentVolumeClaim (`lote`) en GKE. | — | No |

```mermaid
flowchart LR
    subgraph almacenamiento["Almacenamiento (volumen / PVC lote)"]
        E[(entrada/)]
        S[(salida/)]
    end
    subgraph red["Red de Compose o clúster de Kubernetes"]
        D["Despachador<br/>Python · ThreadPoolExecutor<br/>1 réplica / Job"]
        SV{{"trabajador:8000<br/>DNS de Compose<br/>o Service ClusterIP"}}
        T1["Trabajador 1<br/>Flask + motor C++"]
        T2["Trabajador 2<br/>Flask + motor C++"]
        T3["Trabajador N<br/>Flask + motor C++"]
    end
    E -- lee PPM --> D
    D -- escribe PGM --> S
    D -- "POST /procesar<br/>(CONCURRENCIA en vuelo)" --> SV
    SV --> T1
    SV --> T2
    SV --> T3
```

Una petición, de principio a fin:

```mermaid
sequenceDiagram
    participant D as Despachador
    participant N as trabajador:8000 (DNS / Service)
    participant F as Flask (réplica k)
    participant M as motor (C++ / OpenMP)
    D->>N: POST /procesar?filtros=gris,gaussiano,sobel,otsu<br/>cuerpo: bytes del PPM
    N->>F: conexión a una réplica lista
    F->>F: valida la cadena (filtro desconocido → 400)
    F->>M: motor <filtros> /tmp/entrada /tmp/salida<br/>(con OMP_NUM_THREADS hilos)
    M-->>F: código de salida y PGM en /tmp
    F-->>D: 200 + bytes del PGM<br/>X-Tiempo-Ms, X-Hilos, X-Trabajador
    D->>D: escribe salida/<imagen>.pgm
```

## Contrato HTTP del trabajador

| Ruta | Petición | Respuesta |
|---|---|---|
| `POST /procesar?filtros=<lista>` | Cuerpo: la imagen en crudo (`application/octet-stream`). `filtros` es opcional; sin ella se usa `FILTROS_DEFECTO` del ConfigMap. | `200` con el PGM/PPM resultante en crudo y las cabeceras `X-Tiempo-Ms` (tiempo del motor), `X-Hilos` (hilos OpenMP) y `X-Trabajador` (nombre de la réplica). |
| `GET /healthz` | — | `200 ok` mientras el proceso vive. Sonda de liveness. |
| `GET /readyz` | — | `200 listo` solo si el binario del motor existe, arranca y responde con su mensaje de uso; si no, `503`. Sonda de readiness. |

Códigos de estado de `/procesar`:

| Código | Cuándo |
|---|---|
| `200` | La cadena se aplicó. |
| `400` | Un filtro desconocido (`filtro desconocido: blur`), una cadena que no se puede aplicar a esos canales (`sobel necesita una imagen de un canal`), un cuerpo vacío o una imagen que no es P5/P6 con máximo 255. El motor sale con código 1 en estos casos y el trabajador devuelve su mensaje. |
| `500` | El motor falló por otra razón (código distinto de 0 y 1). |

```http
POST /procesar?filtros=gris,gaussiano,sobel,otsu
Content-Type: application/octet-stream

<bytes del PPM de entrada>

HTTP/1.1 200 OK
Content-Type: application/octet-stream
X-Tiempo-Ms: 16
X-Hilos: 2
X-Trabajador: trabajador-84887b56b5-bm2tv

<bytes del PGM de salida>
```

`X-Trabajador` no lo pide el enunciado. La agregamos para que el despachador
cuente cuántas réplicas distintas atendieron el lote y cuántas imágenes
procesó cada una, sin preguntarle a la plataforma. Así se puede comprobar que
el reparto ocurre.

Cada réplica corre **un motor a la vez** (`MOTORES_SIMULTANEOS=1`, con un
semáforo). Flask atiende con un hilo por petición, así que las sondas responden
aunque haya un motor corriendo. Las peticiones que llegan mientras tanto
esperan su turno sin quitarle núcleos al motor que corre. De ese modo
`X-Hilos` es cierto: cada imagen se procesó con los `OMP_NUM_THREADS` hilos de
la réplica, y no con esos hilos repartidos entre ocho motores simultáneos.

## Cómo reparte el despachador

El despachador no sabe cuántos trabajadores hay ni dónde están. Siempre pide a
`URL_TRABAJADOR=http://trabajador:8000`:

- **Compose:** el DNS interno de Docker resuelve `trabajador` a las IP de todas
  las réplicas que levantó `--scale` y cambia el orden en cada consulta.
  `urllib` abre una conexión nueva por petición y toma la primera dirección,
  así que las peticiones se reparten entre réplicas.
- **Kubernetes:** `trabajador` es un Service ClusterIP. Para cada conexión nueva,
  kube-proxy escoge un pod entre los que pasan la readiness.

El despachador mantiene `CONCURRENCIA` peticiones en vuelo con un
`ThreadPoolExecutor` de la biblioteca estándar (8 por defecto). Con 8 en vuelo
y 4 réplicas, cada réplica tiene en promedio una petición corriendo y otra en
cola, así que el motor nunca espera a la red. Los errores de red y los 5xx se
reintentan hasta `INTENTOS` veces, para que una réplica que se reinicia no
tumbe el lote. Un 4xx no se reintenta.

Subir de 1 a 4 réplicas no cambia una línea del despachador. En una corrida
local con 4 réplicas, el reparto observado fue 24, 17, 12 y 11 imágenes. En la
prueba en un clúster local (kind) con 3 réplicas fue 22, 21 y 21.

Si `entrada/` está vacía, el despachador genera el lote con el generador del
motor (`generar <ruta> 1024 1024 <semilla>`). Son 64 imágenes de 1024x1024, con
una semilla distinta cada una para que no sean idénticas. Así el servicio corre
con una sola orden y sin preparar datos a mano.

## Por qué las imágenes viajan en crudo

Una imagen de 1024x1024 en color pesa 3 MB. En base64 dentro de un JSON
pesaría un tercio más (4 MB), y cada petición pagaría dos conversiones:
codificar en el despachador y decodificar en el trabajador, y otras dos para
la respuesta. En crudo, el trabajador escribe el cuerpo tal como llega al
archivo que lee el motor, y devuelve los bytes que escribió el motor sin
tocarlos. La cadena de filtros, que es lo único que no es la imagen, va en la
consulta (`?filtros=`). Los metadatos de la respuesta van en cabeceras.

## Por qué el almacenamiento lo monta solo el despachador

Los trabajadores no tocan disco compartido: reciben la imagen en la petición,
usan un directorio temporal propio y lo borran al responder. Por eso son
intercambiables y se replican sin coordinación. Cualquier réplica puede
atender cualquier imagen, una réplica nueva no necesita montar nada y una que
muere no deja archivos a medias. Si los trabajadores leyeran de un volumen
compartido, en Kubernetes haría falta un volumen ReadWriteMany (más caro y más
lento en GKE) y alguna forma de repartir qué archivo toma cada uno.

Con un solo montador, el PVC puede ser `ReadWriteOnce`. Toda la entrada y
salida de disco pasa por un único proceso, que es también el que mide el
tiempo de pared del lote.
