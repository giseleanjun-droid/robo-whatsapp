# -*- coding: utf-8 -*-
"""
ler_matriz.py - lê (SOMENTE LEITURA) a aba "📲 WHATSAPP" da planilha MATRIZ SLA + BACKLOG e os grupos
da planilha GRUPOS WHATSAPP, e grava mensagens.json para o enviar.mjs.

Para se a matriz não for de hoje (o robô das 04h não rodou): não manda mensagem velha.

Variáveis de ambiente:
  DRIVE_TOKEN   caminho do JSON da conta de serviço (segredo)
  PASTA_SLA     id da pasta "Bases Consolidadas" do SLA (segredo)
  SO_BASES      opcional: "GO-W-D001 GO-W-D009" -> só essas bases
  IGNORAR_DATA  "1" -> aceita matriz de outro dia (só para teste)
Saída: mensagens.json  [{base, uf, grupo, link, texto}]  e, se parar, motivo.txt
Linhas DIRETORIA, GERENTE e GESTORA na GRUPOS WHATSAPP = também recebem o resumo da Dash Master (resumo_master.py).
"""
import io
import json
import os
import sys
import datetime as dt
import unicodedata
from pathlib import Path
from urllib.parse import quote
from zoneinfo import ZoneInfo

import pandas as pd
from google.oauth2 import service_account
from google.auth.transport.requests import AuthorizedSession

AQUI = Path(__file__).resolve().parent
ESCOPO = ["https://www.googleapis.com/auth/drive.readonly"]
PLANILHA = "application/vnd.google-apps.spreadsheet"
NOME_MATRIZ = os.environ.get("NOME_MATRIZ", "MATRIZ SLA + BACKLOG")
NOME_GRUPOS = os.environ.get("NOME_GRUPOS", "GRUPOS WHATSAPP")


def norm(c):
    c = unicodedata.normalize("NFD", str(c).lower())
    return "".join(ch for ch in c if ch.isascii() and ch.isalnum())


def parar(motivo):
    (AQUI / "motivo.txt").write_text(motivo, encoding="utf-8")
    print("PAROU:", motivo)
    sys.exit(3)


def achar(sessao, pasta, nome):
    q = f"'{pasta}' in parents and name = '{nome}' and trashed = false and mimeType = '{PLANILHA}'"
    r = sessao.get("https://www.googleapis.com/drive/v3/files",
                   params={"q": q, "fields": "files(id)", "supportsAllDrives": "true",
                           "includeItemsFromAllDrives": "true", "orderBy": "modifiedTime desc"}, timeout=60)
    r.raise_for_status()
    f = r.json().get("files", [])
    return f[0]["id"] if f else None


def aba(sessao, fid, nome, intervalo=None, cabecalho=1):
    url = f"https://docs.google.com/spreadsheets/d/{fid}/gviz/tq?tqx=out:csv&headers={cabecalho}&sheet={quote(nome)}"
    if intervalo:
        url += f"&range={intervalo}"
    r = sessao.get(url, timeout=300)
    r.raise_for_status()
    return pd.read_csv(io.BytesIO(r.content), dtype=str, keep_default_na=False, header=0 if cabecalho else None)


def juntar(s, pasta, rod, ref, agora):
    """30/12 (Gisele): uma mensagem só. 16h (rodada 14h08) = evolução + reforço da devolução; 23h (rodada 22h08) = resultado do dia
    da torre (GO e DF) + evolução. {base: {antes, depois, todos}}. Se a parte extra não estiver pronta, a evolução sai sozinha."""
    nota = ""
    out = {}
    try:
        if rod.startswith("14h"):
            import aviso
            out = {b: {"depois": t} for b, t in aviso.reforco(s, pasta, ref.strftime("%Y-%m-%d")).items()}
            nota = "" if out else "reforço da devolução não entrou: sem levantamento de hoje"
        elif rod.startswith("22h"):
            import resultado
            out = {x["base"]: {"antes": x["texto"], "depois": x["perguntas"], "todos": x["todos"]}
                   for x in resultado.levantar(s, agora, ref, "FECHAMENTO DO DIA")}
    except SystemExit:
        m = AQUI / "motivo.txt"
        nota = m.read_text(encoding="utf-8") if m.exists() else "parte extra não montada"
        m.unlink(missing_ok=True)
    except Exception as ex:
        nota = f"parte extra não montada ({type(ex).__name__})"
    print(f"junto com a evolução: {len(out)} bases" + (f" · ATENÇÃO: {nota}" if nota else ""))
    if nota:
        (AQUI / "nota.txt").write_text(nota, encoding="utf-8")
    return out


