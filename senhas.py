# -*- coding: utf-8 -*-
"""
senhas.py - avisa a Gisele no GRUPO DE TESTE do WhatsApp quando está na hora de renovar o login dos sistemas.

Lê (SOMENTE LEITURA) no Drive:
  _DASH_EXTRA.json -> "sessoes": {"srm": "AAAA-MM-DD HH:MM" (quando vence o login do SRM), "srm_ok": true/false}
                      (gravado pelo robô a cada rodada)
  _HUB_DADOS.json  -> "manageExp": milissegundos (quando vence o login do Express/manage usado pelo Painel HUB)
Avisa se faltar menos de AVISO_H horas (padrão 48) ou se já venceu. Sem nada para avisar: grava sem_novidade.txt.
Saída: mensagens.json [{base, uf, grupo, link, texto}] (o enviar.mjs manda no grupo de teste).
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
FUSO = ZoneInfo("America/Sao_Paulo")
AVISO_H = float(os.environ.get("AVISO_H", "48"))


def ler_json(s, pasta, nome):
    q = f"'{pasta}' in parents and name = '{nome}' and trashed = false"
    r = s.get("https://www.googleapis.com/drive/v3/files", params={"q": q, "fields": "files(id)", "supportsAllDrives": "true",
              "includeItemsFromAllDrives": "true"}, timeout=60).json().get("files", [])
    if not r:
        return {}
    return s.get(f"https://www.googleapis.com/drive/v3/files/{r[0]['id']}?alt=media&supportsAllDrives=true", timeout=300).json()


def main():
    agora = dt.datetime.now(FUSO).replace(tzinfo=None)
    cred = service_account.Credentials.from_service_account_file(os.environ["DRIVE_TOKEN"], scopes=lm.ESCOPO)
    s = AuthorizedSession(cred)
    pasta = os.environ["PASTA_SLA"]
    avisos = []

    ses = (ler_json(s, pasta, "_DASH_EXTRA.json") or {}).get("sessoes") or {}
    if ses.get("srm"):
        v = dt.datetime.strptime(ses["srm"], "%Y-%m-%d %H:%M")
        h = (v - agora).total_seconds() / 3600
        if h <= AVISO_H or ses.get("srm_ok") is False:
            avisos.append(("SRM (robô do SLA e do Backlog)", v, h, r"C:\GISELE\CODIGOS\NUVEM\github\atualizar_sessao.bat",
                           "Resolva o reCAPTCHA na janela que abrir e aperte ENTER. As próximas rodadas já usam o login novo."))

    hub = ler_json(s, pasta, "_HUB_DADOS.json") or {}
    if hub.get("manageExp"):
        v = dt.datetime.fromtimestamp(hub["manageExp"] / 1000, FUSO).replace(tzinfo=None)
        h = (v - agora).total_seconds() / 3600
        if h <= AVISO_H:
            avisos.append(("Express / manage (Painel HUB e pré-alerta de carga)", v, h, r"C:\GISELE\CODIGOS\HUB\atualizar_sessao_manage.bat",
                           "Entre no sistema na janela que abrir; ela salva e envia sozinha quando a tela inicial abrir."))

    if not avisos:
        (AQUI / "sem_novidade.txt").write_text("nada a avisar", encoding="utf-8")
        print("Logins em dia: nada a avisar.")
        return
    t = "*🔐 HORA DE RENOVAR O LOGIN DOS SISTEMAS*\n\n"
    for nome, v, h, bat, dica in avisos:
        quando = "*JÁ VENCEU*" if h <= 0 else f"vence {v:%d/%m às %H:%M} (faltam *{h:.0f} h*)"
        t += f"🔑 *{nome}*: {quando}\n➜ No notebook, dois cliques em:\n{bat}\n{dica}\n\n"
    t += "Se o login vencer, os robôs param de atualizar as dashes e as mensagens das bases."
    (AQUI / "mensagens.json").write_text(json.dumps([{"base": "SENHAS", "uf": "", "grupo": "", "link": "", "texto": t}], ensure_ascii=False), encoding="utf-8")
    print(f"{len(avisos)} aviso(s) de login")


if __name__ == "__main__":
    main()
