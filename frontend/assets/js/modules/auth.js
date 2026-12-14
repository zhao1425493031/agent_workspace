/* global window */
(function (global) {
  const AUTH = {
    consumeOidcHash() {
      const hash = (location.hash || "").replace(/^#/, "");
      if (!hash.includes("oidc_token=")) return false;
      const params = new URLSearchParams(hash.includes("=") && !hash.includes("&") && hash.startsWith("oidc_token=")
        ? hash
        : hash.replace(/;/g, "&"));
      let token = params.get("oidc_token");
      if (!token && hash.startsWith("oidc_token=")) {
        token = decodeURIComponent(hash.slice("oidc_token=".length));
      }
      if (!token) return false;
      try {
        localStorage.setItem("aw_session_token", token);
        localStorage.removeItem("aw_api_token");
      } catch (_) {}
      history.replaceState(null, "", location.pathname + location.search);
      return true;
    },
    async refreshOidcButton() {
      const btn = document.getElementById("oidc-login-btn");
      if (!btn) return;
      try {
        const resp = await fetch("/api/auth/me", {
          headers: { Authorization: `Bearer ${localStorage.getItem("aw_session_token") || localStorage.getItem("aw_api_token") || ""}` }
        });
        if (resp.ok) {
          const me = await resp.json();
          btn.style.display = me.oidc_enabled ? "block" : "none";
          const form = document.getElementById("login-form");
          if (form && me.local_login_enabled === false) {
            form.querySelectorAll("input,button[type=submit]").forEach((el) => {
              if (el.id !== "oidc-login-btn") el.disabled = true;
            });
          }
          return;
        }
      } catch (_) {}
      // Unauthenticated probe via settings is unavailable; show OIDC link if configured page loads.
      btn.style.display = "block";
    }
  };
  global.AWAuth = AUTH;
  AUTH.consumeOidcHash();
})(window);
