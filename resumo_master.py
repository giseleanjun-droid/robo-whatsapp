# -*- coding: utf-8 -*-
"""
resumo_master.py - mensagens das 8h com os dados da DASH MASTER (02/01/2027, pedido da gestora).

  geral(F)   -> DIRETORIA e GERENTE: a regional inteira, do resultado aos problemas
  gestora(F) -> GESTORA: GO, DF e TO, com o que foi bom, o que foi ruim e onde atuar hoje

Fontes (SOMENTE LEITURA, na pasta do SLA): _DASH_EXTRA.json, _DASH_MASTER.json, _DASH_DIRETOR.json e _EVOLUCAO_MENSAL_DADOS.
Cada bloco que faltar some da mensagem; sem SLA e backlog, não monta. Nada de dados aqui no código (repositório público).
"""
import calendar
import datetime as dt
from concurrent.futures import ThreadPoolExecutor
from zoneinfo import ZoneInfo

import pandas as pd

import diretoria as dr

META, ATENCAO = 95.0, 85.0
UFS = ["GO", "DF", "TO", "MT", "MS", "RO", "AC"]
NOME = {"GO": "Goiás", "DF": "Distrito Federal", "TO": "Tocantins"}
GR = {1: "HUB e transporte", 2: "HUB e transporte", 3: "HUB e transporte", 4: "HUB e transporte", 6: "HUB e transporte", 5: "Perda", 7: "Cliente ou endereço",
      8: "Base", 9: "Base", 11: "Base", 10: "Motorista", 0: "Outros"}
_n, _p, _r, _pct, _uf, SEM, MES = dr._n, dr._p, dr._r, dr._pct, dr._uf, dr.SEM, dr.MES
bola = lambda v: "⚪" if v is None else "🟢" if v >= META else "🟡" if v >= ATENCAO else "🔴"
lista = lambda L: ", ".join(L)
E_HUB = lambda b: "-W-" not in str(b) or "-W-H" in str(b)


def _dif(d, bom_sobe=True):
    if d is None or abs(d) < .05:
        return ""
    return f"{'▲' if d > 0 else '▼'} {abs(d):.1f} pp".replace(".", ",")


def fontes(s, pasta):
    """Baixa tudo uma vez só (serve para as duas mensagens)."""
    eid = dr._arquivo(s, pasta, "_EVOLUCAO_MENSAL_DADOS", planilha=True)
    if not eid:
        raise RuntimeError("_EVOLUCAO_MENSAL_DADOS não encontrado")
    with ThreadPoolExecutor(3) as t:
        ab = [t.submit(dr._aba, s, eid, n) for n in ("DIARIO", "CAUSAS", "PERDAS")]
        js = [t.submit(dr._json, s, pasta, n) for n in ("_DASH_EXTRA.json", "_DASH_MASTER.json", "_DASH_DIRETOR.json", "_DASH_BACKLOG_HIST.json")]
        diario, causas, perdas = (x.result() for x in ab)
        X, M, D, H = (x.result() for x in js)
    link = ""
    fid = dr._arquivo(s, pasta, "_LINK_DASH_MASTER.txt", planilha=False)
    if fid:
        r = s.get(f"https://www.googleapis.com/drive/v3/files/{fid}", params={"alt": "media", "supportsAllDrives": "true"}, timeout=60)
        link = r.text.strip() if r.ok and r.text.strip().startswith("https://script.google.com/") else ""
    if not X:
        raise RuntimeError("_DASH_EXTRA.json não encontrado")
    return preparar(X, M or {}, D or {}, diario, causas, perdas, link, H=H or {})


