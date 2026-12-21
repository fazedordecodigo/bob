# Instalação

[Índice](../README.md) · [Primeiro check](first-check.md) · [Agentes](agents.md) · [Contribuição](../contributing.md)

O comando único abaixo é o caminho principal e não precisa de clone. O pacote pip `bob-quality` fornece o comando `bob`; as skills vão para a pasta `.agents/skills` do projeto.

## Instalar

Rode na raiz do seu projeto (um repositório git):

```bash
curl -fsSL https://github.com/fazedordecodigo/bob/releases/latest/download/install.sh | sh -s -- --lang pt-BR
```

Para mensagens em inglês, rode sem o `-s -- --lang pt-BR`.

O comando instala o bob em `BOB_HOME` (por padrão `~/.local/share/bob-quality`), liga o `bob` em `~/.local/bin` e põe essa pasta no `PATH` do perfil do seu shell. Depois roda o `bob setup` no projeto, que instala as ferramentas npm pinadas, o gitleaks `8.30.1`, as skills em `.agents/skills`, o `bob.yaml` e o hook de pre-push. Não usa `git clone`, plugin nem `sudo`.

Requisitos: Python 3.10 ou mais novo, Node `>=22.18.0 <23 || >=24.11.0 <25` com npm, git, curl e `sha256sum` ou `shasum`. Linux e macOS, em x64 e arm64.

### Alternativa: pedir ao seu agente de IA

Este caminho não usa o `install.sh`. Cole [o prompt para agente de IA](/install-prompt.pt-BR.md) no seu agente, na raiz do projeto; ele instala passo a passo e chega ao mesmo resultado. Se os dois caminhos divergirem, vale o comando único.

## Atualizar

```bash
bob update
bob --version
```

O `bob update` lê a última release. Se ela for mais nova que o seu bob, baixa o `install.sh` dela, confere o sha256 e o roda no projeto. Se só o projeto está atrasado, roda o `bob setup`. O `bob --version` mostra a versão do bob e a das skills do projeto.

Se a API do GitHub atingir o limite de requisições, o `bob update` tenta localizar a última release pela página pública. Se isso falhar, defina `GITHUB_TOKEN` (ou `GH_TOKEN`) no ambiente e tente de novo.

## Instalação para desenvolvimento (a partir de um clone)

O resto desta página instala o bob a partir de um clone de <https://github.com/fazedordecodigo/bob>, para trabalhar no próprio bob.

## Requisitos

- Python 3.10 ou mais novo. O CI (`.github/workflows/ci.yml`) roda 3.10 e 3.12. `requires-python` em `pyproject.toml` é `>=3.10`.
- Node `>=22.18.0 <23 || >=24.11.0 <25`. O `bob doctor` aceita essa faixa (lida de `package.json`). O Node 20, o Node 23, o Node 24 anterior a 24.11.0 e um sufixo `-rc` fazem o `doctor` sair com `4`. Um prerelease não casa com o padrão `X.Y.Z` que `_node_version` exige.
- Para as ferramentas npm, `npm ci` na raiz do clone, ou `bob doctor --install` depois que o pacote está instalado.
- Para `bob doctor` e o gate de segurança para TypeScript, [instale o uv](https://docs.astral.sh/uv/getting-started/installation/) e deixe `uvx` no `PATH`. O `bob setup` não instala nem exige uv.

Num Ubuntu atual o Python do sistema recusa o `pip install` pela PEP 668. Use um venv. Para o Node, rode `fnm install 22.18.0` ou `nvm install 22.18.0`, ou baixe o `.tar.gz` de <https://nodejs.org/dist/v22.18.0/>. O [AGENTS.md](https://github.com/fazedordecodigo/bob/blob/main/AGENTS.md) prefere o `.tar.gz` ao `.tar.xz` quando a imagem não tem `xz`.

A GitHub Action composta instala o Node `22.18.0` (`.github/actions/bob/action.yml`). Esse pin é o passo de setup da Action. Está dentro da faixa que o `bob doctor` aceita. Ver [CI](../guides/ci.md).

## O pacote pip

`pyproject.toml` declara o nome `bob-quality`, a versão `0.1.0` e o script:

```toml
[project.scripts]
bob = "bob_quality.cli:main"
```

As dependências Python pinadas no pacote são `lizard==1.26.1`, `deptry==0.25.1`, `coverage==7.16.2`, `diff-cover==10.6.0`, `PyYAML==6.0.4`, `import-linter==2.15`, `grimp==3.18`, `mutmut==3.10.0`, `complexipy==9.0.0`, `bandit==1.9.4` e `vulture==2.16`. O extra `dev` traz `pytest==9.2.0`, `jsonschema==4.26.0`, `build==1.6.1` e `twine==7.0.0`. Em Python anterior a 3.11 o extra também pina `tomli==2.5.0`. O Semgrep 1.180.0 não é uma dependência. O gate de segurança roda `uvx --from semgrep==1.180.0`.

Num checkout, para desenvolvimento:

```bash
python3 -m venv .venv && . .venv/bin/activate
python -m pip install -e '.[dev]' 'uv==0.13.0'
npm ci
bob doctor
```

`pip install -e '.[dev]'` instala o comando `bob` e as ferramentas Python. `npm ci` instala, a partir do `package.json` da raiz (`name`: `bob-quality-tools`), `c8@12.0.0`, `vitest@5.1.2`, `jscpd@5.4.3`, `dependency-cruiser@18.9.1`, `eslint@9.39.5`, `eslint-plugin-sonarjs@2.0.4`, `knip@6.55.0`, `@stryker-mutator/core@10.1.1` e `@stryker-mutator/vitest-runner@10.1.1`. O `bob doctor` lista cada ferramenta com a versão esperada e a versão encontrada e sai com `0` só quando todos os pins batem.

O pacote instalado pelo pip carrega `package.json`, `package-lock.json` e `js/` (`tool.setuptools.package-data` em `pyproject.toml`). `bob doctor --install` roda `npm ci` nesse pacote. Se o npm falha ali com `EACCES`, `EPERM` ou `EROFS`, a instalação vai para `$XDG_CACHE_HOME/bob-quality` ou `~/.cache/bob-quality` (`src/bob_quality/npm_tools.py`). Qualquer outro erro do npm sai com `4` e imprime o comando. Se o diretório do pacote não for gravável, a mensagem do doctor pede `bob doctor --install`.

O wheel leva as skills, o manifesto delas e o `LICENSE` em `bob_quality/plugin/` (`tool.setuptools.package-data` no `pyproject.toml`). O `bob setup` as copia de lá, então uma instalação pip não precisa de clone. Ver [Agentes](agents.md).

Num checkout editável, `src/bob_quality/package.json` é um symlink para o `package.json` da raiz. `bob doctor --install` instala nessa raiz, no mesmo lugar que `npm ci`. Se `src/bob_quality/node_modules` já existe de um `--install` antigo, apague esse diretório antes do `pytest`. Ele quebra `tests/test_mutmut_dogfood.py`.

## A seguir

Rode o [primeiro check](first-check.md), ou instale as skills com [Agentes](agents.md).
