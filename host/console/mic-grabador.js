/*
 * AudioWorklet de la app del micrófono: copia los bloques del micrófono al hilo
 * principal mientras el botón está presionado. "fin" responde después del último
 * bloque, así mic.js sabe que ya tiene todo el audio del intento.
 */
class Grabador extends AudioWorkletProcessor {
  constructor() {
    super();
    this.grabando = false;
    this.port.onmessage = (e) => {
      if (e.data === 'inicio') {
        this.grabando = true;
      } else if (e.data === 'fin') {
        this.grabando = false;
        this.port.postMessage('fin');
      }
    };
  }

  process(inputs) {
    const canal = inputs[0] && inputs[0][0];
    if (this.grabando && canal) {
      this.port.postMessage(canal.slice(0));
    }
    return true;
  }
}

registerProcessor('grabador', Grabador);
