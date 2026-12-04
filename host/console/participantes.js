/*
 * Participantes del modo nombres en la consola del operador, sin DOM ni ROS.
 *
 * - Antes de iniciar: el modo de turnos (puestos o nombres) y un borrador de la lista que
 *   viaja en `start` como {turnos, participantes: [{nombre, pronunciacion, sin_registro}]}.
 * - Con la sesión en curso: la lista viene de /veoveo/state (con ids, quién ya participó y
 *   quién tiene el turno) y se edita con el comando `participantes`
 *   ({accion: agregar|editar|quitar, …}).
 *
 * Las mismas reglas que core/participantes.py, para avisar antes de mandar; la máquina de
 * estados vuelve a validar y rechaza con una alerta. Los nombres solo viven en memoria:
 * nada de esto se guarda en el navegador (ni localStorage) ni en el registro.
 *
 * La usan participantes-ui.js en el navegador (global VeoveoParticipantes) y los tests de
 * Node (require).
 */
(function (root, factory) {
  if (typeof module === 'object' && module.exports) {
    module.exports = factory();
  } else {
    root.VeoveoParticipantes = factory();
  }
}(typeof self !== 'undefined' ? self : this, function () {
  'use strict';

  const MAX_PARTICIPANTES = 60;
  const MAX_NOMBRE = 40;
  const MAX_PRONUNCIACION = 60;
  const TURNOS = ['puestos', 'nombres'];

  // [lp:consola-participantes-validar]
  function limpiar(valor, campo, donde, maximo, obligatorio) {
    const texto = String(valor === undefined || valor === null ? '' : valor)
      .split(/\s+/).filter(Boolean).join(' ');
    if (/[\u0000-\u001f\u007f]/.test(texto)) {
      throw new Error(`${donde}: ${campo} tiene caracteres no permitidos`);
    }
    if (obligatorio && !texto) {
      throw new Error(`${donde}: falta el nombre`);
    }
    if (texto.length > maximo) {
      throw new Error(`${donde}: ${campo} pasa de ${maximo} caracteres`);
    }
    if (/[{}]/.test(texto)) {
      throw new Error(`${donde}: ${campo} no puede tener llaves`);
    }
    return texto;
  }

  /** Una fila limpia {nombre, pronunciacion, sin_registro} o un Error con el motivo. */
  function validarFila(fila, donde) {
    const f = fila || {};
    return {
      nombre: limpiar(f.nombre, 'el nombre', donde, MAX_NOMBRE, true),
      pronunciacion: limpiar(f.pronunciacion, 'la pronunciación', donde, MAX_PRONUNCIACION, false),
      sin_registro: Boolean(f.sin_registro),
    };
  }

  /** args de `start`. En modo nombres valida el borrador; la cantidad de filas es la
   *  cantidad de participantes. */
  function argsStart(turnos, borrador) {
    if (!TURNOS.includes(turnos)) {
      throw new Error('elige el modo: puestos o nombres');
    }
    if (turnos === 'puestos') {
      return { turnos };
    }
    const filas = (borrador || []).filter((f) => String(f.nombre || '').trim()
      || String(f.pronunciacion || '').trim());
    if (!filas.length) {
      throw new Error('modo nombres: escribe al menos un nombre');
    }
    if (filas.length > MAX_PARTICIPANTES) {
      throw new Error(`modo nombres: más de ${MAX_PARTICIPANTES} participantes`);
    }
    return { turnos, participantes: filas.map((f, i) => validarFila(f, `fila ${i + 1}`)) };
  }

  /** args del comando `participantes` (edición en caliente). */
  function argsEdicion(accion, datos) {
    const d = datos || {};
    if (accion === 'agregar') {
      return Object.assign({ accion }, validarFila(d, 'nuevo participante'));
    }
    if (accion !== 'editar' && accion !== 'quitar') {
      throw new Error(`acción desconocida: ${accion}`);
    }
    const id = Number(d.id);
    if (!Number.isInteger(id) || id < 1) {
      throw new Error('falta el id del participante');
    }
    if (accion === 'quitar') {
      return { accion, id };
    }
    const out = { accion, id };
    const donde = `participante ${id}`;
    if ('nombre' in d) {
      out.nombre = limpiar(d.nombre, 'el nombre', donde, MAX_NOMBRE, true);
    }
    if ('pronunciacion' in d) {
      out.pronunciacion = limpiar(d.pronunciacion, 'la pronunciación', donde, MAX_PRONUNCIACION, false);
    }
    ['sin_registro', 'ausente'].forEach((k) => {
      if (k in d) {
        out[k] = Boolean(d[k]);
      }
    });
    if (Object.keys(out).length === 2) {
      throw new Error(`${donde}: no hay nada que editar`);
    }
    return out;
  }
  // [/lp]

  // ------------------------------------------------------------ borrador (antes de start)

  function filaVacia() {
    return { nombre: '', pronunciacion: '', sin_registro: false };
  }

  /** Borrador nuevo desde la precarga de /veoveo/state (archivo local ignorado por git). */
  function desdePrecarga(precarga) {
    return (precarga || []).map((p) => ({ nombre: p.nombre || '', pronunciacion: p.pronunciacion || '',
      sin_registro: Boolean(p.sin_registro) }));
  }

  /** Pegar varios nombres, uno por línea. Devuelve un borrador nuevo. */
  function agregarLineas(borrador, texto) {
    const nuevas = String(texto || '').split(/\r?\n/).map((l) => l.trim()).filter(Boolean)
      .map((nombre) => ({ nombre, pronunciacion: '', sin_registro: false }));
    return (borrador || []).concat(nuevas);
  }

  function editarFila(borrador, i, cambios) {
    return (borrador || []).map((f, j) => (j === i ? Object.assign({}, f, cambios) : f));
  }

  function quitarFila(borrador, i) {
    return (borrador || []).filter((_, j) => j !== i);
  }

  // ------------------------------------------------------------ vista

  // [lp:consola-participantes-vista]
  /** Lo que muestra la tarjeta de participantes. `st` es /veoveo/state. */
  function vista(st, ctx) {
    const conectado = Boolean(ctx && ctx.conectado && st);
    const inicio = !st || st.estado === 'inicio';
    const fin = Boolean(st && st.estado === 'fin_sesion');
    const nombres = Boolean(st && st.turnos === 'nombres');
    const filas = nombres ? (st.participantes || []).map((p) => ({
      id: p.id, nombre: p.nombre, pronunciacion: p.pronunciacion || '',
      sinRegistro: Boolean(p.sin_registro), ausente: Boolean(p.ausente),
      participo: Boolean(p.participo), actual: Boolean(p.actual),
    })) : [];
    const presentes = filas.filter((f) => !f.ausente);
    const ya = presentes.filter((f) => f.participo).length;
    let resumen = '';
    if (nombres) {
      resumen = st.vuelta ? `Vuelta ${st.vuelta} · ${ya} de ${presentes.length} ya participaron`
        : `${presentes.length} participantes; nadie ha tenido turno`;
    } else if (!inicio) {
      resumen = 'Sesión por puestos: el robot llama por número.';
    }
    return {
      elegirModo: conectado && inicio,          // antes de start: modo y borrador
      editarEnVivo: conectado && nombres && !inicio && !fin,
      turnos: st ? st.turnos || 'puestos' : null,
      filas,
      resumen,
      precarga: inicio && st && st.precarga ? st.precarga.length : 0,
    };
  }
  // [/lp]

  return {
    MAX_PARTICIPANTES, MAX_NOMBRE, MAX_PRONUNCIACION, TURNOS,
    validarFila, argsStart, argsEdicion, filaVacia, desdePrecarga, agregarLineas, editarFila,
    quitarFila, vista,
  };
}));
