# -*- coding: utf-8 -*-
"""
fechamento.py - fechamento do mês para cada base: PDF (dash de fechamento) + mensagem padrão no grupo do WhatsApp.

Lê (SOMENTE LEITURA) a planilha "_EVOLUCAO_MENSAL_DADOS" (mês fechado, publicada pelo robo/fechamento.py),
o "_DASH_EXTRA.json" (backlog do fim do mês) e a "GRUPOS WHATSAPP". Monta a página de fechamento com os dados
dentro (fechamento/Fechamento.html, a mesma da dash), imprime um PDF por base com o Chrome sem tela e grava
mensagens.json [{base, uf, grupo, link, texto, pdf}] para o enviar.mjs.

Variáveis: DRIVE_TOKEN, PASTA_SLA, TURNO = "AAAA-MM" (mês do fechamento; vazio = mês passado), SO_BASES (opcional),
CHROME (opcional: caminho do Chrome), META (opcional, padrão 95).
"""
import io
import json
import os
import re
import subprocess
import sys
import datetime as dt
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
from google.auth.transport.requests import AuthorizedSession
from google.oauth2 import service_account

import ler_matriz as lm

AQUI = Path(__file__).resolve().parent
META = float(os.environ.get("META", "95")) / 100
MESES = ["Janeiro", "Fevereiro", "Março", "Abril", "Maio", "Junho", "Julho", "Agosto", "Setembro", "Outubro", "Novembro", "Dezembro"]
CAUSAS = {1: "Chegou vencido na base", 2: "Não saiu do HUB", 3: "Expedido e não chegou na base", 4: "Erro de triagem", 5: "Perda / extravio",
          6: "Chegou em cima do prazo (<24h)", 7: "Insucesso com ocorrência", 8: "Parado na base", 9: "Saiu tarde para rota",
          10: "Em rota e não entregue a tempo", 11: "Entregue com atraso sem registro de saída"}
EVO = {"MENSAL": ["mes", "uf", "base", "embarcador", "pacotes", "no_prazo", "pacotes_base", "no_prazo_base", "entregues", "recebidos", "chegou_vencido"],
       "DIARIO": ["mes", "uf", "base", "dia", "pacotes", "no_prazo", "pacotes_base", "no_prazo_base", "chegou_vencido", "nao_entregue", "ocorrencias", "recebidos", "entregues"],
       "CIDADES": ["mes", "uf", "base", "cidade", "pacotes", "no_prazo", "pacotes_base", "no_prazo_base", "chegou_vencido", "entregues", "recebidos", "nao_entregue"],
       "OCORRENCIAS": ["mes", "uf", "base", "motivo", "pacotes"],
       "MOTORISTAS": ["mes", "uf", "base", "entregador", "pacotes", "no_prazo", "entregues", "chegou_vencido", "nao_entregue"],
       "PERDAS": ["mes", "uf", "base", "tipo", "motorista", "qtd", "valor"],
       "HUBS": ["mes", "uf", "hub", "pacotes", "no_prazo", "chegou_vencido"],
       "CAUSAS": ["mes", "uf", "base", "causa", "pacotes"],
       "PERDAS_ONDE": ["mes", "uf", "base", "ponto", "rastreio", "qtd", "valor"]}
TXT = {"uf", "base", "embarcador", "cidade", "motivo", "entregador", "tipo", "motorista", "hub", "ponto", "rastreio"}
PONTO = {"PA-A-PVH01": "RO", "PA-A-RBR01": "AC"}
SIG = dict(re.findall(r'"([A-Z][A-Z0-9-]*)": "([A-Z]{2}-\d+)"', (AQUI / "fechamento" / "EvolucaoAno.js").read_text(encoding="utf-8")))


def br(n, casas=0):
    s = f"{n:,.{casas}f}"
    return s.replace(",", "X").replace(".", ",").replace("X", ".")


def pc(x):
    return "—" if x is None else br(x * 100, 1) + "%"


def rs(v):
    return "R$ " + br(v or 0, 2)


