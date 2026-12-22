# Deploy em LXC no Proxmox (recomendado)

O proxmox-mcp roda num container LXC próprio e sem privilégios, como serviço systemd, e fica exposto pelo Nginx Proxy Manager (NPM).

> Outras opções: veja [README.md](README.md). Prefere Docker? Veja [DOCKER.md](DOCKER.md).

**Por que um LXC próprio:** o serviço guarda chaves SSH de root e o token da API do Proxmox, e fica acessível pela internet. Num container só dele, uma falha em outro serviço (sites, containers da VM de apps) não alcança essas credenciais. Ele também usa pouca memória e entra no backup e nos snapshots do Proxmox.

Os exemplos usam:

| Item | Valor de exemplo |
|---|---|
| Host Proxmox | `192.168.1.10`, node `pve` |
| LXC do proxmox-mcp | CT `120`, IP `192.168.1.30` |
| NPM | `192.168.1.20` |
| Domínio | `mcp.seudominio.com.br` |

Troque pelos valores da sua rede.

---

## Arquitetura

```
Claude Code / claude.ai ──HTTPS──▶ NPM (192.168.1.20) ──HTTP:8080──▶ LXC proxmox-mcp (192.168.1.30)
                                                                     ├─ API Proxmox (:8006)
                                                                     └─ SSH → seus servidores
```

Arquivos dentro do LXC:

| Caminho | Conteúdo | Dono / permissão |
|---|---|---|
| `/opt/proxmox-mcp/` | código (clone do repositório) + `.venv` | `root`, 755 |
| `/etc/proxmox-mcp/infra.yaml` | servidores e API do Proxmox | `root:mcp`, 640 |
| `/etc/proxmox-mcp/guardrails.yaml` | guardrails | `root:mcp`, 640 |
| `/etc/proxmox-mcp/proxmox-mcp.env` | `MCP_AUTH_TOKEN` e `PROXMOX_TOKEN` | `root:mcp`, 640 |
| `/etc/proxmox-mcp/ssh/id_ed25519` | chave SSH exclusiva do serviço | `mcp`, 600 |
| `/var/log/proxmox-mcp/audit.log` | audit log | `mcp` |

O serviço roda como o usuário `mcp`, que não tem shell nem sudo.

---

## Passo 1: Criar o LXC (no host Proxmox)

Pelo shell do host Proxmox:

```bash
# Baixar o template Debian 12
pveam update
pveam available --section system | grep debian-12
pveam download local debian-12-standard_12.7-1_amd64.tar.zst   # use o nome que o comando acima listar

# Criar o container
pct create 120 local:vztmpl/debian-12-standard_12.7-1_amd64.tar.zst \
  --hostname proxmox-mcp \
  --unprivileged 1 \
  --features nesting=1 \
  --cores 1 \
  --memory 512 \
  --swap 256 \
  --rootfs local-lvm:4 \
  --net0 name=eth0,bridge=vmbr0,ip=192.168.1.30/24,gw=192.168.1.1 \
  --nameserver 192.168.1.1 \
  --onboot 1

pct start 120
pct enter 120
```

> `nesting=1` é o padrão do Proxmox para Debian 12 e permite o sandbox do systemd usado no Passo 7.
> Pela interface web: **Create CT**, marque **Unprivileged container**, e use os mesmos valores.

---

## Passo 2: Instalar dependências e o usuário do serviço (no LXC)

```bash
apt update && apt full-upgrade -y
apt install -y python3 python3-venv git openssh-client mc

# Usuário de sistema, sem shell
useradd --system --home-dir /var/lib/proxmox-mcp --create-home --shell /usr/sbin/nologin mcp

mkdir -p /etc/proxmox-mcp/ssh /var/log/proxmox-mcp
chown mcp:mcp /var/log/proxmox-mcp
```

---

## Passo 3: Instalar o proxmox-mcp

