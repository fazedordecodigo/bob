# Changelog

## Unreleased

YAML merge sequences keep the first mapping's value when several mappings specify the same key. For example, `crap.max_per_function` no longer takes its limit from a later mapping after the PyYAML update.

Sequências de mesclagem YAML mantêm o valor do primeiro mapeamento quando vários mapeamentos especificam a mesma chave. Por exemplo, `crap.max_per_function` não usa mais o limite de um mapeamento posterior após a atualização do PyYAML.

With the updated Python dependencies, the mutation gate still reports TypeScript mutants as uncovered when no test reaches any of the changed functions. Stryker no longer treats that empty coverage as if coverage analysis were off.

Com as dependências Python atualizadas, o gate de mutação continua indicando mutantes TypeScript sem cobertura quando nenhum teste executa as funções alteradas. O Stryker não trata mais essa cobertura vazia como se a análise estivesse desligada.

When mypy, pyright, or tsc cannot start for a reason other than a missing file, the typing gate now shows the operating system error, as in `mypy crashed: Permission denied`. The `unmeasured` checker row in `report.json` carries it in the optional `detail` field.

Quando o mypy, o pyright ou o tsc não iniciam por um motivo que não seja arquivo ausente, o gate de tipagem agora mostra o erro do sistema operacional, como em `mypy quebrou: Permission denied`. A linha `unmeasured` do checker no `report.json` traz esse erro no campo opcional `detail`.

When the action finds no `bob-mutation-cache` to restore, `restore_cache.py` prints one line with the reason, as in `cache de mutação: miss (nenhum artefato elegível entre 5; expirado: 1, fork: 1, branch: 3)` or `cache de mutação: miss (artefato 42 sem mutation-cache.json/stryker-incremental.json)`. The exit stays `0`, and the line has no token or URL.

Quando a action não encontra `bob-mutation-cache` para restaurar, o `restore_cache.py` imprime uma linha com o motivo, como `cache de mutação: miss (nenhum artefato elegível entre 5; expirado: 1, fork: 1, branch: 3)` ou `cache de mutação: miss (artefato 42 sem mutation-cache.json/stryker-incremental.json)`. O exit continua `0`, e a linha não traz token nem URL.

When `mutmut show` fails for a surviving or timed-out mutant, the mutate gate reason now says how many shows failed and names the first mutant; that mutant's file, line and operator are unavailable. A measured Python file that is not UTF-8 is named in the error.

Quando o `mutmut show` falha para um mutante sobrevivente ou com timeout, o motivo do gate mutate agora diz quantos shows falharam e cita o primeiro mutante; o arquivo, a linha e o operador desse mutante ficam indisponíveis. Um arquivo Python medido que não é UTF-8 é citado no erro.

