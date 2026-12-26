import {buildDropletTextures} from './dropletMap';

const maps = buildDropletTextures();
self.postMessage(maps, {transfer: [maps.glData.buffer, maps.svgData.buffer]});
