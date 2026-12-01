# Deploy no Railway (importar do GitHub)

Este projeto sobe com o `Dockerfile` na raiz. O Railway detecta o arquivo e monta a API.

## 1. Preparar o GitHub

```bash
git init
git add .
git commit -m "Prepare projeto para deploy no Railway"
# crie o repositório vazio no GitHub e então:
git branch -M main
git remote add origin https://github.com/SEU_USUARIO/ProjetoCriaDocumentoSei.git
git push -u origin main
```

Não envie `.env`, `dados/dadosmil.json` nem `dados/autoridades.json` (já estão no `.gitignore`).

## 2. Criar o projeto no Railway (painel)

1. Acesse [railway.com](https://railway.com) → **New Project** → **Deploy from GitHub repo**.
2. Escolha o repositório. O build usa o `Dockerfile` automaticamente.
3. Em **Settings → Networking**, gere um domínio público (`Generate Domain`).
4. Em **Variables**, copie as chaves de `.env.example` e preencha os segredos.

Variáveis mínimas da API (`sei-api`):

| Variável | Valor |
|---|---|
| `SEI_USUARIO` | CPF de login no SEI |
| `SEI_SENHA` | senha |
| `SEI_ORGAO` | `CBMMG` |
| `OPENAI_API_KEY` | chave OpenAI |
| `HEADLESS` | `true` |
| `KB_ATIVO` | `true` |
| `KB_BOOTSTRAP_SCHEMA` | `true` (cria a tabela na primeira subida) |
| `KB_DATABASE_URL` | URL do Postgres com pgvector (passo 3) |

Opcional: `TRELLO_API_KEY`, `TRELLO_TOKEN`, `TRELLO_BOARDS`, `DESPACHO_ASSINATURA`.

A API escuta em `0.0.0.0:$PORT` (script `scripts/start.sh`). Não fixe a porta `8000` no Railway.

## 3. Banco com pgvector

A base gerenciada padrão do Railway **não** inclui `pgvector`. Opções:

### Opção A — template pgvector (mais simples)

1. No mesmo projeto: **New** → template **pgvector** (ou imagem `pgvector/pgvector:pg17`).
2. Defina `POSTGRES_USER=kb`, `POSTGRES_PASSWORD=...`, `POSTGRES_DB=kb`.
3. Na API, use a URL privada, por exemplo:

```text
KB_DATABASE_URL=postgresql://kb:SENHA@${{pgvector.RAILWAY_PRIVATE_DOMAIN}}:5432/kb
```

(Substitua `pgvector` pelo nome do serviço do banco no canvas.)

### Opção B — Infrastructure as Code (CLI)

1. Em `.railway/railway.ts`, troque `GITHUB_REPO` pelo seu `owner/repo`.
2. `npm install`
3. Instale o [Railway CLI](https://docs.railway.com/guides/cli), faça login e vincule o projeto.
4. No serviço `pgvector`, defina `POSTGRES_PASSWORD` no painel.
5. `railway config plan` → `railway config apply`

## 4. Dados de militares e autoridades

A imagem sobe com os arquivos de exemplo. Para produção:

1. Crie um volume no serviço `sei-api` montado em `/app/dados`, **ou**
2. Substitua os JSONs no build (fork privado), **ou**
3. Use variáveis de caminho apontando para arquivos que você montar.

Modelos seguros para commit: `dados/dadosmil.example.json` e `dados/autoridades.example.json`.

## 5. Indexar Trello / documentos

Depois que o Postgres estiver saudável:

1. Crie um serviço one-shot com a mesma imagem/repo.
2. Start command:

```bash
/bin/sh -c "python -m kb schema && python -m kb tudo"
```

3. Mesmas variáveis `KB_DATABASE_URL`, `OPENAI_API_KEY`, `TRELLO_*`.

PDFs de `documentos/` não entram na imagem (`.dockerignore`). Para indexá-los no Railway, monte um volume em `/app/documentos` ou rode a indexação a partir de uma máquina com os arquivos.

## 6. Conferir

- `https://SEU-DOMINIO.up.railway.app/health` → `{"status":"ok"}`
- Interface: `https://SEU-DOMINIO.up.railway.app/`

## Observações

- Playwright + Chromium pedem memória; prefira plano com pelo menos ~2 GB no serviço da API.
- O SEI precisa ser alcançável a partir da rede do Railway (VPN/proxy corporativo, se necessário: `OPENAI_PROXY` / rede).
- `railway.toml` / Config as Code legado não é necessário: o `Dockerfile` + variáveis no painel bastam; o arquivo moderno fica em `.railway/railway.ts`.