```bash
git clone https://github.com/dcbasso/dcbasso-proxmox-mcp /opt/proxmox-mcp
python3 -m venv /opt/proxmox-mcp/.venv
/opt/proxmox-mcp/.venv/bin/pip install --upgrade pip
/opt/proxmox-mcp/.venv/bin/pip install /opt/proxmox-mcp

/opt/proxmox-mcp/.venv/bin/proxmox-mcp --help   # deve listar --transport, --host, --port
```

---

## Passo 4: Chave SSH exclusiva do serviço

Gere uma chave **nova**, só para o proxmox-mcp. Não copie a sua chave pessoal: assim você pode revogar o acesso do serviço sem afetar mais nada.

```bash
ssh-keygen -t ed25519 -N "" -C "proxmox-mcp@lxc" -f /etc/proxmox-mcp/ssh/id_ed25519
chown -R mcp:mcp /etc/proxmox-mcp/ssh
chmod 700 /etc/proxmox-mcp/ssh
chmod 600 /etc/proxmox-mcp/ssh/id_ed25519

cat /etc/proxmox-mcp/ssh/id_ed25519.pub
```

Em **cada servidor** do `infra.yaml`, adicione a chave pública ao `~/.ssh/authorized_keys` do usuário configurado. Antes, confira se o arquivo termina com quebra de linha. Se não terminar, a chave nova fica grudada na linha anterior e é ignorada. Para que ela só funcione a partir do LXC, coloque `from=` na frente:

```
from="192.168.1.30" ssh-ed25519 AAAA... proxmox-mcp@lxc
```

Teste a partir do LXC:

```bash
ssh -i /etc/proxmox-mcp/ssh/id_ed25519 -p 22 root@192.168.1.10 hostname
```

---

## Passo 5: Configuração

```bash
cp /opt/proxmox-mcp/config/infra.example.yaml      /etc/proxmox-mcp/infra.yaml
cp /opt/proxmox-mcp/config/guardrails.example.yaml /etc/proxmox-mcp/guardrails.yaml
cp /opt/proxmox-mcp/deploy/lxc/proxmox-mcp.env.example /etc/proxmox-mcp/proxmox-mcp.env
```

### `infra.yaml`

Em todos os servidores, `key_path` aponta para a chave do Passo 4. O token fica como `${PROXMOX_TOKEN}`, que é lido do arquivo `.env`:

```yaml
servers:
  proxmox-main:
    host: 192.168.1.10
    port: 22
    user: root
    auth: key
    key_path: /etc/proxmox-mcp/ssh/id_ed25519
    tags: [proxmox]
    description: "Main Proxmox server"
    risk_level: high

proxmox:
  api_url: https://192.168.1.10:8006
  token_id: agent@pam!mcp-lxc          # token próprio do LXC, veja abaixo
  token_secret: "${PROXMOX_TOKEN}"     # não escreva o token aqui
  verify_ssl: false
  node: pve
```

### Token da API só para o LXC

Crie um token próprio para o LXC, com papel limitado, em vez de reaproveitar um token de Administrator. No shell do **host Proxmox**:

```bash
pveum role add MCPOperator --privs "Sys.Audit,Sys.Modify,VM.Audit,VM.PowerMgmt,Datastore.Audit"
pveum user token add agent@pam mcp-lxc --privsep 1 --comment "proxmox-mcp LXC"
pveum acl modify / --tokens 'agent@pam!mcp-lxc' --roles MCPOperator
```

O `value` mostrado pelo segundo comando é o `PROXMOX_TOKEN`. Ele só aparece uma vez. O usuário `agent@pam` é o criado em [SETUP.md](../SETUP.md) → Step 3.

### `guardrails.yaml`

Mude o caminho do audit log para um caminho absoluto:

```yaml
audit:
  log_file: "/var/log/proxmox-mcp/audit.log"
```

### `proxmox-mcp.env`

```bash
openssl rand -hex 32     # gere o MCP_AUTH_TOKEN e guarde no seu gerenciador de senhas
mcedit /etc/proxmox-mcp/proxmox-mcp.env   # F2 salva, F10 sai
```

