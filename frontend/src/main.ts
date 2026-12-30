import { mount } from "svelte";
import "./app.css";
import App from "./App.svelte";
import Desktop from "./components/Desktop.svelte";

const target = document.getElementById("app");
if (target) {
  if ("councilDesktop" in window) mount(Desktop, { target });
  else mount(App, { target });
}

// Register PWA service worker when supported (browser & mobile PWA; skipped safely in embedded WebViews if unavailable)
if (!("councilDesktop" in window) && "serviceWorker" in navigator && window.location.protocol !== "file:") {
  window.addEventListener("load", () => {
    navigator.serviceWorker.register("/sw.js", { scope: "/" }).catch(() => undefined);
  });
}
