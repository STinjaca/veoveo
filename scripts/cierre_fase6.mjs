#!/usr/bin/env node
/*
 * Prueba de cierre de la fase 6: la consola contra el juego sin robot.
 *
 *   make cierre-fase6            (compila en el contenedor y corre este script en el Mac)
 *
 * 1. Lanza en el contenedor `juego_sin_robot.launch.py bridge:=true` con una sesión de
 *    prueba en modo llm (práctica y 3 rondas) y publica rosbridge en el Mac.
 * 2. Abre las dos vistas de la consola (host/console/index.html) en Chrome sin ventana,
 *    con Playwright, y hace clic en sus botones como el tallerista y el operador.
 * 3. "La clase" (este script, por rosbridge) responde los turnos como el mic_client:
 *    mic_event unmute y mute, y la transcripción en /veoveo/asr. Frases inventadas.
 * 4. Verifica en el JSONL del event_logger lo que hizo la consola.
 *
 * Guion (modo llm):
 *   0  práctica: acierto; el operador confirma el retiro
 *   1  el operador veta la pista 1; el tallerista pausa, reanuda y repite;
 *      el operador marca sin registro al puesto del turno; fallo;
 *      fallo y el operador corrige la transcripción; fallo → pista 2 del LLM;
 *      el operador veta la pista 2; con el juez LLM caído, un intento queda para
 *      revisión y el operador lo corrige a acierto; retiro
 *   2  el tallerista salta la ronda; retiro
 *   3  el tallerista termina la sesión
 */

import { spawn, spawnSync } from 'node:child_process';
import { createRequire } from 'node:module';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath, pathToFileURL } from 'node:url';

const RAIZ = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const require = createRequire(path.join(RAIZ, 'host/console/package.json'));
const { chromium } = require('playwright-core');

const CONTENEDOR = 'veoveo-cierre-fase6';
const SESION = 'cierre-fase6';
const DIR_LOGS = path.join(RAIZ, 'logs', SESION);           // logs/ está en .gitignore
const DIR_LOGS_CONT = `/workspace/veoveo_ws/src/veoveo/logs/${SESION}`;
const FALLIDOS = ['la gorra', 'el dado', 'el zapato', 'el banano', 'la esponja'];

function args() {
  const a = { port: 9097, compose: 'docker compose -f docker/compose.yaml -p veoveo', seed: 5 };
  const v = process.argv.slice(2);
  for (let i = 0; i < v.length; i += 2) {
    a[v[i].replace(/^--/, '')] = v[i + 1];
  }
  a.port = Number(a.port);
  a.seed = Number(a.seed);
  return a;
}

const dormir = (ms) => new Promise((r) => { setTimeout(r, ms); });

async function hasta(pred, ms, que) {
  const fin = Date.now() + ms;
  while (Date.now() < fin) {
    const v = await pred();
    if (v) {
      return v;
    }
    await dormir(50);
  }
  throw new Error(`timeout (${ms / 1000} s) esperando ${que}`);
}

// ------------------------------------------------------------------ sesión de prueba

function sessionDePrueba() {
  let s = fs.readFileSync(path.join(RAIZ, 'veoveo/config/session.yaml'), 'utf8');
  const cambios = [
    [/^sesion: .*$/m, `sesion: ${SESION}`],
    [/^n_puestos: .*$/m, 'n_puestos: 6'],
    [/^rondas: .*$/m, 'rondas: 3'],
    [/^sin_registro: .*$/m, 'sin_registro: []'],
    [/^modo: .*$/m, 'modo: llm'],
    [/^curso: .*$/m, 'curso: CF6'],
  ];
  for (const [re, nuevo] of cambios) {
    if (!re.test(s)) {
      throw new Error(`session.yaml sin ${re}`);
    }
    s = s.replace(re, nuevo);
  }
  return s;
}

// ------------------------------------------------------------------ rosbridge

/** Cliente mínimo del protocolo de rosbridge (WebSocket nativo de Node). */
class Puente {
  constructor(url) {
    this.url = url;
    this.handlers = {};
    this.pendientes = {};
    this.anunciados = new Set();
    this.seq = 0;
  }

  async conectar(ms) {
    await hasta(() => new Promise((ok) => {
      const ws = new WebSocket(this.url);
      ws.onopen = () => { this.ws = ws; ok(true); };
      ws.onerror = () => ok(false);
    }), ms, `rosbridge en ${this.url}`);
    this.ws.onmessage = (m) => {
      const d = JSON.parse(m.data);
      if (d.op === 'publish' && this.handlers[d.topic]) {
        this.handlers[d.topic](JSON.parse(d.msg.data));
      } else if (d.op === 'service_response' && this.pendientes[d.id]) {
        this.pendientes[d.id](d);
        delete this.pendientes[d.id];
      }
    };
  }

