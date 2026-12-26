# -*- coding: utf-8 -*-
"""
sladia.py - PACOTES DO DIA por base (26/12, pedido da Gisele): só GO e DF, de manhã. À tarde vai o backlog (raiox.py).

Usa os MESMOS dados da aba "SLA do Dia" do Dashboard de SLA (DASH_MANIFEST.json e DASH_*_op / _res .b64 no Drive) e o texto do
botão "Texto de cobrança (WhatsApp)" com o filtro "Vence hoje": resumo + pacotes por onde está e por motorista. Só leitura.
26/12 (Gisele): só o que está COM A BASE. Pedido criado, aguardando entrada e em trânsito ficam fora da lista e dos totais.
Variáveis e saída: iguais às do raiox.py. O log mostra só contagens.
"""
import datetime as dt
import json
import os
import re

import ler_matriz as lm
import raiox as R

ONDE = {"ROTA": ("🏍️", "EM ROTA"), "BASE": ("🏢", "NA BASE"), "INSUCESSO": ("↩️", "INSUCESSO (NA BASE)"), "ARMAZENADO": ("🗄️", "ARMAZENADO")}
# mesma regra de "em trânsito" da dash do backlog (última movimentação de transferência/veículo)
TRANSITO = re.compile(r"SAIU DO CENTRO DE TRANSBORDO|VEICULO FOI (DES)?BLOQUEADO|CHEGOU AO CENTRO DE DISTRIBUICAO|UNITIZADO|A CAMINHO|EM TRANSFERENCIA")


def onde(r):
    """Onde o pacote está, ou None se NÃO está com a base (pedido criado, aguardando entrada, em trânsito)."""
    st, mov = R.ordem(r[10]).upper(), R.ordem(r[11]).upper()
    if TRANSITO.search(mov) or (r[5] == "NAO_CHEGOU" and "ENTREGA FALHOU" not in mov):
        return None   # sem entrada na base; exceção: já houve tentativa de entrega, então está com a base
    if r[5] == "ROTA":
        return "ROTA"
    return "INSUCESSO" if "PROBLEMA" in st else "ARMAZENADO" if "ARMAZENADO" in st else "BASE"


def contar(partes, hoje):
    """partes = [(op, res)] -> {base: {ok, hoje: [linhas], atr}}, só com o que está com a base (DF pode vir em 2 planilhas: soma)."""
    out = {}
    pega = lambda b: out.setdefault(b, {"ok": 0, "hoje": [], "atr": 0})
    for op, res in partes:
        T, B = res["dic"]["t"], res["dic"]["b"]
        for r in res["h"]:
            if r[0] == 0 and T[r[1]] == hoje:
                pega(B[r[2]])["ok"] += r[7] if r[6] & 1 else 0
        for r in op["hoje"]:
            if onde(r) is None:
                continue
            if r[6] == "HOJE":
                pega(r[1])["hoje"].append(r)
            else:
                pega(r[1])["atr"] += 1
    return out


