// enviar.mjs - manda a mensagem de cada base no grupo de WhatsApp dela.
//
// MODO=parear  -> pede um "código de pareamento" para o número em WA_TELEFONE e grava em codigo.txt
//                 (a Gisele digita o código no celular: WhatsApp > Dispositivos conectados >
//                 Conectar dispositivo > Conectar com número de telefone). A sessão fica em auth/.
// MODO=enviar  -> lê mensagens.json e envia. Pausa aleatória entre os grupos (parecer gente).
// MODO=expedicao -> igual ao enviar, mas com as mensagens da expedição do GO-74 (ler_expedicao.py)
// MODO=evolucao -> igual ao enviar, com a aba 📈 EVOLUÇÃO da matriz (rodadas 14h18 / 19h11 / 23h23)
// MODO=vigia   -> só conecta e confere se a conta continua pareada (21h, avisa antes do envio)
// MODO=grupos  -> só lista quantos grupos a conta tem e quais bases acharam grupo (não envia nada).
// MODO=raiox   -> igual ao enviar, com o Raio-X do backlog de cada base de GO e DF (raiox.py): resumo + lista em partes
// MODO=sladia  -> igual ao enviar, com os pacotes que vencem hoje em cada base de GO e DF (sladia.py)
// MODO=torre   -> igual ao enviar, com a torre de controle de cada base de GO e DF (torre.py)
// MODO=resultado -> igual ao enviar, com o resultado do dia da torre (resultado.py, 18h18)
// GRUPO_TESTE  -> se preenchido (nome do grupo), TODAS as mensagens vão para esse grupo (teste).
// Destino pode ser também uma PESSOA: telefone com DDD na coluna do grupo (ex.: linha DIRETORIA).
//
// O log é PÚBLICO (repositório público): aqui só aparecem códigos de base e contagens,
// nunca o texto das mensagens, nomes de grupos, números ou o código de pareamento.
import fs from "node:fs";
import { execFileSync } from "node:child_process";
import pino from "pino";
import * as B from "@whiskeysockets/baileys";

const makeWASocket = B.makeWASocket || B.default?.default || B.default;
const { useMultiFileAuthState, DisconnectReason, fetchLatestBaileysVersion, fetchLatestWaWebVersion, Browsers } = B;

const MODO = (process.env.MODO || "enviar").toLowerCase();
const AUTH = process.env.AUTH_DIR || "auth";
const PAUSA_MIN = +(process.env.PAUSA_MIN || 8), PAUSA_MAX = +(process.env.PAUSA_MAX || 15);
const GRUPO_TESTE = (process.env.GRUPO_TESTE || "").trim();
const espera = (ms) => new Promise((r) => setTimeout(r, ms));
const norm = (s) => String(s || "").normalize("NFD").replace(/[̀-ͯ]/g, "").replace(/\s+/g, " ").trim().toUpperCase();
const log = (...a) => console.log(new Date().toLocaleTimeString("pt-BR", { timeZone: "America/Sao_Paulo" }), ...a);

async function conectar() {
  const { state, saveCreds } = await useMultiFileAuthState(AUTH);
  let version;
  // 01/12: versão ATUAL do WhatsApp Web (do site do WhatsApp). A do projeto da biblioteca ficou velha e o WhatsApp
  // passou a recusar a conexão (erro 405 em todas as tentativas desde 30/11 21h). Se o site não responder, usa a da biblioteca.
  try { if (fetchLatestWaWebVersion) ({ version } = await fetchLatestWaWebVersion()); } catch { version = undefined; }
  if (!version) { try { ({ version } = await fetchLatestBaileysVersion()); } catch { /* usa a padrão da biblioteca */ } }
  log("versão do WhatsApp Web:", (version || []).join("."));
  const sock = makeWASocket({
    version, auth: state, logger: pino({ level: "silent" }), browser: Browsers.ubuntu("Chrome"),
    markOnlineOnConnect: false, syncFullHistory: false, printQRInTerminal: false,
  });
  sock.ev.on("creds.update", saveCreds);
  sock.ev.on("connection.update", (u) => {
    if (u.connection === "close") { sock.caiu = true; sock.codigoQueda = u.lastDisconnect?.error?.output?.statusCode; }
  });
  return { sock, state };
}