```env
MCP_AUTH_TOKEN=valor-gerado-acima
PROXMOX_TOKEN=secret-do-token-da-api-proxmox
```

### Permissões

```bash
chown root:mcp /etc/proxmox-mcp /etc/proxmox-mcp/*.yaml /etc/proxmox-mcp/proxmox-mcp.env
chmod 750 /etc/proxmox-mcp
chmod 640 /etc/proxmox-mcp/*.yaml /etc/proxmox-mcp/proxmox-mcp.env
```

---

## Passo 6: Teste manual

```bash
cd /var/lib/proxmox-mcp      # o mcp lê ./.env da pasta atual; em /root o usuário mcp não tem acesso
set -a; . /etc/proxmox-mcp/proxmox-mcp.env; set +a
runuser -u mcp -- env MCP_AUTH_TOKEN="$MCP_AUTH_TOKEN" PROXMOX_TOKEN="$PROXMOX_TOKEN" \
  /opt/proxmox-mcp/.venv/bin/proxmox-mcp \
  --config /etc/proxmox-mcp/infra.yaml --guardrails /etc/proxmox-mcp/guardrails.yaml \
  --transport http --port 8080
```

Em outro terminal (`pct enter 120`):

```bash
curl -i http://localhost:8080/sse                    # espera 401
curl -iN -m 3 -H "Authorization: Bearer $MCP_AUTH_TOKEN" http://localhost:8080/sse
# espera 200 e "event: endpoint"
```

Teste completo a partir de outra máquina com o repositório (lista as ferramentas e faz 3 chamadas só de leitura):

```bash
read -rs MCP_AUTH_TOKEN && export MCP_AUTH_TOKEN   # cole só o valor (64 caracteres) e aperte Enter
python scripts/check_sse.py http://192.168.1.30:8080/sse
```

Pare o teste com `Ctrl+C` (no terminal do servidor).

---

## Passo 7: Serviço systemd

```bash
cp /opt/proxmox-mcp/deploy/lxc/proxmox-mcp.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now proxmox-mcp
systemctl status proxmox-mcp
journalctl -u proxmox-mcp -f
```

Saída esperada no journal:

```
🔐 Auth enabled — Bearer token required
🚀 proxmox-mcp http server listening on http://0.0.0.0:8080/mcp (+ /sse)
```

> Se o serviço falhar com `status=226/NAMESPACE`, o container não permite o sandbox do systemd. Ative `nesting=1` no LXC ou comente as linhas de hardening na unit.

---

## Passo 8: Nginx Proxy Manager

Crie um **Proxy Host**:

| Campo | Valor |
|---|---|
| Domain Names | `mcp.seudominio.com.br` |
| Scheme | `http` |
| Forward Hostname/IP | `192.168.1.30` |
| Forward Port | `8080` |
| SSL | Ativar, Let's Encrypt, Force SSL |

Em **Advanced → Custom Nginx Configuration** (obrigatório para SSE):

```nginx
proxy_read_timeout 3600s;
proxy_send_timeout 3600s;
proxy_buffering off;
proxy_cache off;
```

Teste de fora:

```bash
curl -i https://mcp.seudominio.com.br/sse    # espera 401
```

---

## Passo 9: conectar um cliente

Os dois jeitos podem ficar ligados ao mesmo tempo.

### 9a. Claude Code (token fixo)

O Claude Code envia o cabeçalho. Com o token exportado no terminal (`read -rs MCP_AUTH_TOKEN && export MCP_AUTH_TOKEN`):

```bash
claude mcp add --transport sse proxmox-remoto https://mcp.seudominio.com.br/sse \
  --header "Authorization: Bearer $MCP_AUTH_TOKEN"
```

Ou teste sem cliente nenhum, a partir do repositório:

```bash
.venv/bin/python scripts/check_sse.py https://mcp.seudominio.com.br/sse --ssh
```

### 9b. claude.ai, web e celular (OAuth, v1.2.0+)

