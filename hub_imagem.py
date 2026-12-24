# -*- coding: utf-8 -*-
"""
hub_imagem.py - 24/12 (pedido da Gisele): uma IMAGEM por estado com o resumo do HUB do dia.

Fontes (SOMENTE LEITURA, pasta do SLA no Drive):
  _HUB_DADOS.json  Painel de Estoque HUB do Express (recebido, expedido, estoque, +48h, giro, tempo médio, idade), por HUB
  _HUB_FIFO.json   pacotes parados nos HUBs por base de destino (FEFO = prazo do cliente, FIFO = chegada no HUB)
AC e RO não têm estoque de HUB próprio: a imagem mostra só os pacotes deles que estão nos HUBs da regional.

Uso local:  python hub_imagem.py PASTA_SAIDA [arquivo_HUB_DADOS arquivo_HUB_FIFO]
"""
import datetime as dt
import json
import os
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

from PIL import Image, ImageDraw, ImageFont

ESTADOS = {"GO": ("GO-74", "Goiás"), "DF": ("DF-71", "Distrito Federal"), "MT": ("MT-78", "Mato Grosso"), "MS": ("MS-79", "Mato Grosso do Sul"),
           "TO": ("TO-77", "Tocantins"), "RO": (None, "Rondônia"), "AC": (None, "Acre")}
FUSO = ZoneInfo("America/Sao_Paulo")
MAX_IDADE_H = 8      # com dados mais velhos que isso não manda (a falha vai no e-mail do robô)
L, M = 1080, 40
AZUL, CINZA, TXT, LINHA = "#1E3A8A", "#64748B", "#0F172A", "#E2E8F0"
VERM, LARA, VERDE = "#DC2626", "#EA580C", "#059669"
IDADE = [("até 24h", "inventoryLe24hCount", "#10B981"), ("24–48h", "inventory24To48hCount", "#F59E0B"), ("48–72h", "inventory48To72hCount", "#F97316"),
         ("3–7 dias", "inventory3To7dCount", "#EF4444"), ("+7 dias", "inventoryGt7dCount", "#7F1D1D")]


def fonte(tam, negrito=False):
    for p in (("segoeuib.ttf" if negrito else "segoeui.ttf"), f"/usr/share/fonts/truetype/dejavu/DejaVuSans{'-Bold' if negrito else ''}.ttf",
              f"/usr/share/fonts/truetype/liberation/LiberationSans-{'Bold' if negrito else 'Regular'}.ttf"):
        try:
            return ImageFont.truetype(p, tam)
        except OSError:
            continue
    raise SystemExit("nenhuma fonte encontrada")


def num(v):
    return f"{int(float(v or 0)):,}".replace(",", ".")


def tempo(h):
    if h is None:
        return "–"
    return f"{int(h // 24)}d {int(h % 24)}h" if h >= 48 else f"{round(h)}h"


def dec(v, un):
    return "–" if v in (None, "", "--") else f"{float(v):.1f}".replace(".", ",") + un


def giro(v):
    if v not in (None, "", "--") and float(v) < 0.1:
        return "< 0,1 dia"
    return dec(v, " dia" if float(v or 0) < 2 else " dias")


def tabela(fifo):
    c = fifo["resumo"]["c"]
    return [dict(zip(c, l)) for l in fifo["resumo"]["d"]]


def por_base(linhas, uf):
    """Soma as linhas (HUB x base) de cada base do estado. FEFO: mais urgentes primeiro; empate: a mais antiga (FIFO)."""
    out = {}
    for r in linhas:
        if r["uf"] != uf or r["base"] == "SEM BASE":
            continue
        b = out.setdefault(r["base"], {"base": r["base"], "total": 0, "vencido": 0, "hoje": 0, "acima_24h": 0, "acima_48h": 0, "horas_max": 0})
        for k in ("total", "vencido", "hoje", "acima_24h", "acima_48h"):
            b[k] += r.get(k) or 0
        b["horas_max"] = max(b["horas_max"], r.get("horas_max") or 0)
    return sorted(out.values(), key=lambda b: (-(b["vencido"] + b["hoje"]), -b["horas_max"]))