When Semgrep or Bandit exits with an unexpected code, the `security` gate reason now carries the
scanner's first JSON error, or the last stderr line, after the code (`semgrep: exit 7: Invalid YAML
file .semgrep/rules.yml: ...`). The scan root is stripped and the text is capped at 400 characters.

Quando o Semgrep ou o Bandit saem com um código inesperado, o motivo do gate `security` agora traz,
depois do código, o primeiro erro do JSON do scanner ou a última linha do stderr
(`semgrep: exit 7: Invalid YAML file .semgrep/rules.yml: ...`). A raiz do scan sai do texto, que
fica limitado a 400 caracteres.

The `supply` and `dead_code` gates now read knip through one parser, one command and one version source.
Both run `knip --reporter json --no-progress`, report the version from knip's installed `package.json`,
and reject the same malformed documents: a non-positive or non-integer `line`, a nested list outside
`duplicates` and `cycles`, a hit without a string `name`, or a non-string `namespace`.

Os gates `supply` e `dead_code` agora leem o knip por um único parser, um único comando e uma única fonte de versão.
Os dois rodam `knip --reporter json --no-progress`, informam a versão pelo `package.json` instalado do knip
e rejeitam os mesmos documentos malformados: `line` não inteiro ou menor que 1, lista aninhada fora de
`duplicates` e `cycles`, item sem `name` em texto ou `namespace` que não é texto.

`bob setup --lang en` now reports skills manifest errors in English. `python -m bob_quality.install_skills` accepts `--lang en|pt-BR` (default `pt-BR`, the current output) for its errors, warnings and summary.

`bob setup --lang en` agora mostra em inglês os erros do manifesto de skills. `python -m bob_quality.install_skills` aceita `--lang en|pt-BR` (padrão `pt-BR`, a saída atual) nos erros, avisos e no resumo.

The `supply` gate no longer passes in silence when `git show <base>:<manifest>` fails for a reason other than a missing file.
The manifest is still left out, and the gate warns with the manifest, the command and the git error; the exit does not change.

O gate `supply` não passa mais em silêncio quando `git show <base>:<manifesto>` falha por um motivo que não é arquivo ausente.
O manifesto continua fora da análise, e o gate avisa com o manifesto, o comando e o erro do git; o exit não muda.

A broken baseline (exit `2`) now names the tool and its exit code in the gate reason, followed by a one-line
tail of the test output, for example `baseline tests failed before measuring (pytest exit 1): FAILED tests/test_a.py::test_a ... 1 failed`.
This applies to the `crap`, `coverage` and `mutate` gates, for pytest, vitest and Stryker.

Uma baseline quebrada (exit `2`) agora cita a ferramenta e o exit code no motivo do gate, seguidos de um resumo
de uma linha do fim da saída dos testes, por exemplo `testes da baseline falharam antes de medir (pytest saiu com 1): FAILED tests/test_a.py::test_a ... 1 failed`.
Vale para os gates `crap`, `coverage` e `mutate`, com pytest, vitest e Stryker.

The GitHub Action restores the `bob-mutation-cache` artifact only from `push` runs on the pull request's base branch, never from a `pull_request` run, and refuses a cache file above 32 MiB. `propagate_exit.sh` reads the fixed path `.bob/exit-code` and exits `4` for anything other than `0` to `4`, so `256` no longer turns into a green check. The suite that `bob` runs for coverage and mutation no longer sees `GITHUB_ENV`, `GITHUB_PATH`, `GITHUB_OUTPUT`, `GITHUB_STATE`, or `GITHUB_STEP_SUMMARY`, and runs in its own process group, which `bob` kills when the suite ends.

A GitHub Action só restaura o artefato `bob-mutation-cache` de execuções de `push` na branch base do pull request, nunca de uma execução de `pull_request`, e recusa um arquivo de cache acima de 32 MiB. O `propagate_exit.sh` lê o caminho fixo `.bob/exit-code` e sai com `4` para qualquer valor fora de `0` a `4`, então `256` não vira mais um check verde. A suíte que o `bob` roda para cobertura e mutação não vê mais `GITHUB_ENV`, `GITHUB_PATH`, `GITHUB_OUTPUT`, `GITHUB_STATE` nem `GITHUB_STEP_SUMMARY`, e roda num grupo de processos próprio, que o `bob` mata quando a suíte termina.

Python mutation skips annotation-only edits and typing-only `TYPE_CHECKING` imports. Runtime changes, including body deletions and annotations on decorated signatures, stay in scope. Use `mutation.runtime_annotation_globs` in `bob.yaml` for other modules that read annotations at runtime. An annotation-only edit still remutates a function with an unwaived cached survivor, even with `--since-last-run`.

A mutação Python ignora edições só de anotação e imports de `TYPE_CHECKING` usados só para tipagem. Mudanças de comportamento, incluindo remoções no corpo e anotações de assinatura em funções decoradas, continuam no escopo. Use `mutation.runtime_annotation_globs` no `bob.yaml` para outros módulos que leem anotações em execução. Uma edição só de anotação ainda remuta funções com sobrevivente sem waiver no cache, mesmo com `--since-last-run`.

`bob mutate --max-workers N` now passes `--concurrency N` to Stryker for TypeScript mutation runs.
Without the flag, Stryker keeps its default concurrency.

`bob mutate --max-workers N` agora passa `--concurrency N` para o Stryker na mutação de TypeScript.
Sem a flag, o Stryker mantém a concorrência padrão.

`bob waive` accepts the prefixed IDs for every gate that supports waivers, without hand-editing
`.bob/waivers.yaml`. Mutation targets still have to match a survivor from the last mutation run.

`bob waive` aceita os IDs com prefixo de todos os gates que oferecem waivers, sem precisar editar
`.bob/waivers.yaml` à mão. Alvos de mutação ainda precisam casar com um sobrevivente da última execução.

`bob doctor` checks the Semgrep version through the security gate's pinned `uvx` command.
`bob setup` and `bob doctor --install` still work without uv and check only the setup tools.
The setup summary labels that check `setup tools` instead of `bob doctor`; scripts should use the exit code.

O `bob doctor` verifica a versão do Semgrep pelo comando `uvx` fixado no gate de segurança.
`bob setup` e `bob doctor --install` continuam funcionando sem uv e verificam apenas as ferramentas do setup.
O resumo identifica essa checagem como `ferramentas do setup`, não `bob doctor`; scripts devem usar o código de saída.

`bob mutate --since-last-run` limits the Python run to functions whose text changed since the last
recorded run: a cached function with the same hash, mutmut version and suite fingerprint is reused,
survivors included while no Python file outside the suite changed, instead of being remutated. Before, the flag only reached the reproduce line.
A reused mutant keeps pointing at its function's current lines after code above it moves.

`bob mutate --since-last-run` limita a corrida Python às funções cujo texto mudou desde a última
execução registrada: uma função em cache com o mesmo hash, a mesma versão do mutmut e a mesma
impressão da suíte é reusada, sobreviventes inclusive enquanto nenhum arquivo Python fora da suíte
mudar, em vez de ser remutada. Antes, a flag só chegava à linha de reprodução.
Um mutante reusado continua apontando para as linhas atuais da função depois que o código acima dela se move.

## v0.1.0

Promoted to a [stable release](https://github.com/fazedordecodigo/bob/releases/tag/v0.1.0) on 2026-11-26. The release includes the installer, wheel, and checksums. See the [release verification record](docs/release-checks/v0.1.0.md) for the promotion and asset checks.

Promovida a [release estável](https://github.com/fazedordecodigo/bob/releases/tag/v0.1.0) em 2026-11-26. A release inclui o instalador, o wheel e os checksums. Consulte o [registro de verificação da release](docs/release-checks/v0.1.0.md) para ver a promoção e as verificações dos assets.

The `bob setup` help names everything the command installs (npm tools, gitleaks, skills, `bob.yaml`,
pre-push hook), and the `bob mutate` help names Stryker next to mutmut; the docs list `setup`,
`update` and `--version` in the CLI reference and stop saying the wheel lacks the skills.

A ajuda do `bob setup` nomeia tudo o que o comando instala (ferramentas npm, gitleaks, skills,
`bob.yaml`, hook pre-push), e a ajuda do `bob mutate` nomeia o Stryker ao lado do mutmut; os docs
listam `setup`, `update` e `--version` na referência da CLI e deixam de dizer que o wheel não leva
as skills.

The `release` workflow (`.github/workflows/release.yml`, run by hand on `main`) builds the three
release assets (`install.sh`, the wheel and `SHA256SUMS`), runs the verification command on Linux
x64, Linux arm64, macOS x64 and macOS arm64 with those assets, and publishes them as a pre-release
or a release; `docs/release-checks/` keeps the record of each release, and ADRs 0008 to 0029 are
now in `docs/adr/` (U9).

O workflow `release` (`.github/workflows/release.yml`, disparado à mão na `main`) gera os três
assets da release (`install.sh`, o wheel e `SHA256SUMS`), roda o Comando de Verificação em Linux
x64, Linux arm64, macOS x64 e macOS arm64 com esses assets e os publica como pré-release ou
release; o `docs/release-checks/` guarda o registro de cada release, e as ADRs 0008 a 0029 agora
estão em `docs/adr/` (U9).

The install docs (README, installation, agents and pre-push hook, in en and pt-BR) start from the
one-line install, with the AI agent prompt (`docs/install-prompt.en.md`,
`docs/install-prompt.pt-BR.md`) as the alternative and a section to update; the skills live only in
`.agents/skills`, and `tests/test_docs_pins.py` checks the docs and the prompt against the pins
(U8).

Os docs de instalação (README, instalação, agentes e hook de pre-push, em en e pt-BR) partem do
comando único, com o prompt para agente de IA (`docs/install-prompt.en.md`,
`docs/install-prompt.pt-BR.md`) como alternativa e uma seção de atualizar; as skills ficam só em
`.agents/skills`, e o `tests/test_docs_pins.py` confere os docs e o prompt contra os pins (U8).

`scripts/verify-install.sh` gains step 14: it installs with the one-line install (A), then with the
blocks of `docs/install-prompt.en.md` in a new `HOME` and project (B), and checks that both give the
same manifest and that a second run of the blocks changes nothing; the variables passed through to
the installs now come from one function, `pass_env` (U8).

O `scripts/verify-install.sh` ganha o passo 14: instala pelo comando único (A) e depois pelos
blocos do `docs/install-prompt.en.md` num `HOME` e num projeto novos (B), e confere que os dois dão
o mesmo manifesto e que uma 2ª execução dos blocos não muda nada; as variáveis repassadas às
instalações agora vêm de uma só função, `pass_env` (U8).

`bob update` updates bob and the project to the latest published release (it checks the sha256 of
`install.sh` against `SHA256SUMS` before running it, and only runs `bob setup` when just the project
is behind), and `bob --version` shows the bob version and the project skills version; `bob doctor`
gains a `project skills:` line and `scripts/verify-install.sh` gains steps 10 and 11 (U7).

O `bob update` atualiza o bob e o projeto para a última release publicada (confere o sha256 do
`install.sh` contra o `SHA256SUMS` antes de rodá-lo, e só roda o `bob setup` quando só o projeto
está atrasado), e o `bob --version` mostra a versão do bob e a das skills do projeto; o `bob
doctor` ganha a linha `skills do projeto:` e o `scripts/verify-install.sh` ganha os passos 10 e 11
(U7).

The one-line install now adds `~/.local/bin` to `PATH` in the shell profile (`.zshrc`, `.bashrc` or
`.profile`, by `$SHELL`) with one marked line, never twice, and warns with the line to paste when it
cannot write; `bob setup` shows a `shell profile:` line in the summary and
`scripts/verify-install.sh` gains step 13 (U6).

O comando único agora põe `~/.local/bin` no `PATH` pelo perfil do shell (`.zshrc`, `.bashrc` ou
`.profile`, conforme o `$SHELL`) com uma linha marcada, nunca duas vezes, e avisa com a linha para
colar quando não consegue gravar; o `bob setup` mostra a linha `perfil do shell:` no resumo e o
`scripts/verify-install.sh` ganha o passo 13 (U6).

`scripts/verify-install.sh` runs step 6 (a `git push` with `env -i HOME=$HOME PATH=/usr/bin:/bin`
runs the hook and `bob check`) and step 12 (`tests/test_hook.py` with the installed bob); step 7
checks that the hook is not rewritten and step 8 that a foreign hook is preserved (U5).

O `scripts/verify-install.sh` roda o passo 6 (um `git push` com `env -i HOME=$HOME
PATH=/usr/bin:/bin` roda o hook e o `bob check`) e o passo 12 (`tests/test_hook.py` com o bob
instalado); o passo 7 confere que o hook não é regravado e o passo 8, que um hook alheio fica
preservado (U5).

`bob setup` installs the pre-push hook (new `hook` step, after `bob.yaml`); an existing hook without
the bob marker, or a `core.hooksPath`, is preserved and listed with a warning that shows the line to
add (U5).

O `bob setup` instala o hook pre-push (passo novo `hook`, depois de `bob.yaml`); um hook existente
sem a marca do bob, ou um `core.hooksPath`, fica preservado e aparece com um aviso que mostra a
linha a acrescentar (U5).

New `bob_quality.hook_install.install_hook`: writes the managed pre-push hook (`# managed-by:
bob-quality`, absolute path to `BOB_HOME/bin/bob`) at `git rev-parse --git-path hooks`, rewrites it
only when it differs and never touches a hook without the marker or a repo with `core.hooksPath`
(U5).

Novo `bob_quality.hook_install.install_hook`: grava o hook pre-push gerenciado (`# managed-by:
bob-quality`, caminho absoluto de `BOB_HOME/bin/bob`) em `git rev-parse --git-path hooks`, só
regrava quando difere e nunca mexe num hook sem a marca nem num repo com `core.hooksPath` (U5).

`scripts/verify-install.sh` runs step 5 (three projects get `paths.include` `[src]`, `[app]` and
`["."]`, and `bob check --base HEAD --gates crap,dry,deps` does not exit 4); steps 7 and 8 check
that `bob.yaml` and `.bob/waivers.yaml` are preserved (U4).

O `scripts/verify-install.sh` roda o passo 5 (três projetos recebem `paths.include` `[src]`, `[app]`
e `["."]`, e `bob check --base HEAD --gates crap,dry,deps` não sai 4); os passos 7 e 8 conferem que
`bob.yaml` e `.bob/waivers.yaml` ficam preservados (U4).

`bob setup` creates `bob.yaml` when the project has none (new `bob.yaml` step, after `skills`),
lists an existing `bob.yaml` and `.bob/waivers.yaml` as preserved and warns when no code folder is
found (U4).

O `bob setup` cria o `bob.yaml` quando o projeto não tem um (passo novo `bob.yaml`, depois de
`skills`), lista um `bob.yaml` e um `.bob/waivers.yaml` existentes como preservados e avisa quando
não acha pasta de código (U4).

`bob check` no longer exits `4` when `paths.include` has no code to measure (no `.py`, `.ts`,
`.tsx`, `.js`, `.jsx`, `.mjs` or `.cjs` file outside `paths.exclude`): the `crap` and `coverage`
gates are skipped with the reason "no code to measure" and do not count as a tool failure (U4).

O `bob check` não sai mais `4` quando o `paths.include` não tem código a medir (nenhum arquivo
`.py`, `.ts`, `.tsx`, `.js`, `.jsx`, `.mjs` ou `.cjs` fora de `paths.exclude`): os gates `crap` e
`coverage` são pulados com o motivo "nenhum código a medir" e não contam como falha de ferramenta
(U4).

New `bob_quality.init_config.write_default_config`: creates `bob.yaml` with the README defaults and
a `paths.include` derived from the code folders git lists, validates it before the rename and never
changes an existing `bob.yaml` (U4).

Novo `bob_quality.init_config.write_default_config`: cria o `bob.yaml` com os padrões do README e um
`paths.include` derivado das pastas de código que o git lista, valida antes do rename e nunca altera
um `bob.yaml` existente (U4).

`bob check --gates secrets` finds the gitleaks that `bob setup` installs in
`BOB_HOME/bin` before looking in `PATH` (U3).

`bob check --gates secrets` acha o gitleaks que o `bob setup` instala em
`BOB_HOME/bin` antes de procurar no `PATH` (U3).

`scripts/verify-install.sh` no longer puts gitleaks on `PATH`: `bob setup` downloads it from the local mirror; new step 9a (tampered gitleaks tar.gz exits 4 and installs nothing) (U3).

`scripts/verify-install.sh` não põe mais o gitleaks no `PATH`: o `bob setup` baixa do espelho local; passo novo 9a (tar.gz do gitleaks adulterado sai 4 e não instala nada) (U3).

`bob setup` installs gitleaks 8.30.1 in `BOB_HOME/bin` (new `gitleaks` step); `bob doctor` looks in `BOB_HOME/bin` before `PATH` and `bob doctor --install` also installs gitleaks (U3).

`bob setup` instala o gitleaks 8.30.1 em `BOB_HOME/bin` (passo novo `gitleaks`); o `bob doctor` procura em `BOB_HOME/bin` antes do `PATH` e o `bob doctor --install` também instala o gitleaks (U3).

`bob_quality.gitleaks` downloads gitleaks 8.30.1 for Linux and macOS (x64, arm64), checks the sha256 against the table in the code (ADR 0014) and installs it in `BOB_HOME` (U3).

`bob_quality.gitleaks` baixa o gitleaks 8.30.1 para Linux e macOS (x64, arm64), confere o sha256 contra a tabela do código (ADR 0014) e instala em `BOB_HOME` (U3).

CI now runs scripts/verify-install.sh on every pull request and on main.

O CI agora roda scripts/verify-install.sh em todo pull request e na main.

New scripts/verify-install.sh: builds the wheel, serves a local mirror of a GitHub release and checks the one-line install end to end (steps 1, 2, 3, 4, 7, 8 and 9b of the verification command). VERIFY_REMOTE=1 uses GitHub instead.

Novo scripts/verify-install.sh: faz o wheel, serve um espelho local de uma release do GitHub e confere a instalação de um comando de ponta a ponta (passos 1, 2, 3, 4, 7, 8 e 9b do comando de verificação). VERIFY_REMOTE=1 usa o GitHub.

New scripts/install.sh: the one-line installer checks git, Python, Node and the tools without writing anything, verifies the wheel against SHA256SUMS, installs it in a per-version venv under BOB_HOME, links ~/.local/bin/bob and runs bob setup. No sudo.

Novo scripts/install.sh: o instalador de um comando confere git, Python, Node e as ferramentas sem escrever nada, confere o wheel contra o SHA256SUMS, instala num venv por versão em BOB_HOME, liga ~/.local/bin/bob e roda o bob setup. Sem sudo.

New bob setup: checks Python and Node, installs the npm tools when missing, writes the skills to .agents/skills, runs bob doctor and prints a summary; exits 0 only when everything passed.

Novo bob setup: confere Python e Node, instala as ferramentas npm quando faltam, grava as skills em .agents/skills, roda o bob doctor e imprime um resumo; sai 0 só quando tudo passou.

New install_project_skills: writes the bob skills only to .agents/skills with a .bob-version marker, keeps folders it does not own, removes retired ones and writes nothing when the copy is current.

Nova install_project_skills: grava as skills do bob só em .agents/skills com o marcador .bob-version, mantém as pastas que não são dele, apaga as aposentadas e não escreve nada quando a cópia já está atual.

The wheel now ships the skills, the plugin manifest and the LICENSE under bob_quality/plugin/, and python -m bob_quality.install_skills works from an installed wheel without a clone.

O wheel agora leva as skills, o manifesto do plugin e o LICENSE em bob_quality/plugin/, e python -m bob_quality.install_skills funciona a partir do wheel instalado, sem clone.

`bob doctor` reads the npm versions and the Node range from the `package.json` packaged with bob. A bump of `package.json` and `package-lock.json` is enough, with no code change. The doctor reads each npm tool from bob's own prefix only. A project's `node_modules` and `node_modules/.bin` do not change the result. If the packaged `package.json` cannot be read, the doctor prints one stderr line, as in `bob doctor: package.json: could not read <path> (<error>). Reinstall bob.`, and exits `4`.

O `bob doctor` lê as versões npm e a faixa do Node do `package.json` empacotado com o bob. Um bump de `package.json` e `package-lock.json` basta, sem mudar código. O doctor lê cada ferramenta npm só do prefixo do próprio bob. O `node_modules` e o `node_modules/.bin` do projeto não mudam o resultado. Se o `package.json` empacotado não puder ser lido, o doctor imprime uma linha no stderr, como em `bob doctor: package.json: não consegui ler <caminho> (<erro>). Reinstale o bob.`, e sai com `4`.

`homepage` and `repository` in the Cursor manifest must be an `http` or `https` URI with a host and no credentials. Leading or trailing whitespace, a blank or whitespace host (`http:// /x`, `https://%20/`), and an out-of-range port such as `99999` fail with code `uri` and do not crash the validator. The publish workflow checks out with `persist-credentials: false`.