O claude.ai não aceita token fixo: ele usa OAuth. O proxmox-mcp tem um login próprio, só para você, com **senha + código do autenticador (TOTP)**. Cada conexão nova do claude.ai abre essa página, e só você consegue aprovar.

1. **Gere a senha e o TOTP**, no LXC, no seu terminal (a saída tem segredos: não cole em lugar nenhum):

   ```bash
   /opt/proxmox-mcp/.venv/bin/python /opt/proxmox-mcp/scripts/oauth_setup.py
   ```

   Ele pede a senha duas vezes (mínimo 12 caracteres), mostra a chave para o app autenticador (Google Authenticator, Aegis, Bitwarden...), confere um código e imprime duas linhas: `MCP_OWNER_PASSWORD_HASH=...` e `MCP_TOTP_SECRET=...`. Para ver um QR code no terminal, rode antes `/opt/proxmox-mcp/.venv/bin/pip install qrcode`.

2. **Cole no env** (`mcedit /etc/proxmox-mcp/proxmox-mcp.env`, F2 salva, F10 sai) as duas linhas e a URL pública, **sem** `/mcp` nem `/sse`:

   ```bash
   MCP_PUBLIC_URL=https://mcp.seudominio.com.br
   MCP_OWNER_PASSWORD_HASH=scrypt:...
   MCP_TOTP_SECRET=...
   ```

3. **Reinicie e confira:**

   ```bash
   systemctl restart proxmox-mcp
   journalctl -u proxmox-mcp -n 5 --no-pager            # espera "OAuth enabled"
   curl -s -o /dev/null -w "%{http_code}\n" https://mcp.seudominio.com.br/.well-known/oauth-authorization-server   # espera 200
   ```

4. **No claude.ai:** Settings → Connectors → *Add custom connector*, URL `https://mcp.seudominio.com.br/mcp`.
   - Use **`/mcp`**, não `/sse`: o claude.ai testa a URL com POST, e o `/sse` responde 405 ("Não foi possível encontrar um servidor MCP nesta URL"). O serviço precisa rodar com `--transport http` (o padrão do `proxmox-mcp.service` desde a 1.2.0), que atende `/mcp` e também `/sse`.
   - Ele detecta **OAuth** com **Registro automático (DCR)**. Mantenha assim, sem cabeçalho extra, e clique em **Adicionar** → **Conectar**.
   - Abre a página de login do proxmox-mcp: digite a senha e o código do app → **Autorizar**.

   > O diálogo também tem "Adicionar cabeçalho extra", onde daria para pôr o `MCP_AUTH_TOKEN` fixo. Prefira o OAuth: o token fixo não expira e ficaria guardado no claude.ai, enquanto o OAuth exige senha + TOTP, expira em 1 h e pode ser revogado sem mexer no Claude Code.

> Só aprove o login quando **você mesmo** acabou de clicar em conectar. Se alguém te mandar um link `/login?req=...`, não use: seria a conta da outra pessoa ganhando acesso.

O acesso dura 1 hora e é renovado sozinho por até 30 dias. Depois disso, o claude.ai pede o login de novo. Os tokens ficam em `/var/lib/proxmox-mcp/oauth.json` (só os hashes, permissão 600).

### Teste

Peça algo só de leitura, por exemplo "qual o status do node do Proxmox?". Confira no LXC:

```bash
tail -f /var/log/proxmox-mcp/audit.log
```

Os logins, registros de cliente e emissões de token aparecem como `"event": "auth"`.

---

## Passo 10 (opcional): Firewall do Proxmox

O token já protege o serviço. Com o firewall, só o NPM consegue chegar na porta 8080.

> **Cuidado:** as regras do CT só funcionam com o firewall do **Datacenter** ligado. Antes de ligar o do Datacenter, confirme que existem regras liberando o acesso à interface (`8006`) e ao SSH do host a partir da sua rede, ou você pode perder o acesso ao Proxmox.

Em **CT 120 → Firewall**:

