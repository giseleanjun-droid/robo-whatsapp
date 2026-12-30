// atender.mjs - ATENDIMENTO dos grupos das bases de GO (pedido da Gisele em 19/12).
//
// Roda a cada ~10 min (atendimento.yml), com um SEGUNDO aparelho conectado no WhatsApp da Gisele
// (sessão própria em auth_at/, não briga com o robô de envio). Ao conectar, o WhatsApp entrega as
// mensagens que chegaram desde a última rodada; o robô lê só os grupos de GO e responde:
//
//  • "código de devolução"            -> gera no Express (placa TMI3B48, ou FYV8C17 no DF -> a base que pediu) e responde.
//                                        Se já existe um código da base sem uso e válido, manda o mesmo.
//  • AJ + "etiqueta"                  -> pergunta: 1 = nova etiqueta (mesma base) · 2 = virar para outra base.
//    (se a mensagem já diz rasgada / apagada / ilegível / baixa, manda a etiqueta direto)
//  • AJ + "virar / erro de CEP / malha" (ou resposta 2) -> monta a virada (base certa pela faixa de CEP da
//    Gestão de pontos) e manda para a Gisele aprovar NO PRIVADO DELA ("Mensagem para você"):
//        ok 7            -> vira e manda as etiquetas novas no grupo da base
//        ok 7 GO-W-D050  -> vira para essa base
//        nao 7           -> recusa (avisa o grupo)
//
//  • AJ + opção 4 da enquete (ou "Robô, produto AJ…") -> diz qual é o produto do pedido (25/12).
//
// 25/12 (Gisele): "Atualizar o ponto" (Express > Consulta de pedidos > Mais operações). O Express recalcula a base sozinho.
//  • DF e MT-W-D004: lá não dá para escolher a base, então o robô só atualiza o ponto (sem pedir ok) e manda a etiqueta.
//  • GO: tenta atualizar o ponto primeiro; se a base continuar errada, segue a virada com o ok dela.
//  Tudo isso só vale com ATEND_ATUALIZA = sim (variável do repositório), ligada depois do teste com um pacote real.
//
// Aprovações e avisos vão para o grupo "Robô Suporte Bases GO" (criado por ela em 19/12); só vale o que sai do número dela.
// Nada muda no Express sem o "ok" dela, exceto o código de devolução (aprovado por ela em 19/12).
// Log PÚBLICO (repositório público): só contagens e códigos de base. Nada de nomes, AJs ou textos.
import fs from "node:fs";
import pino from "pino";
import * as B from "@whiskeysockets/baileys";
import { PDFDocument } from "pdf-lib";
import crypto from "node:crypto";

const makeWASocket = B.makeWASocket || B.default?.default || B.default;
const { useMultiFileAuthState, DisconnectReason, fetchLatestBaileysVersion, fetchLatestWaWebVersion, Browsers, jidNormalizedUser, decryptPollVote } = B;

const AUTH = process.env.AUTH_DIR || "auth_at";
const ESTADO = process.env.ATEND_ESTADO || "atend_estado.json";
const PLACA = process.env.ATEND_PLACA || "TMI3B48";
const PLACA_DF = process.env.ATEND_PLACA_DF || "FYV8C17";   // 26/12 (Gisele): código das bases do DF sai com a placa do HUB DF-71
const placaDe = (base) => (String(base).startsWith("DF-") ? PLACA_DF : PLACA);
const UF = process.env.ATEND_UF || "GO";
const TESTE = (process.env.GRUPO_TESTE || "").trim();           // link/nome do grupo de teste: só ele é atendido
const GRUPO_ADMIN = (process.env.ATEND_GRUPO_ADMIN || "Robô Suporte Bases GO").trim();   // canal Gisele <-> robô (aprovações e avisos)
const TESTE_BASE = (process.env.TESTE_BASE || "GO-W-D041").trim().toUpperCase();
const JANELA_H = 6;                  // mensagens mais velhas que isso são ignoradas
const MAX_AJ = 100;                 // por pedido (a consulta do Express traz 100 por página)
const MAX_PROD = 30;                // produto: é uma consulta por AJ, então o limite é menor
const PAUSA_PROD = Number(process.env.ATEND_PAUSA_PROD || 1500);   // entre um produto e outro (30/12: 0,4 s era rápido demais para o Express)
const ATUALIZA = (process.env.ATEND_ATUALIZA || "").trim().toLowerCase() === "sim";
const soAtualiza = (base) => ATUALIZA && !String(base).startsWith("GO-");   // DF e MT: não dá para escolher a base
const EXPRESS = "https://newmanage.anjunexpress.com";
const espera = (ms) => new Promise((r) => setTimeout(r, ms));
const norm = (s) => String(s || "").normalize("NFD").replace(/[\u0300-\u036f]/g, "").replace(/\s+/g, " ").trim().toUpperCase();
const log = (...a) => console.log(new Date().toLocaleTimeString("pt-BR", { timeZone: "America/Sao_Paulo" }), ...a);
const agora = () => Date.now();
const dataBR = (d) => new Date(d).toLocaleString("pt-BR", { timeZone: "America/Sao_Paulo", day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });

// ---------------------------------------------------------------- estado (fica no cache do GitHub, criptografado)
function lerEstado() {
  try { return JSON.parse(fs.readFileSync(ESTADO, "utf-8")); } catch { return {}; }
}
const st = Object.assign({ vistos: [], seq: 0, pend: {}, perguntas: {}, fila: [], faixas: null, faixasEm: 0, avisoSessao: 0 }, lerEstado());
function gravarEstado() {
  st.vistos = st.vistos.slice(-3000);
  for (const [k, p] of Object.entries(st.pend)) if (agora() - p.ts > 3 * 86400e3) delete st.pend[k];
  for (const [k, p] of Object.entries(st.perguntas)) if (agora() - p.ts > 12 * 3600e3) delete st.perguntas[k];
  st.fila = st.fila.filter((f) => agora() - f.ts < 6 * 3600e3);
  fs.writeFileSync(ESTADO, JSON.stringify(st));
}