`homepage` e `repository` no manifesto do Cursor têm de ser um URI `http` ou `https` com host e sem credencial. Espaço no começo ou no fim, host em branco ou só com espaço (`http:// /x`, `https://%20/`) e porta fora da faixa, como `99999`, falham com o código `uri` e não derrubam o validador. O workflow de publicação faz o checkout com `persist-credentials: false`.

The Cursor plugin manifest sets `logo` to `assets/logo.svg`. `scripts/validate_cursor_plugin.py` checks `.cursor-plugin/plugin.json` against the vendored Cursor schema and the submission checklist, including the tag when one is passed. `.github/workflows/publish-plugins.yml` runs that script on a `v*` tag, a published release, and `workflow_dispatch`. The job does not upload the plugin. There is no new dependency and no secret.

O manifesto do plugin Cursor aponta `logo` para `assets/logo.svg`. `scripts/validate_cursor_plugin.py` confere `.cursor-plugin/plugin.json` contra o schema vendored do Cursor e o checklist de submissão, incluindo a tag quando ela é passada. `.github/workflows/publish-plugins.yml` roda esse script numa tag `v*`, num release publicado e num `workflow_dispatch`. O job não envia o plugin. Não há dependência nova nem segredo.

A Stryker report that is not UTF-8 exits `4` with the mutate gate `not_run`, and the run writes the report instead of a traceback. The `bob-mutation-cache` artifact uploads and restores `.bob/stryker-incremental.json` next to `.bob/mutation-cache.json`.

