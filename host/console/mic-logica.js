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
  // Estados del juego en los que habla el robot y nadie tiene turno.
  const ROBOT_HABLA = ['coro', 'pista', 'revelar', 'espera_intento', 'juicio'];

  const ERRORES = {
    inseguro: 'La página no es segura: el certificado fue rechazado o se abrió sin https. '
      + 'Abre la dirección https que muestra el Mac y acepta el certificado.',
    permiso: 'Sin permiso de micrófono. En iPhone: Ajustes › Safari › Micrófono › Permitir, '
      + 'y recarga la página.',
    sin_microfono: 'No se encontró un micrófono en este dispositivo.',
    conexion: 'Sin conexión al juego: revisa que el mic_client siga corriendo en el Mac '
      + 'y que este celular esté en el wifi del router.',
    rosbridge: 'Sin conexión al juego: el Mac no está conectado al robot (rosbridge). Avísale al operador.',
  };

  /** Qué muestra la página. `st` es el estado del mic_client (o null mientras conecta);
   *  `ctx` = {audio, error, conexion: 'conectando'|'ok'|'caida'}. Devuelve:
   *  clase (color), estado (la palabra grande), detalle, puesto, ultima y boton
   *  {texto, activo}: si no está activo, su texto dice por qué. */
  function vista(st, ctx) {
    const c = ctx || {};
    const err = (causa) => ({ clase: 'error', estado: 'Error', detalle: ERRORES[causa], causa,
      puesto: puestoTexto(st), ultima: ultimaTexto(st), boton: { texto: 'No disponible', activo: false } });
    if (c.error && ERRORES[c.error]) {
      return err(c.error);
    }
    if (c.conexion === 'caida') {
      return err('conexion');
    }
    if (!st) {
      return { clase: 'conectando', estado: 'Conectando', detalle: 'Buscando el juego en el Mac…',
        puesto: '', ultima: '', boton: { texto: 'Conectando…', activo: false } };
    }
    if (!st.conectado) {
      return err('rosbridge');
    }
    const base = { puesto: puestoTexto(st), ultima: ultimaTexto(st) };
    const sinAudio = { texto: 'Activa el micrófono primero', activo: false };
    if (st.grabando) {
      return Object.assign(base, { clase: 'escuchando', estado: 'Te escucho',
        detalle: 'Di tu respuesta y suelta el botón al terminar.',
        boton: { texto: 'Suelta para enviar', activo: true } });
    }
    if (st.pausado) {
      return Object.assign(base, { clase: 'espera', estado: 'En pausa',
        detalle: 'El juego sigue en un momento.', boton: { texto: 'En pausa', activo: false } });
    }
    if (st.pensando) {
      return Object.assign(base, { clase: 'procesando', estado: 'Procesando',
        detalle: porNombres(st) ? 'El robot está pensando tu respuesta. Pasa el celular a quien siga.'
          : 'El robot está pensando tu respuesta. Pasa el celular al siguiente puesto.',
        boton: { texto: 'Procesando tu intento…', activo: false } });
    }
    if (st.turno && !st.turno.usado) {
      return Object.assign(base, { clase: 'turno', estado: 'Listo',
        detalle: 'Mantén presionado el botón mientras dices tu respuesta.',
        boton: c.audio ? { texto: 'Mantén presionado para hablar', activo: true } : sinAudio });
    }
    if (ROBOT_HABLA.includes(st.juego)) {
      return Object.assign(base, { clase: 'robot', estado: 'Hablando el robot',
        detalle: porNombres(st) ? 'Escucha al robot: dirá a quién le toca.'
          : 'Escucha al robot: dirá qué puesto sigue.',
        boton: { texto: 'Espera: habla el robot', activo: false } });
    }
    return Object.assign(base, { clase: 'espera', estado: 'Listo',
      detalle: st.juego === 'barrido' || st.juego === 'eleccion'
        ? 'El robot está mirando el salón para elegir un objeto.' : 'El robot dirá qué puesto sigue.',
      boton: c.audio ? { texto: 'Espera tu turno', activo: false } : sinAudio });
  }

  // Modo nombres: el turno trae `nombre` (de /veoveo/turn) y `siguiente` dice a quién le
  // toca apenas el juego lo elige, para pasarle el celular. Los nombres solo se muestran.
  function porNombres(st) {
    return Boolean(st && ((st.turno && st.turno.nombre) || st.siguiente));
  }

  function quien(t) {
    return t.nombre ? t.nombre : `Puesto ${t.seat}`;
  }

  function puestoTexto(st) {
    if (st && st.turno && !st.turno.usado) {
      return `${quien(st.turno)}: tu turno`;
    }
    if (st && st.siguiente && st.siguiente.nombre) {
      return `Sigue ${st.siguiente.nombre}: pásale el celular`;
    }
    if (!st || !st.turno) {
      return 'Espera tu turno';
    }
    return quien(st.turno);
  }

  function ultimaTexto(st) {
    const u = st && st.ultima;
    if (!u) {
      return '';
    }
    if (u.texto === null || u.texto === undefined) {
      return u.nombre ? `${u.nombre}: intento recibido (sin registro)`
        : `Puesto ${u.seat}: intento recibido (puesto sin registro)`;
    }
    return u.texto.trim() ? `${quien(u)} dijo: “${u.texto.trim()}”`
      : `${quien(u)}: no se entendió el audio`;
  }
  // [/lp]

  /** Nivel del micrófono entre 0 y 1 (RMS en dBFS, de -60 a -10 dB), para la barra. */
  function nivel(muestras) {
    if (!muestras || !muestras.length) {
      return 0;
    }
    let suma = 0;
    for (let i = 0; i < muestras.length; i += 1) {
      suma += muestras[i] * muestras[i];
    }
    const rms = Math.sqrt(suma / muestras.length);
    if (rms <= 0) {
      return 0;
    }
    const db = 20 * Math.log10(rms);
    return Math.max(0, Math.min(1, (db + 60) / 50));
  }

  return { TASA, ERRORES, unir, remuestrear, aInt16, vista, nivel, puestoTexto };
}));