def main():
    cred = service_account.Credentials.from_service_account_file(os.environ["DRIVE_TOKEN"], scopes=ESCOPO)
    s = AuthorizedSession(cred)
    pasta = os.environ["PASTA_SLA"]
    fid = achar(s, pasta, NOME_MATRIZ)
    if not fid:
        parar(f"planilha '{NOME_MATRIZ}' não encontrada")

    # MODO=evolucao: aba "📈 EVOLUÇÃO" (rodadas 14h08 -> mensagem das 16h, e 22h08 -> fechamento das 23h). TURNO = "<rodada>_<dd-mm>", ex.: 14h18_30-11
    evol = os.environ.get("MODO", "").lower() == "evolucao"
    nome_aba = "📈 EVOLUÇÃO" if evol else "📲 WHATSAPP"
    # carimbo "SLA: 15/11 04:12 · Backlog: ..." (evolução: "RODADA: 14h18 · 30/11 · SLA: ...") na 1ª linha da aba
    carimbo = " ".join(aba(s, fid, nome_aba, "A1:K1", cabecalho=0).astype(str).values.ravel())
    hoje = dt.datetime.now(ZoneInfo("America/Sao_Paulo")).strftime("%d/%m")
    so_dir = bool(os.environ.get("SO_BASES", "").split()) and set(os.environ.get("SO_BASES", "").upper().split()) <= {"DIRETORIA", "GERENTE", "GESTORA"}   # só o resumo: ele confere a própria data
    if evol:
        rod, _, dia = os.environ.get("TURNO", "").partition("_")
        esperado = f"RODADA: {rod} · {dia.replace('-', '/')}"
        ano = dt.datetime.now(ZoneInfo("America/Sao_Paulo"))
        try:
            ref = ano.replace(day=1, month=int(dia[3:5])).replace(day=int(dia[:2]))
            ref = ref.replace(year=ref.year - 1) if ref > ano + dt.timedelta(days=1) else ref      # rodada de 31/12 que termina já em janeiro
        except ValueError:
            parar(f"turno da evolução inválido: {rod}_{dia}")
        sem_evol = esperado not in carimbo and os.environ.get("IGNORAR_DATA") != "1"
        extra = juntar(s, pasta, rod, ref, ano) if rod and dia else {}
        if not rod or not dia or (sem_evol and not extra):
            parar(f"a evolução da rodada {rod or '?'} de {dia or '?'} ainda não foi publicada. Carimbo: {carimbo.strip()[:80] or 'vazio'}")
    elif f"SLA: {hoje}" not in carimbo and os.environ.get("IGNORAR_DATA") != "1" and not so_dir:
        parar(f"a matriz não é de hoje ({hoje}). Carimbo encontrado: {carimbo.strip()[:80] or 'vazio'}")

    msg = aba(s, fid, nome_aba, "A2:Z1000")
    msg.columns = [norm(c) for c in msg.columns]
    col_txt = next(c for c in msg.columns if c.startswith("mensagem"))

    grupos = {}
    gid = achar(s, pasta, NOME_GRUPOS)
    if gid:
        g = aba(s, gid, "GRUPOS")
        g.columns = [norm(c) for c in g.columns]
        cg = next((c for c in g.columns if "grupo" in c and "link" not in c), None)
        cl = next((c for c in g.columns if "link" in c), None)
        for r in g.to_dict("records"):
            b = str(r.get("base", "")).strip().upper()
            if b:
                grupos[b] = {"grupo": str(r.get(cg, "") or "").strip(), "link": str(r.get(cl, "") or "").strip()}

    so = set(os.environ.get("SO_BASES", "").upper().split())
    # 30/12 (Gisele): evolução só para GO, DF e TO (o boletim da manhã continua para todos)
    ufs = {"GO", "DF", "TO"} if evol else None
    out = []
    for r in msg.to_dict("records"):
        base = str(r.get("base", "")).strip().upper()
        if not base or (so and base not in so) or (ufs and base[:2] not in ufs):
            continue
        if grupos and base not in grupos:   # apagada da GRUPOS WHATSAPP = não envia (inativa, ou estado que não recebe)
            continue
        g = grupos.get(base, {})
        x = {"base": base, "uf": base[:2], "grupo": g.get("grupo", ""), "link": g.get("link", ""), "texto": str(r.get(col_txt, ""))}
        if evol:
            e = extra.get(base, {})
            x["texto"] = "\n\n━━━━━━━━━━━━\n\n".join(t for t in (e.get("antes"), "" if sem_evol else x["texto"].strip(), e.get("depois")) if t)
            x["todos"] = bool(e.get("todos"))
            if not x["texto"]:
                continue
        out.append(x)
    # 02/01: mensagens das 8h com os dados da Dash Master, cada uma na sua linha da planilha GRUPOS WHATSAPP (se falhar, as bases saem normalmente)
    # DIRETORIA e GERENTE = a regional inteira · GESTORA = GO, DF e TO em detalhe
    dest = [b for b in ("DIRETORIA", "GERENTE", "GESTORA") if grupos.get(b, {}).get("grupo") or grupos.get(b, {}).get("link")]
    dest = [] if evol else [b for b in dest if not so or b in so]
    if dest:
        try:
            import resumo_master as rm
            F = rm.fontes(s, pasta)
            geral = rm.geral(F) if set(dest) - {"GESTORA"} else ""
            txt = {"DIRETORIA": geral, "GERENTE": geral, "GESTORA": rm.gestora(F) if "GESTORA" in dest else ""}
            out[:0] = [{"base": b, "uf": "", "grupo": grupos[b]["grupo"], "link": grupos[b]["link"], "texto": txt[b]} for b in dest]
            print(f"resumo da Dash Master OK: {len(dest)} pessoas")
        except Exception as e:
            print("resumo da Dash Master NÃO montado:", type(e).__name__)
            (AQUI / "nota.txt").write_text("o resumo da Dash Master (diretoria, gerente e gestora) não foi montado: " + type(e).__name__, encoding="utf-8")
    (AQUI / "mensagens.json").write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    com = sum(1 for x in out if x["grupo"] or x["link"])
    print(f"matriz de hoje OK: {len(out)} bases, {com} com grupo configurado")


if __name__ == "__main__":
    main()