// abre a conexão; reconecta 1x quando o WhatsApp pede "restart" (acontece logo depois do pareamento)
async function abrir({ parear = false, prazoMs = 240000 } = {}) {
  const fim = Date.now() + prazoMs;
  for (let tentativa = 1; tentativa <= 4 && Date.now() < fim; tentativa++) {
    // pareando e ainda não registrado: começa sempre do zero (sessão pela metade faz o WhatsApp recusar)
    if (parear && fs.existsSync(`${AUTH}/creds.json`)) {
      const c = JSON.parse(fs.readFileSync(`${AUTH}/creds.json`, "utf-8"));
      if (!c.me) fs.rmSync(AUTH, { recursive: true, force: true });
    }
    const { sock, state } = await conectar();
    let pediuCodigo = false;
    const r = await new Promise((resolve) => {
      const t = setTimeout(() => resolve({ ok: false, motivo: "tempo esgotado" }), Math.max(1000, fim - Date.now()));
      sock.ev.on("connection.update", async (u) => {
        if (u.qr && parear && !pediuCodigo && !state.creds.me) {
          pediuCodigo = true;
          const tel = String(process.env.WA_TELEFONE || "").replace(/\D/g, "");
          if (!tel) { clearTimeout(t); return resolve({ ok: false, motivo: "WA_TELEFONE vazio" }); }
          try {
            const codigo = await sock.requestPairingCode(tel);
            fs.writeFileSync("codigo.txt", codigo);
            // e-mail NA HORA (antes: só saía quando o robô desistia de esperar)
            try { execFileSync("python", ["relatorio.py", "codigo"], { stdio: "ignore", timeout: 60000 }); }
            catch { log("falhou o e-mail do código"); }
            log(`código ${tentativa} gerado e enviado por e-mail. Aguardando você digitar no celular...`);
          } catch (e) { clearTimeout(t); return resolve({ ok: false, motivo: "não gerou o código: " + e.message }); }
        } else if (u.qr && !parear) {
          clearTimeout(t); return resolve({ ok: false, deslogado: true, motivo: "sessão não existe ou caiu (precisa parear)" });
        }
        if (u.connection === "open") { clearTimeout(t); resolve({ ok: true, sock }); }
        if (u.connection === "close") {
          const cod = u.lastDisconnect?.error?.output?.statusCode;
          clearTimeout(t);
          // pareando: código venceu (408) ou foi recusado -> tenta de novo com código novo
          if (parear && !state.creds.me) return resolve({ ok: false, reconectar: true, motivo: "código venceu, gerando outro (" + cod + ")" });
          if (cod === DisconnectReason.loggedOut) return resolve({ ok: false, deslogado: true, motivo: "o WhatsApp desconectou este aparelho" });
          resolve({ ok: false, reconectar: true, motivo: "conexão fechada (" + cod + ")" });
        }
      });
    });
    if (r.ok) return r.sock;
    if (!r.reconectar) return Promise.reject(Object.assign(new Error(r.motivo), { deslogado: !!r.deslogado }));
    log("reconectando:", r.motivo);
    sock.end?.(undefined);
    await espera(3000);
  }
  throw new Error("não conectou no tempo");
}

async function mapaGrupos(sock) {
  const todos = await sock.groupFetchAllParticipating();
  const porNome = new Map();
  for (const [jid, g] of Object.entries(todos)) porNome.set(norm(g.subject), jid);
  return { porNome, total: Object.keys(todos).length };
}

let jidTeste;
async function porLink(sock, link) {
  const cod = String(link || "").trim().split("?")[0].split("/").pop();
  if (!cod || cod.length < 10) return undefined;
  try { const info = await sock.groupGetInviteInfo(cod); return info?.id; } catch { return undefined; }
}

async function jidDoGrupo(sock, item, porNome) {
  if (GRUPO_TESTE) {   // aceita o link de convite ou o nome do grupo de teste
    if (jidTeste === undefined) jidTeste = (await porLink(sock, GRUPO_TESTE)) || porNome.get(norm(GRUPO_TESTE)) || null;
    return jidTeste || undefined;
  }
  // mensagem direta para uma PESSOA: telefone com DDD no campo do grupo ou do link (ex.: 61 99999-9999)
  for (const campo of [item.grupo, item.link]) {
    const dig = String(campo || "").replace(/\D/g, "");
    if (/^[\d\s()+.-]+$/.test(String(campo || "").trim()) && dig.length >= 10 && dig.length <= 13) {
      const num = dig.length <= 11 ? "55" + dig : dig;
      // 02/01: tenta também com e sem o 9 do celular
      const outro = num.length === 12 ? num.slice(0, 4) + "9" + num.slice(4) : num.length === 13 && num[4] === "9" ? num.slice(0, 4) + num.slice(5) : null;
      for (const n of [num, outro].filter(Boolean)) {
        try { const [r] = await sock.onWhatsApp(n); if (r?.exists) return r.jid; } catch { /* número sem WhatsApp */ }
      }
      return undefined;
    }
  }
  const cod = (item.link || "").trim().split("?")[0].split("/").pop();
  if (cod && cod.length >= 10) {
    try { const info = await sock.groupGetInviteInfo(cod); if (info?.id) return info.id; } catch { /* tenta pelo nome */ }
  }
  return item.grupo ? porNome.get(norm(item.grupo)) : undefined;
}

