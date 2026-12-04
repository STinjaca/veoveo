/*
 * Lógica de la cámara en la vista del operador, sin DOM ni ROS.
 *
 * - Miniaturas del último barrido (/veoveo/barrido): la última por zona, con las
 *   cajas `box_2d` ([ymin, xmin, ymax, xmax] en 0–1000) pasadas a porcentajes.
 * - Vista en vivo bajo demanda (/veoveo/camara_cmd, /veoveo/camara_vista): la
 *   consola la renueva mientras el interruptor está encendido.
 * - mirar_zona y probar_deteccion por /veoveo/control, con la misma regla de
 *   "solo fuera de una ronda" que veoveo/core/camara.py (el game_manager decide).
 *
 * Las imágenes se quedan en memoria como data URLs: no se guardan. La usan
 * camara.js en el navegador (global VeoveoCamara) y los tests de Node (require).
 */
(function (root, factory) {
  if (typeof module === 'object' && module.exports) {
    module.exports = factory();
  } else {
    root.VeoveoCamara = factory();
  }
}(typeof self !== 'undefined' ? self : this, function () {
  'use strict';

  const ZONAS = ['izquierda', 'centro', 'derecha'];
  const DESTINOS = ZONAS.concat(['clase']);
  const MIRAR = 'mirar_zona';
  const PROBAR = 'probar_deteccion';
  // La consola renueva la vista en vivo cada RENOVAR_MS; el vision_node la apaga sola
  // si pasan consola.vista_renovar_s (45 s por defecto) sin renovación.
  const RENOVAR_MS = 15000;
  // Espera en la página entre dos pruebas; el game_manager aplica consola.prueba_intervalo_s.
  const PRUEBA_MS = 10000;

  const ESTADOS_VISION = ['barrido', 'eleccion'];

  // [lp:permiso-camara-js]
  /** {ok, motivo}: misma regla que permiso() de core/camara.py. */
  function permiso(cmd, st) {
    if (!st) {
      return { ok: false, motivo: 'Sin estado del juego todavía.' };
    }
    if (st.camara === false) {
      return { ok: false, motivo: 'La cámara de la consola está apagada (consola.camara: false).' };
    }
    if (ESTADOS_VISION.includes(st.estado)) {
      return { ok: false, motivo: 'No durante el barrido ni la elección: la cabeza la mueve la visión.' };
    }
    const libre = st.estado === 'inicio' || st.estado === 'fin_sesion';
    if (cmd === MIRAR) {
      return libre || st.pausado ? { ok: true, motivo: null }
        : { ok: false, motivo: 'Solo fuera de una ronda: antes de iniciar, en pausa o al terminar.' };
    }
    if (cmd === PROBAR) {
      return libre || (st.pausado && st.estado === 'retiro') ? { ok: true, motivo: null }
        : { ok: false, motivo: 'Solo antes de iniciar, al terminar o en pausa durante el retiro.' };
    }
    return { ok: false, motivo: `Comando de cámara desconocido: ${cmd}` };
  }
  // [/lp]

  /** Mensaje de /veoveo/control para la cámara; solo lo manda el operador. */
  function comando(cmd, zona) {
    const destinos = cmd === MIRAR ? DESTINOS : cmd === PROBAR ? ZONAS : null;
    if (!destinos) {
      throw new Error(`comando de cámara desconocido: ${cmd}`);
    }
    if (!destinos.includes(zona)) {
      throw new Error(`zona inválida para ${cmd}: ${zona}`);
    }
    return { cmd, args: { zona, quien: 'operador' } };
  }

  /** Espera en la página entre dos pruebas de detección: {ok, esperaS}. */
  function pruebaDisponible(ultimaMs, ahoraMs, intervaloMs) {
    const intervalo = intervaloMs === undefined ? PRUEBA_MS : intervaloMs;
    if (ultimaMs === null || ultimaMs === undefined) {
      return { ok: true, esperaS: 0 };
    }
    const resta = intervalo - (ahoraMs - ultimaMs);
    return resta > 0 ? { ok: false, esperaS: Math.ceil(resta / 1000) } : { ok: true, esperaS: 0 };
  }

  // [lp:cajas-js]
  /** Caja [ymin, xmin, ymax, xmax] (0–1000) como posición CSS en porcentajes, o null. */
  function cajaCss(box) {
    if (!Array.isArray(box) || box.length !== 4 || !box.every((v) => typeof v === 'number' && isFinite(v))) {
      return null;
    }
    const [ymin, xmin, ymax, xmax] = box.map((v) => Math.min(1000, Math.max(0, v)));
    if (ymin >= ymax || xmin >= xmax) {
      return null;
    }
    const pct = (v) => `${(v / 10).toFixed(1)}%`;
    return { left: pct(xmin), top: pct(ymin), width: pct(xmax - xmin), height: pct(ymax - ymin) };
  }

  function dataUrl(b64) {
    return typeof b64 === 'string' && b64 ? `data:image/jpeg;base64,${b64}` : null;
  }

  /** Lo que se dibuja de una miniatura: imagen, cajas, ids sin caja y proporción. */
  function vistaZona(msg) {
    if (!msg) {
      return null;
    }
    const dets = Array.isArray(msg.detecciones) ? msg.detecciones : [];
    const cajas = [];
    const sinCaja = [];
    dets.forEach((d) => {
      const css = cajaCss(d && d.box_2d);
      if (css) {
        cajas.push({ id: String(d.id), css });
      } else if (d && d.id) {
        sinCaja.push(String(d.id));
      }
    });
    const src = dataUrl(msg.jpeg_b64);
    const proporcion = src && msg.ancho > 0 && msg.alto > 0 ? `${msg.ancho} / ${msg.alto}` : '4 / 3';
    let resumen = dets.length ? `${dets.length} detectado${dets.length === 1 ? '' : 's'}` : 'Nada detectado';
    if (msg.error) {
      resumen = `La detección falló: ${msg.error}`;
    }
    return { zona: msg.zona, src, cajas, sinCaja, proporcion, resumen, error: msg.error || null,
      hora: hora(msg.ts) };
  }
  // [/lp]

  function hora(ts) {
    const m = /T(\d{2}:\d{2}:\d{2})/.exec(String(ts || ''));
    return m ? m[1] : '';
  }

  /** Guarda la última miniatura por zona; ignora zonas desconocidas y mensajes viejos. */
  function registrarBarrido(mem, msg) {
    const m = Object.assign({}, mem || {});
    if (!msg || !ZONAS.includes(msg.zona)) {
      return m;
    }
    const previo = m[msg.zona];
    if (previo && Date.parse(previo.ts) > Date.parse(msg.ts)) {
      return m;
    }
    m[msg.zona] = msg;
    return m;
  }

  // [lp:interruptor-js]
  /** Interruptor de la vista en vivo: {encendido, motivo}. */
  function interruptorInicial() {
    return { encendido: false, motivo: null };
  }

  /** Mensaje de /veoveo/camara_cmd. */
  function mensajeVista(encender) {
    return { vista: Boolean(encender) };
  }

  /** ¿Toca renovar? Solo con el interruptor encendido, cada RENOVAR_MS. */
  function debeRenovar(sw, ultimaMs, ahoraMs) {
    return sw.encendido && (ultimaMs === null || ultimaMs === undefined || ahoraMs - ultimaMs >= RENOVAR_MS);
  }

  /** Si el vision_node apagó la vista (tope, sin renovar, deshabilitada), el interruptor
   * se apaga y deja de renovar. */
  function alRecibirVista(sw, msg) {
    if (msg && msg.activa === false && sw.encendido && msg.motivo !== 'apagada') {
      return { encendido: false, motivo: msg.motivo || null };
    }
    return sw;
  }

  const MOTIVOS_APAGADO = {
    maximo: 'Se apagó sola: llegó al tope de tiempo. Enciéndela otra vez si la necesitas.',
    sin_renovar: 'Se apagó sola: la consola dejó de renovarla.',
    apagada: 'Apagada.',
  };

  function textoApagado(motivo) {
    return MOTIVOS_APAGADO[motivo] || (motivo ? `Apagada (${motivo}).` : 'Apagada.');
  }
  // [/lp]

  const NOMBRES = { mirar_zona: 'Mirar', probar_deteccion: 'Probar detección' };

  /** Texto de una respuesta de /veoveo/camara_resp. */
  function textoRespuesta(r) {
    if (!r) {
      return '';
    }
    const que = `${NOMBRES[r.cmd] || r.cmd} ${r.zona || ''}`.trim();
    if (!r.ok) {
      return `${que}: no se hizo. ${r.motivo || ''}`.trim();
    }
    if (r.cmd === PROBAR) {
      const ids = Array.isArray(r.detectados) ? r.detectados : [];
      const lista = ids.length ? ids.join(', ') : 'nada';
      return `${que}: listo en ${r.ms} ms. Detectó: ${lista}.`;
    }
    return `${que}: listo.`;
  }

  return {
    ZONAS, DESTINOS, MIRAR, PROBAR, RENOVAR_MS, PRUEBA_MS,
    permiso, comando, pruebaDisponible, cajaCss, dataUrl, vistaZona, registrarBarrido,
    interruptorInicial, mensajeVista, debeRenovar, alRecibirVista, textoApagado, textoRespuesta,
  };
}));
