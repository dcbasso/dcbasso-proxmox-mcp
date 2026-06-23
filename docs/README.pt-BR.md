# proxmox-mcp

> Servidor MCP multi-agente para gerenciamento de infraestrutura Proxmox e SSH com IA.

[![Python](https://img.shields.io/badge/python-3.11%2B-blue)](https://python.org)
[![MCP](https://img.shields.io/badge/MCP-1.0%2B-green)](https://modelcontextprotocol.io)
[![License](https://img.shields.io/badge/license-MIT-blue)](LICENSE)

---

## O que é isso?

`proxmox-mcp` é um **servidor MCP (Model Context Protocol)** open-source que permite que assistentes de IA como o Claude gerenciem sua infraestrutura Proxmox e servidores remotos via SSH — usando **linguagem natural**.

### Arquitetura multi-agente

```
┌─────────────────────────────────────────────┐
│           Claude (Agente 1)                 │
│  Entende a intenção do usuário, chama tools │
└───────────────────┬─────────────────────────┘
                    │ tool call
┌───────────────────▼─────────────────────────┐
│        ConfirmationAgent (Agente 2)         │
│  Analisa o risco, pede confirmação          │
└───────────────────┬─────────────────────────┘
                    │ aprovado
        ┌───────────┴───────────┐
        ▼                       ▼
  API REST Proxmox          SSH (Paramiko)
```

O Agente 1 (Claude) cuida da conversa.  
O Agente 2 (embutido) intercepta ações destrutivas e pede confirmação antes de agir.

---

## Funcionalidades

| Categoria | Tools disponíveis |
|---|---|
| **Monitoramento do node** | CPU, memória, uptime, histórico RRD |
| **Armazenamento** | Uso de disco por pool de storage |
| **VMs e containers** | Listar, iniciar, parar, reiniciar, desligar |
| **Atualizações** | Verificar pacotes pendentes, aplicar updates |
| **SSH** | Executar comandos, ler arquivos em qualquer servidor |
| **Segurança** | Classificação de risco por IA + confirmação obrigatória |

---

## Requisitos

- Python 3.11+
- Proxmox VE 7+ com token de API
- Acesso SSH por chave (sem senha) aos seus servidores
- Claude Desktop ou qualquer cliente compatível com MCP

---

## Instalação

```bash
pip install proxmox-mcp
```

Ou direto do código-fonte:

```bash
git clone https://github.com/your-org/proxmox-mcp
cd proxmox-mcp
pip install -e .
```

---

## Configuração

### 1. Crie seu arquivo de configuração

```bash
cp config/infra.example.yaml infra.yaml
```

Edite o `infra.yaml`:

```yaml
mcp:
  require_confirmation: true
  confirmation_threshold: medium   # low | medium | high

servers:
  proxmox-main:
    host: 192.168.1.10
    port: 22
    user: root
    auth: key
    key_path: ~/.ssh/id_rsa
    tags: [proxmox, production]
    description: "Servidor Proxmox principal"
    risk_level: high

proxmox:
  api_url: https://192.168.1.10:8006
  token_id: claude@pam!mcp
  token_secret: "${PROXMOX_TOKEN}"
  verify_ssl: false
  node: pve
```

### 2. Crie um token de API no Proxmox

Na interface do Proxmox: **Datacenter → Permissões → Tokens de API → Adicionar**

- Usuário: `claude@pam`
- ID do token: `mcp`
- Desmarque "Separação de privilégios" para acesso completo

Exporte o secret:

```bash
export PROXMOX_TOKEN="seu-token-secret-aqui"
```

### 3. Adicione ao Claude Desktop

Edite o arquivo `~/Library/Application Support/Claude/claude_desktop_config.json` (macOS) ou equivalente no seu sistema:

```json
{
  "mcpServers": {
    "proxmox": {
      "command": "proxmox-mcp",
      "args": ["--config", "/caminho/absoluto/para/infra.yaml"],
      "env": {
        "PROXMOX_TOKEN": "seu-token-secret-aqui"
      }
    }
  }
}
```

---

## Exemplos de uso

Após conectar, basta conversar com o Claude normalmente:

```
"Qual o uso de CPU agora no servidor de produção?"
"Tem alguma VM consumindo muita memória?"
"Verifica se tem updates pendentes e aplica."
"Mostra o uso de disco em todos os storages."
"O que aconteceu no servidor na última hora?"
"Para a VM 101."
```

### Fluxo de confirmação (ações destrutivas)

Para ações de risco, o agente sempre pergunta antes de executar:

```
==================================================
⚠️  Confirmação Necessária
==================================================
Ação:        Aplicar todos os updates apt pendentes no node Proxmox.
Nível risco: 🔴 ALTO
Reversível:  Não ⚠️
Motivo:      Ação 'proxmox_apply_updates' classificada como risco alto.
==================================================
Deseja continuar? Responda sim para confirmar ou não para cancelar.
```

---

## Níveis de risco

| Nível | Exemplos | Pede confirmação |
|---|---|---|
| `none` | Ler status, listar VMs | Nunca |
| `low` | Iniciar uma VM | Só se threshold = low |
| `medium` | Parar/desligar uma VM | Se threshold ≤ medium |
| `high` | Aplicar updates, reiniciar VM | Sempre |

Defina `confirmation_threshold` no `infra.yaml` para controlar a sensibilidade.

---

## Executando pela linha de comando

```bash
proxmox-mcp --config ./infra.yaml
```

---

## Estrutura do projeto

```
proxmox-mcp/
├── config/
│   └── infra.example.yaml       # Template de configuração
├── src/proxmox_mcp/
│   ├── server.py                # Entrypoint do servidor MCP
│   ├── config.py                # Carregador de config (Pydantic)
│   ├── agent.py                 # Agente de segurança e confirmação
│   ├── modules/
│   │   ├── ssh.py               # Cliente SSH (Paramiko)
│   │   └── proxmox.py           # Cliente REST API do Proxmox
│   └── tools/
│       ├── ssh_tools.py         # Definições de tools SSH para o MCP
│       └── proxmox_tools.py     # Definições de tools Proxmox para o MCP
└── docs/
    ├── README.md                # Versão em inglês
    └── README.pt-BR.md          # Este arquivo
```

---

## Contribuindo

Contribuições são bem-vindas! Abra uma issue antes de enviar um PR.

1. Fork do repositório
2. Crie uma branch: `git checkout -b feat/sua-feature`
3. Instale as dependências de dev: `pip install -e ".[dev]"`
4. Rode os testes: `pytest`
5. Envie o PR

---

## Licença

MIT — veja [LICENSE](LICENSE).
