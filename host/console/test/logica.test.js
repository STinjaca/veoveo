// Tests de la lógica de la consola: node --test host/console/test/
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const L = require('../logica.js');

const CONECTADO = { conectado: true, loggerVivo: true };

function estado(extra) {
  return Object.assign({
    estado: 'espera_intento', pausado: false, ronda: 1, curso: 'C1', modo: 'llm',
    practica: false, k: 1, intentos_en_pista: 1, fallos: 2, seat: 3, turn_id: 't7',
    objeto: 'cuchara_de_palo', tiempo_restante_s: 125.4, n_puestos: 5, sin_registro: [2],
    pistas: [
      { k: 1, tipo: 'llm', texto: 'Es larga y clara.', fuente: 'llm', dicha: true },
      { k: 3, tipo: 'letra', texto: 'C', fuente: 'ficha', dicha: false },
    ],
    ultimo_juicio: { turn_id: 't6', seat: 1, resultado: 'fallo', metodo: 'llm',
      revision: false, texto: 'la gorra' },
  }, extra || {});
}

test('comando agrega quien y valida la vista y los argumentos', () => {
  assert.deepEqual(L.comando('pause', {}, 'tallerista'),
    { cmd: 'pause', args: { quien: 'tallerista' } });
  assert.deepEqual(L.comando('veto_clue', { k: 2 }, 'operador'),
    { cmd: 'veto_clue', args: { k: 2, quien: 'operador' } });
  assert.throws(() => L.comando('bailar', {}, 'operador'), /desconocido/);
  assert.throws(() => L.comando('veto_clue', { k: 1 }, 'tallerista'), /no manda/);
  assert.throws(() => L.comando('fix_verdict', { resultado: 'quizas' }, 'operador'), /resultado/);
  assert.throws(() => L.comando('fix_transcript', { texto: '  ' }, 'operador'), /texto/);
});

test('los comandos son los del diseño y el tallerista tiene sus cuatro botones', () => {
  assert.deepEqual(Object.keys(L.COMANDOS).sort(), ['end', 'fix_transcript', 'fix_verdict',
    'no_record', 'pause', 'repeat', 'resume', 'retirado', 'skip', 'start', 'veto_clue']);
  const tallerista = Object.keys(L.COMANDOS).filter((c) => L.COMANDOS[c].includes('tallerista'));
  assert.deepEqual(tallerista.sort(), ['end', 'pause', 'repeat', 'resume', 'skip']);
});

test('opciones lee la vista y la URL de rosbridge', () => {
  assert.deepEqual(L.opciones('?vista=operador', 'mac.local'),
    { vista: 'operador', ws: 'ws://mac.local:9090' });
  assert.deepEqual(L.opciones('?vista=otra&ws=ws://x:9095', ''),
    { vista: null, ws: 'ws://x:9095' });
});

test('loggerVivo busca al event_logger entre los suscriptores', () => {
  assert.equal(L.loggerVivo(['/rosbridge_websocket', '/event_logger']), true);
  assert.equal(L.loggerVivo(['/ns/event_logger']), true);
  assert.equal(L.loggerVivo(['/rosbridge_websocket']), false);
  assert.equal(L.loggerVivo(undefined), false);
});

test('start solo con el logger vivo y la sesión sin iniciar', () => {
  const st = estado({ estado: 'inicio', ronda: null });
  assert.equal(L.habilitados(st, CONECTADO).start, true);
  assert.equal(L.habilitados(st, { conectado: true, loggerVivo: false }).start, false);
  assert.equal(L.habilitados(st, CONECTADO).pause, false);
  assert.equal(L.habilitados(st, CONECTADO).no_record, true);   // se puede marcar antes
});

test('sin conexión no se habilita nada', () => {
  const h = L.habilitados(estado(), { conectado: false, loggerVivo: true });
  assert.ok(Object.values(h).every((v) => v === false));
});

test('en plena ronda: pausar, no reanudar; vetar en L si hay pista del LLM', () => {
  const h = L.habilitados(estado(), CONECTADO);
  assert.equal(h.pause, true);
  assert.equal(h.resume, false);
  assert.equal(h.veto_clue, true);
  assert.equal(h.fix_verdict, true);
  assert.equal(h.retirado, false);
  const p = L.habilitados(estado({ pausado: true }), CONECTADO);
  assert.equal(p.pause, false);
  assert.equal(p.resume, true);
  assert.equal(p.repeat, false);
  const sinLlm = [{ k: 1, tipo: 'color', texto: 'roja', fuente: 'ficha', dicha: true }];
  assert.equal(L.habilitados(estado({ pistas: sinLlm }), CONECTADO).veto_clue, false);
  assert.equal(L.habilitados(estado({ ultimo_juicio: null }), CONECTADO).fix_verdict, false);
});

test('retiro: solo retirado (y terminar); fin de sesión: nada', () => {
  const r = L.habilitados(estado({ estado: 'retiro' }), CONECTADO);
  assert.equal(r.retirado, true);
  assert.equal(r.skip, false);
  assert.equal(r.end, true);
  const f = L.habilitados(estado({ estado: 'fin_sesion' }), CONECTADO);
  assert.ok(Object.values(f).every((v) => v === false));
});

