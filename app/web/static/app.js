// Theme switcher. The page's default comes from the Starting theme setting; each browser remembers its choice.
(function () {
  var root = document.documentElement;
  function stored() { try { return localStorage.getItem("im-theme"); } catch (e) { return null; } }
  function apply(t) {
    if (t === "auto" || !t) {
      t = window.matchMedia && window.matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark";
    }
    root.setAttribute("data-theme", t);
  }
  apply(stored() || root.getAttribute("data-theme-default"));
  document.addEventListener("DOMContentLoaded", function () {
    var b = document.getElementById("themebtn");
    if (!b) return;
    b.addEventListener("click", function () {
      var next = root.getAttribute("data-theme") === "dark" ? "light" : "dark";
      apply(next);
      try { localStorage.setItem("im-theme", next); } catch (e) {}
    });
  });
})();
