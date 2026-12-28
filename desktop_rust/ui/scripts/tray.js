"use strict";
const select = page => window.__TAURI__.core.invoke("tray_select", {page});
const items = Array.from(document.querySelectorAll("button"));
for (const item of items) item.onclick = () => select(item.id);
document.addEventListener("keydown", event => {
  const index = items.indexOf(document.activeElement);
  if (event.key === "Escape") select("cancel");
  else if (event.key === "ArrowDown") items[(index + 1) % items.length].focus();
  else if (event.key === "ArrowUp") items[index <= 0 ? items.length - 1 : index - 1].focus();
  else return;
  event.preventDefault();
});
