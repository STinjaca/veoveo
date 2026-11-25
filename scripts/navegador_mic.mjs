#!/usr/bin/env node
/*
 * Estudiante simulado para la prueba de cierre de la fase 5 (scripts/cierre_fase5.py):
 * abre la app del micrófono (mic.html) en Chrome sin ventana, por HTTPS, y la usa como
 * un estudiante: activa el micrófono, mantiene presionado el botón mientras "habla" y
 * lo suelta.
 *
 *   node scripts/navegador_mic.mjs --url https://localhost:8443/mic.html
 *
 * El micrófono es falso: getUserMedia devuelve el audio de un nodo de Web Audio en el
 * que este script reproduce una frase sintetizada (WAV en base64). Todo lo demás es la
 * página real: AudioWorklet, remuestreo, la API del mic_client y los Server-Sent Events.
 *
 * Protocolo: una orden JSON por línea en stdin, una respuesta JSON por línea en stdout.
 *   {"cmd": "activar"}                                → {ok, seguro}
 *   {"cmd": "texto"}                                  → {titulo, detalle, habilitado} (titulo: estado · puesto)
 *   {"cmd": "esperar", "titulo": "…", "ms": 10000}    → {ok, titulo}
 *   {"cmd": "presionar"}                              → {ok}
 *   {"cmd": "decir", "wav": "<base64>"}               → {ok, s}   (no suelta)
 *   {"cmd": "soltar"}                                 → {ok}
 *   {"cmd": "salir"}
 */

import { createRequire } from 'node:module';
import path from 'node:path';
import readline from 'node:readline';
import { fileURLToPath } from 'node:url';

const RAIZ = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const require = createRequire(path.join(RAIZ, 'host/console/package.json'));
const { chromium } = require('playwright-core');

// [lp:mic-falso]
// Reemplaza el micrófono antes de que cargue la página: el stream sale de un nodo de Web
// Audio, en silencio salvo cuando window.__decir reproduce una frase.
const MICROFONO_FALSO = () => {
  navigator.mediaDevices.getUserMedia = async () => {
    const ctx = new AudioContext();
    const destino = ctx.createMediaStreamDestination();
    window.__decir = async (b64) => {
      const bytes = Uint8Array.from(atob(b64), (c) => c.charCodeAt(0));
      const buf = await ctx.decodeAudioData(bytes.buffer);
      const fuente = ctx.createBufferSource();
      fuente.buffer = buf;
      fuente.connect(destino);
      fuente.start();
      return buf.duration;
    };
    return destino.stream;
  };
};
// [/lp]

const dormir = (ms) => new Promise((r) => { setTimeout(r, ms); });

async function main() {
  const i = process.argv.indexOf('--url');
  const url = i >= 0 ? process.argv[i + 1] : 'https://localhost:8443/mic.html';
  const navegador = await chromium.launch({
    channel: process.env.CHROME_CHANNEL || 'chrome',
    executablePath: process.env.CHROME_PATH || undefined,
    headless: true,
    args: ['--autoplay-policy=no-user-gesture-required'],
  });
  // El certificado es local (autofirmado o de mkcert): se acepta como en el celular.
  const contexto = await navegador.newContext({ ignoreHTTPSErrors: true, hasTouch: true });
  const page = await contexto.newPage();
  await page.addInitScript(MICROFONO_FALSO);
  page.on('pageerror', (e) => process.stderr.write(`[página] ${e}\n`));
  await page.goto(url);

  const centro = async () => {
    const b = await page.locator('#hablar').boundingBox();
    return [b.x + b.width / 2, b.y + b.height / 2];
  };
  // El estado grande y el puesto, juntos: "Listo · Puesto 3: tu turno".
  const texto = async () => ({
    titulo: `${await page.textContent('#titulo')} · ${await page.textContent('#puesto')}`,
    detalle: await page.textContent('#detalle'),
    habilitado: !(await page.isDisabled('#hablar')),
  });

  const responder = (d) => process.stdout.write(`${JSON.stringify(d)}\n`);
  const rl = readline.createInterface({ input: process.stdin });
  responder({ listo: true });
  for await (const linea of rl) {
    const o = JSON.parse(linea);
    try {
      if (o.cmd === 'activar') {
        await page.click('#activar');
        await page.waitForSelector('#hablar:not([hidden])');
        responder({ ok: true, seguro: await page.evaluate(() => window.isSecureContext) });
      } else if (o.cmd === 'texto') {
        responder(await texto());
      } else if (o.cmd === 'esperar') {
        await page.waitForFunction((t) => (`${document.getElementById('titulo').textContent} · `
          + `${document.getElementById('puesto').textContent}`).includes(t),
          o.titulo, { timeout: o.ms || 10000 });
        responder({ ok: true, ...(await texto()) });
      } else if (o.cmd === 'presionar') {
        const [x, y] = await centro();
        await page.mouse.move(x, y);
        await page.mouse.down();
        responder({ ok: true });
      } else if (o.cmd === 'decir') {
        const s = await page.evaluate((b64) => window.__decir(b64), o.wav);
        await dormir(s * 1000 + 300);
        responder({ ok: true, s });
      } else if (o.cmd === 'soltar') {
        await page.mouse.up();
        responder({ ok: true });
      } else if (o.cmd === 'salir') {
        break;
      }
    } catch (e) {
      responder({ ok: false, error: String(e) });
    }
  }
  await navegador.close();
}

main().catch((e) => {
  process.stderr.write(`${e.stack || e}\n`);
  process.exit(1);
});