  enviar(o) {
    this.ws.send(JSON.stringify(o));
  }

  suscribir(topic, cb) {
    this.handlers[topic] = cb;
    this.enviar({ op: 'subscribe', topic, type: 'std_msgs/msg/String' });
  }

  publicar(topic, obj) {
    if (!this.anunciados.has(topic)) {
      this.enviar({ op: 'advertise', topic, type: 'std_msgs/msg/String' });
      this.anunciados.add(topic);
    }
    this.enviar({ op: 'publish', topic, msg: { data: JSON.stringify(obj) } });
  }

  servicio(service, argumentos, ms = 10000) {
    const id = `s${(this.seq += 1)}`;
    return new Promise((ok, mal) => {
      const t = setTimeout(() => mal(new Error(`sin respuesta de ${service}`)), ms);
      this.pendientes[id] = (d) => { clearTimeout(t); ok(d); };
      this.enviar({ op: 'call_service', id, service, args: argumentos });
    });
  }

  cerrar() {
    if (this.ws) {
      this.ws.close();
    }
  }
}

/** La clase: responde los turnos que abre el game_manager, como el mic_client. */
class Clase {
  constructor(puente) {
    this.p = puente;
    this.state = {};
    this.ultimoTurno = null;
    this.eventos = [];
    puente.suscribir('/veoveo/state', (d) => { this.state = d; });
    puente.suscribir('/veoveo/events', (d) => { this.eventos.push(d); });
  }

  /** El siguiente turno abierto. El game_manager cambia `turn_id` en el mismo paso en
   *  que abre el turno, así que basta el estado (transient local, sin pérdidas). */
  async turno(ms = 20000) {
    await hasta(() => this.state.estado === 'espera_intento' && this.state.turn_id
      && this.state.turn_id !== this.ultimoTurno, ms,
    `un turno nuevo (estado ${this.state.estado}, turn_id ${this.state.turn_id})`);
    this.ultimoTurno = this.state.turn_id;
    return { turn_id: this.state.turn_id, seat: this.state.seat };
  }

  pensando() {
    return this.eventos.filter((e) => e.tipo === 'reaccion' && e.momento === 'pensando').length;
  }

  async decir(turno, texto) {
    const t = Date.now() / 1000;
    const antes = this.pensando();
    this.p.publicar('/veoveo/mic_event', { turn_id: turno.turn_id, evento: 'unmute' });
    await dormir(50);
    this.p.publicar('/veoveo/mic_event', { turn_id: turno.turn_id, evento: 'mute' });
    await hasta(() => this.pensando() > antes, 5000, 'la frase de pensando');
    this.p.publicar('/veoveo/asr', { turn_id: turno.turn_id, seat: turno.seat, text: texto,
      t_unmute: t, t_mute: t + 1.0, stt_ms: 120 });
  }

  async evento(pred, ms, que) {
    return hasta(() => this.eventos.find(pred), ms, que);
  }

  async estado(estado, ms = 20000) {
    await hasta(() => this.state.estado === estado, ms, `estado ${estado}`);
  }

  async param(nodo, nombre, valor) {
    const r = await this.p.servicio(`/${nodo}/set_parameters`, {
      parameters: [{ name: nombre, value: { type: 4, string_value: valor } }] });
    if (!r.result || !r.values.results[0].successful) {
      throw new Error(`${nodo} ${nombre}=${valor}: ${JSON.stringify(r)}`);
    }
  }

  nombreObjeto() {
    return String(this.state.objeto || '').replace(/_/g, ' ');
  }

  fallidos() {
    return FALLIDOS.filter((f) => !f.endsWith(` ${this.nombreObjeto()}`));
  }
}

// ------------------------------------------------------------------ consola

async function abrirVista(navegador, vista, port) {
  const page = await navegador.newPage();
  const url = pathToFileURL(path.join(RAIZ, 'host/console/index.html'));
  url.search = `?vista=${vista}&ws=ws://localhost:${port}`;
  const errores = [];
  page.on('pageerror', (e) => errores.push(String(e)));
  await page.goto(url.href);
  page.errores = errores;
  return page;
}