// ---------------------------------------------------------------- Express (sessão do login de 12h da Gisele)
class SessaoExpirada extends Error {}
function lerToken() {
  const arq = process.env.MANAGE_SESSAO || "/tmp/segredos/MANAGE.json";
  const e = JSON.parse(fs.readFileSync(arq, "utf-8"));
  for (const o of e.origins || []) for (const i of o.localStorage || []) if (i.name === "vue_admin_template_token-management" && i.value) return i.value;
  throw new SessaoExpirada("token do Express não encontrado");
}
// 24/12: aviso de login a vencer (2 h e 30 min antes). O e-mail sai por outro workflow, que confere o login de novo.
function venceLogin() {
  try { return JSON.parse(Buffer.from(lerToken().split(".")[1], "base64url").toString()).exp * 1000; } catch { return 0; }
}
export function faixaLogin(vence, ja, t = Date.now()) {   // qual aviso falta mandar para este login (null = nenhum)
  const min = (vence - t) / 60e3, feito = ja?.vence === vence ? ja.faixas : [];
  if (!vence || min <= 0 || min > 122) return null;
  const f = min <= 32 ? "30min" : "2h";
  return feito.includes(f) ? null : f;
}
async function emailLogin(faixa) {
  const r = await fetch(`https://api.github.com/repos/${process.env.GITHUB_REPOSITORY}/actions/workflows/login_aviso.yml/dispatches`, {
    method: "POST", headers: { authorization: `Bearer ${process.env.GH_TOKEN}`, accept: "application/vnd.github+json" },
    body: JSON.stringify({ ref: process.env.GITHUB_REF_NAME || "main", inputs: { faixa } }) });
  log(`aviso de login (${faixa}): ${r.ok ? "chamado" : "falhou " + r.status}`);
}
async function avisarLogin() {
  if (TESTE || !process.env.GH_TOKEN) return;
  const vence = venceLogin(), f = faixaLogin(vence, st.avisoLogin);
  if (!f) return;
  st.avisoLogin = { vence, faixas: [...(st.avisoLogin?.vence === vence ? st.avisoLogin.faixas : []), f] };
  gravarEstado();
  await emailLogin(f).catch((e) => log("aviso de login:", e.message));
  await paraMim(`⏰ O login do SRM e do Express vence às *${dataBR(vence)}* (${f === "2h" ? "faltam 2 horas" : "faltam 30 minutos"}). Se já renovou, ignore.`).catch(() => {});
}
// 30/12: o Express às vezes recusa por excesso de consultas ("demasiado frequentes") ou cai (5xx). Não é erro do pedido:
// espera e tenta de novo; se continuar, o pedido volta para a fila (até 3 vezes) em vez de se perder.
class Passageiro extends Error {}
const RX_FREQ = /frequente|frequent|频繁/i;
const ESPERAS_FREQ = (process.env.ATEND_ESPERAS_FREQ || "20000,45000,90000").split(",").map(Number);
let TOKEN;
async function ex(caminho, corpo, tentativas = 2, metodo = "POST") {
  TOKEN ??= lerToken();
  for (let t = 1, freq = 0; ; t++) {
    const r = await fetch(EXPRESS + caminho, {
      method: metodo, body: metodo === "GET" ? undefined : JSON.stringify(corpo ?? {}),
      headers: { token: TOKEN, "content-type": "application/json", accept: "application/json, text/plain, */*", "accept-language": "pu",
                 origin: "https://manage.anjunexpress.com", referer: "https://manage.anjunexpress.com/" },
    });
    if (r.status === 401 || r.status === 403) throw new SessaoExpirada("HTTP " + r.status);
    if (r.status >= 500) { if (t < tentativas) { await espera(5000); continue; } throw new Passageiro(`Express HTTP ${r.status}`); }
    const j = await r.json();
    if (j.code === 401 || j.code === 403 || (String(j.msg || "").toLowerCase().includes("token") && j.code !== 200)) throw new SessaoExpirada(String(j.msg));
    if (j.code !== 200 && RX_FREQ.test(String(j.msg || ""))) {
      if (freq < ESPERAS_FREQ.length) { log(`Express pediu calma: espera ${ESPERAS_FREQ[freq] / 1000}s`); await espera(ESPERAS_FREQ[freq++]); t--; continue; }
      throw new Passageiro(`Express: ${j.msg}`);
    }
    if (j.code !== 200) throw new Error(`Express: ${j.msg}`);
    return j.data;
  }
}

async function pedidos(ajs) {
  const d = await ex("/admin/orderWaybill/page", { pageSize: 100, pageNumber: 1, params: { waybillStatus: [], waybillNumbers: ajs, numList: ajs, dataType: 1 } });
  const m = new Map();
  for (const r of d?.records || []) m.set(String(r.waybillNumber).toUpperCase(), r);
  return m;
}

let arvore;
async function bases() {   // nome -> {site, canal} (árvore da tela "Alterar ponto de entrega")
  if (arvore) return arvore;
  arvore = new Map();
  for (const ch of (await ex("/admin/orderWaybillPush/getProviderSiteTree", {})) || []) {
    for (const s of ch.siteList || []) {
      const atual = arvore.get(s.name);
      if (!atual || (ch.providerChannelCode === "ANJUN" && atual.canal.providerChannelCode !== "ANJUN")) arvore.set(s.name, { site: s, canal: ch });
    }
  }
  return arvore;
}

function ufDoCep(c) {   // estado pelo CEP; só GO, DF e MT têm grupo atendido
  const n = Number(c);
  if ((n >= 70000000 && n <= 72799999) || (n >= 73000000 && n <= 73699999)) return "DF";
  if (n >= 78000000 && n <= 78899999) return "MT";
  return "GO";
}
async function faixas(uf = UF) {   // faixas de CEP de entrega das bases do estado (Gestão de pontos), guardadas por 3 dias
  const g = uf === UF ? { lista: st.faixas, em: st.faixasEm } : st.faixasUF?.[uf];
  if (g?.lista && agora() - g.em < 3 * 86400e3) return g.lista;
  const lista = [];
  for (const [nome, { site }] of await bases()) {
    if (!nome.startsWith(uf + "-W-")) continue;
    for (let pg = 1; pg < 10; pg++) {
      const d = await ex("/admin/site/zipcode/page", { pageNumber: pg, pageSize: 500, params: { siteId: site.id } });
      for (const r of d?.records || []) {
        if (r.businessType !== 3) continue;
        const [a, b] = String(r.zipCodeRange || "").replace(/\s/g, "").split("~");
        if (/^\d+$/.test(a || "")) lista.push([a.padStart(8, "0"), (b && /^\d+$/.test(b) ? b : a).padStart(8, "0"), nome, r.zipCodeCity || ""]);
      }
      if (pg * 500 >= (d?.total || 0)) break;
    }
  }
  log(`faixas de CEP de ${uf}: ${lista.length}`);
  if (!lista.length) return g?.lista || [];
  if (uf === UF) { st.faixas = lista; st.faixasEm = agora(); } else (st.faixasUF ??= {})[uf] = { lista, em: agora() };
  return lista;
}
async function baseDoCep(cep) {
  const c = String(cep || "").replace(/\D/g, "").padStart(8, "0");
  const f = (await faixas(ATUALIZA ? ufDoCep(c) : UF)).find(([a, b]) => c >= a && c <= b);
  return f ? { base: f[2], cidade: f[3] } : null;
}

async function basePelaCidade(cidade, menos) {   // outra base que atende a mesma cidade na Gestão de pontos
  const n = norm(cidade);
  if (!n) return "";
  const cont = {};
  for (const [, , b, c] of await faixas()) if (b !== menos && norm(c) === n) cont[b] = (cont[b] || 0) + 1;
  return Object.entries(cont).sort((x, y) => y[1] - x[1])[0]?.[0] || "";
}

async function pdfEtiquetas(ajs) {   // junta as etiquetas num PDF só
  const ped = await pedidos(ajs);
  const doc = await PDFDocument.create();
  const ok = [], falta = [];
  for (const aj of ajs) {
    const r = ped.get(aj);
    const url = r && (r.labelUrl || r.serviceLableUrl);
    if (!url) { falta.push(aj); continue; }
    try {
      const resp = await fetch(url);
      if (!resp.ok) throw new Error(String(resp.status));
      const src = await PDFDocument.load(new Uint8Array(await resp.arrayBuffer()), { ignoreEncryption: true });
      for (const p of await doc.copyPages(src, src.getPageIndices())) doc.addPage(p);
      ok.push(aj);
    } catch { falta.push(aj); }
  }
  return { pdf: ok.length ? Buffer.from(await doc.save()) : null, ok, falta, ped };
}

// ---------------------------------------------------------------- leitura da mensagem
const RX_AJ = /\bAJ(?:GP)?\s?\d{12,18}\b/gi;   // AJ normal e AJGP (grande porte)
const RX_DEV = /c[oó]d(igo|\.)?\s*(de\s*)?devolu|c[oó]d(igo)?\s*dev\b|codigo\s*de\s*retorno|c[oó]digo\s*para\s*devolver/i;
const RX_VIRA = /\bvira(r|da|gem|m)?\b|\bvirem\b|transferi|outra base|base errada|\bcep\b|\bmalha\b|endere[cç]o errado|(mudar|trocar|alterar)\s+(de\s+|a\s+|o\s+)?(base|ponto)/i;
const RX_ETQ = /etiqueta|reimpress|reimprim/i;
const RX_PROD = /\bprodutos?\b/i;
const RX_NOME = /(^|[^\p{L}])rob[oô]([^\p{L}]|$)/iu;   // o nome dele: "Robô" (opcional; ajuda quando o pedido não é claro)
const RX_DIRETO = /rasgad|ileg[ií]vel|apagad|danificad|molhad|borrad|sem etiqueta|n[aã]o (d[aá]|consigo|da pra|dá pra) (pra |para )?(ler|bipar|ver)|\bbaixa\b/i;
const RX_BASE = /\b([A-Z]{2})\s*-?\s*W\s*-?\s*(D|MD|FQ|A)\s*-?\s*0*(\d{1,3})\b/i;

