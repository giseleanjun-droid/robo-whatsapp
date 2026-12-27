# -*- coding: utf-8 -*-
"""
raiox.py - RAIO-X DO BACKLOG por base (26/12, pedido da Gisele): só GO e DF.

Usa a MESMA foto que o Dashboard de Backlog mostra (arquivos BL_MANIFEST.json e BL_<UF>_<dia>.b64 que o Apps Script
grava no Drive), com as mesmas contas da aba "Raio-X da Base" e do botão "Todo o backlog desta base". Só leitura.

26/12 (Gisele, conferido no rastreio): o "em trânsito" da dash JÁ está com a base - ela recebeu, e depois caiu um registro atrasado do
caminhão no HUB. Aqui ele vai pela situação do pacote (com o motorista, na base, insucesso ou armazenado). O total é o mesmo da dash.

Cada base recebe: 1 mensagem com o resumo + a lista completa separada por onde está o pacote e por motorista.
Lista grande sai em partes (PARTE 1/3...), sem cortar o bloco de um motorista no meio (a não ser que ele sozinho não caiba).

Variáveis: DRIVE_TOKEN, PASTA_SLA, SO_BASES (opcional), RAIOX_UFS (padrão "GO DF"), IGNORAR_DATA=1 (teste com foto velha).
Saída: mensagens.json [{base, uf, grupo, link, texto, continua}]. O log mostra só código de base e contagens.
"""
import base64
import datetime as dt
import gzip
import json
import os
import re
import unicodedata
from pathlib import Path
from zoneinfo import ZoneInfo

import ler_matriz as lm

AQUI = Path(__file__).resolve().parent
FUSO = ZoneInfo("America/Sao_Paulo")
MAX = int(os.environ.get("RAIOX_MAX") or 55000)   # letras por mensagem (o WhatsApp corta perto de 65 mil)
SIGLA_HUB = {"DF-W-H001": "DF-71", "GO-W-H001": "GO-74"}
DIAS_EXTRAVIO, DIAS_PERDA, DIAS_ALERTA, PRIORIDADE = 7, 20, 5, "TIKTOK"   # iguais ao CFG da dash
ONDE = {1: ("🏍️", "EM ROTA"), 2: ("🏢", "NA BASE"), 3: ("↩️", "INSUCESSO (NA BASE)"), 4: ("🗄️", "ARMAZENADO / RETIDO"),
        0: ("❔", "OUTRO")}
LINHA = "━━━━━━━━━━━━"


def fn(v):
    return f"{int(v):,}".replace(",", ".")


def fr(v):
    if abs(v) >= 1e6:
        return "R$ " + f"{v / 1e6:.2f}".replace(".", ",") + " mi"
    if abs(v) >= 1e4:
        return "R$ " + fn(int(v / 1e3 + 0.5)) + " mil"
    return "R$ " + f"{v:,.2f}".replace(",", "#").replace(".", ",").replace("#", ".")


def fp(a, b):
    return "-" if not b else f"{100 * a / b:.1f}%".replace(".", ",")


def pl(n, um, varios):
    return f"{fn(n)} {um if n == 1 else varios}"


def ordem(s):
    return unicodedata.normalize("NFD", s or "").encode("ascii", "ignore").decode().lower()


