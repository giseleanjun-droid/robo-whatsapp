# -*- coding: utf-8 -*-
"""
resultado.py - RESULTADO DO DIA da torre de controle (29/12, pedido da Gisele; 30/12: saiu das 18h18 e entra no fechamento das 23h, junto com a evolução), bases de GO e DF, marcando todos do grupo.

Compara o que foi mandado para a base tratar hoje (torres das 9h, 12h, 15h e 18h, guardado em torre_estado.json) com o Express de agora:
quanto saiu da lista, quanto continua aberto, e o que cada motorista cobrado no SRM (_COBRANCA_DIA.json, cobrar.py) ainda tem.
Termina com as perguntas para a base responder no grupo.

Variáveis: DRIVE_TOKEN, PASTA_SLA, SO_BASES, GRUPO_TESTE (no teste, sem dado novo para comparar, monta um EXEMPLO com números simulados).
"""
import datetime as dt
import hashlib
import json
import os
from pathlib import Path

import ler_matriz as lm
import raiox as R
import torre as T
from plano import ler_json

AQUI = Path(__file__).resolve().parent
ARQ_COB = "_COBRANCA_DIA.json"
MAX_MOT = 30
fn, pl = R.fn, R.pl


def motoristas(cob, abertos):
    """cob = {AJ: [base, motorista, vezes]} da base; abertos = {AJ: linha} do Express agora -> [(nome, cobrados, pendentes, voltaram, vezes)]"""
    g = {}
    for w, (_, nome, vezes) in cob.items():
        x = g.setdefault(nome or "sem nome", [0, 0, 0, 0])
        x[0] += 1
        r = abertos.get(w)
        if r:
            x[1 if r["onde"] == "rota" else 2] += 1
        x[3] = max(x[3], vezes)
    return sorted(((n, *v) for n, v in g.items()), key=lambda x: (-x[2], -x[1], x[0].lower()))


def partes(base, foto, rows, lista, cob, abertos_geral, titulo="RESULTADO DO DIA · TORRE DE CONTROLE"):
    """(resultado, perguntas ou ""); lista = códigos das AJ mandadas hoje para esta base."""
    seguem = [r for r in T.atencao(rows) if T.codigo(r["w"]) in lista]
    n, ab = len(lista), len(seguem)
    q = lambda k: sum(1 for r in seguem if r["onde"] == k and not r["dev"])
    dev = sum(1 for r in seguem if r["dev"])
    hoje = sum(1 for r in seguem if r["p"] == 0 and not r["dev"])
    saiu = n - ab
    res = [f"📊 *{titulo}*\n📍 *{base}*\n_Express, {foto}_", "Olá, pessoal, boa noite!"]
    if not ab:
        return "\n\n".join(res + [f"✅ Todos os *{fn(n)}* pacotes enviados hoje para tratar saíram da lista. Parabéns pelo trabalho! 👏"]), ""
    res.append("Este é o resultado das cobranças de hoje:\n"
               f"📋 Enviados para tratar: *{fn(n)}*\n✅ Saíram da lista: *{fn(saiu)}* ({R.fp(saiu, n)})\n🔴 Continuam abertos: *{fn(ab)}*")
    res.append("*Onde estão os que continuam abertos*\n"
               f"🏍️ Com motorista: {fn(q('rota'))}\n🏢 No piso da base: {fn(q('base'))}\n⚠️ Com anomalia: {fn(q('anom'))}\n🔄 Para devolver ao HUB: {fn(dev)}\n\n*Dos que são para entregar*\n🟡 Vencem hoje: {fn(hoje)}\n🔴 Já vencidos: {fn(ab - dev - hoje)}")
    M = motoristas(cob, abertos_geral)
    pend = [m for m in M if m[2]]
    if M:
        tot, pd, vt = (sum(m[i] for m in M) for i in (1, 2, 3))
        res.append(f"🔔 *Motoristas cobrados hoje: {fn(len(M))}*\nPacotes cobrados: {fn(tot)}\nSaíram da lista: {fn(tot - pd - vt)}\nVoltaram para a base ou anomalia: {fn(vt)}\nContinuam com o motorista: {fn(pd)}")
    if pend:
        ls = [f"👤 *{m[0]}*: {pl(m[2], 'pendente', 'pendentes')} de {pl(m[1], 'cobrado', 'cobrados')}" for m in pend[:MAX_MOT]]
        res.append("🏍️ *Falem com estes motoristas*\n" + "\n".join(ls) + (f"\n_e mais {fn(len(pend) - MAX_MOT)}_" if len(pend) > MAX_MOT else ""))
    evol = "não houve evolução" if not saiu else "houve pouca evolução" if saiu < 0.5 * n else "ainda ficaram pacotes sem solução"
    falta = "Os pacotes do dia e o backlog ainda não foram zerados." if hoje and ab > hoje else "Os pacotes do dia ainda não foram zerados." if hoje else "O backlog ainda não foi zerado."
    return "\n\n".join(res), (f"{falta} Gostaria de entender o que aconteceu. *Respondam aqui no grupo, por favor:*\n"
               f"1. Por que {evol}?\n"
               + ("2. Os motoristas tiveram algum problema para entregar ou dar baixa?\n" if pend else "2. Houve algum problema para entregar ou dar baixa?\n")
               + "3. Qual é o plano de ação para resolver, quem é o responsável e até quando?")