test('la vista del tallerista no tiene el objeto ni las pistas', () => {
  const v = L.vistaTallerista(estado());
  assert.deepEqual(v, {
    estado: 'Espera intento', ronda: 'Ronda 1', modo: 'LLM', pista: '1 de 3',
    puesto: '3', intentos: '1 en esta pista · 2 fallos', tiempo: '2:05', pausado: false,
    registro: null,
  });
  assert.ok(!JSON.stringify(v).includes('cuchara'));
  assert.equal(L.vistaTallerista(estado({ practica: true, ronda: 0 })).ronda, 'Práctica');
  assert.equal(L.vistaTallerista(null).estado, 'Sin estado');
});

test('la vista del operador agrega objeto, pistas vetables, juicio y puestos', () => {
  const v = L.vistaOperador(estado());
  assert.equal(v.objeto, 'cuchara de palo');
  assert.deepEqual(v.pistas.map((p) => [p.k, p.vetable]), [[1, true], [3, false]]);
  assert.equal(v.juicio.turn_id, 't6');
  assert.deepEqual(v.puestos.map((p) => [p.seat, p.sinRegistro, p.actual]),
    [[1, false, false], [2, true, false], [3, false, true], [4, false, false], [5, false, false]]);
  assert.equal(L.vistaTallerista(estado({ modo: 'guion' })).modo, 'Guion (desarrollo)');
});

test('registrarEvento guarda alertas y veredictos para revisión, y los marca al corregir', () => {
  let m = L.registrarEvento(null, { tipo: 'alerta', ts: 't', ronda: 1, mensaje: 'Sin red' });
  m = L.registrarEvento(m, { tipo: 'veredicto', revision: true, turn_id: 't4', resultado: 'fallo',
    metodo: 'determinista', ronda: 1 });
  m = L.registrarEvento(m, { tipo: 'veredicto', revision: false, turn_id: 't5' });
  assert.equal(m.alertas[0].mensaje, 'Sin red');
  assert.deepEqual(m.revision.map((r) => [r.turn_id, r.revisado]), [['t4', false]]);
  const antes = m;
  m = L.registrarEvento(m, { tipo: 'veredicto', metodo: 'operador', corrige_turno: 't4',
    resultado: 'acierto' });
  assert.deepEqual(m.revision.map((r) => [r.turn_id, r.revisado, r.resultado]),
    [['t4', true, 'acierto']]);
  assert.equal(antes.revision[0].revisado, false);        // no modifica la memoria anterior
  assert.equal(m.loggerEventos, 4);
});

test('las alertas se recortan a las más recientes', () => {
  let m = null;
  for (let i = 0; i < 60; i += 1) {
    m = L.registrarEvento(m, { tipo: 'alerta', mensaje: `a${i}` });
  }
  assert.equal(m.alertas.length, 50);
  assert.equal(m.alertas[0].mensaje, 'a59');
});

test('mmss', () => {
  assert.equal(L.mmss(null), '—');
  assert.equal(L.mmss(0), '0:00');
  assert.equal(L.mmss(210), '3:30');
  assert.equal(L.mmss(-3), '0:00');
});

test('micrófono manual: mensaje y botones solo con turno abierto', () => {
  assert.deepEqual(L.micManual('inicio', estado()), { turn_id: 't7', accion: 'inicio' });
  assert.throws(() => L.micManual('pausa', estado()), /desconocida/);
  assert.deepEqual(L.habilitadosMic(estado(), CONECTADO), { inicio: true, fin: true });
  assert.deepEqual(L.habilitadosMic(estado({ pausado: true }), CONECTADO), { inicio: false, fin: false });
  assert.deepEqual(L.habilitadosMic(estado({ estado: 'pista' }), CONECTADO), { inicio: false, fin: false });
  assert.deepEqual(L.habilitadosMic(estado(), { conectado: false }), { inicio: false, fin: false });
});

test('la pista 1 se puede vetar durante el coro, antes de decirla', () => {
  const coro = estado({
    estado: 'coro', k: 0, seat: null, turn_id: null, ultimo_juicio: null,
    pistas: [
      { k: 1, tipo: 'llm', texto: 'Brilla como un rubí.', fuente: 'llm', dicha: false },
      { k: 3, tipo: 'letra', texto: 'T', fuente: 'ficha', dicha: false },
    ],
  });
  assert.equal(L.habilitados(coro, CONECTADO).veto_clue, true);
  const p1 = L.vistaOperador(coro).pistas.find((p) => p.k === 1);
  assert.equal(p1.vetable, true);
  assert.equal(p1.dicha, false);
  const vetada = estado({ estado: 'coro', k: 0, pistas: [
    { k: 1, tipo: 'color', texto: 'roja', fuente: 'ficha', dicha: false }] });
  assert.equal(L.habilitados(vetada, CONECTADO).veto_clue, false);
});

test('si el logger no escribe, las dos vistas muestran el aviso con los eventos perdidos', () => {
  const st = { estado: 'espera_intento', ronda: 2, registro: { ok: false, error: 'disco lleno', perdidos: 3 } };
  const aviso = L.avisoRegistro(st);
  assert.match(aviso, /NO se está guardando \(disco lleno\)/);
  assert.match(aviso, /Eventos perdidos: 3/);
  assert.equal(L.vistaTallerista(st).registro, aviso);
  assert.equal(L.vistaOperador(st).registro, aviso);
  assert.equal(L.avisoRegistro({ registro: { ok: true, perdidos: 3 } }), null);
  assert.equal(L.avisoRegistro({ registro: null }), null);
  assert.equal(L.vistaTallerista(null).registro, null);
});
