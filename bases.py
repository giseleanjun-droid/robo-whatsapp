# -*- coding: utf-8 -*-
"""
bases.py - grava a planilha de CADA base ("<BASE> - SLA + BACKLOG") com os dados que o robô das 04h/14h/19h
deixou no arquivo _DADOS_BASES.bin (pasta "PLANILHAS DAS BASES (SLA + BACKLOG)" dentro da pasta do SLA).

Roda no repositório PÚBLICO (minutos ilimitados). O log só mostra contagens.
Variáveis: DRIVE_TOKEN (JSON da conta de serviço), PASTA_SLA, SO_BASES (opcional, para teste).
"""
import gzip
import io
import os
import pickle
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from google.oauth2 import service_account
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload, MediaFileUpload

AQUI = Path(__file__).resolve().parent
sys.path.insert(0, str(AQUI / "MATRIZ"))
import planilha_base   # noqa: E402

NOME_PASTA = "PLANILHAS DAS BASES (SLA + BACKLOG)"
SUFIXO = " - SLA + BACKLOG"
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def servico():
    cred = service_account.Credentials.from_service_account_file(
        os.environ["DRIVE_TOKEN"], scopes=["https://www.googleapis.com/auth/drive"])
    return build("drive", "v3", credentials=cred, cache_discovery=False)


def listar(svc, pasta):
    q = f"'{pasta}' in parents and name = '{NOME_PASTA}' and trashed = false and mimeType = 'application/vnd.google-apps.folder'"
    p = svc.files().list(q=q, fields="files(id)", supportsAllDrives=True, includeItemsFromAllDrives=True).execute()["files"]
    if not p:
        sys.exit(f"pasta '{NOME_PASTA}' não existe (rode o CriarPlanilhasBases.gs)")
    arquivos, token = {}, None
    while True:
        r = svc.files().list(q=f"'{p[0]['id']}' in parents and trashed = false", fields="nextPageToken,files(id,name,modifiedTime)",
                             pageSize=1000, pageToken=token, supportsAllDrives=True, includeItemsFromAllDrives=True).execute()
        for f in r["files"]:
            arquivos[f["name"]] = f
        token = r.get("nextPageToken")
        if not token:
            return arquivos


def baixar(svc, fid):
    buf = io.BytesIO()
    dl = MediaIoBaseDownload(buf, svc.files().get_media(fileId=fid, supportsAllDrives=True))
    feito = False
    while not feito:
        _, feito = dl.next_chunk()
    return buf.getvalue()


def exportar_xlsx(svc, fid):
    """A planilha de cada base é um Google Sheets NATIVO (não um arquivo binário): get_media() não funciona nele
    (dá 403) - precisa exportar para xlsx."""
    buf = io.BytesIO()
    dl = MediaIoBaseDownload(buf, svc.files().export_media(fileId=fid, mimeType=XLSX))
    feito = False
    while not feito:
        _, feito = dl.next_chunk()
    return buf.getvalue()


NOME_CONTATOS_SRM = "anjun-contatos.csv"


def ler_contatos_srm(bruto):
    """CSV exportado pela extensão Anjun Active (TI): Waybill;Telefone, utf-8 com BOM, separado por ';'.
    Fonte central (vinda do SRM) - substitui o que a base colou manualmente quando o waybill está aqui."""
    import csv
    try:
        linhas = list(csv.reader(io.StringIO(bruto.decode("utf-8-sig")), delimiter=";"))
        out = {}
        for row in linhas[1:]:
            if len(row) >= 2 and row[0].strip() and row[1].strip():
                out[row[0].strip()] = row[1].strip()
        return out
    except Exception:
        return {}


def ler_anterior(bruto):
    """Lê o que a base já preencheu na planilha atual (antes de sobrescrever): telefone colado e resposta do
    cliente marcada, por Waybill. Sem isso, cada regravação automática apagaria o que a base digitou."""
    from openpyxl import load_workbook
    try:
        wb = load_workbook(io.BytesIO(bruto), read_only=True, data_only=True)
        if "🚨 BACKLOG PACOTES" not in wb.sheetnames:
            return {}
        ws = wb["🚨 BACKLOG PACOTES"]
        linhas = ws.iter_rows(values_only=True)
        next(linhas, None)   # linha 1: resumo
        cab = next(linhas, None)   # linha 2: cabeçalho
        if not cab:
            return {}
        idx = {nome: i for i, nome in enumerate(cab) if nome}
        j_wb, j_tel, j_resp = idx.get("Waybill"), idx.get("Telefone (cole aqui)"), idx.get("Resposta do cliente")
        if j_wb is None or (j_tel is None and j_resp is None):
            return {}
        out = {}
        for row in linhas:
            if j_wb >= len(row) or not row[j_wb]:
                continue
            tel = row[j_tel] if j_tel is not None and j_tel < len(row) else None
            resp = row[j_resp] if j_resp is not None and j_resp < len(row) else None
            if tel or resp:
                out[row[j_wb]] = {"telefone": str(tel).strip() if tel else None, "resposta": resp or None}
        return out
    except Exception:
        return {}