function textoDe(m) {
  const g = m.message || {};
  const x = g.ephemeralMessage?.message || g.viewOnceMessage?.message || g;
  return x.conversation || x.extendedTextMessage?.text || x.imageMessage?.caption || x.documentMessage?.caption || "";
}
function citado(m) {
  const g = m.message || {};
  const x = g.ephemeralMessage?.message || g;
  return x.extendedTextMessage?.contextInfo || null;
}
function baseCitada(t) {
  const m = RX_BASE.exec(t || "");
  if (!m) return null;
  const tipo = m[2].toUpperCase(), n = m[3].padStart(3, "0");
  return `${m[1].toUpperCase()}-W-${tipo}${n}`;
}

// ---------------------------------------------------------------- WhatsApp
async function conectar() {
  const { state, saveCreds } = await useMultiFileAuthState(AUTH);
  let version;
  try { if (fetchLatestWaWebVersion) ({ version } = await fetchLatestWaWebVersion()); } catch { version = undefined; }
  if (!version) { try { ({ version } = await fetchLatestBaileysVersion()); } catch { /* padrão */ } }
  const sock = makeWASocket({
    version, auth: state, logger: pino({ level: "silent" }), browser: Browsers.ubuntu("Chrome"),
    markOnlineOnConnect: false, syncFullHistory: false, printQRInTerminal: false, shouldSyncHistoryMessage: () => false,
  });
  sock.ev.on("creds.update", saveCreds);
  return sock;
}

let sock, eu = new Set();
const vistos = new Set(st.vistos);   // ids já tratados (inclui o que o próprio robô mandou)
const recebidas = [];
let pendentesOk = false, ultimaChegada = 0, caiu = false, emDia = false, avisouEmDia = false;

async function abrir() {
  for (let t = 1; t <= 3; t++) {
    sock = await conectar();
    sock.ev.on("messages.upsert", ({ messages, type }) => { for (const m of messages || []) { recebidas.push(m); ultimaChegada = agora(); if (Number(m.messageTimestamp || 0) * 1000 > agora() - 180000) emDia = true; } if (process.env.ATEND_MINUTOS && messages?.length) {
      const ts = messages.map((m) => Number(m.messageTimestamp || 0)).filter(Boolean);
      const novo = ts.length ? new Date(Math.max(...ts) * 1000).toLocaleTimeString("pt-BR", { timeZone: "America/Sao_Paulo" }) : "?";
      const meus = messages.filter((m) => m.key?.fromMe).length, stubs = messages.filter((m) => m.messageStubType).length;
      log(`chegou: ${messages.length} (${type}) · mais nova ${novo} · minhas ${meus} · stubs ${stubs} · já vistas ${messages.filter((m) => vistos.has(m.key?.id)).length}`);
    } });
    const r = await new Promise((resolve) => {
      const to = setTimeout(() => resolve({ ok: false, motivo: "tempo esgotado" }), 90000);
      sock.ev.on("connection.update", (u) => {
        if (u.receivedPendingNotifications) pendentesOk = true;
        if (u.qr) { clearTimeout(to); resolve({ ok: false, fatal: true, motivo: "sessão do atendimento não existe ou caiu (rode o modo parear)" }); }
        if (u.connection === "open") { clearTimeout(to); resolve({ ok: true }); }
        if (u.connection === "close") {
          clearTimeout(to);
          const cod = u.lastDisconnect?.error?.output?.statusCode;
          resolve({ ok: false, fatal: cod === DisconnectReason.loggedOut, motivo: "conexão fechada (" + cod + ")" });
        }
      });
    });
    if (r.ok) { sock.ev.on("connection.update", (u) => { if (u.connection === "close") caiu = true; }); return; }
    if (r.fatal) throw new Error(r.motivo);
    log("reconectando:", r.motivo);
    sock.end?.(undefined);
    await espera(3000);
  }
  throw new Error("não conectou");
}

async function enviar(jid, conteudo, quoted) {
  // responde EM CIMA da mensagem da base e marca o @ de quem pediu (pedido da Gisele em 19/12)
  const k = quoted?.key;
  const autor = k && jid.endsWith("@g.us") ? (k.fromMe ? (TESTE ? k.participant || st.eu : null) : k.participant) : null;
  if (autor) {
    const tag = "@" + String(autor).split("@")[0].split(":")[0];
    if (typeof conteudo.text === "string") conteudo = { ...conteudo, text: `${tag} ${conteudo.text}`, mentions: [autor] };
    else if (typeof conteudo.caption === "string") conteudo = { ...conteudo, caption: `${tag} ${conteudo.caption}`, mentions: [autor] };
  }
  await sock.sendPresenceUpdate("composing", jid).catch(() => {});
  await espera(1200 + Math.random() * 1500);
  const r = await sock.sendMessage(jid, conteudo, quoted ? { quoted } : undefined);
  if (r?.key?.id) { vistos.add(r.key.id); st.vistos.push(r.key.id); }
  await sock.sendPresenceUpdate("paused", jid).catch(() => {});
  return r;
}
let jidAdmin = null;   // grupo "Robô Suporte Bases GO"; se não achar, vai para o "Mensagem para você"
const paraMim = (texto) => enviar(jidAdmin || st.eu, { text: texto });
const citar = (key, texto) => (key ? { key, message: { conversation: String(texto || "").slice(0, 200) } } : undefined);

// ---------------------------------------------------------------- ações
const dentro = (b, base) => String(base).split("/").includes(b);   // grupo pode atender mais de uma base (ex.: GO-W-D052/GO-W-FQ003)

async function codigoDevolucao(base, jid, m) {
  const site = (await bases()).get(base)?.site;
  if (!site) return enviar(jid, { text: `⚠️ Não achei a base ${base} no Express para gerar o código. A Gisele vai verificar.` }, m);
  const placa = placaDe(base);
  const valido = (r) => r.nextSiteIdName === base && Number(r.usedFlag) === 0 && new Date(String(r.abortTime).replace(" ", "T")).getTime() > agora() + 2 * 3600e3;
  const consulta = async () => (await ex("/admin/returnCode/pageQuery", { pageNumber: 1, pageSize: 50, params: { vehicleNumber: placa } }))?.records || [];
  let cod = (await consulta()).find(valido);
  let novo = false;
  if (!cod) {
    await ex("/admin/returnCode/generateReturnCode", { nextSiteId: site.id, vehicleNumber: placa });
    novo = true;
    await espera(1500);
    cod = (await consulta()).filter((r) => r.nextSiteIdName === base).sort((a, b) => b.id - a.id)[0];
  }
  if (!cod) return enviar(jid, { text: "⚠️ Não consegui gerar o código de devolução agora. A Gisele vai verificar." }, m);
  log(base, novo ? "código de devolução gerado" : "código de devolução reaproveitado");
  return enviar(jid, { text: `🔑 *Código de devolução · ${base}*\n\n*${cod.returnCode}*\n\nPlaca ${placa} · válido até ${dataBR(String(cod.abortTime).replace(" ", "T"))}` }, m);
}

async function mandarEtiquetas(base, jid, ajs, quoted, titulo) {
  const { pdf, ok, falta, ped } = await pdfEtiquetas(ajs);
  let txt = titulo || `🏷️ *Etiqueta${ok.length > 1 ? "s" : ""} nova${ok.length > 1 ? "s" : ""}* · ${ok.length} pacote${ok.length > 1 ? "s" : ""}`;
  if (falta.length) txt += `\n\n⚠️ Não encontrei a etiqueta de: ${falta.join(", ")}`;
  if (!pdf) return enviar(jid, { text: `⚠️ Não encontrei a etiqueta de: ${falta.join(", ")}\nConfira o número da AJ.` }, quoted);
  if (!titulo) {   // pacote cadastrado em outra base: avisa junto (pode ter caído na base errada)
    const outras = ok.map((a) => [a, ped.get(a)?.preDeliverStationName || ""]).filter(([, b]) => b && !dentro(b, base));
    if (outras.length) txt += `\n\n📍 ${outras.map(([a, b]) => `${a} *não pertence à ${base}* (é da *${b}*)`).join("\n📍 ")}\nColoquem a etiqueta nova e *coloquem para devolução* como pacote que não pertence à base.`;
  }
  const hora = new Date().toLocaleTimeString("pt-BR", { timeZone: "America/Sao_Paulo", hour: "2-digit", minute: "2-digit" }).replace(":", "h");
  await enviar(jid, { document: pdf, mimetype: "application/pdf", fileName: `etiquetas_${base}_${hora}.pdf`, caption: txt }, quoted);
  const porBase = {};
  for (const a of ok) { const b = ped.get(a)?.preDeliverStationName || "?"; porBase[b] = (porBase[b] || 0) + 1; }
  log(base, `etiquetas enviadas: ${ok.length} (sem etiqueta: ${falta.length}) · cadastro: ${Object.entries(porBase).map(([b, n]) => `${b}=${n}`).join(", ")}`);
}

