# -*- coding: utf-8 -*-
"""
atend_prep.py - prepara o robô de ATENDIMENTO dos grupos (atender.mjs).

Lê (SOMENTE LEITURA) a planilha GRUPOS WHATSAPP da pasta PASTA_SLA e grava atend_grupos.json com
o grupo/link de cada base de GO (só GO: pedido da Gisele em 19/12). Nada é enviado aqui.
Log público: só contagens.
"""
import json
import os
from pathlib import Path

from google.auth.transport.requests import AuthorizedSession
from google.oauth2 import service_account

import ler_matriz as lm

AQUI = Path(__file__).resolve().parent
UF = os.environ.get("ATEND_UF", "GO")


def main():
    cred = service_account.Credentials.from_service_account_file(os.environ["DRIVE_TOKEN"], scopes=lm.ESCOPO)
    s = AuthorizedSession(cred)
    gid = lm.achar(s, os.environ["PASTA_SLA"], lm.NOME_GRUPOS)
    if not gid:
        lm.parar("planilha GRUPOS WHATSAPP não encontrada")
    g = lm.aba(s, gid, "GRUPOS")
    g.columns = [lm.norm(c) for c in g.columns]
    cg = next((c for c in g.columns if "grupo" in c and "link" not in c), None)
    cl = next((c for c in g.columns if "link" in c), None)
    out = {}
    for r in g.to_dict("records"):
        b = str(r.get("base", "")).strip().upper()
        if not b.startswith(UF + "-"):
            continue
        grupo, link = str(r.get(cg, "") or "").strip(), str(r.get(cl, "") or "").strip()
        if grupo or link:
            out[b] = {"grupo": grupo, "link": link}
    (AQUI / "atend_grupos.json").write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    print(f"atendimento: {len(out)} grupos de {UF}")


if __name__ == "__main__":
    main()