def _data(txt, fmt="%d/%m/%Y %H:%M"):
    try:
        return dt.datetime.strptime(str(txt)[:19 if "%S" in fmt else 16], fmt)
    except ValueError:
        return None


def chegando(fifo, hub):
    """Caminhões lacrados a caminho do HUB, somados por origem (a previsão é o lacre + o tempo médio da rota)."""
    q = fifo.get("chegando") or {}
    ref = _data(fifo["gerado"])
    out = {}
    for l in q.get("d") or []:
        r = dict(zip(q["c"], l))
        if r["hub"] != hub:
            continue
        o = out.setdefault(r["origem"], {"origem": r["origem"], "cam": set(), "total": 0, "vencido": 0, "hoje": 0, "prev": [], "em12": 0})
        o["cam"].add((r["placa"], r["saiu"]) if r["placa"] == "sem placa" else r["placa"])
        for k in ("total", "vencido", "hoje"):
            o[k] += r[k] or 0
        pv = _data(r["previsao"], "%Y-%m-%d %H:%M") if r["previsao"] else None
        if pv:
            o["prev"].append(pv)
            o["em12"] += r["total"] if ref <= pv <= ref + dt.timedelta(hours=12) else 0
    for o in out.values():
        fut = sorted(x for x in o["prev"] if x >= ref)
        o["prox"] = fut[0].strftime("%d/%m %Hh%M") if fut else "atrasado" if o["prev"] else "sem previsão"
    return sorted(out.values(), key=lambda o: -o["total"])


def ontem(fifo, hub):
    """Pacotes que saíram do HUB ontem, pelos caminhões lacrados (o painel do sistema só dá o dia de hoje por HUB)."""
    q, d = fifo.get("ritmo") or {}, _data(fifo["gerado"])
    dia = (d - dt.timedelta(days=1)).strftime("%Y-%m-%d")
    return sum(r["saida"] or 0 for r in (dict(zip(q["c"], l)) for l in q.get("d") or []) if r["hub"] == hub and r["dia"] == dia)


def hora_sistema(dados):
    x = _data(dados["hub"].get("updateTime"), "%Y-%m-%d %H:%M:%S")
    return x.strftime("%d/%m %H:%M") if x else "?"


def resumo(dados, fifo, destino):
    """Imagem 1: todos os HUBs da regional lado a lado + total."""
    det = {x.get("hubName"): x for x in dados["hub"]["hubStockDetail"]}
    lin = [(uf, hub, det[hub]) for uf, (hub, _) in ESTADOS.items() if hub and hub in det]
    alt = 120 + 70 + 56 + 62 * (len(lin) + 1) + 80
    im = Image.new("RGB", (L, alt), "#F8FAFC")
    d = ImageDraw.Draw(im)
    d.rectangle((0, 0, L, 120), fill=AZUL)
    d.text((M, 22), "HUBs da Regional Centro-Oeste", font=fonte(40, True), fill="white")
    d.text((M, 76), f"Estoque do sistema: {hora_sistema(dados)}  ·  Chegando: {fifo['gerado'][:5]} {fifo['gerado'][11:]}", font=fonte(23), fill="#BFDBFE")
    cols = [("HUB", M + 14, "la"), ("Recebido", 330, "ra"), ("Expedido", 465, "ra"), ("Estoque", 600, "ra"), ("+48h", 770, "ra"), ("T. médio", 895, "ra"), ("Chegando", L - M - 14, "ra")]
    y = 150
    d.rectangle((M, y, L - M, y + 56), fill="#E0E7FF")
    for r, x, a in cols:
        d.text((x, y + 15), r, font=fonte(22, True), fill=AZUL, anchor=a)
    y += 56
    n = lambda h, k: int(float(h.get(k) or 0))
    linhas = [(f"{uf} · {hub}", n(h, "inboundTicketCount"), n(h, "outboundTicketCount"), n(h, "currentTicketCount"), n(h, "inventoryAgingCount"),
               dec(h.get("avgInventoryHours"), " h"), sum(o["total"] for o in chegando(fifo, hub))) for uf, hub, h in lin]
    linhas.append(("TOTAL", *(sum(l[i] for l in linhas) for i in range(1, 5)), "", sum(l[6] for l in linhas)))
    for l in linhas:
        neg = l[0] == "TOTAL"
        p = l[4] / l[3] * 100 if l[3] else 0
        d.rectangle((M, y, L - M, y + 62), fill="#F1F5F9" if neg else "white")
        d.line((M, y + 62, L - M, y + 62), fill=LINHA)
        for (v, cor), (_, x, a) in zip([(l[0], TXT), (num(l[1]), "#4F46E5"), (num(l[2]), VERDE), (num(l[3]), "#B45309"),
                                        (f"{num(l[4])} · {p:.0f}%", VERM if p >= 20 else LARA if p >= 5 else VERDE), (l[5], TXT), (num(l[6]), "#2563EB")], cols):
            d.text((x, y + 17), v, font=fonte(24, neg or a == "la"), fill=cor, anchor=a)
        y += 62
    d.text((M, y + 18), "Recebido e expedido = hoje. Chegando = lacrado em caminhão a caminho do HUB.", font=fonte(19), fill=CINZA)
    im.save(destino, optimize=True)