def expandir(ds):
    """Mesma conta do expandir() da dash. Datas do arquivo = minutos relativos à meia-noite do dia da foto."""
    C, D = ds["col"], ds["dic"]
    dia = lambda x: None if x is None else -(x // 1440)   # dias entre a data e a foto (positivo = passado)
    rows = []
    for i in range(ds["n"]):
        b = D["b"][C["b"][i]]
        r = {"w": C["w"][i], "b": SIGLA_HUB.get(b, b), "c": D["c"][C["c"][i]], "d": D["d"][C["d"][i]] or "", "e": D["e"][C["e"][i]],
             "m": D["m"][C["m"][i]] or "", "v": C["v"][i] or 0, "o": onde_real(C["o"][i], D["s"][C["s"][i]]), "k": C["k"][i], "p": C["p"][i], "tr": C["tr"][i], "fl": C["fl"][i],
             "dPar": dia(C["ent"][i]), "dVenc": dia(C["prz"][i]), "dVencB": dia(C["pb"][i]), "dSem": dia(C["ult"][i])}
        r["dRota"] = dia(C["sai"][i]) if r["o"] == 1 else None
        d = r["dVenc"]
        r["sit"] = ("PERDA" if r["p"] else "SEMPRAZO" if d is None else "VENCIDO" if d >= 1 else "HOJE" if d == 0 else "AMANHA" if d == -1 else "PRAZO")
        rows.append(r)
    S, sai = ds["sai"]["col"], []
    for i in range(ds["sai"]["n"]):
        b = D["b"][S["b"][i]]
        sai.append({"b": SIGLA_HUB.get(b, b), "p": S["p"][i], "x": S["x"][i]})
    return rows, sai


def onde_real(o, status):
    """Tira o "em trânsito" (5): usa a situação do pacote, com a mesma regra da dash para os demais."""
    if o != 5:
        return o
    s = ordem(status)
    return (1 if "rota" in s or "saiu" in s else 2 if "aguardando" in s else 4 if "armazenado" in s or "retido" in s
            else 3 if any(x in s for x in ("problema", "anormal", "insucesso", "falha")) else 0)


def contar(rows, sai):
    op, perdas = [r for r in rows if not r["p"]], [r for r in rows if r["p"]]
    q = lambda f: sum(1 for r in op if f(r))
    rota = [r["dRota"] for r in op if r["dRota"] is not None]
    fluxo = any(r["fl"] != 9 for r in op)
    baixou, transf, fora = (sum(1 for s in sai if not s["p"] and s["x"] == x) for x in (1, 3, 2))
    ontem = q(lambda r: r["fl"] == 0) + sum(1 for r in perdas if r["fl"] == 3) + baixou + transf + fora
    return {
        "op": len(op), "v": sum(r["v"] for r in op), "delta": len(op) - ontem if fluxo else None,
        "venc": q(lambda r: r["sit"] == "VENCIDO"), "mVenc": max([r["dVenc"] for r in op if r["sit"] == "VENCIDO"], default=0),
        "hoje": q(lambda r: r["sit"] == "HOJE"), "amanha": q(lambda r: r["sit"] == "AMANHA"), "prazo": q(lambda r: r["sit"] == "PRAZO"),
        "semprazo": q(lambda r: r["sit"] == "SEMPRAZO"),
        "o": {k: q(lambda r, k=k: r["o"] == k) for k in ONDE}, "medRota": sum(rota) / len(rota) if rota else None, "rota3": sum(1 for x in rota if x >= 3),
        "baixou": baixou if fluxo else None, "entraram": q(lambda r: r["fl"] in (1, 2)) if fluxo else None,
        "taxa": (baixou, ontem - fora), "ext": q(lambda r: r["dPar"] is not None and r["dPar"] > DIAS_EXTRAVIO),
        "vira": q(lambda r: r["dVenc"] is not None and DIAS_PERDA - DIAS_ALERTA <= r["dVenc"] < DIAS_PERDA),
        "perdas": len(perdas), "pV": sum(r["v"] for r in perdas), "naoPert": q(lambda r: r["k"] == 3), "esgot": q(lambda r: r["tr"] == 0),
        "prio": q(lambda r: r["e"] == PRIORIDADE), "prioVenc": q(lambda r: r["e"] == PRIORIDADE and r["dVenc"] is not None and r["dVenc"] >= 0),
        "sem3": q(lambda r: r["dSem"] is not None and r["dSem"] >= 3), "vencB": q(lambda r: r["dVencB"] is not None and r["dVencB"] >= 1),
    }


def resumo(base, A, foto, ref):
    o = A["o"]
    var = "" if A["delta"] is None else f" · {'+' if A['delta'] > 0 else ''}{fn(A['delta'])} em relação a {ref}"
    med = "-" if A["medRota"] is None else f"{A['medRota']:.1f}".replace(".", ",")
    blocos = [
        f"🔎 *RAIO-X DO BACKLOG*\n📍 *{base}*\n_Foto de {foto}_",
        LINHA,
        f"📦 *Backlog: {pl(A['op'], 'pacote', 'pacotes')}*\n{fr(A['v'])}{var}",
        f"🔴 *Vencidos: {fn(A['venc'])}* ({fp(A['venc'], A['op'])})" + (f"\nMaior atraso: {pl(A['mVenc'], 'dia', 'dias')}" if A["venc"] else ""),
        f"🟡 *Vencem hoje: {fn(A['hoje'])}*\nAmanhã: {fn(A['amanha'])}",
        LINHA,
        f"🏍️ *Em rota: {fn(o[1])}*" + (f"\nMédia de {med} dias na rua · {fn(A['rota3'])} com 3 dias ou mais" if o[1] else ""),
        f"🏢 *Na base: {fn(o[2] + o[3] + o[4])}*\nInsucesso: {fn(o[3])} · Retido: {fn(o[4])}",
    ]
    if A["baixou"] is not None:
        blocos.append(f"📤 *Baixaram: {fn(A['baixou'])}* (taxa {fp(*A['taxa'])})\nEntraram: {fn(A['entraram'])}")
    blocos += [
        LINHA,
        f"⚠️ *Parados há 8 dias ou mais: {fn(A['ext'])}*\nPerto de virar perda: {fn(A['vira'])}",
        f"📵 *Sem movimentação há 3 dias ou mais: {fn(A['sem3'])}*",
        f"⏱️ *SLA Base vencido: {fn(A['vencB'])}*",
        f"💸 *Perdas: {fn(A['perdas'])}* ({fr(A['pV'])})",
        f"🔀 *Não pertence à base: {fn(A['naoPert'])}*\nTentativas esgotadas: {fn(A['esgot'])}",
    ]
    if A["prio"]:
        blocos.append(f"🎵 *TikTok: {fn(A['prio'])}*\nVencidos ou vencendo hoje: {fn(A['prioVenc'])}")
    blocos += [LINHA, "🔴 vencido (dias de atraso)\n🟡 vence hoje\n🔵 vence amanhã\n🟢 no prazo (dias que faltam)\n⚪ sem prazo\n🎵 TikTok", "👇 *As AJ vão na próxima mensagem*, separadas por motorista."]
    return "\n\n".join(blocos)


def linha(r):
    d = r["dVenc"]
    marca = {"VENCIDO": f"🔴 {d}d", "HOJE": "🟡 hoje", "AMANHA": "🔵 amanhã", "PRAZO": f"🟢 {-d if d is not None else ''}d", "SEMPRAZO": "⚪"}[r["sit"]]
    extra = f" · {r['dRota']}d em rota" if r["o"] == 1 and r["dRota"] is not None and r["dRota"] >= 3 else ""
    return f"{marca} · {r['w']} · {r['c']}{extra}{' 🎵' if r['e'] == PRIORIDADE else ''}"


def cortar(sec, cab, linhas, maximo):
    """Um grupo (motorista) vira 1 bloco; se sozinho não cabe numa mensagem, continua na próxima."""
    blocos, pedaco, tam = [], [], 0
    for ln in linhas:
        if tam + len(ln) > maximo - 600:
            blocos.append((sec, cab, pedaco))
            pedaco, tam, cab = [], 0, (cab + " _continuação_" if cab and "_cont" not in cab else cab)
        pedaco.append(ln)
        tam += len(ln) + 1
    return blocos + [(sec, cab, pedaco)]


def empacotar(blocos, maximo):
    """Junta os blocos (seção, título do grupo, linhas) em partes que cabem numa mensagem."""
    partes, atual, sec_atual, tam = [], [], None, 0
    for sec, cab, ls in blocos:
        corpo = (cab + "\n" if cab else "") + "\n".join(ls)
        if atual and tam + len(corpo) + len(sec) > maximo - 400:
            partes.append(atual)
            atual, sec_atual, tam = [], None, 0
        if sec != sec_atual:
            atual.append(sec)
            tam += len(sec) + 2
            sec_atual = sec
        atual.append(corpo)
        tam += len(corpo) + 2
    return partes + [atual] if atual else partes


def cabecalho(titulo, i, partes, n):
    """27/12 (Gisele): o WhatsApp corta texto comprido em "Ler mais"; o título é curto para as AJ aparecerem logo no começo."""
    parte = f" · PARTE {i}/{partes}" if partes > 1 else ""
    return f"{titulo}{parte}" + ('\n👇 _Toque em "Ler mais" para ver todas as AJ_' if n > 10 else "")


def lista(base, rows, foto, maximo=MAX):
    """Partes da lista: seção (onde está) -> motorista / motivo do insucesso -> pacotes (mais atrasado primeiro)."""
    op = [r for r in rows if not r["p"]]
    # blocos = (título da seção, texto do grupo)
    blocos = []
    for k, (ic, nome) in ONDE.items():
        dele = [r for r in op if r["o"] == k]
        if not dele:
            continue
        sec = f"{LINHA}\n{ic} *{nome}* ({fn(len(dele))})"
        grupos = {}
        for r in dele:
            g = (r["d"] or "sem motorista") if k == 1 else (r["m"] or "sem motivo") if k == 3 else ""
            grupos.setdefault(g, []).append(r)
        for g in sorted(grupos, key=ordem):
            rs = sorted(grupos[g], key=lambda r: -(r["dVenc"] if r["dVenc"] is not None else -999))
            blocos += cortar(sec, f"{'👤' if k == 1 else '📝'} *{g}* ({fn(len(rs))})" if g else "", [linha(r) for r in rs], maximo)
    partes = empacotar(blocos, maximo)
    out = []
    for i, p in enumerate(partes, 1):
        cab = cabecalho(f"📦 *BACKLOG · {base}*", i, len(partes), len(op))
        out.append("\n\n".join([cab, p[0].removeprefix(LINHA + "\n")] + p[1:]))
    return out


def baixar(s, fid):
    r = s.get(f"https://www.googleapis.com/drive/v3/files/{fid}?alt=media&supportsAllDrives=true", timeout=300)
    r.raise_for_status()
    return r.text


def sessao():
    from google.auth.transport.requests import AuthorizedSession
    from google.oauth2 import service_account
    return AuthorizedSession(service_account.Credentials.from_service_account_file(os.environ["DRIVE_TOKEN"], scopes=lm.ESCOPO))


def ler_manifesto(s, nome):
    r = s.get("https://www.googleapis.com/drive/v3/files", params={"q": f"name = '{nome}' and trashed = false", "fields": "files(id)",
              "orderBy": "modifiedTime desc", "supportsAllDrives": "true", "includeItemsFromAllDrives": "true"}, timeout=60)
    r.raise_for_status()
    f = r.json().get("files", [])
    if not f:
        lm.parar(f"dados da dash ({nome}) não encontrados no Drive")
    return json.loads(baixar(s, f[0]["id"]))


def descompactar(s, ids):
    return json.loads(gzip.decompress(base64.b64decode("".join(baixar(s, i) for i in ids))))


def fresco(bd, turno, agora):
    """O BD do robô (hora em que foi gravado) serve para este envio? Tem de ser de hoje; envio da tarde pede o BD da tarde."""
    if os.environ.get("IGNORAR_DATA") == "1":
        return True
    h = re.search(r"-(\d{2})h\d{2}$", turno or "")
    return bool(bd) and bd.date() == agora.date() and (not h or int(h[1]) < 14 or bd.hour >= 14)


def ler_grupos(s):
    """{base: (grupo, link)} da planilha GRUPOS WHATSAPP, só GO e DF, sem HUB, DIRETORIA e linhas de teste."""
    gid = lm.achar(s, os.environ["PASTA_SLA"], lm.NOME_GRUPOS)
    if not gid:
        lm.parar("planilha GRUPOS WHATSAPP não encontrada")
    g = lm.aba(s, gid, "GRUPOS")
    g.columns = [lm.norm(c) for c in g.columns]
    cg = next((c for c in g.columns if "grupo" in c and "link" not in c), None)
    cl = next((c for c in g.columns if "link" in c), None)
    ufs = (os.environ.get("RAIOX_UFS") or "GO DF").upper().split()
    so = set(os.environ.get("SO_BASES", "").upper().split())
    grupos = {}
    for x in g.to_dict("records"):
        b = str(x.get("base", "")).strip().upper()
        if re.match(r"^[A-Z]{2}-W-(?!H)", b) and b[:2] in ufs and (not so or b in so):
            grupos[b] = (str(x.get(cg, "") or "").strip(), str(x.get(cl, "") or "").strip())
    return grupos, ufs


def main():
    s, agora = sessao(), dt.datetime.now(FUSO)
    man = ler_manifesto(s, "BL_MANIFEST.json")
    grupos, ufs = ler_grupos(s)

    out, velhas, sem = [], [], []
    for uf in ufs:
        p = (man.get("partes") or {}).get(uf)
        bd = dt.datetime.fromtimestamp(p["fonteAtualizada"] / 1000, FUSO) if p and p.get("fonteAtualizada") else None
        if not p or not fresco(bd, os.environ.get("TURNO"), agora):
            velhas.append(uf)   # nunca manda foto velha como se fosse a de agora
            continue
        ds = descompactar(s, p["arquivos"])
        rows, sai = expandir(ds)
        foto = p["geradoEm"][:5] + " às " + p["geradoEm"][11:16]
        ref = f"{p['ontemRef'][8:10]}/{p['ontemRef'][5:7]}" if p.get("ontemRef") else ""
        for b in sorted(x for x in grupos if x[:2] == uf):
            rb = [r for r in rows if r["b"] == b]
            if not any(not r["p"] for r in rb):
                sem.append(b)
                continue
            textos = [resumo(b, contar(rb, [x for x in sai if x["b"] == b]), foto, ref)] + lista(b, rb, foto)
            for i, t in enumerate(textos):
                out.append({"base": b, "uf": uf, "grupo": grupos[b][0], "link": grupos[b][1], "texto": t, "continua": i < len(textos) - 1})
    if velhas:
        print("foto do backlog velha, não envia:", " ".join(velhas))
    if not out:
        lm.parar("Raio-X do backlog: a dash ainda não tem a foto nova (a rodada do robô falhou ou atrasou). Confira o login do SRM/Express")
    (AQUI / "mensagens.json").write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    print(f"raio-x: {len({x['base'] for x in out})} bases, {len(out)} mensagens, maior com {max(len(x['texto']) for x in out)} letras; sem backlog: {len(sem)}")


if __name__ == "__main__":
    main()
