# -*- coding: utf-8 -*-
"""
atend_prep.py - prepara o robô de ATENDIMENTO dos grupos (atender.mjs).

Lê (SOMENTE LEITURA) a planilha GRUPOS WHATSAPP da pasta PASTA_SLA e grava atend_grupos.json com
o grupo/link de cada base atendida (GO desde 19/12; DF e MT-W-D004 com ATEND_ATUALIZA = sim). Nada é enviado aqui.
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
# 25/12: com ATEND_ATUALIZA = sim, atende também todas as bases do DF e só a MT-W-D004 (pedido da Gisele)
NOVAS = os.environ.get("ATEND_ATUALIZA", "").strip().lower() == "sim"


def atende(b):
    return b.startswith(UF + "-") or (NOVAS and (b.startswith("DF-W-") or b == "MT-W-D004"))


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
        if not atende(b):
            continue
        grupo, link = str(r.get(cg, "") or "").strip(), str(r.get(cl, "") or "").strip()
        if grupo or link:
            out[b] = {"grupo": grupo, "link": link}
    (AQUI / "atend_grupos.json").write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    print(f"atendimento: {len(out)} grupos ({UF}{' + DF + MT-W-D004' if NOVAS else ''})")


if __name__ == "__main__":
    main()