def levantar(s, agora, dia, titulo="RESULTADO DO DIA · TORRE DE CONTROLE"):
    """[{base, texto, perguntas, aviso...}] do `dia` (data), só bases que receberam torre. Usado também no fechamento das 23h (ler_matriz.py)."""
    teste = bool(os.environ.get("GRUPO_TESTE"))
    ds = R.ler_manifesto(s, T.ARQ)
    idade = (agora - dt.datetime.strptime(ds["gerado"], "%d/%m/%Y %H:%M").replace(tzinfo=R.FUSO)).total_seconds() / 60
    if idade > (720 if teste else T.IDADE_MAX):
        lm.parar(f"resultado do dia: o dado do Express é de {ds['gerado']} (a rodada do HUB falhou ou atrasou). Confira o login do Express")
    T._CHAVE[0] = hashlib.sha256(Path(os.environ["DRIVE_TOKEN"]).read_bytes()).digest()
    lista = {b: set(x) for b, x in (T.ler_estado(dia).get("lista") or {}).items()}
    foto = ds["gerado"][:5] + " às " + ds["gerado"][11:16]
    rows = T.expandir(ds)
    try:
        c = ler_json(s, os.environ["PASTA_SLA"], ARQ_COB)
    except Exception as ex:
        print("registro da cobrança não lido:", type(ex).__name__)
        c = {}
    cob = c.get("aj") or {} if c.get("dia") == dia.strftime("%Y-%m-%d") else {}
    grupos, _ = R.ler_grupos(s)
    aviso = ""
    if teste and not cob:      # EXEMPLO: "resolve" 2 de cada 5 pacotes de agora
        aviso = "⚠️ _EXEMPLO: números simulados, só para ver o formato_\n\n"
        at = T.atencao(rows)
        lista = {}
        for r in at:
            lista.setdefault(r["b"], set()).add(T.codigo(r["w"]))
        cob = {r["w"]: [r["b"], r["t"], 2] for r in at if r["onde"] == "rota"}
        rows = [r for r in rows if int(T.codigo(r["w"])[:6], 16) % 5 >= 2]
    if not lista:
        lm.parar("resultado do dia: nenhuma torre foi enviada hoje, não há com o que comparar")
    onde = T.onde_esta(rows)      # o que segue aberto em outro lugar não é desta base: fica fora da conta
    lista = {b: x - T.alhures(onde, x, b) for b, x in lista.items()}
    por, pc = {}, {}
    for r in rows:
        por.setdefault(r["b"], []).append(r)
    for w, x in cob.items():
        pc.setdefault(x[0], {})[w] = x
    geral = {r["w"]: r for r in T.atencao(rows)}
    out = []
    for b in sorted(grupos):
        if lista.get(b):
            t, p = partes(b, foto, por.get(b, []), lista[b], pc.get(b, {}), geral, titulo)
            out.append({"base": b, "uf": b[:2], "grupo": grupos[b][0], "link": grupos[b][1], "todos": not aviso, "continua": False, "texto": aviso + t, "perguntas": p})
    if not out:
        lm.parar("resultado do dia: nenhuma base com lista enviada hoje")
    print(f"resultado do dia: {len(out)} bases, {len(cob)} pacotes cobrados no registro, maior com {max(len(x['texto']) for x in out)} letras; dado de {idade:.0f} min atrás")
    return out


def main():
    agora = dt.datetime.now(R.FUSO)
    out = levantar(R.sessao(), agora, agora)
    for x in out:
        x["texto"] += "\n\n" + x.pop("perguntas") if x["perguntas"] else ""
        x.pop("perguntas", None)
    (AQUI / "mensagens.json").write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
