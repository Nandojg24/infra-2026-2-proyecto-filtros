# Informe

Servicio paralelo de procesamiento de imágenes y despliegue en Kubernetes.

- [01 · Arquitectura del servicio](./01-arquitectura.md): componentes, diagrama, contrato HTTP, reparto del lote, imágenes en crudo, almacenamiento.
- [02 · El motor: filtros, paralelización y mediciones](./02-motor.md): implementación de los filtros, OpenMP, histograma compartido contra privado, Amdahl, tablas de $T(p)$, $S(p)$ y $E(p)$, gráfica de speedup, `perf`, optimización de localidad, corrección.
- [03 · Despliegue](./03-despliegue.md): Dockerfile, Compose, manifiestos de GKE, flujo de Actions y autenticación, SonarQube, throughput, gasto y apagado.
- [04 · Conclusiones](./04-conclusiones.md): lectura de las cifras, lo que no funcionó, límites y trabajo futuro.

## Criterio de la rúbrica y archivo donde se atiende

| Criterio | Archivo | Sección |
|---|---|---|
| Corrección de los filtros nuevos | [02-motor.md](./02-motor.md) | Cómo quedó cada filtro · Corrección |
| Paralelización con OpenMP | [02-motor.md](./02-motor.md) | Estrategia de paralelización · El histograma · Fracción secuencial |
| Instrumentación y análisis | [02-motor.md](./02-motor.md) | Máquina · Metodología · Tablas · Gráfica · `perf stat` · Optimización de localidad |
| Separación de componentes y despliegue local | [01-arquitectura.md](./01-arquitectura.md), [03-despliegue.md](./03-despliegue.md) | Componentes y contrato HTTP · Contenedores · Compose · Throughput |
| Despliegue en la nube con Kubernetes | [03-despliegue.md](./03-despliegue.md) | Despliegue en GKE · Throughput · Gasto y apagado |
| Automatización y calidad de código | [03-despliegue.md](./03-despliegue.md) | Flujo de GitHub Actions · Autenticación · SonarQube |
| Informe y conclusiones | [04-conclusiones.md](./04-conclusiones.md) | Todo el archivo |