Um relatório do Stryker que não é UTF-8 sai com `4`, com o gate mutate em `not_run`, e a execução grava o relatório em vez de um traceback. O artefato `bob-mutation-cache` sobe e restaura `.bob/stryker-incremental.json` junto de `.bob/mutation-cache.json`.

`extract_cache` prints `restored mutmut`, `restored incremental`, or `restored both` after it writes those files from the `bob-mutation-cache` zip. It prints nothing when the zip has neither file.

O `extract_cache` imprime `restored mutmut`, `restored incremental` ou `restored both` depois de gravar esses arquivos do zip `bob-mutation-cache`. Não imprime nada quando o zip não traz nenhum dos dois.

The DRY gate can fail. `duplication.new_clones` is `warn`, the default, or `fail`. Without the new keys, a new clone stays a warning and the exit stays `0`. In fail mode, the gate fails with exit `1` when the new clones that pass `duplication.min_similarity` and `duplication.min_lines` exceed `duplication.max_new_clones` (default `0`). The reason names the key and the ceiling, as in `1 new clone exceeds duplication.max_new_clones 0`. The two filters apply in warn mode too, and a clone they drop stays out of the report. `bob dry` and `bob check` accept `--dry-fail` and `--max-new-clones N`, which override the file for that run. A negative `--max-new-clones`, or an invalid value in the new keys, exits `4` and writes no report. The pre-push hook is unchanged.