def aba_expedido(caminho, base, exped):
    """Acrescenta a aba "📦 EXPEDIDO GO-74" na planilha da base: o que saiu no último turno e o que saiu há +24h sem entrada."""
    from openpyxl import load_workbook
    from openpyxl.styles import Font, PatternFill
    wb = load_workbook(caminho)
    ws = wb.create_sheet("📦 EXPEDIDO GO-74")
    b = (exped.get("bases") or {}).get(base) or {"n": 0, "lista": [], "pend": []}
    cinza, negrito = PatternFill("solid", fgColor="E5E7EB"), Font(bold=True)
    ws.append([f"🚚 SAÍRAM DO GO-74 PARA {base} · saídas {exped.get('quando', '')} · {b['n']} pacotes · atualizado {exped.get('gerado', '')}"])
    ws.append(["Pacote", "Cidade", "Bairro", "Veículo", "Lacre"])
    for c in ws[2]:
        c.font, c.fill = negrito, cinza
    for l in sorted(b["lista"], key=lambda x: (str(x[1]), str(x[2]))):
        ws.append(l)
    ws.append([])
    ws.append([f"⏳ SAÍRAM DO GO-74 HÁ MAIS DE 24H E NÃO DERAM ENTRADA · {len(b['pend'])} pacotes · se já está na base, dê entrada; se não chegou, registre na Exceção de Transferência"])
    t2 = ws.max_row
    ws.append(["Pacote", "Cidade", "Bairro", "Saída do GO-74", "Dias"])
    for c in ws[t2 + 1]:
        c.font, c.fill = negrito, cinza
    for l in sorted(b["pend"], key=lambda x: -(x[4] or 0)):
        ws.append(l)
    for r in (1, t2):
        ws.cell(r, 1).font = Font(bold=True, size=12)
    for col, w in zip("ABCDE", (22, 24, 28, 18, 18)):
        ws.column_dimensions[col].width = w
    wb.save(caminho)


NOME_DEVOLUCAO = os.environ.get("AVISO_PLANILHA", "Devolução de pacotes - bases")   # planilha GERAL (privada) na pasta do SLA
DEVOLUCAO_VALE_DIAS = 3   # levantamento mais velho que isso não entra (evita cobrar lista vencida)


def ler_devolucao(svc, pasta):
    """Planilha geral de devolução (levantamento do Express feito no notebook) -> {"quando", "outra": df, "prazo": df}.
    Só a fonte: cada base recebe na planilha DELA só as linhas dela (aba 🚨 DEVOLUÇÃO URGENTE)."""
    import datetime as dt
    import re
    import pandas as pd
    q = (f"'{pasta}' in parents and name = '{NOME_DEVOLUCAO}' and trashed = false "
         "and mimeType = 'application/vnd.google-apps.spreadsheet'")
    f = svc.files().list(q=q, fields="files(id)", supportsAllDrives=True, includeItemsFromAllDrives=True).execute()["files"]
    if not f:
        return None
    x = pd.read_excel(io.BytesIO(exportar_xlsx(svc, f[0]["id"])), sheet_name=None, dtype=str, header=None)
    aviso = " ".join(str(v) for v in x.get("📢 AVISO", pd.DataFrame()).fillna("").values.ravel())
    m = re.search(r"Atualizado em (\d{2}/\d{2}/\d{4} \d{2}:\d{2})", aviso)
    if not m:
        return None
    quando = dt.datetime.strptime(m.group(1), "%d/%m/%Y %H:%M")
    if (dt.datetime.now() - quando).days > DEVOLUCAO_VALE_DIAS:
        print(f"devolução: levantamento de {m.group(1)} tem mais de {DEVOLUCAO_VALE_DIAS} dias, aba não incluída")
        return None

    def tab(nome):
        t = x.get(nome)
        if t is None or t.empty:
            return pd.DataFrame()
        t.columns = t.iloc[0]
        return t.iloc[1:].fillna("")
    return {"quando": m.group(1), "outra": tab("🔄 NÃO PERTENCE À BASE"), "prazo": tab("⏰ DEVOLVER (PRAZO)"), "outro": tab("📍 EM OUTRO LUGAR")}


