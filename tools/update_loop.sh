#!/usr/bin/env bash
# Ровно один проход с кодом исходного коммита. Следующий запуск задаёт расписание.
# Не передаём содержимое ответов, диагностические URL и идентификаторы в журнал.
set -euo pipefail
if [[ -z "${RIOT_API_KEY:-}" ]]; then
  echo "::notice::Нет ключа для загрузки игр. Обновление пропущено."
  exit 0
fi
out=$(mktemp)
trap 'rm -f "$out"' EXIT
GITHUB_OUTPUT="$out" python fetch.py >/dev/null 2>&1 || { echo "::error::Не удалось загрузить матчи"; exit 1; }
GITHUB_OUTPUT="$out" python arena.py >/dev/null 2>&1 || echo "::warning::Не удалось обновить Арену"
unset RIOT_API_KEY
ready=$(sed -n 's/^new=\([0-9][0-9]*\)$/\1/p' "$out")
arena=$(sed -n 's/^arena=\([0-9][0-9]*\)$/\1/p' "$out")
[[ "$ready" =~ ^[0-9]+$ && "$arena" =~ ^[0-9]*$ ]]
echo "Готово матчей $ready, Арена ${arena:-0}"
if (( ready + ${arena:-0} > 0 )); then
  echo "mode=full" >> "$GITHUB_OUTPUT"
elif ! git diff --quiet -- seen.json pending_matches.json; then
  echo "mode=queue" >> "$GITHUB_OUTPUT"
fi