def montar(base, A, ddmm, foto, maximo=R.MAX):
    rs = A["hoje"]
    q = {k: [r for r in rs if onde(r) == k] for k in ONDE}
    n, tot = R.fn, A["ok"] + len(rs)
    resumo = [
        f"🎯 *PACOTES DO DIA · {ddmm}*\n📍 *{base}*\n_Foto de {foto}_",
        R.LINHA,
        f"📅 *Vencem hoje com a base: {R.pl(tot, 'pacote', 'pacotes')}*\nJá entregues no prazo: {n(A['ok'])} ({R.fp(A['ok'], tot)})",
        f"🟡 *Faltam entregar: {n(len(rs))}*",
        "\n".join(f"{ONDE[k][0]} {rot}: *{n(len(q[k]))}*" for k, rot in (("ROTA", "Em rota"), ("BASE", "Na base"), ("INSUCESSO", "Insucesso"),
                                                                       ("ARMAZENADO", "Armazenado")) if q[k]),
    ]
    if not rs:
        resumo.pop()
    if A["atr"]:
        resumo.append(f"🔴 *Atrasados de outros dias: {n(A['atr'])}*\n_A lista completa do backlog vai à tarde._")
    if not rs:
        return ["\n\n".join(resumo + [R.LINHA, "✅ Nenhum pacote de hoje pendente. Parabéns, time!"])]
    blocos = []
    for k, (ic, nome) in ONDE.items():
        if not q[k]:
            continue
        sec, grupos = f"{R.LINHA}\n{ic} *{nome}* ({n(len(q[k]))})", {}
        for r in q[k]:
            grupos.setdefault((r[4] if r[4] and r[4] != "N/D" else "sem motorista") if k == "ROTA" else "", []).append(r)
        for g in sorted(grupos, key=R.ordem):
            ls = [f"{r[0]} · {r[2]}{' 🎵' if r[3] == R.PRIORIDADE else ''}" for r in sorted(grupos[g], key=lambda r: (R.ordem(r[2]), r[0]))]
            blocos += R.cortar(sec, f"👤 *{g}* ({n(len(ls))})" if g else "", ls, maximo - 900)
    if any(r[3] == R.PRIORIDADE for r in rs):
        resumo.append("🎵 = TikTok (prioridade)")
    partes = R.empacotar(blocos, maximo - 900)   # sobra espaço para o resumo na 1ª mensagem
    out = []
    for i, p in enumerate(partes, 1):
        cab = resumo if i == 1 else [f"🎯 *PACOTES DO DIA · {ddmm} · PARTE {i}/{len(partes)}*\n📍 *{base}*"]
        out.append("\n\n".join(cab + p))
    return out


def main():
    s, agora = R.sessao(), dt.datetime.now(R.FUSO)
    man, (grupos, ufs) = R.ler_manifesto(s, "DASH_MANIFEST.json"), R.ler_grupos(s)
    out, velhas, sem = [], [], 0
    for uf in ufs:
        ps = [p for p in man["partes"].values() if p["uf"] == uf]
        # hora em que o robô gravou o BD (o mais novo do estado) x hora em que a dash processou
        bds = []
        for p in ps:
            r = s.get(f"https://www.googleapis.com/drive/v3/files/{p['fonteId']}", params={"fields": "modifiedTime", "supportsAllDrives": "true"}, timeout=60)
            r.raise_for_status()
            bds.append(dt.datetime.fromisoformat(r.json()["modifiedTime"].replace("Z", "+00:00")).astimezone(R.FUSO))
        ger = min((dt.datetime.strptime(p["geradoEm"], "%d/%m/%Y %H:%M").replace(tzinfo=R.FUSO) for p in ps), default=None)
        hoje = agora.strftime("%Y-%m-%d") if os.environ.get("IGNORAR_DATA") != "1" else man["hojeRef"]
        if not ps or any(p["hojeRef"] != hoje for p in ps) or not R.fresco(max(bds), os.environ.get("TURNO"), agora) or ger < max(bds):
            velhas.append(uf)
            continue
        C = contar([(R.descompactar(s, p["arquivos"]["op"]), R.descompactar(s, p["arquivos"]["res"])) for p in ps], hoje)
        for b in sorted(x for x in grupos if x[:2] == uf):
            A = C.get(b)
            if not A or not (A["ok"] or A["hoje"]):
                sem += 1
                continue
            textos = montar(b, A, f"{hoje[8:10]}/{hoje[5:7]}", max(bds).strftime("%d/%m às %H:%M"))
            for i, t in enumerate(textos):
                out.append({"base": b, "uf": uf, "grupo": grupos[b][0], "link": grupos[b][1], "texto": t, "continua": i < len(textos) - 1})
    if velhas:
        print("foto do SLA velha, não envia:", " ".join(velhas))
    if not out:
        lm.parar("Pacotes do dia: a dash do SLA ainda não tem a foto nova (a rodada do robô falhou ou atrasou). Confira o login do SRM/Express")
    (R.AQUI / "mensagens.json").write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    print(f"pacotes do dia: {len({x['base'] for x in out})} bases, {len(out)} mensagens, maior com {max(len(x['texto']) for x in out)} letras; sem pacote hoje: {sem}")


if __name__ == "__main__":
    main()
