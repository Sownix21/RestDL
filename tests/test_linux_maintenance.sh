#!/usr/bin/env bash
# Exercise backup with a throwaway filesystem. Never contact systemd or use sudo.
set -Eeuo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."
source deploy/dloader-cli
fixture="$(mktemp -d)"
trap 'rm -rf -- "$fixture"' EXIT
SERVICE=dloader-test.service
DATA_DIR="$fixture/data"
ENV_FILE="$fixture/config.env"
BACKUP_ROOT="$fixture/backups"
mkdir -p "$DATA_DIR/bot_sessions"
printf 'fake database\n' > "$DATA_DIR/custom.db"
printf 'fake wal\n' > "$DATA_DIR/custom.db-wal"
printf 'DATABASE_URL=sqlite:///%s/custom.db\n' "$DATA_DIR" > "$ENV_FILE"
printf '# preserved\nLOG_LEVEL=DEBUG\n' >> "$ENV_FILE"
set_env ADMIN_USER_ID 101 SESSION_STRING synthetic
set_env ADMIN_USER_ID 102 SESSION_STRING 'updated=synthetic'
[[ "$(get_env ADMIN_USER_ID)" == 102 && "$(get_env SESSION_STRING)" == 'updated=synthetic' ]]
[[ "$(grep -c '^ADMIN_USER_ID=' "$ENV_FILE")" == 1 && "$(get_env LOG_LEVEL)" == DEBUG ]]
grep -qx '# preserved' "$ENV_FILE"
cp -- "$ENV_FILE" "$fixture/before"
if set_env ADMIN_USER_ID 103 SESSION_STRING $'bad\nLOG_LEVEL=other'; then exit 1; fi
cmp "$ENV_FILE" "$fixture/before"
if (mv() { return 1; }; set_env ADMIN_USER_ID 103 SESSION_STRING different); then exit 1; fi
cmp "$ENV_FILE" "$fixture/before"
systemctl() {
  echo "$1" >> "$fixture/service-calls"
  case "$1" in is-active) [[ "$active" == yes ]] ;; start|stop) return 0 ;; *) return 1 ;; esac
}
install() {
  # Fixture files belong to the test runner, not the real service user.
  local -a args=()
  while (( $# )); do
    case "$1" in -g|-o) shift 2 ;; *) args+=("$1"); shift ;; esac
  done
  if [[ "$(uname -s)" == MINGW* || "$(uname -s)" == MSYS* ]]; then
    if [[ "${args[0]}" == -d ]]; then mkdir -p -- "${args[-1]}"; else cp -- "${args[-2]}" "${args[-1]}"; fi
  else
    command install "${args[@]}"
  fi
}
runuser() {
  [[ "$1" == -u && "$2" == dloader && "$3" == -- ]]
  shift 3
  if [[ "${simulate_failure:-no}" == yes ]]; then return 23; fi
  "$@"
}
for active in yes no; do
  : > "$fixture/service-calls"
  backup
  if [[ "$active" == yes ]]; then
    [[ "$(cat "$fixture/service-calls")" == $'is-active\nstop\nstart' ]]
  else
    [[ "$(cat "$fixture/service-calls")" == is-active ]]
  fi
done
for set_dir in "$BACKUP_ROOT"/backup-*; do
  [[ -f "$set_dir/COMPLETE" ]]
  cmp "$ENV_FILE" "$set_dir/config.env"
  [[ "$(tar -xOzf "$set_dir/database.tar.gz" custom.db-wal)" == 'fake wal' ]]
done
active=yes
simulate_failure=yes
: > "$fixture/service-calls"
# errexit must remain enabled inside the tested function.
set +e
backup
result=$?
set -e
[[ "$result" -ne 0 && "$(tail -1 "$fixture/service-calls")" == start ]]
[[ "$(find "$BACKUP_ROOT" -name COMPLETE | wc -l)" -eq 2 ]]
echo "Backup service-state, archive, and failure checks passed."
