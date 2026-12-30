# -*- coding: utf-8 -*-
"""
torre.py - TORRE DE CONTROLE por base (29/12, pedido da Gisele): só GO e DF.

Usa _EXPRESS_BASES.json (tudo o que está na mão das bases, AJ por AJ, gravado pelo robô do HUB a partir da exportação do Express).
Às 9h, 12h, 15h e 18h, sempre completa (29/12, Gisele: "sempre mantenha a longa"): resumo + lista (vence hoje, depois os vencidos mais
antigos), com o que saiu da lista desde o envio anterior. A 1ª mensagem marca todos do grupo (@todos). Entram na cobrança: vencidos e os que vencem hoje. Perda confirmada e roubo ficam fora (não há o que entregar).
29/12 (caso GO-W-D037): cada base é cobrada pelo que ELA bipou por último, não pelo destino. O que está em outra base vai para a outra base;
HUB, transporte e interceptado saem da cobrança e aparecem só como informação para a base de destino.
30/12 (Gisele: "Pode separar"): com motorista, no piso e para devolver aparecem separados. "Para devolver" = de outra base, interceptado,
avariado/ciclo excedido ou que a base diz não ser dela, em qualquer prazo; quem saiu em rota não entra.
A lista é limitada (bases grandes passam de 2.000 AJ); a completa fica na planilha da base, cujo link vai na mensagem.

Variáveis: DRIVE_TOKEN, PASTA_SLA, TURNO (AAAA-MM-DD_HHh ou AAAA-MM-DD-HHhMM), SO_BASES, GRUPO_TESTE (no teste aceita dado de até 12 h).
Entrada/saída opcional: torre_estado.json (AJ do envio anterior, só como código embaralhado) -> torre_novo.json.
Saída: mensagens.json. O log mostra só código de base e contagens.
"""
import datetime as dt
import hashlib
import hmac
import json
import os
import re
from pathlib import Path

import ler_matriz as lm
import raiox as R

AQUI = Path(__file__).resolve().parent
ARQ = "_EXPRESS_BASES.json"
PASTA_BASES = "PLANILHAS DAS BASES (SLA + BACKLOG)"
IDADE_MAX = 150          # minutos: dado mais velho que isso não é "agora"
COTA = {"hoje": 50, "rota": 50, "base": 40, "dev": 30, "anom": 20}      # AJ por seção na lista completa (a sobra passa para as outras)
SEC = {"hoje": "🟡 *VENCEM HOJE*", "rota": "🏍️ *VENCIDOS COM MOTORISTA*", "base": "🏢 *VENCIDOS NO PISO DA BASE*", "dev": "🔄 *DEVOLVER AO HUB (não entregar)*", "anom": "⚠️ *VENCIDOS COM ANOMALIA*"}
fn, pl = R.fn, R.pl


def devolver(s, fora, f):
    """Motivo para devolver ao HUB, ou ''."""
    if s == 9:
        return ""
    if re.search("intercept", f, re.I):
        return "Interceptado"
    if fora == "base":
        return "É de outra base"
    return f if s == 11 and re.search("não pertence|retorno|ciclo", f, re.I) else ""


def expandir(ds):
    """Status do Express: 8 recebido na base, 9 em rota, 11 com problema, 29 armazenado. p = dias desde o prazo (positivo = vencido)."""
    C, D = ds["col"], ds["dic"]
    out = []

    def local(i, s, destino):
        """(base cobrada, motivo de estar fora do destino). Arquivo antigo, sem o último local: vale o destino."""
        x = D["r"][C["r"][i]] if "r" in C else ""
        if not x or x == destino:
            return destino, ""
        if re.match(r"^[A-Z]{2}-W-(?!H)", x):
            return x, "base"
        if s == 9:                       # em rota é sempre com a base, mesmo que o último registro seja de outro ponto
            return destino, ""
        return "", "inter" if x == "INTERCEPTADO" else "hub"
    for i in range(ds["n"]):
        f = D["f"][C["f"][i]]
        s, destino = C["s"][i], D["b"][C["b"][i]]
        b, fora = local(i, s, destino)
        out.append({"w": C["w"][i], "b": b, "d": destino, "fora": fora, "s": s, "p": C["p"][i], "m": D["m"][C["m"][i]], "t": D["t"][C["t"][i]] if s == 9 else "",
                    "f": f, "dev": devolver(s, fora, f), "onde": "rota" if s == 9 else "anom" if s == 11 else "base", "perda": s == 11 and bool(re.match(r"perda confirmada|pacote roubado", f, re.I))})
    return out