def desenhar(uf, dados, fifo, destino):
    hub, nome = ESTADOS[uf]
    h = next((x for x in dados["hub"]["hubStockDetail"] if x.get("hubName") == hub), None) if hub else None
    lin = tabela(fifo)
    bases = por_base(lin, uf)
    if not h and not bases:
        return None
    vem = chegando(fifo, hub) if h else []
    alt = 150 + (560 if h else 0) + (230 + 46 * min(len(vem), 9) if h else 0) + 130 + 46 * (len(bases) + 2) + 90
    im = Image.new("RGB", (L, alt), "#F8FAFC")
    d = ImageDraw.Draw(im)

    def t(x, y, s, tam, cor=TXT, neg=False, anc="la"):
        d.text((x, y), s, font=fonte(tam, neg), fill=cor, anchor=anc)

    d.rectangle((0, 0, L, 120), fill=AZUL)
    t(M, 22, f"HUB {hub} · {nome}" if hub else f"{nome} · pacotes nos HUBs", 40, "white", True)
    t(M, 76, f"Estoque do sistema: {hora_sistema(dados)}  ·  Bases e chegando: {fifo['gerado'][:5]} {fifo['gerado'][11:]}" if h
      else f"Atualizado {fifo['gerado']}", 23, "#BFDBFE")
    y = 145
    if h:
        est, velho = int(h["currentTicketCount"] or 0), int(h["inventoryAgingCount"] or 0)
        p48 = velho / est * 100 if est else 0
        cards = [("Recebido hoje", num(h["inboundTicketCount"]), "#4F46E5"), ("Expedido hoje", num(h["outboundTicketCount"]), VERDE),
                 ("Estoque agora", num(est), "#B45309"), ("Parado há +48h", f"{num(velho)} · {p48:.0f}%", VERM if p48 >= 20 else LARA if p48 >= 5 else VERDE),
                 ("Giro do estoque", giro(h.get("stockTurnoverDays")), TXT),
                 ("Tempo médio no HUB", dec(h.get("avgInventoryHours"), " h"), TXT)]
        lc = (L - 2 * M - 40) // 3
        for i, (rot, val, cor) in enumerate(cards):
            x, yy = M + (i % 3) * (lc + 20), y + (i // 3) * 130
            d.rounded_rectangle((x, yy, x + lc, yy + 112), 14, fill="white", outline=LINHA, width=2)
            t(x + 20, yy + 14, rot, 23, CINZA)
            if rot == "Expedido hoje":
                t(x + lc - 16, yy + 16, f"ontem ≈ {num(ontem(fifo, hub))}", 19, CINZA, anc="ra")
            t(x + 20, yy + 48, val, 40, cor, True)
        y += 275
        t(M, y, "Idade do estoque", 26, TXT, True)
        y += 42
        x, larg = M, L - 2 * M
        vals = [int(h.get(k) or 0) for _, k, _ in IDADE]
        soma = sum(vals) or 1
        for (_, _, cor), v in zip(IDADE, vals):
            w = larg * v / soma
            if w >= 1:
                d.rectangle((x, y, x + w, y + 38), fill=cor)
                if w > 66:
                    t(x + w / 2, y + 19, f"{v / soma * 100:.0f}%", 21, "white", True, "mm")
            x += w
        y += 50
        for i, ((rot, _, cor), v) in enumerate(zip(IDADE, vals)):
            xx = M + i * (larg // 5)
            d.ellipse((xx, y + 7, xx + 14, y + 21), fill=cor)
            t(xx + 21, y, rot, 20, CINZA)
            t(xx + 21, y + 25, num(v), 23, TXT, True)
        y += 82
        # ---- chegando no HUB
        t(M, y, f"Chegando no {hub}", 26, TXT, True)
        n_cam, n_pac, n12 = sum(len(o["cam"]) for o in vem), sum(o["total"] for o in vem), sum(o["em12"] for o in vem)
        t(M, y + 36, f"{num(n_pac)} pacotes em {n_cam} caminhões  ·  previstos para as próximas 12h: {num(n12)}" if vem else "Nenhum caminhão lacrado a caminho agora.", 22, CINZA)
        y += 76
        if vem:
            cc = [("Origem", M + 14, "la"), ("Caminhões", 400, "ra"), ("Pacotes", 540, "ra"), ("Já vencidos", 710, "ra"), ("Vence hoje", 860, "ra"), ("Próxima", L - M - 14, "ra")]
            d.rectangle((M, y, L - M, y + 46), fill="#DBEAFE")
            for rot, x, a in cc:
                t(x, y + 11, rot, 21, AZUL, True, a)
            y += 46
            mostra = vem[:8]
            if len(vem) > 8:
                r = vem[8:]
                mostra = mostra + [{"origem": f"Outras {len(r)} origens", "cam": [c for o in r for c in o["cam"]], "prox": "", **{k: sum(o[k] for o in r) for k in ("total", "vencido", "hoje")}}]
            for o in mostra:
                d.rectangle((M, y, L - M, y + 46), fill="white")
                d.line((M, y + 46, L - M, y + 46), fill=LINHA)
                for (v, cor), (_, x, a) in zip([(o["origem"], TXT), (str(len(o["cam"])), TXT), (num(o["total"]), TXT), (num(o["vencido"]), VERM if o["vencido"] else CINZA),
                                                (num(o["hoje"]), LARA if o["hoje"] else CINZA), (o["prox"], VERM if o["prox"] == "atrasado" else TXT)], cc):
                    t(x, y + 9, v, 22, cor, a == "la", a)
                y += 46
        y += 32
    # ---- por base
    t(M, y, f"Bases de {uf}: pacotes parados nos HUBs", 26, TXT, True)
    onde = {}
    for r in lin:
        if r["uf"] == uf and r["base"] != "SEM BASE":
            onde[r["hub"]] = onde.get(r["hub"], 0) + r["total"]
    t(M, y + 36, "Onde estão: " + " · ".join(f"{k} {num(v)}" for k, v in sorted(onde.items(), key=lambda z: -z[1])[:5]) + "   |   Ordem: mais urgentes primeiro", 20, CINZA)
    y += 76
    cols = [("Base", M + 14, "la"), ("No HUB", 390, "ra"), ("Vencidos", 525, "ra"), ("Vence hoje", 670, "ra"), ("+24h", 780, "ra"), ("+48h", 890, "ra"), ("Mais antigo", L - M - 14, "ra")]
    d.rectangle((M, y, L - M, y + 46), fill="#E0E7FF")
    for rot, x, a in cols:
        t(x, y + 11, rot, 21, AZUL, True, a)
    y += 46
    tot = {k: sum(b[k] for b in bases) for k in ("total", "vencido", "hoje", "acima_24h", "acima_48h")}
    tot.update(base="TOTAL", horas_max=max((b["horas_max"] for b in bases), default=0))
    for i, b in enumerate([tot] + bases):
        n = i == 0
        d.rectangle((M, y, L - M, y + 46), fill="#F1F5F9" if n else "white")
        d.line((M, y + 46, L - M, y + 46), fill=LINHA)
        vals = [(b["base"], TXT), (num(b["total"]), TXT), (num(b["vencido"]), VERM if b["vencido"] else CINZA), (num(b["hoje"]), LARA if b["hoje"] else CINZA),
                (num(b["acima_24h"]), TXT), (num(b["acima_48h"]), VERM if b["acima_48h"] else CINZA), (tempo(b["horas_max"]), VERM if b["horas_max"] > 48 else TXT)]
        for (v, cor), (_, x, a) in zip(vals, cols):
            t(x, y + 9, v, 22, cor, n or a == "la", a)
        y += 46
    t(M, y + 16, "Vencidos e vence hoje = prazo do cliente (FEFO). Mais antigo = chegada no HUB (FIFO).", 19, CINZA)
    im = im.crop((0, 0, L, min(alt, int(y + 60))))
    im.save(destino, optimize=True)
    return destino


def envio(dados, fifo, pasta):
    """Imagens + mensagens.json para o enviar.mjs (MODO=hub). Grupo no segredo HUB_GRUPO (o log do repositório é público)."""
    agora = dt.datetime.now(FUSO).replace(tzinfo=None)
    h_fifo = (agora - _data(fifo.get("gerado") or "")).total_seconds() / 3600 if _data(fifo.get("gerado") or "") else 999
    h_hub = (agora - _data(dados.get("gerado") or "")).total_seconds() / 3600 if _data(dados.get("gerado") or "") else 999
    print(f"idade dos dados: estoque {h_hub:.1f} h · bases {h_fifo:.1f} h")
    if max(h_fifo, h_hub) > MAX_IDADE_H:
        sys.exit("dados antigos demais (login do Express vencido?): NADA foi enviado")
    aviso = f"\n⚠️ Bases e chegando são das {fifo['gerado'][11:]}." if h_fifo > 3 else ""
    msgs = []

    def item(base, arq, texto):
        msgs.append({"base": base, "uf": "", "grupo": os.environ.get("HUB_GRUPO", "").strip(), "link": "", "texto": texto, "imagem": str(arq)})
    arq = pasta / "HUB_RESUMO.png"
    resumo(dados, fifo, arq)
    item("RESUMO", arq, f"📦 *HUBs CENTRO-OESTE · {agora.strftime('%d/%m %Hh%M')}*\nRecebido, expedido, estoque e o que está chegando. Na sequência, o detalhe de cada estado.{aviso}")
    for uf, (hub, nome) in ESTADOS.items():
        arq = pasta / f"HUB_{uf}.png"
        if desenhar(uf, dados, fifo, arq):
            item(uf, arq, f"📍 *{nome}*" + (f" · HUB {hub}" if hub else ""))
    if not msgs[0]["grupo"] and not os.environ.get("GRUPO_TESTE"):
        sys.exit("segredo HUB_GRUPO vazio")
    Path("mensagens.json").write_text(json.dumps(msgs, ensure_ascii=False), encoding="utf-8")
    print(f"imagens: {len(msgs)}")


def main():
    saida = Path(sys.argv[1] if len(sys.argv) > 1 else "hub_img")
    saida.mkdir(parents=True, exist_ok=True)
    if len(sys.argv) > 3:   # teste local com arquivos já baixados
        dados, fifo = (json.load(open(a, encoding="utf-8")) for a in sys.argv[2:4])
        resumo(dados, fifo, saida / "HUB_RESUMO.png")
        for uf in ESTADOS:
            print(uf, "ok" if desenhar(uf, dados, fifo, saida / f"HUB_{uf}.png") else "sem dados")
        return
    from google.auth.transport.requests import AuthorizedSession
    from google.oauth2 import service_account
    import ler_matriz as lm
    from plano import ler_json
    s = AuthorizedSession(service_account.Credentials.from_service_account_file(os.environ["DRIVE_TOKEN"], scopes=lm.ESCOPO))
    dados, fifo = (ler_json(s, os.environ["PASTA_SLA"], n) for n in ("_HUB_DADOS.json", "_HUB_FIFO.json"))
    envio(dados, fifo, saida)


if __name__ == "__main__":
    main()
