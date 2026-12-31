# -*- coding: utf-8 -*-
"""
aviso.py - manda um AVISO AVULSO (ex.: pacotes para devolver) no grupo de cada base.

Lê (SOMENTE LEITURA) no Drive, pasta PASTA_SLA:
  planilha AVISO_PLANILHA (padrão "Devolução de pacotes - bases"), aba "📲 MENSAGENS":
                       colunas BASE | DATA (AAAA-MM-DD) | MENSAGEM (texto de cada base já pronto, montado no notebook)
  GRUPOS WHATSAPP   -> grupo/link de cada base (mesma planilha do envio diário)
Só envia as linhas com DATA de HOJE (evita reenviar aviso antigo). SO_BASES limita as bases.
Saída: mensagens.json [{base, uf, grupo, link, texto}] (o enviar.mjs manda).
"""
import datetime as dt
import json
import os
from pathlib import Path
from zoneinfo import ZoneInfo

from google.auth.transport.requests import AuthorizedSession
from google.oauth2 import service_account

import ler_matriz as lm

AQUI = Path(__file__).resolve().parent
UFS = ("GO", "DF", "TO")   # 30/12 (Gisele): devolução só para GO, DF e TO


def reforco(s, pasta, dia):
    """{base: texto curto da devolução de `dia` (AAAA-MM-DD)} para entrar na mensagem única das 16h; {} se não há levantamento do dia."""
    fid = lm.achar(s, pasta, os.environ.get("AVISO_PLANILHA", "Devolução de pacotes - bases"))
    if not fid:
        return {}
    m = lm.aba(s, fid, "📲 MENSAGENS")
    m.columns = [lm.norm(c) for c in m.columns]
    out = {}
    for b, d, t in zip(m["base"].astype(str), m["data"].astype(str), m["mensagem"].astype(str)):
        b = b.strip().upper()
        itens = [x for x in t.split("\n") if x.startswith(("🟣", "🔄 *", "🟠", "🔴")) and "DEVOLUÇÃO DE PACOTES" not in x]
        if d[:10] != dia or b[:2] not in UFS or not itens:
            continue
        out[b] = ("⏰ *REFORÇO DA DEVOLUÇÃO – DEVOLVAM HOJE*\nEstes pacotes ainda constam na base de vocês e precisam voltar ao HUB:\n\n"
                  + "\n".join(itens) + "\n\n📋 As AJs estão na planilha da base, aba *🚨 DEVOLUÇÃO URGENTE*.\n"
                  "📦 Ao devolver, *bipem a saída* para o HUB. Pacote parado vira *extravio* e *perda para a base*.")
    return out


def main():
    # 31/12 (Gisele): de madrugada ninguém lê; a mensagem de devolução nunca sai entre 20h e 7h, quem quer que dispare
    h = dt.datetime.now(ZoneInfo("America/Sao_Paulo")).hour
    if (h < 7 or h >= 20) and not os.environ.get("GRUPO_TESTE"):
        (AQUI / "sem_novidade.txt").write_text("fora do horário", encoding="utf-8")
        print("aviso de devolução: fora do horário (só entre 7h e 20h). Nada enviado")
        return
    cred = service_account.Credentials.from_service_account_file(os.environ["DRIVE_TOKEN"], scopes=lm.ESCOPO)
    s = AuthorizedSession(cred)
    pasta = os.environ["PASTA_SLA"]
    nome = os.environ.get("AVISO_PLANILHA", "Devolução de pacotes - bases")
    fid = lm.achar(s, pasta, nome)
    if not fid:
        lm.parar(f"planilha '{nome}' não encontrada")
    m = lm.aba(s, fid, "📲 MENSAGENS")
    m.columns = [lm.norm(c) for c in m.columns]
    hoje = dt.datetime.now(ZoneInfo("America/Sao_Paulo")).strftime("%Y-%m-%d")
    if os.environ.get("IGNORAR_DATA") != "1":
        m = m[m["data"].astype(str).str[:10] == hoje]
    if m.empty:
        lm.parar(f"nenhuma mensagem de hoje ({hoje}) na aba 📲 MENSAGENS de '{nome}'")
    textos = dict(zip(m["base"].astype(str), m["mensagem"].astype(str)))
    # 16h (turno da tarde): mesmo levantamento do dia (atualizado às 15h quando a sessão do Express está válida) como REFORÇO
    if os.environ.get("TURNO") == "tarde":
        topo = ("⏰ *REFORÇO DA TARDE – DEVOLVAM HOJE*\n"
                "Estes pacotes ainda constam na base de vocês. Separem e devolvam ao HUB na próxima expedição: "
                "pacote parado vira *extravio* e *perda para a base*.\n\n")
        textos = {b: topo + t for b, t in textos.items()}

    grupos = {}
    gid = lm.achar(s, pasta, lm.NOME_GRUPOS)
    if gid:
        g = lm.aba(s, gid, "GRUPOS")
        g.columns = [lm.norm(c) for c in g.columns]
        cg = next((c for c in g.columns if "grupo" in c and "link" not in c), None)
        cl = next((c for c in g.columns if "link" in c), None)
        for r in g.to_dict("records"):
            b = str(r.get("base", "")).strip().upper()
            if b:
                grupos[b] = {"grupo": str(r.get(cg, "") or "").strip(), "link": str(r.get(cl, "") or "").strip()}

    so = set(os.environ.get("SO_BASES", "").upper().split())
    out = []
    for base, texto in sorted(textos.items()):
        base = base.strip().upper()
        if (so and base not in so) or base[:2] not in UFS:
            continue
        g = grupos.get(base, {})
        out.append({"base": base, "uf": base[:2], "grupo": g.get("grupo", ""), "link": g.get("link", ""), "texto": texto})
    (AQUI / "mensagens.json").write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    com = sum(1 for x in out if x["grupo"] or x["link"])
    print(f"aviso '{nome}': {len(out)} bases, {com} com grupo configurado")


if __name__ == "__main__":
    main()