async function clic(page, selector, dosVeces = false) {
  const b = page.locator(selector);
  await b.waitFor({ state: 'attached', timeout: 15000 });
  await hasta(() => b.isEnabled(), 15000, `${selector} habilitado`);
  await b.click();
  if (dosVeces) {               // botones que piden confirmación
    await hasta(async () => (await b.textContent()).includes('¿Seguro?'), 3000,
      `confirmación de ${selector}`);
    await b.click();
  }
}

/** El tallerista nunca ve el objeto elegido (diseño § Interfaces, /veoveo/state). */
async function sinObjeto(tallerista, clase, fallos) {
  const nombre = clase.nombreObjeto();
  const texto = (await tallerista.locator('body').innerText()).toLowerCase();
  if (nombre && texto.includes(nombre.toLowerCase())) {
    fallos.push(`la vista del tallerista muestra el objeto (${nombre})`);
  }
}

// ------------------------------------------------------------------ guion

async function jugar(clase, tallerista, operador, fallos, marcas) {
  await clic(operador, '[data-cmd="start"]');

  // 0: práctica
  let t = await clase.turno(60000);
  await sinObjeto(tallerista, clase, fallos);
  if ((await operador.locator('#o-objeto').textContent()) !== clase.nombreObjeto()) {
    fallos.push('la vista del operador no muestra el objeto elegido');
  }
  await clase.decir(t, `creo que es la ${clase.nombreObjeto()}`);
  await clase.estado('retiro');
  await clic(operador, '[data-cmd="retirado"]');

  // 1: vetos, pausa, sin registro, correcciones
  t = await clase.turno();
  marcas.objeto1 = clase.state.objeto;
  await sinObjeto(tallerista, clase, fallos);
  const malos = clase.fallidos();
  await clic(operador, '#o-pistas [data-cmd="veto_clue"][data-k="1"]');
  await clase.evento((e) => e.tipo === 'pista_vetada' && e.k === 1, 5000, 'pista_vetada k=1');

  await clic(tallerista, '[data-cmd="pause"]');
  await hasta(async () => tallerista.locator('#t-pausa').isVisible(), 5000, 'aviso de pausa (tallerista)');
  await hasta(async () => operador.locator('#o-pausa').isVisible(), 5000, 'aviso de pausa (operador)');
  await dormir(1500);
  await clic(tallerista, '[data-cmd="resume"]');
  await hasta(async () => !(await tallerista.locator('#t-pausa').isVisible()), 5000, 'fin de la pausa');
  await clic(tallerista, '[data-cmd="repeat"]');

  marcas.sinRegistro = t.seat;
  await clic(operador, `#o-puestos [data-seat="${t.seat}"]`, true);
  await hasta(() => (clase.state.sin_registro || []).includes(t.seat), 5000, 'puesto sin registro');
  await clase.decir(t, malos[0]);

  t = await clase.turno();
  marcas.transcripcion = [malos[1], malos[2]];
  await clase.decir(t, malos[1]);
  await hasta(() => clase.state.ultimo_juicio && clase.state.ultimo_juicio.turn_id === t.turn_id,
    10000, 'el juicio del intento a corregir');
  const input = operador.locator('#o-transcripcion');
  await hasta(async () => (await input.inputValue()) === malos[1], 5000, 'transcripción precargada');
  await input.fill(malos[2]);
  await clic(operador, '[data-cmd="fix_transcript"]');
  await clase.evento((e) => e.tipo === 'transcripcion_corregida', 5000, 'transcripcion_corregida');

  t = await clase.turno();
  await clase.decir(t, malos[3]);
  t = await clase.turno();                     // pista 2 del LLM ya dicha
  if (clase.state.k !== 2) {
    fallos.push(`se esperaba la pista 2, k=${clase.state.k}`);
  }
  await clic(operador, '#o-pistas [data-cmd="veto_clue"][data-k="2"]');
  await clase.evento((e) => e.tipo === 'pista_vetada' && e.k === 2, 5000, 'pista_vetada k=2');

  await clase.param('game_manager', 'mock_llm_falla', 'error');
  marcas.revision = t.turn_id;
  await clase.decir(t, 'creo que es algo de la cocina');
  await hasta(async () => (await operador.locator('#o-revision li').count()) > 0, 10000,
    'el veredicto para revisión en la consola');
  await hasta(async () => (await operador.locator('#o-alertas li').count()) > 0, 10000,
    'la alerta del juez LLM en la consola');
  await clase.param('game_manager', 'mock_llm_falla', '');
  await hasta(() => clase.state.ultimo_juicio && clase.state.ultimo_juicio.turn_id === t.turn_id,
    10000, 'el juicio para revisión en el estado');
  await clic(operador, '[data-cmd="fix_verdict"][data-resultado="acierto"]');
  await hasta(async () => (await operador.locator('#o-revision').innerText()).includes('revisado'),
    10000, 'el veredicto marcado como revisado');
  await clase.estado('retiro');
  await clic(operador, '[data-cmd="retirado"]');

  // 2: saltar
  await clase.turno();
  await sinObjeto(tallerista, clase, fallos);
  await clic(tallerista, '[data-cmd="skip"]', true);
  await clase.estado('retiro');
  await clic(operador, '[data-cmd="retirado"]');

  // 3: terminar
  await clase.turno();
  await clic(tallerista, '[data-cmd="end"]', true);
  await clase.estado('fin_sesion');
  await hasta(async () => (await tallerista.locator('[data-cmd="pause"]').isDisabled()), 5000,
    'botones deshabilitados al terminar');
}

