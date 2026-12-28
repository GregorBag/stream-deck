"use strict";

function setupColorPicker(initial, apply) {
  const byId = id => document.getElementById(id);
  const hex = byId("hex"), plane = byId("plane"), strip = byId("hue");
  const fields = ["red", "green", "blue"].map(byId);
  let hue = 0, saturation = 0, brightness = 0, selected = initial;

  function render(rgb, source) {
    selected = "#" + rgb.map(x => x.toString(16).padStart(2, "0")).join("").toUpperCase();
    if (source !== hex) hex.value = selected;
    fields.forEach((el, index) => { if (source !== el) el.value = rgb[index]; });
    hex.style.setProperty("--swatch", selected);
    plane.style.setProperty("--hue", "hsl(" + hue * 360 + " 100% 50%)");
    plane.firstElementChild.style.left = (100 * saturation) + "%";
    plane.firstElementChild.style.top = (100 * (1 - brightness)) + "%";
    strip.firstElementChild.style.top = (100 * hue) + "%";
    apply.disabled = false;
  }

  function fromRgb(rgb, source) {
    const [r, g, b] = rgb;
    const max = Math.max(...rgb), delta = max - Math.min(...rgb);
    brightness = max / 255;
    saturation = max ? delta / max : 0;
    if (delta) {
      let sector;
      if (max === r) sector = (g - b) / delta;
      else if (max === g) sector = (b - r) / delta + 2;
      else sector = (r - g) / delta + 4;
      hue = ((sector + 6) % 6) / 6;
    }
    render(rgb, source);
  }

  function fromHex(value, source) {
    const match = /^#?([0-9a-f]{6})$/i.exec(value);
    if (!match) { apply.disabled = true; return; }
    fromRgb(match[1].match(/../g).map(pair => parseInt(pair, 16)), source);
  }
  hex.oninput = () => fromHex(hex.value, hex);
  for (const field of fields) field.oninput = () => {
    const rgb = fields.map(el => el.valueAsNumber);
    if (rgb.every(value => Number.isInteger(value) && value >= 0 && value <= 255)) fromRgb(rgb, field);
    else apply.disabled = true;
  };

  for (const area of [plane, strip]) {
    const clamp = value => Math.max(0, Math.min(1, value));
    function pick(event) {
      const rect = area.getBoundingClientRect();
      const y = clamp((event.clientY - rect.top) / rect.height);
      if (area === strip) hue = y;
      else { saturation = clamp((event.clientX - rect.left) / rect.width); brightness = 1 - y; }
      const rgb = [5, 3, 1].map(offset => {
        const k = (offset + hue * 6) % 6;
        return Math.round(255 * brightness * (1 - saturation * Math.max(0, Math.min(k, 4 - k, 1))));
      });
      render(rgb);
    }
    area.onpointerdown = event => {
      if (event.button !== 0) return;
      area.setPointerCapture(event.pointerId);
      pick(event);
    };
    area.onpointermove = event => { if (area.hasPointerCapture(event.pointerId)) pick(event); };
  }
  fromHex(initial);
  return () => selected;
}