// "Atualizar o ponto": manda só as AJs e o Express recalcula a base (é o mesmo pedido do botão laranja da tela).
async function atualizarPonto(ajs) {   // -> { depois: Map, recusas: Map aj -> motivo }
  const d = await ex("/order/logistics/order/rebuild/label", ajs, 1);
  const recusas = new Map((d?.failList || []).map((f) => [String(f.waybillNumber || "").toUpperCase(), f.failReason || "recusado"]));
  await espera(4000);
  return { depois: await pedidos(ajs), recusas };
}

// DF e MT: confere o CEP; se o cadastro está errado (ou a base disse que está), atualiza o ponto e manda a etiqueta.
async function corrigirPonto(base, jid, ajs, m, querVirar) {
  const ped = await pedidos(ajs);
  const naoAchei = ajs.filter((a) => !ped.has(a)), prontas = [], errados = [];
  for (const aj of ajs) {
    const r = ped.get(aj);
    if (!r) continue;
    const certa = (await baseDoCep(r.receiveZipcode))?.base || "", atual = r.preDeliverStationName || "";
    if (querVirar || !atual || (certa && certa !== atual)) errados.push({ aj, atual, certa }); else prontas.push(aj);
  }
  if (naoAchei.length) await enviar(jid, { text: `⚠️ Não encontrei no Express: ${naoAchei.join(", ")}\nConfiram o número da AJ.` }, m);
  if (prontas.length) await mandarEtiquetas(base, jid, prontas, m);
  if (!errados.length) return;
  const { depois, recusas } = await atualizarPonto(errados.map((i) => i.aj));
  const mudou = [], igual = [];
  for (const i of errados) {
    i.nova = depois.get(i.aj)?.preDeliverStationName || "";
    if (!recusas.has(i.aj) && i.nova && i.nova !== i.atual) mudou.push(i); else igual.push(i);
  }
  if (mudou.length) {
    const fora = mudou.some((i) => !dentro(i.nova, base));
    await mandarEtiquetas(base, jid, mudou.map((i) => i.aj), m,
      `✅ *Ponto atualizado* · ${mudou.length} pacote${mudou.length > 1 ? "s" : ""}\n${mudou.map((i) => `• ${i.aj}: ${i.atual || "sem base"} → *${i.nova}*`).join("\n")}\n🏷️ Etiqueta${mudou.length > 1 ? "s" : ""} em anexo.` +
      (fora ? `\n\n📍 O que não é da ${base}: coloquem a etiqueta nova e *coloquem para devolução* como pacote que não pertence à base.` : ""));
  }
  if (igual.length) await enviar(jid, { text: `⚠️ Tentei atualizar o ponto, mas a base não mudou:\n${igual.map((i) => `• ${i.aj}: ${i.atual || "sem base"}${recusas.has(i.aj) ? ` (${recusas.get(i.aj)})` : ""}`).join("\n")}\n\nA Gisele vai verificar.` }, m);
  await paraMim(`🔄 *Atualizar ponto* · pedido do *${base}*\n${[...mudou.map((i) => `✅ ${i.aj}: ${i.atual || "?"} → ${i.nova}${i.certa && i.certa !== i.nova ? ` (pelo CEP seria ${i.certa})` : ""}`),
    ...igual.map((i) => `⚠️ ${i.aj}: continua em ${i.atual || "?"}${i.certa && i.certa !== i.atual ? ` (pelo CEP seria ${i.certa})` : ""}${recusas.has(i.aj) ? ` · ${recusas.get(i.aj)}` : ""}`)].join("\n")}`);
  log(base, `atualizar ponto: ${mudou.length} mudou, ${igual.length} não mudou · etiquetas diretas: ${prontas.length}`);
}

async function produtos(base, jid, ajs, m) {   // o que tem no pacote (só nome e quantidade; nada do destinatário)
  const lista = ajs.slice(0, MAX_PROD), ped = await pedidos(lista), linhas = [];
  for (const aj of lista) {
    const r = ped.get(aj);
    if (!r) { linhas.push(`• ${aj}: não encontrei no Express`); continue; }
    const d = await ex(`/admin/orderWaybill/${r.id}`, null, 2, "GET");
    const itens = (d?.orderItemList || []).filter((i) => i.name).map((i) => `${i.quantity || 1}x ${String(i.name).replace(/\s+/g, " ").trim().slice(0, 150)}`);
    linhas.push(`• ${aj}: ${itens.length ? itens.slice(0, 8).join("; ") + (itens.length > 8 ? ` e mais ${itens.length - 8}` : "") : "o Express não informa o produto"}`);
    await espera(PAUSA_PROD);
  }
  const resto = ajs.length - lista.length;
  await enviar(jid, { text: `📦 *Produto do pedido*\n\n${linhas.join("\n")}${resto > 0 ? `\n\n⚠️ Consulto até ${MAX_PROD} por vez. Mandem as outras ${resto} em um novo pedido.` : ""}` }, m);
  log(base, `produto informado: ${lista.length}`);
}

