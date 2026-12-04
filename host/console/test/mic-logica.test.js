// Tests de la lógica de la app del micrófono: node --test host/console/test/
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const M = require('../mic-logica.js');

test('unir concatena los bloques en orden', () => {
  const u = M.unir([Float32Array.from([1, 2]), Float32Array.from([3])]);
  assert.deepEqual(Array.from(u), [1, 2, 3]);
});

test('remuestrear de 48 kHz a 16 kHz deja un tercio de las muestras y sigue la señal', () => {
  const x = Float32Array.from({ length: 4800 }, (_, i) => Math.sin((2 * Math.PI * 440 * i) / 48000));
  const y = M.remuestrear(x, 48000, 16000);
  assert.equal(y.length, 1600);
  for (let i = 0; i < y.length; i += 97) {
    assert.ok(Math.abs(y[i] - Math.sin((2 * Math.PI * 440 * i) / 16000)) < 0.02, `muestra ${i}`);
  }
});

test('remuestrear desde 44,1 kHz interpola y no se sale del arreglo', () => {
  const x = Float32Array.from([0, 1, 0, -1, 0, 1, 0, -1, 0, 1, 0]);
  const y = M.remuestrear(x, 44100, 16000);
  assert.equal(y.length, Math.floor((11 * 16000) / 44100));
  assert.ok(y.every((v) => v >= -1 && v <= 1));
  assert.deepEqual(Array.from(M.remuestrear(x, 16000, 16000)), Array.from(x));
});

test('aInt16 recorta y escala a int16', () => {
  assert.deepEqual(Array.from(M.aInt16(Float32Array.from([0, 1, -1, 2, -2, 0.5]))),
    [0, 32767, -32768, 32767, -32768, 16384]);
});

const CON_AUDIO = { audio: true, error: null, conexion: 'ok' };
const base = { conectado: true, pausado: false, grabando: false, pensando: false, juego: 'espera_intento' };

test('los seis estados: conectando, listo, te escucho, procesando, hablando el robot y error', () => {
  assert.equal(M.vista(null, { conexion: 'conectando' }).estado, 'Conectando');
  const turno = M.vista({ ...base, turno: { turn_id: 'r1-t3', seat: 7, usado: false } }, CON_AUDIO);
  assert.deepEqual([turno.clase, turno.estado, turno.puesto], ['turno', 'Listo', 'Puesto 7: tu turno']);
  assert.deepEqual(turno.boton, { texto: 'Mantén presionado para hablar', activo: true });
  const graba = M.vista({ ...base, grabando: true, turno: { turn_id: 'r1-t3', seat: 7, usado: false } }, CON_AUDIO);
  assert.deepEqual([graba.estado, graba.boton.texto, graba.boton.activo], ['Te escucho', 'Suelta para enviar', true]);
  const piensa = M.vista({ ...base, pensando: true, turno: { turn_id: 'r1-t3', seat: 7, usado: true } }, CON_AUDIO);
  assert.deepEqual([piensa.clase, piensa.estado, piensa.boton.activo], ['procesando', 'Procesando', false]);
  assert.match(piensa.boton.texto, /Procesando/);
  const robot = M.vista({ ...base, juego: 'pista', turno: null }, CON_AUDIO);
  assert.deepEqual([robot.clase, robot.estado, robot.puesto], ['robot', 'Hablando el robot', 'Espera tu turno']);
  assert.equal(robot.boton.texto, 'Espera: habla el robot');
  assert.equal(M.vista({ ...base, juego: 'retiro', turno: null }, CON_AUDIO).estado, 'Listo');
  assert.equal(M.vista({ ...base, pausado: true }, CON_AUDIO).boton.texto, 'En pausa');
});

test('cada error dice su causa en una frase y apaga el botón', () => {
  const casos = [
    [{ ...CON_AUDIO, error: 'permiso' }, base, /Sin permiso de micrófono/],
    [{ ...CON_AUDIO, error: 'inseguro' }, base, /certificado fue rechazado/],
    [{ ...CON_AUDIO, conexion: 'caida' }, base, /Sin conexión al juego.*mic_client/],
    [CON_AUDIO, { ...base, conectado: false }, /rosbridge/],
    [{ ...CON_AUDIO, error: 'sin_microfono' }, base, /No se encontró un micrófono/],
  ];
  for (const [ctx, st, re] of casos) {
    const v = M.vista(st, ctx);
    assert.equal(v.clase, 'error');
    assert.equal(v.estado, 'Error');
    assert.match(v.detalle, re);
    assert.equal(v.boton.activo, false);
  }
});

