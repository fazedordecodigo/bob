#!/usr/bin/env bash
# Repete o exit code gravado por run_check.sh. Sem o arquivo, é erro de config.
# O caminho é fixo e só os exit codes do bob (0 a 4) passam: qualquer outro
# conteúdo vira 4, para que `256` ou lixo não virem um check verde.
set -u

exit_file=".bob/exit-code"
if [[ ! -f "$exit_file" ]]; then
  echo "exit code do bob ausente" >&2
  exit 4
fi

code=$(tr -d '[:space:]' <"$exit_file")
if [[ ! "$code" =~ ^[0-4]$ ]]; then
  echo "exit code do bob inválido" >&2
  exit 4
fi
exit "$code"
