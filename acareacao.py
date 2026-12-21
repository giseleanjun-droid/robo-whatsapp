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
MAX_LINHAS = 200   # 21/12: 138 casos em GO+DF+TO; a lista completa cabe numa mensagem


def ddmm(d):
    try:
        return dt.date.fromisoformat(str(d)[:10]).strftime("%d/%m")
    except ValueError:
        return str(d or "")


def montar(linhas, agora):
    hoje = agora.date()
    t = (f"🗣️ *ACAREAÇÕES EM PROCESSAMENTO · {' · '.join(UFS)}*\n"
         f"_Respondidas pelas bases no SRM, aguardando análise · {agora.strftime('%d/%m %Hh%M')}_\n\n")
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
            t += f"{marca} {r['aj']} · vence {ddmm(r['vence'])}{resp}\n"
            n += 1
    if len(linhas) > n:
        t += f"\n_+ {len(linhas) - n} acareações (veja no SRM: Tratamento de Acareação, status Processamento)_\n"
    t += "\n👉 Favor analisar e finalizar no SRM."
    return t


def status_express(ajs):
    """21/12: status atual de cada AJ no Express (Pedido entregue etc.). {aj: (codigo, nome)}; {} se não der."""
    import requests
    arq = os.environ.get("MANAGE_SESSAO", "")
    try:
        e = json.loads(Path(arq).read_text(encoding="utf-8"))
        tok = next(i["value"] for o in e.get("origins", []) for i in o.get("localStorage", [])
                   if i.get("name") == "vue_admin_template_token-management" and i.get("value"))
    except Exception as ex:
        print(f"Express: sem sessão ({ex}); a lista sai sem tirar os entregues")
        return {}
    out = {}
    for i in range(0, len(ajs), 200):
        lote = ajs[i:i + 200]
        try:
            r = requests.post("https://newmanage.anjunexpress.com/admin/orderWaybill/page", timeout=120,
                              json={"pageSize": 200, "pageNumber": 1, "params": {"waybillStatus": [], "waybillNumbers": lote, "dataType": 1}},
                              headers={"token": tok, "origin": "https://manage.anjunexpress.com", "referer": "https://manage.anjunexpress.com/"}).json()
        except Exception as ex:
            print(f"Express: falhou ({ex}); a lista sai sem tirar os entregues")
            return {}
        if str(r.get("code")) != "200":
            print(f"Express: {r.get('code')} {r.get('msg')}; a lista sai sem tirar os entregues")
            return {}
        for x in (r.get("data") or {}).get("records") or []:
            out[str(x.get("waybillNumber") or "").upper()] = (str(x.get("waybillStatus")), x.get("waybillStatusName") or "")
    return out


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
    # tira o que já foi ENTREGUE (status 10 "Pedido entregue" no Express) - pedido da Gisele em 21/12
    st = status_express([r["aj"] for r in linhas])
    if st:
        antes = len(linhas)
        linhas = [r for r in linhas if st.get(str(r["aj"]).upper(), ("", ""))[0] != "10"]
        print(f"entregues retirados: {antes - len(linhas)}")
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