O gate DRY pode falhar. `duplication.new_clones` é `warn`, o padrão, ou `fail`. Sem as chaves novas, um clone novo continua em aviso e o exit continua `0`. No modo fail, o gate falha com exit `1` quando os clones novos que passam em `duplication.min_similarity` e `duplication.min_lines` passam de `duplication.max_new_clones` (padrão `0`). O motivo cita a chave e o teto, como em `1 new clone exceeds duplication.max_new_clones 0`. Os dois filtros valem também no modo warn, e um clone que eles descartam fica fora do relatório. `bob dry` e `bob check` aceitam `--dry-fail` e `--max-new-clones N`, que vencem o arquivo nessa execução. Um `--max-new-clones` negativo, ou um valor inválido nas chaves novas, sai com `4` e não grava relatório. O hook pre-push não muda.

A `paths.include` entry that is not on disk exits `4`. English stderr names the config file and each missing entry, as in `bob.yaml: paths.include does not exist: missing-root`. Nothing is written. `check`, `crap`, `dry`, `deps`, `mutate`, `doctor`, and `waive` share that line, including when `--lang` is `pt-BR`. An omitted or empty `paths.include` still means `src` and is not checked.

Uma entrada de `paths.include` que não está no disco sai com `4`. O stderr em inglês cita o arquivo de configuração e cada entrada ausente, como em `bob.yaml: paths.include does not exist: missing-root`. Nada é gravado. `check`, `crap`, `dry`, `deps`, `mutate`, `doctor` e `waive` usam a mesma linha, inclusive com `--lang pt-BR`. Um `paths.include` omitido ou vazio continua sendo `src` e não é verificado.

Language detection does not follow symlinks. A symlink to a file or a directory does not select a language, and a symlink that points back at a parent does not loop. `paths.exclude` matches a path prefix or a path component. It is not a glob. An entry `*.py` does not exclude `src/app.py`.

A detecção de linguagem não segue symlink. Um link para arquivo ou diretório não escolhe linguagem, e um link que aponta de volta para um pai não entra em ciclo. `paths.exclude` casa por prefixo de caminho ou por componente. Não é glob. A entrada `*.py` não deixa `src/app.py` de fora.

Omitting `languages`, or setting it to null, detects the list from files under `paths.include` and outside `paths.exclude`. `.py` selects `python`. `.ts`, `.tsx`, `.js`, `.jsx`, `.mjs`, and `.cjs` select `typescript`, in that order. If none of those files exist, the result stays `[python]`. An explicit list is kept as written. A missing `bob.yaml`, with no `--config`, uses the same detection. A `--config` path that is not a file still exits `4` and writes nothing.

`languages` omitido ou nulo é autodetectado pelos arquivos em `paths.include`, fora de `paths.exclude`. `.py` escolhe `python`. `.ts`, `.tsx`, `.js`, `.jsx`, `.mjs` e `.cjs` escolhem `typescript`, nessa ordem. Sem nenhum desses arquivos, o resultado continua `[python]`. Uma lista explícita permanece como foi escrita. Um `bob.yaml` ausente, sem `--config`, usa a mesma detecção. Um `--config` que não é arquivo continua saindo com `4` e não grava nada.

A missing `--config` file exits `4` on `check`, `crap`, `dry`, `deps`, and `mutate`. English stderr names the path, as in `config file not found: <path>`, and the run writes no report. A missing `bob.yaml`, with no `--config`, still uses the defaults.

Um `--config` inexistente sai com `4` em `check`, `crap`, `dry`, `deps` e `mutate`. O stderr em inglês cita o caminho, como em `config file not found: <caminho>`, e a execução não grava relatório. Um `bob.yaml` ausente, sem `--config`, continua nos padrões.

