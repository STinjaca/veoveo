// Tests de la lógica de participantes (modo nombres): node --test host/console/test/*.test.js
// Nombres inventados: nunca de estudiantes reales.
'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const P = require('../participantes.js');
const L = require('../logica.js');

const CONECTADO = { conectado: true, loggerVivo: true };

function estadoNombres(extra) {
  return Object.assign({
    estado: 'espera_intento', pausado: false, ronda: 1, modo: 'llm', k: 1, seat: 2,
    turn_id: 'r1-t3', turnos: 'nombres', nombre: 'Gumersindo', vuelta: 1, n_puestos: 25,
    sin_registro: [3],
    participantes: [
      { id: 1, nombre: 'Zoraida', pronunciacion: '', sin_registro: false, ausente: false,
        participo: true, actual: false },
      { id: 2, nombre: 'Gumersindo', pronunciacion: 'Gúmer', sin_registro: false, ausente: false,
        participo: true, actual: true },
      { id: 3, nombre: 'Eufrasio', pronunciacion: '', sin_registro: true, ausente: false,
        participo: false, actual: false },
      { id: 4, nombre: 'Zoraida', pronunciacion: '', sin_registro: false, ausente: true,
        participo: false, actual: false },
    ],
    ultimo_juicio: { turn_id: 'r1-t2', seat: 1, nombre: 'Zoraida', resultado: 'fallo',
      metodo: 'exacto', revision: false, texto: 'la gorra' },
  }, extra || {});
}

test('argsStart: puestos sin lista y nombres con la lista limpia', () => {
  assert.deepEqual(P.argsStart('puestos', [{ nombre: 'Zoraida' }]), { turnos: 'puestos' });
  const borrador = [{ nombre: '  Zoraida  ', pronunciacion: '', sin_registro: false },
    { nombre: '', pronunciacion: '', sin_registro: false },            // fila vacía: se ignora
    { nombre: 'Gumersindo', pronunciacion: 'Gúmer', sin_registro: true }];
  assert.deepEqual(P.argsStart('nombres', borrador), { turnos: 'nombres', participantes: [
    { nombre: 'Zoraida', pronunciacion: '', sin_registro: false },
    { nombre: 'Gumersindo', pronunciacion: 'Gúmer', sin_registro: true }] });
  assert.throws(() => P.argsStart('nombres', []), /al menos un nombre/);
  assert.throws(() => P.argsStart('nombres', [{ nombre: '', pronunciacion: 'Zori' }]), /fila 1: falta/);
  assert.throws(() => P.argsStart('nombres', [{ nombre: 'x'.repeat(41) }]), /40 caracteres/);
  assert.throws(() => P.argsStart('nombres', [{ nombre: 'A{seat}' }]), /llaves/);
  assert.throws(() => P.argsStart('apodos', []), /elige el modo/);
});

test('argsEdicion: agregar, editar solo lo que cambia y quitar', () => {
  assert.deepEqual(P.argsEdicion('agregar', { nombre: 'Casimira', pronunciacion: 'Casi' }),
    { accion: 'agregar', nombre: 'Casimira', pronunciacion: 'Casi', sin_registro: false });
  assert.deepEqual(P.argsEdicion('editar', { id: '2', ausente: true }),
    { accion: 'editar', id: 2, ausente: true });
  assert.deepEqual(P.argsEdicion('editar', { id: 2, nombre: ' Gumer  Sindo ', sin_registro: 0 }),
    { accion: 'editar', id: 2, nombre: 'Gumer Sindo', sin_registro: false });
  assert.deepEqual(P.argsEdicion('quitar', { id: 4 }), { accion: 'quitar', id: 4 });
  assert.throws(() => P.argsEdicion('editar', { id: 2 }), /nada que editar/);
  assert.throws(() => P.argsEdicion('quitar', {}), /id/);
  assert.throws(() => P.argsEdicion('bailar', {}), /desconocida/);
  assert.throws(() => P.argsEdicion('agregar', { nombre: ' ' }), /falta el nombre/);
});

