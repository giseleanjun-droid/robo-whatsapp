# -*- coding: utf-8 -*-
"""
plano.py - lembrete diário (10h33, Despertador) no grupo de cada base para abrir a dash "Reunião Centro Oeste"
e responder o PLANO DE AÇÃO do dia.

Lê (SOMENTE LEITURA) no Drive, pasta PASTA_SLA:
  _DASH_EXTRA.json  -> SLA de ontem / do mês e backlog atrasado de cada base (gravado pelo robô a cada rodada)
  GRUPOS WHATSAPP   -> grupo/link de cada base (mesma planilha do envio diário); base fora da planilha = não recebe
Saída: mensagens.json [{base, uf, grupo, link, texto}] (o enviar.mjs manda). SO_BASES limita as bases.
"""
import datetime as dt
import json
import os
import re
from pathlib import Path
from zoneinfo import ZoneInfo

from google.auth.transport.requests import AuthorizedSession
from google.oauth2 import service_account

import ler_matriz as lm

AQUI = Path(__file__).resolve().parent
FUSO = ZoneInfo("America/Sao_Paulo")
META = 95
URL = os.environ.get("CENTRAL_URL") or ("https://script.google.com/macros/s/"
       "AKfycbwlnfXaFpRFrxnlmgFd5VxiGjtOrh_CGFCQA9zkNugRIEBsEpa94LCAu9kPM-7F10GW/exec")
UFS = ["GO", "DF", "TO"]   # 29/12 (Gisele): plano de ação só nestes; antes ia para os 7 estados


def ler_json(s, pasta, nome):
    q = f"'{pasta}' in parents and name = '{nome}' and trashed = false"
    r = s.get("https://www.googleapis.com/drive/v3/files", params={"q": q, "fields": "files(id)", "supportsAllDrives": "true",
              "includeItemsFromAllDrives": "true"}, timeout=60).json().get("files", [])
    if not r:
        return {}
    return s.get(f"https://www.googleapis.com/drive/v3/files/{r[0]['id']}?alt=media&supportsAllDrives=true", timeout=300).json()


def pct(a, b):
    return a / b * 100 if b else None


def fp(v):
    return "–" if v is None else f"{v:.1f}%".replace(".", ",")


def bola(v):
    return "⚪" if v is None else "🟢" if v >= META else "🟡" if v >= META - 3 else "🔴"


def fn(v):
    return f"{int(round(v or 0)):,}".replace(",", ".")


def main():
    cred = service_account.Credentials.from_service_account_file(os.environ["DRIVE_TOKEN"], scopes=lm.ESCOPO)
    s = AuthorizedSession(cred)
    pasta = os.environ["PASTA_SLA"]
    ontem = (dt.datetime.now(FUSO) - dt.timedelta(days=1)).strftime("%d/%m")

    ex = ler_json(s, pasta, "_DASH_EXTRA.json") or {}
    tb = ex.get("bases") or {}
    num = {}
    for linha in tb.get("d") or []:
        r = dict(zip(tb.get("c") or [], linha))
        num[str(r.get("base") or "").upper()] = r
    # backlog da base (mesma tabela do BACKLOG da matriz): total, vencidos, vence hoje, na base / em rota
    tbl = ex.get("bl") or {}
    blb = {}
    for linha in tbl.get("d") or []:
        r = dict(zip(tbl.get("c") or [], linha))
        blb[str(r.get("base") or "").upper()] = r

    gid = lm.achar(s, pasta, lm.NOME_GRUPOS)
    if not gid:
        lm.parar("planilha GRUPOS WHATSAPP não encontrada")
    g = lm.aba(s, gid, "GRUPOS")
    g.columns = [lm.norm(c) for c in g.columns]
    cg = next((c for c in g.columns if "grupo" in c and "link" not in c), None)
    cl = next((c for c in g.columns if "link" in c), None)

    so = set(os.environ.get("SO_BASES", "").upper().split())
    out = []
    for r in g.to_dict("records"):
        base = str(r.get("base", "")).strip().upper()
        # só bases de entrega destes estados (fora HUB "-H", DIRETORIA e linhas de teste)
        if not re.match(r"^[A-Z]{2}-W-(?!H)", base) or base[:2] not in UFS or (so and base not in so):
            continue
        grupo, link = str(r.get(cg, "") or "").strip(), str(r.get(cl, "") or "").strip()
        n = num.get(base, {})
        # SLA BASE (prazo da base: sucb/demb), não o SLA Anjun - pedido da Gisele em 19/12
        so_ = pct(n.get("sucb_ontem") or 0, n.get("demb_ontem") or 0)
        sm = pct(n.get("sucb_mes") or 0, n.get("demb_mes") or 0)
        b = blb.get(base, {})
        t = (f"📋 *PLANO DE AÇÃO DO DIA · {base}*\n\n"
             f"Bom dia, time! Já está na hora de alinhar o plano de hoje.\n")
        if n:
            t += f"\n{bola(so_)} SLA Base ontem ({ontem}): *{fp(so_)}* · mês: *{fp(sm)}* (meta {META}%)\n"
        if b:
            t += (f"📦 Backlog da base: *{fn(b.get('total'))}* pacotes · vencidos: *{fn(b.get('vencidos'))}* · vencem hoje: *{fn(b.get('vence_hoje'))}*\n"
                  f"   na base: {fn(b.get('estoque'))} · em rota: {fn(b.get('rota'))}\n")
        t += ("\n👉 Acessem a dash *Reunião Centro Oeste*, abram o Raio-X da base e *respondam o plano de ação de hoje* "
              "(o que vão fazer, quem é o responsável e o prazo):\n"
              f"{URL}\n\n"
              "_Entrem com o e-mail cadastrado da base: o código de acesso chega no e-mail._")
        out.append({"base": base, "uf": base[:2], "grupo": grupo, "link": link, "texto": t})

    (AQUI / "mensagens.json").write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    com = sum(1 for x in out if x["grupo"] or x["link"])
    print(f"plano de ação: {len(out)} bases, {com} com grupo configurado, {sum(1 for x in out if x['base'] in num)} com números do robô")


if __name__ == "__main__":
    main()