def pp(d):
    return ("🟢 +" if d > 0 else "🔴 −" if d < 0 else "⚪ ") + br(abs(d) * 100, 1) + " pp"


def chrome():
    import shutil
    for c in [os.environ.get("CHROME", ""), "google-chrome", "google-chrome-stable", "chromium-browser", "chromium",
              r"C:\Program Files\Google\Chrome\Application\chrome.exe"]:
        if c and (Path(c).exists() or shutil.which(c)):
            return c
    lm.parar("Chrome não encontrado para gerar os PDFs")


def main():
    hoje = dt.datetime.now(ZoneInfo("America/Sao_Paulo"))
    turno = os.environ.get("TURNO", "").strip()
    if re.match(r"^\d{4}-\d{2}$", turno):
        ano, mes = map(int, turno.split("-"))
    else:
        p = hoje.replace(day=1) - dt.timedelta(days=1)
        ano, mes = p.year, p.month
    cred = service_account.Credentials.from_service_account_file(os.environ["DRIVE_TOKEN"], scopes=lm.ESCOPO)
    s = AuthorizedSession(cred)
    pasta = os.environ["PASTA_SLA"]

    # ---------- dados do mês (planilha de evolução, exportada inteira)
    fid = lm.achar(s, pasta, "_EVOLUCAO_MENSAL_DADOS")
    if not fid:
        lm.parar("planilha _EVOLUCAO_MENSAL_DADOS não encontrada")
    r = s.get(f"https://docs.google.com/spreadsheets/d/{fid}/export?format=xlsx", timeout=900)
    r.raise_for_status()
    abas = pd.read_excel(io.BytesIO(r.content), sheet_name=None, keep_default_na=False, na_values=[""])
    for k in list(abas):   # só o ano do fechamento
        if "ano" in abas[k].columns:
            a_, m_ = (pd.to_numeric(abas[k][c], errors="coerce") for c in ("ano", "mes"))
            passado = (a_ == ano - 1) & (m_ == 12)   # dezembro do ano anterior vira o mês 0: é o "mês anterior" de janeiro
            abas[k].loc[passado, "mes"] = 0
            abas[k] = abas[k][(a_ == ano) | passado].copy()
    if not len(abas["CIDADES"].query("mes == @mes")):
        lm.parar(f"a planilha de evolução não tem {MESES[mes - 1]}/{ano}")
    D = {}
    for aba, cols in EVO.items():
        t = abas[aba][[c for c in cols if c in abas[aba].columns]].copy()
        ref = t["base"] if "base" in t else t["hub"] if "hub" in t else None
        if ref is not None:
            t["uf"] = ref.map(PONTO).fillna(t["uf"])
        dic = {}
        for c in t.columns:
            if c in TXT:
                t[c] = t[c].fillna("N/D").astype(str)
                if c in ("base", "hub", "ponto"):
                    t[c] = t[c].replace(SIG)
                cat = pd.Categorical(t[c]); dic[c] = list(cat.categories); t[c] = cat.codes
        D[aba] = {"aba": aba, "cols": list(t.columns), "dic": dic, "ano": ano, "anos": [ano], "rows": t.fillna(0).values.tolist(), "atualizado": hoje.strftime("%d/%m/%Y %H:%M"), "destaques": ["SHEIN", "TIKTOK"]}
    DET = {}
    if "PERDAS_DET" in abas and len(abas["PERDAS_DET"]):
        det = abas["PERDAS_DET"].copy(); det["base"] = det["base"].astype(str).replace(SIG)
        for (b, m), g in det[pd.to_numeric(det["mes"], errors="coerce") == mes].groupby(["base", "mes"]):
            cols = [c for c in ["data", "waybill", "tipo", "motorista", "valor", "ultimo_rastreio"] if c in g.columns]
            DET[f"{b}|{int(m)}"] = g[cols].fillna("").astype({"data": str} if "data" in cols else {}).to_dict("records")

    # ---------- página com os dados dentro (o google.script.run é simulado)
    mock = ("<script>window.__D = " + json.dumps(D, ensure_ascii=False, default=float) +
            "; window.__DET = " + json.dumps(DET, ensure_ascii=False, default=str) + """;
window.google = { script: { run: { withSuccessHandler: ok => ({ withFailureHandler: f => ({
  dashGetEvolucao: aba => setTimeout(() => ok(JSON.stringify(window.__D[aba] || { error: 'sem ' + aba })), 5),
  dashGetPerdasDet: (b, m) => setTimeout(() => ok(JSON.stringify({ rows: window.__DET[b + '|' + m] || [] })), 5) }) }) } } };
</script>""")
    h = (AQUI / "fechamento" / "Fechamento.html").read_text(encoding="utf-8").replace("<?= urlBase ?>", "#")
    h = re.sub(r'<script src="https://cdn\.jsdelivr\.net/npm/chart\.js[^"]*"></script>', '<script src="fechamento/chart.js"></script>', h)
    marca = "<script>\n  let ANO ="
    if h.count(marca) != 1:   # sem os dados dentro, o PDF sairia vazio
        lm.parar("a página de fechamento mudou: não achei onde colocar os dados")
    h = h.replace(marca, mock + "\n" + marca, 1)
    h, n = re.subn(r"hoje = ANO === agora\.getFullYear\(\) \? agora\.getMonth\(\) \+ 1 : 0;", f"hoje = {mes + 1 if mes < 12 else 0};", h)   # a página esconde o "mês atual": mostra o do fechamento
    if n != 1:
        lm.parar("a página de fechamento mudou: não achei a linha do mês atual")
    (AQUI / "fech.html").write_text(h, encoding="utf-8")

    # ---------- números de cada base (mês e mês anterior)
    C = abas["CIDADES"].copy(); C["base"] = C["base"].astype(str).replace(SIG)
    P = abas["PERDAS"].copy(); P["base"] = P["base"].astype(str).replace(SIG)
    CA = abas["CAUSAS"].copy(); CA["base"] = CA["base"].astype(str).replace(SIG)
    hubs = set(abas["HUBS"]["hub"].astype(str).replace(SIG)) if "HUBS" in abas else set()
    num = ["pacotes", "no_prazo", "pacotes_base", "no_prazo_base", "chegou_vencido"]
    for t in (C, P, CA):
        for c in [x for x in t.columns if x in num + ["qtd", "valor"]]:
            t[c] = pd.to_numeric(t[c], errors="coerce").fillna(0)
    porBase = lambda m: C[C["mes"] == m].groupby("base")[num].sum()
    cm, ca = porBase(mes), porBase(mes - 1)
    perM = P[P["mes"] == mes].groupby("base")[["qtd", "valor"]].sum()
    perA = P[P["mes"] == mes - 1].groupby("base")[["qtd", "valor"]].sum()
    # backlog do fim do mês: foto das 04h do dia 1º do mês seguinte (histórico do robô no _DASH_EXTRA.json)
    bl, bl_dia = {}, ""
    try:
        q = f"'{pasta}' in parents and name = '_DASH_EXTRA.json' and trashed = false"
        eid = s.get("https://www.googleapis.com/drive/v3/files", params={"q": q, "fields": "files(id)", "supportsAllDrives": "true",
                    "includeItemsFromAllDrives": "true"}, timeout=60).json()["files"][0]["id"]
        ex = s.get(f"https://www.googleapis.com/drive/v3/files/{eid}?alt=media&supportsAllDrives=true", timeout=300).json()
        hc, hd = ex["hist"]["c"], ex["hist"]["d"]
        H = pd.DataFrame(hd, columns=hc)
        alvo = (dt.date(ano, mes, 1) + dt.timedelta(days=32)).replace(day=1).isoformat()
        datas = sorted(d for d in H["data"].astype(str).str[:10].unique() if d <= alvo)
        if datas:
            bl_dia = datas[-1]
            for _, x in H[H["data"].astype(str).str[:10] == bl_dia].iterrows():
                bl[str(x["base"])] = x
    except Exception as e:
        print("backlog do fim do mês não lido:", type(e).__name__)

    def sla(o, a, b):
        return o[a] / o[b] if o is not None and o[b] else None

    # ---------- grupos
    grupos = {}
    gid = lm.achar(s, pasta, lm.NOME_GRUPOS)
    if gid:
        g = lm.aba(s, gid, "GRUPOS"); g.columns = [lm.norm(c) for c in g.columns]
        cg = next((c for c in g.columns if "grupo" in c and "link" not in c), None); cl = next((c for c in g.columns if "link" in c), None)
        for x in g.to_dict("records"):
            b = str(x.get("base", "")).strip().upper()
            if b:
                grupos[b] = {"grupo": str(x.get(cg, "") or "").strip(), "link": str(x.get(cl, "") or "").strip()}
    so = set(os.environ.get("SO_BASES", "").upper().split())
    bases = sorted(b for b in set(cm.index) | set(perM.index) if b not in hubs and re.match(r"^[A-Z]{2}-[A-Z]-", b))
    # 30/12 (Gisele): só o boletim da manhã vai para todos os estados; o fechamento do mês, só GO, DF e TO
    bases = [b for b in bases if (not so or b in so) and b[:2] in ("GO", "DF", "TO") and (not grupos or b in grupos)]

    # posição no estado (SLA Anjun, bases com 50+ pacotes)
    rank = {}
    ok = cm[(cm["pacotes"] >= 50) & ~cm.index.isin(hubs)].copy(); ok["s"] = ok["no_prazo"] / ok["pacotes"]; ok["uf"] = [PONTO.get(b, b[:2]) for b in ok.index]
    for uf, g in ok.groupby("uf"):
        for i, b in enumerate(g.sort_values("s", ascending=False).index, 1):
            rank[b] = (i, len(g), uf)

    nome_mes, nome_ant = MESES[mes - 1], MESES[mes - 2] if mes > 1 else f"Dezembro/{ano - 1}"
    out, cb = [], chrome()
    pasta_pdf = AQUI / "pdf"; pasta_pdf.mkdir(exist_ok=True)
    for b in bases:
        o = cm.loc[b] if b in cm.index else None
        a = ca.loc[b] if b in ca.index else None
        sA, sB = sla(o, "no_prazo", "pacotes"), sla(o, "no_prazo_base", "pacotes_base")
        aA, aB = sla(a, "no_prazo", "pacotes"), sla(a, "no_prazo_base", "pacotes_base")
        pm = perM.loc[b] if b in perM.index else {"qtd": 0, "valor": 0}
        pa = perA.loc[b] if b in perA.index else {"qtd": 0, "valor": 0}
        cau = CA[(CA["mes"] == mes) & (CA["base"] == b)].sort_values("pacotes", ascending=False)
        t = f"*📋 FECHAMENTO DE {nome_mes.upper()}/{ano} — {b}*\n\nOlá, equipe! Segue o fechamento do mês da base. O relatório completo está no PDF logo abaixo. 👇\n\n"
        if o is not None and o["pacotes"]:
            fal = int(o["pacotes"] - o["no_prazo"]); faltaA = max(0, int(-(-META * o["pacotes"] // 1)) - int(o["no_prazo"]))
            faltaB = max(0, int(-(-META * o["pacotes_base"] // 1)) - int(o["no_prazo_base"])) if o["pacotes_base"] else 0
            t += f"📊 *SLA ANJUN* (prazo do sistema): *{pc(sA)}*" + (f" · {nome_ant.lower()} {pc(aA)} ({pp(sA - aA)})" if aA is not None else "") + (" · meta 95% ✅" if sA >= META else f" · faltaram {br(faltaA)} entregas para 95%") + "\n"
            if sB is not None:
                t += f"📈 *SLA BASE* (horário do cliente): *{pc(sB)}*" + (f" · {nome_ant.lower()} {pc(aB)} ({pp(sB - aB)})" if aB is not None else "") + (" · meta 95% ✅" if sB >= META else f" · faltaram {br(faltaB)} entregas para 95%") + "\n"
            t += f"📦 Pacotes com prazo: {br(o['pacotes'])} · falhas: {br(fal)} · chegaram vencidos: {br(o['chegou_vencido'])}\n"
            if len(cau):
                c0 = cau.iloc[0]; t += f"🎯 Principal causa das falhas: *{CAUSAS.get(int(c0['causa']), 'Sem classificação')}* ({br(c0['pacotes'])} pacotes)\n"
            if b in rank:
                i, n, uf = rank[b]; t += f"🏆 {i}ª de {n} bases de {uf} no SLA Anjun\n"
            t += "\n"
        x = bl.get(b)
        if x is not None:
            t += f"📦 *BACKLOG NO FECHAMENTO* ({bl_dia[8:10]}/{bl_dia[5:7]} às 04h)\nTotal em aberto: *{br(float(x.get('bl_total') or 0))}*"
            if "bl_vencidos" in x and x.get("bl_vencidos") == x.get("bl_vencidos"):
                t += f" · vencidos: *{br(float(x.get('bl_vencidos') or 0))}*"
            t += f" · parados +7 dias: {br(float(x.get('bl_extravio') or 0))}\n\n"
        t += f"💸 *PERDAS DO MÊS*: {br(pm['qtd'])} ocorrência(s) · *{rs(pm['valor'])}*"
        if pa["valor"] or pa["qtd"]:
            d = pm["valor"] - pa["valor"]
            t += f" ({nome_ant.lower()}: {rs(pa['valor'])} {'🔴' if d > 0 else '🟢' if d < 0 else '⚪'})"
        t += "\n\n"
        bons, aten = [], []
        if sA is not None and aA is not None:
            (bons if sA >= aA else aten).append(f"SLA Anjun {'subiu' if sA >= aA else 'caiu'} {br(abs(sA - aA) * 100, 1)} pp em relação a {nome_ant.lower()}")
        if sB is not None and aB is not None:
            (bons if sB >= aB else aten).append(f"SLA Base {'subiu' if sB >= aB else 'caiu'} {br(abs(sB - aB) * 100, 1)} pp")
        if pa["valor"] and pm["valor"] < pa["valor"]:
            bons.append("perdas menores que no mês anterior")
        elif pm["valor"] > pa["valor"] and pm["valor"] >= 300:
            aten.append("perdas maiores que no mês anterior")
        if bons:
            t += "✅ *O que foi bem:* " + "; ".join(bons) + ".\n"
        if aten:
            t += "⚠️ *Atenção:* " + "; ".join(aten) + ".\n"
        t += "\n📄 Relatório completo (SLA dia a dia, causas, cidades, motoristas, perdas e pontos de melhoria) no PDF abaixo."
        # PDF da base (mesma página da dash de fechamento)
        arq = pasta_pdf / f"Fechamento_{nome_mes}_{ano}_{b}.pdf"
        url = (AQUI / "fech.html").resolve().as_uri() + f"#mes={mes}&base={b}"
        subprocess.run([cb, "--headless=new", "--disable-gpu", "--no-sandbox", "--no-pdf-header-footer", "--virtual-time-budget=20000",
                        f"--print-to-pdf={arq}", url], capture_output=True, timeout=180)
        g = grupos.get(b, {})
        out.append({"base": b, "uf": b[:2], "grupo": g.get("grupo", ""), "link": g.get("link", ""), "texto": t,
                    "pdf": str(arq) if arq.exists() and arq.stat().st_size > 60000 else ""})
        print(f"{b}: PDF {'ok' if out[-1]['pdf'] else 'FALHOU'}")
    (AQUI / "mensagens.json").write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    print(f"fechamento de {nome_mes}/{ano}: {len(out)} bases, {sum(1 for x in out if x['pdf'])} PDFs")


if __name__ == "__main__":
    main()
