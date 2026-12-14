#!/usr/bin/env bash
# La infraestructura de Google Cloud, como órdenes versionadas en vez de clics
# en la consola. No lleva escrito ningún proyecto ni cuenta: todo llega por
# argumentos.
#
#   bash deploy/nube/infra.sh crear  <proyecto> <dueño/repositorio-del-fork>
#   bash deploy/nube/infra.sh estado <proyecto>
#   bash deploy/nube/infra.sh borrar <proyecto>
#
# "crear" deja el clúster, el registro de imágenes y la federación de
# identidades para que el flujo de Actions despliegue sin llaves, y al final
# imprime los valores que van en los secretos y variables del fork.
# "borrar" elimina el clúster y el registro, y muestra que ya no están.
set -euo pipefail

REGION="us-central1"
ZONA="us-central1-a"
CLUSTER="filtros"
REGISTRO="filtros"
CUENTA="despliegue-github"
POOL="github"
PROVEEDOR="github-actions"

uso() {
    sed -n '2,14p' "$0" | sed 's/^# \{0,1\}//'
    exit 2
}

[ $# -ge 2 ] || uso
orden="$1"
proyecto="$2"
gcloud config set project "$proyecto" >/dev/null

crear() {
    local repositorio="$1"
    local numero sa node_sa
    numero=$(gcloud projects describe "$proyecto" --format='value(projectNumber)')
    sa="$CUENTA@$proyecto.iam.gserviceaccount.com"

    echo "== APIs"
    gcloud services enable container.googleapis.com artifactregistry.googleapis.com \
        iamcredentials.googleapis.com sts.googleapis.com

    echo "== Artifact Registry"
    gcloud artifacts repositories describe "$REGISTRO" --location "$REGION" >/dev/null 2>&1 ||
        gcloud artifacts repositories create "$REGISTRO" --repository-format docker \
            --location "$REGION" --description "imagenes del servicio de filtros"

    echo "== Clúster"
    # Zonal y Standard: la tarifa de gestión del primer clúster zonal la cubre
    # el nivel gratuito, así que el gasto son los tres nodos. Tres nodos de 4
    # vCPU: una réplica del trabajador (2 CPU garantizadas) por nodo, con
    # espacio para el despachador y los pods del sistema.
    gcloud container clusters describe "$CLUSTER" --zone "$ZONA" >/dev/null 2>&1 ||
        gcloud container clusters create "$CLUSTER" --zone "$ZONA" \
            --num-nodes 3 --machine-type e2-standard-4 --disk-size 30 \
            --enable-private-nodes --enable-ip-alias --enable-dns-access --release-channel regular --workload-pool "$proyecto.svc.id.goog"

    echo "== Permiso de lectura del registro para los nodos"
    node_sa=$(gcloud container node-pools describe default-pool --cluster "$CLUSTER" \
        --zone "$ZONA" --format='value(config.serviceAccount)')
    if [ "$node_sa" = default ] || [ -z "$node_sa" ]; then
        node_sa="$numero-compute@developer.gserviceaccount.com"
    fi
    gcloud artifacts repositories add-iam-policy-binding "$REGISTRO" --location "$REGION" \
        --member "serviceAccount:$node_sa" --role roles/artifactregistry.reader >/dev/null

    echo "== Cuenta de servicio del despliegue"
    gcloud iam service-accounts describe "$sa" >/dev/null 2>&1 ||
        gcloud iam service-accounts create "$CUENTA" --display-name "despliegue desde GitHub Actions"
    # Lo mínimo: publicar en el registro y operar objetos dentro del clúster.
    gcloud artifacts repositories add-iam-policy-binding "$REGISTRO" --location "$REGION" \
        --member "serviceAccount:$sa" --role roles/artifactregistry.writer >/dev/null
    gcloud projects add-iam-policy-binding "$proyecto" \
        --member "serviceAccount:$sa" --role roles/container.developer --condition None >/dev/null

    echo "== Federación de identidades con GitHub"
    gcloud iam workload-identity-pools describe "$POOL" --location global >/dev/null 2>&1 ||
        gcloud iam workload-identity-pools create "$POOL" --location global \
            --display-name "GitHub Actions"
    # Solo los tokens que GitHub emite para este repositorio sirven.
    gcloud iam workload-identity-pools providers describe "$PROVEEDOR" \
        --location global --workload-identity-pool "$POOL" >/dev/null 2>&1 ||
        gcloud iam workload-identity-pools providers create-oidc "$PROVEEDOR" \
            --location global --workload-identity-pool "$POOL" \
            --issuer-uri "https://token.actions.githubusercontent.com" \
            --attribute-mapping "google.subject=assertion.sub,attribute.repository=assertion.repository" \
            --attribute-condition "assertion.repository == '$repositorio'"
    gcloud iam service-accounts add-iam-policy-binding "$sa" \
        --role roles/iam.workloadIdentityUser \
        --member "principalSet://iam.googleapis.com/projects/$numero/locations/global/workloadIdentityPools/$POOL/attribute.repository/$repositorio" \
        >/dev/null

    cat <<FIN

Listo. En el fork, Settings > Secrets and variables > Actions:

  secreto  WIF_PROVIDER = projects/$numero/locations/global/workloadIdentityPools/$POOL/providers/$PROVEEDOR
  secreto  GCP_SA       = $sa
  variable GCP_PROYECTO = $proyecto

Con la variable puesta, cada push a main despliega. Al terminar de medir:
  bash deploy/nube/infra.sh borrar $proyecto
FIN
}

estado() {
    gcloud container clusters list --format 'table(name,location,status,currentNodeCount)'
    gcloud artifacts repositories list --location "$REGION" --format 'table(name,format)'
}

borrar() {
    gcloud container clusters delete "$CLUSTER" --zone "$ZONA" --quiet || true
    gcloud artifacts repositories delete "$REGISTRO" --location "$REGION" --quiet || true
    echo "== Lo que queda (evidencia del apagado):"
    estado
}

case "$orden" in
    crear) [ $# -eq 3 ] || uso; crear "$3" ;;
    estado) estado ;;
    borrar) borrar ;;
    *) uso ;;
esac
