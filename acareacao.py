# -*- coding: utf-8 -*-
"""
acareacao.py - 21/12 (pedido da Gisele): depois da rodada da tarde (evolução das 15h), manda no grupo do
DF-71 a lista das ACAREAÇÕES EM PROCESSAMENTO (a base já respondeu no SRM e falta a análise) de GO, DF e TO.

Lê a tabela "acar_proc" do _DASH_EXTRA.json (gravada pelo robô da matriz, matriz_nuvem._acar_proc) e escreve
mensagens.json para o enviar.mjs (MODO=acareacao).

Env: DRIVE_TOKEN, PASTA_SLA; opcionais ACAR_UFS (padrão "GO DF TO") e ACAR_GRUPO (base na planilha GRUPOS
WHATSAPP, padrão "DF-71").
"""
import datetime as dt
import json
import os
from pathlib import Path
from zoneinfo import ZoneInfo

from google.auth.transport.requests import AuthorizedSession
from google.oauth2 import service_account

import ler_matriz as lm
from plano import ler_json

AQUI = Path(__file__).parent
FUSO = ZoneInfo("America/Sao_Paulo")
UFS = os.environ.get("ACAR_UFS", "GO DF TO").upper().split()
GRUPO_BASE = os.environ.get("ACAR_GRUPO", "DF-71").strip().upper()
TIPOS = {"1": "Entrega falsa", "2": "Itens errados/faltantes", "3": "Itens danificados", "4": "Reclamação Comercial", "5": "Reclame Aqui"}
MAX_LINHAS = 200   # 21/12: 138 casos em GO+DF+TO; a lista completa cabe numa mensagem


def ddmm(d):
    try:
        return dt.date.fromisoformat(str(d)[:10]).strftime("%d/%m")
    except ValueError:
        return str(d or "")


def montar(linhas, agora):
    hoje = agora.date()
    t = (f"🗣️ *ACAREAÇÕES EM PROCESSAMENTO · {' · '.join(UFS)}*\n"
         f"_Entrega falsa e reclamações respondidas pelas bases no SRM, aguardando análise · {agora.strftime('%d/%m %Hh%M')}_\n\n")
    if not linhas:
        return t + "✅ Nenhuma acareação em processamento agora."
    venc = sum(1 for r in linhas if r["vence"] and r["vence"] < hoje.isoformat())
    hj = sum(1 for r in linhas if r["vence"] == hoje.isoformat())
    t += f"📌 Total: *{len(linhas)}*" + (f" · 🔴 vencidas: *{venc}*" if venc else "") + (f" · 🟡 vencem hoje: *{hj}*" if hj else "") + "\n"
    n = 0
    for uf in UFS:
        du = [r for r in linhas if r["uf"] == uf]
        if not du:
            continue
        t += f"\n*{uf}* ({len(du)})\n"
        base_ant = None
        for r in du:
            if n >= MAX_LINHAS:
                break
            if r["base"] != base_ant:
                t += f"▸ *{r['base']}*\n"
                base_ant = r["base"]
            marca = "🔴" if r["vence"] and r["vence"] < hoje.isoformat() else ("🟡" if r["vence"] == hoje.isoformat() else "•")
            resp = f" · _{r['resposta'][:70]}_" if r["resposta"] else ""
            t += f"{marca} {r['aj']} · {TIPOS.get(str(r.get('tipo')), '')} · vence {ddmm(r['vence'])}{resp}\n"
            n += 1
    if len(linhas) > n:
        t += f"\n_+ {len(linhas) - n} acareações (veja no SRM: Tratamento de Acareação, status Processamento)_\n"
    t += "\n👉 Favor analisar e finalizar no Express."
    return t


def main():
    cred = service_account.Credentials.from_service_account_file(os.environ["DRIVE_TOKEN"], scopes=lm.ESCOPO)
    s = AuthorizedSession(cred)
    pasta = os.environ["PASTA_SLA"]
    ex = ler_json(s, pasta, "_DASH_EXTRA.json") or {}
    tb = ex.get("acar_proc")
    if tb is None:
        lm.parar("_DASH_EXTRA.json ainda sem a tabela acar_proc (o robô da matriz grava na próxima rodada)")
    linhas = [dict(zip(tb.get("c") or [], l)) for l in tb.get("d") or []]
    linhas = [r for r in linhas if str(r.get("uf") or "").upper() in UFS]
    for r in linhas:
        r["vence"] = str(r.get("vence") or "")[:10]
        r["resposta"] = " ".join(str(r.get("resposta") or "").split())
    # 21/12 (Gisele): só ENTREGA FALSA e RECLAMAÇÕES. "Suspeita de Perda" (tipo 0 no SRM) é pacote em rota /
    # anomalia, não é acareação. Tipos do SRM: 0 Suspeita de Perda, 1 Entrega falsa, 2 Itens errados ou faltantes,
    # 3 Itens danificados, 4 Reclamação Comercial, 5 Reclame Aqui.
    antes = len(linhas)
    linhas = [r for r in linhas if str(r.get("tipo")) in TIPOS]
    print(f"suspeita de perda retiradas: {antes - len(linhas)}")
    linhas.sort(key=lambda r: (UFS.index(r["uf"]), r["base"], r["vence"]))

    gid = lm.achar(s, pasta, lm.NOME_GRUPOS)
    if not gid:
        lm.parar("planilha GRUPOS WHATSAPP não encontrada")
    g = lm.aba(s, gid, "GRUPOS")
    g.columns = [lm.norm(c) for c in g.columns]
    cg = next((c for c in g.columns if "grupo" in c and "link" not in c), None)
    cl = next((c for c in g.columns if "link" in c), None)
    linha = next((r for r in g.to_dict("records") if str(r.get("base", "")).strip().upper() == GRUPO_BASE), None)
    if not linha:
        lm.parar(f"base {GRUPO_BASE} não está na planilha GRUPOS WHATSAPP")

    texto = montar(linhas, dt.datetime.now(FUSO))
    out = [{"base": GRUPO_BASE, "uf": GRUPO_BASE[:2], "grupo": str(linha.get(cg, "") or "").strip(),
            "link": str(linha.get(cl, "") or "").strip(), "texto": texto,
            "mencoes": os.environ.get("ACAR_MENCOES", "").replace(",", " ").split()}]   # segredo: Amanda e Mikaelle
    (AQUI / "mensagens.json").write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    print(f"acareações em processamento ({' '.join(UFS)}): {len(linhas)} -> grupo {out[0]['grupo'] or out[0]['link'] or '?'}")


if __name__ == "__main__":
    main()