def atencao(rows):
    return [r for r in rows if not r["perda"] and r["p"] is not None and (r["p"] >= 0 or r["dev"])]


def secao(r):
    return "dev" if r["dev"] else "hoje" if r["p"] == 0 else r["onde"]


def escolher(rows, cota):
    """Até a cota de cada seção, os mais antigos primeiro; o que sobra de uma seção pequena vai para as maiores."""
    g = {k: sorted((r for r in rows if secao(r) == k), key=lambda r: (-r["p"], r["t"].lower(), r["w"])) for k in SEC}
    n = {k: min(len(g[k]), cota[k]) for k in SEC}
    livre = sum(cota.values()) - sum(n.values())
    for k in SEC:
        mais = min(livre, len(g[k]) - n[k])
        n[k] += mais
        livre -= mais
    return {k: (g[k][:n[k]], len(g[k])) for k in SEC if g[k]}


def linhas_lista(esc):
    onde = {"rota": "🏍️", "base": "🏢", "anom": "⚠️"}
    blocos = []
    for k, (rs, total) in esc.items():
        if not rs:
            continue
        titulo = f"{SEC[k]} ({fn(total)})" + (f"\n_{fn(len(rs))} mais antigos_" if len(rs) < total and k != "hoje" else f"\n_mostrando {fn(len(rs))}_" if len(rs) < total else "")
        grupos = {}
        for r in rs:
            chave = f"📝 *{r['dev']}*" if k == "dev" else f"👤 *{r['t'] or 'sem motorista'}*" if r["onde"] == "rota" else f"📝 *{r['f'] or 'sem motivo'}*" if r["onde"] == "anom" else "🏢 *Na base*"
            grupos.setdefault(chave, []).append(r)
        partes = []
        for cab in sorted(grupos, key=lambda c: (-max(r["p"] for r in grupos[c]), c.lower())):
            corpo = [(f"🔴 {r['p']}d · " if r["p"] > 0 else "🟡 " if r["p"] == 0 else "⚪ ") + f"{r['w']} · {r['m']}" + (f" · destino {r['d']}" if r["fora"] else "") for r in grupos[cab]]
            partes.append((cab + "\n" if k != "base" else "") + "\n".join(corpo))
        blocos.append(titulo + "\n\n" + "\n\n".join(partes))
    return "\n\n".join(blocos)


def com_a_base(rows):
    """Tudo o que está com a base, dentro do prazo ou não: na rua, no piso, com anomalia, para devolver e perda (as partes somam o total)."""
    parte = lambda r: "perda" if r["perda"] else "dev" if r["dev"] else r["onde"]
    q = lambda k: sum(1 for r in rows if parte(r) == k)
    nomes = (("rota", "🏍️ Na rua, com motorista"), ("base", "🏢 No piso da base"), ("anom", "⚠️ Com anomalia"), ("dev", "🔄 Para devolver"), ("perda", "💸 Perda ou roubo, fora da cobrança"))
    return f"📦 *Com a base agora: {fn(len(rows))}*\n_No prazo e vencidos_" + "".join(f"\n{t}: {fn(q(k))}" for k, t in nomes if q(k))


def quadro(at):
    dev = [r for r in at if r["dev"]]
    v, h = [r for r in at if r["p"] > 0 and not r["dev"]], [r for r in at if r["p"] == 0 and not r["dev"]]
    onde = lambda rs: "".join(f"\n{t}: {fn(n)}" for k, t in (("rota", "🏍️ Com motorista"), ("base", "🏢 No piso da base"), ("anom", "⚠️ Com anomalia")) if (n := sum(1 for r in rs if r["onde"] == k)))
    out = [f"🚨 *Para resolver: {fn(len(at))}*"]
    if v:
        out.append(f"🔴 *Vencidos para entregar: {fn(len(v))}*{onde(v)}\nMais antigo: {pl(max(r['p'] for r in v), 'dia', 'dias')}")
    if h:
        out.append(f"🟡 *Vencem hoje: {fn(len(h))}*{onde(h)}")
    if dev:
        n, i = sum(1 for r in dev if r["dev"] == "É de outra base"), sum(1 for r in dev if r["dev"] == "Interceptado")
        out.append(f"🔄 *Para devolver ao HUB: {fn(len(dev))}*" + "".join(f"\n{t}: {fn(x)}" for t, x in (("De outra base", n), ("Interceptados", i), ("Outros motivos", len(dev) - n - i)) if x) + "\n_Não entregar. Se não estão aí, respondam aqui onde estão._")
    return "\n\n".join(out)