1. **Add**: Direction `in`, Action `ACCEPT`, Source `192.168.1.20`, Protocol `tcp`, Dest. port `8080`
2. **Add**: Direction `in`, Action `ACCEPT`, Source `192.168.1.0/24`, Protocol `tcp`, Dest. port `22` (se usar SSH no CT)
3. **Options → Input Policy**: `DROP`
4. **Options → Firewall**: `Yes`

---

## Atualizar

```bash
pct enter 120
cd /opt/proxmox-mcp
git pull
.venv/bin/pip install .
systemctl restart proxmox-mcp
journalctl -u proxmox-mcp -n 20
```

Faça um snapshot antes (`pct snapshot 120 antes-update`). Se der problema, volte com `pct rollback 120 antes-update`.

---

## Backup

Inclua o CT 120 nos backups do Proxmox (**Datacenter → Backup**).

> O backup contém a chave SSH e os tokens. Guarde-o num storage com acesso restrito.

---

## Revogar o acesso do serviço

Se o LXC ou o token vazar:

1. Remova a linha `proxmox-mcp@lxc` do `authorized_keys` de cada servidor.
2. Apague o token da API em **Datacenter → Permissions → API Tokens**.
3. Gere um `MCP_AUTH_TOKEN` novo e troque nos clientes (`claude mcp remove` e `add` de novo).
4. OAuth: apague `/var/lib/proxmox-mcp/oauth.json` e reinicie o serviço (derruba todas as sessões do claude.ai). Se a senha ou o celular com o autenticador vazaram, rode o `oauth_setup.py` de novo e troque as duas linhas no env.

---

## Troubleshooting

### `systemctl status` mostra `failed`

```bash
journalctl -u proxmox-mcp -n 50 --no-pager
```

Causas comuns:
- `infra.yaml` inválido ou `PROXMOX_TOKEN` vazio no `.env`
- Permissão: o usuário `mcp` precisa ler `/etc/proxmox-mcp/*` e escrever em `/var/log/proxmox-mcp`
- `PermissionError: ... '.env'` no teste manual: rode a partir de `/var/lib/proxmox-mcp` (Passo 6), não de `/root`
- `status=226/NAMESPACE`: veja a nota do Passo 7

### 401 no cliente

O token enviado pelo cliente é diferente do `MCP_AUTH_TOKEN`. Confira os dois sem espaços extras e reinicie o serviço depois de editar o `.env`.

### claude.ai: "Não foi possível encontrar um servidor MCP nesta URL"

A URL está com `/sse` ou o serviço roda com `--transport sse`. Use `https://mcp.seudominio.com.br/mcp` e confira que o `ExecStart` do `proxmox-mcp.service` tem `--transport http` (depois de editar: `systemctl daemon-reload && systemctl restart proxmox-mcp`).

### claude.ai: "Sem resposta desta URL"

- `curl https://mcp.seudominio.com.br/.well-known/oauth-authorization-server` deve dar 200. Se der 401, o OAuth está desligado: confira as 3 variáveis no env e `journalctl -u proxmox-mcp` (com configuração pela metade o serviço nem sobe e diz o que falta).
- `MCP_PUBLIC_URL` tem que ser exatamente o domínio público, com `https://` e sem `/mcp` nem `/sse`.

### Login: "Muitas tentativas erradas"

Depois de 5 erros em 15 minutos, o login fica bloqueado por 15 minutos (para todos). Se o código do app sempre falha, confira o relógio do celular e do LXC (`timedatectl`): o TOTP depende da hora certa. Cada código vale uma vez só.

### SSE desconecta logo

Faltam os timeouts no NPM (Passo 8).

### Não conecta por SSH nos servidores

```bash
runuser -u mcp -- ssh -i /etc/proxmox-mcp/ssh/id_ed25519 -p 22 root@192.168.1.10 hostname
```

Se pedir senha, a chave pública não está no `authorized_keys` do servidor, ou o `from=` não bate com o IP do LXC.
