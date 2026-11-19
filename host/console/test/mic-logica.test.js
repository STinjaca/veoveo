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

test('la página muestra el puesto y solo deja hablar en el turno', () => {
  const base = { conectado: true, pausado: false, grabando: false, pensando: false };
  assert.deepEqual(M.vista(null), {
    clase: 'espera', titulo: 'Sin conexión con el juego', detalle: 'Avísale al operador.', puede: false,
  });
  assert.equal(M.vista(base).titulo, 'Espera tu turno');
  assert.equal(M.vista(base).puede, false);
  const turno = M.vista({ ...base, turno: { turn_id: 'r1-t3', seat: 7, usado: false } });
  assert.equal(turno.titulo, 'Puesto 7: ¡tu turno!');
  assert.equal(turno.puede, true);
  assert.equal(turno.clase, 'turno');
  const graba = M.vista({ ...base, grabando: true, turno: { turn_id: 'r1-t3', seat: 7, usado: false } });
  assert.equal(graba.titulo, 'Escuchando…');
  assert.equal(graba.puede, true);
  const piensa = M.vista({ ...base, pensando: true, turno: { turn_id: 'r1-t3', seat: 7, usado: true } });
  assert.equal(piensa.titulo, 'El robot está pensando…');
  assert.equal(piensa.puede, false);
  assert.equal(M.vista({ ...base, pausado: true, turno: { seat: 2 } }).titulo, 'Pausa');
  assert.equal(M.vista({ ...base, turno: { turn_id: 'x', seat: 2, usado: true } }).puede, false);
});