async function proporVirada(base, jid, ajs, m, texto, querVirar = false) {
  // Pedido de ETIQUETA (Gisele, 19/12): valida cada AJ pelo CEP (Gestão de pontos) contra a base que pediu.
  //  • cadastro já na base do CEP  -> manda a etiqueta (se a base do CEP não é a que pediu: + colocar para devolução).
  //  • cadastro em outra base       -> VIRADA para a base do CEP (aprovação da Gisele) e depois a etiqueta nova.
  if (soAtualiza(base)) return corrigirPonto(base, jid, ajs, m, querVirar);
  const ped = await pedidos(ajs);
  const forcada = baseCitada(texto);
  const fmtCep = (c) => String(c).padStart(8, "0").replace(/(\d{5})(\d{3})/, "$1-$2");
  let virar = [];
  const prontas = [], naoAchei = [];
  for (const aj of ajs) {
    const r = ped.get(aj);
    if (!r) { naoAchei.push(aj); continue; }
    const certa = (await baseDoCep(r.receiveZipcode))?.base || "";
    const atual = r.preDeliverStationName || "";
    const destino = forcada && forcada !== atual ? forcada : certa;
    if (destino && destino === atual) {
      // a base pediu VIRAR (resposta 2) mas a Gestão de pontos põe o CEP na base atual: provável erro de malha.
      // Não decide sozinho: manda para a aprovação da Gisele, sugerindo a base que atende a cidade.
      if (!querVirar) { prontas.push(aj); continue; }
      const sug = await basePelaCidade(r.receiveCity, atual);
      virar.push({ aj, cidade: r.receiveCity || "", cep: String(r.receiveZipcode || ""), atual, destino: sug, malha: true });
      continue;
    }
    virar.push({ aj, cidade: r.receiveCity || "", cep: String(r.receiveZipcode || ""), atual, destino });
  }
  if (naoAchei.length) await enviar(jid, { text: `⚠️ Não encontrei no Express: ${naoAchei.join(", ")}\nConfiram o número da AJ.` }, m);
  // GO: tenta "Atualizar o ponto" antes de pedir a virada (menos quando a própria mensagem já diz a base de destino)
  if (ATUALIZA && virar.length && !forcada) {
    try {
      const { depois } = await atualizarPonto(virar.map((i) => i.aj));
      const total = virar.length, certos = [];
      virar = virar.filter((i) => {
        const nova = depois.get(i.aj)?.preDeliverStationName || i.atual;
        if (nova !== i.atual && (i.malha || nova === i.destino)) { certos.push(`${i.aj}: ${i.atual || "?"} → ${nova}`); prontas.push(i.aj); return false; }
        i.atual = nova;
        return true;
      });
      if (certos.length) await paraMim(`🔄 *Ponto atualizado* · pedido do *${base}*\n${certos.map((x) => "✅ " + x).join("\n")}`);
      log(base, `atualizar ponto: ${certos.length} de ${total} resolvido(s) sem virada`);
    } catch (e) {
      if (e instanceof SessaoExpirada) throw e;
      log("atualizar ponto:", e.message);   // segue para a virada
    }
  }
  if (prontas.length) await mandarEtiquetas(base, jid, prontas, m);
  if (!virar.length) return;
  const id = ++st.seq;
  st.pend[id] = { base, jid, key: m.key, texto: texto.slice(0, 200), itens: virar, ts: agora() };
  const linhas = virar.map((i) => `• ${i.aj} · ${i.cidade} (${fmtCep(i.cep)}) · cadastro hoje: ${i.atual || "?"} → ${i.destino ? "*" + i.destino + "*" : "❓ sem base para esse CEP"}${i.destino && !dentro(i.destino, base) ? ` (não é da ${base}: vai para devolução)` : ""}${i.malha ? ` ⚠️ na Gestão de pontos esse CEP está na ${i.atual} (erro de malha?)` : ""}`);
  const sug = [...new Set(virar.map((i) => i.destino).filter(Boolean))].join(", ") || "a base do CEP";
  const rv = await paraMim(`🔁 *Virada #${id}* · pedido do *${base}*\n\n${linhas.join("\n")}\n\nResponda *em cima desta mensagem*:\n*1* = virar para ${sug}\n*2 GO-W-D000* = virar para outra base (escreva a base)`);
  st.pend[id].msgId = rv?.key?.id || null;
  await enviar(jid, { text: `🔎 ${virar.length > 1 ? "Estes pacotes estão cadastrados" : "Este pacote está cadastrado"} em outra base. Estou corrigindo o cadastro e já mando a etiqueta nova aqui.` }, m);
  log(base, `virada #${id} para aprovação (${virar.length}) · etiquetas diretas: ${prontas.length}`);
}

async function executarVirada(id, outra) {
  const p = st.pend[id];
  if (!p) return paraMim(`⚠️ Virada #${id} não encontrada (ou já resolvida).`);
  const arv = await bases();
  const grupos = new Map();
  for (const i of p.itens) {
    if (i.erro) continue;
    const dest = outra || i.destino;
    if (!dest) continue;
    if (!grupos.has(dest)) grupos.set(dest, []);
    grupos.get(dest).push(i.aj);
  }
  if (!grupos.size) return paraMim(`⚠️ Virada #${id}: nenhum pacote com base de destino. Responda *ok ${id} GO-W-D000* com a base.`);
  const antes = await pedidos(p.itens.map((i) => i.aj));
  const feitos = [], falhas = [];
  for (const [dest, ajs] of grupos) {
    const no = arv.get(dest);
    if (!no) { falhas.push(...ajs.map((a) => `${a} (base ${dest} não existe no Express)`)); continue; }
    const { site, canal } = no;
    const d = await ex("/order/logistics/order/client/allocationDeliverSite", {
      waybillNumbers: ajs, providerChannelCode: canal.providerChannelCode, providerChannelName: canal.providerChannelName,
      providerChannelId: canal.id, siteId: site.id, siteName: site.name, siteCode: site.code,
      providerId: site.providerId, providerName: site.providerName,
    });
    const erros = new Set((d?.failList || []).map((f) => String(f.waybillNumber || f.number || f).toUpperCase()));
    for (const a of ajs) {
      if (!erros.has(a)) { feitos.push(a); continue; }
      const f = (d.failList || []).find((x) => String(x.waybillNumber || x.number || x).toUpperCase() === a);
      falhas.push(`${a} (${f?.failReason || f?.reason || f?.msg || "recusado"})`);
    }
  }
  if (feitos.length) {
    await espera(4000);
    const depois = await pedidos(feitos);
    const iguais = feitos.filter((a) => (depois.get(a)?.labelUrl || "") === (antes.get(a)?.labelUrl || ""));
    if (iguais.length) {   // etiqueta não mudou sozinha: pede para refazer
      try { await ex("/order/logistics/order/rebuild/label", { waybillNumbers: iguais }); await espera(5000); } catch (e) { log("refazer etiqueta:", e.message); }
    }
    const destinos = [...new Set(feitos.map((a) => outra || p.itens.find((i) => i.aj === a)?.destino || ""))];
    await mandarEtiquetas(p.base, p.jid, feitos, citar(p.key, p.texto),
      `✅ *Cadastro corrigido* · ${feitos.length} pacote${feitos.length > 1 ? "s" : ""} → ${destinos.join(", ")}\n🏷️ Etiqueta${feitos.length > 1 ? "s" : ""} nova${feitos.length > 1 ? "s" : ""} em anexo.` +
      (destinos.some((d) => d && !dentro(d, p.base)) ? `\n\n📍 Não pertence${feitos.length > 1 ? "m" : ""} à ${p.base}: coloquem a etiqueta nova e *coloquem para devolução* como pacote que não pertence à base.` : ""));
  }
  if (falhas.length) await enviar(p.jid, { text: `⚠️ Não consegui virar: ${falhas.join(", ")}` }, citar(p.key, p.texto));
  await paraMim(`✅ Virada #${id}: ${feitos.length} virado(s)${falhas.length ? ` · ${falhas.length} com erro:\n${falhas.join("\n")}` : ""}`);
  log(p.base, `virada #${id}: ${feitos.length} ok, ${falhas.length} erro`);
  delete st.pend[id];
}

// ---------------------------------------------------------------- enquete do "Robô" (Gisele, 19/12)
const OPCOES = ["🏷️ 1. Gerar nova etiqueta", "🏷️ 2. Correção de etiqueta com erro de malha para nova base", "🔑 3. Gerar novo código de devolução", "📦 4. Produto do pedido"];
// 22/12: a Gisele também pode responder 1/2 no grupo da base. Só vale EM CIMA da pergunta do robô (um "1" solto
// dela numa conversa normal não pode virar etiqueta).
const minhaResposta = (jid, m, texto) => m.key.fromMe && /^\s*[12]\s*$/.test(texto) && st.perguntas[citado(m)?.stanzaId]?.jid === jid;
const chaveAguardo = (jid, m) => `${jid}|${jidNormalizedUser(m.key.participant || m.key.remoteJid || "")}`;

async function enquete(base, jid, m) {
  const r = await enviar(jid, { poll: { name: "🤖 Oi! Sou o Robô do suporte da especialista Gisele. Posso ajudar com:\n\nSelecione o número na enquete para que eu possa te ajudar.", values: OPCOES, selectableCount: 1 } }, m);
  const sec = r?.message?.messageContextInfo?.messageSecret;
  if (!r?.key?.id || !sec) { log(base, "enquete sem chave: não vou conseguir ler o voto"); return; }
  st.enquetes ??= {};
  for (const [k, e] of Object.entries(st.enquetes)) if (agora() - e.ts > 24 * 3600e3) delete st.enquetes[k];
  st.enquetes[r.key.id] = { base, jid, sec: Buffer.from(sec).toString("base64"), criador: r.key.participant || null,
                            pedido: { key: m.key, texto: textoDe(m).slice(0, 200) }, ts: agora() };
}

