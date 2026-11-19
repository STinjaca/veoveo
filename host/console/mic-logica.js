/*
 * Lógica de la app del micrófono, sin DOM ni audio del navegador (docs/diseno.md,
 * Cambios aprobados, punto 6). La usan mic.js en el navegador (global VeoveoMic) y los
 * tests de Node (require).
 *
 * El audio se graba a la tasa del navegador (44,1 o 48 kHz), se pasa a 16 kHz y a
 * int16, que es lo que espera Whisper en el mic_client.
 */
(function (root, factory) {
  if (typeof module === 'object' && module.exports) {
    module.exports = factory();
  } else {
    root.VeoveoMic = factory();
  }
}(typeof self !== 'undefined' ? self : this, function () {
  'use strict';

  const TASA = 16000;

  /** Une los bloques Float32 que manda el grabador. */
  function unir(bloques) {
    const n = bloques.reduce((s, b) => s + b.length, 0);
    const out = new Float32Array(n);
    let i = 0;
    for (const b of bloques) {
      out.set(b, i);
      i += b.length;
    }
    return out;
  }

  // [lp:mic-remuestrear]
  /** De `de` Hz a `a` Hz por interpolación lineal. Para voz a 16 kHz alcanza: Whisper
      no necesita más, y el filtro antialias del navegador ya cortó lo de arriba. */
  function remuestrear(x, de, a) {
    if (de === a) {
      return Float32Array.from(x);
    }
    const n = Math.floor((x.length * a) / de);
    const out = new Float32Array(n);
    const paso = de / a;
    for (let i = 0; i < n; i += 1) {
      const p = i * paso;
      const j = Math.floor(p);
      const f = p - j;
      const b = j + 1 < x.length ? x[j + 1] : x[j];
      out[i] = x[j] * (1 - f) + b * f;
    }
    return out;
  }
  // [/lp]

  /** Float32 en [-1, 1] a int16 little-endian (Int16Array usa el orden del equipo, que
      en celulares y Macs es little-endian; se verifica en mic.js). */
  function aInt16(x) {
    const out = new Int16Array(x.length);
    for (let i = 0; i < x.length; i += 1) {
      const v = Math.max(-1, Math.min(1, x[i]));
      out[i] = v < 0 ? Math.round(v * 32768) : Math.round(v * 32767);
    }
    return out;
  }

  // [lp:mic-vista]
  /** Qué muestra la página según el estado que manda el mic_client. `puede`: el botón
      está activo. */
  function vista(st) {
    if (!st || !st.conectado) {
      return { clase: 'espera', titulo: 'Sin conexión con el juego', detalle: 'Avísale al operador.', puede: false };
    }
    if (st.grabando) {
      return { clase: 'escuchando', titulo: 'Escuchando…', detalle: 'Suelta el botón cuando termines.', puede: true };
    }
    if (st.pausado) {
      return { clase: 'espera', titulo: 'Pausa', detalle: 'El juego sigue en un momento.', puede: false };
    }
    if (st.pensando) {
      return { clase: 'pensando', titulo: 'El robot está pensando…', detalle: 'Pasa el celular al siguiente puesto.', puede: false };
    }
    if (st.turno && !st.turno.usado) {
      return { clase: 'turno', titulo: `Puesto ${st.turno.seat}: ¡tu turno!`,
        detalle: 'Mantén presionado el botón mientras dices tu respuesta.', puede: true };
    }
    return { clase: 'espera', titulo: 'Espera tu turno', detalle: 'El robot dirá qué puesto sigue.', puede: false };
  }
  // [/lp]

  return { TASA, unir, remuestrear, aInt16, vista };
}));
