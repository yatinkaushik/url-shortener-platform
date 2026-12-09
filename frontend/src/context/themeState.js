import { createContext, useContext } from "react";

export const THEME_STORAGE_KEY = "urlShortener.theme.v1";
export const VALID_THEMES = ["system", "light", "dark"];

export function applyThemeAttribute(theme) {
  if (typeof document === "undefined") return;
  const root = document.documentElement;
  if (theme === "light" || theme === "dark") {
    root.setAttribute("data-theme", theme);
  } else {
    root.removeAttribute("data-theme");
  }
}

export const ThemeContext = createContext({
  theme: "system",
  resolvedTheme: "light",
  setTheme: () => {},
});

export function useTheme() {
  return useContext(ThemeContext);
}
