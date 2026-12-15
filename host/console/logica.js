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
    nueva_sesion: ['operador'],    // desde Fin de sesión vuelve a Inicio sin reiniciar el juego
    retirado: ['operador'],
    fix_transcript: ['operador'],
    fix_verdict: ['operador'],
    veto_clue: ['operador'],
    no_record: ['operador'],
    participantes: ['operador'],   // edición en caliente de la lista (modo nombres)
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
    h.nueva_sesion = st.estado === 'fin_sesion';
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
    h.participantes = activo && st.turnos === 'nombres';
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
  const INTENTOS_POR_PISTA = 3;
  const FALLOS_POR_RONDA = 9;
  const FUENTES = { ficha: 'ficha', regla: 'regla del guion', llm: 'LLM' };

  /** Quién tiene el turno: el nombre en modo nombres (solo en memoria, de /veoveo/state),
   *  si no "Puesto N". null si nadie. */
  function quienTurno(st) {
    if (!st || st.seat === null || st.seat === undefined) {
      return null;
    }
    return st.turnos === 'nombres' && st.nombre ? st.nombre : `Puesto ${st.seat}`;
  }

  /** Qué tiene que hacer el tallerista ahora, en una frase para leer de lejos. */
  function accionTallerista(st) {
    if (!st) {
      return 'Esperando la conexión con el juego.';
    }
    if (st.pausado && st.pausa_sistema === 'robot') {
      return 'Un momento: el robot se está reconectando. El juego sigue solo.';
    }
    if (st.pausado && st.pausa_sistema === 'sin_voz') {
      return 'El robot no está hablando. Esperen un momento.';
    }
    if (st.pausado) {
      return 'Juego en pausa. Toca Reanudar para seguir.';
    }
    const puesto = st.seat === null || st.seat === undefined ? null : st.seat;
    const nombre = st.turnos === 'nombres' && st.nombre ? st.nombre : null;
    switch (st.estado) {
      case 'inicio':
        return 'Espera a que el operador inicie la sesión.';
      case 'barrido':
      case 'eleccion':
        return 'El robot está mirando el salón para elegir un objeto. Que nadie se pare frente a él.';
      case 'coro':
        return 'Guía el coro: la clase responde «¿Qué ves?» y después «¿Qué cosita es?».';
      case 'pista':
        return 'Que la clase escuche la pista del robot.';
      case 'espera_intento':
        if (nombre) {
          return `Pásale el celular a ${nombre}: que mantenga el botón y diga su intento.`;
        }
        return puesto === null ? 'Espera a que el robot diga qué puesto sigue.'
          : `Pide a la persona del puesto ${puesto} que mantenga el botón y diga su intento.`;
      case 'juicio':
        if (nombre) {
          return `El robot está pensando la respuesta de ${nombre}.`;
        }
        return puesto === null ? 'El robot está pensando la respuesta.'
          : `El robot está pensando la respuesta del puesto ${puesto}.`;
      case 'revelar':
        return 'El robot revela el objeto. Celebren o vean cuál era.';
      case 'retiro':
        return 'Retiren el objeto de su lugar. El operador confirma cuando esté listo.';
      case 'fin_sesion':
        return 'Sesión terminada. ¡Gracias!';
      default:
        return ESTADOS[st.estado] || '—';
    }
  }

  /** Cuántos intentos quedan: en la pista actual y en la ronda (9 fallos la terminan). */
  function intentosQuedan(st) {
    if (!st || !st.k) {
      return { pista: null, ronda: null, texto: '—' };
    }
    const pista = Math.max(0, INTENTOS_POR_PISTA - (st.intentos_en_pista || 0));
    const ronda = Math.max(0, FALLOS_POR_RONDA - (st.fallos || 0));
    const plural = (n) => (n === 1 ? 'intento' : 'intentos');
    return { pista, ronda, texto: `${pista} ${plural(pista)} en esta pista · ${ronda} en la ronda` };
  }

  /** Lo que ve el tallerista. Nunca incluye el objeto elegido ni el texto de las pistas:
   *  solo campos derivados del turno, la pista k y los contadores. */
  function vistaTallerista(st) {
    if (!st) {
      return { estado: 'Sin estado', ronda: '—', modo: '—', pista: '—', puesto: '—',
        intentos: '—', tiempo: '—', pausado: false, registro: null,
        accion: accionTallerista(null), turno: '—', quedan: '—' };
    }
    let ronda = '—';
    if (st.ronda !== null && st.ronda !== undefined) {
      ronda = st.practica ? 'Práctica' : `Ronda ${st.ronda}`;
    }
    const puesto = st.seat === null || st.seat === undefined ? '—' : String(st.seat);
    const quien = quienTurno(st);
    return {
      estado: ESTADOS[st.estado] || st.estado,
      ronda,
      modo: MODOS[st.modo] || st.modo || '—',
      pista: st.k ? `${st.k} de 3` : '—',
      puesto: st.turnos === 'nombres' && quien ? `${quien} (id ${puesto})` : puesto,
      intentos: `${st.intentos_en_pista || 0} en esta pista · ${st.fallos || 0} fallos`,
      tiempo: mmss(st.tiempo_restante_s),
      pausado: Boolean(st.pausado),
      registro: avisoRegistro(st),
      accion: accionTallerista(st),
      turno: quien || '—',
      quedan: intentosQuedan(st).texto,
    };
  }

  /** Cómo se decidió un veredicto, en palabras: local, LLM o respaldo degradado. */
  function metodoJuicio(j) {
    if (!j) {
      return '—';
    }
    const partes = [];
    if (j.metodo === 'comando') {
      partes.push('comando');
    } else if (j.metodo === 'timeout') {
      partes.push('sin intento (30 s)');
    } else if (j.metodo === 'operador') {
      partes.push('corregido por el operador');
    } else if (j.via === 'llm' || j.metodo === 'llm') {
      partes.push('LLM');
    } else {
      partes.push(`local (${j.metodo})`);
    }
    if (j.degradado) {
      partes.push('degradado: el LLM no respondió');
    }
    return partes.join(' · ');
  }

  /** Avisos del sistema que el operador debe ver siempre arriba. {clave, nivel, texto} */
  function alertasSistema(st, memoria, ctx) {
    const m = memoria || {};
    const out = [];
    if (ctx && ctx.conectado === false) {
      out.push({ clave: 'rosbridge', nivel: 'mal', texto: 'Sin conexión con el juego (rosbridge).' });
    }
    if ((ctx && ctx.conectado && ctx.loggerVivo === false) || (st && st.registro && st.registro.ok === false)) {
      out.push({ clave: 'logger', nivel: 'mal',
        texto: st && st.registro && st.registro.ok === false
          ? `Logger caído: el registro no se guarda (${st.registro.error || 'error'}).`
          : 'Logger caído: el event_logger no responde.' });
    }
    if (st && st.robot && st.robot.ok === false) {
      // 'NAOqi' en faltan: la sonda del renderer no obtuvo respuesta de NAOqi (corte de
      // red: los nodos de SinfonIA siguen vivos, pero su sesión con el robot no).
      // '<ns>/joint_states': el driver quedó vivo y mudo tras un corte; el guardián del
      // bringup lo relanza (unos 35 s).
      const todas = st.robot.faltan || [];
      const naoqi = todas.includes('NAOqi');
      const cabeza = todas.some((f) => f.endsWith('/joint_states'));
      const faltan = todas.filter((f) => f !== 'NAOqi' && !f.endsWith('/joint_states')).join(', ');
      const partes = [];
      if (naoqi) {
        partes.push('NAOqi no responde');
      }
      if (cabeza) {
        partes.push('la cabeza no obedece (el driver se relanza solo)');
      }
      if (faltan || (!naoqi && !cabeza)) {
        partes.push(`falta ${faltan || 'interfaces de /nao'}`);
      }
      // robot_caido_s: falta algo que pausa la sesión (robot.pausar_si_falta); el juego
      // se reanuda solo. Solo si no vuelve (robot_revisar) se le pide algo al operador.
      const caido = st.robot_caido_s;
      let remedio = 'Relanza make bringup.';
      if (st.robot_revisar) {
        remedio = `No vuelve hace ${Math.round(caido)} s: revisa la red del robot y, si sigue,`
          + ' relanza make bringup.';
      } else if (caido !== null && caido !== undefined) {
        remedio = 'Reconectando: el juego sigue solo cuando vuelva.';
      }
      out.push({ clave: 'robot', nivel: 'mal',
        texto: `Robot: ${partes.join('; ')}. ${remedio}` });
    }
    if (st && st.llm && st.llm.abierto) {
      out.push({ clave: 'llm', nivel: 'aviso',
        texto: `LLM sin conexión hace ${Math.round(st.llm.desde_s || 0)} s: el juego usa el`
          + ' respaldo sin esperar y vuelve al LLM solo cuando responda.' });
    }
    if (st && st.voz && st.voz.ok === false) {
      out.push({ clave: 'voz', nivel: 'mal',
        texto: `Robot sin voz: falló say en ${st.voz.racha || 1} plan(es) seguidos`
          + `${st.voz.error ? ` (${st.voz.error})` : ''}. Relanza make bringup.` });
    }
    if (m.provider === 'mock') {
      out.push({ clave: 'mock', nivel: 'mal', texto: 'Provider mock: no hay LLM real en esta sesión.' });
    }
    if (m.calibracion) {
      out.push({ clave: 'calibracion', nivel: 'aviso', texto: m.calibracion });
    }
    if (m.temperatura && m.temperatura.alta) {
      const t = m.temperatura;
      out.push({ clave: 'temperatura', nivel: 'mal',
        texto: `Temperatura alta: ${Math.round(t.max_c)} °C en ${t.articulacion || 'las piernas'} (umbral ${Math.round(t.umbral_c)} °C).` });
    }
    if (st && st.ronda !== null && st.ronda !== undefined && (m.degradadas || []).includes(st.ronda)) {
      out.push({ clave: 'degradado', nivel: 'aviso',
        texto: 'Modo degradado en esta ronda: se usa el respaldo sin LLM.' });
    }
    return out;
  }

  /** Latencia de mute a voz del último intento, con aviso sobre 3 s (RNF1). */
  function latenciaTexto(memoria) {
    const l = memoria && memoria.latencia;
    if (!l || l.ms_mute_a_voz === null || l.ms_mute_a_voz === undefined) {
      return { texto: '—', alta: false };
    }
    const s = (l.ms_mute_a_voz / 1000).toFixed(1).replace('.', ',');
    return { texto: `${s} s`, alta: l.ms_mute_a_voz > 3000 };
  }

  /** Lo que ve el operador: lo del tallerista más objeto, pistas, juicio, puestos,
   *  latencia y avisos del sistema. `memoria` sale de registrarEvento. */
  function vistaOperador(st, memoria, ctx) {
    const v = vistaTallerista(st);
    const m = memoria || {};
    const comun = { alertasSistema: alertasSistema(st, m, ctx), latencia: latenciaTexto(m) };
    if (!st) {
      return Object.assign(v, comun, { objeto: '—', pistas: [], juicio: null, puestos: [],
        pistaActual: null, turnoId: '—' });
    }
    const sinReg = new Set(st.sin_registro || []);
    const fallidos = m.fallidos || {};
    const puestos = [];
    // En modo nombres la cuadrícula de puestos no aplica: la lista va en su propia tarjeta.
    const n = st.turnos === 'nombres' ? 0 : (st.n_puestos || 0);
    for (let s = 1; s <= n; s += 1) {
      puestos.push({ seat: s, sinRegistro: sinReg.has(s), actual: s === st.seat,
        fallidos: fallidos[s] || 0 });
    }
    const pistas = (st.pistas || []).map((p) => Object.assign({}, p, {
      vetable: p.fuente === 'llm', fuenteTexto: FUENTES[p.fuente] || p.fuente,
    }));
    const actual = pistas.find((p) => p.k === st.k) || null;
    let juicio = st.ultimo_juicio || null;
    if (juicio) {
      const ev = (m.veredictos || {})[juicio.turn_id] || {};
      juicio = Object.assign({}, juicio, { via: ev.via, degradado: Boolean(ev.degradado),
        quien: juicio.nombre || `Puesto ${juicio.seat}` });
      juicio.metodoTexto = metodoJuicio(juicio);
    }
    return Object.assign(v, comun, {
      objeto: st.objeto ? st.objeto.replace(/_/g, ' ') : '—',
      pistas,
      pistaActual: actual,
      juicio,
      puestos,
      turnoId: st.turn_id || '—',
    });
  }
  // [/lp]

  // [lp:memoria]
  const MAX_ALERTAS = 50;
  const MAX_VEREDICTOS = 50;

  /** Recuerda de /veoveo/events lo que el operador necesita: alertas, veredictos para
   *  revisión, cómo se decidió cada veredicto, fallos por puesto, la última latencia,
   *  el provider, la calibración, la temperatura y las rondas degradadas. Devuelve una
   *  memoria nueva; no modifica la anterior. */
  function registrarEvento(memoria, ev) {
    const a = memoria || {};
    const m = {
      alertas: a.alertas || [],
      revision: a.revision || [],
      loggerEventos: (a.loggerEventos || 0) + 1,
      turnos: a.turnos || {},
      veredictos: a.veredictos || {},
      fallidos: a.fallidos || {},
      latencia: a.latencia || null,
      provider: a.provider || null,
      calibracion: a.calibracion || null,
      temperatura: a.temperatura || null,
      degradadas: a.degradadas || [],
    };
    if (!ev || typeof ev !== 'object') {
      return m;
    }
    if (ev.degradado === true && ev.ronda !== null && ev.ronda !== undefined
        && !m.degradadas.includes(ev.ronda)) {
      m.degradadas = m.degradadas.concat([ev.ronda]);
    }
    const sumar = (seat, d) => {
      if (seat !== undefined && seat !== null) {
        m.fallidos = Object.assign({}, m.fallidos, { [seat]: Math.max(0, (m.fallidos[seat] || 0) + d) });
      }
    };
    if (ev.tipo === 'alerta') {
      m.alertas = [{ ts: ev.ts, ronda: ev.ronda, mensaje: ev.mensaje }]
        .concat(m.alertas).slice(0, MAX_ALERTAS);
      if (/calibra/i.test(ev.mensaje || '')) {
        m.calibracion = /ejemplo/i.test(ev.mensaje)
          ? 'Calibración de ejemplo: look_at y point_at usan poses de prueba.'
          : 'Calibración incompleta: revisa las alertas.';
      }
    } else if (ev.tipo === 'turno') {
      m.turnos = Object.assign({}, m.turnos, { [ev.turn_id]: ev.seat });
    } else if (ev.tipo === 'preflight') {
      m.provider = ev.provider || null;
    } else if (ev.tipo === 'temperatura' && ev.max_c !== null && ev.max_c !== undefined) {
      m.temperatura = { max_c: ev.max_c, umbral_c: ev.umbral_c, articulacion: ev.articulacion,
        alta: ev.umbral_c !== undefined && ev.max_c >= ev.umbral_c };
    } else if (ev.tipo === 'latencia') {
      m.latencia = { turn_id: ev.turn_id, ms_mute_a_voz: ev.ms_mute_a_voz,
        ms_mute_a_respuesta: ev.ms_mute_a_respuesta };
    } else if (ev.tipo === 'veredicto' && ev.corrige_turno) {
      const antes = m.veredictos[ev.corrige_turno];
      const seat = m.turnos[ev.corrige_turno];
      if (antes) {
        sumar(seat, (ev.resultado === 'fallo' ? 1 : 0) - (antes.resultado === 'fallo' ? 1 : 0));
        m.veredictos = Object.assign({}, m.veredictos, {
          [ev.corrige_turno]: Object.assign({}, antes, { resultado: ev.resultado }) });
      }
      m.revision = m.revision.map((r) => (r.turn_id === ev.corrige_turno
        ? Object.assign({}, r, { revisado: true, resultado: ev.resultado }) : r));
    } else if (ev.tipo === 'veredicto') {
      const previo = m.veredictos[ev.turn_id];
      const nuevo = { resultado: ev.resultado, metodo: ev.metodo, via: ev.via,
        degradado: Boolean(ev.degradado), revision: Boolean(ev.revision) };
      const ids = Object.keys(m.veredictos).filter((k) => k !== ev.turn_id).slice(-(MAX_VEREDICTOS - 1));
      const recortados = {};
      ids.forEach((k) => { recortados[k] = m.veredictos[k]; });
      recortados[ev.turn_id] = nuevo;
      m.veredictos = recortados;
      if (!previo) {
        sumar(m.turnos[ev.turn_id], ev.resultado === 'fallo' ? 1 : 0);
      }
      if (ev.revision) {
        m.revision = [{ ts: ev.ts, ronda: ev.ronda, turn_id: ev.turn_id,
          resultado: ev.resultado, metodo: ev.metodo, revisado: false }].concat(m.revision);
      }
    }
    return m;
  }
  // [/lp]

  return {
    ESTADOS, COMANDOS, CON_CONFIRMACION, RESULTADOS,
    comando, opciones, loggerVivo, habilitados, micManual, habilitadosMic, mmss,
    vistaTallerista, vistaOperador, registrarEvento, avisoRegistro,
    accionTallerista, intentosQuedan, metodoJuicio, alertasSistema, latenciaTexto, quienTurno,
  };
}));
