/*
 * Cámara de Orion en la vista del operador (nunca en la del tallerista).
 *
 * Conexión propia a rosbridge, aparte de consola.js, para que esta sección no
 * dependa de su código:
 * - /veoveo/barrido (transient local): la última miniatura por zona con sus cajas.
 * - /veoveo/camara_vista y /veoveo/camara_cmd: vista en vivo mientras el
 *   interruptor está encendido; se renueva cada RENOVAR_MS.
 * - /veoveo/control: mirar_zona y probar_deteccion; /veoveo/camara_resp: el
 *   resultado o el motivo del rechazo.
 * - /veoveo/state: para habilitar los botones (el game_manager decide igual).
 *
 * Las imágenes son data URLs en memoria: no se guardan ni se descargan.
 * La lógica está en camara-logica.js.
 */
(function () {
  'use strict';

  const L = window.VeoveoLogica;
  const C = window.VeoveoCamara;
  const opts = L.opciones(window.location.search, window.location.hostname);
  const seccion = document.getElementById('o-camara');
  // consola.js quita la vista que no es; sin la sección, el tallerista nunca se suscribe.
  if (opts.vista !== 'operador' || !seccion) {
    return;
  }
  const REINTENTO_MS = 2000;

  let ros = null;
  let control = null;
  let cmdVista = null;
  let subs = [];
  let estado = null;
  let barrido = {};
  let sw = C.interruptorInicial();
  let ultimaRenovacion = null;
  let ultimaPrueba = null;
  let respuesta = null;
  let vivo = null;           // último mensaje de /veoveo/camara_vista
  let ampliada = null;       // zona ampliada en el diálogo, o 'vivo'

  const $ = (id) => document.getElementById(id);
  const dialogo = $('o-camara-dialogo');

  // ------------------------------------------------------------ dibujo

  // [lp:lienzo-js]
  /** Imagen con sus cajas encima, en porcentajes: sirve igual en chico y ampliado. */
  function lienzo(v) {
    const caja = document.createElement('div');
    caja.className = 'lienzo';
    caja.style.aspectRatio = v.proporcion;
    if (v.src) {
      const img = document.createElement('img');
      img.src = v.src;
      img.alt = `Lo que ve Orion: ${v.zona}`;
      caja.appendChild(img);
    } else {
      const vacio = document.createElement('span');
      vacio.className = 'sin-imagen';
      vacio.textContent = 'Sin imagen de la cámara';
      caja.appendChild(vacio);
    }
    v.cajas.forEach((c) => {
      const r = document.createElement('div');
      r.className = 'caja';
      Object.assign(r.style, c.css);
      const et = document.createElement('span');
      et.textContent = c.id;
      r.appendChild(et);
      caja.appendChild(r);
    });
    return caja;
  }
  // [/lp]

  function renderBarrido() {
    const cont = $('o-camara-zonas');
    cont.replaceChildren(...C.ZONAS.map((zona) => {
      const fig = document.createElement('figure');
      fig.className = 'zona';
      const v = C.vistaZona(barrido[zona]);
      if (v) {
        const b = document.createElement('button');
        b.className = 'ampliar';
        b.title = 'Ampliar';
        b.dataset.ampliar = zona;
        b.appendChild(lienzo(v));
        fig.appendChild(b);
      } else {
        const vacio = document.createElement('div');
        vacio.className = 'lienzo vacio';
        vacio.textContent = 'Sin barrido todavía';
        fig.appendChild(vacio);
      }
      const pie = document.createElement('figcaption');
      const titulo = document.createElement('strong');
      titulo.textContent = zona;
      pie.appendChild(titulo);
      if (v) {
        pie.appendChild(document.createTextNode(` · ${v.hora} · ${v.resumen}`));
        if (v.sinCaja.length) {
          pie.appendChild(document.createTextNode(` · sin caja: ${v.sinCaja.join(', ')}`));
        }
        pie.dataset.error = String(Boolean(v.error));
      }
      fig.appendChild(pie);
      return fig;
    }));
  }

  function vistaVivo() {
    if (!vivo || !vivo.activa) {
      return null;
    }
    return C.vistaZona({ zona: 'en vivo', jpeg_b64: vivo.jpeg_b64, ancho: vivo.ancho, alto: vivo.alto,
      detecciones: [], ts: vivo.ts });
  }

  function renderVivo() {
    $('o-camara-switch').checked = sw.encendido;
    const cont = $('o-camara-vivo');
    const nota = $('o-camara-vivo-nota');
    const v = sw.encendido ? vistaVivo() : null;
    if (v) {
      const b = document.createElement('button');
      b.className = 'ampliar';
      b.title = 'Ampliar';
      b.dataset.ampliar = 'vivo';
      b.appendChild(lienzo(v));
      cont.replaceChildren(b);
      nota.textContent = vivo.restante_s === null || vivo.restante_s === undefined ? ''
        : `Se apaga sola en ${Math.round(vivo.restante_s)} s si la consola deja de renovarla.`;
    } else {
      cont.replaceChildren();
      nota.textContent = sw.encendido ? 'Esperando la cámara…' : C.textoApagado(sw.motivo);
    }
  }

  function renderDialogo() {
    if (!ampliada || !dialogo.open) {
      return;
    }
    const v = ampliada === 'vivo' ? vistaVivo() : C.vistaZona(barrido[ampliada]);
    $('o-camara-dialogo-titulo').textContent = ampliada === 'vivo' ? 'En vivo'
      : `${ampliada}${v ? ` · ${v.hora} · ${v.resumen}` : ''}`;
    $('o-camara-dialogo-lienzo').replaceChildren(...(v ? [lienzo(v)] : []));
  }

  function renderBotones() {
    const ahora = Date.now();
    seccion.querySelectorAll('button[data-camara]').forEach((b) => {
      const p = C.permiso(b.dataset.camara, estado);
      let ok = p.ok && Boolean(control);
      let titulo = p.motivo || '';
      if (ok && b.dataset.camara === C.PROBAR) {
        const d = C.pruebaDisponible(ultimaPrueba, ahora);
        ok = d.ok;
        titulo = d.ok ? '' : `Espera ${d.esperaS} s antes de otra prueba.`;
      }
      b.disabled = !ok;
      b.title = titulo;
    });
    const permisoMirar = C.permiso(C.MIRAR, estado);
    $('o-camara-permiso').textContent = permisoMirar.ok ? '' : permisoMirar.motivo;
    const resp = $('o-camara-resp');
    resp.textContent = C.textoRespuesta(respuesta);
    resp.dataset.ok = respuesta ? String(respuesta.ok) : '';
  }

  function render() {
    // consola.camara: false → la sección no aparece (el game_manager lo pone en /veoveo/state).
    seccion.hidden = Boolean(estado && estado.camara === false);
    renderBarrido();
    renderVivo();
    renderBotones();
    renderDialogo();
  }

  // ------------------------------------------------------------ acciones

  function publicarVista(encender) {
    if (cmdVista) {
      cmdVista.publish(new ROSLIB.Message({ data: JSON.stringify(C.mensajeVista(encender)) }));
    }
  }

  function renovar() {
    if (cmdVista && C.debeRenovar(sw, ultimaRenovacion, Date.now())) {
      publicarVista(true);
      ultimaRenovacion = Date.now();
    }
  }

  $('o-camara-switch').addEventListener('change', (ev) => {
    sw = { encendido: ev.target.checked, motivo: ev.target.checked ? null : 'apagada' };
    ultimaRenovacion = null;
    if (sw.encendido) {
      renovar();
    } else {
      vivo = null;
      publicarVista(false);
    }
    render();
  });

  seccion.addEventListener('click', (ev) => {
    const amp = ev.target.closest('button[data-ampliar]');
    if (amp) {
      ampliada = amp.dataset.ampliar;
      dialogo.showModal();
      renderDialogo();
      return;
    }
    const b = ev.target.closest('button[data-camara]');
    if (!b || b.disabled || !control) {
      return;
    }
    const msg = C.comando(b.dataset.camara, b.dataset.zona);
    control.publish(new ROSLIB.Message({ data: JSON.stringify(msg) }));
    if (msg.cmd === C.PROBAR) {
      ultimaPrueba = Date.now();
      setTimeout(render, C.PRUEBA_MS + 50);
    }
    respuesta = null;
    renderBotones();
    $('o-camara-resp').textContent = 'Enviado…';
  });

  dialogo.addEventListener('close', () => { ampliada = null; });
  $('o-camara-cerrar').addEventListener('click', () => dialogo.close());
  // Al cerrar la pestaña, la vista en vivo se apaga sin esperar el plazo.
  window.addEventListener('pagehide', () => publicarVista(false));

  // ------------------------------------------------------------ ROS

  function json(msg) {
    try {
      return JSON.parse(msg.data);
    } catch (e) {
      return null;
    }
  }

  function suscribir() {
    subs.forEach((t) => t.unsubscribe());
    const tema = (name) => new ROSLIB.Topic({ ros, name, messageType: 'std_msgs/msg/String' });
    const st = tema('/veoveo/state');
    st.subscribe((m) => {
      const d = json(m);
      if (d) {
        estado = d;
        renderBotones();
        seccion.hidden = estado.camara === false;
      }
    });
    const ba = tema('/veoveo/barrido');
    ba.subscribe((m) => {
      barrido = C.registrarBarrido(barrido, json(m));
      renderBarrido();
      renderDialogo();
    });
    const vi = tema('/veoveo/camara_vista');
    vi.subscribe((m) => {
      const d = json(m);
      if (!d) {
        return;
      }
      sw = C.alRecibirVista(sw, d);
      vivo = sw.encendido && d.activa ? d : null;
      renderVivo();
      renderDialogo();
    });
    const re = tema('/veoveo/camara_resp');
    re.subscribe((m) => {
      respuesta = json(m);
      renderBotones();
    });
    control = tema('/veoveo/control');
    control.advertise();
    cmdVista = tema('/veoveo/camara_cmd');
    cmdVista.advertise();
    subs = [st, ba, vi, re];
    ultimaRenovacion = null;
    renovar();
  }

  function conectar() {
    ros = new ROSLIB.Ros({ url: opts.ws });
    ros.on('connection', () => {
      suscribir();
      render();
    });
    ros.on('close', () => {
      control = null;
      cmdVista = null;
      render();
      setTimeout(conectar, REINTENTO_MS);
    });
    ros.on('error', () => { /* 'close' llega después y reintenta */ });
  }

  setInterval(renovar, 1000);
  render();
  conectar();
}());
