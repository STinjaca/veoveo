// Tests de la lógica de la cámara en la consola: node --test host/console/test/
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const C = require('../camara-logica.js');

function st(extra) {
  return Object.assign({ estado: 'inicio', pausado: false, camara: true }, extra || {});
}

test('permiso: mirar solo antes de iniciar, en pausa o al terminar', () => {
  assert.equal(C.permiso(C.MIRAR, st()).ok, true);
  assert.equal(C.permiso(C.MIRAR, st({ estado: 'fin_sesion' })).ok, true);
  assert.equal(C.permiso(C.MIRAR, st({ estado: 'espera_intento', pausado: true })).ok, true);
  const r = C.permiso(C.MIRAR, st({ estado: 'pista' }));
  assert.equal(r.ok, false);
  assert.match(r.motivo, /fuera de una ronda/);
});

test('permiso: nunca en barrido ni elección, aunque esté en pausa', () => {
  assert.equal(C.permiso(C.MIRAR, st({ estado: 'barrido', pausado: true })).ok, false);
  assert.equal(C.permiso(C.PROBAR, st({ estado: 'eleccion', pausado: true })).ok, false);
});

test('permiso: probar solo fuera de ronda o en pausa durante el retiro', () => {
  assert.equal(C.permiso(C.PROBAR, st()).ok, true);
  assert.equal(C.permiso(C.PROBAR, st({ estado: 'retiro', pausado: true })).ok, true);
  assert.equal(C.permiso(C.PROBAR, st({ estado: 'retiro' })).ok, false);
  assert.equal(C.permiso(C.PROBAR, st({ estado: 'pista', pausado: true })).ok, false);
});

test('permiso: sin estado o con la cámara apagada', () => {
  assert.equal(C.permiso(C.MIRAR, null).ok, false);
  const r = C.permiso(C.MIRAR, st({ camara: false }));
  assert.equal(r.ok, false);
  assert.match(r.motivo, /consola\.camara/);
});

test('comando: zona y quien', () => {
  assert.deepEqual(C.comando(C.MIRAR, 'clase'), { cmd: 'mirar_zona', args: { zona: 'clase', quien: 'operador' } });
  assert.deepEqual(C.comando(C.PROBAR, 'derecha').args.zona, 'derecha');
  assert.throws(() => C.comando(C.PROBAR, 'clase'), /zona inválida/);
  assert.throws(() => C.comando('bailar', 'centro'), /desconocido/);
});

test('pruebaDisponible: una cada 10 s', () => {
  assert.deepEqual(C.pruebaDisponible(null, 1000), { ok: true, esperaS: 0 });
  assert.deepEqual(C.pruebaDisponible(1000, 4000), { ok: false, esperaS: 7 });
  assert.deepEqual(C.pruebaDisponible(1000, 11000), { ok: true, esperaS: 0 });
  assert.deepEqual(C.pruebaDisponible(0, 1000, 2000), { ok: false, esperaS: 1 });
});

test('cajaCss: box_2d 0–1000 a porcentajes', () => {
  assert.deepEqual(C.cajaCss([100, 200, 300, 450]),
    { left: '20.0%', top: '10.0%', width: '25.0%', height: '20.0%' });
  assert.deepEqual(C.cajaCss([-10, 0, 1200, 1000]),
    { left: '0.0%', top: '0.0%', width: '100.0%', height: '100.0%' });
  assert.equal(C.cajaCss([300, 200, 100, 400]), null);
  assert.equal(C.cajaCss([1, 2, 3]), null);
  assert.equal(C.cajaCss(null), null);
  assert.equal(C.cajaCss(['a', 1, 2, 3]), null);
});

test('vistaZona: imagen, cajas y detecciones sin caja', () => {
  const v = C.vistaZona({ zona: 'centro', jpeg_b64: 'QUJD', ancho: 480, alto: 360, ts: '2026-12-04T10:11:12.000-05:00',
    detecciones: [{ id: 'taza', box_2d: [100, 200, 300, 400] }, { id: 'dado', box_2d: null }] });
  assert.equal(v.src, 'data:image/jpeg;base64,QUJD');
  assert.equal(v.proporcion, '480 / 360');
  assert.deepEqual(v.cajas.map((c) => c.id), ['taza']);
  assert.deepEqual(v.sinCaja, ['dado']);
  assert.equal(v.resumen, '2 detectados');
  assert.equal(v.hora, '10:11:12');
});

test('vistaZona: sin imagen (mock) y con error', () => {
  const v = C.vistaZona({ zona: 'izquierda', jpeg_b64: null, detecciones: [], ts: 'x' });
  assert.equal(v.src, null);
  assert.equal(v.proporcion, '4 / 3');
  assert.equal(v.resumen, 'Nada detectado');
  assert.match(C.vistaZona({ zona: 'izquierda', detecciones: [], error: 'caída' }).resumen, /falló: caída/);
  assert.equal(C.vistaZona(null), null);
});

test('registrarBarrido: la última por zona', () => {
  let m = C.registrarBarrido(null, { zona: 'centro', ts: '2026-12-04T10:00:01-05:00', n: 1 });
  m = C.registrarBarrido(m, { zona: 'izquierda', ts: '2026-12-04T10:00:00-05:00', n: 2 });
  m = C.registrarBarrido(m, { zona: 'centro', ts: '2026-12-04T10:00:05-05:00', n: 3 });
  m = C.registrarBarrido(m, { zona: 'centro', ts: '2026-12-04T10:00:02-05:00', n: 4 });   // viejo
  m = C.registrarBarrido(m, { zona: 'arriba', ts: '2026-12-04T10:00:09-05:00', n: 5 });
  assert.deepEqual(Object.keys(m).sort(), ['centro', 'izquierda']);
  assert.equal(m.centro.n, 3);
});

test('interruptor: renueva cada 15 s solo encendido', () => {
  const apagado = C.interruptorInicial();
  assert.equal(C.debeRenovar(apagado, null, 0), false);
  const sw = { encendido: true, motivo: null };
  assert.equal(C.debeRenovar(sw, null, 0), true);
  assert.equal(C.debeRenovar(sw, 0, C.RENOVAR_MS - 1), false);
  assert.equal(C.debeRenovar(sw, 0, C.RENOVAR_MS), true);
  assert.deepEqual(C.mensajeVista(true), { vista: true });
  assert.deepEqual(C.mensajeVista(0), { vista: false });
});

test('interruptor: se apaga si el vision_node la apagó', () => {
  const sw = { encendido: true, motivo: null };
  assert.deepEqual(C.alRecibirVista(sw, { activa: false, motivo: 'maximo' }), { encendido: false, motivo: 'maximo' });
  assert.equal(C.alRecibirVista(sw, { activa: true }), sw);
  assert.equal(C.alRecibirVista(sw, { activa: false, motivo: 'apagada' }), sw);   // eco de otra consola
  assert.match(C.textoApagado('sin_renovar'), /dejó de renovarla/);
});

test('textoRespuesta', () => {
  assert.equal(C.textoRespuesta({ cmd: 'mirar_zona', zona: 'clase', ok: true }), 'Mirar clase: listo.');
  assert.equal(C.textoRespuesta({ cmd: 'probar_deteccion', zona: 'centro', ok: true, ms: 1800, detectados: ['taza'] }),
    'Probar detección centro: listo en 1800 ms. Detectó: taza.');
  assert.match(C.textoRespuesta({ cmd: 'mirar_zona', zona: 'centro', ok: false, motivo: 'Solo fuera de una ronda.' }),
    /no se hizo\. Solo fuera/);
  assert.equal(C.textoRespuesta(null), '');
});