def preparar(X, M, D, diario, causas, perdas, link="", agora=None, H=None):
    agora = agora or dt.datetime.now(ZoneInfo("America/Sao_Paulo"))
    hoje = agora.date()
    F = {"X": X, "M": M, "D": D, "link": link, "hoje": hoje, "ontem": hoje - dt.timedelta(days=1)}
    # a mensagem é da manhã: a rodada do robô tem de ser de hoje, senão os números seriam velhos
    if str(X.get("bl_ref", ""))[:5] != f"{hoje:%d/%m}":
        raise RuntimeError(f"dados de {str(X.get('bl_ref', ''))[:5]}, não de hoje")
    for t in (diario, causas, perdas):
        t["UF"] = [_uf(b, u) for b, u in zip(t["base"], t["uf"])]
    d = diario.copy()
    d["data"] = pd.to_datetime(dict(year=d["ano"], month=d["mes"], day=d["dia"]), errors="coerce").dt.date
    cols = ["pacotes", "no_prazo", "pacotes_base", "no_prazo_base", "chegou_vencido", "recebidos", "entregues"]
    d[cols] = d[cols].apply(pd.to_numeric, errors="coerce").fillna(0)
    F["d"] = d[(d["data"] < hoje) & (d["data"] >= hoje - dt.timedelta(days=62))]
    on = F["ontem"]
    F["ini"] = on.replace(day=1)
    F["rot_mes"] = f"{MES[on.month]} (fechado)" if hoje.day == 1 else f"{MES[on.month]} até ontem"
    # o mesmo backlog que a Dash Master mostra (foto da dash de Backlog); se ela não for de hoje, o do robô
    dia = D.get("dia") or {}
    igual = bool(dia.get("bl")) and str((D.get("fontes") or {}).get("bl", ""))[:5] == f"{hoje:%d/%m}"
    F["bl_ref"] = D["fontes"]["bl"] if igual else X.get("bl_ref", "")
    b = pd.DataFrame(dia["bl"], columns=dia["blc"][:len(dia["bl"][0])]).assign(uf="") if igual else dr._tab(X.get("bl"))
    F["quase"] = pd.DataFrame(dia.get("quase") or [], columns=["base", "qtd", "valor"]).assign(uf="") if igual else dr._tab(X.get("quase_perda"))
    if b.empty or F["d"].empty:
        raise RuntimeError("sem backlog ou sem SLA")
    b["UF"] = [_uf(x, u) for x, u in zip(b["base"], b["uf"])]
    num = [c for c in b.columns if c not in ("uf", "base", "UF")]
    b[num] = b[num].apply(pd.to_numeric, errors="coerce").fillna(0)
    F["bl"] = b
    # variação do backlog: fim do dia de ontem contra fim do dia anterior (de manhã contra a noite subiria sempre)
    F["var"] = pd.DataFrame()
    dd = (H or {}).get("dias") or {}
    a1, a0 = dd.get(on.isoformat()), dd.get((on - dt.timedelta(days=1)).isoformat())
    if a1 and a0:
        iv = H["cols"].index("vencidos")
        F["var"] = pd.DataFrame([(_uf(k), a1[k][0] - a0[k][0], a1[k][iv] - a0[k][iv]) for k in a1 if k in a0], columns=["UF", "t", "v"])
    # causas e perdas: do mês de ontem; se o mês mal começou, do anterior (e a mensagem diz qual)
    mes_ant = (F["ini"] - dt.timedelta(days=1))
    for k, t, v, minimo in (("cau", causas, "pacotes", 5000), ("per", perdas, "valor", 1)):
        t = t.copy(); t[v] = pd.to_numeric(t[v], errors="coerce").fillna(0)
        q = t[(t["ano"] == on.year) & (t["mes"] == on.month)]
        m = on.month
        if q[v].sum() < minimo:
            q, m = t[(t["ano"] == mes_ant.year) & (t["mes"] == mes_ant.month)], mes_ant.month
        F[k], F[k + "_mes"] = q, MES[m]
    return F


def _sla(d, ini, fim):
    q = d[(d["data"] >= ini) & (d["data"] <= fim)][["pacotes", "no_prazo", "pacotes_base", "no_prazo_base", "chegou_vencido", "recebidos", "entregues"]].sum()
    return {"A": _pct(q.no_prazo, q.pacotes), "B": _pct(q.no_prazo_base, q.pacotes_base), **q.to_dict()}


