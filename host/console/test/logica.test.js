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
    'no_record', 'nueva_sesion', 'participantes', 'pause', 'repeat', 'resume', 'retirado',
    'skip', 'start', 'veto_clue']);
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

test('retiro: solo retirado (y terminar); fin de sesión: solo nueva sesión', () => {
  const r = L.habilitados(estado({ estado: 'retiro' }), CONECTADO);
  assert.equal(r.retirado, true);
  assert.equal(r.skip, false);
  assert.equal(r.end, true);
  const f = L.habilitados(estado({ estado: 'fin_sesion' }), CONECTADO);
  assert.deepEqual(Object.keys(f).filter((c) => f[c]), ['nueva_sesion']);
  assert.equal(L.habilitados(estado({ estado: 'inicio' }), CONECTADO).nueva_sesion, false);
  assert.equal(L.habilitados(estado(), CONECTADO).nueva_sesion, false);
  assert.deepEqual(L.comando('nueva_sesion', null, 'operador'),
    { cmd: 'nueva_sesion', args: { quien: 'operador' } });
  assert.throws(() => L.comando('nueva_sesion', null, 'tallerista'));
});

test('la vista del tallerista no tiene el objeto ni las pistas', () => {
  const v = L.vistaTallerista(estado());
  assert.deepEqual(v, {
    estado: 'Espera intento', ronda: 'Ronda 1', modo: 'LLM', pista: '1 de 3',
    puesto: '3', intentos: '1 en esta pista · 2 fallos', tiempo: '2:05', pausado: false,
    registro: null, turno: 'Puesto 3', quedan: '2 intentos en esta pista · 7 en la ronda',
    accion: 'Pide a la persona del puesto 3 que mantenga el botón y diga su intento.',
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

// --- Interfaces claras: tallerista, operador y memoria de eventos ------------------

test('el tallerista jamás ve el objeto ni el texto de las pistas, en ningún estado', () => {
  const objeto = 'cuchara_de_palo';
  const secretos = ['cuchara', 'palo', 'Es larga y clara', 'roja'];
  const pistas = [
    { k: 1, tipo: 'llm', texto: 'Es larga y clara.', fuente: 'llm', dicha: true },
    { k: 2, tipo: 'color', texto: 'Es roja.', fuente: 'regla', dicha: false },
  ];
  for (const e of Object.keys(L.ESTADOS)) {
    for (const pausado of [false, true]) {
      const st = estado({ estado: e, objeto, pistas, pausado,
        ultimo_juicio: { turn_id: 't6', seat: 1, resultado: 'acierto', metodo: 'exacto',
          revision: false, texto: 'la cuchara de palo' } });
      const texto = JSON.stringify(L.vistaTallerista(st)).toLowerCase();
      for (const s of secretos) {
        assert.ok(!texto.includes(s.toLowerCase()), `${e}: la vista del tallerista muestra "${s}"`);
      }
    }
  }
});

test('el tallerista lee de lejos de quién es el turno, qué pista va y cuánto queda', () => {
  const v = L.vistaTallerista(estado({ k: 2, intentos_en_pista: 2, fallos: 8 }));
  assert.equal(v.turno, 'Puesto 3');
  assert.equal(v.pista, '2 de 3');
  assert.equal(v.quedan, '1 intento en esta pista · 1 en la ronda');
  assert.equal(L.accionTallerista(estado({ estado: 'coro' })).includes('¿Qué ves?'), true);
  assert.match(L.accionTallerista(estado({ estado: 'juicio' })), /pensando la respuesta del puesto 3/);
  assert.match(L.accionTallerista(estado({ pausado: true })), /pausa/i);
  assert.match(L.accionTallerista(estado({ estado: 'espera_intento', seat: null })), /qué puesto sigue/);
  assert.equal(L.vistaTallerista(estado({ seat: null })).turno, '—');
  assert.equal(L.intentosQuedan(estado({ k: 0 })).texto, '—');
  assert.match(L.accionTallerista(null), /conexión/);
});

test('la memoria recuerda cómo se decidió cada veredicto y los fallos por puesto', () => {
  let m = null;
  m = L.registrarEvento(m, { tipo: 'turno', turn_id: 't1', seat: 4, ronda: 1 });
  m = L.registrarEvento(m, { tipo: 'veredicto', turn_id: 't1', resultado: 'fallo', metodo: 'exacto',
    via: 'local', ronda: 1 });
  m = L.registrarEvento(m, { tipo: 'turno', turn_id: 't2', seat: 4, ronda: 1 });
  m = L.registrarEvento(m, { tipo: 'veredicto', turn_id: 't2', resultado: 'fallo', metodo: 'similitud',
    via: 'local', degradado: true, revision: true, ronda: 1 });
  assert.equal(m.fallidos[4], 2);
  assert.deepEqual(m.degradadas, [1]);
  m = L.registrarEvento(m, { tipo: 'veredicto', corrige_turno: 't2', resultado: 'acierto',
    metodo: 'operador', ronda: 1 });
  assert.equal(m.fallidos[4], 1);                       // la corrección descuenta el fallo
  assert.equal(m.veredictos.t2.resultado, 'acierto');
  assert.equal(m.revision[0].revisado, true);
});

test('el operador ve la pista actual con su fuente y el juicio con su método', () => {
  let m = L.registrarEvento(null, { tipo: 'veredicto', turn_id: 't6', resultado: 'fallo',
    metodo: 'similitud', via: 'local', degradado: true, revision: true, ronda: 1 });
  m = L.registrarEvento(m, { tipo: 'turno', turn_id: 't6', seat: 1, ronda: 1 });
  const v = L.vistaOperador(estado({ ultimo_juicio: { turn_id: 't6', seat: 1, resultado: 'fallo',
    metodo: 'similitud', revision: true, texto: 'la gorra' } }), m, CONECTADO);
  assert.deepEqual([v.pistaActual.k, v.pistaActual.fuenteTexto], [1, 'LLM']);
  assert.equal(v.juicio.metodoTexto, 'local (similitud) · degradado: el LLM no respondió');
  assert.equal(L.metodoJuicio({ metodo: 'llm', via: 'llm' }), 'LLM');
  assert.equal(L.metodoJuicio({ metodo: 'timeout' }), 'sin intento (30 s)');
  assert.equal(v.puestos.find((p) => p.seat === 2).sinRegistro, true);
});

test('alertas del sistema: logger, mock, calibración de ejemplo, temperatura y degradado', () => {
  let m = L.registrarEvento(null, { tipo: 'preflight', provider: 'mock', ronda: null });
  m = L.registrarEvento(m, { tipo: 'alerta', ronda: 0,
    mensaje: 'No hay calibración del salón: se usa el calibration.yaml de ejemplo del repo.' });
  m = L.registrarEvento(m, { tipo: 'temperatura', max_c: 71, umbral_c: 68, articulacion: 'LKneePitch', ronda: 1 });
  m = L.registrarEvento(m, { tipo: 'pista_generada', degradado: true, ronda: 1 });
  const st = estado({ registro: { ok: false, error: 'disco lleno', perdidos: 2 } });
  const claves = L.alertasSistema(st, m, CONECTADO).map((a) => a.clave);
  assert.deepEqual(claves, ['logger', 'mock', 'calibracion', 'temperatura', 'degradado']);
  assert.match(L.alertasSistema(st, m, CONECTADO)[3].texto, /71 °C en LKneePitch/);
  assert.deepEqual(L.alertasSistema(estado({ ronda: 2 }), L.registrarEvento(null,
    { tipo: 'preflight', provider: 'genai' }), CONECTADO), []);
  assert.deepEqual(L.alertasSistema(estado(), null, { conectado: true, loggerVivo: false })
    .map((a) => a.clave), ['logger']);
  const frio = L.registrarEvento(null, { tipo: 'temperatura', max_c: 50, umbral_c: 68 });
  assert.equal(frio.temperatura.alta, false);
});

test('alerta del sistema si el robot no habla (say fallido en /veoveo/state)', () => {
  const mudo = estado({ voz: { ok: false, racha: 2, error: 'Socket is not connected' } });
  const voz = L.alertasSistema(mudo, null, CONECTADO);
  assert.deepEqual(voz.map((a) => [a.clave, a.nivel]), [['voz', 'mal']]);
  assert.match(voz[0].texto, /falló say en 2 plan\(es\) seguidos \(Socket is not connected\)/);
  assert.match(voz[0].texto, /make bringup/);
  assert.deepEqual(L.alertasSistema(estado({ voz: { ok: true, racha: 0, error: null } }),
    null, CONECTADO), []);
});

test('alerta del sistema si faltan interfaces del robot (/veoveo/robot en el estado)', () => {
  const caido = estado({ robot: { ok: false, faltan: ['/nao/set_leds'],
    detalle: 'nadie escucha: /nao/set_leds' } });
  const a = L.alertasSistema(caido, null, CONECTADO);
  assert.deepEqual(a.map((x) => [x.clave, x.nivel]), [['robot', 'mal']]);
  assert.equal(a[0].texto, 'Robot: falta /nao/set_leds. Relanza make bringup.');
  assert.deepEqual(L.alertasSistema(estado({ robot: { ok: true, faltan: [], detalle: '' } }),
    null, CONECTADO), []);
  assert.deepEqual(L.alertasSistema(estado({ robot: null }), null, CONECTADO), []);
  const sinNaoqi = estado({ robot: { ok: false, faltan: ['NAOqi'], detalle: 'x' } });
  assert.equal(L.alertasSistema(sinNaoqi, null, CONECTADO)[0].texto,
    'Robot: NAOqi no responde. Relanza make bringup.');
  const ambos = estado({ robot: { ok: false, faltan: ['/nao/say', 'NAOqi'], detalle: 'x' } });
  assert.equal(L.alertasSistema(ambos, null, CONECTADO)[0].texto,
    'Robot: NAOqi no responde; falta /nao/say. Relanza make bringup.');
});

test('latencia de mute a voz del último intento, marcada si pasa de 3 s', () => {
  assert.deepEqual(L.latenciaTexto(null), { texto: '—', alta: false });
  const m = L.registrarEvento(null, { tipo: 'latencia', turn_id: 't1', ms_mute_a_voz: 1240,
    ms_mute_a_respuesta: 1800 });
  assert.deepEqual(L.latenciaTexto(m), { texto: '1,2 s', alta: false });
  const lenta = L.registrarEvento(m, { tipo: 'latencia', ms_mute_a_voz: 3400 });
  assert.deepEqual(L.latenciaTexto(lenta), { texto: '3,4 s', alta: true });
});

test('reconexión: el tallerista lee que el robot se reconecta; el operador, si debe actuar', () => {
  assert.equal(L.accionTallerista(estado({ pausado: true, pausa_sistema: 'robot' })),
    'Un momento: el robot se está reconectando. El juego sigue solo.');
  assert.equal(L.accionTallerista(estado({ pausado: true, pausa_sistema: null })),
    'Juego en pausa. Toca Reanudar para seguir.');
  const robot = { ok: false, faltan: ['NAOqi'], detalle: 'x' };
  const reconectando = L.alertasSistema(estado({ robot, robot_caido_s: 4 }), null, CONECTADO);
  assert.equal(reconectando[0].texto,
    'Robot: NAOqi no responde. Reconectando: el juego sigue solo cuando vuelva.');
  const revisar = L.alertasSistema(estado({ robot, robot_caido_s: 61.2, robot_revisar: true }),
    null, CONECTADO);
  assert.match(revisar[0].texto, /No vuelve hace 61 s: revisa la red del robot/);
});

test('reconexión: el driver mudo se lee como la cabeza que no obedece', () => {
  const robot = { ok: false, faltan: ['/nao/joint_states'], detalle: 'x' };
  const a = L.alertasSistema(estado({ robot, robot_caido_s: 12 }), null, CONECTADO);
  assert.equal(a[0].texto, 'Robot: la cabeza no obedece (el driver se relanza solo). '
    + 'Reconectando: el juego sigue solo cuando vuelva.');
  const ambos = { ok: false, faltan: ['NAOqi', '/nao/joint_states', '/nao/set_leds'], detalle: 'x' };
  assert.equal(L.alertasSistema(estado({ robot: ambos }), null, CONECTADO)[0].texto,
    'Robot: NAOqi no responde; la cabeza no obedece (el driver se relanza solo); '
    + 'falta /nao/set_leds. Relanza make bringup.');
});

test('disyuntor abierto: aviso de que el juego usa el respaldo sin esperar', () => {
  const a = L.alertasSistema(estado({ llm: { abierto: true, desde_s: 12.4, error: 'timeout' } }),
    null, CONECTADO);
  assert.deepEqual(a.map((x) => [x.clave, x.nivel]), [['llm', 'aviso']]);
  assert.match(a[0].texto, /LLM sin conexión hace 12 s/);
  assert.deepEqual(L.alertasSistema(estado({ llm: { abierto: false } }), null, CONECTADO), []);
});