async function votoEnquete(m) {
  const g = m.message || {};
  const pu = g.pollUpdateMessage;
  const e = st.enquetes?.[pu?.pollCreationMessageKey?.id];
  if (!e) return false;
  // a chave depende de quem criou e de quem votou, que podem vir como número (PN) ou LID: tenta as combinações
  const lid = sock.user?.lid ? jidNormalizedUser(sock.user.lid) : null;
  const criadores = [...new Set([st.eu, lid, e.criador && jidNormalizedUser(e.criador)].filter(Boolean))];
  const p = m.key.participant || m.key.remoteJid;
  const votantes = new Set([p, m.key.participantAlt, m.key.participantPn].filter(Boolean).map((x) => jidNormalizedUser(x)));
  try { const pn = await sock.signalRepository?.lidMapping?.getPNForLID?.(p); if (pn) votantes.add(jidNormalizedUser(pn)); } catch {}
  try { const l2 = await sock.signalRepository?.lidMapping?.getLIDForPN?.(p); if (l2) votantes.add(jidNormalizedUser(l2)); } catch {}
  let voto = null;
  for (const c of criadores) for (const v of votantes) {
    if (voto) break;
    try { voto = decryptPollVote(pu.vote, { pollCreatorJid: c, pollMsgId: pu.pollCreationMessageKey.id, pollEncKey: Buffer.from(e.sec, "base64"), voterJid: v }); } catch {}
  }
  if (!voto) { log(e.base, "voto na enquete: não consegui abrir"); return true; }
  const hashes = (voto.selectedOptions || []).map((h) => Buffer.from(h).toString("hex"));
  const op = OPCOES.findIndex((o) => hashes.includes(crypto.createHash("sha256").update(o).digest("hex"))) + 1;
  if (!op) { log(e.base, "voto retirado/vazio"); return true; }
  log(e.base, `enquete: opção ${op}`);
  const orig = { key: m.key, message: { conversation: OPCOES[op - 1] } };   // responde marcando quem votou
  if (op === 3) {
    const lista = e.base.split("/");
    if (lista.length === 1) return (await codigoDevolucao(e.base, e.jid, orig), true);
    return (await pedidoDaBase(e.base, e.jid, orig, "código de devolução"), true);
  }
  st.aguardo ??= {};
  for (const [k, a] of Object.entries(st.aguardo)) if (agora() - a.ts > 2 * 3600e3) delete st.aguardo[k];
  st.aguardo[chaveAguardo(e.jid, m)] = { op, ts: agora() };
  await enviar(e.jid, { text: op === 4 ? "📦 Certo! Me mande a(s) AJ para eu dizer qual é o produto." : op === 1 ? "🏷️ Certo! Me mande a(s) AJ que precisam de etiqueta nova (pode ser mais de uma)." :
                                         "🏷️ Certo! Me mande a(s) AJ com erro de malha. Vou validar o CEP e preparar a correção para a nova base." }, orig);
  return true;
}

async function pedidoDaBase(base, jid, m, texto) {
  // avisos/comunicados (ex.: a explicação do Robô mandada nos grupos) não são pedidos
  if ((m.key.fromMe && texto.length > 350 && !citado(m)?.stanzaId) || /@all\b|como chamar o rob[oô]|novo: rob[oô]/i.test(texto)) { log(base, "comunicado: ignorado"); return; }
  // resposta EM CIMA de uma mensagem com AJs (ex.: a Gisele responde "etiqueta" na lista que a base mandou):
  // usa as AJs da mensagem citada e responde em cima dela, marcando quem pediu
  const qc = citado(m);
  const qtxt = qc?.quotedMessage ? (qc.quotedMessage.conversation || qc.quotedMessage.extendedTextMessage?.text || qc.quotedMessage.imageMessage?.caption || "") : "";
  RX_AJ.lastIndex = 0;
  if (qtxt && (qtxt.match(RX_AJ) || []).length && !(texto.match(RX_AJ) || []).length && (RX_ETQ.test(texto) || RX_DEV.test(texto))) {
    const origem = { key: { remoteJid: jid, id: qc.stanzaId, participant: qc.participant, fromMe: false }, message: { conversation: qtxt.slice(0, 200) } };
    log(base, "pedido feito respondendo uma mensagem com AJs");
    return pedidoDaBase(base, jid, origem, `${texto} ${qtxt}`);
  }
  RX_AJ.lastIndex = 0;
  const todas = [...new Set((texto.match(RX_AJ) || []).map((a) => a.toUpperCase().replace(/\s/g, "")))].filter((a) => !/^AJ(GP)?\d{2}0{6,}/.test(a));   // AJ de exemplo (AJ2600000…) não conta
  const ajs = todas.slice(0, MAX_AJ);
  const avisarLimite = async () => { if (todas.length > MAX_AJ) await enviar(jid, { text: `⚠️ Atendo até ${MAX_AJ} AJs por vez. Vou fazer as primeiras ${MAX_AJ}; mandem as outras ${todas.length - MAX_AJ} em um novo pedido.` }, m); };
  const q = citado(m);
  const t = texto.trim();
  // resposta 1 / 2 à pergunta do robô
  const resp = /^\s*(1|2)\b/.exec(t);
  if (resp && !ajs.length) {
    const p = (q?.stanzaId && st.perguntas[q.stanzaId]) || Object.values(st.perguntas).filter((x) => x.jid === jid).sort((a, b) => b.ts - a.ts)[0];
    if (!p) return;
    delete st.perguntas[p.id];
    const orig = citar(p.key, p.texto);
    if (p.tipo === "dev") {   // grupo com duas bases: 1/2 escolhe a base do código de devolução
      const b = p.bases[Number(resp[1]) - 1];
      return b ? codigoDevolucao(b, jid, orig) : undefined;
    }
    return proporVirada(base, jid, p.ajs, orig, resp[1] === "2" ? p.texto + " " + t : p.texto, resp[1] === "2");
  }
  if (RX_DEV.test(t) && !ajs.length) {
    // grupo com mais de uma base: código da base citada na mensagem, ou de todas
    const lista = base.split("/");
    if (lista.length === 1) return codigoDevolucao(base, jid, m);
    // a base foi citada (completa ou curta: "FQ003", "fq 3", "D052", "052")?
    const nt = norm(t).replace(/[\s-]/g, "");
    const cit = lista.find((b) => { const [, tipo, n] = /-W-([A-Z]+)(\d+)$/.exec(b) || []; return tipo && new RegExp(`${tipo.toLowerCase()}0*${Number(n)}(?!\\d)`).test(nt); })
      || lista.find((b) => nt.includes(String(Number(b.slice(-3))).padStart(3, "0")));
    if (cit) return codigoDevolucao(cit, jid, m);
    const r = await enviar(jid, { text: `🔑 Este grupo atende ${lista.length} bases. Para qual base é o código de devolução?\n\n${lista.map((b, i) => `*${i + 1}* = ${b}`).join("\n")}\n\nResponda com o número (de preferência respondendo esta mensagem).` }, m);
    const id = r?.key?.id || String(agora());
    st.perguntas[id] = { id, jid, base, tipo: "dev", bases: lista, key: m.key, texto: t.slice(0, 200), ts: agora() };
    log(base, "pergunta de base do código enviada");
    return;
  }
  if (!ajs.length) {
    if (RX_NOME.test(t)) {
      await enquete(base, jid, m);
      log(base, "chamaram o Robô sem pedido: enquete enviada"); return;
    }
    log(base, "mensagem sem pedido: ignorada"); return;
  }
  // só as palavras "etiqueta" e "código de devolução" disparam o robô (Gisele, 19/12)
  const ag = st.aguardo?.[chaveAguardo(jid, m)];
  if (ag && agora() - ag.ts < 2 * 3600e3) {
    delete st.aguardo[chaveAguardo(jid, m)];
    log(base, `AJs depois da enquete (opção ${ag.op})`);
    await avisarLimite();
    if (ag.op === 4) return produtos(base, jid, ajs, m);
    return proporVirada(base, jid, ajs, m, t, ag.op === 2);
  }
  if (!RX_ETQ.test(t) && !RX_NOME.test(t)) { log(base, "AJ sem a palavra etiqueta: ignorado"); return; }   // "Robô, AJ…" vale como pedido de etiqueta
  await avisarLimite();
  if (RX_NOME.test(t) && RX_PROD.test(t) && !RX_ETQ.test(t)) return produtos(base, jid, ajs, m);   // "Robô, qual o produto da AJ…"
  if (RX_VIRA.test(t)) return proporVirada(base, jid, ajs, m, t, true);   // etiqueta + erro de CEP/virar: direto para a virada
  {
    if (RX_DIRETO.test(t)) return proporVirada(base, jid, ajs, m, t);
    const lista = ajs.length > 3 ? `${ajs.slice(0, 3).join(", ")} e mais ${ajs.length - 3}` : ajs.join(", ");
    const r = await enviar(jid, { text: `🏷️ Sobre ${lista}: o que vocês precisam?\n\n*1* = precisa de uma nova etiqueta?\n*2* = precisa virar para outra base?\n\nResponda com 1 ou 2 (de preferência respondendo esta mensagem).` }, m);
    const id = r?.key?.id || String(agora());
    st.perguntas[id] = { id, jid, base, ajs, key: m.key, texto: t.slice(0, 200), ts: agora() };
    log(base, `pergunta 1/2 enviada (${ajs.length})`);
  }
}

