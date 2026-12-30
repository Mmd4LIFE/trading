import { createRoot } from "react-dom/client";
import App from "./App.jsx";
import { tg } from "./api.js";
import "./style.css";

if (tg?.initData) {
  tg.ready();
  tg.expand();
  document.documentElement.dataset.theme = tg.colorScheme;
  tg.onEvent("themeChanged", () => (document.documentElement.dataset.theme = tg.colorScheme));
}

createRoot(document.getElementById("root")).render(<App />);