test('borrador: precarga, pegar varios nombres, editar y quitar sin mutar', () => {
  const b0 = P.desdePrecarga([{ nombre: 'Zoraida', pronunciacion: '', sin_registro: false }]);
  const b1 = P.agregarLineas(b0, 'Gumersindo\n\n  Eufrasio \r\n');
  assert.deepEqual(b1.map((f) => f.nombre), ['Zoraida', 'Gumersindo', 'Eufrasio']);
  const b2 = P.editarFila(b1, 1, { pronunciacion: 'Gúmer' });
  assert.equal(b2[1].pronunciacion, 'Gúmer');
  assert.equal(b1[1].pronunciacion, '');
  assert.deepEqual(P.quitarFila(b2, 0).map((f) => f.nombre), ['Gumersindo', 'Eufrasio']);
  assert.deepEqual(P.filaVacia(), { nombre: '', pronunciacion: '', sin_registro: false });
});

test('vista: elegir modo antes de iniciar, editar en vivo solo en modo nombres', () => {
  const inicio = P.vista({ estado: 'inicio', turnos: 'puestos', participantes: [],
    precarga: [{ nombre: 'Zoraida' }] }, CONECTADO);
  assert.equal(inicio.elegirModo, true);
  assert.equal(inicio.editarEnVivo, false);
  assert.equal(inicio.precarga, 1);
  const v = P.vista(estadoNombres(), CONECTADO);
  assert.equal(v.elegirModo, false);
  assert.equal(v.editarEnVivo, true);
  assert.equal(v.resumen, 'Vuelta 1 · 2 de 3 ya participaron');
  assert.deepEqual(v.filas.map((f) => [f.id, f.participo, f.actual, f.ausente, f.sinRegistro]),
    [[1, true, false, false, false], [2, true, true, false, false],
      [3, false, false, false, true], [4, false, false, true, false]]);
  const puestos = P.vista(estadoNombres({ turnos: 'puestos', participantes: [] }), CONECTADO);
  assert.equal(puestos.editarEnVivo, false);
  assert.match(puestos.resumen, /por puestos/);
  assert.equal(P.vista(estadoNombres({ estado: 'fin_sesion' }), CONECTADO).editarEnVivo, false);
  assert.equal(P.vista(estadoNombres(), { conectado: false }).editarEnVivo, false);
});

test('las vistas dicen el nombre de quien tiene el turno', () => {
  const st = estadoNombres();
  const t = L.vistaTallerista(st);
  assert.equal(t.turno, 'Gumersindo');
  assert.match(t.accion, /Pásale el celular a Gumersindo/);
  assert.match(L.accionTallerista(Object.assign({}, st, { estado: 'juicio' })), /de Gumersindo/);
  const o = L.vistaOperador(st, null, CONECTADO);
  assert.equal(o.puesto, 'Gumersindo (id 2)');
  assert.deepEqual(o.puestos, []);                  // sin cuadrícula de puestos
  assert.equal(o.juicio.quien, 'Zoraida');
  // modo puestos, igual que antes
  const p = L.vistaOperador(estadoNombres({ turnos: 'puestos', nombre: null, n_puestos: 3,
    participantes: [], ultimo_juicio: null }), null, CONECTADO);
  assert.equal(p.turno, 'Puesto 2');
  assert.equal(p.puestos.length, 3);
});

test('comando participantes: solo el operador y solo en una sesión por nombres', () => {
  assert.deepEqual(L.comando('participantes', { accion: 'quitar', id: 4 }, 'operador'),
    { cmd: 'participantes', args: { accion: 'quitar', id: 4, quien: 'operador' } });
  assert.throws(() => L.comando('participantes', {}, 'tallerista'), /no manda/);
  assert.equal(L.habilitados(estadoNombres(), CONECTADO).participantes, true);
  assert.equal(L.habilitados(estadoNombres({ turnos: 'puestos' }), CONECTADO).participantes, false);
  assert.equal(L.habilitados(estadoNombres({ estado: 'inicio' }), CONECTADO).participantes, false);
});