async function comandoMeu(texto, m, jid) {
  // novo formato: responder EM CIMA da mensagem da virada com 1 (base do CEP) ou 2 GO-W-D0xx (outra base)
  const q = m && citado(m);
  const doQuote = q?.stanzaId && Object.entries(st.pend).find(([, p]) => p.msgId === q.stanzaId);
  const n = /^\s*([12])\b\s*(.*)$/.exec(texto || "");
  if (n) {
    let alvo = doQuote;
    // sem citar: vale a virada mais recente, desde que não haja pergunta 1/2 de teste aberta neste grupo
    if (!alvo && !Object.values(st.perguntas).some((x) => x.jid === jid)) alvo = Object.entries(st.pend).sort((a, b) => b[1].ts - a[1].ts)[0];
    if (alvo) {
      const [id] = alvo;
      if (n[1] === "1") { await executarVirada(id, null); return true; }
      const outra = baseCitada(n[2]);
      if (!outra) { await paraMim(`⚠️ Para virar para outra base, responda: *2 GO-W-D000* (com a base).`); return true; }
      await executarVirada(id, outra); return true;
    }
  }
  const c = /^\s*(ok|sim|nao|não|recusa(r)?)\s*#?\s*(\d+)\s*(.*)$/i.exec(texto || "");
  if (!c) return false;
  const id = c[3], p = st.pend[id];
  if (/^(ok|sim)$/i.test(c[1])) { await executarVirada(id, baseCitada(c[4]) || null); return true; }
  if (!p) { await paraMim(`⚠️ Virada #${id} não encontrada (ou já resolvida).`); return true; }
  await enviar(p.jid, { text: "❌ Pedido de virada não aprovado. Qualquer dúvida, fale com a Gisele." }, citar(p.key, p.texto));
  delete st.pend[id];
  await paraMim(`👍 Virada #${id} recusada (grupo avisado).`);
  return true;
}

// ---------------------------------------------------------------- principal
async function mapaJids() {
  const grupos = JSON.parse(fs.readFileSync("atend_grupos.json", "utf-8"));
  const todos = await sock.groupFetchAllParticipating();
  const porNome = new Map(Object.entries(todos).map(([jid, g]) => [norm(g.subject), jid]));
  const porLink = async (link) => {
    const cod = String(link || "").trim().split("?")[0].split("/").pop();
    if (!cod || cod.length < 10) return undefined;
    try { return (await sock.groupGetInviteInfo(cod))?.id; } catch { return undefined; }
  };
  const mapa = new Map();
  jidAdmin = porNome.get(norm(GRUPO_ADMIN)) || null;
  log(`canal de aprovação: ${jidAdmin ? "grupo do robô" : "Mensagem para você"}`);
  if (TESTE) {
    const jid = (await porLink(TESTE)) || porNome.get(norm(TESTE));
    if (jid) mapa.set(jid, TESTE_BASE);
    log(`MODO TESTE: só o grupo de teste (como ${TESTE_BASE})${jid ? "" : " · NÃO ACHEI o grupo de teste"}`);
    return mapa;
  }
  st.jids ??= {};
  const so = new Set(String(process.env.ATEND_SO_BASES || "").toUpperCase().split(/[\s,;]+/).filter(Boolean));
  for (const [base, g] of Object.entries(grupos)) {
    if (so.size && !so.has(base)) continue;
    let jid = (g.grupo && porNome.get(norm(g.grupo))) || (todos[st.jids[base]] ? st.jids[base] : undefined);
    if (!jid) jid = await porLink(g.link);
    if (jid && mapa.has(jid)) log(`grupo compartilhado: ${mapa.get(jid)} + ${base}`);
    if (jid) { mapa.set(jid, mapa.has(jid) ? `${mapa.get(jid)}/${base}` : base); st.jids[base] = jid; } else log(`NÃO ACHEI o grupo da ${base}`);
  }
  log(`grupos atendidos: ${mapa.size} de ${Object.keys(grupos).length}`);
  return mapa;
}