async function main() {
  if (MODO === "parear") {
    fs.rmSync(AUTH, { recursive: true, force: true });   // pareamento sempre começa do zero
    const sock = await abrir({ parear: true, prazoMs: 600000 });
    log("PAREADO: sessão salva.");
    await espera(5000);   // deixa gravar as chaves
    sock.end?.(undefined);
    return 0;
  }

  let sock = await abrir({ prazoMs: 120000 });
  log("conectado ao WhatsApp");
  if (MODO === "vigia") {   // vigia das 21h: só confere se a conta continua pareada (não lê matriz, não envia)
    fs.writeFileSync("resultado.json", JSON.stringify([{ base: "-", status: "conectado" }]));
    await espera(3000);
    sock.end?.(undefined);
    return 0;
  }
  await espera(4000);
  const { porNome, total } = await mapaGrupos(sock);
  const itens = JSON.parse(fs.readFileSync("mensagens.json", "utf-8"));
  log(`grupos na conta: ${total} · bases na matriz: ${itens.length}${GRUPO_TESTE ? " · MODO TESTE (tudo no grupo de teste)" : ""}`);

  if (MODO === "hub") log("grupo final encontrado:", porNome.has(norm(process.env.HUB_GRUPO)) ? "sim" : "NÃO");
  // 21/12: a conexão caiu no meio da evolução das 18h08 e as 50 bases seguintes falharam. Agora reconecta e continua.
  let quedas = 0;
  const garantirConexao = async () => {
    if (!sock.caiu) return;
    if (++quedas > 8) throw new Error("conexão caindo sem parar");
    log(`conexão caiu (${sock.codigoQueda ?? "?"}): reconectando`);
    sock.end?.(undefined);
    await espera(5000);
    sock = await abrir({ prazoMs: 120000 });
    await espera(4000);
    log("reconectado");
  };

  const resultado = [];
  const fila = itens.map((it) => ({ it, vez: 1 }));
  while (fila.length) {
    const { it, vez } = fila.shift();
    try { await garantirConexao(); } catch (e) {   // sem conexão: registra quem faltou e encerra
      log("não reconectou:", e.message);
      for (const x of [it, ...fila.map((f) => f.it)]) resultado.push({ base: x.base, status: "falhou: sem conexão" });
      break;
    }
    if (!GRUPO_TESTE && !it.grupo && !it.link) { resultado.push({ base: it.base, status: "sem grupo configurado" }); continue; }
    const jid = await jidDoGrupo(sock, it, porNome);
    if (!jid) { resultado.push({ base: it.base, status: "grupo não encontrado" }); log(it.base, "grupo não encontrado"); continue; }
    if (MODO === "grupos") { resultado.push({ base: it.base, status: "grupo ok (não enviado)" }); continue; }
    try {
      await sock.presenceSubscribe(jid).catch(() => {});
      await sock.sendPresenceUpdate("composing", jid).catch(() => {});
      await espera(1500 + Math.random() * 2000);
      // 21/12: marcar pessoas (it.mencoes = números). Resolve o jid no WhatsApp (com e sem o 9 do celular).
      const mencoes = [];
      for (const n of it.mencoes || []) {
        const d = String(n).replace(/\D/g, "");
        const tent = [d, d.length === 12 ? d.slice(0, 4) + "9" + d.slice(4) : d.length === 13 ? d.slice(0, 4) + d.slice(5) : null].filter(Boolean);
        for (const t of tent) {
          const r = await sock.onWhatsApp(t).catch(() => []);
          if (r?.[0]?.exists) { mencoes.push(r[0].jid); break; }
        }
      }
      // 29/12 (Gisele): it.todos = marca todo mundo do grupo, para a mensagem aparecer até para quem silenciou
      if (it.todos) {
        const g = await sock.groupMetadata(jid).catch(() => null);
        for (const p of g?.participants || []) mencoes.push(p.id);
        log(it.base, `@todos: ${mencoes.length} pessoas`);
      }
      const texto = it.todos ? "@todos\n" + it.texto : mencoes.length ? mencoes.map((j) => "@" + j.split("@")[0]).join(" ") + "\n" + it.texto : it.texto;
      // it.enquete = {nome, opcoes, varias}: manda a enquete (varias = pode marcar mais de uma opção) no lugar do texto
      if (it.enquete) await sock.sendMessage(jid, { poll: { name: it.enquete.nome, values: it.enquete.opcoes, selectableCount: it.enquete.varias ? 0 : 1 } });
      else if (it.imagem) await sock.sendMessage(jid, { image: fs.readFileSync(it.imagem), caption: it.texto });   // 24/12: imagens do HUB
      else await sock.sendMessage(jid, mencoes.length ? { text: texto, mentions: mencoes } : { text: texto });
      if ((it.mencoes || []).length) log(it.base, `marcados: ${mencoes.length} de ${it.mencoes.length}`);
      // fechamento do mês: o PDF da base logo depois da mensagem
      if (it.pdf && fs.existsSync(it.pdf)) {
        await espera(2500 + Math.random() * 2000);
        await sock.sendMessage(jid, { document: fs.readFileSync(it.pdf), mimetype: "application/pdf", fileName: it.pdf.split(/[\\/]/).pop() });
        fs.rmSync(it.pdf, { force: true });   // enviado: o PDF não fica guardado (a etapa final também apaga a pasta pdf)
      }
      await sock.sendPresenceUpdate("paused", jid).catch(() => {});
      resultado.push({ base: it.base, status: "enviado", hora: new Date().toISOString() });
      log(it.base, "enviado");
    } catch (e) {
      // só repete quando a conexão estava fechada (a mensagem não saiu); outro erro não repete, para não duplicar
      if (vez === 1 && (sock.caiu || /connection closed/i.test(e.message))) {
        sock.caiu = true;
        log(it.base, "conexão fechada: tenta de novo");
        fila.unshift({ it, vez: 2 });
        continue;
      }
      resultado.push({ base: it.base, status: "falhou: " + e.message });
      log(it.base, "falhou:", String(e.message).slice(0, 60));
    }
    if (it.continua) { await espera(3000 + Math.random() * 2000); continue; }   // próxima parte é da mesma base: pausa curta
    await espera((PAUSA_MIN + Math.random() * (PAUSA_MAX - PAUSA_MIN)) * 1000);
  }
  fs.writeFileSync("resultado.json", JSON.stringify(resultado, null, 1));
  const env = resultado.filter((r) => r.status === "enviado").length;
  // marca o dia como enviado (as outras tentativas agendadas da manhã não mandam de novo)
  // envio avulso (só algumas bases, ex.: teste da DIRETORIA) NÃO trava o envio do dia para as bases
  if (MODO === "enviar" && !GRUPO_TESTE && !String(process.env.SO_BASES || "").trim() && env > 0) fs.writeFileSync("enviado.txt", new Date().toISOString());
  // expedição do GO-74 (06h e 19h): trava por turno, separada da mensagem das 09h
  if (MODO === "expedicao" && !GRUPO_TESTE && !String(process.env.SO_BASES || "").trim() && env > 0) fs.writeFileSync("exped.txt", new Date().toISOString());
  // evolução do dia: trava por rodada (a mesma rodada não sai duas vezes, mesmo com o Despertador duplicado)
  if (MODO === "evolucao" && !GRUPO_TESTE && !String(process.env.SO_BASES || "").trim() && env > 0) fs.writeFileSync("evol.txt", new Date().toISOString());
  // fechamento do mês: trava por mês · aviso de senha: trava por turno (só vai para o grupo de teste)
  if (MODO === "fechamento" && !GRUPO_TESTE && !String(process.env.SO_BASES || "").trim() && env > 0) fs.writeFileSync("fech.txt", new Date().toISOString());
  if (MODO === "senhas" && env > 0) fs.writeFileSync("senha.txt", new Date().toISOString());
  if (MODO === "plano" && !GRUPO_TESTE && !String(process.env.SO_BASES || "").trim() && env > 0) fs.writeFileSync("plano.txt", new Date().toISOString());
  if ((MODO === "raiox" || MODO === "sladia" || MODO === "torre" || MODO === "resultado") && !GRUPO_TESTE && !String(process.env.SO_BASES || "").trim() && env > 0) fs.writeFileSync(MODO + ".txt", new Date().toISOString());   // Raio-X do backlog: trava por horário
  if (MODO === "hub" && !GRUPO_TESTE && env > 0) fs.writeFileSync("hub.txt", new Date().toISOString());   // imagens do HUB: trava por horário
  // aviso de devolução: trava por dia (o automático das 08:30 não repete o que já foi mandado no dia)
  if (MODO === "aviso" && !GRUPO_TESTE && !String(process.env.SO_BASES || "").trim() && env > 0) fs.writeFileSync("aviso.txt", new Date().toISOString());
  log(`FIM: ${env} enviadas · ${resultado.length - env} não enviadas`);
  await espera(3000);
  sock.end?.(undefined);
  return resultado.some((r) => r.status.startsWith("falhou") || r.status === "grupo não encontrado") ? 1 : 0;
}

main().then((c) => process.exit(c)).catch((e) => {
  log("ERRO:", e.message);
  fs.writeFileSync("resultado.json", JSON.stringify([{ base: "-", status: (e.deslogado ? "DESLOGADO: " : "ERRO: ") + e.message }]));
  process.exit(e.deslogado ? 2 : 1);
});
