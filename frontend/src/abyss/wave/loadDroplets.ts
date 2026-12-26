import {buildDropletTextures, type DropletTextureBundle} from './dropletMap';

// One deterministic map per tab, shared across pause/resume and settings changes.
let maps: Promise<DropletTextureBundle> | undefined;
let normal: Promise<string> | undefined;

export function loadDroplets() {
  return maps ??= new Promise<DropletTextureBundle>((resolve, reject) => {
    const worker = new Worker(new URL('./dropletWorker.ts', import.meta.url), {type: 'module'});
    worker.onmessage = ({data}) => { worker.terminate(); resolve(data); };
    worker.onerror = (event) => { event.preventDefault(); worker.terminate(); reject(); };
  }).catch(() => buildDropletTextures());
}

// Keep PNG encoding out of the GL setup callback. A missing SVG lens still
// leaves a complete WebGL wave with its own highlights and glass droplets.
export function loadNormalUrl({svgData, width, height}: DropletTextureBundle) {
  return normal ??= new Promise<string>((resolve) => {
    const canvas = document.createElement('canvas');
    canvas.width = width;
    canvas.height = height;
    const ctx = canvas.getContext('2d');
    if (!ctx) return resolve('');
    ctx.putImageData(new ImageData(svgData, width, height), 0, 0);
    canvas.toBlob((blob) => {
      if (!blob) return resolve('');
      const reader = new FileReader();
      reader.onloadend = () => resolve(typeof reader.result === 'string' ? reader.result : '');
      reader.readAsDataURL(blob);
    });
  }).catch(() => '');
}