def aba_devolucao(caminho, base, dev):
    """Acrescenta a aba "🚨 DEVOLUÇÃO URGENTE" (1ª aba) só com os pacotes DESTA base: os que não pertencem a ela
    (Ponto de entrada = base, Ponto de pré-entrega = outra) e os dela que vencem/venceram os 20 dias na base."""
    from openpyxl import load_workbook
    from openpyxl.styles import Font, PatternFill, Alignment
    o = dev["outra"]
    o = o[o.get("Base que recebeu (entrada)", "") == base] if len(o) else o
    p = dev["prazo"]
    p = p[p.get("Base", "") == base] if len(p) else p
    # 29/12 (Gisele): os pacotes DESTA base que foram parar em outro lugar (último bipe em outra base, HUB, transporte ou interceptado)
    f = dev.get("outro")
    f = f[f["Base dona (destino)"] == base] if f is not None and len(f) and "Base dona (destino)" in f.columns else []
    if not len(o) and not len(p) and not len(f):
        return
    wb = load_workbook(caminho)
    ws = wb.create_sheet("🚨 DEVOLUÇÃO URGENTE", 0)
    wb.active = 0
    ws.sheet_view.showGridLines = False
    vermelho, cinza, roxo = PatternFill("solid", fgColor="FDE2E2"), PatternFill("solid", fgColor="E5E7EB"), PatternFill("solid", fgColor="EDE3FB")
    ws.append([f"🚨 DEVOLUÇÃO URGENTE · {base} · levantamento do Express em {dev['quando']} (se já devolveu, desconsidere)"])
    ws.append(["⚠️ Pacote que não for devolvido no prazo vai gerar PERDA PARA A BASE no Controle de Perdas, com desconto do valor do pacote."])
    ws.append(["🚫 Não segurem em base pacotes que não pertencem a vocês: devolvam ao HUB na próxima expedição. Pacote parado em base errada vira EXTRAVIO."])
    ws.cell(1, 1).font = Font(bold=True, size=13)
    for r in (2, 3):
        ws.cell(r, 1).font = Font(bold=True, color="C00000")
    if len(o):
        ws.append([])
        ws.append([f"🔄 NÃO PERTENCEM À BASE · {len(o)} pacote(s) · devolver ao HUB até {o['Devolver até'].iloc[0]}"])
        ws.cell(ws.max_row, 1).font = Font(bold=True, size=12)
        cols = [("Número do Waybill", "Waybill"), ("Base correta (pré-entrega)", "Base correta"), ("Último login", "Último login"),
                ("Último movimento na base", "Bipado em"), ("Status do Pacote", "Status"), ("Conteúdo da Última Rota", "Último rastreio"),
                ("Nome do Cliente Merchant", "Cliente"), ("Cidade do destinatário", "Cidade"), ("Devolver até", "Devolver até")]
        cols = [c for c in cols if c[0] in o.columns]
        ws.append([c[1] for c in cols])
        for c in ws[ws.max_row]:
            c.font, c.fill = Font(bold=True), cinza
        for r in o[[c[0] for c in cols]].itertuples(index=False):
            ws.append(list(r))
    if len(p):
        ws.append([])
        ws.append([f"⏰ DEVOLVER · {len(p)} pacote(s) · 1º INTERCEPTADOS e VENCIDOS = HOJE · 7+ dias na base = até 'Devolver até' (senão vira extravio)"])
        ws.cell(ws.max_row, 1).font = Font(bold=True, size=12)
        cols = [("Número do Waybill", "Waybill"), ("Motivo devolução", "Motivo"), ("Dias na base", "Dias na base"), ("Devolver até", "Devolver até"),
                ("Último login", "Último login"), ("Último movimento na base", "Bipado em"), ("Status do Pacote", "Status"),
                ("Conteúdo da Última Rota", "Último rastreio"), ("Nome do Cliente Merchant", "Cliente"), ("Cidade do destinatário", "Cidade")]
        cols = [c for c in cols if c[0] in p.columns]
        ws.append([c[1] for c in cols])
        for c in ws[ws.max_row]:
            c.font, c.fill = Font(bold=True), cinza
        for r in p[[c[0] for c in cols]].itertuples(index=False):
            ws.append(list(r))
            if str(r[1]).startswith(("VENCIDO", "INTERCEPTADO")):
                for c in ws[ws.max_row]:
                    c.fill = roxo if str(r[1]).startswith("INTERCEPTADO") else vermelho
    if len(f):
        ws.append([])
        ws.append([f"📍 PACOTES DE VOCÊS QUE ESTÃO EM OUTRO LUGAR · {len(f)} pacote(s) · só para vocês saberem onde estão: não são cobrados desta base"])
        ws.cell(ws.max_row, 1).font = Font(bold=True, size=12)
        cols = [("Número do Waybill", "Waybill"), ("Onde está (último bipe)", "Onde está (último bipe)"), ("Tipo", "Tipo"), ("Último bipe em", "Último bipe em"),
                ("Quem bipou", "Quem bipou"), ("Dias vencido", "Dias vencido"), ("Status do Pacote", "Status"), ("Último rastreio", "Último rastreio"),
                ("Cidade do destinatário", "Cidade")]
        cols = [c for c in cols if c[0] in f.columns]
        ws.append([c[1] for c in cols])
        for c in ws[ws.max_row]:
            c.font, c.fill = Font(bold=True), cinza
        for r in f[[c[0] for c in cols]].itertuples(index=False):
            ws.append(list(r))
    for col, w in zip("ABCDEFGHIJ", (20, 30, 18, 17, 20, 19, 24, 50, 36, 18)):
        ws.column_dimensions[col].width = w
    for row in ws.iter_rows(min_row=5):
        for c in row:
            c.alignment = Alignment(vertical="top")
    wb.save(caminho)