def _resumo(F, ufs):
    d = F["d"][F["d"]["UF"].isin(ufs)]
    on = F["ontem"]
    sp = on - dt.timedelta(days=7)
    o, s, m = _sla(d, on, on), _sla(d, sp, sp), _sla(d, F["ini"], on)
    u = d[(d["data"] < on) & (d["data"] >= sp)].groupby("data")["entregues"].sum()
    parado = bool(len(u)) and o["entregues"] < .25 * u.mean()   # domingo ou feriado: quase não houve entrega
    b = F["bl"][F["bl"]["UF"].isin(ufs)]
    a = F["var"][F["var"]["UF"].isin(ufs)] if len(F["var"]) else None
    return {"o": o, "s": s, "m": m, "parado": parado, "bl": b[["total", "vencidos", "vence_hoje", "extravio"]].sum(),
            "dbl": None if a is None else a["t"].sum(), "dven": None if a is None else a["v"].sum()}


def _mais(v):
    return "" if v is None or abs(v) < 1 else f" ({'▲' if v > 0 else '▼'} {_n(abs(v))} ontem)"


def _linhas_sla(F, R, ufs):
    o, s, m, on = R["o"], R["s"], R["m"], F["ontem"]
    dia = f"{SEM[on.weekday()]} {on:%d/%m}"
    dA = o["A"] - s["A"] if o["A"] is not None and s["A"] is not None else None
    L = [f"*SLA Anjun* {bola(o['A'])} {_p(o['A'])} ontem ({dia}){' · ' + _dif(dA) + ' vs semana passada' if _dif(dA) else ''} · {_p(m['A'])} em {F['rot_mes']}"]
    L.append(f"*SLA Base* {bola(o['B'])} {_p(o['B'])} ontem · {_p(m['B'])} em {F['rot_mes']}")
    if R["parado"]:
        L.append("ℹ️ Ontem quase não houve entrega (domingo ou feriado). O SLA do dia sai mais baixo e não mede a operação.")
    return L


def _projecao(F, ufs):
    """Do dia 6 em diante: onde o mês fecha se seguir o ritmo dos últimos 7 dias, e o máximo que ainda dá para alcançar."""
    on = F["ontem"]
    if on.day < 5 or F["hoje"].day == 1:
        return []
    d = F["d"][F["d"]["UF"].isin(ufs)]
    m, u = _sla(d, F["ini"], on), _sla(d, on - dt.timedelta(days=6), on)
    falta = calendar.monthrange(on.year, on.month)[1] - on.day
    if not falta or not u["pacotes"]:
        return []
    vol = u["pacotes"] / 7 * falta
    pr, mx = _pct(m["no_prazo"] + u["A"] / 100 * vol, m["pacotes"] + vol), _pct(m["no_prazo"] + vol, m["pacotes"] + vol)
    return [f"🔮 No ritmo dos últimos 7 dias, o SLA Anjun fecha {MES[on.month]} em {_p(pr)}" + (f". A meta de {META:.0f}% já não é possível: o máximo é {_p(mx)}" if mx < META else "")]


def _acar(F, ufs):
    """Acareações abertas sem resposta da base: total, vencendo hoje ou vencidas, e por base."""
    A = (F["D"].get("acar") or F["X"].get("acar") or {}).get("ab") or []
    hs = F["hoje"].isoformat()
    ab = [x for x in A if _uf(x[0]) in ufs and not x[6]]
    u = pd.Series([x[0] for x in ab if str(x[5]) <= hs], dtype=object).value_counts()
    return len(ab), int(u.sum()), u


def _devol(F, ufs):
    L = [(x[0], x[9]) for x in (F["D"].get("devol") or {}).get("base") or [] if _uf(x[0]) in ufs and len(x) > 9]
    return sum(v for _, v in L), sorted(L, key=lambda x: -x[1])


def _quase(F, ufs):
    q = F["quase"]
    if q.empty:
        return 0, 0, []
    q = q.copy()
    q["UF"] = [_uf(x, u) for x, u in zip(q["base"], q["uf"])]
    q = q[q["UF"].isin(ufs)].copy(); q[["qtd", "valor"]] = q[["qtd", "valor"]].apply(pd.to_numeric, errors="coerce").fillna(0)
    return q["qtd"].sum(), q["valor"].sum(), q.sort_values("valor", ascending=False)[["base", "qtd", "valor"]].values.tolist()