`bob check --gates security` fails with exit `1` when a changed line carries a Bandit or Semgrep finding whose severity is in `security.fail_severities`. The default list is `HIGH`, `CRITICAL`, and `ERROR`. A finding on the diff outside that list is `warn` and exit `0`. A finding off the diff does not change the exit. The gate stays out of the default `bob check`, the pre-push hook, and the GitHub Action. `bandit==1.9.4` stays a project dependency and `bob doctor` lists it. Semgrep 1.180.0 is not installed in that environment. The gate runs `uvx --from semgrep==1.180.0 semgrep scan`. A missing `uvx` leaves that language unmeasured with the reason `semgrep runner missing: uvx`. The dev extra keeps `jsonschema==4.26.0` and, on Python older than 3.11, `tomli==2.5.0`.

`bob check --gates security` sai com `1` quando uma linha alterada tem um achado do Bandit ou do Semgrep cuja severidade está em `security.fail_severities`. O padrão é `HIGH`, `CRITICAL` e `ERROR`. Achado no diff fora dessa lista fica em `warn` e o exit é `0`. Achado fora do diff não muda o exit. O gate continua fora do `bob check` sem `--gates`, do hook pre-push e da GitHub Action. `bandit==1.9.4` continua dependência do projeto e o `bob doctor` lista o Bandit. O Semgrep 1.180.0 não entra nesse ambiente. O gate roda `uvx --from semgrep==1.180.0 semgrep scan`. Sem `uvx`, essa linguagem fica sem medição, com o motivo `semgrep runner missing: uvx`. O extra `dev` mantém `jsonschema==4.26.0` e, no Python anterior ao 3.11, `tomli==2.5.0`.

`bob check --gates secrets` scans `paths.include` with gitleaks 8.30.1. A secret on a new diff line fails with exit `1`. The report lists the file, the line, and the rule id. It does not print the secret. Waive a finding in `.bob/waivers.yaml` with the id `secret:<rule>:<file>:<line>`. `secrets` in `bob.yaml` is an empty mapping and does not turn the gate on. The gate stays out of the default list, the pre-push hook, and the Action default. `bob doctor` pins gitleaks 8.30.1. A `.gitleaksignore` file under an include root exits `4` before the scan.

`bob check --gates secrets` varre `paths.include` com o gitleaks 8.30.1. Um segredo numa linha nova do diff falha com exit `1`. O relatório lista o arquivo, a linha e o id da regra. Ele não imprime o segredo. O waiver em `.bob/waivers.yaml` usa o id `secret:<regra>:<arquivo>:<linha>`. `secrets` no `bob.yaml` é um mapeamento vazio e não liga o gate. O gate fica fora da lista padrão, do hook pre-push e do padrão da Action. O `bob doctor` pina o gitleaks 8.30.1. Um `.gitleaksignore` numa raiz de include sai com `4` antes da varredura.

