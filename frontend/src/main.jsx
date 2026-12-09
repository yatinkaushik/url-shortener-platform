import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App from "./App.jsx";
import { applyThemeAttribute, THEME_STORAGE_KEY, VALID_THEMES } from "./context/themeState";

try {
  const stored = window.localStorage.getItem(THEME_STORAGE_KEY);
  applyThemeAttribute(stored && VALID_THEMES.includes(stored) ? stored : "system");
} catch {
  applyThemeAttribute("system");
}

createRoot(document.getElementById("root")).render(
  <StrictMode>
    <App />
  </StrictMode>
);