def motoristas(at, n):
    g = {}
    for r in at:
        if r["onde"] == "rota":
            x = g.setdefault(r["t"] or "sem motorista", [0, 0, 0])
            x[0] += r["p"] > 0
            x[1] += r["p"] == 0
            x[2] = max(x[2], r["p"])
    top = sorted(g.items(), key=lambda kv: (-kv[1][0], -kv[1][1], kv[0].lower()))
    if not top:
        return ""
    ls = [f"👤 *{t}*: " + " · ".join(([f"{pl(v, 'vencido', 'vencidos')} (até {d}d)"] if v else []) + ([f"{fn(h)} hoje"] if h else [])) for t, (v, h, d) in top[:n]]
    return f"🏍️ *Motoristas para cobrar: {fn(len(top))}*\n" + "\n".join(ls) + (f"\n_e mais {fn(len(top) - n)}_" if len(top) > n else "")


def rodape(link):
    return f"📎 *Lista completa na planilha da base* (aba 🚨 BACKLOG PACOTES):\n{link}" if link else ""


def outro_lugar(vai):
    """vai = pacotes com destino à base, em atenção, cujo último bipe foi em outro lugar. Só informação."""
    if not vai:
        return ""
    q = lambda k: sum(1 for r in vai if r["fora"] == k)
    return (f"ℹ️ *Com destino a vocês, mas em outro lugar: {fn(len(vai))}*" + "".join(f"\n{t}: {fn(q(k))}" for k, t in (("base", "Em outra base"), ("hub", "Em HUB ou transporte"), ("inter", "Interceptados")) if q(k))
            + "\n_Fora da cobrança desta base._")


def completa(base, hora, foto, rows, link, antes=None, vai=(), alhures=frozenset()):
    """antes = {"hora", "aj": set} do envio anterior de hoje, ou None. alhures = códigos ainda abertos, mas fora desta base (não contam como resolvidos)."""
    if antes:
        antes = {**antes, "aj": antes["aj"] - alhures}
    at = atencao(rows)
    esc = escolher(at, COTA)
    mostra = sum(len(x[0]) for x in esc.values())
    res = [f"🗼 *TORRE DE CONTROLE · {hora}*\n📍 *{base}*\n_Express, {foto}_"]
    if antes:
        n, seguem = len(antes["aj"]), sum(1 for r in at if codigo(r["w"]) in antes["aj"])
        res.append(f"✅ *Desde as {antes['hora']}: {fn(n - seguem)} de {fn(n)} saíram da lista*\nContinuam abertos: {fn(seguem)}\nEntraram agora: {fn(len(at) - seguem)}")
    res += [com_a_base(rows), quadro(at)]
    m = motoristas(at, 10)
    if m:
        res.append(m)
    if outro_lugar(vai):
        res.append(outro_lugar(vai))
    res += ["👉 *Prioridade agora*\n1. Entregar primeiro o que vence hoje\n2. Tirar do piso os vencidos\n3. Devolver o que não é para entregar\n4. Tratar as anomalias mais antigas"]
    if rodape(link):
        res.append(rodape(link))
    out = ["\n\n".join(res)]
    if mostra:
        cab = f"📋 *AJ PARA RESOLVER · {base}*\n" + (f"_{fn(mostra)} de {fn(len(at))}. As demais estão na planilha da base._" if mostra < len(at) else f"_{pl(mostra, 'pacote', 'pacotes')}_")
        out.append(cab + "\n\n" + linhas_lista(esc))
    return out


_CHAVE = [b"local"]


def codigo(w):
    """AJ embaralhada com chave secreta: o estado fica no cache do repositório público e não pode ter AJ legível."""
    return hmac.new(_CHAVE[0], w.encode(), hashlib.sha256).hexdigest()[:14]


def onde_esta(rows):
    """{código da AJ: base que está com ela} de tudo que segue em atenção."""
    return {codigo(r["w"]): r["b"] for r in atencao(rows)}


def alhures(onde, cods, base):
    return frozenset(c for c in cods if onde.get(c, base) != base)


def ler_estado(agora):
    """O que a torre anterior de HOJE guardou, ou {}."""
    p = AQUI / "torre_estado.json"
    e = json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    return e if e.get("dia") == agora.strftime("%Y-%m-%d") else {}


