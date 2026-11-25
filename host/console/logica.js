/*
 * Lógica de la consola del Veo veo, sin DOM ni ROS (docs/diseno.md § Consola web).
 *
 * Funciones puras: qué comandos se pueden mandar en cada estado, qué ve cada vista y
 * qué se recuerda de /veoveo/events. La usan consola.js en el navegador (global
 * VeoveoLogica) y los tests de Node (require).
 */
(function (root, factory) {
  if (typeof module === 'object' && module.exports) {
    module.exports = factory();
  } else {
    root.VeoveoLogica = factory();
  }
}(typeof self !== 'undefined' ? self : this, function () {
  'use strict';

  const ESTADOS = {
    inicio: 'Sin iniciar',
    barrido: 'Barrido',
    eleccion: 'Elección',
    coro: 'Coro',
    pista: 'Pista',
    espera_intento: 'Espera intento',
    juicio: 'Juicio',
    revelar: 'Revelar',
    retiro: 'Retiro',
    fin_sesion: 'Fin de sesión',
  };

  // [lp:comandos]
  // Comandos de /veoveo/control que manda la consola, con la vista que los tiene.
  const COMANDOS = {
    pause: ['tallerista', 'operador'],
    resume: ['tallerista', 'operador'],
    repeat: ['tallerista', 'operador'],
    skip: ['tallerista', 'operador'],
    end: ['tallerista', 'operador'],
    start: ['operador'],
    retirado: ['operador'],
    fix_transcript: ['operador'],
    fix_verdict: ['operador'],
    veto_clue: ['operador'],
    no_record: ['operador'],
  };
  // Los que no se pueden deshacer piden confirmación en la página.
  const CON_CONFIRMACION = ['skip', 'end', 'no_record'];
  const RESULTADOS = ['acierto', 'fallo', 'rendicion'];

  /** Mensaje para /veoveo/control: {cmd, args}, con `quien` = la vista que lo manda. */
  function comando(cmd, args, quien) {
    if (!COMANDOS[cmd]) {
      throw new Error(`comando desconocido: ${cmd}`);
    }
    if (!COMANDOS[cmd].includes(quien)) {
      throw new Error(`la vista ${quien} no manda ${cmd}`);
    }
    if (cmd === 'fix_verdict' && !RESULTADOS.includes(args && args.resultado)) {
      throw new Error('fix_verdict necesita resultado: acierto, fallo o rendicion');
    }
    if (cmd === 'fix_transcript' && !(args && String(args.texto || '').trim())) {
      throw new Error('fix_transcript necesita el texto corregido');
    }
    return { cmd, args: Object.assign({}, args || {}, { quien }) };
  }
  // [/lp]

  /** Vista y URL de rosbridge desde la query: ?vista=operador&ws=ws://host:9090 */
  function opciones(search, hostname) {
    const q = new URLSearchParams(search || '');
    const vista = ['tallerista', 'operador'].includes(q.get('vista')) ? q.get('vista') : null;
    const ws = q.get('ws') || `ws://${hostname || 'localhost'}:9090`;
    return { vista, ws };
  }

  /** El logger está vivo si /event_logger está suscrito a /veoveo/events (rosapi). */
  function loggerVivo(suscriptores) {
    return (suscriptores || []).some((n) => n === '/event_logger' || n.endsWith('/event_logger'));
  }

  // [lp:habilitados]
  /** {cmd: bool}: qué botones se pueden usar. `ctx` = {conectado, loggerVivo}. */
  function habilitados(st, ctx) {
    const h = {};
    Object.keys(COMANDOS).forEach((c) => { h[c] = false; });
    if (!ctx || !ctx.conectado || !st) {
      return h;
    }
    const activo = st.estado !== 'inicio' && st.estado !== 'fin_sesion';
    h.start = st.estado === 'inicio' && Boolean(ctx.loggerVivo);
    h.pause = activo && !st.pausado;
    h.resume = activo && Boolean(st.pausado);
    h.repeat = activo && !st.pausado;
    h.skip = activo && st.estado !== 'retiro';
    h.end = activo;
    h.retirado = st.estado === 'retiro';
    h.fix_verdict = activo && Boolean(st.ultimo_juicio);
    h.fix_transcript = h.fix_verdict;
    h.veto_clue = activo && (st.pistas || []).some((p) => p.fuente === 'llm');
    h.no_record = st.estado !== 'fin_sesion';
    return h;
  }
  // [/lp]

  // [lp:mic-manual]
  /** Respaldo del micrófono (mic_client --modo manual): el operador marca el inicio y
   *  el fin del intento del turno abierto. Mensaje para /veoveo/mic_manual. */
  function micManual(accion, st) {
    if (accion !== 'inicio' && accion !== 'fin') {
      throw new Error(`acción de micrófono desconocida: ${accion}`);
    }
    return { turn_id: st && st.turn_id, accion };
  }

  /** Los botones del micrófono solo sirven con un turno abierto y sin pausa. */
  function habilitadosMic(st, ctx) {
    const ok = Boolean(ctx && ctx.conectado && st && st.estado === 'espera_intento'
      && !st.pausado && st.turn_id);
    return { inicio: ok, fin: ok };
  }
  // [/lp]

  // Modo de la sesión: llm es el del estudio; guion, solo desarrollo sin red.
  const MODOS = { llm: 'LLM', guion: 'Guion (desarrollo)' };

  function mmss(s) {
    if (s === null || s === undefined) {
      return '—';
    }
    const t = Math.max(0, Math.round(s));
    return `${Math.floor(t / 60)}:${String(t % 60).padStart(2, '0')}`;
  }

  /** Aviso fijo cuando el event_logger no puede escribir (state.registro.ok falso). */
  function avisoRegistro(st) {
    const r = st && st.registro;
    if (!r || r.ok !== false) {
      return null;
    }
    return `El registro de la sesión NO se está guardando (${r.error || 'error desconocido'}). `
      + `Eventos perdidos: ${r.perdidos || 0}.`;
  }

  // [lp:vistas]
  /** Lo que ve el tallerista. Nunca incluye el objeto elegido ni las pistas por decir. */
  function vistaTallerista(st) {
    if (!st) {
      return { estado: 'Sin estado', ronda: '—', modo: '—', pista: '—', puesto: '—',
        intentos: '—', tiempo: '—', pausado: false, registro: null };
    }
    let ronda = '—';
    if (st.ronda !== null && st.ronda !== undefined) {
      ronda = st.practica ? 'Práctica' : `Ronda ${st.ronda}`;
    }
    return {
      estado: ESTADOS[st.estado] || st.estado,
      ronda,
      modo: MODOS[st.modo] || st.modo || '—',
      pista: st.k ? `${st.k} de 3` : '—',
      puesto: st.seat === null || st.seat === undefined ? '—' : String(st.seat),
      intentos: `${st.intentos_en_pista || 0} en esta pista · ${st.fallos || 0} fallos`,
      tiempo: mmss(st.tiempo_restante_s),
      pausado: Boolean(st.pausado),
      registro: avisoRegistro(st),
    };
  }

  /** Lo que ve el operador: lo del tallerista más objeto, pistas, juicio y puestos. */
  function vistaOperador(st) {
    const v = vistaTallerista(st);
    if (!st) {
      return Object.assign(v, { objeto: '—', pistas: [], juicio: null, puestos: [] });
    }
    const sinReg = new Set(st.sin_registro || []);
    const puestos = [];
    for (let s = 1; s <= (st.n_puestos || 0); s += 1) {
      puestos.push({ seat: s, sinRegistro: sinReg.has(s), actual: s === st.seat });
    }
    return Object.assign(v, {
      objeto: st.objeto ? st.objeto.replace(/_/g, ' ') : '—',
      pistas: (st.pistas || []).map((p) => Object.assign({}, p, {
        vetable: p.fuente === 'llm',
      })),
      juicio: st.ultimo_juicio || null,
      puestos,
    });
  }
  // [/lp]

  // [lp:memoria]
  const MAX_ALERTAS = 50;

  /** Recuerda de /veoveo/events lo que el operador necesita: alertas y veredictos
   *  para revisión. Devuelve una memoria nueva; no modifica la anterior. */
  function registrarEvento(memoria, ev) {
    const m = {
      alertas: (memoria && memoria.alertas) || [],
      revision: (memoria && memoria.revision) || [],
      loggerEventos: ((memoria && memoria.loggerEventos) || 0) + 1,
    };
    if (!ev || typeof ev !== 'object') {
      return m;
    }
    if (ev.tipo === 'alerta') {
      m.alertas = [{ ts: ev.ts, ronda: ev.ronda, mensaje: ev.mensaje }]
        .concat(m.alertas).slice(0, MAX_ALERTAS);
    } else if (ev.tipo === 'veredicto' && ev.corrige_turno) {
      m.revision = m.revision.map((r) => (r.turn_id === ev.corrige_turno
        ? Object.assign({}, r, { revisado: true, resultado: ev.resultado }) : r));
    } else if (ev.tipo === 'veredicto' && ev.revision) {
      m.revision = [{ ts: ev.ts, ronda: ev.ronda, turn_id: ev.turn_id,
        resultado: ev.resultado, metodo: ev.metodo, revisado: false }].concat(m.revision);
    }
    return m;
  }
  // [/lp]

  return {
    ESTADOS, COMANDOS, CON_CONFIRMACION, RESULTADOS,
    comando, opciones, loggerVivo, habilitados, micManual, habilitadosMic, mmss,
    vistaTallerista, vistaOperador, registrarEvento, avisoRegistro,
  };
}));