// ------------------------------------------------------------------ verificación

// [lp:cierre6-verificar]
function verificar(eventos, marcas) {
  const fallos = [];
  const check = (ok, msg) => { if (!ok) { fallos.push(msg); } };
  const de = (tipo, f = () => true) => eventos.filter((e) => e.tipo === tipo && f(e));

  check(eventos.every((e) => e.sesion === SESION && e.curso === 'CF6' && e.modo === 'llm'),
    'sesión, curso o modo distintos de la sesión de prueba');

  const ctrl = de('control').map((e) => `${e.cmd}/${e.quien}`);
  const esperados = ['start/operador', 'retirado/operador', 'veto_clue/operador',
    'pause/tallerista', 'resume/tallerista', 'repeat/tallerista', 'no_record/operador',
    'fix_transcript/operador', 'fix_verdict/operador', 'skip/tallerista', 'end/tallerista'];
  esperados.forEach((c) => check(ctrl.includes(c), `falta el control ${c}`));
  check(ctrl.filter((c) => c === 'veto_clue/operador').length === 2, 'se esperaban dos vetos');
  check(ctrl.filter((c) => c === 'retirado/operador').length === 3, 'se esperaban tres retiros');

  // Pausa: entre pause y resume la ronda no avanza.
  const pausa = de('control', (e) => e.cmd === 'pause')[0];
  const reanuda = de('control', (e) => e.cmd === 'resume')[0];
  if (pausa && reanuda) {
    const durante = eventos.filter((e) => e.ts > pausa.ts && e.ts < reanuda.ts
      && ['pista_dicha', 'turno', 'intento', 'veredicto', 'revelar'].includes(e.tipo));
    check(durante.length === 0, `la ronda avanzó en pausa: ${durante.map((e) => e.tipo)}`);
    check(reanuda.ts > pausa.ts, 'resume antes de pause');
  }

  // Vetos: el texto original es el que generó el LLM.
  const llm = de('pista_generada', (e) => e.ronda === 1 && e.fuente === 'llm');
  [1, 2].forEach((k) => {
    const v = de('pista_vetada', (e) => e.ronda === 1 && e.k === k)[0];
    const g = llm.find((e) => e.k === k);
    check(v && g && v.texto_original === g.texto, `veto de la pista ${k} sin su pista del LLM`);
  });

  // Puesto sin registro: su intento no guarda texto.
  const sinReg = de('intento', (e) => e.ronda === 1 && e.seat === marcas.sinRegistro);
  check(sinReg.length >= 1 && sinReg.every((e) => e.texto === null && e.sin_registro === true),
    'el intento del puesto sin registro guardó texto');

  // Transcripción corregida.
  const tc = de('transcripcion_corregida')[0];
  check(tc && tc.antes === marcas.transcripcion[0] && tc.despues === marcas.transcripcion[1],
    `transcripción corregida inesperada: ${JSON.stringify(tc)}`);

  // Veredicto para revisión, corregido por el operador → acierto.
  const rev = de('veredicto', (e) => e.turn_id === marcas.revision && e.revision === true)[0];
  check(rev && rev.metodo === 'determinista', 'falta el veredicto para revisión del juez caído');
  const op = de('veredicto', (e) => e.metodo === 'operador' && e.corrige_turno === marcas.revision)[0];
  check(op && op.resultado === 'acierto', 'falta la corrección del operador a acierto');
  const rev1 = de('revelar', (e) => e.ronda === 1)[0];
  check(rev1 && rev1.acierto === true, `la ronda 1 no terminó en acierto: ${JSON.stringify(rev1)}`);

  check(de('ronda_saltada', (e) => e.ronda === 2).length === 1, 'falta ronda_saltada en la ronda 2');
  const fin = de('fin_sesion');
  check(fin.length === 1 && fin[0].ronda === 3, 'fin_sesion debe estar en la ronda 3');
  check(de('alerta').length >= 1, 'falta la alerta del juez caído');
  return fallos;
}
// [/lp]