def ler_antes(e, foto):
    if not e or e.get("foto") == foto:   # sem envio hoje, ou o dado ainda é o mesmo: sem comparação
        return {}
    return {b: {"hora": e["hora"], "aj": set(x)} for b, x in e["bases"].items()}


def links(s):
    """{base: link da planilha dela}"""
    def lista(q):
        r = s.get("https://www.googleapis.com/drive/v3/files", params={"q": q, "fields": "files(id,name)", "pageSize": 1000,
                  "supportsAllDrives": "true", "includeItemsFromAllDrives": "true"}, timeout=60)
        r.raise_for_status()
        return r.json().get("files", [])
    p = lista(f"'{os.environ['PASTA_SLA']}' in parents and name = '{PASTA_BASES}' and trashed = false")
    if not p:
        return {}
    return {f["name"].split(" - ")[0].strip().upper(): f"https://docs.google.com/spreadsheets/d/{f['id']}"
            for f in lista(f"'{p[0]['id']}' in parents and trashed = false and mimeType = '{lm.PLANILHA}'")}


def montar(ds, hora, bases, link=None, antes=None):
    """{base: [textos]} e o estado {base: [códigos]} para o próximo envio."""
    foto = ds["gerado"][:5] + " às " + ds["gerado"][11:16]
    todas = expandir(ds)
    por, vai = {}, {}
    for r in todas:
        por.setdefault(r["b"], []).append(r)
    for r in atencao(todas):
        if r["fora"]:
            vai.setdefault(r["d"], []).append(r)
    onde = onde_esta(todas)
    textos, estado = {}, {}
    for b in sorted(bases):
        rows = por.get(b)
        if not rows:
            continue
        estado[b] = [codigo(r["w"]) for r in atencao(rows)]
        lk = (link or {}).get(b, "")
        a = (antes or {}).get(b)
        textos[b] = completa(b, hora, foto, rows, lk, a, vai.get(b, ()), alhures(onde, a["aj"], b) if a else frozenset())
    return textos, estado


def main():
    s, agora = R.sessao(), dt.datetime.now(R.FUSO)
    m = re.search(r"[-_](\d{2})h", os.environ.get("TURNO", ""))
    hora = f"{int(m[1])}h" if m else ""
    if hora not in ("9h", "12h", "15h", "18h"):
        lm.parar("torre de controle: turno inválido (use AAAA-MM-DD_09h, _12h, _15h ou _18h)")
    ds = R.ler_manifesto(s, ARQ)
    idade = (agora - dt.datetime.strptime(ds["gerado"], "%d/%m/%Y %H:%M").replace(tzinfo=R.FUSO)).total_seconds() / 60
    if idade > (720 if os.environ.get("GRUPO_TESTE") else IDADE_MAX):
        lm.parar(f"torre de controle: o dado do Express é de {ds['gerado']} (a rodada do HUB falhou ou atrasou). Confira o login do Express")
    _CHAVE[0] = hashlib.sha256(Path(os.environ["DRIVE_TOKEN"]).read_bytes()).digest()
    grupos, _ = R.ler_grupos(s)
    textos, estado = montar(ds, hora, grupos, links(s), ler_antes(ler_estado(agora), ds["gerado"]))
    out = [{"base": b, "uf": b[:2], "grupo": grupos[b][0], "link": grupos[b][1], "texto": t, "todos": i == 0, "continua": i < len(ts) - 1}
           for b, ts in textos.items() for i, t in enumerate(ts)]
    if not out:
        lm.parar("torre de controle: nenhuma base com pacote no Express")
    (AQUI / "mensagens.json").write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    # "lista" = tudo o que foi mandado para a base tratar hoje (9h, 12h e 15h); o resultado das 18h18 compara com ela
    lista = {b: set(x) for b, x in (ler_estado(agora).get("lista") or {}).items()}
    if hora != "18h":
        for b, x in estado.items():
            lista.setdefault(b, set()).update(x)
    (AQUI / "torre_novo.json").write_text(json.dumps({"lista": {b: sorted(x) for b, x in lista.items()}, "dia": agora.strftime("%Y-%m-%d"), "hora": hora, "foto": ds["gerado"], "bases": estado}), encoding="utf-8")
    print(f"torre {hora}: {len(textos)} bases, {len(out)} mensagens, maior com {max(len(x['texto']) for x in out)} letras; dado de {idade:.0f} min atrás")


if __name__ == "__main__":
    main()
