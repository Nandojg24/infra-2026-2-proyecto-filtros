#!/usr/bin/env bash
# Copia los manifiestos a una carpeta con las imágenes ya puestas. Los
# manifiestos versionados no llevan el registro ni el proyecto: esos datos
# llegan del flujo de Actions (o de quien pruebe en local) al desplegar.
#
#   bash deploy/nube/renderizar.sh <imagen-trabajador> <imagen-despachador> <salida>
set -euo pipefail

if [ $# -ne 3 ]; then
    echo "uso: renderizar.sh <imagen-trabajador> <imagen-despachador> <carpeta-salida>" >&2
    exit 2
fi
for imagen in "$1" "$2"; do
    case "$imagen" in
        *:latest|*:) echo "renderizar: $imagen no tiene etiqueta inmutable" >&2; exit 2 ;;
        *:*) ;;
        *) echo "renderizar: $imagen no tiene etiqueta" >&2; exit 2 ;;
    esac
done

origen="$(dirname "$0")"
mkdir -p "$3"
for manifiesto in "$origen"/*.yaml; do
    sed -e "s|IMAGEN_TRABAJADOR|$1|g" -e "s|IMAGEN_DESPACHADOR|$2|g" \
        "$manifiesto" > "$3/$(basename "$manifiesto")"
done
echo "manifiestos en $3"