COMPLAINT_TYPE = {0: "Fake delivery", 1: "Reclamação Comercial", 2: "Reclame Aqui"}


def aba_acareacao(caminho, base, casos):
    """Acrescenta a aba "🗣️ ACAREAÇÃO" na planilha da base: casos ABERTOS de Fake delivery/Reclamação
    Comercial/Reclame Aqui (Tratamento de Acareação no SRM) - a base confirma o que já foi validado."""
    from openpyxl import load_workbook
    from openpyxl.styles import Font, PatternFill
    wb = load_workbook(caminho)
    ws = wb.create_sheet("🗣️ ACAREAÇÃO")
    ws.sheet_view.showGridLines = False
    cinza, negrito = PatternFill("solid", fgColor="E5E7EB"), Font(bold=True)
    ws.cell(1, 1, f"Casos ABERTOS de acareação (Fake delivery / Reclamação Comercial / Reclame Aqui) · {len(casos)} caso(s)"
            ).font = Font(bold=True, size=12)
    ws.append(["Waybill", "Tipo", "Destinatário", "Telefone", "Produto", "Plataforma", "Vencimento", "Registrado em"])
    for c in ws[2]:
        c.font, c.fill = negrito, cinza
    casos = sorted(casos, key=lambda r: r.get("abortTime") or "")
    for r in casos:
        ws.append([r.get("waybillNumber") or r.get("scanNumber"), COMPLAINT_TYPE.get(r.get("complaintType"), "Reclamação"),
                   r.get("recipientName"), r.get("formatReceiveMobile") or r.get("receiveMobile"), r.get("goodsName"),
                   r.get("platform"), r.get("abortTime"), r.get("registerTime")])
    for col, w in zip("ABCDEFGH", (20, 20, 26, 18, 40, 16, 18, 18)):
        ws.column_dimensions[col].width = w
    wb.save(caminho)


