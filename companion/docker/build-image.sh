#!/usr/bin/env sh
# Builds the wger server image from this checkout (upstream wger + our rebased branch) for the host's own
# architecture: run it on the machine that will run the image (the Oracle VM is arm64, the PC amd64).
#   companion/docker/build-image.sh [tag]      default tag: wger-companion-server:<short commit>, also tagged :current
#                                              (what the test instance runs when WGER_IMAGE is unset)
# Upstream's production Dockerfile is used as is except for its Sass step: the global `sass` it installs now
# fails on wger's SCSS, so a pinned 1.77.8 compiles the same file. The Dockerfile is derived on the fly rather
# than edited, so upstream merges never conflict. Needs BuildKit (on Ubuntu's docker.io: apt install docker-buildx).
set -eu
cd "$(dirname "$0")/../.."
commit=$(git rev-parse --short HEAD 2>/dev/null || cat .build-commit)
tag=${1:-wger-companion-server:$commit}
derived=$(mktemp)
trap 'rm -f "$derived"' EXIT
sed 's#npm run build:css:sass#npx -y sass@1.77.8 wger/core/static/scss/main.scss wger/core/static/bootstrap-compiled.css#' \
  extras/docker/production/Dockerfile > "$derived"
grep -q 'sass@1.77.8' "$derived" || { echo "the Sass step in upstream's Dockerfile changed; update this script" >&2; exit 1; }
DOCKER_BUILDKIT=1 docker build -f "$derived" --build-arg DOCKER_DIR=./extras/docker/production --build-arg BUILD_COMMIT="$commit" -t "$tag" -t wger-companion-server:current .
echo "$tag"
