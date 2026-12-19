import test from 'node:test';
import assert from 'node:assert/strict';
import {isWaveBusy, oceanInterval, renderPath, sceneScale, setWaveBusy} from '../src/abyss/sceneGl.ts';

function fakeGl(renderer) {
  return {
    getExtension(name) {
      return name === 'WEBGL_debug_renderer_info' ? {UNMASKED_RENDERER_WEBGL: 0x9246} : null;
    },
    getParameter(param) {
      return param === 0x9246 ? renderer : '';
    },
  };
}

test('renderPath classifies software, vmware and native renderers', () => {
  assert.equal(renderPath(fakeGl('ANGLE (Microsoft, Microsoft Basic Render Driver Direct3D11)')), 'software');
  assert.equal(renderPath(fakeGl('ANGLE (Google, Vulkan 1.3.0 (SwiftShader Device))')), 'software');
  assert.equal(renderPath(fakeGl('ANGLE (VMware, VMware SVGA 3D (0x00000405) Direct3D11)')), 'vmware');
  assert.equal(renderPath(fakeGl('ANGLE (NVIDIA, NVIDIA GeForce RTX 4060 Laptop GPU Direct3D11)')), 'native');
  assert.equal(renderPath({getExtension: () => null}), 'native');
});

test('sceneScale preserves native resolution and caps software/vmware procedural pixel budgets', () => {
  assert.equal(sceneScale('native', 'ocean', 1600, 900, 0.5), 0.5);
  assert.equal(sceneScale('native', 'wave', 1600, 900, 0.8), 0.8);

  const swOcean = sceneScale('software', 'ocean', 1600, 900, 0.5);
  const swWave = sceneScale('software', 'wave', 1600, 900, 0.8);
  assert.ok(Math.round(1600 * swOcean) * Math.round(900 * swOcean) <= 145000);
  assert.ok(Math.round(1600 * swWave) * Math.round(900 * swWave) <= 125000);

  // VMware SVGA 3D keeps crisp 0.5x ocean at 1080p/2K while bounding large wave canvases.
  assert.equal(sceneScale('vmware', 'ocean', 1920, 1080, 0.5), 0.5);
  const vmWave = sceneScale('vmware', 'wave', 1920, 1080, 0.8);
  assert.ok(vmWave < 0.8);
  assert.ok(Math.round(1920 * vmWave) * Math.round(1080 * vmWave) <= 760000);
  // Never upscale above preferred scale on small viewports.
  assert.equal(sceneScale('software', 'ocean', 200, 100, 0.5), 0.5);
});

test('oceanInterval and waveBusy flag behave consistently', () => {
  assert.equal(oceanInterval('native'), 33);
  assert.equal(oceanInterval('vmware'), 33);
  assert.equal(oceanInterval('software'), 33);

  setWaveBusy(false);
  assert.equal(isWaveBusy(), false);
  setWaveBusy(true);
  assert.equal(isWaveBusy(), true);
  setWaveBusy(false);
  assert.equal(isWaveBusy(), false);
});