A mutation waiver id is `file::function`, for every survivor of that function, or `file::function::<description>`, for one survivor ([#25](https://github.com/fazedordecodigo/bob/issues/25), [ADR 0006](docs/adr/0006-chave-estavel-do-waiver.md)). The description is the mutant's operator with the outer spaces stripped: the `mutmut show` diff for Python, and `{mutatorName}@{line}:{column}-{line}:{column}` plus ` -> {replacement}` when present for TypeScript. The exact form exists only when no other survivor of the function has the same description. The survivor table's first column is now Target, and `survivors[].target` in `report.json` holds the same value or `null`. The mutmut id, the Stryker id, the bare function name, and `file:function` no longer match. `bob waive` accepts only a target of a survivor in `.bob/mutation-cache.json` or `.bob/stryker-mutants.json`, and exits `4` with nothing written for any other target. The Stryker gate writes `.bob/stryker-mutants.json`. In TypeScript, a line inserted above a waived mutant changes its description, so that waiver stops matching and the gate exits `3`. Sixteen rows in bob's own `.bob/waivers.yaml` were migrated to the exact form. The `failure_text__mutmut_8` row was removed because that mutant is killed.

O id de um waiver de mutação é `arquivo::função`, para todo sobrevivente da função, ou `arquivo::função::<descrição>`, para um sobrevivente ([#25](https://github.com/fazedordecodigo/bob/issues/25), [ADR 0006](docs/adr/0006-chave-estavel-do-waiver.md)). A descrição é o operador do mutante sem espaço nas pontas: o diff do `mutmut show` no Python, e `{mutatorName}@{linha}:{coluna}-{linha}:{coluna}` mais ` -> {replacement}` quando houver, no TypeScript. A forma exata só existe quando nenhum outro sobrevivente da função tem a mesma descrição. A primeira coluna da tabela de sobreviventes passa a ser Alvo, e `survivors[].target` no `report.json` traz o mesmo valor ou `null`. O id do mutmut, o id do Stryker, o nome nu da função e `arquivo:função` não casam mais. `bob waive` só aceita o alvo de um sobrevivente de `.bob/mutation-cache.json` ou `.bob/stryker-mutants.json`, e sai com `4` sem gravar nada com outro alvo. O gate do Stryker grava `.bob/stryker-mutants.json`. No TypeScript, uma linha inserida acima de um mutante com waiver muda a descrição, então esse waiver deixa de casar e o gate sai com `3`. Dezesseis linhas do `.bob/waivers.yaml` do próprio bob foram migradas para a forma exata. A linha `failure_text__mutmut_8` foi removida porque esse mutante está morto.

mutmut runs in `<--out>/mutmut/`, a folder of symlinks to the repository's top-level entries. bob no longer writes the repository's `setup.cfg` or `mutants/`, so a killed run leaves nothing to restore.

O mutmut roda em `<--out>/mutmut/`, uma pasta de links simbólicos para as entradas do topo do repositório. O bob não escreve mais o `setup.cfg` nem o `mutants/` do repositório, então uma corrida morta não deixa nada para restaurar.

`bob --config ci.yaml check` exits `4` and writes no report. The last stderr line is `bob: error: --config goes after the command: bob check --config ci.yaml`. A path with a space is quoted, as in `bob crap --config 'my ci.yaml'`. `doctor` and `waive` do not accept `--config`. `bob --help` does not list `--config`.

`bob --config ci.yaml check` sai com `4` e não grava relatório. A última linha do stderr é `bob: error: --config goes after the command: bob check --config ci.yaml`. Um caminho com espaço sai entre aspas, como em `bob crap --config 'my ci.yaml'`. `doctor` e `waive` não aceitam `--config`. O `bob --help` não lista `--config`.

A repeated key in one YAML mapping exits `4` and writes no report. The English stderr names the key and the line, as in `invalid YAML in bob.yaml: found duplicate key 'base' on line 2`. A repeated key in `.bob/waivers.yaml` names the key and the line the same way. A key written in the mapping can still override a value merged with `<<`.

Uma chave repetida num mapeamento YAML sai com `4` e não grava relatório. O stderr em inglês cita a chave e a linha, como em `invalid YAML in bob.yaml: found duplicate key 'base' on line 2`. Uma chave repetida no `.bob/waivers.yaml` cita a chave e a linha do mesmo jeito. Uma chave escrita no mapeamento ainda pode substituir um valor mesclado com `<<`.

The mutate gate exits `3` only for an unwaived survivor on a changed line. An unwaived survivor on a line the diff did not change stays in the report, marked outside the diff, and does not change the exit or the review focus. A survivor with no file, or with a line at or below zero, still exits `3`. Remutation is unchanged: a changed function, and a cached function that still has an unwaived survivor, are still mutated. The cache does not store `blocking`.

O gate mutate sai com `3` só para um sobrevivente sem waiver numa linha alterada. Sobrevivente sem waiver numa linha que o diff não mudou fica no relatório, marcado fora do diff, e não muda o exit nem o foco do review. Sobrevivente sem arquivo, ou com linha menor ou igual a zero, continua saindo com `3`. A remutação não muda: função alterada, e função do cache que ainda tem sobrevivente sem waiver, continuam sendo mutadas. O cache não guarda `blocking`.

Every report includes a Churn section before the reproduce footer. When the typing gate, the secrets gate, or the dead-code gate ran, those sections come first. It counts the commits `git log` lists for each changed file inside `paths.include`, across `churn.window_days` calendar days (default 90) ending on the commit's own date. Each file also has a relative rate: changed lines in the diff divided by the number of lines in that file. The rate is null when the file has no lines or cannot be read, and the commit count stays. Markdown shows the rate to 4 decimal places. A changed function's hotspot is the commit count times its cyclomatic complexity. The section does not change the exit code. When the count cannot be read, the heading stays and the numbers do not. `schema_version` stays 1. The JSON field `churn` is optional in the schema and is always written. Omitting `churn`, or writing `churn: null` or `churn: {}`, keeps 90. `churn.window_days` set to `null`, a float, a bool, zero, or a negative integer exits 4 with English stderr and writes no report. Any other `churn.*` key does the same through the unknown-key path.

Todo relatório inclui a seção Rotatividade antes do rodapé de reprodução. Quando o gate de tipos, o de segredos ou o de código morto rodou, essas seções vêm antes. Ela conta os commits que o `git log` lista para cada arquivo alterado dentro de `paths.include`, em `churn.window_days` dias de calendário (padrão 90) terminando na data do próprio commit. Cada arquivo também tem uma taxa relativa: linhas alteradas no diff divididas pelo número de linhas desse arquivo. A taxa fica nula quando o arquivo não tem linhas ou não pode ser lido, e a contagem de commits permanece. O Markdown mostra a taxa com 4 casas decimais. O hotspot de uma função alterada é a contagem de commits vezes a complexidade ciclomática. A seção não muda o código de saída. Quando a contagem não pode ser lida, o título fica e os números não. `schema_version` continua 1. O campo JSON `churn` é opcional no schema e sempre é escrito. Omitir `churn`, ou escrever `churn: null` ou `churn: {}`, mantém 90. `churn.window_days` com `null`, um float, um bool, zero ou um inteiro negativo sai com 4, stderr em inglês, e não grava relatório. Qualquer outra chave `churn.*` faz o mesmo pelo caminho de chave desconhecida.

The pull request comment resolves language with `resolve_language`, the same function the CLI calls. The order is the Action `language` input or `--lang`, then `BOB_LANG`, then `language` in `bob.yaml`, then `en`. The truncation note and the comment errors follow that language. The errors are a missing repo, pr, or token, a missing report, and an invalid comment list. The report body stays the bytes of `.bob/report.md`. A bad `language` value, a `bob.yaml` that is not a mapping, or a YAML syntax error exits 4 with the existing English stderr and posts no comment, even when `--lang` is valid. An empty `BOB_LANG` is invalid and exits 4. An empty Action `language` input is skipped.

O comentário do PR resolve o idioma com `resolve_language`, a mesma função que a CLI chama. A ordem é o input `language` da Action ou `--lang`, depois `BOB_LANG`, depois `language` no `bob.yaml`, depois `en`. A nota de truncamento e os erros do comentário seguem esse idioma. Os erros são repo, pr ou token ausente, relatório ausente e lista de comentários inválida. O corpo do relatório continua os bytes de `.bob/report.md`. Um `language` inválido, um `bob.yaml` que não é mapeamento ou um YAML com erro de sintaxe sai com 4, com o stderr em inglês que já existia, e não posta comentário, mesmo com `--lang` válido. Um `BOB_LANG` vazio é inválido e sai com 4. Um input `language` vazio fica de fora.

`.github/actions/bob/upsert_comment.py` reads `bob.yaml` from the process cwd.

O `.github/actions/bob/upsert_comment.py` lê o `bob.yaml` do cwd do processo.

`grimp==3.17` is a direct pin in `pyproject.toml`, and `bob doctor` lists it. `bob doctor` no longer treats a PATH binary as a pip tool. The version it expects is the one `bob-quality` declares.

`grimp==3.17` é um pin direto no `pyproject.toml`, e o `bob doctor` lista essa versão. O `bob doctor` não trata mais um binário do PATH como ferramenta pip. A versão que ele espera é a que o `bob-quality` declara.

Invalid command-line usage exits `4`, writes no report, and the stderr does not mention baseline. Help (`-h`, `--help`) stays `0`.

Um uso inválido da linha de comando sai com `4`, não grava relatório, e o stderr não menciona baseline. A ajuda (`-h`, `--help`) continua saindo com `0`.

`bob crap --threshold` accepts a finite number greater than 0, the same rule as `crap.max_per_function`. `bob mutate --max-workers` accepts an integer from 1 to 64. Any other value, including `nan`, `inf`, `-inf`, `1e309`, `0`, and a negative number, is a usage error. It exits `4`, prints the argparse usage and an English message on stderr, as in `bob crap: error: argument --threshold: invalid value: 'nan' (use a finite number greater than 0)`, and writes no report.

`bob crap --threshold` aceita um número finito maior que 0, a mesma regra de `crap.max_per_function`. `bob mutate --max-workers` aceita um inteiro de 1 a 64. Qualquer outro valor, inclusive `nan`, `inf`, `-inf`, `1e309`, `0` e um número negativo, é uso inválido. Sai com `4`, imprime o uso do argparse e uma mensagem em inglês no stderr, como em `bob crap: error: argument --threshold: invalid value: 'nan' (use a finite number greater than 0)`, e não grava relatório.

An invalid semantic value in `bob.yaml` or `.bob/waivers.yaml` exits `4`. The English stderr names the path and the field, as in `bob.yaml: crap.scope must be changed or all` or `.bob/waivers.yaml: waivers[0].reason must be one non-empty line`, and the run writes no report. `check`, `doctor`, and `waive` do this the same way. That covers an unknown key, a bad `crap.scope`, a bad `languages` member, a non-positive or non-finite `crap.max_per_function` (an integer too large to convert to float counts as not finite), a negative `duplication.min_tokens`, an invalid `duplication`, `waivers` set to `0`, `false`, or `""`, and an empty `reason`.

Um valor semântico inválido no `bob.yaml` ou no `.bob/waivers.yaml` sai com `4`. O stderr em inglês cita o caminho e o campo, como em `bob.yaml: crap.scope must be changed or all` ou `.bob/waivers.yaml: waivers[0].reason must be one non-empty line`, e a execução não grava relatório. `check`, `doctor` e `waive` fazem isso do mesmo jeito. Isso cobre uma chave desconhecida, um `crap.scope` inválido, um item de `languages` inválido, um `crap.max_per_function` que não é positivo ou não é finito (um inteiro grande demais para virar float também não é finito), um `duplication.min_tokens` negativo, um `duplication` inválido, um `waivers` igual a `0`, `false` ou `""`, e um `reason` vazio.

A wrong value type in `bob.yaml`, and a YAML syntax error in `.bob/waivers.yaml`, exit `4`. The message is English on stderr and names the file. A wrong type also names the key, as in `bob.yaml: crap must be a mapping`. A `waivers.yaml` that is valid YAML with the wrong shape also exits `4`. The English stderr names the path and the field, as in `.bob/waivers.yaml: waivers[0].reason must be a string`, and the run writes no report. `check`, `doctor`, and `waive` do this the same way and write nothing.

Um valor com tipo errado no `bob.yaml`, e um erro de sintaxe YAML em `.bob/waivers.yaml`, saem com `4`. A mensagem fica em inglês no stderr e cita o arquivo. Um tipo errado também cita a chave, como em `bob.yaml: crap must be a mapping`. Um `waivers.yaml` que é YAML válido com formato errado também sai com `4`. O stderr em inglês cita o caminho e o campo, como em `.bob/waivers.yaml: waivers[0].reason must be a string`, e a execução não grava relatório. `check`, `doctor` e `waive` fazem isso do mesmo jeito e não gravam nada.

`.bob/report.json` is the same bytes in `en` and `pt-BR`. `reason`, the cycle rule name, and `reproduce` stay English there, and that `reproduce` omits `--lang`. `report.md` and the pull request comment translate the cycle rule and the unnamed dependency-cruiser fallback, and the reproduce line there includes `--lang`.

`.bob/report.json` tem os mesmos bytes em `en` e em `pt-BR`. `reason`, o nome da regra de ciclo e `reproduce` ficam em inglês nesse arquivo, e esse `reproduce` não leva `--lang`. O `report.md` e o comentário do PR traduzem a regra de ciclo e o fallback sem nome do dependency-cruiser, e a linha de reprodução ali inclui `--lang`.

bob ships only `bob-check`, `harden`, and `review-report`. The 27 Matt Pocock skills are gone from the repository and from both plugin manifests. `review-report` states its own Summary / Evidence / Merge Danger template. A later install deletes one of those folders only when its `NOTICE` is a regular file with the bytes the old installer copied from the vendored pin `49dd158d1076134a641b33efb035946536778336`. A symlink `NOTICE` does not count, even when it points at a copy of that file. A file, a symlink, or a folder that only shares the name stays, and the installer warns on stderr. It copies `LICENSE` and does not copy `NOTICE`. A second run leaves the same tree and the same warnings.

O bob traz só `bob-check`, `harden` e `review-report`. As 27 skills do Matt Pocock saíram do repositório e dos dois manifestos. A `review-report` traz o próprio molde Summary / Evidence / Merge Danger. Uma instalação seguinte apaga uma dessas pastas só quando o `NOTICE` dela é um arquivo regular com os bytes que o instalador antigo copiava do pin `49dd158d1076134a641b33efb035946536778336`. Um `NOTICE` que é link simbólico não conta, mesmo quando aponta para uma cópia desse arquivo. Um arquivo, um link simbólico ou uma pasta que só divide o nome ficam, e o instalador avisa no stderr. Ele copia o `LICENSE` e não copia o `NOTICE`. Uma segunda execução deixa a mesma árvore e os mesmos avisos.

Knip's undeclared TypeScript imports now respect `paths.include` and `paths.exclude` in the
supply gate.

Os imports TypeScript não declarados que o Knip aponta agora respeitam `paths.include` e
`paths.exclude` no gate supply.
