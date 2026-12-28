"use strict";

function updateSliderProgress(slider) {
  const min = Number(slider.min || 0);
  const max = Number(slider.max || 100);
  const progress = (slider.valueAsNumber - min) / (max - min);
  slider.style.setProperty("--slider-progress", `${progress * 100}%`);
}