def main():
    import datetime as dt, time
    from zoneinfo import ZoneInfo
    svc = servico()
    # De manhã, espera o robô do SRM terminar a rodada das 04h (24/11 ele terminou 05h32 e as planilhas
    # foram gravadas às 05h17 com os dados de ontem). Até 60 min, conferindo a cada 3 min.
    fim = time.time() + 60 * 60
    while True:
        arquivos = listar(svc, os.environ["PASTA_SLA"])
        dados = arquivos.get("_DADOS_BASES.bin")
        if not dados:
            sys.exit("_DADOS_BASES.bin não existe na pasta (rode o CriarPlanilhasBases.gs)")
        bruto = baixar(svc, dados["id"])
        if len(bruto) < 100:
            sys.exit("_DADOS_BASES.bin ainda vazio: espere a próxima rodada do robô (04h, 14h ou 19h)")
        d = pickle.loads(gzip.decompress(bruto))
        S, B = d["S"], d["B"]
        acareacoes_por_base = {}
        for r in d.get("ACAREACOES") or []:
            acareacoes_por_base.setdefault(r.get("siteName"), []).append(r)
        agora = dt.datetime.now(ZoneInfo("America/Sao_Paulo"))
        if agora.hour >= 10 or S["hoje"].date() >= agora.date() or time.time() > fim or os.environ.get("SEM_ESPERA") == "1":
            break
        print(f"dados ainda de {S['hoje']:%d/%m %H:%M}: esperando o robô das 04h terminar…", flush=True)
        time.sleep(180)
    print(f"dados do robô: SLA {S['hoje']:%d/%m %H:%M} · Backlog {B['hoje']:%d/%m %H:%M} (arquivo de {dados['modifiedTime'][:16]} UTC)")

    # listas da expedição do GO-74 (Painel HUB) para a aba "📦 EXPEDIDO GO-74"
    exped = None
    if arquivos.get("_EXPEDICAO_LISTAS.json"):
        try:
            import json
            exped = json.loads(baixar(svc, arquivos["_EXPEDICAO_LISTAS.json"]["id"]).decode("utf-8"))
            print(f"expedição GO-74: listas de {exped.get('gerado')} ({len(exped.get('bases', {}))} bases)")
        except Exception as e:
            print(f"expedição GO-74: listas não lidas ({e})")

    # contatos do SRM: Waybill -> Telefone, para preencher a coluna "Telefone" sem a base precisar
    # pesquisar no SRM. Fonte principal: o robô privado já busca direto na API (d["CONTATOS"]).
    # CSV do Anjun Active (extensão do TI) fica como reforço/atalho manual quando alguém exportar um.
    contatos_srm = dict(d.get("CONTATOS") or {})
    print(f"contatos do SRM (API): {len(contatos_srm)}")
    if arquivos.get(NOME_CONTATOS_SRM):
        try:
            do_csv = ler_contatos_srm(baixar(svc, arquivos[NOME_CONTATOS_SRM]["id"]))
            contatos_srm.update(do_csv)
            print(f"contatos do SRM (Anjun Active, CSV manual): {len(do_csv)}")
        except Exception as e:
            print(f"contatos do SRM (CSV manual): não lidos ({e})")

    # devolução urgente: levantamento do Express (planilha geral privada) -> aba só da base
    dev = None
    try:
        dev = ler_devolucao(svc, os.environ["PASTA_SLA"])
        if dev:
            print(f"devolução: levantamento de {dev['quando']} ({len(dev['outra'])} de outra base, {len(dev['prazo'])} no prazo)")
    except Exception as e:
        print(f"devolução: não lida ({e})")

    so = set(os.environ.get("SO_BASES", "").upper().split())
    alvo = {n[:-len(SUFIXO)].strip().upper(): f["id"] for n, f in arquivos.items() if n.endswith(SUFIXO)}
    if so:
        alvo = {b: i for b, i in alvo.items() if b in so}
    todas = set(S["bases"]["base"]) | set(B["bases"]["base"])
    sem_planilha = sorted(todas - set(alvo)) if not so else []
    tmp = Path(tempfile.mkdtemp(prefix="bases_"))

    def uma(item):
        base, fid = item
        for n in range(1, 4):
            try:
                s = servico()   # um cliente por thread (o httplib2 não é thread-safe)
                anterior = ler_anterior(exportar_xlsx(s, fid))
                for wb, tel in contatos_srm.items():
                    anterior.setdefault(wb, {})["telefone"] = tel
                p = planilha_base.gerar(base, S, B, tmp / f"{base}.xlsx", anterior)
                if exped is not None:
                    aba_expedido(p, base, exped)
                aba_acareacao(p, base, acareacoes_por_base.get(base) or [])
                if dev:
                    aba_devolucao(p, base, dev)
                s.files().update(fileId=fid, media_body=MediaFileUpload(str(p), mimetype=XLSX, resumable=False),
                                 supportsAllDrives=True).execute()
                p.unlink(missing_ok=True)
                return base, "ok"
            except Exception as e:
                erro = str(e)[:300]
                time.sleep(5 * n)
        return base, "falhou: " + erro

    t0 = time.time()
    with ThreadPoolExecutor(max_workers=6) as ex:
        res = list(ex.map(uma, sorted(alvo.items())))
    ok = [b for b, s in res if s == "ok"]
    falhas = [(b, s) for b, s in res if s != "ok"]
    print(f"planilhas atualizadas: {len(ok)} de {len(alvo)} em {time.time() - t0:.0f}s")
    for b, s in falhas:
        print(f"  {b}: {s}")
    if sem_planilha:
        print(f"bases SEM planilha criada ({len(sem_planilha)}): {' '.join(sem_planilha)} -> rode o CriarPlanilhasBases.gs de novo")
    sys.exit(1 if falhas else 0)


if __name__ == "__main__":
    main()