def _hubs(F, ufs):
    H = F["M"].get("hub") or {}
    c = H.get("c") or []
    if not c:
        return []
    out = []
    for x in H.get("d") or []:
        r = dict(zip(c, x))
        if r["uf"] in ufs and (r.get("currentTicketCount") or 0) >= 100:
            velho = sum(r.get(k) or 0 for k in ("inventory48To72hCount", "inventory3To7dCount", "inventoryGt7dCount"))
            out.append((r["hub"], r["currentTicketCount"], velho, r.get("inventoryGt7dCount") or 0))
    return sorted(out, key=lambda x: -x[1])


def _pend_hub(F, ufs):
    """Expedidos ou recebidos no HUB cujo prazo acaba hoje: a base ainda não tem o pacote."""
    d = (F["M"].get("vencendo") or {}).get("d") or []
    hs = F["hoje"].isoformat()
    q = [x for x in d if _uf(x[1], x[2]) in ufs and str(x[5])[:10] == hs and x[3] in ("Expedido no hub", "Recebido no hub", "Coletado")]
    return pd.Series([x[1] for x in q], dtype=object).value_counts()


def _causas(F, ufs):
    c = F["cau"][F["cau"]["UF"].isin(ufs)]
    t = c["pacotes"].sum()
    if not t:
        return None
    g = c.assign(g=c["causa"].map(lambda k: GR.get(int(k), "Outros"))).groupby("g")["pacotes"].sum().sort_values(ascending=False) / t * 100
    k = c.groupby("causa")["pacotes"].sum().sort_values(ascending=False)
    top = lambda ks: c[c["causa"].isin(ks)].groupby("base")["pacotes"].sum().sort_values(ascending=False).head(3)
    return {"t": t, "g": g, "k": k, "top": top, "mes": F["cau_mes"]}


def _por_base(F, ufs, minimo=100):
    """SLA Base de ontem por base; em dia parado, o da última data com movimento normal."""
    d = F["d"][F["d"]["UF"].isin(ufs) & ~F["d"]["base"].map(E_HUB)]
    tot = d.groupby("data")[["pacotes_base", "entregues"]].sum()
    tot = tot[tot.index >= F["ontem"] - dt.timedelta(days=7)]
    if tot.empty or not tot["entregues"].max():
        return pd.DataFrame(), None
    bons = tot[tot["entregues"] >= .25 * tot["entregues"].mean()]
    bons = bons[bons["pacotes_base"] >= .25 * tot["pacotes_base"].mean()]
    if bons.empty:
        return pd.DataFrame(), None
    dia = max(bons.index)
    q = d[d["data"] == dia].groupby("base")[["pacotes_base", "no_prazo_base"]].sum()
    a = d[(d["data"] < dia) & (d["data"] >= dia - dt.timedelta(days=7))].groupby("base")[["pacotes_base", "no_prazo_base"]].sum()
    q["B"] = 100 * q["no_prazo_base"] / q["pacotes_base"]
    q["ant"] = (100 * a["no_prazo_base"] / a["pacotes_base"]).reindex(q.index)
    q["falhas"] = q["pacotes_base"] - q["no_prazo_base"]
    return q[q["pacotes_base"] >= minimo], dia


def _rodape(F):
    X = F["X"]
    return ["", f"_Dados: SLA {X.get('sla_ref', '')} · Backlog {F['bl_ref']}" + (f" · Express {F['M']['gerado'][:5]} {F['M']['gerado'][-5:]}" if F["M"].get("gerado") else "") + "_"]