async function main() {
  await abrir();
  const id = sock.user || {};
  st.eu = jidNormalizedUser(id.id);
  eu = new Set([st.eu, id.lid && jidNormalizedUser(id.lid)].filter(Boolean));
  log("conectado (atendimento)");
  const mapa = await mapaJids();

  // espera o WhatsApp entregar o que chegou enquanto o robô estava desligado
  const fimEspera = agora() + 100000;
  while (agora() < fimEspera && !(pendentesOk && agora() - ultimaChegada > 15000)) await espera(2000);
  await espera(3000);

  // virada já aprovada pela Gisele no chat cuja execução falhou: refaz (input executar_virada)
  for (const id of String(process.env.ATEND_EXECUTAR || "").split(/[\s,]+/).filter(Boolean)) {
    try { await executarVirada(id, null); } catch (e) { log("executar virada", id, ":", e.message); await paraMim(`⚠️ Virada #${id}: erro no Express (${e.message}).`); }
  }
  for (const item of String(process.env.ATEND_PEDIDOS || "").split(";").map((x) => x.trim()).filter(Boolean)) {
    const [b, ...resto] = item.split("|"); const base = b.trim().toUpperCase(), texto = resto.join("|").trim();
    const jid = [...mapa].find(([, v]) => v.split("/").includes(base))?.[0];
    if (!jid) { log("pedido manual: grupo não achado", base); continue; }
    const m = { key: { remoteJid: jid, fromMe: true, id: "MANUAL" + agora() }, message: { conversation: texto } };
    try { log("pedido manual", base); await pedidoDaBase(mapa.get(jid), jid, m, texto); } catch (e) { log("pedido manual erro:", e.message); }
  }
  // ATEND_JANELA_MIN (variável do repositório): pula a fila atrasada, só atende o que tem menos de N minutos
  const limite = agora() - (Number(process.env.ATEND_JANELA_MIN || 0) ? Number(process.env.ATEND_JANELA_MIN) * 60e3 : JANELA_H * 3600e3);
  let feitos = 0, erroSessao = null;
  const depois = [], repetidos = new Map();   // pedidos que o Express não respondeu, para refazer daqui a pouco
  // os da fila (sessão do Express tinha caído) vão primeiro
  const fila = st.fila.splice(0);
  const refazer = Number(process.env.ATEND_REFAZER_MIN || 0) * 60e3;
  const minha = (m) => m?.key?.fromMe && Number(m.messageTimestamp || 0) * 1000 >= agora() - refazer && citado(m)?.stanzaId &&
    RX_ETQ.test(m.message?.extendedTextMessage?.text || m.message?.conversation || "");
  const lote = (msgs) => msgs.filter((m) => m?.key?.id && (!vistos.has(m.key.id) || (refazer && minha(m))) && Number(m.messageTimestamp || 0) * 1000 >= limite)
                             .sort((a, b) => Number(a.messageTimestamp) - Number(b.messageTimestamp));
  // fica CONECTADO ouvindo os grupos por ATEND_MINUTOS (o agendador do GitHub atrasa horas; ao terminar,
  // o workflow chama a próxima rodada). Sem ATEND_MINUTOS: uma passada só, como antes.
  let fim = agora() + Number(process.env.ATEND_MINUTOS || 0) * 60e3;
  let ultimoGravar = agora();
  for (let volta = 0; ; volta++) {
    await avisarLogin().catch((e) => log("aviso de login:", e.message));
    const msgs = volta === 0 ? [...fila.map((f) => f.m), ...lote(recebidas.splice(0))] : lote(recebidas.splice(0));
    for (let i = depois.length - 1; i >= 0; i--) if (agora() >= depois[i].quando) msgs.unshift(depois.splice(i, 1)[0].m);
    if (!msgs.length) {
      if (agora() >= fim) { if (volta >= 3 || !fim) break; await espera(4000); continue; }
      // O WhatsApp não entrega mensagem ao vivo para este aparelho (fica "offline" para não calar o celular
      // da Gisele): ele só recebe a fila ao CONECTAR. Então desconecta, espera e reconecta a cada ~1 min.
      if (emDia && !avisouEmDia && process.env.ATEND_JANELA_MIN) { avisouEmDia = true; await paraMim("✅ Fila do WhatsApp em dia: o Robô já está recebendo as mensagens na hora. Pode testar.").catch(() => {}); log("fila em dia: aviso enviado"); }
      gravarEstado(); ultimoGravar = agora();
      sock.ev.removeAllListeners?.("connection.update");
      sock.end?.(undefined);
      // enquanto o WhatsApp ainda está despejando fila atrasada, reconecta logo; em dia, espera 40s
      await espera(ultimaChegada && agora() - ultimaChegada < 90000 ? 5000 : 40000);
      pendentesOk = false; ultimaChegada = 0; caiu = false;
      try { await abrir(); } catch (e) { log("reconectar falhou:", e.message); break; }
      const ate = agora() + 60000;
      while (agora() < ate && !(pendentesOk && agora() - ultimaChegada > 8000)) await espera(1500);
      continue;
    }
    for (const m of msgs) {
      vistos.add(m.key.id); st.vistos.push(m.key.id);
      const jid = m.key.remoteJid, texto = textoDe(m);
      if (m.message?.pollUpdateMessage && (mapa.has(jid) || jid === jidAdmin)) {
        if (erroSessao) { st.fila.push({ m, ts: agora() }); continue; }
        try { if (await votoEnquete(m)) feitos++; } catch (e) { log("voto na enquete: erro", e.message); }
        continue;
      }
      if (!texto) {
        if (mapa.has(jid) || jid === jidAdmin) log(`msg sem texto em ${mapa.get(jid) || "canal"}: ${m.messageStubType ? "stub " + m.messageStubType + " " + (m.messageStubParameters || []).join(" ") : Object.keys(m.message || {}).join(",") || "vazia"}`);
        continue;
      }
      // 21/12: se o login do Express estiver vencido, o pedido volta para a fila COM o contexto (voto da enquete e
      // pergunta 1/2 em aberto). Antes ele voltava sem, e era ignorado quando o login era renovado.
      const chave = chaveAguardo(jid, m), ctx = { aguardo: st.aguardo?.[chave], perguntas: { ...st.perguntas } };
      try {
        if (m.key.fromMe && (eu.has(jidNormalizedUser(jid)) || (jidAdmin && jid === jidAdmin))) {
          if (erroSessao) { st.fila.push({ m, ts: agora() }); continue; }   // comando da Gisele também espera o login
          const foi = await comandoMeu(texto, m, jid);
          // modo teste: no grupo do robô, o que não é ok/nao vale como pedido de base (TESTE_BASE)
          // no grupo do robô, o que não é comando de virada vale como pedido de TESTE (fingindo ser a TESTE_BASE)
          if (!foi && jid === jidAdmin) { log("msg no grupo do robô -> pedido de teste"); await pedidoDaBase(TESTE_BASE, jid, m, texto); }
          else log(foi ? "msg no canal: comando de virada" : "msg no canal: não é comando");
        }
        else if ((!m.key.fromMe || TESTE || RX_ETQ.test(texto) || RX_DEV.test(texto) || RX_NOME.test(texto) || st.aguardo?.[chaveAguardo(jid, m)] || minhaResposta(jid, m, texto)) && mapa.has(jid)) { if (erroSessao) { st.fila.push({ m, ts: agora() }); continue; } log(`msg no grupo ${mapa.get(jid)}`); await pedidoDaBase(mapa.get(jid), jid, m, texto); }
        else continue;
        feitos++;
      } catch (e) {
        if (e instanceof SessaoExpirada) {
          erroSessao = e; st.fila.push({ m, ts: agora() });
          // 24/12: o login novo só é lido no começo da rodada. Com ele vencido, encerra em 5 min (e não em 55) para a
          // próxima rodada já pegar o login renovado e atender a fila.
          fim = Math.min(fim, agora() + 5 * 60e3);
          if (ctx.aguardo) (st.aguardo ??= {})[chave] = { ...ctx.aguardo, ts: agora() };
          for (const [k, p] of Object.entries(ctx.perguntas)) st.perguntas[k] ??= p;
          log(`login do Express vencido: pedido guardado na fila (${mapa.get(jid) || "canal"})`);
          continue;
        }
        // só pedido de grupo e só consulta que o Express não respondeu; comando da Gisele não repete sozinho
        const vez = (repetidos.get(m.key.id) || 0) + 1;
        if (e instanceof Passageiro && mapa.has(jid) && vez <= 3) {
          repetidos.set(m.key.id, vez);
          if (ctx.aguardo) (st.aguardo ??= {})[chave] = { ...ctx.aguardo, ts: agora() };
          for (const [k, p] of Object.entries(ctx.perguntas)) st.perguntas[k] ??= p;
          depois.push({ m, quando: agora() + vez * 120e3 });
          log(`Express não respondeu (${mapa.get(jid)}): tenta de novo em ${vez * 2} min`);
          continue;
        }
        log("erro ao atender:", e.message);
        await paraMim(`⚠️ Não consegui concluir o comando "${texto.slice(0, 40)}": ${e.message}`).catch(() => {});
      }
    }
    if (erroSessao && agora() - st.avisoSessao > 3 * 3600e3) {
      st.avisoSessao = agora();
      await emailLogin("venceu").catch(() => {});
      await paraMim("⚠️ Atendimento dos grupos: a sessão do Express venceu. Faça o login (ENTRAR_SRM_E_EXPRESS) para eu responder os pedidos que estão na fila.").catch(() => {});
    }
    gravarEstado(); ultimoGravar = agora();
    await espera(4000);
  }
  if (erroSessao && agora() - st.avisoSessao > 3 * 3600e3) {
    st.avisoSessao = agora();
    await emailLogin("venceu").catch(() => {});
    await paraMim("⚠️ Atendimento dos grupos: a sessão do Express venceu. Faça o login (ENTRAR_SRM_E_EXPRESS) para eu responder os pedidos que estão na fila.").catch(() => {});
  }
  for (const d of depois.splice(0)) st.fila.push({ m: d.m, ts: agora() });   // a rodada acabou antes: a próxima atende
  log(`FIM: ${feitos} mensagem(ns) tratada(s)${erroSessao ? " · sessão do Express vencida (fila: " + st.fila.length + ")" : ""}`);
  gravarEstado();
  await espera(3000);
  sock.end?.(undefined);
  return 0;
}

export { pedidoDaBase, baseDoCep, pdfEtiquetas, baseCitada, RX_DEV, RX_VIRA, RX_ETQ, RX_DIRETO, st };
export const _teste = { codigoDevolucao, usarSock: (x) => { sock = x; }, produtos, atualizarPonto, votoEnquete, OPCOES, ufDoCep };
if (process.argv[1] && import.meta.url.endsWith(process.argv[1].replace(/\\/g, "/").split("/").pop())) main().then((c) => process.exit(c)).catch((e) => {
  log("ERRO:", e.message);
  try { gravarEstado(); } catch { /* nada */ }
  process.exit(/parear/.test(e.message) ? 0 : 1);   // ainda não pareado: não é falha (evita alerta a cada 10 min)
});
