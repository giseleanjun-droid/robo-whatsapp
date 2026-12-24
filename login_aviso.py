# -*- coding: utf-8 -*-
"""
login_aviso.py - 24/12: e-mail para a Gisele quando o login do Express/SRM está para vencer (2 h e 30 min antes) ou venceu.

Quem chama é o atendimento (atender.mjs), que roda 24 h e sabe a hora de vencer. Aqui o login é lido DE NOVO do segredo:
se ela já renovou depois que a rodada do atendimento começou, não manda nada.
E-mail porque as mensagens do robô saem do próprio WhatsApp dela, e o celular não toca para mensagem própria.
Env: MANAGE_SESSAO (arquivo), FAIXA = 2h | 30min | venceu | teste, ALERTA_*.
"""
import base64
import datetime as dt
import json
import os
from zoneinfo import ZoneInfo

FUSO = ZoneInfo("America/Sao_Paulo")
LIMITE_MIN = {"2h": 130, "30min": 45}


def ler_token(arq):
    e = json.load(open(arq, encoding="utf-8"))
    return next(i["value"] for o in e.get("origins", []) for i in o.get("localStorage", [])
                if i.get("name") == "vue_admin_template_token-management" and i.get("value"))


def vence_em(token):
    p = token.split(".")[1]
    return dt.datetime.fromtimestamp(json.loads(base64.urlsafe_b64decode(p + "=" * (-len(p) % 4)))["exp"], FUSO)


def recusado(token):
    """True se o Express já não aceita o login (pode cair antes da hora, ex.: entrou em outro lugar)."""
    import requests
    r = requests.post("https://newmanage.anjunexpress.com/admin/returnCode/pageQuery", timeout=60,
                      json={"pageNumber": 1, "pageSize": 1, "params": {}},
                      headers={"token": token, "origin": "https://manage.anjunexpress.com", "referer": "https://manage.anjunexpress.com/"})
    return r.status_code in (401, 403) or r.json().get("code") in (401, 403)


def montar(faixa, vence, agora, caiu=False):
    """(assunto, corpo) ou None se não há o que avisar."""
    falta = (vence - agora).total_seconds() / 60
    hora = vence.strftime("%Hh%M de %d/%m")
    if faixa == "venceu":
        if falta > 0 and not caiu:
            return None
        assunto = "🔴 LOGIN VENCIDO: SRM e Express" if falta <= 0 else "🔴 LOGIN CAIU antes da hora: Express"
        texto = "O robô das etiquetas está guardando os pedidos na fila. Ele responde poucos minutos depois que você entrar."
    else:
        if faixa != "teste" and not 0 < falta <= LIMITE_MIN[faixa]:
            return None
        resta = f"{int(falta // 60)}h{int(falta % 60):02d}" if falta >= 60 else f"{int(falta)} min"
        assunto = f"{'🧪 TESTE · ' if faixa == 'teste' else '⏰ '}Login do SRM e Express vence em {resta} (às {hora})"
        texto = "Renove antes disso para as rotinas não pararem: etiquetas, evolução, devolução e acareações."
    return assunto, (f"{texto}\n\nVencimento: {hora}\n\nComo renovar: no notebook, abra ENTRAR_SRM_E_EXPRESS, entre nos dois sistemas "
                     "e resolva o reCAPTCHA. Vale por mais 12 horas.\n\nSe estiver dirigindo, pare primeiro num lugar seguro.")


def main():
    faixa = os.environ.get("FAIXA", "teste")
    tk = ler_token(os.environ["MANAGE_SESSAO"])
    vence, agora = vence_em(tk), dt.datetime.now(FUSO)
    m = montar(faixa, vence, agora, caiu=faixa == "venceu" and vence > agora and recusado(tk))
    if not m:
        print(f"{faixa}: login já renovado, nada a avisar")
        return
    from relatorio import mandar
    mandar(*m)
    print(f"{faixa}: aviso enviado")


if __name__ == "__main__":
    main()