def geral(F):
    """Diretoria e gerência: a regional inteira."""
    R = _resumo(F, UFS)
    L = [f"📊 *DASH MASTER · Regional Centro-Oeste* · {SEM[F['hoje'].weekday()]} {F['hoje']:%d/%m}"] + ([f"🔗 {F['link']}"] if F["link"] else []) + [""]
    L += _linhas_sla(F, R, UFS) + _projecao(F, UFS)
    bl = R["bl"]
    L.append(f"*Backlog* {_n(bl.total)}{_mais(R['dbl'])} · {_n(bl.vencidos)} vencidos ({_p(_pct(bl.vencidos, bl.total), 0)}) · {_n(bl.vence_hoje)} vencem hoje")
    p = F["per"].groupby("UF")["valor"].sum()
    L.append(f"*Perdas* de {F['per_mes']}: {_r(p.sum())}" + (f" · mais em {p.idxmax()} ({_r(p.max())})" if len(p) else ""))

    est = {u: _resumo(F, [u]) for u in UFS}
    L += ["", "🗺️ *Estados* (SLA Anjun · SLA Base, em " + F["rot_mes"] + ")"]
    for u in sorted(UFS, key=lambda u: -(est[u]["m"]["A"] or 0)):
        e = est[u]
        L.append(f"{bola(e['m']['A'])} {u} {_p(e['m']['A'])} · {_p(e['m']['B'])} · backlog {_n(e['bl'].total)}, {_n(e['bl'].vencidos)} vencidos")

    Q, dia = _por_base(F, UFS, 200)
    if len(Q):
        bons = Q[Q["B"] >= META].sort_values("B", ascending=False).head(3)
        sub = Q[(Q["B"] - Q["ant"]) >= 5].assign(g=lambda q: q["B"] - q["ant"]).sort_values("g", ascending=False).head(3)
        L += ["", f"✅ *O que foi bem* (SLA Base de {dia:%d/%m})"]
        if len(bons):
            L.append("• Melhores bases: " + lista([f"{b} {_p(x.B)}" for b, x in bons.iterrows()]))
        if len(sub):
            L.append("• Mais subiram contra a semana: " + lista([f"{b} +{x.g:.0f} pp" for b, x in sub.iterrows()]))
        if R["dven"] is not None and R["dven"] < 0:
            L.append(f"• O backlog vencido caiu {_n(-R['dven'])} durante o dia de ontem")
        if not len(bons) and not len(sub):
            L.append(f"• Nenhuma base grande chegou à meta de {META:.0f}%")

    L += ["", "🚨 *Os problemas, do maior para o menor*"]
    c, pr = _causas(F, UFS), []
    if c:
        k = c["k"]
        for ks, t, acao in (([1], "chegaram já vencidos na base", "Embarcar por data de prazo"), ([6], "chegaram com menos de 24h para entregar", "Adiantar a saída do HUB"),
                            ([2, 3], "venceram sem chegar na base", "Localizar no HUB e nos veículos"), ([8, 9, 11], "chegaram a tempo e a base atrasou", "Cobrar saída para rota"),
                            ([10], "saíram em rota e não foram entregues a tempo", "Acompanhar os motoristas")):
            v = k.reindex(ks).fillna(0).sum()
            if v:
                pr.append((v, f"{_n(v)} pacotes {t} ({100 * v / c['t']:.0f}% das falhas de {c['mes']}). Mais em {lista(list(c['top'](ks).index))}. ➡️ {acao}."))
    for i, (_, t) in enumerate(sorted(pr, key=lambda x: -x[0]), 1):
        L.append(f"{i}. {t}")
    if c:
        L.append("👤 De quem é a falha: " + " · ".join(f"{g} {v:.0f}%" for g, v in c["g"].items() if v >= 1))
    if len(Q):
        q = Q.assign(g=Q["ant"] - Q["B"]); q = q[q["g"] >= 10].sort_values("falhas", ascending=False).head(3)
        if len(q):
            L.append(f"📉 Despencaram em {dia:%d/%m}: " + lista([f"{b} {_p(x.B)} (vinha de {_p(x.ant)})" for b, x in q.iterrows()]))

    L += ["", "⏳ *Risco de hoje*"]
    v = F["bl"].sort_values("vence_hoje", ascending=False).head(3)
    L.append(f"• Vencem hoje na base: {_n(bl.vence_hoje)}. Mais em " + lista([f"{x.base} ({_n(x.vence_hoje)})" for x in v.itertuples()]))
    h = _pend_hub(F, UFS)
    if len(h):
        L.append(f"• Vencem hoje e ainda não chegaram na base: {_n(h.sum())}. Mais em " + lista([f"{b} ({_n(x)})" for b, x in h.head(3).items()]))
    n, val, q = _quase(F, UFS)
    if n:
        L.append(f"• Perto de virar perda: {_n(n)} pacotes, {_r(val)}. Mais em " + lista([f"{x[0]} ({_r(x[2])})" for x in q[:3]]))
    n, h0, u = _acar(F, UFS)
    if n:
        L.append(f"• Acareações sem resposta: {_n(n)}" + (f", {_n(h0)} com prazo até hoje ({lista([f'{b} {_n(x)}' for b, x in u.head(3).items()])})" if h0 else ""))
    n, q = _devol(F, UFS)
    if n:
        L.append(f"• A devolver nas bases: {_n(n)}. Mais em " + lista([f"{b} ({_n(x)})" for b, x in q[:3]]))

    H = _hubs(F, UFS)
    par = (F["M"].get("parados") or {}).get("geral")
    if H or par:
        L += ["", "🏭 *HUB e transporte*"]
        if H:
            L.append("• Estoque: " + " · ".join(f"{x[0]} {_n(x[1])} ({_n(x[2])} há +48h)" for x in H))
        if par:
            L.append(f"• Sem nenhum bipe há 3 dias ou mais: {_n(par['total'])} ({_n(par['hub'])} no HUB ou na estrada, {_n(par['base'])} nas bases)")
    return "\n".join(L + _rodape(F))


