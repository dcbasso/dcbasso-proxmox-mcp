#!/usr/bin/env python3
"""
oauth_setup.py — generate the owner login for OAuth (claude.ai connector).

Asks for a password (twice, hidden), creates a TOTP secret, shows it for your
authenticator app (QR code in the terminal if the `qrcode` package is
installed), checks one code from the app, and prints the lines to add to the
service env file:

    MCP_OWNER_PASSWORD_HASH=scrypt:...
    MCP_TOTP_SECRET=...

Run it on the machine that runs the service, in your own terminal. The output
contains secrets: do not paste it anywhere else.

Usage:
    .venv/bin/python scripts/oauth_setup.py [--issuer-label proxmox-mcp]
"""

from __future__ import annotations

import argparse
import getpass
import sys
from urllib.parse import quote

from proxmox_mcp.oauth import generate_totp_secret, hash_password, totp_match

MIN_PASSWORD = 12


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--issuer-label", default="proxmox-mcp",
                        help="name shown in the authenticator app")
    args = parser.parse_args()

    pw = getpass.getpass(f"Nova senha (mín. {MIN_PASSWORD} caracteres): ")
    if len(pw) < MIN_PASSWORD:
        print(f"❌ senha curta: use pelo menos {MIN_PASSWORD} caracteres", file=sys.stderr)
        return 1
    if getpass.getpass("Repita a senha: ") != pw:
        print("❌ as senhas não conferem", file=sys.stderr)
        return 1

    secret = generate_totp_secret()
    label = quote(args.issuer_label)
    uri = f"otpauth://totp/{label}:owner?secret={secret}&issuer={label}&algorithm=SHA1&digits=6&period=30"

    print("\nAdicione no app autenticador (Google Authenticator, Aegis, Bitwarden...):\n")
    try:
        import qrcode  # optional

        qr = qrcode.QRCode(border=1)
        qr.add_data(uri)
        qr.print_ascii(invert=True)
    except ImportError:
        print("  (para ver um QR code aqui: .venv/bin/pip install qrcode)")
    print(f"  chave manual: {secret}")
    print(f"  ou URI:       {uri}\n")

    for _ in range(3):
        code = input("Digite o código de 6 dígitos que o app mostra: ")
        if totp_match(secret, code) is not None:
            break
        print("  código não confere, confira o relógio do celular e tente de novo")
    else:
        print("❌ não foi possível validar o autenticador; nada foi gerado", file=sys.stderr)
        return 1

    print("\n✅ Autenticador OK. Adicione estas linhas ao arquivo de ambiente do serviço:\n")
    print(f"MCP_OWNER_PASSWORD_HASH={hash_password(pw)}")
    print(f"MCP_TOTP_SECRET={secret}")
    print("\nE também a URL pública (raiz do site, sem /sse):")
    print("MCP_PUBLIC_URL=https://mcp.seudominio.com.br")
    return 0


if __name__ == "__main__":
    sys.exit(main())