test('el botón inactivo dice por qué, nunca queda solo en gris', () => {
  const sinAudio = M.vista({ ...base, turno: { turn_id: 'x', seat: 2, usado: false } }, { conexion: 'ok' });
  assert.deepEqual(sinAudio.boton, { texto: 'Activa el micrófono primero', activo: false });
  const espera = M.vista({ ...base, juego: 'retiro', turno: null }, CON_AUDIO);
  assert.deepEqual(espera.boton, { texto: 'Espera tu turno', activo: false });
  const estados = [
    [null, { conexion: 'conectando' }],
    [{ ...base, pausado: true }, CON_AUDIO],
    [{ ...base, pensando: true, turno: { seat: 1, usado: true } }, CON_AUDIO],
    [{ ...base, juego: 'coro' }, CON_AUDIO],
  ];
  for (const [st, ctx] of estados) {
    const b = M.vista(st, ctx).boton;
    assert.equal(b.activo, false);
    assert.ok(b.texto.length > 5, `sin razón visible: ${JSON.stringify(b)}`);
  }
});

test('la última frase transcrita, sin mostrar la de un puesto sin registro', () => {
  const v = M.vista({ ...base, ultima: { seat: 4, texto: ' la taza ' } }, CON_AUDIO);
  assert.equal(v.ultima, 'Puesto 4 dijo: “la taza”');
  assert.equal(M.vista({ ...base, ultima: { seat: 7, texto: null } }, CON_AUDIO).ultima,
    'Puesto 7: intento recibido (puesto sin registro)');
  assert.match(M.vista({ ...base, ultima: { seat: 2, texto: '' } }, CON_AUDIO).ultima, /no se entendió/);
  assert.equal(M.vista({ ...base, ultima: null }, CON_AUDIO).ultima, '');
});

test('modo nombres: el celular dice a quién le toca y a quién pasárselo (nombres inventados)', () => {
  const turno = { turn_id: 'r1-t3', seat: 2, usado: false, nombre: 'Gumersindo' };
  assert.equal(M.vista({ ...base, turno }, CON_AUDIO).puesto, 'Gumersindo: tu turno');
  const piensa = M.vista({ ...base, pensando: true, turno: { ...turno, usado: true } }, CON_AUDIO);
  assert.equal(piensa.puesto, 'Gumersindo');
  assert.match(piensa.detalle, /a quien siga/);
  const sigue = M.vista({ ...base, juego: 'espera_intento', turno: { ...turno, usado: true },
    siguiente: { seat: 4, nombre: 'Eufrasio' } }, CON_AUDIO);
  assert.equal(sigue.puesto, 'Sigue Eufrasio: pásale el celular');
  assert.match(sigue.detalle, /a quién le toca/);
  assert.equal(M.vista({ ...base, ultima: { seat: 2, texto: 'la taza', nombre: 'Gumersindo' } },
    CON_AUDIO).ultima, 'Gumersindo dijo: “la taza”');
  assert.equal(M.vista({ ...base, ultima: { seat: 2, texto: null, nombre: 'Gumersindo' } },
    CON_AUDIO).ultima, 'Gumersindo: intento recibido (sin registro)');
  // Modo puestos, igual que antes.
  assert.equal(M.puestoTexto({ turno: { seat: 7, usado: true } }), 'Puesto 7');
  assert.equal(M.puestoTexto({ turno: null }), 'Espera tu turno');
});

test('nivel: silencio es 0, voz normal se ve y nunca pasa de 1', () => {
  assert.equal(M.nivel(new Float32Array(512)), 0);
  assert.equal(M.nivel(null), 0);
  const voz = Float32Array.from({ length: 512 }, (_, i) => 0.1 * Math.sin(i / 3));
  const n = M.nivel(voz);
  assert.ok(n > 0.5 && n < 1, `nivel de voz ${n}`);
  assert.equal(M.nivel(Float32Array.from({ length: 512 }, () => 1)), 1);
  const ruido = Float32Array.from({ length: 512 }, (_, i) => 0.0005 * Math.sin(i));
  assert.ok(M.nivel(ruido) < 0.15);
});
