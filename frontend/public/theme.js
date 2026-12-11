// Applies the saved theme before first paint (kept external so the CSP can forbid inline scripts).
try {
  var t = localStorage.getItem("ml-theme");
  if (t === "light" || t === "dark") document.documentElement.dataset.theme = t;
} catch (e) { /* storage unavailable */ }
