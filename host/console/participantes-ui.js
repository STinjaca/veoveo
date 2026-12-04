/*
 * Tarjeta "Participantes" de la vista del operador (modo de turnos y lista del modo nombres).
 *
 * Conexión propia a rosbridge, como camara.js, para no depender del código de consola.js:
 * - /veoveo/state: el modo de turnos, la lista con ids, quién ya participó y la precarga.
 * - /veoveo/control: el comando `participantes` (edición en caliente).
 * El botón "Iniciar sesión" sigue en consola.js, que pide aquí los args de `start` con
 * VeoveoParticipantesUI.argsStart().
 *
 * Los nombres viven solo en la memoria de esta página: no se guardan en el navegador.
 * La lógica (validación y vista) está en participantes.js.
 */
(function () {
  'use strict';

  const L = window.VeoveoLogica;
  const P = window.VeoveoParticipantes;
  const opts = L.opciones(window.location.search, window.location.hostname);
  const seccion = document.getElementById('o-participantes');
  if (opts.vista !== 'operador' || !seccion) {
    return;
  }
  const REINTENTO_MS = 2000;
  const CONFIRMACION_MS = 4000;

  let ros = null;
  let control = null;
  let subs = [];
  let conectado = false;
  let estado = null;
  let modo = 'puestos';
  let borrador = [P.filaVacia()];
  let error = '';
  let claveLista = null;     // la lista en vivo solo se redibuja si cambia
  let claveBorrador = null;
  let quitarArmado = null;   // {id, hasta}: "Quitar" pide un segundo toque

  const $ = (id) => document.getElementById(id);

  function el(tag, props, hijos) {
    const e = document.createElement(tag);
    Object.assign(e, props || {});
    (hijos || []).forEach((h) => e.appendChild(typeof h === 'string' ? document.createTextNode(h) : h));
    return e;
  }

  function casilla(marcada, rotulo, alCambiar) {
    const c = el('input', { type: 'checkbox', checked: Boolean(marcada) });
    c.addEventListener('change', () => alCambiar(c.checked));
    return el('label', { className: 'p-casilla' }, [c, ` ${rotulo}`]);
  }

  function texto(valor, placeholder, max, alCambiar, evento) {
    const i = el('input', { type: 'text', value: valor || '', placeholder, maxLength: max,
      autocomplete: 'off', spellcheck: false });
    i.addEventListener(evento || 'change', () => alCambiar(i.value));
    return i;
  }

  // ------------------------------------------------------------ comandos

  function enviar(args) {
    error = '';
    if (!control) {
      error = 'Sin conexión con el juego.';
      render();
      return;
    }
    const msg = L.comando('participantes', args, 'operador');
    control.publish(new ROSLIB.Message({ data: JSON.stringify(msg) }));
    render();
  }

  function editar(accion, datos) {
    try {
      enviar(P.argsEdicion(accion, datos));
    } catch (e) {
      error = e.message;
      render();
    }
  }

  // ------------------------------------------------------------ antes de iniciar

  function renderBorrador(v) {
    $('o-part-modo').hidden = !v.elegirModo;
    document.querySelectorAll('input[name="o-part-turnos"]').forEach((r) => {
      r.checked = r.value === modo;
      r.disabled = !v.elegirModo;
    });
    const editor = $('o-part-borrador');
    editor.hidden = !v.elegirModo || modo !== 'nombres';
    $('o-part-precarga').hidden = !(v.elegirModo && modo === 'nombres' && v.precarga);
    $('o-part-precarga').textContent = `Usar la lista local (${v.precarga})`;
    if (editor.hidden) {
      return;
    }
    const clave = String(borrador.length);
    if (clave === claveBorrador) {
      return;      // las teclas no redibujan: se perdería el foco
    }
    claveBorrador = clave;
    const filas = borrador.map((f, i) => el('li', { className: 'p-fila' }, [
      el('span', { className: 'p-num' }, [String(i + 1)]),
      texto(f.nombre, 'Nombre', P.MAX_NOMBRE, (x) => { borrador[i].nombre = x; }, 'input'),
      texto(f.pronunciacion, 'Cómo lo dice el robot (opcional)', P.MAX_PRONUNCIACION,
        (x) => { borrador[i].pronunciacion = x; }, 'input'),
      casilla(f.sin_registro, 'sin registro', (x) => { borrador[i].sin_registro = x; }),
      (() => {
        const b = el('button', { type: 'button', textContent: 'Quitar' });
        b.addEventListener('click', () => {
          borrador = P.quitarFila(borrador, i);
          if (!borrador.length) {
            borrador = [P.filaVacia()];
          }
          claveBorrador = null;
          render();
        });
        return b;
      })(),
    ]));
    $('o-part-borrador-lista').replaceChildren(...filas);
  }

  // ------------------------------------------------------------ sesión en curso

  function estadoFila(f) {
    if (f.ausente) {
      return 'ausente';
    }
    if (f.actual) {
      return 'tiene el turno';
    }
    return f.participo ? 'ya participó' : 'pendiente';
  }

  function renderEnVivo(v) {
    const vivo = $('o-part-vivo');
    vivo.hidden = !v.editarEnVivo;
    if (vivo.hidden) {
      claveLista = null;
      return;
    }
    const lista = $('o-part-lista');
    // Se redibuja solo si la lista cambió y nadie está escribiendo en ella.
    const clave = JSON.stringify(v.filas) + (quitarArmado ? quitarArmado.id : '');
    if (clave === claveLista || lista.contains(document.activeElement)) {
      return;
    }
    claveLista = clave;
    lista.replaceChildren(...v.filas.map((f) => {
      const quitar = el('button', { type: 'button', className: 'peligro' });
      const armado = quitarArmado && quitarArmado.id === f.id && Date.now() < quitarArmado.hasta;
      quitar.textContent = armado ? '¿Seguro? Toca otra vez' : 'Quitar';
      quitar.addEventListener('click', () => {
        if (quitarArmado && quitarArmado.id === f.id && Date.now() < quitarArmado.hasta) {
          quitarArmado = null;
          editar('quitar', { id: f.id });
          return;
        }
        quitarArmado = { id: f.id, hasta: Date.now() + CONFIRMACION_MS };
        render();
        setTimeout(() => { quitarArmado = null; render(); }, CONFIRMACION_MS + 50);
      });
      const fila = el('li', { className: 'p-fila' }, [
        el('span', { className: 'p-num', title: 'id del participante (el que queda en el registro)' },
          [String(f.id)]),
        texto(f.nombre, 'Nombre', P.MAX_NOMBRE, (x) => editar('editar', { id: f.id, nombre: x })),
        texto(f.pronunciacion, 'Cómo lo dice el robot', P.MAX_PRONUNCIACION,
          (x) => editar('editar', { id: f.id, pronunciacion: x })),
        casilla(f.sinRegistro, 'sin registro', (x) => editar('editar', { id: f.id, sin_registro: x })),
        casilla(f.ausente, 'ausente', (x) => editar('editar', { id: f.id, ausente: x })),
        el('span', { className: 'p-estado' }, [estadoFila(f)]),
        quitar,
      ]);
      fila.dataset.actual = String(f.actual);
      fila.dataset.participo = String(f.participo);
      fila.dataset.ausente = String(f.ausente);
      return fila;
    }));
  }

  // [lp:consola-participantes-render]
  function render() {
    const v = P.vista(estado, { conectado });
    if (!v.elegirModo && estado && estado.estado !== 'inicio') {
      modo = v.turnos || 'puestos';
    }
    renderBorrador(v);
    renderEnVivo(v);
    $('o-part-resumen').textContent = v.resumen;
    const err = $('o-part-error');
    err.textContent = error;
    err.hidden = !error;
    // En modo nombres la cuadrícula de puestos no aplica.
    const puestos = $('o-puestos');
    if (puestos) {
      puestos.closest('.tarjeta').hidden = Boolean(estado && estado.turnos === 'nombres');
    }
  }
  // [/lp]

  // ------------------------------------------------------------ eventos fijos

  document.querySelectorAll('input[name="o-part-turnos"]').forEach((r) => {
    r.addEventListener('change', () => {
      modo = r.value;
      error = '';
      claveBorrador = null;
      render();
    });
  });
  $('o-part-agregar-fila').addEventListener('click', () => {
    borrador = borrador.concat([P.filaVacia()]);
    render();
  });
  $('o-part-pegar-btn').addEventListener('click', () => {
    const area = $('o-part-pegar');
    borrador = P.agregarLineas(borrador.filter((f) => f.nombre.trim()), area.value);
    if (!borrador.length) {
      borrador = [P.filaVacia()];
    }
    area.value = '';
    claveBorrador = null;
    render();
  });
  $('o-part-precarga').addEventListener('click', () => {
    borrador = P.desdePrecarga(estado && estado.precarga);
    claveBorrador = null;
    render();
  });
  $('o-part-nuevo-btn').addEventListener('click', () => {
    const nombre = $('o-part-nuevo-nombre');
    const pron = $('o-part-nuevo-pron');
    const sinReg = $('o-part-nuevo-sinreg');
    try {
      enviar(P.argsEdicion('agregar', { nombre: nombre.value, pronunciacion: pron.value,
        sin_registro: sinReg.checked }));
      nombre.value = '';
      pron.value = '';
      sinReg.checked = false;
    } catch (e) {
      error = e.message;
      render();
    }
  });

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
        render();
      }
    });
    control = tema('/veoveo/control');
    control.advertise();
    subs = [st];
  }

  function conectar() {
    ros = new ROSLIB.Ros({ url: opts.ws });
    ros.on('connection', () => {
      conectado = true;
      suscribir();
      render();
    });
    ros.on('close', () => {
      conectado = false;
      control = null;
      render();
      setTimeout(conectar, REINTENTO_MS);
    });
    ros.on('error', () => { /* 'close' llega después y reintenta */ });
  }

  // Para consola.js: args de `start` según el modo elegido; null si la lista no sirve.
  window.VeoveoParticipantesUI = {
    argsStart() {
      try {
        const args = P.argsStart(modo, borrador);
        error = '';
        render();
        return args;
      } catch (e) {
        error = `No se puede iniciar: ${e.message}.`;
        render();
        return null;
      }
    },
  };

  render();
  conectar();
}());
