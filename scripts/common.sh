# Shared by the scripts in the project folder. Not run on its own.
set -euo pipefail
cd "$(dirname "$0")"

# Use sudo for Docker only if this user can't reach Docker directly.
if docker info >/dev/null 2>&1; then DOCKER=(docker); else DOCKER=(sudo docker); fi

compose() {
  local files=(-f compose.yaml)
  if [ -f .env ] && grep -Eq '^HTTP_PORT=[0-9]+' .env; then files+=(-f compose.http.yaml); fi
  "${DOCKER[@]}" compose "${files[@]}" "$@"
}

# Run the admin command-line tool in a throwaway web container.
cli() {
  local tty=(); [ -t 0 ] && [ -t 1 ] && tty=(-it)
  compose run --rm --no-deps "${tty[@]}" web python -m app.cli "$@"
}

need_env() {
  if [ ! -f .env ]; then echo "No .env yet. Run first: bash setup.sh"; exit 1; fi
}