def gestora(F):
    """GO, DF e TO em detalhe: o que foi bom, o que foi ruim e onde atuar."""
    ufs = ["GO", "DF", "TO"]
    R = _resumo(F, ufs)
    bl = R["bl"]
    L = [f"☀️ *GO, DF e TO: onde atuar hoje* · {SEM[F['hoje'].weekday()]} {F['hoje']:%d/%m}"] + ([f"🔗 {F['link']}"] if F["link"] else []) + [""]
    L += _linhas_sla(F, R, ufs) + _projecao(F, ufs)
    L.append(f"*Backlog* {_n(bl.total)}{_mais(R['dbl'])} · {_n(bl.vencidos)} vencidos{_mais(R['dven'])} · {_n(bl.vence_hoje)} vencem hoje")

    # o primeiro de cada assunto, nos três estados
    B = F["bl"][F["bl"]["UF"].isin(ufs) & ~F["bl"]["base"].map(E_HUB)]
    P = []
    x = B.sort_values("vence_hoje", ascending=False).iloc[0]
    if x.vence_hoje:
        P.append(f"*{x.base}*: {_n(x.vence_hoje)} pacotes vencem hoje. Conferir se todos saíram para rota.")
    x = B.sort_values("vencidos", ascending=False).iloc[0]
    if x.vencidos:
        P.append(f"*{x.base}*: {_n(x.vencidos)} pacotes vencidos, o maior volume dos três estados. Pedir plano para zerar.")
    _, h0, u = _acar(F, ufs)
    if h0:
        P.append(f"*{u.index[0]}*: {_n(u.iloc[0])} acareações com prazo até hoje sem resposta. Sem resposta vira perda.")
    _, _, q = _quase(F, ufs)
    if q:
        P.append(f"*{q[0][0]}*: {_n(q[0][1])} pacotes perto de virar perda, {_r(q[0][2])}. Localizar ou baixar.")
    _, q = _devol(F, ufs)
    if q and q[0][1]:
        P.append(f"*{q[0][0]}*: {_n(q[0][1])} pacotes para devolver ao HUB. Marcar a retirada.")
    h = _pend_hub(F, ufs)
    if len(h) and h.iloc[0] >= 20:
        P.append(f"*HUB e transporte*: {_n(h.sum())} pacotes vencem hoje e não chegaram na base. Mais para {h.index[0]} ({_n(h.iloc[0])}).")
    L += ["", "🎯 *Comece por aqui*"] + [f"{i}. {t}" for i, t in enumerate(P, 1)]

    for u_ in ufs:
        r = _resumo(F, [u_]); b = B[B["UF"] == u_]; o, m = r["o"], r["m"]
        L += ["", "━━━━━━━━━━", f"📍 *{NOME[u_].upper()}*",
              f"Ontem: Anjun {bola(o['A'])} {_p(o['A'])} · Base {bola(o['B'])} {_p(o['B'])}", f"{F['rot_mes'].capitalize()}: Anjun {_p(m['A'])} · Base {_p(m['B'])}",
              f"Backlog {_n(r['bl'].total)}{_mais(r['dbl'])} · {_n(r['bl'].vencidos)} vencidos · {_n(r['bl'].vence_hoje)} vencem hoje"]
        Q, dia = _por_base(F, [u_], 50)
        bom, ruim = [], []
        if len(Q):
            t = Q[Q["B"] >= META].sort_values(["B", "pacotes_base"], ascending=False).head(4)
            if len(t):
                bom.append(f"SLA Base na meta em {dia:%d/%m}: " + lista([f"{k} {_p(x.B)}" for k, x in t.iterrows()]))
            t = Q.assign(g=Q["B"] - Q["ant"]); s = t[t["g"] >= 5].sort_values("g", ascending=False).head(3)
            if len(s):
                bom.append("Subiram contra a semana: " + lista([f"{k} +{x.g:.0f} pp" for k, x in s.iterrows()]))
            s = Q[Q["B"] < ATENCAO].sort_values("falhas", ascending=False).head(4)
            if len(s):
                ruim.append(f"SLA Base baixo em {dia:%d/%m}: " + lista([f"{k} {_p(x.B)} ({_n(x.falhas)} fora do prazo)" for k, x in s.iterrows()]))
            s = t[(t["g"] <= -10)].sort_values("g").head(3)
            if len(s):
                ruim.append("Caíram contra a semana: " + lista([f"{k} −{-x.g:.0f} pp" for k, x in s.iterrows()]))
        if r["dven"] is not None and r["dven"] < 0:
            bom.append(f"Backlog vencido caiu {_n(-r['dven'])} ontem")
        elif r["dven"] is not None and r["dven"] >= 1:
            ruim.append(f"Backlog vencido subiu {_n(r['dven'])} ontem")
        c = _causas(F, [u_])
        if c:
            ruim.append(f"De quem foram as falhas de {c['mes']}: " + " · ".join(f"{g} {v:.0f}%" for g, v in c["g"].head(4).items() if v >= 1))
        L += ["✅ *Bom*"] + [f"• {x}" for x in bom or ["Nenhuma base na meta nem subida forte"]] + ["🔴 *Ruim*"] + [f"• {x}" for x in ruim or ["Nada fora do normal"]] + ["📌 *Atuar hoje*"]
        top = lambda col, n=4: [f"{x.base} ({_n(getattr(x, col))})" for x in b.sort_values(col, ascending=False).head(n).itertuples() if getattr(x, col) > 0]
        if top("vence_hoje"):
            L.append("• Vencem hoje: " + lista(top("vence_hoje")))
        if top("vencidos"):
            L.append("• Mais vencidos: " + lista(top("vencidos")))
        if top("extravio", 3):
            L.append("• Há mais de 7 dias na base: " + lista(top("extravio", 3)))
        n, val, q = _quase(F, [u_])
        if n:
            L.append(f"• Perto de virar perda ({_r(val)}): " + lista([f"{x[0]} {_n(x[1])} pacotes" for x in q[:3]]))
        n, h0, u = _acar(F, [u_])
        if n:
            L.append(f"• Acareações sem resposta: {_n(n)}" + (f"; prazo até hoje: {lista([f'{k} {_n(v)}' for k, v in u.head(4).items()])}" if h0 else "; nenhuma com prazo até hoje"))
        n, q = _devol(F, [u_])
        if n:
            L.append("• Devolver ao HUB: " + lista([f"{k} ({_n(v)})" for k, v in q[:3] if v]))
        H, h = _hubs(F, [u_]), _pend_hub(F, [u_])
        if H or len(h):
            L.append("🏭 *HUB e transporte*")
            for x in H:
                L.append(f"• {x[0]}: {_n(x[1])} no estoque, {_n(x[2])} há +48h e {_n(x[3])} há +7 dias")
            if len(h):
                L.append(f"• Vencem hoje e não chegaram: {_n(h.sum())}. Mais para " + lista([f"{k} ({_n(v)})" for k, v in h.head(3).items()]))
    return "\n".join(L + _rodape(F))
