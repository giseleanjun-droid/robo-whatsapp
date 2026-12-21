# -*- coding: utf-8 -*-
"""
recado.py - 21/12: RECADO avulso da Gisele (mesmo texto) para o grupo de cada base de um ou mais estados.

O texto vem do segredo RECADO_JSON {"data": "AAAA-MM-DD", "ufs": ["GO"], "texto": "...", "opcoes": [...]} (com
"opcoes" vira ENQUETE; repositório público: o
texto não fica no código nem no log). Só envia se "data" for HOJE, para não repetir recado antigo.
"{base}" no texto vira o código da base. Bases que dividem o mesmo grupo recebem uma mensagem só.
SO_BASES limita as bases (reenvio de quem faltou). Saída: mensagens.json (o enviar.mjs manda).
"""
import datetime as dt
import json
import os
from pathlib import Path
from zoneinfo import ZoneInfo

from google.auth.transport.requests import AuthorizedSession
from google.oauth2 import service_account

import ler_matriz as lm

FORA = {"GO-W-H001"}   # HUB: a linha dele na planilha aponta para o grupo de teste


def main():
    rec = json.loads(os.environ.get("RECADO_JSON") or "{}")
    hoje = dt.datetime.now(ZoneInfo("America/Sao_Paulo")).strftime("%Y-%m-%d")
    if not rec.get("texto") or not rec.get("ufs") or rec.get("data") != hoje:
        lm.parar(f"sem recado para hoje ({hoje})")
    s = AuthorizedSession(service_account.Credentials.from_service_account_file(os.environ["DRIVE_TOKEN"], scopes=lm.ESCOPO))
    gid = lm.achar(s, os.environ["PASTA_SLA"], lm.NOME_GRUPOS)
    if not gid:
        lm.parar("planilha GRUPOS WHATSAPP não encontrada")
    g = lm.aba(s, gid, "GRUPOS")
    g.columns = [lm.norm(c) for c in g.columns]
    cg = next(c for c in g.columns if "grupo" in c and "link" not in c)
    cl = next((c for c in g.columns if "link" in c), None)
    so = set(os.environ.get("SO_BASES", "").upper().split())
    por_grupo = {}
    for r in g.to_dict("records"):
        b = str(r.get("base") or "").strip().upper()
        if "-W-" not in b or b[:2] not in rec["ufs"] or b in FORA or (so and b not in so):
            continue
        grupo, link = str(r.get(cg) or "").strip(), str(r.get(cl) or "").strip() if cl else ""
        por_grupo.setdefault(grupo.upper() or link or b, {"bases": [], "grupo": grupo, "link": link})["bases"].append(b)
    out = [{"base": "/".join(x["bases"]), "uf": x["bases"][0][:2], "grupo": x["grupo"], "link": x["link"],
            "texto": rec["texto"].replace("{base}", " e ".join(x["bases"])),
            **({"enquete": {"nome": rec["texto"].replace("{base}", " e ".join(x["bases"])), "opcoes": rec["opcoes"], "varias": bool(rec.get("varias"))}}
               if rec.get("opcoes") else {})} for x in por_grupo.values()]
    (Path(__file__).parent / "mensagens.json").write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    print(f"recado: {len(out)} grupos ({' '.join(rec['ufs'])})")


if __name__ == "__main__":
    main()
