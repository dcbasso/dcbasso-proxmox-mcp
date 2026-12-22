# Deploy remoto do proxmox-mcp

Guias para rodar o proxmox-mcp como servidor remoto (transporte SSE), acessível pela internet através de um proxy reverso com HTTPS. Clientes: Claude Code (token fixo com `--header`) e claude.ai web/celular (OAuth com senha + TOTP, desde a 1.2.0).

| Guia | Quando usar |
|---|---|
| **[LXC.md](LXC.md)**: LXC no Proxmox + systemd **(recomendado)** | Você tem Proxmox. O serviço fica isolado num container próprio, entra no backup e nos snapshots e usa ~100 MB de RAM. |
| **[DOCKER.md](DOCKER.md)**: Docker Compose | Você já tem um host Docker dedicado, ou não usa Proxmox. |

## Comparação

| | LXC + systemd | Docker |
|---|---|---|
| Isolamento | Container próprio, IP próprio | Depende do host. Evite rodar junto com sites e outros serviços expostos. |
| Recursos | ~100 MB de RAM | ~150 MB + Docker no host |
| Atualização | `git pull && pip install . && systemctl restart` | `git pull && docker compose up -d --build` |
| Backup / rollback | Backup e snapshot nativos do Proxmox | Backup do host ou dos volumes |
| Logs | `journalctl` + `/var/log/proxmox-mcp/audit.log` | `docker compose logs` + `deploy/logs/audit.log` |

## Em qualquer opção

- **Sempre** defina `MCP_AUTH_TOKEN`. Sem ele, qualquer um que alcance a porta controla a sua infraestrutura.
- Use uma **chave SSH exclusiva** para o serviço, não a sua chave pessoal.
- Exponha o serviço **apenas** pelo proxy reverso com HTTPS. Não abra a porta 8080 no roteador.
- Os arquivos reais (`.env`, `infra.yaml`, `guardrails.yaml`, `docker-compose.yml`, `lxc/*.env`) estão no `.gitignore`. Ative o pre-commit uma vez por clone: `git config core.hooksPath .githooks`.

## Arquivos desta pasta

```
deploy/
├── README.md                      # este índice
├── LXC.md                         # guia LXC + systemd
├── DOCKER.md                      # guia Docker Compose
├── lxc/
│   ├── proxmox-mcp.service        # unit systemd
│   └── proxmox-mcp.env.example    # variáveis do serviço
├── Dockerfile
├── docker-compose.example.yml
└── .env.example
```