// ------------------------------------------------------------------ main

// Vacía cada archivo de la carpeta en su lugar (tamaño 0) y conserva las carpetas: el
// contenedor abre estos mismos archivos, y con Docker Desktop borrar y recrear un nombre
// puede dejarlo viéndolo como inexistente (ver scripts/logs_cierre.py).
function vaciar(dir) {
  fs.mkdirSync(dir, { recursive: true });
  for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
    const p = path.join(dir, e.name);
    if (e.isDirectory()) {
      vaciar(p);
    } else if (e.isFile()) {
      fs.truncateSync(p, 0);
    }
  }
}

async function main() {
  const a = args();
  vaciar(DIR_LOGS);
  fs.writeFileSync(path.join(DIR_LOGS, 'session.yaml'), sessionDePrueba());

  spawnSync('docker', ['rm', '-f', CONTENEDOR], { stdio: 'ignore' });
  const lanzar = [
    'source /opt/ros/jazzy/setup.bash && source install/setup.bash &&',
    'ros2 launch veoveo juego_sin_robot.launch.py bridge:=true speed:=0.0',
    `seed:=${a.seed} logs_dir:=${DIR_LOGS_CONT}`,
    `session_file:=${DIR_LOGS_CONT}/session.yaml`,
  ].join(' ');
  const log = fs.openSync(path.join(DIR_LOGS, 'launch.log'), 'w');
  const juego = spawn('sh', ['-c',
    `${a.compose} run --rm --name ${CONTENEDOR} -p ${a.port}:9090 ros bash -lc '${lanzar}'`],
  { cwd: RAIZ, stdio: ['ignore', log, log] });

  const t0 = Date.now();
  const puente = new Puente(`ws://localhost:${a.port}`);
  let navegador = null;
  let fallos = [];
  const marcas = {};
  try {
    await puente.conectar(120000);
    console.log(`rosbridge listo en ${Math.round((Date.now() - t0) / 1000)} s`);
    const clase = new Clase(puente);
    navegador = await chromium.launch({ channel: process.env.CHROME_CHANNEL || 'chrome',
      executablePath: process.env.CHROME_PATH || undefined, headless: true });
    const tallerista = await abrirVista(navegador, 'tallerista', a.port);
    const operador = await abrirVista(navegador, 'operador', a.port);
    await hasta(async () => operador.locator('#logger[data-ok="true"]').count(), 60000,
      'el logger vivo en la consola');
    await hasta(() => clase.state.estado === 'inicio', 30000, 'el game_manager en inicio');

    await jugar(clase, tallerista, operador, fallos, marcas);
    [tallerista, operador].forEach((p) => p.errores.forEach((e) => fallos.push(`error JS: ${e}`)));

    const archivo = path.join(DIR_LOGS, `${SESION}.jsonl`);
    await hasta(() => fs.existsSync(archivo)
      && fs.readFileSync(archivo, 'utf8').includes('"fin_sesion"'), 10000, 'fin_sesion en el JSONL');
    const eventos = fs.readFileSync(archivo, 'utf8').trim().split('\n').map((l) => JSON.parse(l));
    fallos = fallos.concat(verificar(eventos, marcas));
    console.log(`${eventos.length} eventos en logs/${SESION}/${SESION}.jsonl`);
  } catch (e) {
    fallos.push(String(e && e.stack ? e.stack : e));
  } finally {
    if (navegador) {
      await navegador.close();
    }
    puente.cerrar();
    spawnSync('docker', ['stop', '-t', '5', CONTENEDOR], { stdio: 'ignore' });
    juego.kill();
  }
  const s = Math.round((Date.now() - t0) / 1000);
  if (fallos.length) {
    console.log(`FALLA: prueba de cierre de la fase 6 (${s} s; log en logs/${SESION}/launch.log)`);
    fallos.forEach((f) => console.log(`  - ${f}`));
    process.exit(1);
  }
  console.log(`OK: prueba de cierre de la fase 6 superada (${s} s).`);
}

export { verificar };

if (import.meta.url === pathToFileURL(process.argv[1]).href) {
  main();
}
