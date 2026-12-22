# Deploy com Docker

> Outras opções: veja [README.md](README.md). Para homelab com Proxmox, o recomendado é [LXC](LXC.md).

Guia para rodar o proxmox-mcp como container Docker no seu servidor Proxmox,
exposto remotamente via Nginx Proxy Manager (NPM).

---

## Pré-requisitos

- Docker + Docker Compose instalados no host que vai rodar o container
  (pode ser uma VM Debian/Ubuntu dentro do próprio Proxmox)
- NPM já configurado e acessível em `seudominio.com.br`
- Chave SSH já configurada no servidor Proxmox (`~/.ssh/id_rsa` ou equivalente)
- Token de API do Proxmox criado (veja [SETUP.md](../SETUP.md) → Step 3)

---

## Estrutura dos arquivos

```
deploy/
├── Dockerfile                   # imagem do proxmox-mcp
├── docker-compose.example.yml   # template do compose
├── .env.example                 # template de variáveis de ambiente
├── DOCKER.md                    # este arquivo
│
│   # Criados por você, nunca commitados:
├── docker-compose.yml
├── .env
├── infra.yaml
├── guardrails.yaml
└── logs/                        # audit log (criado no primeiro start)
```

---

## Passo 1 — Copiar os arquivos de configuração

Na pasta `deploy/`:

```bash
cp docker-compose.example.yml docker-compose.yml
cp .env.example .env
cp ../config/infra.example.yaml infra.yaml
cp ../config/guardrails.example.yaml guardrails.yaml
```

---

## Passo 2 — Gerar o token de autenticação

```bash
openssl rand -hex 32
# Exemplo: a3f8c2e1d4b79f310c6e8a2d5b4f1e9c...
```

---

## Passo 3 — Preencher o `.env`

```env
MCP_AUTH_TOKEN=cole-o-token-gerado-acima
PROXMOX_TOKEN=cole-o-secret-do-token-proxmox
SSH_KEY_PATH=~/.ssh
```

---

## Passo 4 — Preencher o `infra.yaml`

Edite os campos marcados com `←`:

```yaml
mcp:
  require_confirmation: true
  confirmation_threshold: medium

servers:
  proxmox-main:
    host: 192.168.1.10          # ← IP do seu Proxmox
    port: 22
    user: root
    auth: key
    key_path: /root/.ssh/id_rsa # ← caminho dentro do container
    tags: [proxmox, production]
    description: "Main Proxmox server"
    risk_level: high

proxmox:
  api_url: https://192.168.1.10:8006  # ← IP do seu Proxmox
  token_id: agent@pam!mcp-token       # ← token ID criado no Proxmox
  token_secret: "${PROXMOX_TOKEN}"    # deixar assim — lê do .env
  verify_ssl: false
  node: pve                           # ← nome do seu node
```

> **Atenção:** dentro do container, o SSH key está em `/root/.ssh/` (montado via volume).
> Use esse caminho em `key_path`, não o caminho do host.

O audit log vai para `deploy/logs/audit.log` no host (o `guardrails.yaml` usa `./logs/audit.log`, relativo a `/app` no container).

---

## Passo 5 — Build e start

```bash
# Na pasta deploy/
docker compose up -d --build

# Verificar se subiu:
docker compose ps
docker compose logs -f
```

Saída esperada nos logs:

```
🔐 Auth enabled — Bearer token required
🚀 proxmox-mcp SSE server listening on http://0.0.0.0:8080/sse
```

---

## Passo 6 — Configurar o NPM

No Nginx Proxy Manager, crie um **Proxy Host**:

| Campo | Valor |
|---|---|
| Domain Names | `mcp.seudominio.com.br` |
| Scheme | `http` |
| Forward Hostname/IP | IP do host que roda o container |
| Forward Port | `8080` |
| SSL | Ativar, Let's Encrypt |

### Configuração avançada (necessária para SSE)

Em **Advanced → Custom Nginx Configuration**:

```nginx
proxy_read_timeout 3600s;
proxy_send_timeout 3600s;
proxy_buffering off;
proxy_cache off;
```

> SSE usa conexões HTTP de longa duração. Sem esses timeouts o NPM fecha a conexão em segundos.

---

## Passo 7 — Conectar um cliente

> **claude.ai (web e celular) ainda não funciona.** O conector personalizado do claude.ai só aceita servidor sem autenticação ou com OAuth: não há campo para token Bearer fixo. **Não** desligue o token para contornar. Suporte a OAuth está planejado para a versão 1.2.0.

Use o Claude Code, com o token exportado no terminal:

```bash
claude mcp add --transport sse proxmox-remoto https://mcp.seudominio.com.br/sse \
  --header "Authorization: Bearer $MCP_AUTH_TOKEN"
```

---

## Atualizar para uma nova versão

```bash
# Na pasta deploy/
git -C .. pull
docker compose up -d --build
```

---

## Comandos úteis

```bash
# Ver logs em tempo real
docker compose logs -f

# Reiniciar o container
docker compose restart proxmox-mcp

# Parar
docker compose down

# Verificar healthcheck
docker inspect proxmox-mcp --format='{{.State.Health.Status}}'
```

---

## Troubleshooting

### 401 no cliente

O token enviado pelo cliente não bate com `MCP_AUTH_TOKEN` no `.env`. Confira os dois valores sem espaços extras.

### Container sai logo após subir

```bash
docker compose logs proxmox-mcp
```

Causas comuns:
- `infra.yaml` com valores inválidos ou IP errado
- `PROXMOX_TOKEN` vazio ou incorreto
- Chave SSH não encontrada no path configurado

### SSE desconecta logo

Verifique se adicionou a configuração de timeout no NPM (Passo 6 → Configuração avançada).

### Não consegue SSH nos servidores

O container monta `SSH_KEY_PATH` em `/root/.ssh`. Confirme que a chave privada existe nesse path no host e que as permissões estão corretas:

```bash
chmod 600 ~/.ssh/id_rsa
```
